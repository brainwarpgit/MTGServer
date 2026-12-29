-- The creation style picker equips a breathing mask in the hair slot.
local folder = "object/tangible/hair/kel_dor/"
for index = 1, 3 do
	local name = string.format("hair_kel_dor_male_s%02d.iff", index)
	local shared = SharedTangibleObjectTemplate:new {
		clientTemplateFileName = folder .. "shared_" .. name
	}
	ObjectTemplates:addClientTemplate(shared, shared.clientTemplateFileName)
	ObjectTemplates:addTemplate(shared:new {
		playerRaces = { "object/creature/player/kel_dor_male.iff" }
	}, folder .. name)
end
