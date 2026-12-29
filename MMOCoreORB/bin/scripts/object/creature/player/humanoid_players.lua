-- Keep the client, server and equipment registrations in sync. Only list
-- genders with a distinct player appearance in the TRE.
local playerPath = "object/creature/player/"
local players = {}

local function addAppearance(species, gender)
	local filename = species .. "_" .. gender .. ".iff"
	local shared = SharedCreatureObjectTemplate:new {
		clientTemplateFileName = playerPath .. "shared_" .. filename
	}
	ObjectTemplates:addClientTemplate(shared, shared.clientTemplateFileName)
	table.insert(players, {
		species = species,
		gender = gender,
		serverFile = playerPath .. filename,
		shared = shared
	})
end

addAppearance("abyssin", "male")
addAppearance("arcona", "male")
addAppearance("cerean", "male")
addAppearance("dantari", "female")
addAppearance("dantari", "male")
addAppearance("duros", "male")
addAppearance("feeorin", "male")
addAppearance("gamorrean", "male")
addAppearance("gungan", "male")
addAppearance("iktotchi", "male")
addAppearance("jenet", "male")
addAppearance("kel_dor", "male")
addAppearance("kitonak", "male")
addAppearance("klatooinian", "male")
addAppearance("kubaz", "male")
addAppearance("marauder", "female")
addAppearance("marauder", "male")
addAppearance("mustafarian", "male")
addAppearance("neimoidian", "male")
addAppearance("tusken_raider", "male")

-- Extend general humanoid gear while retaining gender and species restrictions
-- on specialized items, such as Twi'lek hats and Human/Zabrak helmets.
function ObjectTemplates:includeHumanoidPlayers(races)
	local allowed = {}
	for _, race in ipairs(races) do
		allowed[race] = true
	end

	local humanoid = {
		male = allowed[playerPath .. "human_male.iff"] and allowed[playerPath .. "bothan_male.iff"],
		female = allowed[playerPath .. "human_female.iff"] and allowed[playerPath .. "bothan_female.iff"]
	}
	for _, player in ipairs(players) do
		if humanoid[player.gender] and not allowed[player.serverFile] then
			table.insert(races, player.serverFile)
		end
	end
end

function ObjectTemplates:addHumanoidPlayerTemplates()
	for _, player in ipairs(players) do
		local template = player.shared:new {
			baseHAM = { 100, 100, 100, 100, 100, 100, 100, 100, 100 },
			gameObjectType = 1033,
			groundZoneComponent = "PlayerZoneComponent",
			spaceZoneComponent = "PlayerSpaceZoneComponent",
			objectMenuComponent = "PlayerObjectMenuComponent",
			containerComponent = "PlayerContainerComponent",
			pvpStatusBitmask = PLAYER,
			templateType = PLAYERCREATURE,
			speciesName = player.species,
			childObjects = {
				{templateFile = "object/tangible/inventory/character_inventory.iff", x = 0, z = 0, y = 0, ox = 0, oy = 0, oz = 0, ow = 0, cellid = -1, containmentType = 4},
				{templateFile = "object/tangible/datapad/character_datapad.iff", x = 0, z = 0, y = 0, ox = 0, oy = 0, oz = 0, ow = 0, cellid = -1, containmentType = 4},
				{templateFile = "object/player/player.iff", x = 0, z = 0, y = 0, ox = 0, oy = 0, oz = 0, ow = 0, cellid = -1, containmentType = 4},
				{templateFile = "object/tangible/bank/character_bank.iff", x = 0, z = 0, y = 0, ox = 0, oy = 0, oz = 0, ow = 0, cellid = -1, containmentType = 4},
				{templateFile = "object/tangible/mission_bag/mission_bag.iff", x = 0, z = 0, y = 0, ox = 0, oy = 0, oz = 0, ow = 0, cellid = -1, containmentType = 4},
				{templateFile = "object/weapon/melee/unarmed/unarmed_default_player.iff", x = 0, z = 0, y = 0, ox = 0, oy = 0, oz = 0, ow = 0, cellid = -1, containmentType = 4}
			},
			defaultLanguage = 1,
			startingItems = {},
			startingSkills = { "species_" .. player.species, "social_language_basic_comprehend", "social_language_basic_speak" }
		}
		self:addTemplate(template, player.serverFile)
	end
end
