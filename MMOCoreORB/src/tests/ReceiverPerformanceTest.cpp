#include "gtest/gtest.h"
#include "server/zone/QuadTree.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <functional>
#include <future>
#include <vector>

namespace {
using server::zone::CloseObjectsVector;
using server::zone::QuadTree;
using server::zone::TreeEntry;
using server::zone::TreeEntryImplementation;

class ReceiverImplementation : public TreeEntryImplementation {
public:
	int inserts = 0;
	int updates = 0;
	int removals = 0;

	ReceiverImplementation(TreeEntry* entry, int flags) {
		_initializeImplementation();
		_setStub(entry);
		receiverFlags = flags;
	}

	void setFlags(int flags) { receiverFlags = flags; }
	void notifyInsert(TreeEntry*) override { ++inserts; }
	void notifyPositionUpdate(TreeEntry*) override { ++updates; }
	void notifyDissapear(TreeEntry*) override { ++removals; }
};

class ReceiverEntry : public TreeEntry {
public:
	ReceiverEntry(uint64 id, int flags) : TreeEntry(DummyConstructorParameter::instance()) {
		_setImplementation(new ReceiverImplementation(this, flags));
		_setObjectID(id);
	}

	ReceiverImplementation* receiver() const {
		return static_cast<ReceiverImplementation*>(_getImplementationForRead());
	}
};

constexpr int playerFlags = CloseObjectsVector::PLAYERTYPE | CloseObjectsVector::CREOTYPE;
TEST(ReceiverPerformance, DuplicatesStillNotifyPositionAndReleaseOnce) {
	Reference<ReceiverEntry*> observer = new ReceiverEntry(1, playerFlags);
	Reference<TreeEntry*> target = new ReceiverEntry(2, playerFlags);
	observer->setCloseObjects(new CloseObjectsVector());
	const auto refs = target->getReferenceCount();

	observer->addInRangeObject(target);
	const auto insertedRefs = target->getReferenceCount();
	EXPECT_GT(insertedRefs, refs);
	observer->addInRangeObject(target);
	observer->addInRangeObject(target, false);
	EXPECT_EQ(1, observer->receiver()->inserts);
	EXPECT_EQ(1, observer->receiver()->updates);
	EXPECT_EQ(1, observer->getCloseObjects()->size());
	EXPECT_EQ(insertedRefs, target->getReferenceCount());
	observer->removeInRangeObject(target);
	observer->removeInRangeObject(target);
	EXPECT_EQ(1, observer->receiver()->removals);
	EXPECT_EQ(refs, target->getReferenceCount());
}

TEST(ReceiverPerformance, TracksMaskChangesAndRemovesTheRegisteredTypes) {
	CloseObjectsVector close;
	Reference<TreeEntry*> other = new ReceiverEntry(2, 0);
	Reference<TreeEntry*> entry = new ReceiverEntry(1, 0);
	auto receiver = static_cast<ReceiverEntry*>(entry.get())->receiver();
	auto check = [&](uint32 type, bool expected) {
		Vector<TreeEntry*> entries;
		close.safeCopyReceiversTo(entries, type);
		ASSERT_EQ(expected ? 1 : 0, entries.size());
		if (expected)
			EXPECT_EQ(entry.get(), entries.get(0));
	};
	close.put(other);
	int index = close.put(entry);
	ASSERT_NE(-1, index);
	receiver->setFlags(playerFlags);
	EXPECT_EQ(-1, close.put(entry.get()));
	check(CloseObjectsVector::PLAYERTYPE, true);
	check(CloseObjectsVector::CREOTYPE, true);

	receiver->setFlags(CloseObjectsVector::CREOTYPE | CloseObjectsVector::SHIPTYPE);
	EXPECT_EQ(-1, close.put(entry));
	check(CloseObjectsVector::PLAYERTYPE, false);
	check(CloseObjectsVector::CREOTYPE, true);
	check(CloseObjectsVector::SHIPTYPE, true);

	receiver->setFlags(0);
	EXPECT_EQ(entry.get(), close.remove(index).get());
	check(CloseObjectsVector::CREOTYPE, false);
	check(CloseObjectsVector::SHIPTYPE, false);
	EXPECT_TRUE(close.drop(other));
	receiver->setFlags(CloseObjectsVector::STRUCTURETYPE);
	close.put(entry);
	receiver->setFlags(0);
	ASSERT_TRUE(close.drop(entry));
	check(CloseObjectsVector::STRUCTURETYPE, false);
	EXPECT_EQ(0, close.size());
}

TEST(ReceiverPerformance, PreservesOrderAcrossInsertionErasureAndReuse) {
	CloseObjectsVector close;
	std::array<Reference<TreeEntry*>, 32> entries;
	for (int i = 0; i < 32; ++i) {
		entries[i] = new ReceiverEntry(i + 1, 1 << (i % CloseObjectsVector::SIZE));
		int index = close.put(entries[i]);
		ASSERT_GE(index, 0);
		EXPECT_EQ(entries[i].get(), close.get(index).get());
	}

	auto check = [&] {
		for (int i = 1; i < close.size(); ++i)
			EXPECT_GT(close.get(i - 1).compareTo(close.get(i)), 0);
		for (int bit = 0; bit < CloseObjectsVector::SIZE; ++bit) {
			Vector<ManagedReference<TreeEntry*>> collected;
			close.safeCopyReceiversTo(collected, 1u << bit);
			int index = 0;
			for (int i = bit; i < 32; i += CloseObjectsVector::SIZE) {
				if (!close.contains(entries[i]))
					continue;
				ASSERT_LT(index, collected.size());
				EXPECT_EQ(entries[i].get(), collected.get(index++).get());
			}
			EXPECT_EQ(index, collected.size());
		}
	};
	check();
	for (int i = 0; i < 32; i += 3)
		EXPECT_TRUE(close.drop(entries[i]));
	check();
	for (auto& entry : entries)
		close.put(entry.get());
	check();
	close.removeAll(0, 0);
	EXPECT_EQ(0, close.size());
	check();

	Reference<TreeEntry*> movable = entries[4];
	EXPECT_EQ(0, close.put(std::move(movable)));
	EXPECT_EQ(nullptr, movable.get());
	movable = entries[4];
	EXPECT_EQ(-1, close.put(std::move(movable)));
	EXPECT_EQ(entries[4].get(), movable.get());
	check();
}

void exerciseConcurrentSnapshots(bool registered) {
	class Worker : public Thread {
		std::function<void()> callback;
	public:
		explicit Worker(std::function<void()> run) : callback(std::move(run)) {}
		void run() override { callback(); }
	};

	CloseObjectsVector close;
	std::array<Reference<TreeEntry*>, 48> entries;
	for (int i = 0; i < 48; ++i)
		entries[i] = new ReceiverEntry(i + 1, playerFlags);

	std::promise<void> start;
	auto gate = start.get_future().share();
	auto writer = [&](int offset) {
		gate.wait();
		for (int pass = 0; pass < 32; ++pass) {
			for (int i = offset; i < 48; i += 2) {
				close.put(entries[i]);
				close.put(entries[i]);
				if (pass != 31)
					close.drop(entries[i]);
			}
		}
	};
	auto read = [&] {
		gate.wait();
		for (int pass = 0; pass < 256; ++pass) {
			Vector<ManagedReference<TreeEntry*>> snapshot;
			close.safeCopyReceiversTo(snapshot, CloseObjectsVector::PLAYERTYPE);
			for (int i = 1; i < snapshot.size(); ++i)
				EXPECT_LT(snapshot.get(i - 1)->getObjectID(), snapshot.get(i)->getObjectID());
		}
	};
	if (registered) {
		Worker reader(read);
		Worker first([&] { writer(0); });
		Worker second([&] { writer(1); });
		reader.start();
		first.start();
		second.start();
		start.set_value();
		first.join();
		second.join();
		reader.join();
	} else {
		auto reader = std::async(std::launch::async, read);
		auto first = std::async(std::launch::async, writer, 0);
		auto second = std::async(std::launch::async, writer, 1);
		start.set_value();
		first.get();
		second.get();
		reader.get();
	}
	EXPECT_EQ(48, close.size());
	Vector<TreeEntry*> creatures;
	close.safeCopyReceiversTo(creatures, CloseObjectsVector::CREOTYPE);
	ASSERT_EQ(48, creatures.size());
	for (int i = 0; i < 48; ++i)
		EXPECT_EQ(entries[i].get(), creatures.get(i));
}

TEST(ReceiverPerformance, ReadersSeeCompleteSnapshotsUnderConcurrentUpdates) {
	exerciseConcurrentSnapshots(true);
}

#ifndef TRACE_LOCKS
// The optional ownership tracer only accepts registered Engine3 writers.
TEST(ReceiverPerformance, NativeThreadsAlsoSerializeRegistration) {
	exerciseConcurrentSnapshots(false);
}
#endif

constexpr int crowdSize = 512;

struct ReceiverCrowd {
	QuadTree tree{-8192, -8192, 8192, 8192};
	std::vector<Reference<TreeEntry*>> entries;

	explicit ReceiverCrowd(bool mixed) {
		const int masks[] = {playerFlags, CloseObjectsVector::CREOTYPE, CloseObjectsVector::COLLIDABLETYPE, 0};
		for (int i = 0; i < crowdSize; ++i) {
			Reference<TreeEntry*> entry = new ReceiverEntry(i + 1, mixed ? masks[i % 4] : 0);
			entry->initializePosition(1.f + 4 * (i % 24), 0.f, 1.f + 4 * (i / 24));
			entry->setCloseObjects(new CloseObjectsVector());
			tree.insert(entry);
			entries.push_back(entry);
		}
	}

	void query() { tree.safeInRange(entries.front(), 192.f); }

	~ReceiverCrowd() {
		for (auto& entry : entries) {
			entry->removeInRangeObjects();
			tree.remove(entry);
		}
	}
};

template<class F>
void measureReceiver(const char* name, int count, F operation) {
	using namespace std::chrono;
	std::array<double, 11> samples;
	for (auto& sample : samples) {
		const auto start = steady_clock::now();
		for (int i = 0; i < count; ++i)
			operation(i);
		sample = duration<double, std::nano>(steady_clock::now() - start).count() / count;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Receiver %s median %.2f ns/op\n", name, samples[5]);
}

TEST(ServerBenchmarks, DISABLED_ReceiverRegistration) {
	std::printf("CloseObjectsVector size %zu\n", sizeof(CloseObjectsVector));
	for (bool mixed : {false, true}) {
		ReceiverCrowd crowd(mixed);
		crowd.query();
		auto close = crowd.entries.front()->getCloseObjects();
		ASSERT_EQ(crowdSize, close->size());
		measureReceiver(mixed ? "mixed-query" : "untyped-query", 96, [&](int) { crowd.query(); });
		if (!mixed)
			continue;

		measureReceiver("mixed-duplicate", 65536, [&](int i) {
			close->put(crowd.entries[(i * 79) % crowdSize]);
		});
		measureReceiver("player-duplicate", 65536, [&](int i) {
			close->put(crowd.entries[(i * 4 * 79) % crowdSize].get());
		});
		measureReceiver("mixed-churn", 4096, [&](int i) {
			auto& entry = crowd.entries[(i * 79) % crowdSize];
			close->drop(entry);
			close->put(entry);
		});
		ASSERT_EQ(crowdSize, close->size());
		Vector<TreeEntry*> players;
		close->safeCopyReceiversTo(players, CloseObjectsVector::PLAYERTYPE);
		ASSERT_EQ(crowdSize / 4, players.size());
		for (int i = 0; i < players.size(); ++i)
			EXPECT_EQ(crowd.entries[4 * i].get(), players.get(i));
	}
}
} // namespace
