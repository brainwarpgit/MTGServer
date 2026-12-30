#pragma once

#include "system/io/File.h"
#include <cerrno>
#include <mutex>

// Keep the same open file for the index and every subsequent payload read.
// Replacing a TRE by rename must not redirect existing offsets to a new file.
class TreeFileSource {
	File file;
	uint64 length = 0;
#ifdef PLATFORM_WIN
	std::mutex cursor;
#endif

public:
	explicit TreeFileSource(const String& path) : file(path) {
		file.setBinary();
		if (file.setReadOnly()) {
			const long size = file.size();
			if (size > 0)
				length = size;
		}
	}

	TreeFileSource(const TreeFileSource&) = delete;
	TreeFileSource& operator=(const TreeFileSource&) = delete;

	bool contains(uint64 offset, uint64 size) const {
		return offset <= length && size <= length - offset;
	}

	bool readAt(uint64 offset, byte* dest, uint32 size) {
		if (!contains(offset, size))
			return false;

#ifdef PLATFORM_WIN
		std::lock_guard<std::mutex> lock(cursor);
		FILE* stream = file.getDescriptor();
		return _fseeki64(stream, offset, SEEK_SET) == 0 && fread(dest, 1, size, stream) == size;
#else
		const int fd = fileno(file.getDescriptor());
		while (size != 0) {
			const auto n = ::pread(fd, dest, size, offset);
			if (n < 0 && errno == EINTR)
				continue;
			if (n <= 0)
				return false;

			dest += n;
			offset += n;
			size -= n;
		}
		return true;
#endif
	}
};
