/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#include "engine/stm/TransactionalMemoryManager.h"

#include "TaskWorkerThread.h"
#include "TaskQueue.h"

#include "MetricsManager.h"

#include <ostream>
#include <fstream>

#define STATS_MAX_MYSQL_QUERIES 1000
#define STATS_STATSD_SAMPLE 0

namespace TaskManagerNs {
	// Worker-local. Read settings only at task boundaries, never from a lock hook.
	struct TaskDiagnostics {
		int version = -1;
		int sampleEvery = 0;
		int untilSample = 0;
		bool slowTaskLog = false;
		uint64 slowTaskLogMs = 40;

		void refresh() {
			const int currentVersion = Core::getPropertiesVersion();
			if (version == currentVersion)
				return;

#ifdef TRACE_BLOCK_TIME
			const int interval = Core::getIntProperty("TaskManager.lockTimingSampleEvery", 0);
#else
			constexpr int interval = 0;
#endif
			const int logging = Core::getIntProperty("TaskManager.slowTaskLog", 0);
			const int threshold = Core::getIntProperty("TaskManager.slowTaskLogTimeMs", 40);

			// A concurrent write may have split the reads across versions. Retry
			// on the next task without interrupting the current sampling cadence.
			if (currentVersion != Core::getPropertiesVersion())
				return;

			if (interval != sampleEvery)
				untilSample = sampleEvery = interval;

			slowTaskLog = logging > 0;
			slowTaskLogMs = threshold < 0 ? 40 : threshold;
			version = currentVersion;
		}

		// Per worker, 0 disables timing, 1 measures every task, N every Nth task.
		bool sampleLocks() {
			if (sampleEvery <= 0 || --untilSample > 0)
				return false;

			untilSample = sampleEvery;
			return true;
		}
	};

	void checkForDBHandle(AtomicBoolean& initializeDbHandles) {
		if (initializeDbHandles.get(std::memory_order_seq_cst)) {
			static const bool runDBHandleInitialization = Core::getIntProperty("TaskManager.initDBHandles", 1);

			if (runDBHandleInitialization) {
				//info("initializing db handles", true);

				auto dbManager = ObjectDatabaseManager::instance();
				auto dbCount = dbManager->getTotalDatabaseCount();

				for (int i = 0; i < dbCount; i++) {
					dbManager->getDatabase(i)->getDatabaseHandle();
				}
			}

			initializeDbHandles = false;
		}
	}
}

TaskWorkerThread::TaskWorkerThread(const String& s, TaskQueue* queue, int cpu, bool blockDuringSave) : ServiceThread(s) {
	setInfoLogLevel();
	setGlobalLogging(true);

	this->cpu = cpu;
	this->queue = queue;
	this->blockDuringSave = blockDuringSave;

	pauseWorker = false;
	initializeDBHandles = false;

	currentTask = nullptr;

	totalBdbTime = 0;
	totalBdbQueries = 0;

	//modifiedObjects.setNoDuplicateInsertPlan();

#ifdef COLLECT_TASKSTATISTICS
	totalTaskRunCount = 0;
	totalBdbReadCount = 0;

	samplingRate = STATS_STATSD_SAMPLE;
	bdbSamplingRate = STATS_STATSD_SAMPLE;
#endif
}

TaskWorkerThread::~TaskWorkerThread() {
}

void TaskWorkerThread::start() {
	debug("started");

	ServiceThread::start(false);
}

void TaskWorkerThread::signalDBHandleInitialize() {
	initializeDBHandles.set(true, std::memory_order_seq_cst);

	queue->wake();
}

void TaskWorkerThread::logTask(const char* taskName, uint64 elapsedTime, bool sampled) const {
	auto elapsedTimeMs = elapsedTime / 1000000;

	static const String slowTaskFilename = Core::getProperty("TaskManager.slowTaskLogFile", "");
	static const auto ignoreTasks = Core::getPropertyVector("TaskManager.slowTaskLogIgnore");

	const String taskNameString = taskName;

	if (!ignoreTasks.contains(taskNameString)) {
		StringBuffer stream;
		stream << taskNameString << " took " << msToString(elapsedTimeMs);
		if (sampled) {
			stream << ", lock acquisition time " << nsToString(lockTiming.nanos);
			stream << " across " << commas << lockTiming.count << " acquisitions";
		} else {
			stream << ", lock timing not sampled";
		}
		stream << ", spent in bdb " << nsToString(totalBdbTime);
		stream << " for " << totalBdbQueries << " queries";

		if (!slowTaskFilename.isEmpty()) {
			static Logger customLogger = []() {
				Logger log("SlowTaskLogger");

				log.setGlobalLogging(false);
				log.setFileLogger(slowTaskFilename, true, true);
				log.setLogLevelToFile(false);
				log.setRotateLogSizeMB(Core::getIntProperty("TaskManager.slowTaskLogMB", 100));

				return log;
			}();

			stream << " in " << getLoggingName();

			customLogger.log(stream);
		} else {
			warning(stream);
		}
	}
}

void TaskWorkerThread::run() {
	if (cpu) {
		assignToCPU(cpu);
	}

	TaskManagerNs::checkForDBHandle(initializeDBHandles);

	TaskManagerNs::TaskDiagnostics diagnostics;
	TaskQueue::Consumer consumer(*queue);

	while (doRun) {
		auto task = consumer.next();

		blockMutex.lock();

		if (task == nullptr) {
			blockMutex.unlock();

			do {
				Thread::sleep(1);
				Thread::yield();
			} while (pauseWorker.get(std::memory_order_seq_cst));

			TaskManagerNs::checkForDBHandle(initializeDBHandles);

			continue;
		}

		TaskManagerNs::checkForDBHandle(initializeDBHandles);
		lockTiming = {};
		totalBdbTime = 0;
		totalBdbQueries = 0;

		diagnostics.refresh();
		const bool sampled = diagnostics.sampleLocks();
		if (sampled)
			activeLockTiming() = &lockTiming;

		try {
			currentTask = task;

			task->doExecute();
		} catch (const Exception& e) {
			e.printStackTrace();
		} catch (...) {
			error("unreported Exception caught");
		}

		if (sampled)
			activeLockTiming() = nullptr;

		currentTask = nullptr;

		uint64 elapsedTime = task->getLastElapsedTime();

		blockMutex.unlock();

		const bool shouldLog = diagnostics.slowTaskLog && elapsedTime / 1000000 >= diagnostics.slowTaskLogMs;
#ifdef COLLECT_TASKSTATISTICS
		const char* taskName = task->getTaskName();
#else
		const char* taskName = shouldLog ? task->getTaskName() : nullptr;
#endif
		if (taskName && shouldLog)
			logTask(taskName, elapsedTime, sampled);

#ifdef COLLECT_TASKSTATISTICS
		Locker guard(&tasksStatsGuard);

		auto entry = tasksStatistics.getEntry(taskName);

		if (entry == nullptr) {
			RunStatistics stats;

			stats.totalRunCount = 1;
			stats.totalRunTime = elapsedTime;
			stats.maxRunTime = elapsedTime;
			stats.minRunTime = elapsedTime;

			tasksStatistics.put(taskName, stats);
		} else {
			RunStatistics& stats = entry->getValue();

			stats.totalRunTime += elapsedTime;

			if (stats.maxRunTime < elapsedTime) {
				stats.maxRunTime = elapsedTime;
			}

			if (stats.minRunTime > elapsedTime) {
				stats.minRunTime = elapsedTime;
			}

			++stats.totalRunCount;
		}

		if (task->getStatsSampleRate()) {
			++totalTaskRunCount;

			if (samplingRate && ((totalTaskRunCount % samplingRate) == 0)) {
				char fullTaskName[256];
				snprintf(fullTaskName, 256, "engine3.tasks.%s", taskName);

				char metricsValue[48];
				snprintf(metricsValue, 48, "%g", (double) elapsedTime / 1000000);

				char sampleValue[48];
				snprintf(sampleValue, 48, "%g", 1.f / samplingRate);

				MetricsManager::instance()->publish(fullTaskName, metricsValue, "ms", sampleValue);
			}
		}
#endif

		task->release();

		task = nullptr;

		if (pauseWorker) {
			consumer.finish();
			while (pauseWorker) {
				Thread::sleep(1);
				Thread::yield();
			}
		}
	}
}

void TaskWorkerThread::addBDBReadStats(const String& dbName, uint64 elapsedTime) {
	totalBdbTime += elapsedTime;
	totalBdbQueries++;

#ifdef COLLECT_TASKSTATISTICS
	Locker guard(&tasksStatsGuard);

	auto entry = bdbReadStatistics.find(dbName);

	RunStatistics* stats = nullptr;

	if (entry == -1) {
		RunStatistics stats;

		stats.totalRunCount = 1;
		stats.totalRunTime = elapsedTime;
		stats.maxRunTime = elapsedTime;
		stats.minRunTime = elapsedTime;

		bdbReadStatistics.put(dbName, stats);
	} else {
		RunStatistics& stats = bdbReadStatistics.elementAt(entry).getValue();

		stats.totalRunTime += elapsedTime;

		if (stats.maxRunTime < elapsedTime) {
			stats.maxRunTime = elapsedTime;
		}

		if (stats.minRunTime > elapsedTime) {
			stats.minRunTime = elapsedTime;
		}

		++stats.totalRunCount;
	}

	if (bdbSamplingRate && ((++totalBdbReadCount % bdbSamplingRate) == 0)) {
		char metricsValue[48];
		snprintf(metricsValue, 48, "%g", (double) elapsedTime / 1000000);

		char sampleValue[48];
		snprintf(sampleValue, 48, "%g", 1.f / bdbSamplingRate);

		MetricsManager::instance()->publish("engine3.tasks.berkeleydb.getdata", metricsValue, "ms", sampleValue);
	}
#endif
}

#ifdef COLLECT_TASKSTATISTICS
HashTable<String, RunStatistics> TaskWorkerThread::getTasksStatistics() {
	ReadLocker locker(&tasksStatsGuard);

	auto ret = tasksStatistics;

	return ret;
}

VectorMap<String, RunStatistics> TaskWorkerThread::getLuaTasksStatistics() {
	ReadLocker locker(&tasksStatsGuard);

	VectorMap<String, RunStatistics> ret = luaTasksStatistics;

	return ret;
}

VectorMap<String, RunStatistics> TaskWorkerThread::getBDBReadStatistics() {
	ReadLocker locker(&tasksStatsGuard);

	VectorMap<String, RunStatistics> ret = bdbReadStatistics;

	return ret;
}

VectorMap<String, RunStatistics> TaskWorkerThread::getMysqlStatistics() {
	ReadLocker locker(&tasksStatsGuard);

	VectorMap<String, RunStatistics> ret = mysqlStatistics;

	return ret;
}

void TaskWorkerThread::clearTaskStatistics() {
	Locker locker(&tasksStatsGuard);

	tasksStatistics.removeAll();
	luaTasksStatistics.removeAll();
	bdbReadStatistics.removeAll();
	mysqlStatistics.removeAll();
}

void TaskWorkerThread::setStatsDSamplingRate(int val) {
	samplingRate = val;
}

void TaskWorkerThread::setStatsDBdbSamplingRate(int val) {
	bdbSamplingRate = val;
}

void TaskWorkerThread::addLuaTaskStats(const String& taskName, uint64 elapsedTime) {
	Locker guard(&tasksStatsGuard);

	auto entry = luaTasksStatistics.find(taskName);

	RunStatistics* stats = nullptr;

	if (entry == -1) {
		RunStatistics stats;

		stats.totalRunCount = 1;
		stats.totalRunTime = elapsedTime;
		stats.maxRunTime = elapsedTime;
		stats.minRunTime = elapsedTime;

		luaTasksStatistics.put(taskName, stats);
	} else {
		RunStatistics& stats = luaTasksStatistics.elementAt(entry).getValue();

		stats.totalRunTime += elapsedTime;

		if (stats.maxRunTime < elapsedTime) {
			stats.maxRunTime = elapsedTime;
		}

		if (stats.minRunTime > elapsedTime) {
			stats.minRunTime = elapsedTime;
		}

		++stats.totalRunCount;
	}
}

void TaskWorkerThread::addMysqlStats(const String& query, uint64 elapsedTime) {
	Locker guard(&tasksStatsGuard);

	auto entry = mysqlStatistics.find(query);

	RunStatistics* stats = nullptr;

	if (entry == -1) {
		if (mysqlStatistics.size() >= STATS_MAX_MYSQL_QUERIES)
			mysqlStatistics.remove(0);

		RunStatistics stats;

		stats.totalRunCount = 1;
		stats.totalRunTime = elapsedTime;
		stats.maxRunTime = elapsedTime;
		stats.minRunTime = elapsedTime;

		mysqlStatistics.put(query, stats);
	} else {
		RunStatistics& stats = mysqlStatistics.elementAt(entry).getValue();

		stats.totalRunTime += elapsedTime;

		if (stats.maxRunTime < elapsedTime) {
			stats.maxRunTime = elapsedTime;
		}

		if (stats.minRunTime > elapsedTime) {
			stats.minRunTime = elapsedTime;
		}

		++stats.totalRunCount;
	}
}

#ifdef CXX11_COMPILER
void TaskWorkerThread::addLuaTaskStats(String&& taskName, uint64 elapsedTime) {
	Locker guard(&tasksStatsGuard);

	auto entry = luaTasksStatistics.find(taskName);

	RunStatistics* stats = nullptr;

	if (entry == -1) {
		RunStatistics stats;

		stats.totalRunCount = 1;
		stats.totalRunTime = elapsedTime;
		stats.maxRunTime = elapsedTime;
		stats.minRunTime = elapsedTime;

		luaTasksStatistics.put(std::move(taskName), std::move(stats));
	} else {
		RunStatistics& stats = luaTasksStatistics.elementAt(entry).getValue();

		stats.totalRunTime += elapsedTime;

		if (stats.maxRunTime < elapsedTime) {
			stats.maxRunTime = elapsedTime;
		}

		if (stats.minRunTime > elapsedTime) {
			stats.minRunTime = elapsedTime;
		}

		++stats.totalRunCount;
	}
}
#endif
#endif

void TaskWorkerThread::stop() {
	ServiceThread::stop();

	info("stopped");
}

void TaskWorkerThread::setPause(bool val) {
	pauseWorker = val;

	if (val) {
		queue->wake();
	}
}
