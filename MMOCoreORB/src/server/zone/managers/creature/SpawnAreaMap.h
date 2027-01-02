/*
 * SpawnAreaMap.h
 *
 *  Created on: Nov 2, 2010
 *      Author: da
 */

#ifndef SPAWNAREAMAP_H_
#define SPAWNAREAMAP_H_

#include "server/zone/objects/region/SpawnArea.h"
#include "server/zone/Zone.h"
#include <mutex>

class SpawnAreaMap : public Object, public Logger {
	using Areas = VectorMap<uint32, ManagedReference<SpawnArea*>>;

	// All changes to the sorted map go through this class so the cached
	// first match (including a miss) is invalidated in the same critical section.
	mutable std::mutex guard;
	Areas areas;
	Vector<ManagedReference<SpawnArea*>> noSpawnAreas;
	Reference<SpawnArea*> worldArea;
	uint64 cachedVersion = 0;

	void invalidate() {
		cachedVersion = 0;
		worldArea = nullptr;
	}

public:
	SpawnAreaMap() : Logger("SpawnAreaMap") {
		areas.setAllowDuplicateInsertPlan();
	}

	SpawnAreaMap(const SpawnAreaMap& other) : SpawnAreaMap() {
		*this = other;
	}

	SpawnAreaMap& operator=(const SpawnAreaMap& other);
	void unloadMap();

	void addSpawnArea(uint32 spawnHash, ManagedReference<SpawnArea*> area) {
		std::lock_guard<std::mutex> lock(guard);
		areas.put(spawnHash, area);
		invalidate();
	}

	void addNoSpawnArea(ManagedReference<SpawnArea*> area) {
		std::lock_guard<std::mutex> lock(guard);
		noSpawnAreas.add(area);
	}

	ManagedReference<SpawnArea*> get(uint32 spawnHash) {
		std::lock_guard<std::mutex> lock(guard);
		return areas.get(spawnHash);
	}

	Reference<SpawnArea*> getWorldSpawnArea();
	static void updateAreaFlags(uint32& current, uint32 flags);

	bool toBinaryStream(ObjectOutputStream* stream) {
		std::lock_guard<std::mutex> lock(guard);
		return areas.toBinaryStream(stream);
	}

	bool parseFromBinaryStream(ObjectInputStream* stream) {
		// Object lookups during deserialization may reenter the zone.
		Areas parsed;
		parsed.setAllowDuplicateInsertPlan();
		if (!parsed.parseFromBinaryStream(stream))
			return false;

		Areas removed;
		std::lock_guard<std::mutex> lock(guard);
		invalidate();
		removed = std::move(areas);
		areas = std::move(parsed);
		return true;
	}
};

#endif /* SPAWNAREAMAP_H_ */
