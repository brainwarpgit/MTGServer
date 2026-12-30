/*
				Copyright <SWGEmu>
		See file COPYING for copying conditions. */

#include "gtest/gtest.h"
#include "templates/manager/IffValidation.h"

TEST(IffValidationTest, AcceptsUnpaddedChunksAndEmptyForms) {
	const std::uint8_t data[] = {
		'F','O','R','M', 0,0,0,13, 'T','E','S','T',
		'D','A','T','A', 0,0,0,1, 42,
		'F','O','R','M', 0,0,0,4, '0','0','0','0'
	};
	EXPECT_TRUE(IffValidation::validChunks(data, sizeof(data)));
	EXPECT_FALSE(IffValidation::validChunks(data, sizeof(data) - 1));
}

TEST(IffValidationTest, RejectsOversizeChunkAfterValidHeader) {
	// The failed appearance read advertised a 0xfe7f0000-byte second chunk.
	const std::uint8_t data[] = {
		'D','A','T','A', 0,0,0,0,
		'D','A','T','A', 0xfe,0x7f,0,0
	};
	EXPECT_FALSE(IffValidation::validChunks(data, sizeof(data)));
}

TEST(IffValidationTest, ChildCannotReadBeyondItsParent) {
	const std::uint8_t data[] = {
		'F','O','R','M', 0,0,0,12, 'T','E','S','T',
		'D','A','T','A', 0,0,0,8,
		'D','A','T','A', 0,0,0,0
	};
	EXPECT_FALSE(IffValidation::validChunks(data, sizeof(data)));
}
