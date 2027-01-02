//
// Created by Victor Popovici on 7/2/17.
//

#include "CloseObjectsVector.h"
#include <algorithm>
#include <functional>
#include <mutex>
#include <typeinfo>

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

// The owning list follows Reference<TreeEntry*>::compareTo, which
// compares object addresses, independent of the receiver's object ID.
int objectPosition(const SortedVector<Reference<TreeEntry*>>& objects, TreeEntry* entry) {
	if (objects.isEmpty())
		return 0;
	auto pos = std::lower_bound(objects.begin(), objects.end(), entry, [](const Reference<TreeEntry*>& ref, TreeEntry* target) {
		return std::less<Object*>()(ref.get(), target);
	});
	return pos - objects.begin();
}

// Each map key is one bit. Visit only the registered types, low to high.
uint32 takeReceiverType(uint32& types) {
	const uint32 lowest = types & (0u - types);
	types &= types - 1;
	return lowest;
}

// Receiver lists use TreeEntry::compareTo, ordered by object ID.
// Resolve the target ID once for all of its receiver types.
int receiverPosition(const SortedVector<TreeEntry*>& receivers, uint64 id) {
	if (receivers.isEmpty())
		return 0;
	auto pos = std::lower_bound(receivers.begin(), receivers.end(), id, [](TreeEntry* other, uint64 target) {
		return other->_getObjectID() < target;
	});
	return pos - receivers.begin();
}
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
	// Preserve custom reset behavior for derived containers.
	if (typeid(vec) != typeid(Vector<TreeEntry*>)) {
		vec.removeAll(size(), size() / 2);
		ReceiverReadLock locker(mutex);
		for (const auto& entry : objects)
			vec.add(entry.get());
		return;
	}

	// Build an exactly sized pointer array under one read lock. The
	// references carry atomic state, so read each via get(), never memcpy.
	struct Snapshot : Vector<TreeEntry*> {
		explicit Snapshot(const SortedVector<Reference<TreeEntry*>>& source)
				: Vector<TreeEntry*>(source.size(), source.size() / 2) {
			setSize(source.size());
			int i = 0;
			for (const auto& entry : source)
				getUnsafe(i++) = entry.get();
		}
	};
	ReceiverReadLock locker(mutex);
	vec = Snapshot(objects);
}

bool CloseObjectsVector::contains(const Reference<TreeEntry*>& o) const {
	ReceiverReadLock locker(mutex);

	const int index = objectPosition(objects, o.get());
	return index < objects.size() && objects.getUnsafe(index).get() == o.get();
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
	if (!receiverTypes || messageReceivers.isEmpty())
		return;

	const auto id = entry->_getObjectID();
	while (receiverTypes) {
		const uint32 type = takeReceiverType(receiverTypes);
		const int idx = messageReceivers.find(type);
		if (idx == -1)
			continue;

		auto& receivers = messageReceivers.elementAt(idx).getValue();
		const int pos = receiverPosition(receivers, id);
		if (pos < receivers.size() && receivers.getUnsafe(pos)->_getObjectID() == id)
			receivers.remove(pos);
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
	std::unique_lock<ReadWriteLock> locker(mutex);
	const int index = objectPosition(objects, o.get());
	if (index == objects.size() || objects.getUnsafe(index).get() != o.get())
		return false;

	// Destruction can call back into the world. Keep the returned
	// reference alive until after unlocking without a second move.
	const auto removed = removeLocked(index);
	locker.unlock();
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
	if (!receiverTypes)
		return;

	const auto id = entry->_getObjectID();
	while (receiverTypes) {
		uint32 type = takeReceiverType(receiverTypes);
		const int idx = messageReceivers.find(type);
		if (idx == -1) {
			SortedVector<TreeEntry*> receivers;
			receivers.setNoDuplicateInsertPlan();
			receivers.put(entry);
			messageReceivers.put(std::move(type), std::move(receivers));
			continue;
		}

		auto& receivers = messageReceivers.elementAt(idx).getValue();
		const int pos = receiverPosition(receivers, id);
		if (pos == receivers.size() || receivers.getUnsafe(pos)->_getObjectID() != id)
			receivers.add(pos, entry);
	}
}

int CloseObjectsVector::putEntry(TreeEntry* entry, Reference<TreeEntry*>* movable) {
	static_assert(Types::SIZE <= 8, "Receiver flags must fit in one byte");
	const uint8 flags = entry->registerToCloseObjectsReceivers() & ((1u << Types::SIZE) - 1);
	std::lock_guard<ReadWriteLock> locker(mutex);

	const int index = objectPosition(objects, entry);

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
