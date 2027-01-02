/*
				Copyright <SWGEmu>
		See file COPYING for copying conditions.*/

#ifndef COMBATACTION_H_
#define COMBATACTION_H_

#include <cstring>
#include "StandaloneObjectControllerMessage.h"
#include "server/zone/managers/combat/DefenderHitList.h"

class CombatAction : public StandaloneObjectControllerMessage {
	// The 26-byte controller header precedes 23 fixed action bytes.
	// Simple actions add a count and optionally one 11-byte target.
	// Area actions instead append a 15-byte record per hit.
	static constexpr int actionBytes = 26 + 23;
	static constexpr int hitBytes = 15;
	int defenderSize;

public:
	// set the new posture of attacker and defender BEFORE constructing a CombatAction

	CombatAction(CreatureObject* attacker, TangibleObject* defender, uint32 animcrc, uint8 hit, uint8 trails, long weaponID = 0) :
			Stream(actionBytes + 2 + 11, 0), StandaloneObjectControllerMessage(attacker->getObjectID(), 0x1B, 0xCC) {

		insertInt(animcrc);

		insertLong(attacker->getObjectID());
		if (weaponID == 0)
			insertLong(attacker->getWeaponID());
		else
			insertLong(weaponID);

		insertByte(attacker->getPosture());
		insertByte(trails);
		insertByte(0x00);

		defenderSize = 1;


		insertShort(1);
		insertLong(defender->getObjectID());
		insertByte((defender->isCreatureObject() ? defender->asCreatureObject()->getPosture() : 0x00));
		insertByte(hit);
		insertByte(0);
	}

	CombatAction(CreatureObject* attacker, uint32 animcrc) :
			Stream(actionBytes + 2, 0), StandaloneObjectControllerMessage(attacker->getObjectID(), 0x1B, 0xCC) {
		insertInt(animcrc);

		insertLong(attacker->getObjectID());
		insertLong(attacker->getWeaponID());

		insertByte(attacker->getPosture());
		insertByte(0x01);
		insertByte(0x00);

		defenderSize = 0;
		insertShort(0); // number of defenders
	}

	CombatAction(CreatureObject* attacker, uint32 animcrc, long weaponID) :
			Stream(actionBytes + 2, 0), StandaloneObjectControllerMessage(attacker->getObjectID(), 0x1B, 0xCC) {
		insertInt(animcrc);

		insertLong(attacker->getObjectID());
		insertLong(weaponID);

		insertByte(attacker->getPosture());
		insertByte(0xFF);
		insertByte(0xFF);

		defenderSize = 0;
		insertShort(0); // number of defenders
	}


	CombatAction(TangibleObject* attacker, CreatureObject* defender, uint32 animcrc, uint8 hit, long wpnID = 0) :
			Stream(actionBytes + 2 + 11, 0), StandaloneObjectControllerMessage(attacker->getObjectID(), 0x1B, 0xCC) {
			insertInt(animcrc);

			insertLong(attacker->getObjectID());
			insertLong(wpnID);

			insertByte(0x0);
			insertByte(0xFF);
			insertByte(0xFF);

			defenderSize = 1;

			insertShort(1);
			insertLong(defender->getObjectID());
			insertByte(defender->getPosture());
			insertByte(hit);
			insertByte(0);
	}


	CombatAction(CreatureObject* attacker, CreatureObject* defender,
			uint32 animcrc,uint8 hit, long wpnID) :
			Stream(actionBytes + 2 + 11, 0), StandaloneObjectControllerMessage(attacker->getObjectID(), 0x1B, 0xCC) {
		insertInt(animcrc);

		insertLong(attacker->getObjectID());
		insertLong(wpnID);

		insertByte(attacker->getPosture());
		insertByte(0xFF);
		insertByte(0xFF);

		defenderSize = 1;

		insertShort(1);
		insertLong(defender->getObjectID());
		insertByte(defender->getPosture());
		insertByte(hit);
		insertByte(0);
	}

	CombatAction(TangibleObject* attacker, const SortedVector<DefenderHitList*>& targetDefenders, uint32 animcrc, uint8 trails, long weaponID) :
		Stream(actionBytes + hitBytes * Math::min(20, targetDefenders.size()), 0), StandaloneObjectControllerMessage(attacker->getObjectID(), 0x1B, 0xCC, true) {

		insertInt(animcrc);
		insertLong(attacker->getObjectID());
		if (weaponID == 0) {
			insertLong((attacker->isCreatureObject() ? attacker->asCreatureObject()->getWeaponID() : 0));
		} else {
			insertLong(weaponID);
		}
		insertByte((attacker->isCreatureObject() ? attacker->asCreatureObject()->getPosture() : 0x00));
		insertByte(trails);
		insertByte(0);

		defenderSize = targetDefenders.size();

		for (int i = 0; i < targetDefenders.size(); i++) {
			DefenderHitList* hitList = targetDefenders.get(i);

			if (hitList == nullptr) {
				continue;
			}

			// Hold the resolved weak reference until this record is complete.
			auto defender = hitList->getDefender();

			if (defender == nullptr) {
				continue;
			}

			// Append one record instead of growing the stream for each
			// field. Native byte order matches insertShort and insertLong.
			const uint16 ordinal = i + 1;
			const uint64 id = defender->getObjectID();
			uint8 record[hitBytes];
			std::memcpy(record, &ordinal, sizeof(ordinal));
			std::memcpy(record + sizeof(ordinal), &id, sizeof(id));
			record[10] = defender->isCreatureObject() ? defender->asCreatureObject()->getPosture() : 0;
			record[11] = hitList->getHit();
			record[12] = 0; // clientEffectID
			record[13] = hitList->getHitLocation();
			record[14] = hitList->getInitialDamage();
			writePrimitive(record);

			if (i == 19) {
				return;
			}
		}
	}

	void updateDefenderSize() {
		insertShort(53, ++defenderSize);
	}

	void addDefender(CreatureObject* defender, uint8 hit) {
		insertLong(defender->getObjectID());
		insertByte(defender->getPosture());
		insertByte(hit);
		insertByte(0);

		updateDefenderSize();
	}
};

#endif /*COMBATACTION_H_*/
