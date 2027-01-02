/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#include "TaskQueue.h"
#include "Task.h"

#include <mutex>

TaskQueue::TaskQueue(const char* queueName) : Logger("TaskQueue"), condMutex("TaskQueue") {
	if (queueName != nullptr)
		name = queueName;

	setLogging(false);
}

TaskQueue::~TaskQueue() {
	if (!pending.empty())
		flush();
}

void TaskQueue::pushRandom(Task* task) {
	enqueue(task, Position::Random);
}

void TaskQueue::wake() {
	std::lock_guard<Mutex> guard(condMutex);
	broadcast(&condMutex);
}

void TaskQueue::pushFront(Task* task) {
	enqueue(task, Position::Front);
}

void TaskQueue::push(Task* task) {
	enqueue(task, Position::Back);
}

void TaskQueue::enqueue(Task* task, Position position) {
	std::lock_guard<Mutex> guard(condMutex);
	if (blocked)
		return;

	if (position == Position::Back || pending.empty())
		pending.push_back(task);
	else if (position == Position::Front)
		pending.push_front(task);
	else
		pending.insert(pending.begin() + System::random(static_cast<int>(pending.size()) - 1), task);

	task->acquire();
	depth.store(pending.size(), std::memory_order_relaxed);

#ifdef TRACE_TASKS
	info() << size() << " tasks in queue";
#endif

	// Condition remembers signals sent without a waiter. A queued task is
	// already the predicate, so those signals would outlive the work and
	// make an idle worker repeatedly return nullptr and sleep.
	if (waitingWorkers)
		signal(&condMutex);
}

void TaskQueue::pushAll(const Vector<Task*>& tasks) {
	if (tasks.isEmpty())
		return;

	std::unique_lock<Mutex> guard(condMutex);
	if (blocked) {
		guard.unlock();
		for (auto task : tasks)
			task->release();
		return;
	}

	pending.insert(pending.end(), tasks.begin(), tasks.end());
	depth.store(pending.size(), std::memory_order_relaxed);

#ifdef TRACE_TASKS
	info() << size() << " tasks in queue";
#endif

	if (waitingWorkers) {
		if (tasks.size() > 1)
			broadcast(&condMutex);
		else
			signal(&condMutex);
	}
}

void TaskQueue::notifyDrained() {
	if (drainWaiters && pending.empty() && running == 0)
		drained.broadcast(&condMutex);
}

Task* TaskQueue::Consumer::next() {
	std::lock_guard<Mutex> guard(queue.condMutex);
	if (runningTask) {
		--queue.running;
		runningTask = false;
		queue.notifyDrained();
	}

	auto task = queue.popLocked(true);
	runningTask = task != nullptr;
	return task;
}

void TaskQueue::Consumer::finish() {
	if (!runningTask)
		return;

	std::lock_guard<Mutex> guard(queue.condMutex);
	--queue.running;
	runningTask = false;
	queue.notifyDrained();
}

Task* TaskQueue::pop() {
	std::lock_guard<Mutex> guard(condMutex);
	return popLocked(false);
}

Task* TaskQueue::popLocked(bool worker) {
	if (pending.empty() && !blocked) {
		// Explicit wake() calls must still let workers return to their
		// pause, shutdown and database-handle checks without a task.
		++waitingWorkers;
		wait(&condMutex);
		--waitingWorkers;
	}

	if (pending.empty())
		return nullptr;

	// TimedTaskQueue already detached this execution. A new scheduler
	// association belongs to a subsequent run of the same task.
	Task* task = pending.front();
	pending.pop_front();
	depth.store(pending.size(), std::memory_order_relaxed);
	if (worker)
		++running;
	else
		notifyDrained();

#ifdef TRACE_TASKS
	info() << size() << " tasks remained in queue";
#endif

	return task;
}

void TaskQueue::flush() {
	std::deque<Task*> discarded;
	{
		std::lock_guard<Mutex> guard(condMutex);
		blocked = true;
		pending.swap(discarded);
		depth.store(0, std::memory_order_relaxed);
		broadcast(&condMutex);
		notifyDrained();
	}

	// Releasing the last reference can run arbitrary task destructors.
	for (auto task : discarded) {
		task->clearTaskScheduler();
		task->release();
	}
}

// Call from outside this queue. A worker cannot wait for its own completion.
void TaskQueue::waitToFinish() {
	std::lock_guard<Mutex> guard(condMutex);
	++drainWaiters;
	while (!pending.empty() || running != 0)
		drained.wait(&condMutex);
	--drainWaiters;
}

int TaskQueue::size() const {
	return depth.load(std::memory_order_relaxed);
}
