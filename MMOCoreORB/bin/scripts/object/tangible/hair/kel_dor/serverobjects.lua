-- The creation style picker equips a breathing mask in the hair slot.
local masks = {
	object_tangible_hair_kel_dor_shared_kel_dor_mask_s01,
	object_tangible_hair_kel_dor_shared_kel_dor_mask_s02,
	object_tangible_hair_kel_dor_shared_kel_dor_mask_s03
}

for index, shared in ipairs(masks) do
	local name = string.format("object/tangible/hair/kel_dor/hair_kel_dor_male_s%02d.iff", index)
	ObjectTemplates:addTemplate(shared:new {
		playerRaces = { "object/creature/player/kel_dor_male.iff" }
	}, name)
end
