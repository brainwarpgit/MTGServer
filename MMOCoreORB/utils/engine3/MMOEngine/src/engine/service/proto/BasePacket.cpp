/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#include "BasePacket.h"

BasePacket::BasePacket() : Message() {
	doSeq = true;

	doEncr = true;
	doComp = false;
	doCRCTest = true;

	outOfOrderCount = 0;
}

// Stream is a virtual base. Only the most-derived constructor supplies
// its initial capacity, so Packet(size) alone cannot reserve this buffer.
BasePacket::BasePacket(int size) : Stream(size > 0 ? size : 0, 0), Message(size) {
	if (size < 0)
		throw PacketIndexOutOfBoundsException(this, size);

	doSeq = true;

	doEncr = true;
	doComp = false;
	doCRCTest = true;

	outOfOrderCount = 0;
}

BasePacket::BasePacket(const Packet* pack, uint32 seq) : Message(pack->size()) {
	pack->copy(this);

	setOffset(pack->getOffset());

	doSeq = true;
	sequence = seq;

	outOfOrderCount = 0;
}

BasePacket* BasePacket::clone(int startoffs) {
	if (startoffs < 0 || startoffs > elementCount)
		throw PacketIndexOutOfBoundsException(this, startoffs);

	// Leave room for close() on datagrams. Larger messages get their
	// trailers when their individual fragments are built.
	const int length = elementCount - startoffs;
	auto pack = new BasePacket(length <= Packet::RAW_MAX_SIZE - 3 ? length + 3 : length);
	if (length)
		copy(pack, startoffs);

	pack->doSeq = doSeq;
	pack->doEncr = doEncr;
	pack->doComp = doComp;
	pack->doCRCTest = doCRCTest;

	return pack;
}

int BasePacket::compareTo(BasePacket* pack) {
	if (sequence < pack->sequence)
		return 1;
	else if (sequence > pack->sequence)
		return -1;
	else
		return 0;
}

void BasePacket::close() {
	if (size() < 100)
		doComp = false;

	const uint8 trailer[] = {static_cast<uint8>(doComp), 0, 0};
	writePrimitive(trailer);
}
