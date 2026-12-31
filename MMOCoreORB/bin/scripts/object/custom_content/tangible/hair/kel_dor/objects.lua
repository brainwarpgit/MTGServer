local function registerMasks(gender)
	local masks = {}
	for index = 1, 3 do
		local shared = SharedTangibleObjectTemplate:new {
			clientTemplateFileName = string.format("object/tangible/hair/kel_dor/shared_hair_kel_dor_%s_s%02d.iff", gender, index)
		}
		ObjectTemplates:addClientTemplate(shared, shared.clientTemplateFileName)
		masks[index] = shared
	end
	return masks
end

kelDorMaskStyles = {
	male = registerMasks("male"),
	female = registerMasks("female")
}

-- The original mask objects share the male creation templates.
object_tangible_hair_kel_dor_shared_kel_dor_mask_s01 = kelDorMaskStyles.male[1]
object_tangible_hair_kel_dor_shared_kel_dor_mask_s02 = kelDorMaskStyles.male[2]
object_tangible_hair_kel_dor_shared_kel_dor_mask_s03 = kelDorMaskStyles.male[3]
