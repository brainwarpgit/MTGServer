/*
 * TreeFile.cpp
 *
 *  Created on: Apr 6, 2011
 *      Author: crush
 */

#include "TreeFile.h"
#include "TreeArchive.h"

void TreeFile::read(const String& path) {
	setLoggingName("TreeFile " + path);
	setLogLevel(Logger::INFO);

	auto source = std::make_shared<TreeFileSource>(path);
	struct {
		uint32 magic, version;
		uint32 count, indexOffset;
		uint32 indexCodec, indexBytes;
		uint32 namesCodec, namesBytes, namesLength;
	} header;
	static_assert(sizeof(header) == 36, "Unexpected TRE header size");
	if (!source->readAt(0, reinterpret_cast<byte*>(&header), sizeof(header)) || header.magic != 'TREE') {
		error("Missing or invalid TRE header.");
		return;
	}

	if (header.version != '0005') {
		error("Unknown Tree version: " + String::valueOf(header.version));
		return;
	}

	const uint32 count = header.count;
	const uint32 indexOffset = header.indexOffset;
	if (count == 0)
		return;

	if (count > INT_MAX / TreeDataBlock::SIZE || indexOffset < sizeof(header)) {
		error("Invalid TRE record count or index offset.");
		return;
	}

	const TreeDataBlock indexBlock(header.indexCodec, header.indexBytes, count * TreeDataBlock::SIZE);
	const TreeDataBlock nameBlock(header.namesCodec, header.namesBytes, header.namesLength);
	const uint64 namesOffset = uint64(indexOffset) + indexBlock.storedSize();
	const uint64 sumsOffset = namesOffset + nameBlock.storedSize();
	if (!source->contains(sumsOffset, uint64(count) * 16)) {
		error("Truncated TRE index.");
		return;
	}

	auto index = indexBlock.read(*source, indexOffset);
	auto names = nameBlock.read(*source, namesOffset);
	if (!index || !names || names[header.namesLength - 1] != 0) {
		error("Could not read TRE records or names.");
		return;
	}

	std::unique_ptr<byte[]> sums(new byte[count * 16]);
	if (!source->readAt(sumsOffset, sums.get(), count * 16)) {
		error("Could not read TRE checksums.");
		return;
	}

	// Validate the entire index before publishing any record from this archive.
	Vector<Reference<TreeFileRecord*> > records;
	for (uint32 i = 0; i < count; ++i) {
		Reference<TreeFileRecord*> record = new TreeFileRecord(source);
		record->readFromBuffer(index.get() + i * TreeDataBlock::SIZE);
		if (!record->fitsBetween(sizeof(header), indexOffset) || record->getNameOffset() >= header.namesLength) {
			error() << "Invalid TRE record " << i;
			return;
		}

		record->setMD5Sum(sums.get() + i * 16);
		records.emplace(std::move(record));
	}

	if (treeArchive != nullptr) {
		for (uint32 i = 0; i < count; ++i) {
			TreeFileRecord* record = records.get(i);
			treeArchive->addRecord(reinterpret_cast<char*>(names.get() + record->getNameOffset()), record);
		}
	}
}
