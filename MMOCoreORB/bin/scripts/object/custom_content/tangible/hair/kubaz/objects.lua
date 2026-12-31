-- Kubaz goggles use the optional hair slot in creation and Image Designer.
kubazGoggles = {}
for _, gender in ipairs({ "male", "female" }) do
	local shared = SharedTangibleObjectTemplate:new {
		clientTemplateFileName = "object/tangible/hair/kubaz/shared_hair_kubaz_" .. gender .. "_s01.iff"
	}
	ObjectTemplates:addClientTemplate(shared, shared.clientTemplateFileName)
	kubazGoggles[gender] = shared
end
