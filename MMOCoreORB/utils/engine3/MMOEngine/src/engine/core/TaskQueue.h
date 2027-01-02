/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#ifndef TASKQUEUE_H_
#define TASKQUEUE_H_

#include "system/lang.h"
#include "engine/log/Logger.h"

#include <atomic>
#include <deque>

//#define TRACE_TASKS

namespace engine {
  namespace core {

	class Task;

	class TaskQueue : public Condition, public Logger {
		Mutex condMutex;
		std::deque<Task*> pending;
		// Only the queue statistics are read outside condMutex.
		std::atomic<int> depth{0};
		bool blocked = false;
		String name;

		Condition drained;
		int drainWaiters = 0;
		int waitingWorkers = 0;
		int running = 0;

		Task* popLocked(bool worker);
		void notifyDrained();

		enum class Position { Front, Back, Random };
		void enqueue(Task* task, Position position);

	public:
		// Each worker reports the previous completion as it takes the next
		// job. This avoids a second queue lock on every task.
		class Consumer {
			TaskQueue& queue;
			bool runningTask = false;

		public:
			explicit Consumer(TaskQueue& queue) : queue(queue) {}
			Consumer(const Consumer&) = delete;
			Consumer& operator=(const Consumer&) = delete;

			Task* next();
			void finish();

			~Consumer() {
				finish();
			}
		};

		TaskQueue(const char* name = nullptr);
		~TaskQueue() override;

		void pushFront(Task* task);
		void push(Task* task);
		// The STM caller transfers a reference for each entry.
		void pushAll(const Vector<Task*>& tasks);
		void pushRandom(Task* task);

		Task* pop();
		void wake();
		void flush();
		void waitToFinish();
		int size() const;

		bool isEmpty() const {
			return size() == 0;
		}

		const String& getName() const {
			return name;
		}
	};

  } // namespace core
} // namespace engine

using namespace engine::core;

#endif /*TASKQUEUE_H_*/
