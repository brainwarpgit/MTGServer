/*
** Copyright (C) 2007-2019 SWGEmu
** See file COPYING for copying conditions.
*/

#include "BaseFragmentedPacket.h"

#include "engine/log/Logger.h"

#define MAX_COMPLETE_FRAG_SIZE 1500000

namespace BPDetail {
	static Logger logger("BaseFragmentedPacket");
}

using namespace BPDetail;

BaseFragmentedPacket::BaseFragmentedPacket() : BasePacket() {
	singlePacket = nullptr;

	totalSize = 0;
}

BaseFragmentedPacket::BaseFragmentedPacket(BasePacket* pack) : BasePacket() {
	singlePacket = pack;

	totalSize = 0;
}

BaseFragmentedPacket::~BaseFragmentedPacket() {
	if (singlePacket) {
		if (singlePacket->getReferenceCount())
			singlePacket->release();
		else
			delete singlePacket;
	}
}

bool BaseFragmentedPacket::addFragment(Packet* pack) {
	if (totalSize == 0) {
		totalSize = pack->parseNetInt();

		if (totalSize < 0 || totalSize > MAX_COMPLETE_FRAG_SIZE) {
			addError() << "received fragmented packet with size too big = (" << totalSize << ") for frag: " << pack->toStringData();

			return false;
		} else if (totalSize == 0) {
			addError() << "fragmented total size totalSize parsed 0!";

			return false;
		}
	}

	int packetOffset = pack->getOffset();

	int readBytes = pack->size() - packetOffset;

	if (readBytes + size() > totalSize)
		readBytes = totalSize - size();

	if (readBytes < 0) {
		addError() << "error parsing fragmented packet readBytes < 0";
		return false;
	}

	insertStream(pack->getBuffer() + packetOffset, readBytes/* - 3*/);

	return true;
}

BasePacket* BaseFragmentedPacket::getFragment() {
	const bool first = totalSize == 0;
	const int header = first ? 8 : 4;
	const int trailer = 3;
	const int pos = first ? 4 : totalSize;
	if (pos > singlePacket->size())
		throw PacketIndexOutOfBoundsException(singlePacket, pos);

	const int fragsize = Math::min(Packet::RAW_MAX_SIZE - header - trailer, singlePacket->size() - pos);

	// Include the trailer written by close() so each fragment needs just
	// one buffer, even for a short final payload.
	auto frag = new BasePacket(header + fragsize + trailer);
	frag->setCompression(true);
	const uint16 prefix[] = {0x0D00, 0};
	frag->writePrimitive(prefix);
	if (first)
		frag->insertIntNet(singlePacket->size() - 4);

	frag->insertStream(singlePacket->getBuffer() + pos, fragsize);
	totalSize = pos + fragsize;

	return frag;
}

bool BaseFragmentedPacket::isComplete() {
	int currentSize = size();

	if (currentSize < totalSize)
		return false;
	else if (currentSize == totalSize) {
		return true;
	} else {
		addError() << "fragmented packet exceeded size (" << totalSize << ") - size = " << currentSize;
		throw Exception(getError());
	}
}

bool BaseFragmentedPacket::hasFragments() const {
	return totalSize < singlePacket->size();
}
