/*
				Copyright <SWGEmu>
		See file COPYING for copying conditions. */

#include "gtest/gtest.h"
#include "server/zone/objects/scene/variables/CustomizationVariables.h"

namespace {
	constexpr uint8 torsoId = 0x2B; // /shared_owner/blend_flat_chest
}

TEST(CustomizationVariablesTest, EscapesBothBytesOfNegativeOne) {
	CustomizationVariables variables;
	variables.setVariable(torsoId, -1);

	String encoded;
	variables.getData(encoded);
	ASSERT_EQ(String("\x01\x01\xAB\xFF\x02\xFF\x02\xFF\x03"), encoded);
}

TEST(CustomizationVariablesTest, RoundTripsTorsoRangeWithAdjacentColors) {
	constexpr uint8 primaryColor = 1;
	constexpr uint8 secondaryColor = 2;
	CustomizationVariables variables;
	variables.setVariable(primaryColor, 0);
	variables.setVariable(torsoId, 0);
	variables.setVariable(secondaryColor, 255);

	for (int value = -155; value <= 155; ++value) {
		variables.setVariable(torsoId, value);

		String encoded;
		variables.getData(encoded);
		CustomizationVariables decoded;
		decoded.parseFromClientString(encoded);

		ASSERT_EQ(3, decoded.getSize()) << value;
		EXPECT_EQ(0, decoded.getVariable(primaryColor));
		EXPECT_EQ(value, decoded.getVariable(torsoId));
		EXPECT_EQ(255, decoded.getVariable(secondaryColor));
	}
}
