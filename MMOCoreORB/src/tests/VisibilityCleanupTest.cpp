#include "gtest/gtest.h"
#include "server/zone/objects/creature/CreatureObject.h"
#include "server/zone/ZoneServer.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <vector>

namespace {
using server::zone::objects::creature::CreatureObject;

// Capture disappearance notifications without loading world components.
class CleanupImplementation final : public CreatureObjectImplementation {
public:
	using CreatureObjectImplementation::_setStub;
	int disappeared = 0;
	void notifyDissapear(TreeEntry*) override { ++disappeared; }
};

class CleanupCreature final : public CreatureObject {
public:
	CleanupCreature() : CreatureObject(DummyConstructorParameter::instance()) {
		auto impl = new CleanupImplementation();
		_setImplementation(impl);
		impl->_setStub(this);
	}
};

struct VisibleCreatures {
	std::vector<Reference<CreatureObject*>> entries;

	CreatureObject* add(float x, float z = 0) {
		Reference<CreatureObject*> entry = new CleanupCreature();
		entry->_setObjectID(10000 + entries.size());
		entry->initializeContainerObjectsMap();
		entry->initializePosition(x, z, 0);
		if (!entries.empty()) {
			auto first = entries.front().get();
			first->getCloseObjects()->put(entry.get());
			entry->getCloseObjects()->put(first);
		}
		entries.emplace_back(entry);
		return entry.get();
	}

	~VisibleCreatures() {
		for (auto& entry : entries)
			entry->removeInRangeObjects();
	}
};

TEST(VisibilityCleanup, KeepsNearbyAndExtendedRangesAndDropsBothSidesAtTheBoundary) {
	VisibleCreatures group;
	auto owner = group.add(0);
	const auto radius = ZoneServer::CLOSEOBJECTRANGE;
	auto below = group.add(radius - 0.5f, 500);
	auto boundary = group.add(radius);
	auto beyond = group.add(radius + 1);
	auto large = group.add(radius + 20);
	large->setRadius(radius);
	auto mission = group.add(radius + 300);
	owner->addSpaceMissionObject(9876, mission->getObjectID(), false);
	owner->removeOutOfRangeObjects();
	EXPECT_EQ(2, static_cast<CleanupImplementation*>(owner->_getImplementationForRead())->disappeared);
	for (auto entry : {below, large, mission}) {
		EXPECT_TRUE(owner->getCloseObjects()->contains(entry));
		EXPECT_TRUE(entry->getCloseObjects()->contains(owner));
	}
	for (auto entry : {boundary, beyond}) {
		EXPECT_FALSE(owner->getCloseObjects()->contains(entry));
		EXPECT_FALSE(entry->getCloseObjects()->contains(owner));
	}
}

TEST(ServerBenchmarks, DISABLED_VisibilityCleanup) {
	using namespace std::chrono;
	for (int count : {8, 128, 512}) {
		VisibleCreatures group;
		auto owner = group.add(0);
		for (int i = 0; i < count; ++i)
			group.add(1.f + i % 180);
		const int repeats = 16384 / count;
		std::array<double, 11> timings;
		for (int trial = -1; trial < static_cast<int>(timings.size()); ++trial) {
			auto start = steady_clock::now();
			for (int i = 0; i < repeats; ++i)
				owner->removeOutOfRangeObjects();
			auto elapsed = duration<double, std::nano>(steady_clock::now() - start).count();
			ASSERT_EQ(count, owner->getCloseObjects()->size());
			if (trial >= 0)
				timings[trial] = elapsed / repeats;
		}
		std::sort(timings.begin(), timings.end());
		std::printf("Visibility cleanup %d median %.2f ns/op\n", count, timings[5]);
	}
}
} // namespace
