#include "gtest/gtest.h"
#include "engine/core/Core.h"
#include "engine/core/TaskManager.h"
#include "engine/core/LambdaFunction.h"
#include "engine/core/TaskQueue.h"
#include "engine/core/TaskScheduler.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <future>
#include <thread>
#include <vector>

namespace {
TEST(WorkerQueue, FrontAndRandomAcceptAnEmptyQueueAndKeepOtherTasksInOrder) {
	TaskQueue queue;
	Reference<Task*> first = new LambdaTask([] {}, "First");
	Reference<Task*> next = new LambdaTask([] {}, "Next");
	Reference<Task*> priority = new LambdaTask([] {}, "Prioritized");
	const auto refs = first->getReferenceCount();
	queue.pushFront(first);
	queue.push(next);
	queue.pushFront(priority);
	ASSERT_EQ(3, queue.size());
	for (auto expected : {priority.get(), first.get(), next.get()}) {
		auto task = queue.pop();
		ASSERT_EQ(expected, task);
		task->release();
	}
	queue.pushRandom(first);
	queue.push(next);
	queue.pushRandom(priority);
	std::vector<Task*> ordinary;
	int priorities = 0;
	for (int i = 0; i < 3; ++i) {
		auto task = queue.pop();
		if (task == priority.get())
			++priorities;
		else
			ordinary.push_back(task);
		task->release();
	}
	EXPECT_EQ(1, priorities);
	EXPECT_EQ((std::vector<Task*>{first.get(), next.get()}), ordinary);
	EXPECT_TRUE(queue.isEmpty());
	EXPECT_EQ(refs, first->getReferenceCount());
}

TEST(WorkerQueue, TransfersBatchReferencesExactlyOnceIncludingShutdown) {
	TaskQueue queue;
	Reference<Task*> task = new LambdaTask([] {}, "Batch");
	const auto refs = task->getReferenceCount();
	Vector<Task*> batch;
	for (int i = 0; i < 257; ++i) {
		task->acquire();
		batch.add(task.get());
	}
	const auto transferred = task->getReferenceCount();
	queue.pushAll(batch);
	EXPECT_EQ(transferred, task->getReferenceCount());
	queue.pop()->release();
	queue.flush();
	EXPECT_EQ(refs, task->getReferenceCount());
	EXPECT_EQ(nullptr, queue.pop());
	queue.push(task);
	queue.pushFront(task);
	queue.pushRandom(task);
	for (auto entry : batch)
		entry->acquire();
	queue.pushAll(batch);
	EXPECT_EQ(refs, task->getReferenceCount());
	EXPECT_EQ(0, queue.size());
}

TEST(WorkerQueue, DoesNotClearARescheduledTaskOnDequeue) {
	TaskQueue queue;
	TaskScheduler scheduler;
	Reference<Task*> task = new LambdaTask([] {}, "ScheduledAgain");
	queue.push(task);
	ASSERT_TRUE(task->setTaskScheduler(&scheduler));
	auto dispatched = queue.pop();
	ASSERT_EQ(task.get(), dispatched);
	EXPECT_EQ(&scheduler, task->getTaskScheduler());
	EXPECT_TRUE(task->clearTaskScheduler());
	dispatched->release();
}

TEST(WorkerQueue, WorkSignalsExpireWithTheWork) {
	TaskQueue queue;
	Reference<Task*> task = new LambdaTask([] {}, "Burst");
	for (int i = 0; i < 128; ++i)
		queue.push(task);
	for (int i = 0; i < 128; ++i)
		queue.pop()->release();

	auto result = std::async(std::launch::async, [&] { return queue.pop(); });
	EXPECT_EQ(std::future_status::timeout, result.wait_for(std::chrono::milliseconds(5)));
	queue.push(task);
	auto next = result.get();
	if (next)
		next->release();
	EXPECT_EQ(task.get(), next);
}

TEST(WorkerQueue, WaitsForClaimedTasksAndWakesAllWaiters) {
	TaskQueue queue;
	Reference<Task*> task = new LambdaTask([] {}, "Claimed");
	TaskQueue::Consumer one(queue), two(queue);
	queue.push(task);
	queue.push(task);
	one.next()->release();
	two.next()->release();
	ASSERT_TRUE(queue.isEmpty());

	auto wait = [&] { queue.waitToFinish(); };
	auto a = std::async(std::launch::async, wait);
	auto b = std::async(std::launch::async, wait);
	one.finish();
	EXPECT_EQ(std::future_status::timeout, a.wait_for(std::chrono::milliseconds(5)));
	EXPECT_EQ(std::future_status::timeout, b.wait_for(std::chrono::milliseconds(5)));
	queue.push(task);
	two.finish();
	EXPECT_EQ(std::future_status::timeout, a.wait_for(std::chrono::milliseconds(5)));
	queue.flush();
	EXPECT_EQ(std::future_status::ready, a.wait_for(std::chrono::seconds(2)));
	EXPECT_EQ(std::future_status::ready, b.wait_for(std::chrono::seconds(2)));
}

TEST(WorkerQueue, ConcurrentProducersAndConsumersDeliverEveryTaskOnce) {
	constexpr int producers = 4;
	constexpr int perProducer = 256;
	TaskQueue queue;
	std::array<std::atomic<int>, producers * perProducer> seen{};
	std::atomic<bool> stopping{false};
	std::vector<std::thread> consumers;
	std::vector<std::thread> senders;
	for (int i = 0; i < 3; ++i) {
		consumers.emplace_back([&] {
			TaskQueue::Consumer consumer(queue);
			while (!stopping) {
				auto task = consumer.next();
				if (!task)
					continue;
				task->run();
				task->release();
			}
		});
	}
	for (int p = 0; p < producers; ++p) {
		senders.emplace_back([&, p] {
			for (int i = 0; i < perProducer; ++i) {
				const int slot = p * perProducer + i;
				queue.push(new LambdaTask([&, slot] { ++seen[slot]; }, "Once"));
			}
		});
	}
	for (auto& thread : senders)
		thread.join();
	queue.waitToFinish();
	stopping = true;
	queue.flush();
	for (auto& thread : consumers)
		thread.join();
	for (const auto& hits : seen)
		ASSERT_EQ(1, hits.load());
}

TEST(WorkerQueue, NamedWorkersFinishNestedTasksBeforeReturning) {
	using namespace std::chrono;
	auto manager = Core::getTaskManager();
	const String name = "DrainNested";
	auto queue = manager->getCustomTaskQueue(name);
	if (!queue)
		queue = manager->initializeCustomQueue(name, 2);
	ASSERT_NE(nullptr, queue);

	auto entered = std::make_shared<std::promise<void>>();
	auto claimed = entered->get_future();
	std::promise<void> release;
	auto gate = release.get_future().share();
	auto completed = std::make_shared<std::atomic<int>>(0);
	queue->push(new LambdaTask([queue, entered, gate, completed] {
		queue->push(new LambdaTask([entered, gate, completed] {
			entered->set_value();
			gate.wait();
			++*completed;
		}, "Nested"));
		++*completed;
	}, "Parent"));

	EXPECT_EQ(std::future_status::ready, claimed.wait_for(seconds(2)));
	auto drained = std::async(std::launch::async, [manager, name] {
		manager->waitForQueueToFinish(name);
	});
	EXPECT_EQ(std::future_status::timeout, drained.wait_for(milliseconds(10)));
	release.set_value();
	ASSERT_EQ(std::future_status::ready, drained.wait_for(seconds(2)));
	drained.get();
	EXPECT_EQ(2, completed->load());
}

using QueueClock = std::chrono::steady_clock;
template<class Function>
void measureQueue(const char* name, int count, Function trial) {
	std::array<double, 11> times;
	for (auto& elapsed : times)
		elapsed = trial() / count;
	std::sort(times.begin(), times.end());
	std::printf("Task queue %s median %.2f ns/op\n", name, times[5]);
}

double elapsedNs(QueueClock::time_point start) {
	return std::chrono::duration<double, std::nano>(QueueClock::now() - start).count();
}

TEST(ServerBenchmarks, DISABLED_WorkerQueue) {
	Reference<Task*> task = new LambdaTask([] {}, "QueueTiming");
	const auto refCount = task->getReferenceCount();
	constexpr int count = 65536;
	for (int depth : {1, 64, 1024}) {
		TaskQueue queue;
		measureQueue(("depth " + std::to_string(depth)).c_str(), count, [&] {
			auto start = QueueClock::now();
			for (int k = 0; k < count / depth; ++k) {
				for (int i = 0; i < depth; ++i)
					queue.push(task.get());
				for (int i = 0; i < depth; ++i)
					queue.pop()->release();
			}
			return elapsedNs(start);
		});
		EXPECT_EQ(0, queue.size());
		EXPECT_EQ(refCount, task->getReferenceCount());
	}

	TaskQueue queue;
	Vector<Task*> tasks;
	for (int i = 0; i < 256; ++i)
		tasks.add(task.get());
	measureQueue("pushAll 256", count, [&] {
		auto start = QueueClock::now();
		for (int k = 0; k < count / tasks.size(); ++k) {
			for (int i = 0; i < tasks.size(); ++i)
				task->acquire();
			queue.pushAll(tasks);
			for (int i = 0; i < tasks.size(); ++i)
				queue.pop()->release();
		}
		return elapsedNs(start);
	});
	EXPECT_EQ(refCount, task->getReferenceCount());
}

TEST(ServerBenchmarks, DISABLED_WorkerWakeups) {
	Reference<Task*> task = new LambdaTask([] {}, "QueueWake");
	std::array<int, 11> misses;
	int trial = 0;
	measureQueue("after burst", 1, [&] {
		TaskQueue queue;
		for (int i = 0; i < 128; ++i)
			queue.push(task.get());
		for (int i = 0; i < 128; ++i)
			queue.pop()->release();

		std::promise<void> ready;
		int empty = 0;
		QueueClock::time_point received;
		std::thread consumer([&] {
			ready.set_value();
			while (true) {
				if (auto next = queue.pop()) {
					received = QueueClock::now();
					next->release();
					return;
				}
				++empty;
				// This is the idle path in TaskWorkerThread::run.
				Thread::sleep(1);
				Thread::yield();
			}
		});
		ready.get_future().wait();
		Thread::sleep(4, 250000);
		auto start = QueueClock::now();
		queue.push(task.get());
		consumer.join();
		misses[trial++] = empty;
		return std::chrono::duration<double, std::nano>(received - start).count();
	});
	std::sort(misses.begin(), misses.end());
	std::printf("Task queue empty pops median %d\n", misses[5]);
	measureQueue("drain notification", 1, [&] {
		TaskQueue queue;
		queue.push(task.get());
		std::thread consumer([&] {
			Thread::sleep(1);
			queue.pop()->release();
		});
		auto start = QueueClock::now();
		queue.waitToFinish();
		auto ns = elapsedNs(start);
		consumer.join();
		return ns;
	});
}

// Measure a real named worker between short bursts. Stagger follow-up arrivals
// across a millisecond so the result is not tied to a particular sleep phase.
TEST(ServerBenchmarks, DISABLED_AfterWorkerBurst) {
	using namespace std::chrono;
	const String name = "PostBurstLatency";
	auto manager = Core::getTaskManager();
	auto queue = manager->initializeCustomQueue(name, 1);
	ASSERT_NE(nullptr, queue);
	std::array<double, 128> dispatch;
	std::array<double, 128> drain;

	for (int sample = -1; sample < static_cast<int>(dispatch.size()); ++sample) {
		auto start = std::make_shared<std::promise<void>>();
		auto gate = start->get_future().share();
		auto finished = std::make_shared<std::promise<QueueClock::time_point>>();
		auto done = finished->get_future();
		auto seen = std::make_shared<int>(0);
		auto errors = std::make_shared<int>(0);
		queue->push(new LambdaTask([gate] { gate.wait(); }, "Gate"));
		for (int i = 0; i < 128; ++i) {
			queue->push(new LambdaTask([seen, errors, i] {
				if ((*seen)++ != i)
					++*errors;
			}, "BurstItem"));
		}
		queue->push(new LambdaTask([finished] { finished->set_value(QueueClock::now()); }, "EndOfBurst"));
		auto released = QueueClock::now();
		start->set_value();
		ASSERT_EQ(std::future_status::ready, done.wait_for(seconds(3)));
		auto completed = done.get();
		ASSERT_EQ(128, *seen);
		ASSERT_EQ(0, *errors);

		auto response = std::make_shared<std::promise<QueueClock::time_point>>();
		auto received = response->get_future();
		Reference<Task*> followup = new LambdaTask([response] { response->set_value(QueueClock::now()); }, "Followup");
		std::this_thread::sleep_for(microseconds(2000 + ((sample + 1) * 137) % 1000));
		auto submitted = QueueClock::now();
		queue->push(followup);
		ASSERT_EQ(std::future_status::ready, received.wait_for(seconds(3)));
		const auto started = received.get();
		if (sample >= 0) {
			dispatch[sample] = duration<double, std::micro>(started - submitted).count();
			drain[sample] = duration<double, std::micro>(completed - released).count();
		}
	}
	std::sort(dispatch.begin(), dispatch.end());
	std::sort(drain.begin(), drain.end());
	std::printf("Engine worker follow-up p50 %.2f p95 %.2f p99 %.2f us, burst median %.2f us\n",
			dispatch[63], dispatch[121], dispatch[126], drain[63]);
}
} // namespace
