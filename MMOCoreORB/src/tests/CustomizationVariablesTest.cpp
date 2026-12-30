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

TEST(CustomizationVariablesTest, MigratesPrivateSkinWithoutStaleSerializedKeys) {
	constexpr uint8 privateSkin = 42, sharedSkin = 20, hair = 1;
	for (int color : {0, 17, 255}) {
		CustomizationVariables variables;
		variables.setVariable(privateSkin, color);
		variables.setVariable(hair, 4);
		variables.migrateVariable(privateSkin, sharedSkin);
		variables.migrateVariable(privateSkin, sharedSkin);

		String encoded;
		variables.getData(encoded);
		CustomizationVariables decoded;
		decoded.parseFromClientString(encoded);
		ASSERT_EQ(2, decoded.getSize());
		EXPECT_FALSE(decoded.contains(privateSkin));
		ASSERT_TRUE(decoded.contains(sharedSkin));
		EXPECT_EQ(color, decoded.getVariable(sharedSkin));
		EXPECT_EQ(4, decoded.getVariable(hair));
	}
}

TEST(CustomizationVariablesTest, PreservesExistingSharedSkinDuringMigration) {
	constexpr uint8 privateSkin = 42, sharedSkin = 20;
	CustomizationVariables variables;
	variables.setVariable(sharedSkin, 8);
	variables.setVariable(privateSkin, 11);
	variables.migrateVariable(privateSkin, sharedSkin);
	ASSERT_EQ(1, variables.getSize());
	EXPECT_EQ(8, variables.getVariable(sharedSkin));
	EXPECT_FALSE(variables.contains(privateSkin));
}

TEST(CustomizationVariablesTest, RemovesRetiredFrecklesAndKeepsOtherFaceControls) {
	constexpr uint8 age = 36, freckles = 37, ponytailColor = 50;
	CustomizationVariables variables;
	variables.setVariable(age, 3);
	variables.setVariable(freckles, 4);
	variables.setVariable(ponytailColor, 15);
	variables.removeVariable(freckles);
	variables.removeVariable(freckles);

	String encoded;
	variables.getData(encoded);
	CustomizationVariables decoded;
	decoded.parseFromClientString(encoded);
	ASSERT_EQ(2, decoded.getSize());
	EXPECT_FALSE(decoded.contains(freckles));
	EXPECT_EQ(3, decoded.getVariable(age));
	EXPECT_EQ(15, decoded.getVariable(ponytailColor));
}
