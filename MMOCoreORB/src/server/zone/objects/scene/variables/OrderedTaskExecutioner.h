
/*
 * OrderedTask.h
 *
 *  Created on: Apr 14, 2015
 *      Author: TheAnswer
 */

#ifndef SRC_SERVER_ZONE_OBJECTS_SCENE_VARIABLES_ORDEREDTASKEXECUTIONER_H_
#define SRC_SERVER_ZONE_OBJECTS_SCENE_VARIABLES_ORDEREDTASKEXECUTIONER_H_

#include "engine/engine.h"

class PendingTasksMap;

namespace server {
namespace zone {
namespace objects {
namespace scene {

class SceneObject;

namespace variables {

template <class TaskOwner>
class OrderedTaskExecutioner : public Task {
protected:
	WeakReference<TaskOwner*> owner;
	Reference<Task*> task{nullptr};

public:
	OrderedTaskExecutioner(TaskOwner* object, Reference<Task*>&& taskToRun) : owner(object), task(std::move(taskToRun)) {
		setCustomTaskQueue(task->getCustomTaskQueue());
	}

	void run() final {
		auto strongReference = owner.get();

		if (strongReference == nullptr)
			return;

		auto pendingTasks = strongReference->getPendingTasks();

		try {
			task->run();
		} catch (const Exception& exc) {
			auto trace = exc.getStackTrace();
			strongReference->error() << "exception in OrderedTaskExecutioner::run: " << exc.getMessage() << "; STACK: " << trace.toStringData();
		} catch (...) {
			StackTrace trace;
			strongReference->error() << "exception in OrderedTaskExecutioner::run: unhandled exception; STACK: " << trace.toStringData();
		}

		auto next = pendingTasks->finishOrdered();
		if (next)
			pendingTasks->dispatchOrdered(strongReference.get(), std::move(next));
	}

	const char* getTaskName() final {
		// The wrapped task stays alive for the worker's diagnostics. Resolve
		// its name only if the worker actually requests it.
		return task->getTaskName();
	}
};

} // namespace variables
} // namespace scene
} // namespace objects
} // namespace zone
} // namespace server

#endif /* SRC_SERVER_ZONE_OBJECTS_SCENE_VARIABLES_ORDEREDTASKEXECUTIONER_H_ */
