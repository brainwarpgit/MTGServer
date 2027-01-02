#include "gtest/gtest.h"
#include "engine/service/proto/BaseClient.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>

namespace {
// Exercise the queues without sending datagrams or running a client tick.
class PacketQueueClient : public BaseClient {
public:
	using BaseClient::close;
	using BaseClient::flushSendBuffer;
	using BaseClient::getNextSequencedPacket;
	using BaseClient::getNextUnreliablePacket;
	using BaseClient::sendBuffer;
	using BaseClient::sequenceBuffer;
#ifndef LOCKFREE_BCLIENT_BUFFERS
	using BaseClient::sendUnreliableBuffer;
#endif

	void sent(uint32 seq) {
		auto packet = new BasePacket();
		packet->insertInt(0);
		packet->setSequence(seq);
		packet->acquire();
		sequenceBuffer.push_back(packet);
		serverSequence = seq + 1;
	}
};

TEST(PacketQueue, IndependentSendQueuesPreserveOrder) {
	Reference<PacketQueueClient*> client = new PacketQueueClient();
	BasePacket a, b;
	client->sendBuffer.push_back(&a);
	client->sendBuffer.push_back(&b);
#ifndef LOCKFREE_BCLIENT_BUFFERS
	client->sendUnreliableBuffer.push_back(&b);
	client->sendUnreliableBuffer.push_back(&a);
	EXPECT_EQ(&b, client->getNextUnreliablePacket());
	EXPECT_EQ(&a, client->getNextUnreliablePacket());
#endif
	EXPECT_EQ(nullptr, client->getNextUnreliablePacket());
	EXPECT_EQ(&a, client->getNextSequencedPacket());
	EXPECT_EQ(&b, client->getNextSequencedPacket());
	EXPECT_EQ(nullptr, client->getNextSequencedPacket());
}

TEST(PacketQueue, CumulativeAckKeepsUnacknowledgedSuffixAcrossWrap) {
	Reference<PacketQueueClient*> client = new PacketQueueClient();
	client->initialize();
	// DatagramServiceClient draws a value in [0, 100]. Drop every resend before socket I/O.
	client->setPacketLoss(101);
	for (uint32 seq = 65534; seq <= 65538; ++seq)
		client->sent(seq);
	client->acknowledgeServerPackets(65534);
	client->acknowledgeServerPackets(0);
	client->acknowledgeServerPackets(65535); // late pre-wrap ACK
	EXPECT_EQ(2u, client->sequenceBuffer.size());
	if (client->sequenceBuffer.size() == 2)
		EXPECT_EQ(65537u, client->sequenceBuffer.front()->getSequence());
	client->resendPackets();
	EXPECT_EQ(2, client->getResentPacketCount());
	client->acknowledgeServerPackets(2);
	EXPECT_EQ(0u, client->sequenceBuffer.size());
	client->close();
}

TEST(PacketQueue, CloseReleasesQueuedReferences) {
	Reference<PacketQueueClient*> client = new PacketQueueClient();
	client->initialize();
	Reference<BasePacket*> packet = new BasePacket();
	const auto baseline = packet->getReferenceCount();
	packet->acquire();
	client->sendBuffer.push_back(packet.get());
	packet->acquire();
	client->sequenceBuffer.push_back(packet.get());
#ifndef LOCKFREE_BCLIENT_BUFFERS
	client->sendUnreliableBuffer.push_back(new BasePacket());
#endif
	client->close();
	EXPECT_EQ(baseline, packet->getReferenceCount());
	EXPECT_EQ(0u, client->sendBuffer.size());
	EXPECT_EQ(0u, client->sequenceBuffer.size());
	EXPECT_EQ(nullptr, client->getNextUnreliablePacket());
}

template<typename F>
void measureQueue(const char* label, int depth, int iterations, F operation) {
	for (int i = 0; i < 1000; ++i)
		operation();

	std::array<double, 11> samples;
	for (auto& sample : samples) {
		auto start = std::chrono::steady_clock::now();
		for (int i = 0; i < iterations; ++i)
			operation();
		sample = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - start).count() / iterations;
	}
	std::sort(samples.begin(), samples.end());
	std::printf("BaseClient %s (%d queued) median %.2f ns/op\n", label, depth, samples[5]);
}

TEST(ServerBenchmarks, DISABLED_PacketQueue) {
	Reference<PacketQueueClient*> client = new PacketQueueClient();
	BasePacket token;
	for (int depth : {1, 8, 32, 128, 512, 1000}) {
		for (int i = 0; i < depth; ++i)
			client->sendBuffer.push_back(&token);
		measureQueue("reliable", depth, 100000, [&] {
			auto packet = client->getNextSequencedPacket();
			client->sendBuffer.push_back(packet);
		});
		for (int i = 0; i < depth; ++i)
			ASSERT_EQ(&token, client->getNextSequencedPacket());
		ASSERT_EQ(nullptr, client->getNextSequencedPacket());
#ifndef LOCKFREE_BCLIENT_BUFFERS
		for (int i = 0; i < depth; ++i)
			client->sendUnreliableBuffer.push_back(&token);
		measureQueue("unreliable", depth, 100000, [&] {
			auto packet = client->getNextUnreliablePacket();
			client->sendUnreliableBuffer.push_back(packet);
		});
		for (int i = 0; i < depth; ++i)
			ASSERT_EQ(&token, client->getNextUnreliablePacket());
		ASSERT_EQ(nullptr, client->getNextUnreliablePacket());
#endif
	}

	std::array<Reference<BasePacket*>, 50> sent;
	for (size_t i = 0; i < sent.size(); ++i) {
		sent[i] = new BasePacket();
		sent[i]->insertInt(0);
		sent[i]->setSequence(i);
	}
	const auto references = sent.front()->getReferenceCount();
	measureQueue("cumulative ACK window", sent.size(), 10000, [&] {
		for (auto& packet : sent) {
			packet->acquire();
			client->sequenceBuffer.push_back(packet.get());
		}
		client->flushSendBuffer(sent.size() - 1);
	});
	EXPECT_TRUE(client->sequenceBuffer.empty());
	for (auto& packet : sent)
		EXPECT_EQ(references, packet->getReferenceCount());
}
} // namespace
