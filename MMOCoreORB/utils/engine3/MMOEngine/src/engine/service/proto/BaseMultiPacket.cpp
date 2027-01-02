/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#include "BaseMultiPacket.h"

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

	if (singlePacket != nullptr) {
		// In a two-message batch the six-byte header and two length bytes
		// replace both four-byte headers. Allow for the three-byte trailer.
		// A singleton still passes through without allocating a buffer.
		ensureCapacity(Math::min(maxBatch, singlePacket->size() + pack->size() + 3));
		clear();
		insertShort(0x0900);
		insertShort(0);
		insertShort(0x1900);
		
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
	int size = pack->size() - 4;
		
	if (size >= 0xFF) {
		insertByte(0xFF);
		insertShortNet(size);

		//something wrong here client is sending out of orders for our multi packets with size >= 0xFF
		/*if (size == 0xFF) {
			//insertShortNet(size - 0xFF);
			insertByte(0);
			insertByte(0xFF);
		} else {
			insertByte(1);
			insertByte(size - 0xFF);
		}*/

	} else
		insertByte(size);
		
	insertStream(pack->getBuffer() + 4, size);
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
