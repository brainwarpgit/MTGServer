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

addAppearance("abyssin", "female")
addAppearance("abyssin", "male")
addAppearance("arcona", "female")
addAppearance("arcona", "male")
addAppearance("battle_droid", "male")
addAppearance("cerean", "female")
addAppearance("cerean", "male")
addAppearance("chadra_fan", "female")
addAppearance("chadra_fan", "male")
addAppearance("chevin", "male")
addAppearance("cz_protocol_droid", "male")
addAppearance("dantari", "female")
addAppearance("dantari", "male")
addAppearance("dark_trooper_2", "male")
addAppearance("dark_trooper_3", "male")
addAppearance("devaronian", "female")
addAppearance("devaronian", "male")
addAppearance("drall", "female")
addAppearance("drall", "male")
addAppearance("droid_21b", "male")
addAppearance("droid_8t88", "male")
addAppearance("dug", "male")
addAppearance("dulok", "female")
addAppearance("dulok", "male")
addAppearance("duros", "female")
addAppearance("duros", "male")
addAppearance("ev_9d9", "male")
addAppearance("ewok", "female")
addAppearance("ewok", "male")
addAppearance("feeorin", "female")
addAppearance("feeorin", "male")
addAppearance("firrerreo", "female")
addAppearance("firrerreo", "male")
addAppearance("gamorrean", "female")
addAppearance("gamorrean", "male")
addAppearance("geonosian", "male")
addAppearance("gotal", "female")
addAppearance("gotal", "male")
addAppearance("gran", "female")
addAppearance("gran", "male")
addAppearance("gungan", "female")
addAppearance("gungan", "male")
addAppearance("hk47", "male")
addAppearance("hk77", "male")
addAppearance("ig106", "male")
addAppearance("ig88", "male")
addAppearance("iktotchi", "female")
addAppearance("iktotchi", "male")
addAppearance("ishi_tib", "female")
addAppearance("ishi_tib", "male")
addAppearance("jawa", "male")
addAppearance("jenet", "female")
addAppearance("jenet", "male")
addAppearance("jinda", "female")
addAppearance("jinda", "male")
addAppearance("kel_dor", "female")
addAppearance("kel_dor", "male")
addAppearance("kitonak", "male")
addAppearance("klatooinian", "female")
addAppearance("klatooinian", "male")
addAppearance("kowakian_monkey_lizard", "male")
addAppearance("kubaz", "female")
addAppearance("kubaz", "male")
addAppearance("le_repair", "male")
addAppearance("lom_droid", "male")
addAppearance("marauder", "female")
addAppearance("marauder", "male")
addAppearance("mustafarian", "male")
addAppearance("nautolan", "female")
addAppearance("nautolan", "male")
addAppearance("neimoidian", "female")
addAppearance("neimoidian", "male")
addAppearance("nightsister", "female")
addAppearance("nikto", "female")
addAppearance("nikto", "male")
addAppearance("nk3", "male")
addAppearance("ortolan", "male")
addAppearance("palliduvan", "female")
addAppearance("palowick", "female")
addAppearance("pit_droid", "male")
addAppearance("protocol_droid", "male")
addAppearance("quarren", "female")
addAppearance("quarren", "male")
addAppearance("ra7", "male")
addAppearance("selonian", "female")
addAppearance("selonian", "male")
addAppearance("smc", "female")
addAppearance("smelting_droid_8d8", "male")
addAppearance("super_battle_droid", "male")
addAppearance("talz", "female")
addAppearance("talz", "male")
addAppearance("togorian", "male")
addAppearance("togruta", "female")
addAppearance("togruta", "male")
addAppearance("toydarian", "male")
addAppearance("tulgah", "female")
addAppearance("tusken_raider", "male")
addAppearance("ugnaught", "male")
addAppearance("undead", "female")
addAppearance("undead", "male")
addAppearance("weequay", "female")
addAppearance("weequay", "male")
addAppearance("whiphid", "female")
addAppearance("whiphid", "male")
addAppearance("yoda_species", "male")

-- Experimental additions. Keep single-model choices locked in the client menu.
addAppearance("ankura", "male")
addAppearance("asn_121", "male")
addAppearance("astromech_r2", "male")
addAppearance("astromech_r3", "male")
addAppearance("astromech_r4", "male")
addAppearance("astromech_r5", "male")
addAppearance("blastromech", "male")
addAppearance("cle_004", "male")
addAppearance("cll8", "male")
addAppearance("cww8", "male")
addAppearance("cww8a", "male")
addAppearance("droideka", "male")
addAppearance("dwarf_spider_droid", "male")
addAppearance("dz70", "male")
addAppearance("eg6", "male")
addAppearance("gorax", "male")
addAppearance("graul", "male")
addAppearance("gurk", "male")
addAppearance("hanadak", "male")
addAppearance("ins_444", "male")
addAppearance("ito", "male")
addAppearance("lin_demolition", "male")
addAppearance("mamien", "male")
addAppearance("mark_iv_droid", "male")
addAppearance("maul_probe_droid", "male")
addAppearance("minstyngar", "male")
addAppearance("mouse_droid", "male")
addAppearance("mustafarian_a", "male")
addAppearance("probe_droid", "male")
addAppearance("purbole", "male")
addAppearance("rancor", "male")
addAppearance("robo_bartender", "male")
addAppearance("shaupaut", "male")
addAppearance("skreeg", "male")
addAppearance("spider_droid", "male")
addAppearance("squill", "male")
addAppearance("training_remote", "male")
addAppearance("union_sentry_droid", "male")
addAppearance("veermok", "male")
addAppearance("wampa", "male")
addAppearance("wed_treadwell", "male")
addAppearance("woolamander", "male")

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
