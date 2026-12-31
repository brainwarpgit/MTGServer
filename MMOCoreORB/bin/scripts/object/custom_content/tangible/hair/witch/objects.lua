-- Player copies of the dyeable clan hair and compatible Dathomir styles.
-- The NPC hair objects and the stock Human selection stay unchanged.
witchHairStyles = {}
for _, number in ipairs({
	43, 44, 45, 46, 47, 49, 50, 51, 52, 53, 54, 55, 56, 57,
	59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 75, 76
}) do
	local filename = "hair_witch_female_s" .. number .. ".iff"
	local shared = SharedTangibleObjectTemplate:new {
		clientTemplateFileName = "object/tangible/hair/witch/shared_" .. filename
	}
	ObjectTemplates:addClientTemplate(shared, shared.clientTemplateFileName)
	witchHairStyles[filename] = shared
end
