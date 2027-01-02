/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#ifndef ENGINE_ORB_SAVEWORKERSIGNAL_H_
#define ENGINE_ORB_SAVEWORKERSIGNAL_H_

#include <condition_variable>
#include <mutex>

namespace engine {
namespace ORB {

// One outstanding command per worker. The saver owns the worker through the
// last copy, then hands it to the master for the serial commit phase.
class SaveWorkerSignal {
public:
	enum class Job { Idle, Copy, Commit, Stop };

	void submit(Job command) {
		std::unique_lock<std::mutex> lock(mutex);
		changed.wait(lock, [this] { return job == Job::Idle; });
		job = command;
		changed.notify_all();
	}

	Job waitForJob() {
		std::unique_lock<std::mutex> lock(mutex);
		changed.wait(lock, [this] { return job != Job::Idle; });
		return job;
	}

	void finish() {
		std::lock_guard<std::mutex> lock(mutex);
		job = Job::Idle;
		changed.notify_all();
	}

	void waitIdle() {
		std::unique_lock<std::mutex> lock(mutex);
		changed.wait(lock, [this] { return job == Job::Idle; });
	}

private:
	std::mutex mutex;
	std::condition_variable changed;
	Job job = Job::Idle;
};

} // namespace ORB
} // namespace engine

#endif
