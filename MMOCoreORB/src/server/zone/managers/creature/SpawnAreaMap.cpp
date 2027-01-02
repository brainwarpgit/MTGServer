/*
 * SpawnAreaMap.cpp
 *
 *  Created on: 12/08/2011
 *      Author: TheAnswer
 */

#include "SpawnAreaMap.h"
#include <atomic>

namespace {
// Flags can be assigned before an area belongs to a zone. Only a change
// of world membership forces a new scan, once per map. Warm lookups take
// only the local map lock. Cold scans and flag writes share the flags lock.
std::atomic<uint64> worldFlagVersion{1};
std::mutex flagsGuard;
}

void SpawnAreaMap::updateAreaFlags(uint32& current, uint32 flags) {
	std::lock_guard<std::mutex> lock(flagsGuard);
	const bool changed = (current ^ flags) & ActiveArea::WORLDSPAWNAREA;
	current = flags;
	if (changed)
		worldFlagVersion.fetch_add(1, std::memory_order_release);
}

SpawnAreaMap& SpawnAreaMap::operator=(const SpawnAreaMap& other) {
	if (this != &other) {
		std::unique_lock<std::mutex> dest(guard, std::defer_lock);
		std::unique_lock<std::mutex> source(other.guard, std::defer_lock);
		std::lock(dest, source);
		invalidate();
		areas = other.areas;
		noSpawnAreas = other.noSpawnAreas;
	}
	return *this;
}

Reference<SpawnArea*> SpawnAreaMap::getWorldSpawnArea() {
	std::lock_guard<std::mutex> lock(guard);
	if (cachedVersion == worldFlagVersion.load(std::memory_order_acquire))
		return worldArea;

	std::lock_guard<std::mutex> flagsLock(flagsGuard);
	worldArea = nullptr;
	for (int i = 0; i < areas.size(); ++i) {
		auto& area = areas.get(i);
		if (area != nullptr && area->isWorldSpawnArea()) {
			worldArea = area;
			break;
		}
	}
	cachedVersion = worldFlagVersion.load(std::memory_order_relaxed);
	return worldArea;
}

void SpawnAreaMap::unloadMap() {
	Areas removed;
	{
		std::lock_guard<std::mutex> lock(guard);
		invalidate();
		noSpawnAreas.removeAll();
		removed = std::move(areas);
		areas.setAllowDuplicateInsertPlan();
	}

	// Destruction can call back into the zone. Never hold the map lock here.
	for (int i = 0; i < removed.size(); ++i) {
		auto& area = removed.get(i);
		if (area != nullptr) {
			Locker locker(area);
			area->destroyObjectFromWorld(false);
		}
	}
}
