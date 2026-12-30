/*
 * TreeDataBlock.h
 *
 *  Created on: Apr 6, 2011
 *      Author: crush
 */

#ifndef TREEDATABLOCK_H_
#define TREEDATABLOCK_H_

#include "engine/engine.h"
#include "TreeFileSource.h"
#include <climits>
#include <memory>

namespace zlib {
	#include <zlib.h>
}

class TreeDataBlock {
	uint32 compressionType;
	uint32 compressedSize;
	uint32 uncompressedSize;

public:
	static constexpr uint32 SIZE = 6 * sizeof(uint32);

	TreeDataBlock(uint32 type, uint32 stored, uint32 size)
		: compressionType(type), compressedSize(stored), uncompressedSize(size) {
	}

	uint32 storedSize() const {
		return compressionType == 0 ? uncompressedSize : compressedSize;
	}

	std::unique_ptr<byte[]> read(TreeFileSource& source, uint64 offset) const {
		if (uncompressedSize == 0 || uncompressedSize > INT_MAX ||
			(compressionType != 0 && compressionType != 2) ||
			storedSize() == 0 || !source.contains(offset, storedSize()))
			return nullptr;

		std::unique_ptr<byte[]> result(new byte[uncompressedSize]);
		if (compressionType == 0) {
			if (!source.readAt(offset, result.get(), uncompressedSize))
				return nullptr;
		} else {
			std::unique_ptr<byte[]> compressed(new byte[compressedSize]);
			if (!source.readAt(offset, compressed.get(), compressedSize))
				return nullptr;

			unsigned long length = uncompressedSize;
			if (zlib::uncompress(result.get(), &length, compressed.get(), compressedSize) != Z_OK ||
				length != uncompressedSize)
				return nullptr;
		}

		return result;
	}
};

#endif /* TREEDATABLOCK_H_ */
