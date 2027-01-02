#include "gtest/gtest.h"
#include "server/zone/QuadTree.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <limits>
#include <vector>

namespace {
using Entry = server::zone::TreeEntry;
using ManagedEntry = ManagedReference<Entry*>;

struct GroundGrid {
	QuadTree tree{-8192, -8192, 8192, 8192};
	std::vector<Reference<Entry*>> entries;

	Entry* add(uint64 id, float x, float y) {
		Reference<Entry*> entry = new Entry();
		entry->_setObjectID(id);
		entry->initializePosition(x, 0.f, y);
		tree.insert(entry);
		entries.emplace_back(entry);
		return entry.get();
	}

	explicit GroundGrid(int count, bool scatteredIDs = false) {
		for (int i = 0; i < count; ++i) {
			// Permute the IDs so spatial traversal doesn't imply ID order.
			const uint64 id = scatteredIDs ? ~uint64{0} - i * 0x9e3779b97f4a7c15ULL : 0x100000000ULL + ((i * 7919) % count);
			add(id, 1.f + 4 * (i % 32), 1.f + 4 * (i / 32));
		}
	}

	~GroundGrid() {
		for (auto& entry : entries)
			tree.remove(entry);
	}
};

// A derived vector goes through ordinary virtual insertion. It is the
// reference for comparing duplicate handling, counts and equal-ID order.
template<class T>
class IncrementalResults : public SortedVector<T> {};

template<class T>
void compareHits(GroundGrid& grid, int plan, bool prefill) {
	SortedVector<T> actual;
	IncrementalResults<T> expected;
	actual.setInsertPlan(plan);
	expected.setInsertPlan(plan);
	if (prefill) {
		expected.put(grid.entries.back().get());
		actual.put(grid.entries.back().get());
	}
	auto count = grid.tree.inRange(64.f, 64.f, 192.f, actual);
	EXPECT_EQ(static_cast<int>(grid.entries.size()), count);
	EXPECT_EQ(grid.tree.inRange(64.f, 64.f, 192.f, expected), count);
	ASSERT_EQ(expected.size(), actual.size());
	for (int i = 0; i < actual.size(); ++i)
		ASSERT_EQ(static_cast<Entry*>(expected.get(i)), static_cast<Entry*>(actual.get(i)));
}

TEST(GroundSearch, PreservesOrderCountsAndInsertionPolicies) {
	GroundGrid grid(128);
	for (int step = 0; step < 2; ++step) {
		if (step) {
			for (int i = 0; i < 4; ++i)
				grid.add(grid.entries[3]->_getObjectID(), 5 + 20 * i, 95);
		}
		using Results = SortedVector<Entry*>;
		for (int plan : {Results::NO_DUPLICATE, Results::ALLOW_DUPLICATE, Results::ALLOW_OVERWRITE}) {
			for (bool prefill : {false, true}) {
				compareHits<Entry*>(grid, plan, prefill);
				compareHits<ManagedEntry>(grid, plan, prefill);
			}
		}
	}
}

TEST(GroundSearch, LargeResultsPreserveFullIDsAndDuplicateOrder) {
	GroundGrid grid(1024, true);
	using Results = SortedVector<Entry*>;
	compareHits<Entry*>(grid, Results::NO_DUPLICATE, false);
	compareHits<ManagedEntry>(grid, Results::ALLOW_DUPLICATE, false);
	grid.add(grid.entries[0]->_getObjectID(), 2.f, 2.f);
	grid.add(grid.entries[0]->_getObjectID(), 120.f, 122.f);
	for (int plan : {Results::NO_DUPLICATE, Results::ALLOW_DUPLICATE, Results::ALLOW_OVERWRITE}) {
		compareHits<Entry*>(grid, plan, false);
		compareHits<ManagedEntry>(grid, plan, false);
	}
}

TEST(GroundSearch, NodeFilterPreservesInclusiveCornersAndHalfOpenContainment) {
	server::zone::TreeNode node(-10.f, -20.f, 10.f, 20.f, nullptr);
	EXPECT_TRUE(node.testInRange(-12.f, 22.f, 2.f));
	EXPECT_TRUE(node.testInRange(12.f, -22.f, 2.f));
	EXPECT_FALSE(node.testInRange(std::nextafter(12.f, 13.f), 0.f, 2.f));
	EXPECT_FALSE(node.testInRange(0.f, std::nextafter(-22.f, -23.f), 2.f));
	EXPECT_TRUE(node.testInRange(10.f, 20.f, 0.f));
	for (float radius : {-1.f, std::numeric_limits<float>::quiet_NaN()}) {
		EXPECT_TRUE(node.testInRange(-10.f, -20.f, radius));
		EXPECT_FALSE(node.testInRange(10.f, 20.f, radius));
	}
}

TEST(GroundSearch, HonorsCustomComparisons) {
	class Reversed : public SortedVector<Entry*> {
		int compare(Entry* const& a, Entry* const& b) const override {
			return b->compareTo(a);
		}
	} reversed;
	GroundGrid grid(64);
	ASSERT_EQ(64, grid.tree.inRange(64.f, 64.f, 192.f, reversed));
	ASSERT_EQ(64, reversed.size());
	for (int i = 1; i < reversed.size(); ++i)
		EXPECT_GT(reversed.get(i - 1)->_getObjectID(), reversed.get(i)->_getObjectID());
}

TEST(GroundSearch, IncludesBoundaryAndReleasesManagedResults) {
	GroundGrid grid(0);
	SortedVector<ManagedEntry> managed;
	ASSERT_EQ(0, grid.tree.inRange(100.f, 100.f, 5.f, managed));
	auto edge = grid.add(3, 103, 104);
	grid.add(1, 104, 104);
	auto center = grid.add(2, 100, 100);
	auto initial = edge->getReferenceCount();
	ASSERT_EQ(2, grid.tree.inRange(100.f, 100.f, 5.f, managed));
	ASSERT_EQ(2, managed.size());
	EXPECT_EQ(center, managed.get(0).get());
	EXPECT_EQ(edge, managed.get(1).get());
	EXPECT_GT(edge->getReferenceCount(), initial);
	managed.removeAll();
	EXPECT_EQ(initial, edge->getReferenceCount());
	SortedVector<Entry*> raw;
	ASSERT_EQ(1, grid.tree.inRange(100.f, 100.f, 0.f, raw));
	ASSERT_EQ(1, raw.size());
	EXPECT_EQ(center, raw.get(0));
}

class MoverImplementation : public TreeEntryImplementation {
public:
	QuadTree* tree = nullptr;
	Entry* target = nullptr;
	uint32 refsDuringNotification = 0;

	explicit MoverImplementation(Entry* mover) {
		_initializeImplementation();
		_setStub(mover);
	}

	void notifyInsert(Entry* entry) override {
		if (entry != target)
			return;
		tree->remove(entry);
		removeInRangeObject(entry, false);
		refsDuringNotification = entry->getReferenceCount();
	}
};

class TestMover final : public Entry {
public:
	TestMover() : Entry(DummyConstructorParameter::instance()) {
		_setImplementation(new MoverImplementation(this));
	}
};

TEST(GroundSearch, SnapshotRetainsTargetsRemovedByNotification) {
	QuadTree tree(-8192, -8192, 8192, 8192);
	Reference<TestMover*> mover = new TestMover();
	Reference<Entry*> target = new Entry();
	mover->_setObjectID(1);
	mover->initializePosition(1.f, 0.f, 1.f);
	mover->setCloseObjects(new CloseObjectsVector());
	target->_setObjectID(2);
	target->initializePosition(2.f, 0.f, 2.f);
	auto initial = target->getReferenceCount();
	auto callback = static_cast<MoverImplementation*>(mover->_getImplementationForRead());
	callback->target = target;
	callback->tree = &tree;
	tree.insert(mover);
	tree.insert(target);
	tree.safeInRange(mover, 192.f);
	EXPECT_GT(callback->refsDuringNotification, initial);
	EXPECT_EQ(initial, target->getReferenceCount());
	mover->removeInRangeObjects();
	tree.remove(mover);
}

TEST(GroundSearch, VisibilityIncludesBothBaseAndExtendedBoundaries) {
	GroundGrid grid(0);
	auto mover = grid.add(1, 10, 10);
	auto base = grid.add(2, 202, 10);
	auto extended = grid.add(3, 302, 10);
	auto outside = grid.add(4, 303, 10);
	extended->setRadius(100);
	outside->setRadius(100);
	for (auto& entry : grid.entries)
		entry->setCloseObjects(new CloseObjectsVector());

	grid.tree.safeInRange(mover, 192.f);
	for (auto entry : {base, extended}) {
		EXPECT_TRUE(mover->getCloseObjects()->contains(entry));
		EXPECT_TRUE(entry->getCloseObjects()->contains(mover));
	}
	EXPECT_FALSE(mover->getCloseObjects()->contains(outside));
	EXPECT_FALSE(outside->getCloseObjects()->contains(mover));
	for (auto& entry : grid.entries)
		entry->removeInRangeObjects();
}

TEST(GroundSearch, RemovesConsecutiveStaleNeighborsFromBothSides) {
	GroundGrid grid(0);
	auto mover = grid.add(1, -4000, -4000);
	auto first = grid.add(2, -4010, -4010);
	auto second = grid.add(3, -4020, -4020);
	for (auto entry : {mover, first, second})
		entry->setCloseObjects(new CloseObjectsVector());
	for (auto neighbor : {first, second}) {
		mover->addInRangeObject(neighbor);
		neighbor->addInRangeObject(mover);
	}
	mover->setPosition(4000, 0, 4000);
	ASSERT_TRUE(grid.tree.update(mover));
	grid.tree.inRange(mover, 192.f);
	for (auto neighbor : {first, second}) {
		EXPECT_FALSE(mover->getCloseObjects()->contains(neighbor));
		EXPECT_FALSE(neighbor->getCloseObjects()->contains(mover));
	}
	for (auto entry : {mover, first, second})
		entry->removeInRangeObjects();
}

template<class T>
void measureSearch(GroundGrid& grid, const char* kind) {
	using namespace std::chrono;
	int size = static_cast<int>(grid.entries.size());
	int repeats = std::max(24, 12288 / size);
	std::array<double, 11> samples;
	for (int trial = -1; trial < int(samples.size()); ++trial) {
		int found = 0;
		auto start = steady_clock::now();
		for (int i = 0; i < repeats; ++i) {
			SortedVector<T> results;
			results.setNoDuplicateInsertPlan();
			grid.tree.inRange(64.f, 64.f, 192.f, results);
			found += results.size();
		}
		auto elapsed = duration<double, std::nano>(steady_clock::now() - start).count();
		ASSERT_EQ(repeats * size, found);
		if (trial >= 0)
			samples[trial] = elapsed / repeats;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Ground search %s %d median %.2f ns/op\n", kind, size, samples[5]);
}

TEST(ServerBenchmarks, DISABLED_GroundSearch) {
	for (int count : {8, 32, 128, 512, 1024}) {
		GroundGrid grid(count);
		measureSearch<Entry*>(grid, "raw");
		measureSearch<ManagedEntry>(grid, "managed");
	}
	GroundGrid scattered(1024, true);
	measureSearch<Entry*>(scattered, "raw-scattered");
	measureSearch<ManagedEntry>(scattered, "managed-scattered");
}
} // namespace
