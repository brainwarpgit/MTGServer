/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#ifndef ENGINE_ORB_INCREMENTALSAVE_H_
#define ENGINE_ORB_INCREMENTALSAVE_H_

#include "DistributedObjectDirectory.h"
#include <algorithm>
#include <atomic>

namespace engine {
namespace ORB {

// The original worker lists own the references until the save finishes copying.
// Build this view only while the task workers and directory are locked.
class IncrementalSave {
	enum class Action { Ignore, Update, Delete };
	ska::bytell_hash_map<DistributedObject*, Action> actions;

	bool containsAll(const ArrayList<DistributedObject*>& objects, Action action) const {
		for (auto object : objects) {
			auto found = actions.find(object);
			if (found == actions.end() || found->second != action)
				return false;
		}
		return true;
	}

	static std::atomic<bool>& fullScanRequested() {
		static std::atomic<bool> requested{false};
		return requested;
	}

public:
	ArrayList<DistributedObject*> updates;
	ArrayList<DistributedObject*> deletions;

	void add(DistributedObjectDirectory& directory, const ArrayList<DistributedObject*>* records) {
		if (!records)
			return;

		for (auto object : *records) {
			if (!object)
				continue;

			auto entry = actions.emplace(object, Action::Ignore);
			if (!entry.second)
				continue;

			// Use final state, independent of which worker recorded a change first.
			const bool deleting = object->_isMarkedForDeletion();
			if (deleting ? object->_isDeletedFromDatabase() : !object->_isUpdated())
				continue;

			// An ID may have been removed or rebound since the worker recorded it.
			auto adapter = directory.getAdapter(object->_getObjectID());
			if (!adapter || adapter->getStub() != object)
				continue;

			if (!deleting && !object->isPersistent())
				continue;

			entry.first->second = deleting ? Action::Delete : Action::Update;
			(deleting ? deletions : updates).emplace(object);
		}
	}

	template<class Collection>
	void collect(DistributedObjectDirectory& directory, const Collection& collection) {
		// Bound the initial allocation even if the same object was recorded
		// many times. An underestimated batch can grow as needed.
		size_t records = 0;
		for (const auto& entry : collection) {
			if (entry.first)
				records += entry.first->size();
			if (entry.second)
				records += entry.second->size();
		}
		actions.reserve(std::min<size_t>(records, directory.getSize()));
		for (const auto& entry : collection) {
			add(directory, entry.first);
			add(directory, entry.second);
		}
	}

	// The full directory scan visits each object once. Compare both the identities
	// and the actions captured before serializers cleared the dirty flags.
	bool matches(const ArrayList<DistributedObject*>& fullUpdates, const ArrayList<DistributedObject*>& fullDeletes) const {
		return updates.size() == fullUpdates.size() && deletions.size() == fullDeletes.size() &&
			containsAll(fullUpdates, Action::Update) && containsAll(fullDeletes, Action::Delete);
	}

	static void requestFullScan() {
		fullScanRequested().store(true, std::memory_order_release);
	}

	static bool takeFullScanRequest() {
		return fullScanRequested().exchange(false, std::memory_order_acq_rel);
	}

	static bool canUseDelta(int maxDeltas, int completedSaves, int consecutiveDeltas) {
		return completedSaves > 0 && consecutiveDeltas >= 0 && consecutiveDeltas < maxDeltas;
	}
};

inline bool canCollectObject(DistributedObject* object) {
	if (object->_isMarkedForDeletion())
		return object->_isDeletedFromDatabase();

	return !object->_isUpdated() || object->_isDeletedFromDatabase() || !object->isPersistent();
}

inline bool shouldThrottleCollection(int scanned, int removed, bool justRemoved, int scanInterval, int removalInterval) {
	return (scanInterval > 0 && scanned % scanInterval == 0) ||
		(justRemoved && removalInterval > 0 && removed % removalInterval == 0);
}

} // namespace ORB
} // namespace engine

#endif
