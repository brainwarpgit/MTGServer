/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#include "UpdateModifiedObjectsThread.h"
#include "IncrementalSave.h"

UpdateModifiedObjectsThread::UpdateModifiedObjectsThread(int id, DOBObjectManager* manager, int cpu) {
	objectManager = manager;
	objectsToUpdate = nullptr;
	objectsToDelete = nullptr;
	startOffset = 0;
	endOffset = 0;
	threadId = id;
	transaction = nullptr;

	this->cpu = cpu;
}

void UpdateModifiedObjectsThread::run() NO_THREAD_SAFETY_ANALYSIS {
	assignToCPU(cpu);

	for (;;) {
		auto job = signal.waitForJob();
		if (job == SaveWorkerSignal::Job::Stop)
			return;

		if (job == SaveWorkerSignal::Job::Copy) {
			commitObjectsToDatabase();

			if (!loadedDBHandles) {
				auto dbManager = ObjectDatabaseManager::instance();
				auto dbCount = dbManager->getTotalDatabaseCount();

				for (int i = 0; i < dbCount; i++)
					dbManager->getDatabase(i)->getDatabaseHandle();

				loadedDBHandles = true;
			}

			objectsToUpdate = nullptr;
			objectsToDelete = nullptr;
			hasWork = true;
		} else {
			commitTransaction();
			hasWork = false;
		}

		signal.finish();
	}
}

void UpdateModifiedObjectsThread::commitTransaction() NO_THREAD_SAFETY_ANALYSIS {
	if (transaction != nullptr) {
		Timer timer;
		timer.start();
		ObjectDatabaseManager::instance()->commitLocalTransaction(transaction);
		transaction = nullptr;
		objectManager->info(true) << "thread " << threadId << " committed objects in " << timer.stopMs() << " ms";
	} else if (DistributedObjectBroker::instance()->isRootBroker()) {
		ObjectDatabaseManager::instance()->commitLocalTransaction();
	}
}

void UpdateModifiedObjectsThread::commitObjectsToDatabase() {
	try {
		Time start(Time::MONOTONIC_TIME);

		if (objectsToUpdate != nullptr) {
			int j = 0;

			for (int i = startOffset; i < endOffset; ++i) {
				// Dispatch validated this range. The backing storage is stable,
				// but a full scan can still be appending to the list.
				DistributedObject* object = objectsToUpdate->getUnsafe(i);

				if (object->isPersistent() && objectManager->commitUpdatePersistentObjectToDB(object) == 0)
					++j;
			}

			objectManager->info(true) << "thread " << threadId << " copied "
				<< commas << j << " modified objects into ram in " << start.miliDifference(Time::MONOTONIC_TIME) << " ms";
		}

		start.updateToCurrentTime(Time::MONOTONIC_TIME);

		if (objectsToDelete != nullptr) {
			for (int i = 0; i < objectsToDelete->size(); ++i) {
				DistributedObject* object = objectsToDelete->getUnsafe(i);

				if (!object->_isDeletedFromDatabase()) {
					if (objectManager->commitDestroyObjectToDB(object->_getObjectID()) == 0)
						object->_setDeletedFromDatabase(true);
					else
						IncrementalSave::requestFullScan();
				}
			}

			objectManager->info(true) << "thread " << threadId << " commited "
				<< commas << objectsToDelete->size() <<  " objects for deletion into ram in " << start.miliDifference(Time::MONOTONIC_TIME) << " ms";
		}
	} catch (const Exception& e) {
		IncrementalSave::requestFullScan();
		objectManager->error(e.getMessage());
	} catch (...) {
		IncrementalSave::requestFullScan();
		objectManager->error("unreported exception caught");

		throw;
	}
}
