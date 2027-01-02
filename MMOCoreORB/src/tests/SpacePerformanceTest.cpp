#include "gtest/gtest.h"
#include "server/zone/Octree.h"
#include "server/zone/objects/creature/CreatureObject.h"
#include "server/zone/objects/ship/ShipObject.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <vector>

namespace {
using server::zone::CloseObjectsVector;
using server::zone::Octree;
using server::zone::TreeEntry;

struct SpaceGrid {
	Octree tree{-8192, -8192, -8192, 8192, 8192, 8192};
	std::vector<Reference<TreeEntry*>> entries;

	TreeEntry* add(float x, float y, float z, float radius = 1.f) {
		Reference<TreeEntry*> entry = new TreeEntry();
		entry->_setObjectID(entries.size() + 1);
		entry->initializePosition(x, z, y);
		entry->setRadius(radius);
		tree.insert(entry);
		entries.emplace_back(entry);
		return entry.get();
	}

	explicit SpaceGrid(int side) {
		float step = 16384.f / side;
		for (float x = -8192.f + step / 2; x < 8192.f; x += step)
			for (float y = -8192.f + step / 2; y < 8192.f; y += step)
				for (float z = -8192.f + step / 2; z < 8192.f; z += step)
					add(x, y, z);
	}

	~SpaceGrid() {
		for (auto& entry : entries) {
			if (entry->getCloseObjects() != nullptr)
				entry->removeInRangeObjects();
			if (entry->getNode() != nullptr)
				tree.remove(entry);
		}
	}

	void verify(float x, float y, float z, float range = -1.f) {
		SCOPED_TRACE(::testing::Message() << x << ", " << y << ", " << z << " range " << range);
		SortedVector<TreeEntry*> raw;
		SortedVector<ManagedReference<TreeEntry*>> managed;
		int rawCount = range < 0.f ? tree.inRange(x, y, z, raw) : tree.inRange(x, y, z, range, raw);
		int managedCount = range < 0.f ? tree.inRange(x, y, z, managed) : tree.inRange(x, y, z, range, managed);
		int expected = 0;
		for (auto& entry : entries) {
			float dx = entry->getPositionX() - x;
			float dy = entry->getPositionY() - y;
			float dz = entry->getPositionZ() - z;
			float r = range < 0.f ? entry->getRadius() : range;
			if (dx * dx + dy * dy + dz * dz < r * r) {
				++expected;
				EXPECT_TRUE(raw.contains(entry.get()));
				EXPECT_TRUE(managed.contains(entry.get()));
			}
		}
		EXPECT_EQ(expected, rawCount);
		EXPECT_EQ(expected, managedCount);
		EXPECT_EQ(expected, raw.size());
		EXPECT_EQ(expected, managed.size());
	}
};

TEST(SpacePerformance, QueriesMatchExhaustiveSearch) {
	SpaceGrid grid(8);
	for (float x : {-7168.f, 7168.f})
		for (float y : {-7168.f, 7168.f})
			for (float z : {-7168.f, 7168.f}) {
				grid.verify(x, y, z, 2048.f);
				grid.verify(x, y, z, 3072.f);
				grid.verify(x, y, z);
			}

	grid.add(-6656, -4096, 0, 0);
	grid.add(-8192, 8192, -8192);
	grid.add(0, 0, 0);
	grid.verify(-6656, -4096, 0, 1.f);
	grid.verify(-8192, 8192, -8192, 1.f);
	grid.verify(0, 0, 0);
	grid.verify(0, 0, 0, 32768.f);
}

TEST(SpacePerformance, ExtentsAcrossDividersAndZoneEdges) {
	SpaceGrid grid(1);
	// This entry predates the first subdivision. Its radius crosses X=0.
	grid.add(1, -6500, 6100, 4);
	for (int i = 0; i < 24; ++i)
		grid.add(1000 + i, -5000, 7000);
	grid.verify(-1, -6500, 6100);

	auto mover = grid.add(3000, -6000, 4500, 4);
	mover->setPosition(1, 4500, -6000);
	ASSERT_TRUE(grid.tree.update(mover));
	grid.verify(-1, -6000, 4500);
	mover->setPosition(-8192, -8192, 8192);
	ASSERT_TRUE(grid.tree.update(mover));
	grid.verify(-8192, 8192, -8192);
	grid.verify(-8192, 8192, -8192, 1.f);

	// Straddling a divider or touching a zone edge must not leave the
	// entry permanently in the root after returning to open space.
	mover->setPosition(3000, 4500, -6000);
	ASSERT_TRUE(grid.tree.update(mover));
	ASSERT_NE(nullptr, mover->getNode());
	EXPECT_FALSE(mover->isBounding());
	grid.verify(3000, -6000, 4500, 1.f);
}

TEST(SpacePerformance, OverlappingZoneFacesRemainQueryable) {
	SpaceGrid grid(8);
	for (float sign : {-1.f, 1.f}) {
		auto x = grid.add(sign * 8191, -6000, -4500, 4);
		auto y = grid.add(-6000, sign * 8191, -4500, 4);
		auto z = grid.add(-6000, -4500, sign * 8191, 4);
		grid.verify(sign * 8192, -6000, -4500);
		grid.verify(-6000, sign * 8192, -4500);
		grid.verify(-6000, -4500, sign * 8192);

		for (auto entry : {x, y, z}) {
			ASSERT_TRUE(grid.tree.update(entry));
			EXPECT_TRUE(entry->isBounding());
		}
		grid.verify(sign * 8192, -6000, -4500);
		grid.verify(-6000, sign * 8192, -4500);
		grid.verify(-6000, -4500, sign * 8192);
	}
}

TEST(SpacePerformance, AdjacentStaleEntriesAreRemovedOnBothSides) {
	SpaceGrid grid(8);
	auto mover = grid.add(-7200, -7200, -7200);
	auto first = grid.add(-7210, -7200, -7200);
	auto second = grid.add(-7220, -7200, -7200);
	for (auto entry : {mover, first, second})
		entry->setCloseObjects(new CloseObjectsVector());

	grid.tree.safeInRange(mover, 192.f);
	ASSERT_TRUE(mover->getCloseObjects()->contains(first));
	ASSERT_TRUE(mover->getCloseObjects()->contains(second));
	mover->setPosition(7000, 7000, 7000);
	ASSERT_TRUE(grid.tree.update(mover));
	grid.tree.inRange(mover, 192.f);
	for (auto entry : {first, second}) {
		EXPECT_FALSE(mover->getCloseObjects()->contains(entry));
		EXPECT_FALSE(entry->getCloseObjects()->contains(mover));
	}
}

TEST(SpacePerformance, LocalVisibilityInEveryOctant) {
	SpaceGrid grid(8);
	for (float x : {-7168.f, 7168.f})
		for (float y : {-7168.f, 7168.f})
			for (float z : {-7168.f, 7168.f}) {
				auto mover = grid.add(x, y, z);
				auto other = grid.add(x + 25, y, z);
				mover->setCloseObjects(new CloseObjectsVector());
				other->setCloseObjects(new CloseObjectsVector());
				grid.tree.safeInRange(mover, 192.f);
				EXPECT_TRUE(mover->getCloseObjects()->contains(other));
				EXPECT_TRUE(other->getCloseObjects()->contains(mover));
			}
}

struct PilotShip {
	Reference<ShipObject*> ship = new ShipObject();
	Reference<CreatureObject*> pilot = new CreatureObject();

	PilotShip() {
		ship->_setObjectID(50000);
		ship->initializeContainerObjectsMap();
		ship->initializePosition(0, 0, 0);
		ship->setCloseObjects(nullptr);
		pilot->_setObjectID(50001);
		pilot->initializeContainerObjectsMap();
		ship->getSlottedObjects()->put("ship_pilot", pilot.get());
	}
};

TEST(SpacePerformance, LongRangeHonorsBothDirections) {
	PilotShip player;
	SpaceGrid grid(8);
	auto mission = grid.add(7100, 7100, 7100);
	auto distant = grid.add(-7100, -7100, -7100, 13000);
	auto ordinary = grid.add(7000, 7000, 7000);
	for (auto entry : {mission, distant, ordinary})
		entry->setCloseObjects(new CloseObjectsVector());
	player.pilot->addSpaceMissionObject(50001, mission->getObjectID(), false);
	grid.tree.safeInRange(player.ship, 32768.f);
	EXPECT_TRUE(mission->getCloseObjects()->contains(player.ship.get()));
	EXPECT_TRUE(distant->getCloseObjects()->contains(player.ship.get()));
	EXPECT_FALSE(ordinary->getCloseObjects()->contains(player.ship.get()));

	mission->removeInRangeObject(player.ship, false);
	player.pilot->removeSpaceMissionObject(50001, mission->getObjectID(), false);
	player.pilot->addSpaceMissionObject(50001, ordinary->getObjectID(), false);
	grid.tree.safeInRange(player.ship, 32768.f);
	EXPECT_FALSE(mission->getCloseObjects()->contains(player.ship.get()));
	EXPECT_TRUE(ordinary->getCloseObjects()->contains(player.ship.get()));
}

template<typename Operation>
void timeSpaceQueries(const char* name, int count, Operation query) {
	using Clock = std::chrono::steady_clock;
	std::array<double, 11> samples;
	int checksum = 0;
	for (auto& sample : samples) {
		auto start = Clock::now();
		for (int i = 0; i < count; ++i)
			checksum += query(i);
		sample = std::chrono::duration<double, std::nano>(Clock::now() - start).count() / count;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Space %s %.1f ns/query checksum %d\n", name, samples[samples.size() / 2], checksum);
}

TEST(ServerBenchmarks, DISABLED_SpaceQueries) {
	SpaceGrid grid(16);
	PilotShip player;
	for (int i = 0; i < 4096; i += 503)
		player.pilot->addSpaceMissionObject(50001, grid.entries[i]->getObjectID(), false);

	timeSpaceQueries("raw", 512, [&](int i) {
		auto& entry = grid.entries[(i * 79) % 4096];
		SortedVector<TreeEntry*> matches;
		return grid.tree.inRange(entry->getPositionX(), entry->getPositionY(), entry->getPositionZ(), 2048.f, matches);
	});
	timeSpaceQueries("managed", 512, [&](int i) {
		auto& entry = grid.entries[(i * 79) % 4096];
		SortedVector<ManagedReference<TreeEntry*>> matches;
		return grid.tree.inRange(entry->getPositionX(), entry->getPositionY(), entry->getPositionZ(), 2048.f, matches);
	});
	timeSpaceQueries("local", 512, [&](int i) {
		auto& entry = grid.entries[(i * 79) % 4096];
		player.ship->initializePosition(entry->getPositionX(), entry->getPositionZ(), entry->getPositionY());
		grid.tree.safeInRange(player.ship, 2048.f);
		return 1;
	});
	timeSpaceQueries("full", 16, [&](int i) {
		grid.tree.safeInRange(player.ship, 32768.f);
		return 1;
	});

	// Simulate 512 ships crossing the X divider before resuming local scans.
	for (int i = 0; i < 512; ++i) {
		auto& entry = grid.entries[i];
		auto position = entry->getPosition();
		entry->setPosition(0, position.getZ(), position.getY());
		ASSERT_TRUE(grid.tree.update(entry));
		entry->setPosition(position);
		ASSERT_TRUE(grid.tree.update(entry));
	}
	timeSpaceQueries("after-crossing", 512, [&](int i) {
		auto& entry = grid.entries[(i * 79) % 4096];
		SortedVector<TreeEntry*> matches;
		return grid.tree.inRange(entry->getPositionX(), entry->getPositionY(), entry->getPositionZ(), 2048.f, matches);
	});
}
}
