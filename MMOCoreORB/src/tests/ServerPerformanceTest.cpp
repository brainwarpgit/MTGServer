#include "gtest/gtest.h"
#include "conf/ConfigManager.h"
#include "engine/core/TaskWorkerThread.h"
#include "server/zone/QuadTree.h"
#include "server/zone/objects/scene/variables/PendingTasksMap.h"
#include "server/zone/objects/scene/variables/OrderedTaskExecutioner.h"
#include "server/zone/objects/transaction/TransactionLog.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <future>
#include <vector>

namespace {
using server::zone::CloseObjectsVector;
using server::zone::QuadTree;
using server::zone::TreeEntry;

class OrderedOwner : public Object, public Logger {
	PendingTasksMap tasks;

public:
	OrderedOwner() : Logger("OrderedOwner") {}

	PendingTasksMap* getPendingTasks() {
		return &tasks;
	}
};

TEST(ServerPerformance, OrderedTasksGrowAndRunInOrder) {
	Reference<OrderedOwner*> owner = new OrderedOwner();
	auto tasks = owner->getPendingTasks();
	std::promise<void> start;
	auto gate = start.get_future().share();
	auto done = std::make_shared<std::promise<void>>();
	auto finished = done->get_future();
	auto results = std::make_shared<std::vector<int>>();

	// Hold the first task until every other task is in the growable queue.
	tasks->putOrdered(new LambdaTask([gate] { gate.wait(); }, "WaitForBurst"), owner.get());
	for (int i = 0; i < 1000; ++i) {
		tasks->putOrdered(new LambdaTask([results, i] { results->push_back(i); }, "RecordOrder"), owner.get());
	}
	tasks->putOrdered(new LambdaTask([done] { done->set_value(); }, "FinishBurst"), owner.get());
	start.set_value();

	ASSERT_EQ(std::future_status::ready, finished.wait_for(std::chrono::seconds(10)));
	ASSERT_EQ(1000u, results->size());
	for (int i = 0; i < 1000; ++i)
		ASSERT_EQ(i, results->at(i));
}

class GroundNeighbors {
	QuadTree tree{-8192, -8192, 8192, 8192};
	std::vector<Reference<TreeEntry*>> entries;

public:
	explicit GroundNeighbors(int count) {
		for (int i = 0; i < count; ++i) {
			Reference<TreeEntry*> entry = new TreeEntry();
			entry->_setObjectID(i + 1);
			entry->initializePosition(1.f + 4 * (i % 24), 0.f, 1.f + 4 * (i / 24));
			entry->setCloseObjects(new CloseObjectsVector());
			tree.insert(entry);
			entries.emplace_back(entry);
		}
	}

	void query() {
		tree.safeInRange(entries.front().get(), 192.f);
	}

	void verify() {
		auto mover = entries.front().get();
		ASSERT_EQ(entries.size(), static_cast<size_t>(mover->getCloseObjects()->size()));
		for (auto& entry : entries) {
			EXPECT_TRUE(mover->getCloseObjects()->contains(entry));
			EXPECT_TRUE(entry->getCloseObjects()->contains(entries.front()));
		}
	}

	~GroundNeighbors() {
		for (auto& entry : entries) {
			entry->removeInRangeObjects();
			tree.remove(entry);
		}
	}
};

TEST(ServerPerformance, RepeatedQueriesKeepBothSidesOfVisibility) {
	GroundNeighbors neighbors(64);
	neighbors.query();
	neighbors.verify();
	neighbors.query();
	neighbors.verify();
}

class LoggingSetting {
	const String key = "Core3.TransactionLog.Enabled";
	bool saved = ConfigManager::instance()->getBool(key, false);

public:
	void set(bool value) {
		ConfigManager::instance()->setBool(key, value);
	}

	~LoggingSetting() {
		set(saved);
	}
};

TEST(ServerPerformance, LoggingChangesPreserveCompleteRecords) {
	LoggingSetting logging;
	logging.set(false);
	TransactionLog inactive(TrxCode::EXPERIENCE, nullptr);
	inactive.addState("value", 10);
	inactive.setExperience("combat", 3, 30);
	EXPECT_FALSE(inactive.isEnabled());

	logging.set(true);
	EXPECT_FALSE(inactive.isEnabled());
	EXPECT_FALSE(inactive.newChild().isEnabled());
	TransactionLog active(TrxCode::EXPERIENCE, nullptr);
	EXPECT_TRUE(active.isEnabled());
	active.setWriteLog(false);
	active.addState("value", 20);
	active.setExperience("combat", 4, 34);
	active.setWriteLog(true);
	EXPECT_TRUE(active.isEnabled());
	auto record = JSONSerializationType::parse(active.toStringData().toCharArray());
	active.discard();
	EXPECT_EQ(20, record["state"]["value"]);
	EXPECT_EQ("combat", record["transaction"]["xpType"]);
	EXPECT_EQ(4, record["transaction"]["xpAdd"]);
	EXPECT_EQ(34, record["transaction"]["xpTotal"]);
}

#ifdef TRACE_BLOCK_TIME
TEST(ServerPerformance, LockTimingChangesOnTaskBoundaries) {
	const String key = "TaskManager.lockTimingSampleEvery";
	const int saved = Core::getIntProperty(key, 0);
	auto manager = Core::getTaskManager();
	// Use one worker so the two sampling intervals don't land on different workers.
	manager->initializeCustomQueue("TimingTest", 1);
	auto run = [manager] {
		auto result = std::make_shared<std::promise<bool>>();
		auto future = result->get_future();
		manager->executeTask([result] {
			auto worker = Thread::getCurrentThread()->asTaskWorkerThread();
			Mutex lock;
			auto before = worker->getMutexWaitTime();
			for (int i = 0; i < 100; ++i) {
				lock.lock();
				lock.unlock();
			}
			result->set_value(worker->getMutexWaitTime() > before);
		}, "MeasureLocks", "TimingTest");
		if (future.wait_for(std::chrono::seconds(10)) != std::future_status::ready) {
			ADD_FAILURE() << "TimingTest worker did not finish";
			return false;
		}
		return future.get();
	};
	Core::setIntProperty(key, 1);
	EXPECT_TRUE(run());
	Core::setIntProperty(key, 2);
	EXPECT_FALSE(run());
	EXPECT_TRUE(run());
	Core::setIntProperty(key, 0);
	EXPECT_FALSE(run());
	Core::setIntProperty(key, saved);
}
#endif

// Opt in with --gtest_also_run_disabled_tests --gtest_filter=ServerBenchmarks.*
template<class F>
void measure(const char* name, int iterations, F operation) {
	using namespace std::chrono;
	std::array<double, 11> samples;
	operation();
	for (auto& sample : samples) {
		auto start = steady_clock::now();
		for (int i = 0; i < iterations; ++i)
			operation();
		sample = duration<double, std::nano>(steady_clock::now() - start).count() / iterations;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("%s median %.2f ns/op (11 runs of %d)\n", name, samples[5], iterations);
}

TEST(ServerBenchmarks, DISABLED_GroundVisibility) {
	GroundNeighbors neighbors(512);
	neighbors.query();
	neighbors.verify();
	measure("Ground visibility (512 entries)", 200, [&] { neighbors.query(); });
	neighbors.verify();
}

TEST(ServerBenchmarks, DISABLED_PendingTasks) {
	measure("PendingTasksMap construct + destroy", 1000, [] { PendingTasksMap tasks; });
}

TEST(ServerBenchmarks, DISABLED_TransactionLog) {
	LoggingSetting logging;
	auto record = [] {
		TransactionLog trx(TrxCode::EXPERIENCE, nullptr);
		trx.addState("applyModifiers", true);
		trx.addState("speciesModifier", 1.f);
		trx.addState("buffMultiplier", 1.f);
		trx.addState("localMultiplier", 2.f);
		trx.addState("globalExpMultiplier", 1.f);
		trx.setExperience("combat", 10, 150);
		// Measure record construction and teardown without emitting audit events.
		trx.discard();
	};
	logging.set(false);
	measure("Disabled XP log", 10000, record);
	logging.set(true);
	measure("Enabled XP log (no disk I/O)", 1000, record);
}

TEST(ServerBenchmarks, DISABLED_Locks) {
	auto done = std::make_shared<std::promise<void>>();
	auto finished = done->get_future();
	Core::getTaskManager()->executeTask([done] {
		Mutex mutex;
		ReadWriteLock rw;
		measure("Worker mutex", 200000, [&] { mutex.lock(); mutex.unlock(); });
		measure("Worker read lock", 200000, [&] { rw.rlock(); rw.runlock(); });
		measure("Worker write lock", 200000, [&] { rw.wlock(); rw.unlock(); });
		done->set_value();
	}, "BenchmarkLocks");
	ASSERT_EQ(std::future_status::ready, finished.wait_for(std::chrono::seconds(30)));
}
} // namespace
