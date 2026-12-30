/*
 * TreeFileRecord.h
 *
 *  Created on: Apr 6, 2011
 *      Author: crush
 */

#ifndef TREEFILERECORD_H_
#define TREEFILERECORD_H_

#include "TreeDataBlock.h"

class TreeFileRecord : public Object, public Logger {
	String recordName;
	std::shared_ptr<TreeFileSource> source;

	uint32 checksum;
	uint32 uncompressedSize;
	uint32 fileOffset;
	uint32 compressionType;
	uint32 compressedSize;
	uint32 nameOffset;

	byte md5Sum[16];

public:
	explicit TreeFileRecord(const std::shared_ptr<TreeFileSource>& file)
		: Object(), Logger(), source(file), checksum(0), uncompressedSize(0),
		  fileOffset(0), compressionType(0), compressedSize(0), nameOffset(0) {
		setLoggingName("TreeFileRecord");
		setLogging(false);

		memset(md5Sum, 0, 16);
	}

	TreeFileRecord(const TreeFileRecord& tfr) : Object(), Logger() {
		recordName = tfr.recordName;
		source = tfr.source;
		checksum = tfr.checksum;
		uncompressedSize = tfr.uncompressedSize;
		fileOffset = tfr.fileOffset;
		compressionType = tfr.compressionType;
		compressedSize = tfr.compressedSize;
		nameOffset = tfr.nameOffset;
		memcpy(md5Sum, tfr.md5Sum, 16);

		setLoggingName("TreeFileRecord " + recordName);
		setLogging(false);
	}

	TreeFileRecord& operator= (const TreeFileRecord& tfr) {
		if (this == &tfr)
			return *this;

		recordName = tfr.recordName;
		source = tfr.source;
		checksum = tfr.checksum;
		uncompressedSize = tfr.uncompressedSize;
		fileOffset = tfr.fileOffset;
		compressionType = tfr.compressionType;
		compressedSize = tfr.compressedSize;
		nameOffset = tfr.nameOffset;
		memcpy(md5Sum, tfr.md5Sum, 16);

		setLoggingName("TreeFileRecord " + recordName);

		return *this;
	}

	int compareTo(const TreeFileRecord& tfr) const {
		return recordName.compareTo(tfr.recordName);
	}

	int compareTo(const String& fileName) const {
		return recordName.compareTo(fileName);
	}

	void readFromBuffer(const byte* buffer) {
		uint32 fields[6];
		memcpy(fields, buffer, sizeof(fields));
		checksum = fields[0];
		uncompressedSize = fields[1];
		fileOffset = fields[2];
		compressionType = fields[3];
		compressedSize = fields[4];
		nameOffset = fields[5];
	}

	bool fitsBetween(uint32 firstOffset, uint32 indexOffset) const {
		// A zero-length entry hides a file from an older patch.
		if (uncompressedSize == 0)
			return true;

		const TreeDataBlock block(compressionType, compressedSize, uncompressedSize);
		return fileOffset >= firstOffset && fileOffset < indexOffset && block.storedSize() <= indexOffset - fileOffset;
	}

	byte* getBytes() const {
		const TreeDataBlock block(compressionType, compressedSize, uncompressedSize);
		return block.read(*source, fileOffset).release();
	}

	String toString() const {
		StringBuffer str;
		str << "Checksum: " << checksum;
		str << " UncompressedSize: " << uncompressedSize;
		str << " FileOffset: " << fileOffset;
		str << " CompressionType: " << compressionType;
		str << " FileSize: " << compressedSize;
		str << " NameOffset: " << nameOffset;

		return str.toString();
	}

	inline void setMD5Sum(byte sum[16]) {
		memcpy(&md5Sum, sum, 16);
	}

	inline uint32 getNameOffset() const {
		return nameOffset;
	}

	inline uint32 getCompressionType() const {
		return compressionType;
	}

	inline uint32 getUncompressedSize() const {
		return uncompressedSize;
	}

	inline void setRecordName(const String& name) {
		recordName = name;
	}

	inline const String& getRecordName() const {
		return recordName;
	}
};

#endif /* TREEFILERECORD_H_ */
