#include "gtest/gtest.h"
#include "engine/core/TaskWorkerThread.h"
#include "server/zone/objects/scene/variables/PendingTasksMap.h"
#include "server/zone/objects/scene/variables/OrderedTaskExecutioner.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <future>
#include <thread>
#include <vector>

namespace {
class OrderedTestOwner final : public Object, public Logger {
	PendingTasksMap tasks;

public:
	OrderedTestOwner() : Logger("OrderedTestOwner") {}

	PendingTasksMap* getPendingTasks() {
		return &tasks;
	}

	void submit(Task* task, const String& queue) {
		task->setCustomTaskQueue(queue);
		tasks.putOrdered(task, this);
	}
};

TEST(ServerPerformance, ConcurrentOrderedProducersPreserveSerialExecutionAndRouting) {
	auto manager = Core::getTaskManager();
	const String queues[] = {"OrderedA", "OrderedB"};
	auto a = manager->initializeCustomQueue(queues[0], 2);
	auto b = manager->initializeCustomQueue(queues[1], 2);
	Reference<OrderedTestOwner*> owner = new OrderedTestOwner();
	constexpr int producers = 4, perProducer = 500;
	struct State {
		std::atomic<int> active{0}, errors{0};
		std::atomic<int> next[producers]{};
	};
	auto state = std::make_shared<State>();
	std::vector<std::thread> threads;
	std::promise<void> start;
	auto gate = start.get_future().share();
	for (int p = 0; p < producers; ++p) {
		threads.emplace_back([&, p] {
			gate.wait();
			for (int i = 0; i < perProducer; ++i) {
				auto expectedQueue = i % 2 ? b : a;
				owner->submit(new LambdaTask([state, p, i, expectedQueue] {
					auto worker = Thread::getCurrentThread()->asTaskWorkerThread();
					if (++state->active != 1)
						++state->errors;
					if (!worker || worker->getTaskQueue() != expectedQueue || state->next[p]++ != i)
						++state->errors;
					--state->active;
				}, "ConcurrentOrdered"), queues[i % 2]);
			}
		});
	}
	start.set_value();
	for (auto& thread : threads)
		thread.join();

	auto done = std::make_shared<std::promise<void>>();
	auto finished = done->get_future();
	owner->submit(new LambdaTask([done] { done->set_value(); }, "EndConcurrent"), queues[0]);
	ASSERT_EQ(std::future_status::ready, finished.wait_for(std::chrono::seconds(10)));
	EXPECT_EQ(0, state->errors.load());
	for (auto& count : state->next)
		EXPECT_EQ(perProducer, count.load());
}

TEST(ServerPerformance, RejectedDispatchAndNestedSubmissionKeepChainUsable) {
	const String queue = "OrderedNested";
	Core::getTaskManager()->initializeCustomQueue(queue, 1);
	Reference<OrderedTestOwner*> owner = new OrderedTestOwner();
	owner->getPendingTasks()->putOrdered(nullptr, owner.get());
	EXPECT_THROW(owner->submit(new LambdaTask([] {}, "Rejected"), "NoSuchOrderedQueue"), Exception);

	auto done = std::make_shared<std::promise<int>>();
	auto finished = done->get_future();
	auto count = std::make_shared<std::atomic<int>>(0);
	std::promise<void> gate;
	auto wait = gate.get_future().share();
	owner->submit(new LambdaTask([wait, owner, count, done, queue] {
		wait.wait();
		owner->submit(new LambdaTask([count, done] {
			done->set_value(count->load());
		}, "Nested"), queue);
		++*count;
	}, "EnqueueNested"), queue);
	owner->submit(new LambdaTask([count] { ++*count; }, "AlreadyQueued"), queue);
	gate.set_value();
	ASSERT_EQ(std::future_status::ready, finished.wait_for(std::chrono::seconds(10)));
	EXPECT_EQ(2, finished.get());
}

TEST(ServerPerformance, ExpiredOrderedOwnerReleasesUnrunTasks) {
	const String queue = "OrderedExpiry";
	auto manager = Core::getTaskManager();
	manager->initializeCustomQueue(queue, 1);
	std::promise<void> gate;
	auto wait = gate.get_future().share();
	manager->executeTask([wait] { wait.wait(); }, "BlockOrderedExpiry", queue);
	auto ran = std::make_shared<std::atomic<int>>(0);
	std::weak_ptr<int> token;
	{
		Reference<OrderedTestOwner*> owner = new OrderedTestOwner();
		auto life = std::make_shared<int>(0);
		token = life;
		for (int i = 0; i < 2; ++i)
			owner->submit(new LambdaTask([ran, life] { ++*ran; }, "OwnerGone"), queue);
	}
	auto done = std::make_shared<std::promise<void>>();
	auto finished = done->get_future();
	manager->executeTask([done] { done->set_value(); }, "EndExpiry", queue);
	gate.set_value();
	ASSERT_EQ(std::future_status::ready, finished.wait_for(std::chrono::seconds(10)));
	EXPECT_EQ(0, ran->load());
	EXPECT_TRUE(token.expired());
}

TEST(ServerBenchmarks, DISABLED_OrderedBurst) {
	using namespace std::chrono;
	const String queue = "OrderedBurst";
	Core::getTaskManager()->initializeCustomQueue(queue, 1);
	constexpr int count = 4096;
	std::vector<Reference<Task*>> burst;
	for (int i = 0; i < count; ++i) {
		Reference<Task*> task = new LambdaTask([] {}, "OrderedNoop");
		task->setCustomTaskQueue(queue);
		burst.emplace_back(std::move(task));
	}

	std::array<double, 11> enqueue, total;
	for (int i = -1; i < 11; ++i) {
		Reference<OrderedTestOwner*> owner = new OrderedTestOwner();
		std::promise<void> gate;
		auto wait = gate.get_future().share();
		auto done = std::make_shared<std::promise<void>>();
		auto finished = done->get_future();
		owner->submit(new LambdaTask([wait] { wait.wait(); }, "HoldOrdered"), queue);
		auto tasks = owner->getPendingTasks();
		auto start = steady_clock::now();
		for (auto& task : burst)
			tasks->putOrdered(task, owner.get());
		auto filled = steady_clock::now();
		owner->submit(new LambdaTask([done] { done->set_value(); }, "EndOrdered"), queue);
		gate.set_value();
		ASSERT_EQ(std::future_status::ready, finished.wait_for(seconds(10)));
		auto end = steady_clock::now();
		if (i >= 0) {
			enqueue[i] = duration<double, std::nano>(filled - start).count() / count;
			total[i] = duration<double, std::nano>(end - start).count() / count;
		}
	}
	std::sort(enqueue.begin(), enqueue.end());
	std::sort(total.begin(), total.end());
	std::printf("Ordered burst enqueue median %.2f ns/op (11 runs of %d)\n", enqueue[5], count);
	std::printf("Ordered burst enqueue + execute median %.2f ns/op (11 runs of %d)\n", total[5], count);
}
} // namespace
