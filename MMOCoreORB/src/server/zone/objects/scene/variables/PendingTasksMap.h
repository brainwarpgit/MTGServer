/*
 * PendingTasksMap.h
 *
 *  Created on: 04/05/2010
 *      Author: victor
 */

#ifndef PENDINGTASKSMAP_H_
#define PENDINGTASKSMAP_H_

#include "engine/engine.h"

#include <deque>
#include <exception>
#include <memory>
#include <mutex>

namespace server {
namespace zone {
namespace objects {
namespace scene {
class SceneObject;

namespace variables {

template <class TaskOwner>
class OrderedTaskExecutioner;
}
}
} // namespace objects
} // namespace zone
} // namespace server

class PendingTasksMap : public Object {
protected:
	mutable Mutex mutex;

	VectorMap<String, Reference<Task*>> taskMap;

private:
	template <class Owner>
	friend class server::zone::objects::scene::variables::OrderedTaskExecutioner;

	using OrderedQueue = std::deque<Reference<Task*>>;

	std::mutex orderedMutex;
	std::unique_ptr<OrderedQueue> pendingTasks;
	Reference<Task*> firstQueued;
	bool orderedActive = false;

	Reference<Task*> finishOrdered();

	template <class Owner>
	void dispatchOrdered(Owner* owner, Reference<Task*>&& task) {
		using Executor = server::zone::objects::scene::variables::OrderedTaskExecutioner<Owner>;
		std::exception_ptr failure;
		while (task) {
			try {
				Reference<Task*> executor = new Executor(owner, std::move(task));
				executor->execute();
				break;
			} catch (...) {
				// A rejected dispatch (e.g. an unknown custom queue) must not
				// strand tasks that arrived while the executor was being posted.
				if (!failure)
					failure = std::current_exception();
				task = finishOrdered();
			}
		}
		if (failure)
			std::rethrow_exception(failure);
	}

public:
	PendingTasksMap();
	~PendingTasksMap();

	int put(const String& name, Task* task);

	void drop(const String& name);

	bool contains(const String& name);

	Reference<Task*> get(const String& name) const;

	template <class Owner>
	void putOrdered(Task* task, Owner* owner) {
		if (task == nullptr)
			return;

		Reference<Task*> next = task;
		{
			// Publish a complete entry or claim the idle chain under the same
			// lock. Never call the scheduler or run user code while holding it.
			std::lock_guard<std::mutex> guard(orderedMutex);
			if (orderedActive) {
				if (!pendingTasks) {
					// Use the inline slot for a single waiting task. Once a
					// backlog needs the deque, all later arrivals go there.
					if (!firstQueued) {
						firstQueued = std::move(next);
						return;
					}
					pendingTasks = std::make_unique<OrderedQueue>();
				}
				pendingTasks->emplace_back(std::move(next));
				return;
			}
			orderedActive = true;
		}

		dispatchOrdered(owner, std::move(next));
	}
};

#endif /* PENDINGTASKSMAP_H_ */
