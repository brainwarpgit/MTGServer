-- Old saves can still have one of these items equipped. They are invisible
-- and absent from both style lists. The ponytail now belongs to the body.
local folder = "object/tangible/hair/cerean/"
local styles = { 1, 4, 6, 12, 31, 38, 15, 14, 3, 16, 30, 18 }
for _, style in ipairs(styles) do
	local name = string.format("hair_cerean_female_s%02d.iff", style)
	local shared = SharedTangibleObjectTemplate:new {
		clientTemplateFileName = folder .. "shared_" .. name
	}
	ObjectTemplates:addClientTemplate(shared, shared.clientTemplateFileName)
	ObjectTemplates:addTemplate(shared:new {
		playerRaces = { "object/creature/player/cerean_female.iff" }
	}, folder .. name)
end
