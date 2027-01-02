/*
 * PendingTasksMap.cpp
 *
 *  Created on: Apr 14, 2015
 *      Author: TheAnswer
 */

#include "server/zone/objects/scene/SceneObject.h"

#include "PendingTasksMap.h"
#include "OrderedTaskExecutioner.h"

using namespace server::zone::objects::scene::variables;
using namespace server::zone::objects::scene;

PendingTasksMap::PendingTasksMap() : taskMap(0, 0) {
	taskMap.setNoDuplicateInsertPlan();
	taskMap.setNullValue(nullptr);
}

PendingTasksMap::~PendingTasksMap() = default;

int PendingTasksMap::put(const String& name, Task* task) {
	Locker guard(&mutex);

	return taskMap.put(name, task);
}

void PendingTasksMap::drop(const String& name) {
	Locker guard(&mutex);

	taskMap.drop(name);
}

bool PendingTasksMap::contains(const String& name) {
	Locker guard(&mutex);

	return taskMap.contains(name);
}

Reference<Task*> PendingTasksMap::get(const String& name) const {
	Locker guard(&mutex);

	return taskMap.get(name);
}

Reference<Task*> PendingTasksMap::finishOrdered() {
	std::lock_guard<std::mutex> guard(orderedMutex);
	if (firstQueued)
		return std::move(firstQueued);

	if (!pendingTasks || pendingTasks->empty()) {
		orderedActive = false;
		return nullptr;
	}

	auto next = std::move(pendingTasks->front());
	pendingTasks->pop_front();
	return next;
}
