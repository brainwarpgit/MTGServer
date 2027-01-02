//
// Created by Victor Popovici on 7/2/17.
//

#include "CloseObjectsVector.h"
#include <algorithm>
#include <functional>
#include <mutex>

#include "server/zone/TreeEntry.h"

namespace {
// This mutex is private and all locking entry points are nonrecursive.
// Acquire it even on a native thread with no Engine3 Thread identity.
// An empty owner and an unregistered caller both appear as nullptr.
class ReceiverReadLock {
	ReadWriteLock& mutex;
public:
	explicit ReceiverReadLock(ReadWriteLock& lock) : mutex(lock) { mutex.rlock(); }
	~ReceiverReadLock() { mutex.runlock(); }
	ReceiverReadLock(const ReceiverReadLock&) = delete;
	ReceiverReadLock& operator=(const ReceiverReadLock&) = delete;
};
} // namespace

CloseObjectsVector::CloseObjectsVector() : messageReceivers() {
	objects.setNoDuplicateInsertPlan();

	messageReceivers.setNoDuplicateInsertPlan();
}

void CloseObjectsVector::safeCopyTo(Vector<ManagedReference<TreeEntry*> >& vec) const {
	vec.removeAll(size(), size() / 2);

	ReceiverReadLock locker(mutex);

	//vec.addAll(*this);
	for (int i = 0; i < objects.size(); ++i) {
		const auto& obj = objects.getUnsafe(i);

		vec.emplace(obj);
	}
}

void CloseObjectsVector::safeCopyTo(HashSet<TreeEntry*>& set) const {
	set.removeAll();
	ReceiverReadLock locker(mutex);

	for (int i = 0; i < objects.size(); ++i) {
		const auto& obj = objects.getUnsafe(i);

		if (obj != nullptr) {
			set.add(obj.get());
		}
	}
}

void CloseObjectsVector::safeCopyTo(HashSet<ManagedReference<TreeEntry*>>& set) const {
	set.removeAll();
	ReceiverReadLock locker(mutex);

	for (int i = 0; i < objects.size(); ++i) {
		const auto& obj = objects.getUnsafe(i);

		if (obj != nullptr) {
			set.add(obj.get());
		}
	}
}

SortedVector<ManagedReference<TreeEntry*> > CloseObjectsVector::getSafeCopy() const {
	ReceiverReadLock locker(mutex);

	SortedVector<ManagedReference<TreeEntry*> > copy;

	for (int i = 0; i < objects.size(); ++i) {
		const auto& obj = objects.getUnsafe(i);

		copy.emplace(obj.get());
	}

	return copy;
}

void CloseObjectsVector::safeCopyTo(Vector<TreeEntry*>& vec) const {
	vec.removeAll(size(), size() / 2);

	ReceiverReadLock locker(mutex);

	for (int i = 0; i < objects.size(); ++i) {
		vec.add(objects.getUnsafe(i).get());
	}
}

bool CloseObjectsVector::contains(const Reference<TreeEntry*>& o) const {
	ReceiverReadLock locker(mutex);

	bool ret = objects.find(o) != -1;

	return ret;
}

void CloseObjectsVector::invalidateRegistrations() {
	// All writers hold mutex. Disable snapshots rather than wrap the
	// revision and accidentally validate a suspended reader's old copy.
	const auto revision = registrationRevision.load(std::memory_order_relaxed);
	if (revision != UINT32_MAX)
		registrationRevision.store(revision + 1, std::memory_order_release);
}

void CloseObjectsVector::removeAll(int newSize, int newIncrement) {
	// Last-reference destruction can call back into the world. Retire the
	// references after the receiver lists are cleared and the lock is free.
	SortedVector<Reference<TreeEntry*>> removed;
	std::lock_guard<ReadWriteLock> locker(mutex);

	invalidateRegistrations();
	removed = std::move(objects);
	objects.removeAll(newSize, newIncrement);

	messageReceivers.removeAll(newSize, newIncrement);

	receiverMasks.clear();
	count.store(0, std::memory_order_relaxed);
}

void CloseObjectsVector::dropReceiver(TreeEntry* entry, uint32 receiverTypes) {
	if (receiverTypes && messageReceivers.size()) {
		for (int i = 0; i < CloseObjectsVector::Types::SIZE; ++i) {
			uint32 type = 1 << i;

			if (receiverTypes & type) {
				int idx = messageReceivers.find(type);

				if (idx != -1) {
					auto& receivers = messageReceivers.elementAt(idx).getValue();

					receivers.drop(entry);
				}
			}
		}
	}
}

Reference<TreeEntry*> CloseObjectsVector::removeLocked(int index) {
	// Use the registered mask even if the object has changed flags since
	// insertion. Never leave a raw receiver behind when its reference goes.
	const auto& ref = objects.get(index);
	invalidateRegistrations();
	if (!receiverMasks.empty()) {
		dropReceiver(ref, receiverMasks[index]);
		receiverMasks.erase(receiverMasks.begin() + index);
	}

	auto obj = objects.remove(index);
	count.store(objects.size(), std::memory_order_relaxed);
	return obj;
}

Reference<TreeEntry*> CloseObjectsVector::remove(int index) {
	std::lock_guard<ReadWriteLock> locker(mutex);
	return removeLocked(index);
}

bool CloseObjectsVector::drop(const Reference<TreeEntry*>& o) {
	Reference<TreeEntry*> removed;
	std::lock_guard<ReadWriteLock> locker(mutex);
	const int index = objects.find(o);
	if (index == -1)
		return false;

	removed = removeLocked(index);
	return true;
}

void CloseObjectsVector::safeCopyReceiversTo(Vector<TreeEntry*>& vec, uint32 receiverType) const {
	ReceiverReadLock locker(mutex);

	int i = messageReceivers.find(receiverType);

	if (i != -1) {
		const auto& receivers = messageReceivers.elementAt(i).getValue();

		vec.removeAll(receivers.size(), receivers.size() / 2);

		vec.addAll(receivers);
	}
}

void CloseObjectsVector::safeRunForEach(const Function<void(TreeEntry* const&)>& lambda, uint32 receiverType) const {
	ReceiverReadLock locker(mutex);

	int i = messageReceivers.find(receiverType);

	if (i != -1) {
		const auto& receivers = messageReceivers.elementAt(i).getValue();

		receivers.forEach(lambda);
	}
}

void CloseObjectsVector::safeCopyReceiversTo(Vector<ManagedReference<TreeEntry*> >& vec, uint32 receiverType) const {
	Vector<ManagedReference<TreeEntry*>> previous;
	ReceiverReadLock locker(mutex);

	int i = messageReceivers.find(receiverType);

	if (i != -1) {
		const auto& receivers = messageReceivers.elementAt(i).getValue();

		previous = std::move(vec);
		vec.removeAll(receivers.size(), receivers.size() / 2);

		for (int i = 0; i < receivers.size(); ++i)
			vec.emplace(receivers.getUnsafe(i));
	}
}

void CloseObjectsVector::safeAppendReceiversTo(Vector<TreeEntry*>& vec, uint32 receiverType) const {
	ReceiverReadLock locker(mutex);

	int i = messageReceivers.find(receiverType);

	if (i != -1) {
		const auto& receivers = messageReceivers.elementAt(i).getValue();
		vec.addAll(receivers);
	}
}

void CloseObjectsVector::safeAppendReceiversTo(Vector<ManagedReference<TreeEntry*> >& vec, uint32 receiverType) const {
	ReceiverReadLock locker(mutex);

	int i = messageReceivers.find(receiverType);

	if (i != -1) {
		const auto& receivers = messageReceivers.elementAt(i).getValue();
		for (int i = 0; i < receivers.size(); ++i)
			vec.emplace(receivers.getUnsafe(i));
	}
}

const Reference<TreeEntry*>& CloseObjectsVector::get(int idx) const {
	return objects.get(idx);
}

void CloseObjectsVector::putReceiver(TreeEntry* entry, uint32 receiverTypes) {
	if (receiverTypes) {
		for (int i = 0; i < CloseObjectsVector::Types::SIZE; ++i) {
			uint32 type = 1 << i;

			if (receiverTypes & type) {
				int idx = messageReceivers.find(type);

				if (idx != -1) {
					auto& receivers = messageReceivers.elementAt(idx).getValue();

					receivers.put(entry);
				} else {
					SortedVector<TreeEntry*> vec;
					vec.setNoDuplicateInsertPlan();

					vec.put(entry);

					messageReceivers.put(std::move(type), std::move(vec));
				}
			}
		}
	}
}

int CloseObjectsVector::putEntry(TreeEntry* entry, Reference<TreeEntry*>* movable) {
	static_assert(Types::SIZE <= 8, "Receiver flags must fit in one byte");
	const uint8 flags = entry->registerToCloseObjectsReceivers() & ((1u << Types::SIZE) - 1);
	std::lock_guard<ReadWriteLock> locker(mutex);

	// Match Reference<TreeEntry*>::compareTo. Use one search for both
	// duplicate detection and the insertion point in the parallel arrays.
	int index = 0;
	if (!objects.isEmpty()) {
		auto pos = std::lower_bound(objects.begin(), objects.end(), entry, [](const Reference<TreeEntry*>& ref, TreeEntry* target) {
			return std::less<Object*>()(ref.get(), target);
		});
		index = pos - objects.begin();
	}

	if (flags && receiverMasks.empty() && objects.size())
		receiverMasks.resize(objects.size());

	if (index < objects.size() && objects.getUnsafe(index).get() == entry) {
		if (!receiverMasks.empty() && receiverMasks[index] != flags) {
			invalidateRegistrations();
			const uint8 oldFlags = receiverMasks[index];
			dropReceiver(entry, oldFlags & ~flags);
			putReceiver(entry, flags & ~oldFlags);
			receiverMasks[index] = flags;
		}
		return -1;
	}

	if (flags || !receiverMasks.empty())
		receiverMasks.insert(receiverMasks.begin() + index, flags);
	if (movable)
		objects.add(index, std::move(*movable));
	else
		objects.add(index, Reference<TreeEntry*>(entry));
	putReceiver(entry, flags);
	count.store(objects.size(), std::memory_order_relaxed);
	return index;
}

int CloseObjectsVector::put(const Reference<TreeEntry*>& o) {
	return putEntry(o.get(), nullptr);
}

int CloseObjectsVector::put(Reference<TreeEntry*>&& o) {
	return putEntry(o.get(), &o);
}
