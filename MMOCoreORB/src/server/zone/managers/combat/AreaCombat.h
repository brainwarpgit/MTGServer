#ifndef CORE3_AREACOMBAT_H_
#define CORE3_AREACOMBAT_H_

#include "server/zone/objects/tangible/TangibleObject.h"
#include <mutex>

namespace AreaCombat {
struct Result {
	int damage = 0;
	unsigned int stalledPasses = 0;
};

// The caller holds the attacker lock on entry and return. Keep the original
// reverse traversal and positive-per-pass damage accounting. Each target
// remains strongly referenced until after its write lock is released.
template<class Attack>
Result resolve(TangibleObject* attacker, SortedVector<ManagedReference<TangibleObject*>>& remaining, Attack attack) {
	Result result;
	unsigned int consecutiveStalls = 0;
	while (!remaining.isEmpty()) {
		const int before = remaining.size();
		int damage = 0;

		for (int i = before - 1; i >= 0; --i) {
			TangibleObject* target = remaining.get(i);
			if (target != nullptr && target != attacker) {
				std::unique_lock<TangibleObject> guard;
				if (target->tryWLock()) {
					guard = std::unique_lock<TangibleObject>(*target, std::adopt_lock);
				} else if (Thread::getCurrentThread() == nullptr || !target->isLockedByCurrentThread()) {
					continue;
				}

				damage += attack(target);
			}

			remaining.remove(i);
		}

		if (damage > 0)
			result.damage += damage;
		if (remaining.isEmpty())
			break;

		if (remaining.size() == before) {
			++result.stalledPasses;
			++consecutiveStalls;
		} else {
			consecutiveStalls = 0;
		}

		// Yield first for short conflicts. If no target becomes available,
		// back off with the attacker unlocked instead of hammering every
		// defender lock. Keep the attack synchronous so its caller charges
		// costs and finalizes effects just once.
		attacker->unlock();
		if (consecutiveStalls >= 4)
			Thread::sleep(0, 25000); // request 25 microseconds
		else
			Thread::yield();
		attacker->wlock(true);
	}
	return result;
}
} // namespace AreaCombat

#endif
