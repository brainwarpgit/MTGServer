#include "gtest/gtest.h"
#include "engine/core/ManagedWeakReference.h"
#include "server/zone/TreeEntry.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <thread>
#include <utility>

namespace {
class Target final : public Object {
	std::atomic<int>& destroyed;
public:
	explicit Target(std::atomic<int>& count) : destroyed(count) {}
	~Target() override {
		++destroyed;
	}
};

TEST(ReferencePerformance, CopiesAndCastsSurviveSourceResetAndExpireTogether) {
	std::atomic<int> destroyed{0};
	Reference<Target*> owner = new Target(destroyed);
	WeakReference<Target*> original(owner.get());
	WeakReference<Target*> copy(original);
	auto baseRef = copy.staticCastToWeak<Object*>();
	WeakReference<Target*> moved(std::move(copy));
	original = nullptr;
	EXPECT_EQ(nullptr, copy.get().get());
	EXPECT_EQ(owner.get(), moved.get().get());
	EXPECT_EQ(owner.get(), baseRef.get().get());

	auto held = moved.get();
	owner = nullptr;
	EXPECT_EQ(0, destroyed.load());
	EXPECT_EQ(held.get(), baseRef.get().get());
	held = nullptr;
	EXPECT_EQ(1, destroyed.load());
	EXPECT_EQ(nullptr, moved.get().get());
	EXPECT_EQ(nullptr, baseRef.get().get());
	WeakReference<Target*> expired(moved);
	moved = nullptr;
	EXPECT_EQ(nullptr, expired.get().get());
}

TEST(ReferencePerformance, AssignmentsReleaseOnlyTheReplacedTarget) {
	std::atomic<int> destroyed{0};
	Reference<Target*> one = new Target(destroyed);
	Reference<Target*> two = new Target(destroyed);
	WeakReference<Target*> first(one.get());
	WeakReference<Target*> second(two.get());
	WeakReference<Target*> empty;
	EXPECT_EQ(nullptr, empty.get().get());
	first = second;
	one = nullptr;
	ASSERT_EQ(1, destroyed.load());
	EXPECT_EQ(two.get(), first.get().get());
	empty = std::move(first);
	EXPECT_EQ(nullptr, first.get().get());
	second = nullptr;
	EXPECT_EQ(two.get(), empty.get().get());
	two = nullptr;
	EXPECT_EQ(2, destroyed.load());
	EXPECT_EQ(nullptr, empty.get().get());
}

TEST(ReferencePerformance, ManagedCopyKeepsSavedIdAndResolvesLiveObject) {
	Reference<server::zone::TreeEntry*> entry = new server::zone::TreeEntry();
	entry->_setObjectID(0x1122334455667788ULL);
	ManagedWeakReference<server::zone::TreeEntry*> original(entry.get());
	auto copy = original;
	original = nullptr;
	EXPECT_EQ(0u, original.getSavedObjectID());
	EXPECT_EQ(entry->_getObjectID(), copy.getSavedObjectID());
	EXPECT_EQ(entry.get(), copy.get().get());
}

TEST(ReferencePerformance, ConcurrentCopiesOutliveLastStrongReference) {
	std::atomic<int> destroyed{0};
	Reference<Target*> owner = new Target(destroyed);
	const WeakReference<Target*> source(owner.get());
	std::atomic<int> ready{0};
	std::atomic<bool> start{false};
	auto read = [&] {
		WeakReference<Target*> held(source);
		++ready;
		while (!start.load())
			std::this_thread::yield();
		for (int i = 0; i < 4096; ++i) {
			WeakReference<Target*> copy(source);
			auto guard = copy.get();
			if (guard != nullptr)
				EXPECT_EQ(0, destroyed.load());
		}
	};
	std::thread first(read);
	std::thread second(read);
	while (ready.load() != 2)
		std::this_thread::yield();
	start = true;
	owner = nullptr;
	first.join();
	second.join();
	EXPECT_EQ(1, destroyed.load());
	EXPECT_EQ(nullptr, source.get().get());
}

TEST(ServerBenchmarks, DISABLED_WeakReferences) {
	using namespace std::chrono;
	std::atomic<int> destroyed{0};
	Reference<Target*> owner = new Target(destroyed);
	constexpr int iterations = 65536;
	for (bool live : {false, true}) {
		WeakReference<Target*> source(live ? owner.get() : nullptr);
		for (bool useCast : {false, true}) {
			std::array<double, 11> samples;
			for (int pass = -1; pass < int(samples.size()); ++pass) {
				int found = 0;
				auto start = steady_clock::now();
				for (int i = 0; i < iterations; ++i) {
					if (useCast) {
						auto weak = source.staticCastToWeak<Object*>();
						found += weak.get() != nullptr;
					} else {
						WeakReference<Target*> weak(source);
						found += weak.get() != nullptr;
					}
				}
				const auto elapsed = steady_clock::now() - start;
				ASSERT_EQ(live ? iterations : 0, found);
				if (pass >= 0)
					samples[pass] = duration<double, std::nano>(elapsed).count() / iterations;
			}
			std::sort(samples.begin(), samples.end());
			std::printf("Weak reference %s %s median %.2f ns/op\n", live ? "live" : "empty",
				useCast ? "cast" : "copy", samples[5]);
		}
	}
}
} // namespace
