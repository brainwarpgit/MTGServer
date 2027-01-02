#include "gtest/gtest.h"
#include "server/zone/Octree.h"
#include "server/zone/objects/creature/CreatureObject.h"
#include "server/zone/objects/creature/variables/MissionRangeIndex.h"
#include "server/zone/objects/ship/ShipObject.h"
#include "server/zone/packets/creature/CreatureObjectDeltaMessage4.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <memory>
#include <thread>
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

TEST(SpacePerformance, KnownNeighborsAreMatchedByPointerAcrossRepeatedScans) {
	SpaceGrid grid(1);
	auto mover = grid.entries.front().get();
	mover->setCloseObjects(new CloseObjectsVector());

	for (int i = 0; i < 96; ++i) {
		auto entry = grid.add(10 + i, 20, 30);
		entry->setCloseObjects(new CloseObjectsVector());
		// Distinct objects may have the same numeric ID. Alternate known
		// and newly arrived entries so an ID lookup would skip half.
		entry->_setObjectID(100 + i / 2);
		if (i % 2 == 0) {
			mover->addInRangeObject(entry, false);
			entry->addInRangeObject(mover, false);
		}
	}

	for (float distance : {2048.f, 32768.f}) {
		grid.tree.safeInRange(mover, distance);
		ASSERT_EQ(int(grid.entries.size()), mover->getCloseObjects()->size());
		for (auto& entry : grid.entries) {
			EXPECT_TRUE(mover->getCloseObjects()->contains(entry));
			EXPECT_TRUE(entry->getCloseObjects()->contains(mover));
		}
	}
}

TEST(SpacePerformance, FullScanAcrossCandidateBlocksKeepsEveryNewNeighbor) {
	SpaceGrid grid(1);
	auto mover = grid.entries.front().get();
	mover->setCloseObjects(new CloseObjectsVector());
	auto nearby = mover->getCloseObjects();
	for (int i = 0; i < 1152; ++i) {
		auto entry = grid.add(32 + i % 32, 32 + i / 32, 32);
		if (i % 16 == 0)
			nearby->put(entry);
	}
	ASSERT_EQ(72, nearby->size());
	for (int pass = 0; pass < 2; ++pass) {
		grid.tree.safeInRange(mover, 32768.f);
		ASSERT_EQ(int(grid.entries.size()), nearby->size());
		for (const auto& entry : grid.entries)
			ASSERT_TRUE(nearby->contains(entry));
	}
}

TEST(SpacePerformance, CallbackCanRemoveCurrentAndUpcomingEntries) {
	class Observer : public TreeEntry {
	public:
		Observer() : TreeEntry(DummyConstructorParameter::instance()) {}
	};

	class RemovingListener : public server::zone::TreeEntryImplementation {
		Octree& tree;
		TreeEntry* one;
		TreeEntry* two;
	public:
		using TreeEntryImplementation::_setStub;
		int calls = 0;
		int activeRefs = 0;
		int upcomingRefs = 0;

		RemovingListener(Octree& tree, TreeEntry* one, TreeEntry* two)
			: tree(tree), one(one), two(two) {
			_initializeImplementation();
		}

		void notifyInsert(TreeEntry* entry) override {
			removeInRangeObject(entry, false);
			if (++calls == 1) {
				auto later = entry == one ? two : one;
				tree.remove(entry);
				tree.remove(later);
				activeRefs = entry->getReferenceCount();
				upcomingRefs = later->getReferenceCount();
			}
		}
	};

	SpaceGrid grid(1);
	auto one = grid.entries.front().get();
	auto two = grid.add(10, 10, 10);
	for (auto entry : {one, two})
		entry->setCloseObjects(new CloseObjectsVector());

	Reference<TreeEntry*> mover = new Observer();
	auto listener = new RemovingListener(grid.tree, one, two);
	mover->_setImplementation(listener);
	listener->_setStub(mover);
	mover->_setObjectID(10001);
	mover->initializePosition(0, 0, 0);
	mover->setCloseObjects(new CloseObjectsVector());

	grid.tree.safeInRange(mover, 2048.f);
	EXPECT_EQ(2, listener->calls);
	for (auto target : {one, two}) {
		EXPECT_EQ(nullptr, target->getNode());
		EXPECT_GT(listener->activeRefs, target->getReferenceCount());
		EXPECT_GT(listener->upcomingRefs, target->getReferenceCount());
		EXPECT_TRUE(target->getCloseObjects()->contains(mover));
	}
}

TEST(SpacePerformance, MissionRangeTracksUnsortedTargetsOwnersAndCleanup) {
	PilotShip player;
	auto pilot = player.pilot.get();
	pilot->addSpaceMissionObject(3, 900, false);
	pilot->addSpaceMissionObject(4, 300, false);
	pilot->addSpaceMissionObject(1, 600, false);
	for (auto id : {300, 600, 900}) {
		EXPECT_TRUE(pilot->isMissionRangeObject(id));
		EXPECT_FLOAT_EQ(32768.f, pilot->getOutOfRangeDistance(id));
	}
	EXPECT_FALSE(pilot->isMissionRangeObject(0));
	pilot->removeSpaceMissionObject(2, 600, false);
	EXPECT_TRUE(pilot->isMissionRangeObject(600));

	pilot->addSpaceMissionObject(2, 600, false);
	pilot->removeSpaceMissionObject(1, 600, false);
	EXPECT_TRUE(pilot->isMissionRangeObject(600));
	pilot->removeSpaceMissionObject(2, 600, false);
	EXPECT_FALSE(pilot->isMissionRangeObject(600));

	pilot->removeAllSpaceMissionObjects(false);
	EXPECT_FALSE(pilot->isMissionRangeObject(300));
	EXPECT_FALSE(pilot->isMissionRangeObject(900));
	EXPECT_FLOAT_EQ(2048.f, player.ship->getOutOfRangeDistance(900));
}

class PilotStub : public CreatureObject {
public:
	PilotStub() : CreatureObject(DummyConstructorParameter::instance()) {}
};

TEST(SpacePerformance, MissionNotificationsSeeUpdatedRangeEvenWhenClearingDuringSend) {
	class Capture : public CreatureObjectImplementation {
	public:
		using CreatureObjectImplementation::_setStub;
		int sends = 0;
		void sendMessage(BasePacket* message) override {
			std::unique_ptr<BasePacket> packet(message);
			++sends;
			EXPECT_EQ(sends == 1, isMissionRangeObject(123));
			if (sends == 1)
				removeAllSpaceMissionObjects(false);
		}
	};

	Reference<CreatureObject*> pilot = new PilotStub();
	auto capture = new Capture();
	pilot->_setImplementation(capture);
	capture->_setStub(pilot);
	pilot->_setObjectID(50001);
	pilot->initializeContainerObjectsMap();
	pilot->addSpaceMissionObject(1, 123, true);
	EXPECT_EQ(0, pilot->getSpaceMissionObjects()->size());
	EXPECT_FALSE(pilot->isMissionRangeObject(123));
	pilot->addSpaceMissionObject(1, 123, false);
	pilot->removeSpaceMissionObject(1, 123, true);
	EXPECT_EQ(2, capture->sends);
	EXPECT_FALSE(pilot->isMissionRangeObject(123));
}

TEST(SpacePerformance, MissionCleanupSendsOneClearWhenRequested) {
	class Capture : public CreatureObjectImplementation {
	public:
		using CreatureObjectImplementation::_setStub;
		int sends = 0;
		std::unique_ptr<BasePacket> sent;
		void sendMessage(BasePacket* message) override {
			++sends;
			sent.reset(message);
			EXPECT_FALSE(isMissionRangeObject(123));
		}
	};

	Reference<CreatureObject*> pilot = new PilotStub();
	auto capture = new Capture();
	pilot->_setImplementation(capture);
	capture->_setStub(pilot);
	pilot->_setObjectID(50001);
	pilot->initializeContainerObjectsMap();
	pilot->addSpaceMissionObject(1, 123, false);
	pilot->removeAllSpaceMissionObjects(false);
	EXPECT_EQ(0, capture->sends);

	pilot->addSpaceMissionObject(1, 123, false);
	auto counter = pilot->getSpaceMissionObjects()->getUpdateCounter();
	pilot->removeAllSpaceMissionObjects(true);
	ASSERT_EQ(1, capture->sends);
	ASSERT_NE(nullptr, capture->sent.get());
	EXPECT_EQ(0, pilot->getSpaceMissionObjects()->size());
	CreatureObjectDeltaMessage4 expected(pilot);
	expected.startUpdate(0x0D);
	expected.startList(1, counter + 1);
	expected.insertByte(2);
	expected.close();
	ASSERT_EQ(expected.size(), capture->sent->size());
	EXPECT_EQ(0, std::memcmp(expected.getBuffer(), capture->sent->getBuffer(), expected.size()));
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

TEST(ServerBenchmarks, DISABLED_SpaceNeighbors) {
	for (int n : {8, 64, 512}) {
		SpaceGrid grid(1);
		auto mover = grid.entries.front().get();
		mover->setCloseObjects(new CloseObjectsVector());
		for (int i = 1; i < n; ++i)
			grid.add(32 + i % 16, 32 + i / 16, 32);
		grid.tree.safeInRange(mover, 2048.f);
		ASSERT_EQ(n, mover->getCloseObjects()->size());
		timeSpaceQueries(n == 8 ? "warm-8" : n == 64 ? "warm-64" : "warm-512", 65536 / n, [&](int) {
			grid.tree.safeInRange(mover, 2048.f);
			return mover->getCloseObjects()->size();
		});
	}

	SpaceGrid grid(16);
	PilotShip player;
	player.ship->setCloseObjects(new CloseObjectsVector());
	for (const auto& entry : grid.entries)
		if (entry->isInRange(0, 0, 0, 2048.f))
			player.ship->getCloseObjects()->put(entry.get());
	ASSERT_EQ(32, player.ship->getCloseObjects()->size());
	timeSpaceQueries("warm-local", 512, [&](int) {
		grid.tree.safeInRange(player.ship, 2048.f);
		return player.ship->getCloseObjects()->size();
	});
	timeSpaceQueries("warm-full", 16, [&](int) {
		grid.tree.safeInRange(player.ship, 32768.f);
		return player.ship->getCloseObjects()->size();
	});
}

TEST(ServerBenchmarks, DISABLED_SpaceMissionLookup) {
	PilotShip player;
	for (const int count : {0, 9, 64}) {
		for (int i = 0; i < count; ++i)
			player.pilot->addSpaceMissionObject(i + 1, i * 503 + 1, false);
		timeSpaceQueries(count == 0 ? "missions-0" : count == 9 ? "missions-9" : "missions-64", 65536, [&](int i) {
			return player.pilot->isMissionRangeObject((i * 79) % 32768 + 1) ? 1 : 0;
		});
		for (int i = 0; i < count; ++i)
			player.pilot->removeSpaceMissionObject(i + 1, i * 503 + 1, false);
		ASSERT_EQ(0, player.pilot->getSpaceMissionObjects()->size());
		for (int i = 0; i < count; ++i)
			ASSERT_FALSE(player.pilot->isMissionRangeObject(i * 503 + 1));
	}
}

TEST(ServerBenchmarks, DISABLED_SpaceMissionChurn) {
	PilotShip player;
	for (int count : {9, 64}) {
		// One operation is a complete add and remove cycle for the whole set.
		timeSpaceQueries(count == 9 ? "cycle-9" : "cycle-64", 8192 / count, [&](int) {
			for (int i = 0; i < count; ++i)
				player.pilot->addSpaceMissionObject(i + 1, i * 503 + 1, false);
			const int active = player.pilot->getSpaceMissionObjects()->size();
			for (int i = 0; i < count; ++i)
				player.pilot->removeSpaceMissionObject(i + 1, i * 503 + 1, false);
			return active;
		});
		ASSERT_EQ(0, player.pilot->getSpaceMissionObjects()->size());
		for (int i = 0; i < count; ++i)
			ASSERT_FALSE(player.pilot->isMissionRangeObject(i * 503 + 1));
	}
}

TEST(SpacePerformance, ConcurrentMissionChangesKeepCollidingRegistrations) {
	MissionRangeIndex index;
	index.add(63);
	std::atomic<int> ready{0};
	std::atomic<bool> valid{true};
	std::atomic<bool> published{false};
	auto read = [&] {
		++ready;
		while (ready.load() < 3)
			std::this_thread::yield();
		for (int i = 0; i < 2048; ++i) {
			if (!index.contains(63) || index.contains(191))
				valid = false;
		}
		while (!published.load())
			std::this_thread::yield();
		if (!index.contains(64) || index.contains(127))
			valid = false;
	};
	std::thread first(read);
	std::thread second(read);
	++ready;
	while (ready.load() < 3)
		std::this_thread::yield();
	for (int i = 0; i < 1024; ++i) {
		index.add(127);
		index.add(63);
		index.drop(63);
		index.drop(127);
	}
	index.add(64);
	published = true;
	first.join();
	second.join();
	EXPECT_TRUE(valid.load());
	EXPECT_TRUE(index.contains(64));
	EXPECT_FALSE(index.contains(127));
	index.drop(63);
	EXPECT_FALSE(index.contains(63));
}

TEST(SpacePerformance, ReadingMissionRangeLeavesPilotClean) {
	PilotShip player;
	auto pilot = player.pilot.get();
	pilot->addSpaceMissionObject(50001, 123, false);
	pilot->_setUpdated(false);
	EXPECT_TRUE(pilot->isMissionRangeObject(123));
	EXPECT_FALSE(pilot->isMissionRangeObject(456));
	EXPECT_FALSE(pilot->_isUpdated());
	EXPECT_FLOAT_EQ(32768.f, player.ship->getOutOfRangeDistance(123));
	EXPECT_FALSE(pilot->_isUpdated());
}

TEST(SpacePerformance, ConflictingLowBitsKeepExactMissionMembership) {
	PilotShip player;
	auto pilot = player.pilot.get();
	const uint64 first = 63;
	const uint64 second = first + 64;
	const uint64 third = first + (uint64{1} << 56);
	pilot->addSpaceMissionObject(1, first, false);
	pilot->addSpaceMissionObject(2, second, false);
	pilot->addSpaceMissionObject(3, first, false);
	EXPECT_FALSE(pilot->isMissionRangeObject(third));
	pilot->removeSpaceMissionObject(1, first, false);
	EXPECT_TRUE(pilot->isMissionRangeObject(first));
	pilot->removeSpaceMissionObject(3, first, false);
	EXPECT_FALSE(pilot->isMissionRangeObject(first));
	EXPECT_TRUE(pilot->isMissionRangeObject(second));
	pilot->addSpaceMissionObject(4, third, false);
	pilot->removeSpaceMissionObject(2, second, false);
	EXPECT_TRUE(pilot->isMissionRangeObject(third));
	EXPECT_FALSE(pilot->isMissionRangeObject(second));
	pilot->removeAllSpaceMissionObjects(false);
	EXPECT_FALSE(pilot->isMissionRangeObject(third));
}

template<class T>
void verifyRadiusOrder(SpaceGrid& grid, int plan, bool prefill) {
	// Derived result vectors retain the ordinary virtual insertion path.
	class Incremental : public SortedVector<T> {};
	Incremental expected;
	SortedVector<T> actual;
	expected.setInsertPlan(plan);
	actual.setInsertPlan(plan);
	if (prefill) {
		expected.put(grid.entries.back().get());
		actual.put(grid.entries.back().get());
	}
	const int hits = grid.tree.inRange(0, 0, 0, 32768.f, actual);
	ASSERT_EQ(int(grid.entries.size()), hits);
	ASSERT_EQ(hits, grid.tree.inRange(0, 0, 0, 32768.f, expected));
	ASSERT_EQ(expected.size(), actual.size());
	for (int i = 0; i < expected.size(); ++i)
		ASSERT_EQ(static_cast<TreeEntry*>(expected.get(i)), static_cast<TreeEntry*>(actual.get(i)));
}

TEST(SpacePerformance, RadiusResultsPreserveIdentityOrderAndInsertionPlans) {
	SpaceGrid grid(4);
	for (int step = 0; step < 2; ++step) {
		if (step) {
			for (int i = 0; i < 3; ++i)
				grid.add(48 + 10 * i, 32, 20)->_setObjectID(12);
		}
		using List = SortedVector<TreeEntry*>;
		for (int plan : {List::ALLOW_DUPLICATE, List::ALLOW_OVERWRITE, List::NO_DUPLICATE}) {
			for (bool prefill : {false, true}) {
				verifyRadiusOrder<TreeEntry*>(grid, plan, prefill);
				verifyRadiusOrder<ManagedReference<TreeEntry*>>(grid, plan, prefill);
			}
		}
	}
}

template<class T>
void measureSpaceRadius(SpaceGrid& grid, const char* name, int count) {
	int last = 0;
	timeSpaceQueries(name, 16384 / count, [&](int) {
		SortedVector<T> hits;
		hits.setNoDuplicateInsertPlan();
		grid.tree.inRange(0, 0, 0, 32768.f, hits);
		last = hits.size();
		return last;
	});
	ASSERT_EQ(count, last);
}

TEST(ServerBenchmarks, DISABLED_SpaceRadius) {
	for (int side : {4, 8, 16}) {
		SpaceGrid grid(side);
		const int count = side * side * side;
		measureSpaceRadius<TreeEntry*>(grid, side == 4 ? "raw-64" : side == 8 ? "raw-512" : "raw-4096", count);
		measureSpaceRadius<ManagedReference<TreeEntry*>>(grid, side == 4 ? "managed-64" : side == 8 ? "managed-512" : "managed-4096", count);
	}
}
} // namespace
