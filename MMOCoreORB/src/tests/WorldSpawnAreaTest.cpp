#include "gtest/gtest.h"
#include "server/zone/managers/creature/SpawnAreaMap.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <future>

namespace {
ManagedReference<SpawnArea*> makeArea(bool world) {
	ManagedReference<SpawnArea*> area = new SpawnArea();
	Locker locker(area);
	area->setRegionFlags(world ? ActiveArea::WORLDSPAWNAREA : ActiveArea::SPAWNAREA);
	return area;
}

TEST(WorldSpawnArea, InvalidatesHitsAndMissesAndKeepsMapOrder) {
	SpawnAreaMap areas;
	EXPECT_EQ(nullptr, areas.getWorldSpawnArea().get());
	auto later = makeArea(true);
	auto first = makeArea(true);
	areas.addSpawnArea(20, later);
	EXPECT_EQ(later.get(), areas.getWorldSpawnArea().get());
	areas.addSpawnArea(10, first);
	areas.addSpawnArea(5, nullptr);
	EXPECT_EQ(first.get(), areas.getWorldSpawnArea().get());
	{
		Locker lock(first);
		first->removeAreaFlag(ActiveArea::WORLDSPAWNAREA);
	}
	EXPECT_EQ(later.get(), areas.getWorldSpawnArea().get());
	{
		Locker lock(later);
		later->setRegionFlags(ActiveArea::SPAWNAREA);
	}
	EXPECT_EQ(nullptr, areas.getWorldSpawnArea().get());
	{
		Locker lock(first);
		first->addAreaFlag(ActiveArea::WORLDSPAWNAREA);
	}
	EXPECT_EQ(first.get(), areas.getWorldSpawnArea().get());
}

TEST(WorldSpawnArea, UnloadAndReloadPreserveOutstandingReferences) {
	SpawnAreaMap areas;
	areas.addSpawnArea(1, makeArea(true));
	auto original = areas.getWorldSpawnArea();
	ASSERT_NE(nullptr, original.get());
	areas.unloadMap();
	EXPECT_EQ(nullptr, areas.getWorldSpawnArea().get());
	EXPECT_TRUE(original->isWorldSpawnArea());
	auto replacement = makeArea(true);
	areas.addSpawnArea(1, replacement);
	EXPECT_EQ(replacement.get(), areas.getWorldSpawnArea().get());
}

TEST(WorldSpawnArea, SerializedMapReplacementClearsCachedArea) {
	SpawnAreaMap replacement;
	ObjectOutputStream output;
	ASSERT_TRUE(replacement.toBinaryStream(&output));
	ObjectInputStream input;
	input.writeStream(&output);
	input.setOffset(0);

	SpawnAreaMap areas;
	areas.addSpawnArea(1, makeArea(true));
	ASSERT_NE(nullptr, areas.getWorldSpawnArea().get());
	ASSERT_TRUE(areas.parseFromBinaryStream(&input));
	EXPECT_EQ(nullptr, areas.getWorldSpawnArea().get());
	EXPECT_EQ(nullptr, areas.get(1).get());
}

TEST(WorldSpawnArea, ConcurrentLookupsObserveCompleteMapReplacements) {
	auto original = makeArea(true);
	auto replacement = makeArea(true);
	SpawnAreaMap first, second;
	first.addSpawnArea(1, original);
	second.addSpawnArea(2, replacement);
	SpawnAreaMap areas(first);
	ASSERT_EQ(original.get(), areas.getWorldSpawnArea().get());

	std::promise<void> started;
	auto reader = std::async(std::launch::async, [&] {
		started.set_value();
		for (int i = 0; i < 5000; ++i) {
			auto area = areas.getWorldSpawnArea();
			if (area != original.get() && area != replacement.get())
				return false;
		}
		return true;
	});
	started.get_future().wait();
	for (int i = 0; i < 1000; ++i)
		areas = i % 2 ? second : first;
	EXPECT_TRUE(reader.get());
	EXPECT_EQ(replacement.get(), areas.getWorldSpawnArea().get());
	EXPECT_EQ(nullptr, areas.get(1).get());
	EXPECT_EQ(replacement.get(), areas.get(2).get());
}

TEST(ServerBenchmarks, DISABLED_WorldSpawnArea) {
	using namespace std::chrono;
	for (const int count : {1, 16, 64}) {
		for (const bool hit : {false, true}) {
			SpawnAreaMap areas;
			for (int i = 0; i < count; ++i)
				areas.addSpawnArea(i, makeArea(hit && i == count / 2));

			auto expected = areas.getWorldSpawnArea();
			ASSERT_EQ(hit, expected != nullptr);
			constexpr int iterations = 10000;
			std::array<double, 11> samples;
			for (auto& sample : samples) {
				int matched = 0;
				auto start = steady_clock::now();
				for (int i = 0; i < iterations; ++i)
					matched += areas.getWorldSpawnArea().get() == expected.get();
				sample = duration<double, std::nano>(steady_clock::now() - start).count() / iterations;
				ASSERT_EQ(iterations, matched);
			}
			std::sort(samples.begin(), samples.end());
			std::printf("World spawn %s (%d areas) median %.2f ns/op\n", hit ? "hit" : "miss", count, samples[5]);
		}
	}
}
} // namespace
