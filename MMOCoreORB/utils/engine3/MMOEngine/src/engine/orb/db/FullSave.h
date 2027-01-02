#ifndef ENGINE_ORB_FULLSAVE_H_
#define ENGINE_ORB_FULLSAVE_H_

#include "DistributedObjectDirectory.h"
#include "system/util/VectorMap.h"

#include <algorithm>
#include <string>
#include <typeinfo>
#include <unordered_map>

namespace engine {
namespace ORB {

// Per full save, while the directory is locked. Resolve the display name
// once per concrete type, and sample persistence separately for each object.
class SaveClassReport {
	struct Counts {
		std::string name;
		int persistent = 0;
		int transient = 0;
	};

	std::unordered_map<const std::type_info*, Counts> classes;

	static std::string reportName(const DistributedObject* object) {
		std::string name = TypeInfo<DistributedObject>::getClassName(object, false);
		// Keep the final namespace and class, or the entire shorter name.
		const auto last = name.rfind("::");
		if (last == std::string::npos || last == 0)
			return name;
		const auto previous = name.rfind("::", last - 1);
		return previous == std::string::npos ? name : name.substr(previous + 2);
	}

	static void add(VectorMap<String, int>& totals, const std::string& name, bool persistent, int count) {
		if (!count)
			return;

		const String group = persistent ? "isPersistent" : "isNotPersistent";
		StringBuffer label;
		label << (persistent ? "Persistent " : "Non-persistent ") << name;
		const auto key = label.toString();
		totals.put(group, totals.get(group) + count);
		totals.put(key, totals.get(key) + count);
	}

public:
	void count(const DistributedObject* object) {
		auto& counts = classes[&typeid(*object)];
		if (counts.name.empty())
			counts.name = reportName(object);
		if (object->isPersistent())
			++counts.persistent;
		else
			++counts.transient;
	}

	void appendTo(VectorMap<String, int>& totals) const {
		for (const auto& entry : classes) {
			const auto& counts = entry.second;
			add(totals, counts.name, true, counts.persistent);
			add(totals, counts.name, false, counts.transient);
		}
	}
};

// The directory is locked for this scan. Workers may start copying earlier
// slices of updates while we are still selecting the remaining objects.
struct FullSave {
	ArrayList<DistributedObject*>& updates;
	ArrayList<DistributedObject*>& deletions;
	ArrayList<DistributedObject*>& retired;

	template<class Dispatch>
	void collect(const DistributedObjectDirectory& directory, int batchSize, bool dump,
			VectorMap<String, int>* totals, Dispatch dispatch) {
		// The updates buffer must not move after the first dispatch. Deletions
		// are handed to the final worker only, so they can grow as needed.
		updates.removeAll(directory.getSize(), 1);
		deletions.removeAll(0, 0);
		SaveClassReport report;
		int pending = 0;
		auto iterator = directory.getObjectHashTable().iterator();
		// Gather a small block in iteration order before following the object
		// pointers. Keep the same dispatch boundaries across block edges.
		constexpr int blockSize = 64;
		DistributedObject* objects[blockSize];
		for (int left = directory.getSize(); left > 0; left -= blockSize) {
			const int count = std::min(left, blockSize);
			for (int i = 0; i < count; ++i)
				objects[i] = iterator.getNextValue()->getStub();

			for (int i = 0; i < count; ++i) {
				auto object = objects[i];
				if (object->getReferenceCount() == 2)
					retired.emplace(object);
				else if (totals)
					report.count(object);

				if (object->_isMarkedForDeletion()) {
					if (!object->_isDeletedFromDatabase() || dump)
						deletions.emplace(object);
				} else if (object->_isUpdated() && object->isPersistent()) {
					updates.emplace(object);
					if (++pending >= batchSize) {
						dispatch(pending, nullptr);
						pending = 0;
					}
				}
			}
		}

		if (pending || !deletions.isEmpty())
			dispatch(pending, &deletions);
		if (totals)
			report.appendTo(*totals);
	}
};

} // namespace ORB
} // namespace engine

#endif
