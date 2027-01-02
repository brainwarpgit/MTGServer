/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#ifndef UPDATEMODIFIEDOBJECTSTHREAD_H_
#define UPDATEMODIFIEDOBJECTSTHREAD_H_

#include "engine/engine.h"

#include "SaveWorkerSignal.h"
#include "DOBObjectManager.h"

namespace engine {
	namespace ORB {

	class UpdateModifiedObjectsThread : public Thread {
		DOBObjectManager* objectManager;

		ArrayList<DistributedObject*>* objectsToUpdate;
		ArrayList<DistributedObject*>* objectsToDelete;
		int startOffset;
		int endOffset;
		int threadId;

		SaveWorkerSignal signal;
		bool loadedDBHandles = false;
		bool hasWork = false;

		engine::db::berkeley::Transaction* transaction;

		int cpu;

	public:
		UpdateModifiedObjectsThread(int id, DOBObjectManager* manager, int cpu);

		void run() NO_THREAD_SAFETY_ANALYSIS;

		void commitObjectsToDatabase();
		void commitTransaction() NO_THREAD_SAFETY_ANALYSIS;

		inline void setObjectsToUpdateVector(ArrayList<DistributedObject*>* objectsToUpdate) {
			this->objectsToUpdate = objectsToUpdate;
		}

		inline void setObjectsToDeleteVector(ArrayList<DistributedObject*>* objectsToDelete) {
			this->objectsToDelete = objectsToDelete;
		}

		inline void setTransaction(engine::db::berkeley::Transaction* trans) {
			transaction = trans;
		}

		inline void setStartOffset(int offset) {
			startOffset = offset;
		}

		inline void setEndOffset(int offset) {
			endOffset = offset;
		}

		inline void stopWork() {
			signal.submit(SaveWorkerSignal::Job::Stop);
			join();
		}

		inline void signalActivity() {
			signal.submit(SaveWorkerSignal::Job::Copy);
		}

		inline void waitFinishedWork() {
			signal.waitIdle();
		}

		// The master calls this after all copies have finished, one worker at
		// a time. Each worker commits on its own thread-local database handle.
		inline bool commitAndWait() {
			if (!hasWork)
				return false;

			signal.submit(SaveWorkerSignal::Job::Commit);
			signal.waitIdle();
			return true;
		}
	};

  } // namespace ORB
} // namespace engine

#endif /* UPDATEMODIFIEDOBJECTSTHREAD_H_ */
