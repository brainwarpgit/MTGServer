/*
				Copyright <SWGEmu>
		See file COPYING for copying conditions. */

#include "gtest/gtest.h"
#include "tre3/TreeArchive.h"

#include <fstream>

#ifndef PLATFORM_WIN
namespace {
	constexpr char member[] = "appearance/test.sat";

	class TreeArchiveTest : public ::testing::Test {
	protected:
		std::string directory;
		std::string path;

		void SetUp() override {
			directory = ::testing::TempDir() + "tree-archive-XXXXXX";
			ASSERT_NE(nullptr, mkdtemp(&directory[0]));
			path = directory + "/patch.tre";
		}

		void TearDown() override {
			if (!path.empty()) {
				std::remove(path.c_str());
				std::remove((path + ".next").c_str());
				rmdir(directory.c_str());
			}
		}

		void writeArchive(const std::string& filename, const std::string& value, uint32 codec = 0) {
			const uint32 size = value.size();
			const uint32 header[] = {'TREE', '0005', 1, 36 + size, 0, 24, 0, sizeof(member), sizeof(member)};
			const uint32 record[] = {0, size, 36, codec, codec ? size : 0, 0};
			const char checksum[16] = {};
			std::ofstream file(filename, std::ios::binary);
			file.write(reinterpret_cast<const char*>(header), sizeof(header));
			file.write(value.data(), size);
			file.write(reinterpret_cast<const char*>(record), sizeof(record));
			file.write(member, sizeof(member));
			file.write(checksum, sizeof(checksum));
			ASSERT_TRUE(file.good());
		}

		void expectContent(const TreeArchive& archive, const std::string& expected) {
			int size = -1;
			std::unique_ptr<byte[]> data(archive.getBytes(member, size));
			ASSERT_NE(nullptr, data);
			ASSERT_EQ(expected.size(), size);
			EXPECT_EQ(0, memcmp(expected.data(), data.get(), size));
		}
	};
}

TEST_F(TreeArchiveTest, KeepsOriginalIndexAndPayloadTogetherAfterReplacement) {
	writeArchive(path, "old");
	TreeArchive original;
	original.unpackFile(path.c_str());

	writeArchive(path + ".next", "replacement");
	ASSERT_EQ(0, std::rename((path + ".next").c_str(), path.c_str()));

	TreeArchive updated;
	updated.unpackFile(path.c_str());
	expectContent(original, "old");
	expectContent(updated, "replacement");
}

TEST_F(TreeArchiveTest, RejectsShortReadsAfterIndexing) {
	writeArchive(path, "example");
	TreeArchive archive;
	archive.unpackFile(path.c_str());
	std::ofstream(path, std::ios::trunc).close();

	int size = -1;
	std::unique_ptr<byte[]> data(archive.getBytes(member, size));
	EXPECT_EQ(nullptr, data);
	EXPECT_EQ(0, size);
}

TEST_F(TreeArchiveTest, RejectsInvalidCompressedPayload) {
	writeArchive(path, "invalid", 2);
	TreeArchive archive;
	archive.unpackFile(path.c_str());

	int size = -1;
	std::unique_ptr<byte[]> data(archive.getBytes(member, size));
	EXPECT_EQ(nullptr, data);
	EXPECT_EQ(0, size);
}

TEST_F(TreeArchiveTest, EmptyRecordHidesOlderArchiveEntry) {
	writeArchive(path, "");
	writeArchive(path + ".next", "older");
	TreeArchive archive;
	archive.unpackFile(path.c_str());
	archive.unpackFile((path + ".next").c_str());

	int size = -1;
	std::unique_ptr<byte[]> data(archive.getBytes(member, size));
	EXPECT_EQ(nullptr, data);
	EXPECT_EQ(0, size);
}
#endif
