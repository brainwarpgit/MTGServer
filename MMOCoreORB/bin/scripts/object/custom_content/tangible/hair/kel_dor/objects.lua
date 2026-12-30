-- Both the original mask objects and the creation styles use the same three client templates.
local function registerMask(index)
	local shared = SharedTangibleObjectTemplate:new {
		clientTemplateFileName = string.format("object/tangible/hair/kel_dor/shared_hair_kel_dor_male_s%02d.iff", index)
	}
	ObjectTemplates:addClientTemplate(shared, shared.clientTemplateFileName)
	return shared
end

object_tangible_hair_kel_dor_shared_kel_dor_mask_s01 = registerMask(1)
object_tangible_hair_kel_dor_shared_kel_dor_mask_s02 = registerMask(2)
object_tangible_hair_kel_dor_shared_kel_dor_mask_s03 = registerMask(3)
