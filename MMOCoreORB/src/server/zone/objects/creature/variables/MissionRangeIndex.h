#ifndef MISSIONRANGEINDEX_H_
#define MISSIONRANGEINDEX_H_

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <mutex>
#include <vector>

// Transient membership for extended visibility. Separate missions can
// register the same target, so a removal consumes just one registration.
class MissionRangeIndex {
	using ID = std::uint64_t;
	mutable std::mutex mutex;
	std::vector<ID> targets;

	// One bit per low-six-bit bucket. A clear bit proves absence, while
	// collisions and repeated registrations always use the exact list.
	std::atomic<ID> possible{0};

	static ID bit(ID id) {
		return ID{1} << (id & 63);
	}

public:
	void add(ID id) {
		if (!id)
			return;
		std::lock_guard<std::mutex> guard(mutex);
		targets.insert(std::upper_bound(targets.begin(), targets.end(), id), id);
		possible.store(possible.load(std::memory_order_relaxed) | bit(id), std::memory_order_release);
	}

	void drop(ID id) {
		std::lock_guard<std::mutex> guard(mutex);
		auto pos = std::lower_bound(targets.begin(), targets.end(), id);
		if (pos == targets.end() || *pos != id)
			return;

		targets.erase(pos);
		ID remaining = 0;
		for (ID target : targets)
			remaining |= bit(target);
		possible.store(remaining, std::memory_order_release);
	}

	void clear() {
		std::lock_guard<std::mutex> guard(mutex);
		targets.clear();
		possible.store(0, std::memory_order_release);
	}

	bool contains(ID id) const {
		if (!id || !(possible.load(std::memory_order_acquire) & bit(id)))
			return false;
		std::lock_guard<std::mutex> guard(mutex);
		return std::binary_search(targets.begin(), targets.end(), id);
	}
};

#endif
