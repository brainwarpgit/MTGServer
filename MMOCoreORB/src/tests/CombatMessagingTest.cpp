#include "gtest/gtest.h"
#include "server/zone/CloseObjectsVector.h"
#include "server/zone/GroundZone.h"
#include "server/zone/ZoneProcessServer.h"
#include "server/zone/managers/combat/CombatManager.h"
#include "server/zone/packets/object/CombatSpam.h"
#include "server/zone/objects/creature/commands/CombatQueueCommand.h"
#include "server/zone/managers/combat/DefenderHitList.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <memory>
#include <string>
#include <vector>

namespace {
struct Deliveries {
	int count = 0;
	int invalid = 0;
	uint32 referencesAtDelivery = 0;
	std::vector<std::unique_ptr<BasePacket>> messages;
	bool record = false;
	CreatureObject* moveOnFirstDelivery = nullptr;
	CloseObjectsVector* removeFrom = nullptr;
	TreeEntry* removeOnFirstDelivery = nullptr;
};

class CombatPlayer final : public CreatureObjectImplementation {
	Deliveries& sent;

public:
	bool player = true;
	using CreatureObjectImplementation::_setStub;

	explicit CombatPlayer(Deliveries& deliveries) : sent(deliveries) {}

	int registerToCloseObjectsReceivers() const override {
		return CloseObjectsVector::PLAYERTYPE;
	}

	bool isPlayerCreature() override {
		return player;
	}

	void sendMessage(BasePacket* packet) override {
		++sent.count;
		if (packet->parseLong(14) != getObjectID())
			++sent.invalid;
		if (sent.record) {
			sent.referencesAtDelivery = asCreatureObject()->getReferenceCount();
			sent.messages.emplace_back(packet);
			if (sent.count == 1 && sent.moveOnFirstDelivery)
				sent.moveOnFirstDelivery->initializePosition(100, 0, 0);
			if (sent.count == 1 && sent.removeOnFirstDelivery)
				EXPECT_TRUE(sent.removeFrom->drop(sent.removeOnFirstDelivery));
		} else {
			delete packet;
		}
	}
};

struct CombatStub final : public CreatureObject {
	CombatStub() : CreatureObject(DummyConstructorParameter::instance()) {}
};

struct CombatAudience {
	Reference<ZoneProcessServer*> process = new ZoneProcessServer(static_cast<ZoneServer*>(nullptr));
	Reference<GroundZone*> zone = new GroundZone(process, "MessageBench");
	Reference<TangibleObject*> attacker = new TangibleObject();
	Reference<TangibleObject*> defender = new TangibleObject();
	Reference<TangibleObject*> item = new TangibleObject();
	Deliveries sent;
	Reference<CloseObjectsVector*> nearby = new CloseObjectsVector();
	std::vector<Reference<CreatureObject*>> players;
	CombatManager* manager = CombatManager::instance();
	String file = "cbt_spam";
	String name = "attack_hit";

	explicit CombatAudience(int count) {
		attacker->_setObjectID(101);
		defender->_setObjectID(102);
		item->_setObjectID(103);
		attacker->initializeContainerObjectsMap();
		attacker->setZone(zone);
		attacker->initializePosition(0, 0, 0);
		attacker->setCloseObjects(nearby);
		for (int i = 0; i < count; ++i) {
			auto player = new CombatStub();
			auto capture = new CombatPlayer(sent);
			player->_setImplementation(capture);
			capture->_setStub(player);
			players.emplace_back(player);
			player->_setObjectID(0x1122334400000000ULL + i);
			player->initializeContainerObjectsMap();
			player->setZone(zone);
			player->initializePosition(12, 0, 0);
			nearby->put(player);
		}
	}

	~CombatAudience() {
		attacker->setCloseObjects(nullptr);
		attacker->setZone(nullptr);
		for (auto& player : players)
			player->setZone(nullptr);
	}

	void broadcast() {
		manager->broadcastCombatSpam(attacker, defender, item, 55, file, name, 1);
	}
};

TEST(CombatMessaging, EligibleReceiversGetOriginalPacketBytes) {
	CombatAudience audience(8);
	audience.sent.record = true;
	audience.players[0]->initializePosition(85, 0, 0);
	audience.players[1]->initializePosition(86, 0, 0);
	audience.players[2]->setZone(nullptr);
	static_cast<CombatPlayer*>(audience.players[3]->_getImplementationForRead())->player = false;
	audience.broadcast();
	EXPECT_EQ(0, audience.sent.invalid);
	ASSERT_EQ(5u, audience.sent.messages.size());

	Vector<TreeEntry*> recipients;
	audience.nearby->safeCopyReceiversTo(recipients, CloseObjectsVector::PLAYERTYPE);
	int index = 0;
	for (auto entry : recipients) {
		auto receiver = static_cast<CreatureObject*>(entry);
		if (receiver == audience.players[1] || receiver == audience.players[2] || receiver == audience.players[3])
			continue;

		auto& actual = audience.sent.messages[index++];
		CombatSpam expected(audience.attacker, audience.defender, receiver, audience.item, 55, audience.file, audience.name, 1);
		ASSERT_EQ(expected.size(), actual->size());
		EXPECT_EQ(0, memcmp(expected.getBuffer(), actual->getBuffer(), expected.size()));
		EXPECT_EQ(expected.getOffset(), actual->getOffset());
		EXPECT_EQ(expected.doSequencing(), actual->doSequencing());
		EXPECT_EQ(expected.doEncryption(), actual->doEncryption());
		EXPECT_EQ(expected.doCompression(), actual->doCompression());
		EXPECT_EQ(expected.doCRCChecking(), actual->doCRCChecking());
	}
}

TEST(CombatMessaging, RechecksRangeDuringDispatchAndRefreshesTheNextAudience) {
	CombatAudience audience(4);
	audience.sent.record = true;
	Vector<TreeEntry*> ordered;
	audience.nearby->safeCopyReceiversTo(ordered, CloseObjectsVector::PLAYERTYPE);
	ASSERT_EQ(4, ordered.size());

	// The first send moves the final candidate outside the spam radius.
	auto last = static_cast<CreatureObject*>(ordered.get(3));
	audience.sent.moveOnFirstDelivery = last;
	audience.broadcast();
	ASSERT_EQ(3u, audience.sent.messages.size());
	EXPECT_EQ(0, audience.sent.invalid);

	// A new attack must see the changed player list and the new damage.
	for (int i = 0; i < 3; ++i)
		ASSERT_TRUE(audience.nearby->drop(ordered.get(i)));
	last->initializePosition(1, 0, 0);
	audience.manager->broadcastCombatSpam(audience.attacker, nullptr, nullptr, 19, "cbt_spam", "attack_block", 2);
	ASSERT_EQ(4u, audience.sent.messages.size());
	CombatSpam expected(audience.attacker, nullptr, last, nullptr, 19, "cbt_spam", "attack_block", 2);
	auto& actual = audience.sent.messages.back();
	ASSERT_EQ(expected.size(), actual->size());
	EXPECT_EQ(0, memcmp(expected.getBuffer(), actual->getBuffer(), expected.size()));
}

TEST(CombatMessaging, SnapshotRetainsRecipientsRemovedByAnEarlierDelivery) {
	CombatAudience audience(2);
	Vector<TreeEntry*> ordered;
	audience.nearby->safeCopyReceiversTo(ordered, CloseObjectsVector::PLAYERTYPE);
	ASSERT_EQ(2, ordered.size());
	auto last = ordered.get(1);
	const auto before = last->getReferenceCount();
	audience.sent.record = true;
	audience.sent.removeFrom = audience.nearby.get();
	audience.sent.removeOnFirstDelivery = last;
	audience.broadcast();

	// The fixture owns a reference too, so a failure is observable without
	// dereferencing a destroyed recipient on older implementations.
	ASSERT_EQ(2, audience.sent.count);
	EXPECT_EQ(0, audience.sent.invalid);
	EXPECT_FALSE(audience.nearby->contains(last));
	EXPECT_EQ(before, audience.sent.referencesAtDelivery);
	EXPECT_LT(last->getReferenceCount(), before);
	audience.broadcast();
	EXPECT_EQ(3, audience.sent.count);
}

TEST(CombatMessaging, EachReceiverOwnsASeparatePacketIncludingLongMessages) {
	CombatAudience audience(3);
	audience.sent.record = true;
	audience.name = std::string(600, 'x').c_str();
	audience.broadcast();
	ASSERT_EQ(3u, audience.sent.messages.size());
	EXPECT_EQ(0, audience.sent.invalid);
	auto& first = audience.sent.messages.front();
	auto& last = audience.sent.messages.back();
	ASSERT_GT(first->size(), static_cast<int>(Packet::RAW_MAX_SIZE));
	ASSERT_EQ(first->size(), last->size());
	ASSERT_NE(first->getBuffer(), last->getBuffer());
	const auto lastID = last->parseLong(14);
	first->insertLong(14, 0);
	EXPECT_NE(0u, lastID);
	EXPECT_EQ(lastID, last->parseLong(14));
	EXPECT_EQ(0, memcmp(first->getBuffer() + 22, last->getBuffer() + 22, first->size() - 22));
}

class StateOnlyCommand : public CombatQueueCommand {
public:
	StateOnlyCommand() : CombatQueueCommand("testcombat", nullptr) {
		poolsToDamage = 0;
	}
	int doQueueCommand(CreatureObject*, const uint64&, const UnicodeString&) const override { return 0; }
};

TEST(CombatMessaging, RetainsDefenderAndSendsOnlyAbsorbedShieldDamage) {
	StateOnlyCommand command;
	const CreatureAttackData data("", &command, 0);
	CombatAudience audience(1);
	audience.sent.record = true;
	auto player = audience.players.front().get();
	DefenderHitList hit;
	hit.setDefender(player);
	SortedVector<DefenderHitList*> list;
	list.add(&hit);

	Locker guard(audience.attacker);
	const auto before = player->getReferenceCount();
	audience.manager->finalCombatSpam(audience.attacker, nullptr, list, data);
	EXPECT_EQ(0, audience.sent.count);

	// The shield could have been unequipped after absorbing this hit.
	hit.setPsgMitigation(5);
	audience.manager->finalCombatSpam(audience.attacker, nullptr, list, data);
	EXPECT_GT(audience.sent.referencesAtDelivery, before);
	EXPECT_EQ(before, player->getReferenceCount());
	ASSERT_EQ(1u, audience.sent.messages.size());
	CombatSpam expected(player, nullptr, player, nullptr, 5, "cbt_spam", "shield_damaged", 1);
	auto& actual = audience.sent.messages.front();
	ASSERT_EQ(expected.size(), actual->size());
	EXPECT_EQ(0, memcmp(expected.getBuffer(), actual->getBuffer(), actual->size()));
}

TEST(CombatMessaging, CustomSpamPreservesUnicodeBytes) {
	CombatAudience audience(1);
	auto player = audience.players.front().get();
	UnicodeString text = "Custom message ";
	const uint16 omega = 0x03A9;
	text.append(&omega, 1);
	CombatSpam actual(player, text, 11);
	StandaloneObjectControllerMessage expected(player->getObjectID(), 0x1B, 0x134);
	expected.insertLong(0);
	expected.insertLong(0);
	expected.insertLong(0);
	expected.insertInt(0);
	expected.insertAscii("");
	expected.insertInt(0);
	expected.insertAscii("");
	expected.insertByte(11);
	expected.insertUnicode(text);
	ASSERT_EQ(expected.size(), actual.size());
	EXPECT_EQ(0, memcmp(expected.getBuffer(), actual.getBuffer(), actual.size()));
}

TEST(ServerBenchmarks, DISABLED_CombatFinalization) {
	using namespace std::chrono;
	StateOnlyCommand command;
	const CreatureAttackData data("", &command, 0);
	ASSERT_TRUE(data.isStateOnlyAttack());
	CombatAudience audience(8);
	std::array<DefenderHitList, 8> hits;
	SortedVector<DefenderHitList*> list;
	for (int i = 0; i < 8; ++i) {
		hits[i].setDefender(audience.players[i]);
		list.add(&hits[i]);
	}
	Locker guard(audience.attacker);
	constexpr int count = 1500;
	for (int shielded : {0, 8}) {
		for (auto& hit : hits)
			hit.setPsgMitigation(shielded ? 5 : 0);
		std::array<double, 11> samples;
		for (int trial = -1; trial < int(samples.size()); ++trial) {
			audience.sent.count = 0;
			auto start = steady_clock::now();
			for (int i = 0; i < count; ++i)
				audience.manager->finalCombatSpam(audience.attacker, nullptr, list, data);
			auto elapsed = duration<double, std::nano>(steady_clock::now() - start).count();
			ASSERT_EQ(shielded * count, audience.sent.count);
			ASSERT_EQ(0, audience.sent.invalid);
			if (trial >= 0)
				samples[trial] = elapsed / count;
		}
		std::sort(samples.begin(), samples.end());
		std::printf("Combat finalization %d of 8 shielded median %.2f ns/op\n", shielded, samples[5]);
	}
}

TEST(ServerBenchmarks, DISABLED_CombatBroadcast) {
	using namespace std::chrono;
	for (int count : {1, 4, 32, 128}) {
		CombatAudience audience(count);
		for (bool distant : {false, true}) {
			if (distant && count < 32)
				continue;
			if (distant)
				for (int i = 1; i < count; ++i)
					audience.players[i]->initializePosition(100, 0, 0);

			const int visible = distant ? 1 : count;
			const int loops = std::max(100, 12000 / count);
			std::array<double, 11> samples;
			audience.broadcast();
			for (auto& sample : samples) {
				audience.sent.count = 0;
				auto start = steady_clock::now();
				for (int i = 0; i < loops; ++i)
					audience.broadcast();
				sample = duration<double, std::nano>(steady_clock::now() - start).count() / loops;
				ASSERT_EQ(loops * visible, audience.sent.count);
				ASSERT_EQ(0, audience.sent.invalid);
			}
			std::sort(samples.begin(), samples.end());
			std::printf("Combat broadcast (%d of %d players) median %.2f ns/broadcast\n", visible, count, samples[5]);
		}
	}
}
} // namespace
