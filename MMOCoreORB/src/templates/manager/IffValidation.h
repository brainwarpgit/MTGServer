#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace IffValidation {
	// Engine3 copies each declared payload before advancing its stream. Check
	// boundaries against the enclosing FORM before it allocates any chunks.
	inline bool validChunks(const std::uint8_t* data, std::size_t remaining, unsigned depth = 0) {
		if (depth > 64 || (depth == 0 && remaining == 0))
			return false;

		while (remaining != 0) {
			if (remaining < 8)
				return false;

			const bool form = std::memcmp(data, "FORM", 4) == 0;
			const auto size = (std::uint32_t(data[4]) << 24) | (std::uint32_t(data[5]) << 16) |
			                  (std::uint32_t(data[6]) << 8) | data[7];
			data += 8;
			remaining -= 8;

			if (size > remaining)
				return false;

			// The first four payload bytes name the FORM. Only the remainder is a chunk list.
			if (form && (size < 4 || !validChunks(data + 4, size - 4, depth + 1)))
				return false;

			data += size;
			remaining -= size;
		}

		return true;
	}
}
