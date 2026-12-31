-- The creation style picker equips a breathing mask in the hair slot.
for gender, masks in pairs(kelDorMaskStyles) do
	for index, shared in ipairs(masks) do
		local name = string.format("object/tangible/hair/kel_dor/hair_kel_dor_%s_s%02d.iff", gender, index)
		ObjectTemplates:addTemplate(shared:new {
			playerRaces = { "object/creature/player/kel_dor_" .. gender .. ".iff" }
		}, name)
	end
end
