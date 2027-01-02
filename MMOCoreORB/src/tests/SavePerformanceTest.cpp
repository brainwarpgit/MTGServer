#include "gtest/gtest.h"
#include "engine/core/ManagedObject.h"
#include "engine/orb/db/FullSave.h"
#include "engine/orb/db/IncrementalSave.h"
#include "engine/orb/db/SaveWorkerSignal.h"
#include "engine/service/proto/BaseProtocol.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <thread>
#include <vector>
#ifndef PLATFORM_WIN
#include <db.h>
#include <dirent.h>
#include <unistd.h>
#endif

namespace {
class SaveAdapter final : public DistributedObjectAdapter {
public:
	explicit SaveAdapter(ManagedObject* object) : DistributedObjectAdapter(object) {
		setStub(object);
	}

	void invokeMethod(uint32, DistributedMethod*) override {}
};

class SaveFixture {
public:
	DistributedObjectDirectory directory;
	std::vector<Reference<ManagedObject*>> objects;

	ManagedObject* add(bool persistent = true) {
		Reference<ManagedObject*> object = new ManagedObject();
		object->_setObjectID(objects.size() + 1);
		if (persistent)
			object->setPersistent(1);
		object->_setUpdated(false);
		directory.add(object->_getObjectID(), new SaveAdapter(object));
		objects.push_back(object);
		return object;
	}
};

TEST(SavePerformance, FullScanPreservesDirectoryOrderAndDispatchesDeletesLast) {
	SaveFixture fixture;
	ArrayList<DistributedObject*> updates, deletions, retired;
	FullSave batch{updates, deletions, retired};
	batch.collect(fixture.directory, 16, false, nullptr, [](int, auto) { FAIL() << "Empty directory dispatched work"; });

	for (int i = 0; i < 129; ++i)
		fixture.add()->_setUpdated(true);
	auto transient = fixture.add(false);
	transient->_setUpdated(true);
	auto deleted = fixture.add();
	deleted->_setUpdated(true);
	deleted->_setMarkedForDeletion(true);
	auto historical = fixture.add();
	historical->_setMarkedForDeletion(true);
	historical->_setDeletedFromDatabase(true);
	auto unreferenced = fixture.add();
	fixture.objects.pop_back(); // Only the directory holds this object.
	ASSERT_EQ(2u, unreferenced->getReferenceCount());

	std::vector<DistributedObject*> expected;
	auto iterator = fixture.directory.getObjectHashTable().iterator();
	while (iterator.hasNext()) {
		auto object = iterator.getNextValue()->getStub();
		if (object->_getObjectID() <= 129)
			expected.push_back(object);
	}

	VectorMap<String, int> totals;
	totals.setNullValue(0);
	int dispatched = 0;
	DistributedObject** published = nullptr;
	batch.collect(fixture.directory, 16, false, &totals, [&](int count, auto deletes) {
		if (!published)
			published = updates.begin();
		EXPECT_EQ(published, updates.begin()); // Published slices must never move.
		EXPECT_EQ(dispatched < 128 ? 16 : 1, count);
		dispatched += count;
		EXPECT_EQ(dispatched, updates.size());
		EXPECT_EQ(dispatched == 129 ? &deletions : nullptr, deletes);
	});
	ASSERT_EQ(129, dispatched);
	ASSERT_EQ(expected.size(), updates.size());
	EXPECT_TRUE(std::equal(expected.begin(), expected.end(), updates.begin()));
	ASSERT_EQ(1, deletions.size());
	EXPECT_EQ(deleted, deletions.get(0));
	ASSERT_EQ(1, retired.size());
	EXPECT_EQ(unreferenced, retired.get(0));
	EXPECT_EQ(131, totals.get("isPersistent"));
	EXPECT_EQ(1, totals.get("isNotPersistent"));

	// Exact update batches still require a final, deletion-only dispatch.
	int jobs = 0;
	batch.collect(fixture.directory, 129, true, nullptr, [&](int count, auto deletes) {
		EXPECT_EQ(jobs == 0 ? 129 : 0, count);
		EXPECT_EQ(jobs == 0 ? nullptr : &deletions, deletes);
		++jobs;
	});
	EXPECT_EQ(2, jobs);
	EXPECT_EQ(2, deletions.size());
	EXPECT_TRUE(deletions.contains(deleted));
	EXPECT_TRUE(deletions.contains(historical));
}

TEST(SavePerformance, ClassReportSeparatesTypesAndPersistenceLevels) {
	class Other : public ManagedObject {};
	Reference<Other*> other = new Other();
	other->setPersistent(1);
	SaveFixture fixture;
	auto persistent = fixture.add();
	auto transient = fixture.add(false);
	SaveClassReport report;
	VectorMap<String, int> totals;
	totals.setNullValue(0);
	report.appendTo(totals);
	EXPECT_EQ(0, totals.size());
	report.count(persistent);
	report.count(transient);
	report.count(persistent);
	report.count(other.get());
	report.appendTo(totals);
	EXPECT_EQ(5, totals.size());
	EXPECT_EQ(3, totals.get("isPersistent"));
	EXPECT_EQ(1, totals.get("isNotPersistent"));
#if GCC_VERSION >= 40100
	EXPECT_EQ(2, totals.get("Persistent core::ManagedObject"));
	EXPECT_EQ(1, totals.get("Non-persistent core::ManagedObject"));
#endif
}

TEST(SavePerformance, DeduplicatesAcrossWorkersUsingFinalState) {
	SaveFixture fixture;
	auto changed = fixture.add();
	auto deleted = fixture.add();
	auto transient = fixture.add(false);
	auto clean = fixture.add();
	auto historical = fixture.add();
	changed->_setUpdated(true);
	deleted->_setUpdated(true);
	deleted->_setMarkedForDeletion(true);
	transient->_setUpdated(true);
	historical->_setMarkedForDeletion(true);
	historical->_setDeletedFromDatabase(true);

	ArrayList<DistributedObject*> first, second, deletes;
	first.emplace(changed);
	first.emplace(changed);
	first.emplace(deleted);
	second.emplace(deleted);
	second.emplace(changed);
	second.emplace(clean);
	second.emplace(transient);
	deletes.emplace(deleted);
	deletes.emplace(historical);

	IncrementalSave batch;
	batch.add(fixture.directory, &deletes);
	batch.add(fixture.directory, &first);
	batch.add(fixture.directory, &second);
	batch.add(fixture.directory, nullptr);
	ASSERT_EQ(1, batch.updates.size());
	ASSERT_EQ(1, batch.deletions.size());
	EXPECT_EQ(changed, batch.updates.get(0));
	EXPECT_EQ(deleted, batch.deletions.get(0));

	// Full workers change flags before the comparison takes place.
	changed->_setUpdated(false);
	deleted->_setDeletedFromDatabase(true);
	ArrayList<DistributedObject*> fullUpdates, fullDeletes;
	fullUpdates.emplace(changed);
	fullDeletes.emplace(deleted);
	EXPECT_TRUE(batch.matches(fullUpdates, fullDeletes));
	EXPECT_FALSE(batch.matches(fullDeletes, fullUpdates));
	fullUpdates.set(0, clean);
	EXPECT_FALSE(batch.matches(fullUpdates, fullDeletes));
	fullUpdates.emplace(changed);
	EXPECT_FALSE(batch.matches(fullUpdates, fullDeletes));
}

TEST(SavePerformance, IgnoresRemovedAndReplacedStubsBeforeReadingPersistence) {
	class Removed : public ManagedObject {
	public:
		bool isPersistent() const override {
			ADD_FAILURE() << "Attempted to read a stale stub";
			return true;
		}
	};
	SaveFixture fixture;
	auto current = fixture.add();
	current->_setUpdated(true);
	Reference<Removed*> removed = new Removed();
	removed->_setObjectID(100);
	removed->_setUpdated(true);
	Reference<Removed*> stale = new Removed();
	stale->_setObjectID(current->_getObjectID());
	stale->_setUpdated(true);
	ArrayList<DistributedObject*> records;
	records.emplace(removed.get());
	records.emplace(stale.get());
	records.emplace(current);
	IncrementalSave batch;
	batch.add(fixture.directory, &records);
	ASSERT_EQ(1, batch.updates.size());
	EXPECT_EQ(current, batch.updates.get(0));
	EXPECT_EQ(0, batch.deletions.size());
}

TEST(SavePerformance, RequiresFullScansAtStartupAfterMismatchAndPeriodically) {
	EXPECT_FALSE(IncrementalSave::canUseDelta(2, 0, 0));
	EXPECT_FALSE(IncrementalSave::canUseDelta(2, 1, -1));
	EXPECT_TRUE(IncrementalSave::canUseDelta(2, 1, 0));
	EXPECT_TRUE(IncrementalSave::canUseDelta(2, 2, 1));
	EXPECT_FALSE(IncrementalSave::canUseDelta(2, 3, 2));
	EXPECT_FALSE(IncrementalSave::canUseDelta(0, 1, 0));
	EXPECT_FALSE(IncrementalSave::canUseDelta(-1, 1, 0));
	IncrementalSave::requestFullScan();
	EXPECT_TRUE(IncrementalSave::takeFullScanRequest());
	EXPECT_FALSE(IncrementalSave::takeFullScanRequest());
}

TEST(SavePerformance, KeepsUnconfirmedDeletesInMemory) {
	SaveFixture fixture;
	auto object = fixture.add();
	EXPECT_TRUE(canCollectObject(object));
	object->_setUpdated(true);
	EXPECT_FALSE(canCollectObject(object));
	object->_setUpdated(false);
	object->_setMarkedForDeletion(true);
	EXPECT_FALSE(canCollectObject(object));
	object->_setDeletedFromDatabase(true);
	EXPECT_TRUE(canCollectObject(object));
}

TEST(SavePerformance, ThrottleUsesIndependentScanAndSuccessfulRemovalCounts) {
	EXPECT_FALSE(shouldThrottleCollection(99, 99, true, 10000, 100));
	EXPECT_TRUE(shouldThrottleCollection(103, 100, true, 10000, 100));
	EXPECT_FALSE(shouldThrottleCollection(104, 100, false, 10000, 100));
	EXPECT_TRUE(shouldThrottleCollection(10000, 150, false, 10000, 100));
	EXPECT_TRUE(shouldThrottleCollection(10000, 200, true, 10000, 100));
	EXPECT_FALSE(shouldThrottleCollection(10000, 200, true, 0, -1));
	EXPECT_FALSE(shouldThrottleCollection(10000, 200, true, -1, 0));
}

#ifndef PLATFORM_WIN
// A private Berkeley DB environment deliberately bypasses the broker singleton
// and its configured database paths. Persist actual ManagedObject wire data.
class SaveRecovery : public ::testing::Test {
protected:
	char home[64] = "/tmp/core3-save-XXXXXX";
	DB_ENV* env = nullptr;
	DB* db = nullptr;
	DB_TXN* txn = nullptr;
	bool created = false;

	void SetUp() override {
		created = mkdtemp(home) != nullptr;
		ASSERT_TRUE(created);
		ASSERT_NO_FATAL_FAILURE(openDatabase());
	}

	void openDatabase() {
		ASSERT_EQ(0, db_env_create(&env, 0));
		const int flags = DB_CREATE | DB_PRIVATE | DB_INIT_LOCK | DB_INIT_LOG | DB_INIT_TXN | DB_INIT_MPOOL | DB_RECOVER;
		ASSERT_EQ(0, env->open(env, home, flags, 0600));
		ASSERT_EQ(0, db_create(&db, env, 0));
		ASSERT_EQ(0, db->open(db, nullptr, "objects.db", nullptr, DB_BTREE, DB_CREATE | DB_AUTO_COMMIT, 0600));
	}

	void closeDatabase() {
		if (txn)
			EXPECT_EQ(0, txn->abort(txn));
		if (db)
			EXPECT_EQ(0, db->close(db, 0));
		if (env)
			EXPECT_EQ(0, env->close(env, 0));
		txn = nullptr;
		db = nullptr;
		env = nullptr;
	}

	void TearDown() override {
		closeDatabase();
		if (!created)
			return;
		DIR* dir = opendir(home);
		ASSERT_NE(nullptr, dir);
		while (auto file = readdir(dir)) {
			const std::string name = file->d_name;
			if (name != "." && name != "..")
				EXPECT_EQ(0, unlink((std::string(home) + "/" + name).c_str()));
		}
		closedir(dir);
		EXPECT_EQ(0, rmdir(home));
	}

	void store(const IncrementalSave& batch, bool commit) {
		ASSERT_EQ(0, env->txn_begin(env, nullptr, &txn, 0));
		DBT key{}, data{};
		uint64 id;
		key.data = &id;
		key.size = sizeof(id);
		for (auto object : batch.updates) {
			id = object->_getObjectID();
			ObjectOutputStream output;
			static_cast<ManagedObject*>(object)->writeObject(&output);
			data.data = output.getBuffer();
			data.size = output.size();
			ASSERT_EQ(0, db->put(db, txn, &key, &data, 0));
		}
		for (auto object : batch.deletions) {
			id = object->_getObjectID();
			ASSERT_EQ(0, db->del(db, txn, &key, 0));
		}
		const int status = commit ? txn->commit(txn, DB_TXN_SYNC) : txn->abort(txn);
		txn = nullptr;
		ASSERT_EQ(0, status);
	}
};

TEST_F(SaveRecovery, ReloadsCommittedUpdateAndDeleteAfterRollback) {
	SaveFixture fixture;
	auto kept = fixture.add();
	auto removed = fixture.add();
	ArrayList<DistributedObject*> records;
	records.emplace(kept);
	records.emplace(removed);
	kept->setPersistent(1);
	removed->setPersistent(1);
	IncrementalSave initial;
	initial.add(fixture.directory, &records);
	ASSERT_EQ(2, initial.updates.size());
	ASSERT_NO_FATAL_FAILURE(store(initial, true));

	kept->setPersistent(2);
	removed->setPersistent(2);
	removed->_setMarkedForDeletion(true);
	IncrementalSave committed;
	committed.add(fixture.directory, &records);
	committed.add(fixture.directory, &records);
	ASSERT_EQ(1, committed.updates.size());
	ASSERT_EQ(1, committed.deletions.size());
	ASSERT_NO_FATAL_FAILURE(store(committed, true));

	kept->setPersistent(3);
	removed->_setDeletedFromDatabase(true);
	IncrementalSave aborted;
	aborted.add(fixture.directory, &records);
	ASSERT_EQ(1, aborted.updates.size());
	ASSERT_EQ(0, aborted.deletions.size());
	ASSERT_NO_FATAL_FAILURE(store(aborted, false));
	closeDatabase();
	ASSERT_NO_FATAL_FAILURE(openDatabase());

	DBT key{}, value{};
	uint64 id = kept->_getObjectID();
	key.data = &id;
	key.size = sizeof(id);
	ASSERT_EQ(0, db->get(db, nullptr, &key, &value, 0));
	ObjectInputStream input(static_cast<char*>(value.data), value.size);
	Reference<ManagedObject*> loaded = new ManagedObject();
	loaded->readObject(&input);
	EXPECT_EQ(2, loaded->getPersistenceLevel());
	id = removed->_getObjectID();
	EXPECT_EQ(DB_NOTFOUND, db->get(db, nullptr, &key, &value, 0));
}
#endif

TEST(SavePerformance, WorkerRetainsEarlySignalsAndFinishesCopiesBeforeCommit) {
	using Job = SaveWorkerSignal::Job;
	SaveWorkerSignal work;
	// Submit the first job before the worker has even started waiting.
	work.submit(Job::Copy);
	int copies = 0;
	int commits = 0;
	int unexpected = 0;
	std::thread worker([&] {
		for (;;) {
			auto job = work.waitForJob();
			if (job == Job::Stop)
				return;
			if (job == Job::Copy) {
				++copies;
			} else if (job == Job::Commit) {
				++commits;
				if (copies != commits * 2)
					++unexpected;
			}
			work.finish();
		}
	});

	for (int round = 1; round <= 200; ++round) {
		if (round > 1)
			work.submit(Job::Copy);
		work.submit(Job::Copy);
		work.waitIdle();
		EXPECT_EQ(round * 2, copies);
		work.submit(Job::Commit);
		work.waitIdle();
		EXPECT_EQ(round, commits);
	}
	work.submit(Job::Stop);
	worker.join();
	EXPECT_EQ(0, unexpected);
}

TEST(ServerBenchmarks, DISABLED_SaveCommitWait) {
	using namespace std::chrono;
	using Job = SaveWorkerSignal::Job;
	constexpr int rounds = 5;
	std::array<double, rounds> samples;
	for (auto& sample : samples) {
		SaveWorkerSignal work;
		// A warm-up copy ensures startup time is outside the measurement.
		work.submit(Job::Copy);
		std::thread worker([&] {
			if (work.waitForJob() == Job::Copy)
				work.finish();
			if (work.waitForJob() == Job::Commit) {
				Thread::sleep(1);
				work.finish();
			}
		});
		work.waitIdle();
		auto start = steady_clock::now();
		work.submit(Job::Commit);
		work.waitIdle();
		sample = duration<double, std::milli>(steady_clock::now() - start).count();
		worker.join();
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Commit wait (1 ms worker) median %.3f ms\n", samples[rounds / 2]);
}

template<class F>
void measureSave(const char* label, int copies, int expectedCount, F run) {
	using namespace std::chrono;
	std::array<double, 11> samples;
	ASSERT_EQ(expectedCount, run());
	for (auto& sample : samples) {
		auto start = steady_clock::now();
		auto count = run();
		sample = duration<double, std::micro>(steady_clock::now() - start).count();
		ASSERT_EQ(expectedCount, count);
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Save %s (%d records per changed object) median %.2f us/batch\n", label, copies, samples[5]);
}

void measureFullSave(int total, bool report) {
	using namespace std::chrono;
	SaveFixture fixture;
	for (int i = 0; i < total; ++i) {
		auto object = fixture.add(i % 4 != 0);
		if ((i % 16) == 1)
			object->_setUpdated(true);
	}

	std::array<double, 11> samples;
	for (int pass = -1; pass < int(samples.size()); ++pass) {
		auto start = steady_clock::now();
		ArrayList<DistributedObject*> updates, deletions, retired;
		VectorMap<String, int> totals;
		totals.setNullValue(0);
		FullSave batch{updates, deletions, retired};
		int submitted = 0;
		batch.collect(fixture.directory, 15000, false, report ? &totals : nullptr,
			[&](int count, auto) { submitted += count; });
		const auto elapsed = duration<double, std::micro>(steady_clock::now() - start).count();
		ASSERT_EQ(total / 16, submitted);
		ASSERT_EQ(submitted, updates.size());
		ASSERT_TRUE(deletions.isEmpty());
		ASSERT_TRUE(retired.isEmpty());
		if (report) {
			ASSERT_EQ(3 * total / 4, totals.get("isPersistent"));
			ASSERT_EQ(total / 4, totals.get("isNotPersistent"));
			ASSERT_EQ(4, totals.size());
		}
		if (pass >= 0)
			samples[pass] = elapsed;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Save scan %d %s median %.2f us/batch\n", total, report ? "with report" : "without report", samples[5]);
}

TEST(ServerBenchmarks, DISABLED_SaveReport) {
	measureFullSave(32768, false);
	measureFullSave(32768, true);
	measureFullSave(262144, false);
}

TEST(ServerBenchmarks, DISABLED_IncrementalSave) {
	SaveFixture fixture;
	constexpr int total = 32768, changed = 2048;
	for (int i = 0; i < total; ++i)
		fixture.add();

	// Measure the same serialization + CRC work per submitted update, without
	// touching a live broker, database, transaction, or worker thread.
	auto serialize = [](DistributedObject* object) {
		ObjectOutputStream output(4096, 0);
		static_cast<ManagedObject*>(object)->writeObject(&output);
		BaseProtocol::generateCRC(&output);
	};
	for (int copies : {1, 4}) {
		std::array<ArrayList<DistributedObject*>, 4> workers;
		for (int i = 0; i < changed; ++i) {
			auto object = fixture.objects[i * (total / changed)].get();
			object->_setUpdated(true);
			for (int j = 0; j < copies; ++j)
				workers[(i + j) % workers.size()].emplace(object);
		}
		ArrayList<Pair<ArrayList<DistributedObject*>*, ArrayList<DistributedObject*>*>> records;
		for (auto& worker : workers)
			records.emplace(make_pair(&worker, static_cast<ArrayList<DistributedObject*>*>(nullptr)));

		auto select = [&](IncrementalSave& batch) {
			batch.collect(fixture.directory, records);
		};
		measureSave("worker serialization", copies, changed, [&] {
			IncrementalSave batch;
			select(batch);
			const int end = batch.updates.size();
			for (int i = 0; i < end; ++i)
				serialize(batch.updates.getUnsafe(i));
			return batch.updates.size();
		});
		measureSave("delta selection", copies, changed, [&] {
			IncrementalSave batch;
			select(batch);
			return batch.updates.size();
		});
		measureSave("full selection", copies, changed, [&] {
			ArrayList<DistributedObject*> updates, deletions, retired;
			FullSave batch{updates, deletions, retired};
			batch.collect(fixture.directory, 15000, false, nullptr, [](int, auto) {});
			return updates.size() + deletions.size();
		});
	}
}

TEST(ServerBenchmarks, DISABLED_GarbageCollectionThrottle) {
	// 99 removals, 40 skipped candidates, then the 100th removal.
	int removed = 0;
	int sleeps = 0;
	auto start = std::chrono::steady_clock::now();
	for (int i = 1; i <= 140; ++i) {
		const bool success = i <= 99 || i == 140;
		if (success)
			++removed;
		if (shouldThrottleCollection(i, removed, success, 10000, 100)) {
			++sleeps;
			Thread::sleep(25);
		}
	}
	auto ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
	std::printf("GC 140 candidates, %d sleeps %.2f ms\n", sleeps, ms);
	EXPECT_EQ(100, removed);
	EXPECT_EQ(1, sleeps);
}
} // namespace
