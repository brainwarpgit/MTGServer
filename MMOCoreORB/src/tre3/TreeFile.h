/*
 * TreeFile.h
 *
 *  Created on: Apr 5, 2011
 *      Author: crush
 */

#ifndef TREEFILE_H_
#define TREEFILE_H_

#include "TreeFileRecord.h"
#include "TreeDataBlock.h"

class TreeArchive;

class TreeFile : public Logger {
	TreeArchive* treeArchive;

public:
	explicit TreeFile(TreeArchive* archive) : treeArchive(archive) {
	}

	void read(const String& path);
};

#endif /* TREEFILE_H_ */
