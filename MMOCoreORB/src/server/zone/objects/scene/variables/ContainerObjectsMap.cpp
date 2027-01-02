/*
 * ContainerObjectsMap.cpp
 *
 *  Created on: 13/10/2012
 *      Author: victor
 */

#include "ContainerObjectsMap.h"
#include "server/zone/objects/scene/SceneObject.h"
#include "server/zone/objects/scene/UnloadContainerTask.h"
#include "server/zone/ZoneServer.h"
#include "server/zone/objects/creature/CreatureObject.h"
#include "server/zone/objects/player/PlayerObject.h"
#include "conf/ConfigManager.h"

ContainerObjectsMap::ContainerObjectsMap() {
	operationMode = NORMAL_LOAD;
	containerObjects.setNoDuplicateInsertPlan();

	oids = nullptr;
	unloadTask = nullptr;
	container = nullptr;
	containerLock = nullptr;
}

ContainerObjectsMap::ContainerObjectsMap(const ContainerObjectsMap& c) {
	operationMode = NORMAL_LOAD;
	containerObjects.setNoDuplicateInsertPlan();

	oids = nullptr;

	copyData(c);
}

ContainerObjectsMap::~ContainerObjectsMap() {
	if (oids != nullptr) {
		delete oids;
		oids = nullptr;
	}

	cancelUnloadTask();
}

void ContainerObjectsMap::copyData(const ContainerObjectsMap& c) {
	operationMode = c.operationMode;
	containerObjects = c.containerObjects;
	lastAccess = c.lastAccess;

	if (c.oids == nullptr) {
		if (oids != nullptr)
			delete oids;

		oids = nullptr;
	} else {
		oids = new VectorMap<uint64, uint64>(*c.oids);
	}

	unloadTask = nullptr;
	container = nullptr;
	containerLock = nullptr;
}

ContainerObjectsMap& ContainerObjectsMap::operator=(const ContainerObjectsMap& c) {
	if (this == &c)
		return *this;

	invalidateMovementCount();
	copyData(c);

	return *this;
}

void ContainerObjectsMap::loadObjects() {
	lastAccess.updateToCurrentTime();

	if (oids == nullptr)
		return;

	Locker locker(containerLock);

	WMB();

	if (oids == nullptr)
		return;

	VectorMap<uint64, uint64> oidsCopy = *oids;
	const auto size = oidsCopy.size();

	for (int i = 0; i < oidsCopy.size(); ++i) {
		uint64 oid = oidsCopy.elementAt(i).getKey();

		Reference<SceneObject*> object = Core::getObjectBroker()->lookUp(oid).castTo<SceneObject*>();

		if (object != nullptr)
			containerObjects.put(oid, object);
	}

	delete oids;
	oids = nullptr;
	invalidateMovementCount();

	if (operationMode == DELAYED_LOAD) {
		scheduleContainerUnload();
	}

	ManagedReference<SceneObject*> sceno = container.get();

	if (sceno != nullptr) {
		const auto name = sceno->getLoggingName() + " OnContainerLoadedLambda" + String::valueOf(size);

		Core::getTaskManager()->executeTask([sceno] () {
			if (sceno->getZoneServer()->isServerShuttingDown())
				return;

			sceno->onContainerLoaded();
		}, name.toCharArray(), "slowQueue");
	}
}

void ContainerObjectsMap::scheduleContainerUnload() {
	if (!ConfigManager::instance()->shouldUnloadContainers())
		return;

	uint64 delay = 1800000 + System::random(1800000); // 30 - 60 minutes

	if (unloadTask != nullptr) {
		if (unloadTask->isScheduled()) {
			unloadTask->reschedule(delay);
		} else {
			unloadTask->schedule(delay);
		}
	} else {
		unloadTask = new UnloadContainerTask(container.get());
		unloadTask->schedule(delay);
	}
}

void ContainerObjectsMap::unloadObjects() {
	Locker locker(containerLock);

	auto vector = new VectorMap<uint64, uint64>();

	auto parent = container.get();
	auto zone = parent->getZone();

	Vector<ManagedReference<SceneObject*> > containerCopy;

	for (int i = 0; i < containerObjects.size(); i++) {
		SceneObject* obj = containerObjects.get(i);

		if (obj != nullptr) {
			uint64 oid = obj->getObjectID();
			vector->put(oid, oid);
			containerCopy.add(obj);
		}
	}

	if (!oids.compareAndSet(nullptr, vector)) {
		delete vector;
	}

	containerObjects.removeAll();
	invalidateMovementCount();

	unloadTask = nullptr;

	locker.release();

	if (!parent->isCellObject())
		return;

	for (int i = 0; i < containerCopy.size(); i++) {
		SceneObject* obj = containerCopy.get(i);

		if (obj != nullptr) {
			Locker olocker(obj);
			parent->broadcastDestroy(obj, true);

			if (zone != nullptr)
				obj->removeObjectFromZone(zone, parent);
		}
	}
}

void ContainerObjectsMap::notifyLoadFromDatabase() {

}

bool ContainerObjectsMap::toBinaryStream(ObjectOutputStream* stream) {
#ifndef ODB_SERIALIZATION
	Locker locker(containerLock);
#endif

	if (oids != nullptr)
		return oids->toBinaryStream(stream);
	else
		return containerObjects.toBinaryStream(stream);
}

bool ContainerObjectsMap::parseFromBinaryStream(ObjectInputStream* stream) {
	invalidateMovementCount();
	switch (operationMode) {
	case NORMAL_LOAD:
		return containerObjects.parseFromBinaryStream(stream);
	case DELAYED_LOAD:
		if (oids == nullptr) {
			auto vector = new VectorMap<uint64, uint64>();
			bool res = vector->parseFromBinaryStream(stream);

			if (!oids.compareAndSet(nullptr, vector)) {
				delete vector;
			}

			return true;
		}
	default:
		return containerObjects.parseFromBinaryStream(stream);
	}

	return false;
}

void ContainerObjectsMap::setContainer(SceneObject* obj) {
	container = obj;
	containerLock = obj->getContainerLock();

	if (operationMode == DELAYED_LOAD && oids == nullptr) {
		scheduleContainerUnload();
	}
}

const VectorMap<uint64, ManagedReference<SceneObject*> >* ContainerObjectsMap::getContainerObjects() {
	loadObjects();

	return &containerObjects;
}

ManagedReference<SceneObject*> ContainerObjectsMap::get(int index) {
	loadObjects();

	ReadLocker locker(containerLock);

	return containerObjects.get(index);
}

ManagedReference<SceneObject*> ContainerObjectsMap::get(uint64 oid) {
	loadObjects();

	ReadLocker locker(containerLock);

	return containerObjects.get(oid);
}

int ContainerObjectsMap::put(uint64 oid, SceneObject* object) {
	loadObjects();

	Locker locker(containerLock);

	const int index = containerObjects.put(oid, object);
	if (index != -1)
		invalidateMovementCount();

	return index;
}

void ContainerObjectsMap::removeElementAt(int index) {
	Locker locker(containerLock);

	if (oids != nullptr)
		oids->removeElementAt(index);
	else
		containerObjects.removeElementAt(index);

	invalidateMovementCount();
}

int ContainerObjectsMap::size() {
	loadObjects();

	ReadLocker locker(containerLock);

	return containerObjects.size();
}

bool ContainerObjectsMap::contains(uint64 oid) const {
	ReadLocker locker(containerLock);

	if (oids != nullptr)
		return oids->contains(oid);
	else
		return containerObjects.contains(oid);
}

void ContainerObjectsMap::removeAll() {
	Locker locker(containerLock);

	if (oids != nullptr)
		oids->removeAll();
	else
		containerObjects.removeAll();

	invalidateMovementCount();
}

bool ContainerObjectsMap::drop(uint64 oid) {
	Locker locker(containerLock);

	const bool removed = oids != nullptr ? oids->drop(oid) : containerObjects.drop(oid);
	if (removed)
		invalidateMovementCount();

	return removed;
}

namespace {
constexpr uint64 generationStep = uint64(1) << 32;
constexpr int maxMovementDepth = 100; // Same limit as updateSavedRootParentRecursive.
}

// Called under the changed map's write lock. Never take an ancestor's lock or
// load an unloaded parent here. The old and new maps invalidate independently.
void ContainerObjectsMap::invalidateMovementCount() {
	auto map = this;
	Reference<SceneObject*> current;
	for (int depth = 0; depth <= maxMovementDepth; ++depth) {
		auto state = map->movementCount.load();
		if (state == 0)
			return; // No cached ancestor can have counted through an unvisited map.

		uint64 next;
		do {
			next = (state & ~(generationStep - 1)) + generationStep;
			if (next == 0)
				next = generationStep;
		} while (!map->movementCount.compare_exchange_weak(state, next));

		if (current == nullptr)
			current = container.WeakReference<SceneObject*>::get();
		if (current == nullptr)
			return;

		current = current->getParent().WeakReference<SceneObject*>::get();
		if (current == nullptr)
			return;
		map = current->getContainerObjectsMap();
	}
}

int ContainerObjectsMap::getMovementCount() {
	// A transfer during a traversal must not publish the pre-transfer snapshot.
	// Retry once, then leave the cache cold under sustained changes.
	for (int attempt = 0; ; ++attempt) {
		auto state = movementCount.load();
		if (state == 0 && movementCount.compare_exchange_strong(state, generationStep))
			state = generationStep;

		const auto encoded = static_cast<uint32>(state);
		if (encoded != 0)
			return static_cast<int>(encoded - 1);

		bool cacheable = true;
		const int count = countForMovement(cacheable, 0);
		if (!cacheable || movementCount.compare_exchange_strong(state, state + uint64(count) + 1))
			return count;
		if (attempt == 1)
			return count;
	}
}

int ContainerObjectsMap::countForMovement(bool& cacheable, int depth) {
	// Copy strong references under one read lock, then recurse without it.
	// Pairing size() and get(i) under separate locks can race with a removal.
	// Keep delayed-load containers on their usual access/unload schedule.
	if (hasDelayedLoadOperationMode())
		cacheable = false;

	VectorMap<uint64, ManagedReference<SceneObject*>> children;
	{
		ReadLocker lock(containerLock);
		if (oids == nullptr && !hasDelayedLoadOperationMode()) {
			if (containerObjects.isEmpty())
				return 0;
			children = containerObjects;
		} else {
			lock.release();
			Locker write(containerLock);
			loadObjects();
			children = containerObjects;
		}
	}

	auto owner = container.WeakReference<SceneObject*>::get();
	if (owner == nullptr)
		cacheable = false;

	int count = 0;
	for (int i = 0; i < children.size(); ++i) {
		const auto& child = children.get(i);
		if (child == nullptr)
			continue;

		++count;
		// Mirror the crafting exclusion and FactoryCrate's virtual zero count.
		if (child->isCraftingTool() || child->isFactoryCrate())
			continue;

		if (depth == maxMovementDepth) {
			cacheable = false;
			count += child->getCountableObjectsRecursive();
			continue;
		}

		auto nested = child->getContainerObjectsMap();
		if (nested->movementCount.load() == 0) {
			uint64 unseen = 0;
			nested->movementCount.compare_exchange_strong(unseen, generationStep);
		}
		if (child->getParent().WeakReference<SceneObject*>::get() != owner && !child->resolveInventoryParent(owner))
			cacheable = false;

		count += nested->countForMovement(cacheable, depth + 1);
	}

	return count;
}

void ContainerObjectsMap::cancelUnloadTask() {
	if (unloadTask != nullptr) {
		if (Core::getTaskManager())
			unloadTask->cancel();

		unloadTask = nullptr;
	}
}

void server::zone::objects::scene::to_json(nlohmann::json& j, const server::zone::objects::scene::ContainerObjectsMap& map) {
	auto oids = map.getOids();

	if (oids != nullptr)
		j = *oids;
	else
		j = *map.getContainerObjects();
}
