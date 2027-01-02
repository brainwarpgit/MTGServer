#include "gtest/gtest.h"
#include "server/zone/managers/combat/AreaCombat.h"
#include "server/zone/managers/combat/DefenderHitList.h"
#include "server/zone/objects/creature/CreatureObject.h"
#include "server/zone/packets/object/CombatAction.h"
#include "server/zone/packets/object/CombatSpam.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <future>
#include <memory>
#include <stdexcept>
#include <vector>

namespace {
using namespace std::chrono;
using Targets = SortedVector<ManagedReference<TangibleObject*>>;

Reference<TangibleObject*> target(uint64 id) {
	Reference<TangibleObject*> result = new TangibleObject();
	result->_setObjectID(id);
	result->initializeContainerObjectsMap();
	return result;
}

TEST(AreaCombatTest, LocksAndResolvesEligibleTargetsOnceInReverseOrder) {
	auto attacker = target(101);
	auto first = target(102);
	auto last = target(103);
	Locker lock(attacker);
	Targets remaining;
	remaining.add(first);
	remaining.add(attacker);
	remaining.add(nullptr);
	remaining.add(last);

	std::vector<uint64> order;
	auto result = AreaCombat::resolve(attacker, remaining, [&](TangibleObject* defender) {
		EXPECT_TRUE(attacker->isLockedByCurrentThread());
		EXPECT_TRUE(defender->isLockedByCurrentThread());
		order.push_back(defender->getObjectID());
		return defender == last.get() ? 7 : -1;
	});

	EXPECT_EQ((std::vector<uint64>{103, 102}), order);
	EXPECT_EQ(6, result.damage);
	EXPECT_EQ(0u, result.stalledPasses);
	EXPECT_TRUE(remaining.isEmpty());
	EXPECT_TRUE(attacker->isLockedByCurrentThread());
	ASSERT_TRUE(first->tryWLock());
	first->unlock();
	ASSERT_TRUE(last->tryWLock());
	last->unlock();
}

TEST(AreaCombatTest, KeepsCallerOwnedDefenderLocked) {
	ASSERT_NE(nullptr, Thread::getCurrentThread());
	auto attacker = target(101);
	auto defender = target(102);
	Locker lock(attacker);
	Locker owned(defender);
	Targets remaining;
	remaining.add(defender);

	auto result = AreaCombat::resolve(attacker, remaining, [](TangibleObject*) { return 3; });
	EXPECT_EQ(3, result.damage);
	EXPECT_EQ(0u, result.stalledPasses);
	EXPECT_TRUE(attacker->isLockedByCurrentThread());
	EXPECT_TRUE(defender->isLockedByCurrentThread());
}

TEST(AreaCombatTest, ReleasesAcquiredDefenderOnException) {
	auto attacker = target(101);
	auto defender = target(102);
	Locker lock(attacker);
	Targets remaining;
	remaining.add(defender);

	EXPECT_THROW(AreaCombat::resolve(attacker, remaining, [](TangibleObject*) -> int { throw std::runtime_error("simulated attack failure"); }), std::runtime_error);
	EXPECT_TRUE(attacker->isLockedByCurrentThread());
	ASSERT_TRUE(defender->tryWLock());
	defender->unlock();
}

TEST(AreaCombatTest, RetriesOnlyPendingTargetsAndCountsPositivePasses) {
	auto attacker = target(101);
	auto available = target(102);
	auto held = target(103);
	Locker lock(attacker);
	Targets remaining;
	remaining.add(available);
	remaining.add(held);

	// Force the first lock attempt to fail. Release it only after the
	// other defender has been processed in that pass.
	auto started = std::make_shared<std::promise<void>>();
	auto gate = started->get_future();
	std::promise<void> release;
	auto resume = release.get_future().share();
	Core::getTaskManager()->executeTask(
		[held, started, resume] {
			Locker lock(held);
			started->set_value();
			resume.wait_for(seconds(5));
		},
		"HoldDefenderUntilHit");
	ASSERT_EQ(std::future_status::ready, gate.wait_for(seconds(5)));

	std::vector<uint64> order;
	auto result = AreaCombat::resolve(attacker, remaining, [&](TangibleObject* defender) {
		order.push_back(defender->getObjectID());
		if (defender == available.get()) {
			release.set_value();
			return 7;
		}
		return -1;
	});
	EXPECT_EQ((std::vector<uint64>{102, 103}), order);
	EXPECT_EQ(7, result.damage);
	EXPECT_TRUE(remaining.isEmpty());
	EXPECT_TRUE(attacker->isLockedByCurrentThread());
}

TEST(AreaCombatTest, PreservesDefenderOrderAndHitFieldsInPacket) {
	auto attacker = target(101);
	auto first = target(102);
	auto last = target(103);
	DefenderHitList a, b;
	a.setDefender(first);
	b.setDefender(last);
	b.setHit(2);
	b.setHitLocation(4);
	b.setInitialDamage(45);
	SortedVector<DefenderHitList*> hits;
	hits.add(&a);
	hits.add(&b);

	CombatAction packet(attacker, hits, 1234, 1, 999);
	const int offset = packet.size() - 30; // two 15-byte defender records
	ASSERT_GE(offset, 0);
	EXPECT_EQ(1, packet.parseShort(offset));
	EXPECT_EQ(102u, packet.parseLong(offset + 2));
	EXPECT_EQ(2, packet.parseShort(offset + 15));
	EXPECT_EQ(103u, packet.parseLong(offset + 17));
	EXPECT_EQ(2, packet.parseByte(offset + 26));
	EXPECT_EQ(4, packet.parseByte(offset + 28));
	EXPECT_EQ(45, packet.parseByte(offset + 29));
	EXPECT_EQ(2, hits.size());
}

// Measure traversal, locking and list management without RNG, combat
// effects, line-of-sight queries or network traffic.
TEST(ServerBenchmarks, DISABLED_AreaCombat) {
	auto attacker = target(100);
	Locker lock(attacker);
	for (int size : {1, 8, 32}) {
		Targets all;
		for (int i = 0; i < size; ++i)
			all.add(target(i + 1));
		constexpr int count = 5000;
		std::array<double, 11> samples;
		for (int index = -1; index < 11; ++index) {
			int total = 0;
			int stalls = 0;
			const auto start = steady_clock::now();
			for (int iteration = 0; iteration < count; ++iteration) {
				Targets remaining(all);
				auto result = AreaCombat::resolve(attacker, remaining, [](TangibleObject* defender) { return int(defender->getObjectID()); });
				total += result.damage;
				stalls += result.stalledPasses;
			}
			auto elapsed = duration<double, std::nano>(steady_clock::now() - start).count() / count;
			ASSERT_EQ(0, stalls);
			ASSERT_EQ(count * size * (size + 1) / 2, total);
			if (index >= 0)
				samples[index] = elapsed;
		}
		std::sort(samples.begin(), samples.end());
		std::printf("Area combat (%d targets) median %.2f ns/op\n", size, samples[5]);
	}
}

TEST(ServerBenchmarks, DISABLED_ContendedAreaCombat) {
	auto attacker = target(101);
	auto held = target(102);
	Locker lock(attacker);
	std::array<int, 11> stalls;
	std::array<double, 11> times;
	for (int index = -1; index < 11; ++index) {
		auto started = std::make_shared<std::promise<void>>();
		auto gate = started->get_future();
		Targets remaining;
		remaining.add(held);
		Core::getTaskManager()->executeTask(
			[held, started] {
				Locker lock(held);
				started->set_value();
				Thread::sleep(2);
			},
			"HoldDefender");
		ASSERT_EQ(std::future_status::ready, gate.wait_for(seconds(5)));
		const auto start = steady_clock::now();
		auto result = AreaCombat::resolve(attacker, remaining, [](TangibleObject*) { return 1; });
		auto elapsed = duration<double, std::micro>(steady_clock::now() - start).count();
		ASSERT_EQ(1, result.damage);
		if (index >= 0) {
			stalls[index] = result.stalledPasses;
			times[index] = elapsed;
		}
	}
	std::sort(stalls.begin(), stalls.end());
	std::sort(times.begin(), times.end());
	std::printf("Area combat (2 ms lock) median %d empty passes, %.2f us/op\n", stalls[5], times[5]);
}

TEST(ServerBenchmarks, DISABLED_CombatActionPacket) {
	auto attacker = target(101);
	auto defender = target(102);
	DefenderHitList hit;
	hit.setDefender(defender);
	SortedVector<DefenderHitList*> hits;
	for (int i = 0; i < 20; ++i)
		hits.add(&hit);
	constexpr int count = 3000;
	std::array<double, 11> samples;
	for (int index = -1; index < 11; ++index) {
		int bytes = 0;
		const auto start = steady_clock::now();
		for (int i = 0; i < count; ++i) {
			CombatAction action(attacker, hits, 1234, 1, 999);
			bytes += action.size();
		}
		auto elapsed = duration<double, std::nano>(steady_clock::now() - start).count() / count;
		ASSERT_GT(bytes, 0);
		if (index >= 0)
			samples[index] = elapsed;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("CombatAction (20 hits) median %.2f ns/op\n", samples[5]);
}

TEST(AreaCombatTest, RetainsDefenderAndPreservesSparseHitBytes) {
	class Defender : public CreatureObject {
	public:
		mutable uint32 referencesDuringRead = 0;

		byte getPosture() const override {
			referencesDuringRead = const_cast<Defender*>(this)->getReferenceCount();
			return 5;
		}
	};

	auto attacker = target(101);
	Reference<Defender*> defender = new Defender();
	defender->_setObjectID(0x1122334455667788ULL);
	defender->initializeContainerObjectsMap();
	DefenderHitList missing, hit;
	hit.setDefender(defender);
	hit.setHit(0x181);
	hit.setHitLocation(4);
	hit.setInitialDamage(525);
	SortedVector<DefenderHitList*> hits;
	hits.add(nullptr);
	hits.add(&missing);
	hits.add(&hit);

	const auto before = defender->getReferenceCount();
	CombatAction action(attacker, hits, 1234, 2, 999);
	EXPECT_GT(defender->referencesDuringRead, before);
	EXPECT_EQ(before, defender->getReferenceCount());

	StandaloneObjectControllerMessage expected(101, 0x1B, 0xCC);
	expected.insertInt(1234);
	expected.insertLong(101);
	expected.insertLong(999);
	expected.insertByte(0);
	expected.insertByte(2);
	expected.insertByte(0);
	expected.insertShort(3); // Ordinals include skipped slots.
	expected.insertLong(0x1122334455667788ULL);
	expected.insertByte(5);
	expected.insertByte(0x81);
	expected.insertByte(0);
	expected.insertByte(4);
	expected.insertByte(13); // Initial damage is a single byte on the wire.
	ASSERT_EQ(expected.size(), action.size());
	EXPECT_EQ(0, std::memcmp(expected.getBuffer(), action.getBuffer(), action.size()));
}

TEST(AreaCombatTest, StopsAfterWritingSlotTwentyAndSkipsMissingSlots) {
	auto attacker = target(101);
	auto defender = target(102);
	DefenderHitList hit;
	hit.setDefender(defender);
	for (bool missing : {false, true}) {
		SortedVector<DefenderHitList*> hits;
		for (int i = 1; i <= 21; ++i)
			hits.add(i == 20 && missing ? nullptr : &hit);
		CombatAction packet(attacker, hits, 1234, 1, 999);
		ASSERT_EQ(49 + 20 * 15, packet.size());
		EXPECT_EQ(missing ? 21 : 20, packet.parseShort(49 + 19 * 15));
	}
}

template<class Encode>
void measureEncoding(const char* label, int count, int expectedBytes, Encode encode) {
	std::array<double, 11> samples;
	for (int trial = -1; trial < int(samples.size()); ++trial) {
		int bytes = 0;
		auto start = steady_clock::now();
		for (int i = 0; i < count; ++i)
			bytes += encode();
		auto elapsed = duration<double, std::nano>(steady_clock::now() - start).count();
		ASSERT_EQ(count * expectedBytes, bytes);
		if (trial >= 0)
			samples[trial] = elapsed / count;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Combat encoding %s median %.2f ns/op\n", label, samples[5]);
}

TEST(ServerBenchmarks, DISABLED_CombatEncoding) {
	Reference<CreatureObject*> attacker = new CreatureObject();
	attacker->_setObjectID(123456);
	attacker->initializeContainerObjectsMap();
	Reference<CreatureObject*> defender = new CreatureObject();
	defender->_setObjectID(456789);
	defender->initializeContainerObjectsMap();
	measureEncoding("animation", 12000, 51, [&] {
		return CombatAction(attacker.get(), 1234).size();
	});
	measureEncoding("direct", 12000, 62, [&] {
		return CombatAction(attacker.get(), defender.get(), 1234, 1, 999L).size();
	});

	std::array<DefenderHitList, 20> hits;
	std::array<Reference<CreatureObject*>, 20> targets;
	SortedVector<DefenderHitList*> list;
	for (int i = 0; i < 20; ++i) {
		targets[i] = new CreatureObject();
		targets[i]->_setObjectID(0x1122334400000000ULL + i);
		targets[i]->initializeContainerObjectsMap();
		hits[i].setDefender(targets[i]);
		hits[i].setInitialDamage(i * 27);
		hits[i].setHitLocation(i % 9);
		hits[i].setHit(i % 4);
		list.add(&hits[i]);
		const int n = i + 1;
		if (n == 1 || n == 8 || n == 20)
			measureEncoding(n == 1 ? "list-1" : n == 8 ? "list-8" : "list-20", 24000 / n, 49 + 15 * n, [&] {
				return CombatAction(attacker, list, 1234, 1, 999).size();
			});
	}
	const String file = "cbt_spam", word = "attack_hit";
	measureEncoding("spam", 12000, 67 + file.length() + word.length(), [&] {
		return CombatSpam(attacker, defender, defender, nullptr, 512, file, word, 1).size();
	});
	const UnicodeString text = "Custom combat message";
	measureEncoding("unicode", 12000, 67 + 2 * text.length(), [&] {
		return CombatSpam(defender, text, 1).size();
	});
}
} // namespace
