#include "gtest/gtest.h"
#include "engine/service/proto/BaseClient.h"
#include "engine/service/proto/BaseMessage.h"
#include "engine/service/proto/packets/AcknowledgeMessage.h"
#include "server/zone/packets/scene/UpdateTransformMessage.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <string>

namespace {
BasePacket* dataPacket(const char* body, int length) {
	auto packet = new BaseMessage();
	packet->insertStream(body, length);
	return packet;
}

TEST(PacketAssembly, ReturnsTheOriginalSingletonAndHonorsTheBatchLimit) {
	std::array<char, 254> body{};
	for (size_t i = 0; i < body.size(); ++i)
		body[i] = static_cast<char>(i);

	auto first = dataPacket(body.data(), 254);
	auto single = new BaseMultiPacket(first);
	std::unique_ptr<BasePacket> original(single->getPacket());
	EXPECT_EQ(first, original.get());
	EXPECT_EQ(258, original->size());

	// The admission check counts the entire incoming packet, including its
	// four-byte header. Filling to that limit produces 457 bytes on the wire.
	auto batch = new BaseMultiPacket(dataPacket(body.data(), 254));
	std::unique_ptr<BasePacket> extra(dataPacket(body.data(), 196));
	EXPECT_FALSE(batch->add(extra.get()));
	auto second = dataPacket(body.data(), 195);
	second->setCompression(true);
	ASSERT_TRUE(batch->add(second));
	EXPECT_FALSE(batch->add(extra.get()));
	std::unique_ptr<BasePacket> result(batch->getPacket());
	ASSERT_EQ(457, result->size());
	EXPECT_EQ(result->size(), result->getOffset());
	EXPECT_TRUE(result->doCompression());
	EXPECT_TRUE(result->isMultiPacket());
	EXPECT_TRUE(result->isDataChannelPacket());
	EXPECT_EQ(0, result->parseShort(2));
	EXPECT_EQ(254, result->parseByte(6));
	EXPECT_EQ(0, std::memcmp(body.data(), result->getBuffer() + 7, 254));
	EXPECT_EQ(195, result->parseByte(261));
	EXPECT_EQ(0, std::memcmp(body.data(), result->getBuffer() + 262, 195));
	result->close();
	EXPECT_EQ(460, result->size());
	EXPECT_EQ(1, result->parseByte(457));
}

TEST(PacketAssembly, FragmentSizesRoundTripThroughTheReceiver) {
	std::array<char, 4096> body{};
	for (size_t i = 0; i < body.size(); ++i)
		body[i] = static_cast<char>(i * 17);
	for (int length : {485, 486, 487, 974, 975, 1463, 4096}) {
		BaseFragmentedPacket source(dataPacket(body.data(), length));
		BaseFragmentedPacket receiver;
		int consumed = 0;
		while (source.hasFragments()) {
			std::unique_ptr<BasePacket> part(source.getFragment());
			ASSERT_TRUE(part->doCompression());
			ASSERT_EQ(0x0D00, part->parseShort(0));
			ASSERT_EQ(0, part->parseShort(2));
			int header = consumed ? 4 : 8;
			int bytes = std::min(496 - 3 - header, length - consumed);
			ASSERT_GT(bytes, 0);
			ASSERT_EQ(header + bytes, part->size());
			EXPECT_EQ(part->size(), part->getOffset());
			EXPECT_EQ(0, std::memcmp(body.data() + consumed, part->getBuffer() + header, bytes));
			consumed += bytes;
			part->setOffset(4);
			ASSERT_TRUE(receiver.addFragment(part.get()));
			EXPECT_EQ(consumed == length, receiver.isComplete());
		}
		ASSERT_EQ(length, consumed);
		ASSERT_EQ(length, receiver.size());
		EXPECT_EQ(0, std::memcmp(body.data(), receiver.getBuffer(), length));
	}
}

TEST(PacketAssembly, LengthPrefixesAreExactAcrossTheExtendedSizeBoundary) {
	std::array<char, 256> body{};
	for (int length : {254, 255, 256}) {
		auto batch = new BaseMultiPacket(dataPacket(body.data(), 4));
		ASSERT_TRUE(batch->add(dataPacket(body.data(), length)));
		std::unique_ptr<BasePacket> packet(batch->getPacket());
		const int prefix = length < 255 ? 1 : 3;
		ASSERT_EQ(11 + prefix + length, packet->size());
		EXPECT_EQ(std::min(255, length), packet->parseByte(11));
		if (prefix == 3) {
			EXPECT_EQ(length >> 8, packet->parseByte(12));
			EXPECT_EQ(length & 0xFF, packet->parseByte(13));
		}
	}
}

TEST(PacketAssembly, ClonesPreserveTheBodyOffsetAndTrailerFlags) {
	std::array<char, 256> body{};
	for (int length : {95, 96, 256}) {
		std::unique_ptr<BasePacket> packet(dataPacket(body.data(), length));
		packet->setCompression(true);
		const int size = packet->size();
		packet->setOffset(4);
		std::unique_ptr<BasePacket> clone(packet->clone());
		EXPECT_EQ(4, clone->getOffset());
		ASSERT_EQ(size, clone->size());
		EXPECT_EQ(0, std::memcmp(packet->getBuffer(), clone->getBuffer(), size));
		clone->setOffset(size);
		clone->close();
		ASSERT_EQ(size + 3, clone->size());
		EXPECT_EQ(size + 3, clone->getOffset());
		EXPECT_EQ(size >= 100, clone->doCompression());
		EXPECT_EQ(size >= 100, clone->parseByte(size));
		EXPECT_EQ(0, clone->parseShort(size + 1));
		EXPECT_TRUE(packet->doCompression());
		EXPECT_EQ(size, packet->size());
		std::unique_ptr<BasePacket> bodyOnly(packet->clone(4));
		EXPECT_EQ(length, bodyOnly->getOffset());
		ASSERT_EQ(length, bodyOnly->size());
		EXPECT_EQ(0, std::memcmp(body.data(), bodyOnly->getBuffer(), length));
	}
}

TEST(PacketAssembly, InvalidBodyRangesAreRejectedBeforeCopying) {
	auto shortPacket = new BasePacket();
	shortPacket->insertShort(0x0900);
	BaseFragmentedPacket fragments(shortPacket);
	EXPECT_THROW(shortPacket->clone(-1), PacketIndexOutOfBoundsException);
	EXPECT_THROW(shortPacket->clone(3), PacketIndexOutOfBoundsException);
	std::unique_ptr<BasePacket> empty(shortPacket->clone(shortPacket->size()));
	EXPECT_EQ(0, empty->size());
	EXPECT_EQ(0, empty->getOffset());
	EXPECT_THROW(fragments.getFragment(), PacketIndexOutOfBoundsException);
}

class AssemblyClient : public BaseClient {
public:
	using BaseClient::close;
	using BaseClient::getNextSequencedPacket;

	void stage(BasePacket* packet) {
		bufferedPacket = new BaseMultiPacket(packet);
	}
};

class CountingMessage : public BaseMessage {
	int& destroyed;
public:
	explicit CountingMessage(int& destroyed) : destroyed(destroyed) {}
	~CountingMessage() override { ++destroyed; }
};

#if !defined(LOCKFREE_BCLIENT_BUFFERS) && !defined(WITH_STM)
TEST(PacketAssembly, ClientPreservesAggregationAndFragmentBoundaries) {
	Reference<AssemblyClient*> client = new AssemblyClient();
	client->initialize();
	client->setPacketLoss(101);
	std::array<char, 486> body{};
	std::array<std::unique_ptr<BasePacket>, 5> packets;
	{
		// Keep the periodic sender out until we have drained and closed
		// the client. No datagrams leave the in-memory queues.
		std::lock_guard<Mutex> guard(*client.get());
		client->sendPacket(dataPacket(body.data(), 254), false);
		EXPECT_NE(nullptr, client->getRawBufferedPacket());
		client->sendPacket(dataPacket(body.data(), 255), false);
		EXPECT_EQ(nullptr, client->getRawBufferedPacket());
		client->sendPacket(dataPacket(body.data(), 485), false); // 489 bytes
		client->sendPacket(dataPacket(body.data(), 486), false); // 490 bytes
		for (auto& packet : packets)
			packet.reset(client->getNextSequencedPacket());
		EXPECT_EQ(nullptr, client->getNextSequencedPacket());
		client->close();
	}
	for (auto& packet : packets)
		ASSERT_NE(nullptr, packet);
	EXPECT_EQ(258, packets[0]->size());
	EXPECT_EQ(259, packets[1]->size());
	EXPECT_EQ(489, packets[2]->size());
	EXPECT_EQ(0x0900, packets[2]->parseShort(0));
	EXPECT_EQ(493, packets[3]->size());
	EXPECT_EQ(0x0D00, packets[3]->parseShort(0));
	EXPECT_EQ(5, packets[4]->size());
	EXPECT_EQ(0x0D00, packets[4]->parseShort(0));
}
#endif

TEST(PacketAssembly, UnsentSingletonsAreDestroyedOnceOnClose) {
	int destroyed = 0;
	Reference<AssemblyClient*> client = new AssemblyClient();
	client->initialize();
	client->stage(new CountingMessage(destroyed));
	std::unique_ptr<BasePacket> sent(client->getNextSequencedPacket());
	ASSERT_NE(nullptr, sent);
	EXPECT_EQ(nullptr, client->getRawBufferedPacket());
	EXPECT_EQ(0, destroyed);

	client->stage(new CountingMessage(destroyed));
	client->close();
	EXPECT_EQ(nullptr, client->getRawBufferedPacket());
	EXPECT_EQ(1, destroyed);
	sent.reset();
	EXPECT_EQ(2, destroyed);
}

TEST(PacketAssembly, OnlyAcceptedReferencesAreReleased) {
	std::array<char, 254> body{};
	Reference<BasePacket*> retained = dataPacket(body.data(), 20);
	auto refs = retained->getReferenceCount();
	{
		retained->acquire();
		BaseMultiPacket singleton(retained.get());
		retained->acquire();
		BaseFragmentedPacket fragmented(retained.get());
	}
	EXPECT_EQ(refs, retained->getReferenceCount());

	retained->acquire();
	auto batch = new BaseMultiPacket(retained.get());
	retained->acquire();
	ASSERT_TRUE(batch->add(retained.get()));
	EXPECT_EQ(refs, retained->getReferenceCount());
	ASSERT_TRUE(batch->add(dataPacket(body.data(), 254)));
	Reference<BasePacket*> large = dataPacket(body.data(), 254);
	large->acquire();
	auto before = large->getReferenceCount();
	EXPECT_FALSE(batch->add(large.get()));
	EXPECT_EQ(before, large->getReferenceCount());
	large->release();
	delete batch;
}

template<typename Operation>
void measureAssembly(const char* label, int count, Operation operation) {
	std::array<double, 11> samples;
	for (int run = -1; run < static_cast<int>(samples.size()); ++run) {
		auto start = std::chrono::steady_clock::now();
		for (int i = 0; i < count; ++i)
			operation();
		auto elapsed = std::chrono::steady_clock::now() - start;
		if (run >= 0)
			samples[run] = std::chrono::duration<double, std::nano>(elapsed).count() / count;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Packet assembly %s median %.2f ns/op\n", label, samples[5]);
}

TEST(PacketAssembly, IncompleteHeadersDoNotConsumeOrChangeThePendingBatch) {
	std::array<char, 12> data{};
	auto first = dataPacket(data.data(), data.size());
	auto batch = new BaseMultiPacket(first);
	BasePacket invalid;
	invalid.insertShort(0x0900);
	EXPECT_FALSE(batch->add(&invalid));
	std::unique_ptr<BasePacket> original(batch->getPacket());
	EXPECT_EQ(first, original.get());

	auto shortFirst = new BasePacket();
	shortFirst->insertShort(0x0900);
	auto incomplete = new BaseMultiPacket(shortFirst);
	EXPECT_FALSE(incomplete->add(original.get()));
	std::unique_ptr<BasePacket> returned(incomplete->getPacket());
	EXPECT_EQ(shortFirst, returned.get());
}

TEST(PacketAssembly, SizeHintsAllowEmptyAndGrowingMessages) {
	std::array<char, 2048> body{};
	for (int i = 0; i < int(body.size()); ++i)
		body[i] = static_cast<char>(i * 7);
	for (int hint : {0, 1, 7, 32, 64, 496, 1024}) {
		BaseMessage packet(hint);
		packet.insertStream(body.data(), body.size());
		ASSERT_EQ(4 + int(body.size()), packet.size());
		EXPECT_EQ(packet.size(), packet.getOffset());
		EXPECT_EQ(0, std::memcmp(body.data(), packet.getBuffer() + 4, body.size()));
	}
}

TEST(PacketAssembly, ControlAndMovementPacketsPreserveFieldsThroughClose) {
	AcknowledgeMessage ack(0x1234);
	EXPECT_FALSE(ack.doSequencing());
	ack.close();
	ASSERT_EQ(7, ack.size());
	EXPECT_EQ(0x1500, ack.parseShort(0));
	EXPECT_EQ(0x1234, ack.parseNetShort(2));
	EXPECT_EQ(0, ack.parseByte(4));
	EXPECT_EQ(0, ack.parseShort(5));

	Reference<CreatureObject*> mover = new CreatureObject();
	mover->_setObjectID(0x0102030405060708ULL);
	mover->initializePosition(12.f, -15.f, 1.f);
	UpdateTransformMessage packet(mover.get());
	packet.close();
	ASSERT_EQ(33, packet.size());
	EXPECT_EQ(packet.size(), packet.getOffset());
	EXPECT_EQ(0x0900, packet.parseShort(0));
	EXPECT_EQ(0x1B24F808u, packet.parseInt(6));
	EXPECT_EQ(mover->getObjectID(), packet.parseLong(10));
	EXPECT_EQ(48, packet.parseSignedShort(18));
	EXPECT_EQ(-60, packet.parseSignedShort(20));
	EXPECT_EQ(4, packet.parseSignedShort(22));
	EXPECT_EQ(0, packet.parseByte(30));
	EXPECT_EQ(0, packet.parseShort(31));
}

TEST(PacketAssembly, DefaultSizedAndCopiedPacketsHaveIndependentTimeouts) {
	BasePacket packet;
	packet.insertInt(1234);
	BasePacket sized(64);
	BasePacket copied(&packet, 17);
	ASSERT_EQ(packet.size(), copied.size());
	EXPECT_EQ(17u, copied.getSequence());
	EXPECT_EQ(1234u, copied.parseInt(0));
	for (BasePacket* current : {&packet, &sized, &copied}) {
		auto creation = current->getTimestamp();
		current->setTimeout(2000);
		EXPECT_EQ(0, current->getTimestamp().compareTo(creation));
		auto deadline = current->getTimeout();
		current->setTimestamp();
		EXPECT_EQ(0, current->getTimeout().compareTo(deadline));
	}
}

TEST(ServerBenchmarks, DISABLED_PacketConstruction) {
	Reference<CreatureObject*> mover = new CreatureObject();
	mover->_setObjectID(1234);
	mover->initializePosition(12.f, -15.f, 1.f);
	measureAssembly("acknowledgment", 16000, [] {
		AcknowledgeMessage packet(1234);
		packet.close();
	});
	measureAssembly("movement", 16000, [&] {
		UpdateTransformMessage packet(mover.get());
		packet.close();
	});
	measureAssembly("eight movement updates", 2000, [&] {
		auto batch = new BaseMultiPacket(new UpdateTransformMessage(mover.get()));
		for (int i = 1; i < 8; ++i)
			batch->add(new UpdateTransformMessage(mover.get()));
		auto packet = batch->getPacket();
		packet->close();
		delete packet;
	});
}

TEST(ServerBenchmarks, DISABLED_PacketAssembly) {
	std::array<char, 32768> body{};
	for (int count : {1, 2, 8, 16}) {
		const auto label = std::to_string(count) + " x 24 B";
		measureAssembly(label.c_str(), 16000 / count, [&] {
			auto batch = new BaseMultiPacket(dataPacket(body.data(), 24));
			for (int i = 1; i < count; ++i)
				batch->add(dataPacket(body.data(), 24));
			auto packet = batch->getPacket();
			packet->close();
			delete packet;
		});
	}

	for (int bytes : {24, 128, 448}) {
		const auto label = std::to_string(bytes) + " B clone and close";
		std::unique_ptr<BasePacket> source(dataPacket(body.data(), bytes));
		measureAssembly(label.c_str(), 16000, [&] {
			auto packet = source->clone();
			packet->close();
			delete packet;
		});
	}

	for (int bytes : {486, 4096, 32768}) {
		const auto label = std::to_string(bytes) + " B fragmented";
		measureAssembly(label.c_str(), 4096000 / bytes, [&] {
			BaseFragmentedPacket source(dataPacket(body.data(), bytes));
			while (source.hasFragments()) {
				auto part = source.getFragment();
				part->close();
				delete part;
			}
		});
	}
}
} // namespace
