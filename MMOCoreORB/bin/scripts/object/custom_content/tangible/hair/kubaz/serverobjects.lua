for gender, shared in pairs(kubazGoggles) do
	ObjectTemplates:addTemplate(shared:new {
		playerRaces = { "object/creature/player/kubaz_" .. gender .. ".iff" }
	}, "object/tangible/hair/kubaz/hair_kubaz_" .. gender .. "_s01.iff")
end
