/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#include "BaseMultiPacket.h"
#include <cstring>

namespace {
// As in the client queues, an accepted message transfers a raw packet
// or one acquired reference. A rejected message is still the caller's.
void releaseInput(BasePacket* packet) {
	if (packet->getReferenceCount())
		packet->release();
	else
		delete packet;
}
} // namespace

BaseMultiPacket::BaseMultiPacket(BasePacket* pack) : BasePacket() {
	singlePacket = pack;

	setSequencing(true);
}

BaseMultiPacket::~BaseMultiPacket() {
	// A client can disconnect before the first message was flushed.
	if (singlePacket)
		releaseInput(singlePacket);
}
	
bool BaseMultiPacket::add(BasePacket* pack) {
	constexpr int maxBatch = 460;

	// Reject incomplete headers before consuming either input.
	if (pack == nullptr || pack->size() < 4 || (singlePacket && singlePacket->size() < 4))
		return false;

	if (singlePacket != nullptr) {
		// In a two-message batch the six-byte header and two length bytes
		// replace both four-byte headers. Allow for the three-byte trailer.
		// A singleton still passes through without allocating a buffer.
		ensureCapacity(Math::min(maxBatch, singlePacket->size() + pack->size() + 3));
		clear();
		const uint16 header[] = {0x0900, 0, 0x1900};
		writePrimitive(header);
		
		insertPacket(singlePacket);
		
		setCompression(singlePacket->doCompression());
		
		releaseInput(singlePacket);
		singlePacket = nullptr;
	}
	
	if (size() + pack->size() > maxBatch)
		return false;
		
	insertPacket(pack);

	setCompression(doCompression() || pack->doCompression());

	releaseInput(pack);
	return true;
}

void BaseMultiPacket::insertPacket(BasePacket* pack) {
	const int length = pack->size() - 4;
	const int prefix = length < 0xFF ? 1 : 3;
	// Grow once and locate the prefix after any reallocation.
	extendSize(prefix + length);
	auto start = offset - length - prefix;
	if (prefix == 1) {
		start[0] = static_cast<char>(length);
	} else {
		start[0] = static_cast<char>(0xFF);
		const uint16 encoded = htons(length);
		std::memcpy(start + 1, &encoded, sizeof(encoded));
	}

	std::memcpy(start + prefix, pack->getBuffer() + 4, length);
}

BasePacket* BaseMultiPacket::getPacket() {
	if (singlePacket != nullptr) {
		BasePacket* pack = singlePacket;
		singlePacket = nullptr;
		delete this;
		return pack;
	} else
		return this;
}
