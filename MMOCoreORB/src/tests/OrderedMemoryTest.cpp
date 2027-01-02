#include "gtest/gtest.h"
#include "server/zone/objects/scene/variables/PendingTasksMap.h"
#include "server/zone/objects/scene/variables/OrderedTaskExecutioner.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <future>
#include <memory>
#include <vector>

namespace {
class StorageOwner final : public Object, public Logger {
	PendingTasksMap tasks;

public:
	StorageOwner() : Logger("StorageOwner") {}

	PendingTasksMap* getPendingTasks() {
		return &tasks;
	}

	void submit(Task* task) {
		tasks.putOrdered(task, this);
	}
};

TEST(OrderedMemory, FirstNamedTaskGrowsAndReusesAnEmptyMap) {
	PendingTasksMap tasks;
	Reference<Task*> one = new LambdaTask([] {}, "FirstTimer");
	Reference<Task*> two = new LambdaTask([] {}, "SecondTimer");
	EXPECT_FALSE(tasks.contains("timer"));
	EXPECT_EQ(nullptr, tasks.get("timer").get());
	tasks.drop("timer");
	EXPECT_EQ(0, tasks.put("timer", one));
	EXPECT_EQ(-1, tasks.put("timer", two));
	EXPECT_EQ(one.get(), tasks.get("timer").get());
	tasks.put("another", two);
	tasks.drop("timer");
	EXPECT_FALSE(tasks.contains("timer"));
	EXPECT_EQ(two.get(), tasks.get("another").get());
	tasks.drop("another");
	EXPECT_EQ(0, tasks.put("timer", two));
	EXPECT_EQ(two.get(), tasks.get("timer").get());
}

TEST(OrderedMemory, OverflowStaysAheadOfSubmissionsFromTheFirstWaitingTask) {
	Reference<StorageOwner*> owner = new StorageOwner();
	auto log = std::make_shared<std::vector<int>>();
	auto done = std::make_shared<std::promise<void>>();
	auto finished = done->get_future();
	std::promise<void> gate;
	auto ready = gate.get_future().share();

	owner->submit(new LambdaTask([ready] { ready.wait(); }, "HoldQueue"));
	owner->submit(new LambdaTask([owner, log, done] {
		log->push_back(1);
		owner->submit(new LambdaTask([log, done] {
			log->push_back(3);
			done->set_value();
		}, "SubmittedLater"));
	}, "FirstWaiting"));
	owner->submit(new LambdaTask([log] { log->push_back(2); }, "Overflow"));
	gate.set_value();

	ASSERT_EQ(std::future_status::ready, finished.wait_for(std::chrono::seconds(10)));
	EXPECT_EQ((std::vector<int>{1, 2, 3}), *log);
}

// The empty-map benchmark and the long ordered burst are in ServerPerformanceTest
// and OrderedTasksTest. This measures short-lived owners using only named timers.
TEST(ServerBenchmarks, DISABLED_PendingTaskStorage) {
	using namespace std::chrono;
	Reference<Task*> task = new LambdaTask([] {}, "NamedTimer");
	const String name = "timer";
	constexpr int count = 20000;
	std::array<double, 11> timings;
	for (int warm = -1; warm < int(timings.size()); ++warm) {
		auto start = steady_clock::now();
		for (int i = 0; i < count; ++i) {
			PendingTasksMap map;
			map.put(name, task);
			map.drop(name);
		}
		if (warm >= 0)
			timings[warm] = duration<double, std::nano>(steady_clock::now() - start).count() / count;
	}
	std::sort(timings.begin(), timings.end());
	std::printf("Named timer map lifetime median %.2f ns/op (inline size %zu bytes)\n", timings[5], sizeof(PendingTasksMap));
}
} // namespace
