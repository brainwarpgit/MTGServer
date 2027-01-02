/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/
/*
 * CommitMasterTransactionThread.cpp
 *
 *  Created on: 18/02/2012
 *      Author: victor
 */

#include "engine/orb/DistributedObjectBroker.h"

#include "DOBObjectManager.h"

#include "UpdateModifiedObjectsThread.h"

#include "CommitMasterTransactionThread.h"
#include "IncrementalSave.h"

CommitMasterTransactionThread::CommitMasterTransactionThread() : Logger("CommitMasterTransactionThread") {
	transaction = nullptr;
	threads = nullptr;

	objectsToDeleteFromRam = nullptr;

	numberOfThreads = 0;

	doRun = true;
}

CommitMasterTransactionThread::~CommitMasterTransactionThread() {
	if (doRun) {
		shutdown();
	}
}

void CommitMasterTransactionThread::startWatch(engine::db::berkeley::Transaction* trans, Vector<UpdateModifiedObjectsThread*>* workers, int number, Vector<DistributedObject* >* objectsToCollect) {
	fatal(workers != nullptr) << "workers is null";
	fatal(objectsToCollect != nullptr) << "objectsToCollect is null";

	blockMutex.lock();
	transaction = trans;
	threads = workers;
	numberOfThreads = number;
	objectsToDeleteFromRam = objectsToCollect;

	waitCondition.signal(&blockMutex);

	blockMutex.unlock();
}

void CommitMasterTransactionThread::run() {
	blockMutex.lock();
	while (doRun || threads != nullptr) {
		while (doRun && threads == nullptr)
			waitCondition.wait(&blockMutex);

		if (threads != nullptr)
			commitData();

		transaction = nullptr;
		threads = nullptr;
		objectsToDeleteFromRam = nullptr;
	}
	blockMutex.unlock();
}

void CommitMasterTransactionThread::shutdown() {
	doRun = false;

	blockMutex.lock();

	waitCondition.broadcast(&blockMutex);

	blockMutex.unlock();

	join();
}

int CommitMasterTransactionThread::garbageCollect(DOBObjectManager* objectManager) {
	int i = 0;

	if (objectsToDeleteFromRam == nullptr) {
		return i;
	}

	static const int objectsToDeletePerSleep = Core::getIntProperty("ObjectManager.objectsToDeletePerSleepThrottle", 10000);
	static const int actualObjectsToDeleteSleep = Core::getIntProperty("ObjectManager.actualObjectsToDeleteSleepThrottle", 100);
	static const int objectsToDeleteSleep = Core::getIntProperty("ObjectManager.objectsToDeleteSleepThrottle", 25);

	for (int j = 0; j < objectsToDeleteFromRam->size(); ++j) {
		DistributedObject* object = objectsToDeleteFromRam->getUnsafe(j);

		Locker locker(objectManager);

		bool removed = false;

		if (object->getReferenceCount() == 2 && canCollectObject(object)) {
			if (objectManager->localObjectDirectory.tryRemoveHelper(object->_getObjectID())) {
				++i;
				removed = true;
			}
		}

		if (objectsToDeleteSleep > 0 && shouldThrottleCollection(j + 1, i, removed, objectsToDeletePerSleep, actualObjectsToDeleteSleep)) {
			locker.release();

			Thread::sleep(objectsToDeleteSleep);
		}
	}

	delete objectsToDeleteFromRam;
	objectsToDeleteFromRam = nullptr;

	return i;
}

void CommitMasterTransactionThread::commitData() NO_THREAD_SAFETY_ANALYSIS {
	Timer workers;
	workers.start();
	// Retain an explicitly configured delay, but completion no longer needs
	// a periodic poll. Never commit two child transactions concurrently.
	static const int throttle = Core::getIntProperty("ObjectManager.databaseWatchThreadThrottle", 0);
	for (int i = 0; i < numberOfThreads; ++i) {
		if (threads->get(i)->commitAndWait() && throttle > 0)
			Thread::sleep(throttle);
	}

	DOBObjectManager* objectManager = DistributedObjectBroker::instance()->getObjectManager();

	objectManager->info(true) << "waited for worker commits in " << workers.stopMs() << " ms";

	if (DistributedObjectBroker::instance()->isRootBroker()) {
		Timer master;
		master.start();
		ObjectDatabaseManager::instance()->commitTransaction(transaction);
		auto commitMs = master.stopMs();
		master.start();
		ObjectDatabaseManager::instance()->checkpoint();
		objectManager->info(true) << "master commit in " << commitMs << " ms, checkpoint in " << master.stopMs() << " ms";

		objectManager->onCommitData();
	}

	objectManager->info(true) << "starting garbage collection for " << objectsToDeleteFromRam->size() << " candidates";

	int objs = garbageCollect(objectManager);

	objectManager->info(true) << "deleted from ram " << objs << " objects";

	objectManager->finishObjectUpdate();
}
