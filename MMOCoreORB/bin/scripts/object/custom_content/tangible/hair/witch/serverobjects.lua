for filename, shared in pairs(witchHairStyles) do
	ObjectTemplates:addTemplate(shared:new {
		playerRaces = {
			"object/creature/player/chiss_female.iff",
			"object/creature/player/nightsister_female.iff",
			"object/creature/player/smc_female.iff"
		}
	}, "object/tangible/hair/witch/" .. filename)
end
