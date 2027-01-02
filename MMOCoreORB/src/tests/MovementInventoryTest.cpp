#include "gtest/gtest.h"
#include "server/zone/objects/scene/SceneObject.h"
#include "server/zone/objects/tangible/tool/CraftingTool.h"
#include "server/zone/objects/factorycrate/FactoryCrate.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <future>

namespace {
class MovementInventory : public ::testing::Test {
protected:
	uint64 nextId = 1;

	template<class T = SceneObject>
	Reference<SceneObject*> makeItem() {
		Reference<SceneObject*> item = new T();
		item->_setObjectID(nextId++);
		item->initializeContainerObjectsMap();
		return item;
	}

	void insert(SceneObject* parent, SceneObject* child) {
		child->setParent(parent, false);
		parent->putInContainer(child, child->getObjectID());
	}

	void populate(SceneObject* inventory) {
		for (int i = 0; i < 8; ++i) {
			auto bag = makeItem();
			insert(inventory, bag);
			for (int j = 0; j < 9; ++j)
				insert(bag, makeItem());
		}
	}
};

TEST_F(MovementInventory, NestedTransfersInvalidateBothInventoryCounts) {
	auto source = makeItem();
	auto destination = makeItem();
	auto bag = makeItem();
	auto box = makeItem();
	auto item = makeItem();
	auto check = [](SceneObject* inventory, int expected) {
		ASSERT_EQ(expected, inventory->getCountableObjectsRecursive());
		EXPECT_EQ(expected, inventory->getMovementInventoryCount());
		EXPECT_EQ(expected, inventory->getMovementInventoryCount());
	};

	check(source, 0);
	check(destination, 0);
	insert(source, bag);
	insert(bag, box);
	check(source, 2);
	insert(box, item);
	check(source, 3);

	// TransferObject keeps the old parent through removal and sets the new
	// one after insertion. Both map changes happen under their container lock.
	{
		Locker lock(source->getContainerLock());
		ASSERT_TRUE(source->getContainerObjectsForUpdate()->drop(bag->getObjectID()));
	}
	{
		Locker lock(destination->getContainerLock());
		ASSERT_NE(-1, destination->getContainerObjectsForUpdate()->put(bag->getObjectID(), bag));
		bag->setParent(destination, false);
	}
	check(source, 0);
	check(destination, 3);
	box->removeFromContainerObjects(0);
	check(destination, 2);
	bag->removeAllContainerObjects();
	check(destination, 1);
	destination->removeAllContainerObjects();
	check(destination, 0);
}

TEST_F(MovementInventory, ExcludesCraftingAndFactoryCrateContents) {
	auto inventory = makeItem();
	auto tool = makeItem<CraftingTool>();
	auto crate = makeItem<FactoryCrate>();
	insert(inventory, tool);
	insert(inventory, crate);
	insert(tool, makeItem());
	insert(crate, makeItem());
	ASSERT_EQ(2, inventory->getCountableObjectsRecursive());
	EXPECT_EQ(2, inventory->getMovementInventoryCount());
	insert(tool, makeItem());
	tool->removeAllContainerObjects();
	EXPECT_EQ(2, inventory->getMovementInventoryCount());
}

TEST_F(MovementInventory, UnknownParentDoesNotLeaveAStaleCount) {
	auto inventory = makeItem();
	auto child = makeItem();
	inventory->putInContainer(child, child->getObjectID());
	ASSERT_EQ(1, inventory->getMovementInventoryCount());
	insert(child, makeItem());
	EXPECT_EQ(2, inventory->getMovementInventoryCount());
	child->setParent(inventory, false);
	EXPECT_EQ(2, inventory->getMovementInventoryCount());
	child->removeAllContainerObjects();
	EXPECT_EQ(1, inventory->getMovementInventoryCount());
}

TEST_F(MovementInventory, RestoresOnlyTheExpectedSavedParent) {
	class SavedItem : public SceneObjectImplementation {
	public:
		void restore(uint64 id) {
			ObjectOutputStream out;
			out.writeLong(id);
			ObjectInputStream in;
			in.writeStream(&out);
			in.setOffset(0);
			parent.parseFromBinaryStream(&in);
		}
	};
	auto parent = makeItem();
	auto other = makeItem();
	SavedItem item;
	item.restore(parent->getObjectID());
	EXPECT_FALSE(item.resolveInventoryParent(other));
	EXPECT_TRUE(item.resolveInventoryParent(parent));
	EXPECT_EQ(parent.get(), item.getParent().WeakReference<SceneObject*>::get().get());
	EXPECT_FALSE(item.resolveInventoryParent(other));
}

TEST_F(MovementInventory, ConcurrentChangesNeverPublishAStaleCount) {
	auto inventory = makeItem();
	auto left = makeItem();
	auto right = makeItem();
	insert(inventory, left);
	insert(inventory, right);
	ASSERT_EQ(2, inventory->getMovementInventoryCount());

	std::promise<void> start;
	auto gate = start.get_future().share();
	auto write = [gate](Reference<SceneObject*> bag, Reference<SceneObject*> loot) {
		gate.wait();
		for (int i = 0; i < 1000; ++i) {
			bag->putInContainer(loot, loot->getObjectID());
			bag->removeFromContainerObjects(0);
		}
	};
	auto read = [gate, inventory] {
		gate.wait();
		for (int i = 0; i < 5000; ++i) {
			const int count = inventory->getMovementInventoryCount();
			if (count < 2 || count > 4)
				return false;
		}
		return true;
	};
	auto a = makeItem();
	auto b = makeItem();
	a->setParent(left, false);
	b->setParent(right, false);
	auto one = std::async(std::launch::async, write, left, a);
	auto two = std::async(std::launch::async, write, right, b);
	auto reader = std::async(std::launch::async, read);
	start.set_value();
	EXPECT_TRUE(read());
	one.get();
	two.get();
	EXPECT_TRUE(reader.get());
	ASSERT_EQ(2, inventory->getCountableObjectsRecursive());
	EXPECT_EQ(2, inventory->getMovementInventoryCount());
}

TEST_F(MovementInventory, ConcurrentReadsFollowBagTransfersAndLoot) {
	auto left = makeItem();
	auto right = makeItem();
	auto bag = makeItem();
	auto loot = makeItem();
	insert(left, bag);
	insert(bag, makeItem());

	std::promise<void> start;
	auto gate = start.get_future().share();
	auto reader = std::async(std::launch::async, [gate, left, right] {
		gate.wait();
		for (int i = 0; i < 10000; ++i) {
			const int count = (i % 2 ? left : right)->getMovementInventoryCount();
			if (count != 0 && count != 2 && count != 3)
				return false;
		}
		return true;
	});
	start.set_value();
	for (int i = 0; i < 500; ++i) {
		auto& from = i % 2 ? right : left;
		auto& to = i % 2 ? left : right;
		ASSERT_TRUE(from->getContainerObjectsForUpdate()->drop(bag->getObjectID()));
		{
			Locker lock(to->getContainerLock());
			to->getContainerObjectsForUpdate()->put(bag->getObjectID(), bag);
			bag->setParent(to, false);
		}
		// Only the writer runs the original size/get traversal, between edits.
		EXPECT_EQ(from->getCountableObjectsRecursive(), from->getMovementInventoryCount());
		EXPECT_EQ(to->getCountableObjectsRecursive(), to->getMovementInventoryCount());
		insert(bag, loot);
		EXPECT_EQ(to->getCountableObjectsRecursive(), to->getMovementInventoryCount());
		ASSERT_TRUE(bag->getContainerObjectsForUpdate()->drop(loot->getObjectID()));
		EXPECT_EQ(to->getCountableObjectsRecursive(), to->getMovementInventoryCount());
	}
	EXPECT_TRUE(reader.get());
}

TEST_F(MovementInventory, DISABLED_BenchmarkCount) {
	auto inventory = makeItem();
	populate(inventory);
	auto bag = inventory->getContainerObject(0);
	auto loot = makeItem();
	ASSERT_EQ(80, inventory->getCountableObjectsRecursive());

	for (bool mutate : {false, true}) {
		std::array<double, 11> samples;
		constexpr int iterations = 2000;
		for (auto& sample : samples) {
			int sum = 0;
			auto start = std::chrono::steady_clock::now();
			for (int i = 0; i < iterations; ++i) {
				if (mutate) {
					if (i % 2 == 0)
						insert(bag, loot);
					else {
						bag->removeFromContainerObjects(bag->getContainerObjectsSize() - 1);
						loot->setParent(nullptr, false);
					}
				}
				sum += inventory->getMovementInventoryCount();
			}
			sample = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - start).count() / iterations;
			ASSERT_EQ(80 * iterations + (mutate ? iterations / 2 : 0), sum);
		}
		std::sort(samples.begin(), samples.end());
		std::printf("Movement inventory (%s) median %.2f ns/op\n", mutate ? "mutation + count" : "warm count", samples[5]);
	}
}
} // namespace
