# MTG patch 025

Patch 025 loads above patch 024. Keep both installed. Edit the files in `mtg_patch_025/` directly. To override a resource, start with its latest version in `mtg_patch_024/` or the earlier archives and save the changed copy in `mtg_patch_025/`. Each path under this directory is a game resource path. Keep tools and notes outside the patch folder. Existing base TREs stay in place.

## Rebuild

From `MMOCoreORB`, run the following command with Python 3.9 or newer.

```sh
python3 treupdate/build.py
python3 treupdate/sync_species_features.py --check
python3 treupdate/verify_creation.py
python3 treupdate/verify_emotes.py
```

The builder packs only `mtg_patch_025/` into `/home/swgemu/workspace/tre/mtg_patch_025.tre`. The verification and sync tools read 025 first, then 024. It skips hidden paths, lowercases resource names, and checks for duplicate names. An empty file in a TRE can mark a resource as deleted.

After changing the creation roster, run `python3 treupdate/sync_species.py` before packaging. It updates the menu from `creationSpecies` in `bin/scripts/managers/player_creation_manager.lua`, in list order. The first installation of the server check requires a Core3 rebuild. Later list changes take effect after a server restart and a client patch update.

The verifier compares the archive with the source folder. It checks gender locks, starting skills, attributes, loadouts, height controls, hairstyle availability and Image Designer skill requirements. It also checks the player templates from both patches against the server registrations, appearance references and CRC entries.

Both server configurations load this archive first. The builder writes a complete archive and replaces the old file by rename. Core3 keeps reading the file it indexed at startup until the server restarts. Avoid overwriting that file in place. For testing, use the same patch on the restarted server and client.

## Client installation

Copy `mtg_patch_025.tre` alongside `mtg_patch_024.tre`. In the client's `[SharedFile]` section, give 025 an unused priority above 024 within `maxSearchPriority`. For example, if 024 uses priority 24 and 25 is free, add `searchTree_00_25=mtg_patch_025.tre`. Keep one entry for each archive. Check for loose UI overrides, then restart the client.

## Character creation

The client reads both appearance fields in `ui/ui_avatardata.inc` before the selection script runs. For a single model, point both fields at that template and set the icon for the disabled button.

| Available models | `canChangeGender` | `fixedGenderStyle` |
| --- | --- | --- |
| Both | `true` | Omit |
| Male only | `false` | `/Styles.buttons.genderMale.rs_default` |
| Female only | `false` | `/Styles.buttons.genderFemale.rs_default` |

The species list in `ui/ui_avatar_creation.inc` keeps the original button visible. It sets `Enabled` and `GetsInput` together and uses `RStyleDisabled` for the fixed icon. The normal button style retains the player's choice for species with both options.

To check the menu, switch genders on Togruta and Weequay, then select Nightsister. Clicking the fixed female icon or pressing Space should leave it unchanged. Return to Togruta and check that the toggle works again.

### Character preview

Use the **Zoom** slider below **Random**, **Hide clothing** and **Randomize All**. Drag left to zoom out and right to zoom in. The center position gives a standard distance for the current view. Selecting a tab recenters the slider and restores the game's automatic framing. Drag the character to rotate it. Scrolling over the character or the Zoom slider leaves the camera in place.

Select **Hide clothing** between **Random** and **Randomize All** to inspect markings in standard underclothes with bare feet. Toggling clothing keeps the current tab and zoom. The checkbox stays set as you move between tabs. Clear it or leave customization to restore the starter outfit, including shoes. Wookiees and Talz have no starter garments to hide. This control applies only to character creation. Image Designer continues to show the recipient's usual in-game appearance.

The game normally fits the camera to the animated skeleton. During manual zoom, `previewCamera` turns off automatic fitting and sets a distance in world units. Each position uses the viewport aspect ratio, the current tab's saved fit multiplier and a fixed framing for the body, head or wider detail views. The center distance can differ slightly from the automatic fit. Passing through the center keeps the camera in manual mode. The tab button restores the original fit multiplier before the client frames the next view.

Keep `MinimumScrollExtent` taller than each widget and `ScrollSizeLine` at zero on both the viewer and the slider. This lets the base widget consume wheel events without moving either control.

The dressed preview uses level 0 and **Hide clothing** selects level 1. Both slots point to the same full-detail head, body, hair and accessories. The preview shirt, pants, dress and shoes have meshes only at level 0. This leaves the feet visible when the underclothes appear. The hidden `previewOutfit` button adjusts the camera detail bias as the framing changes. The creation pedestal sets `gameObjectType` to `GOT_jewelry` (`0x00200000`) so the client limits the viewer to levels 0 and 1. Its appearance and the player's actual equipment are unchanged.

For each playable mesh group, keep the original full mesh in both of the first two `NAME` entries. The remaining two entries keep the original distant meshes. The skeletons must also contain identical `SKTM` records in the first two slots, including face rigs that originally had only one level. Otherwise the client drops facial joints when the shirt disappears. Keep the canonical skeleton paths so that hair and equipped gear share the player's skeleton. Run `python3 treupdate/verify_emotes.py` after packaging to check all selectable appearances, hairstyles and joint names.

The client shares these mesh groups and skeletons with the game world. Characters using those resources can cost more to render at medium distance. The two farthest levels are unchanged. The separate preview wearable templates apply only to the creation loadout.

All three hidden levels use `shader/skin_body.sht` for exposed skin drawn by the preview garments. Levels 2 and 3 remain as fallbacks. The Ithorian preview uses the full 256×256 fabric textures even on sections without tangents. Each `pc_preview_` copy retains the original geometry, tangent indices and occlusion. Leave the normal wearable meshes and their distance settings alone.

Only the default creation loadout references the preview templates. For example, the client reads `object/tangible/wearables/shared_shirt/shirt_s04.iff`. Core3's `PlayerCreationManager::loadDefaultCharacterItems` removes the first `shared_` in the path and still equips `object/tangible/wearables/shirt/shirt_s04.iff`. Keep the preview aliases separate from the normal wearable templates. The verifier checks the server names and preview layers together.

For a client check, slowly drag the slider from end to end and back on Body and Face. Check that the camera moves in one direction through the center and holds its distance when the character moves. Repeat with clothing hidden, including Ithorian Trunk and Togruta Grooming. Toggle clothing in a close-up and check that the eyes, mouth, face shape, hairstyle and camera stay the same. In Body, check that both feet are visible with clothing hidden and the shoes return when you clear the checkbox. Check the skin and markings on both Abyssin models, especially the hands, at both ends of the slider. Switch tabs, check that the checkbox stays set and try scrolling over the slider and character. Advance to profession selection and check the starter outfit.

### Roster and customization

The menu offers **43 species and 83 models**. Forty species have both models. Nightsister, Palliduvan and Singing Mountain Clan Witch remain female only. Core3 checks the requested player template when creating a character. The other 84 species, including every droid, keep their templates, racial data and loadouts for existing characters.

The [roster and creation controls](creation_roster.md) lists the enabled choices and documents the full catalog. To restore a species, add its internal name to `creationSpecies` and sync the menu. The sync tool retains existing rows and uses the standard player camera and gender locks for returning species.

The server registers 147 player templates for 113 choices in `bin/scripts/object/creature/player/humanoid_players.lua`. Each template's `speciesName` links the player to skills and attributes even when the numeric species ID is shared. Four earlier MTG additions have their own Lua files. All 117 non-stock choices have the eight starter weapon certifications. The stock species retain their existing skills and bonuses.

The hair table keys each style by both the player template and the hair template. Human, Chiss, Dantari, Undead, female Devaronian, Nightsister and Singing Mountain Clan characters share some styles. Sullustans keep their original head shape at the neutral settings and have no hairstyle selector. Their hairstyle loadout records contain only `NAME`, with no hair skill or baldness rows. Kel Dor use the style picker for three breathing masks with a fallback mask during preview. Kubaz use the same picker for optional goggles.

Models that offer both hairstyles and a bald option need a starting hairstyle in `creation/default_pc_hairstyles.iff`. Put a creation-enabled style in `DEFA` between `NAME` and `ITMS`. Starting bald can leave an empty hair object in the preview when the client randomizes the character on **Next**. Undead, Dantari and female Devaronian models start with their respective `s01` styles and still allow baldness.

### Species features

The [species guide](species_features.md) contains the full creation descriptions, nine attribute offsets, skill modifiers, research sources and two in-game checks for the 33 custom species. Edit [species_features.ini](species_features.ini) and run `python3 treupdate/sync_species_features.py` before packaging to change a profile. The same command regenerates the guide. Its research notes come from the `basis` field and stay outside the game.

Each profile supplies 900 attribute points and 25 skill modifier points. The sync tool updates the English creation description and its attribute list, the species skill name and help text, the skill modifiers, the racial offsets and the migration limits. The client lists the modifiers under the skill name. The tool leaves starter certifications and unrelated records intact. The read-only `--check` option checks for stale files, validates modifier names and tests each model against the starting professions in the configured TREs.

Use the updated client patch and a server built with the female-only migration lookup fix. New characters get the species skill and attributes during creation. Existing characters retain their saved attributes and may lack newly added skill modifiers. No saved characters are converted by this patch.

### Original species

Character creation and Image Designer share 328 added controls across the original 20 models. Each has **Eye Spacing**, **Eye Height** and **Mouth Height**. The [roster](creation_roster.md) lists the other sliders, swatches and creation styles. The table counts added controls by model. Where counts differ, the male count comes first.

| Species | Added per model | Shape examples | Accent and color panel |
| --- | ---: | --- | --- |
| Bothan | 18 | Ear spread and sweep, muzzle tilt | Muzzle stripes under Markings |
| Human | 15 | Cheekbone height, face length | Eye liner under Markings |
| Ithorian | 16 / 17 | Crown height, hump width, trunk arch | Trunk bands under Trunk |
| Mon Calamari | 18 / 19 | Dome height and length, gullet width | Dome accents under Grooming |
| Rodian | 18 | Sensor spread and angle, ear sweep | Ear markings under Markings |
| Sullustan | 13 | Nose height, jowl spread | Ear markings under Face |
| Trandoshan | 18 / 19 | Brow ridge, jaw projection, snout tilt | Scale accents under Markings |
| Twi'lek | 14 | Brow height, cheekbone height | Lekku bands under Markings for males and Grooming for females |
| Wookiee | 18 / 19 | Mane width and depth, muzzle tilt | Mane streaks under Markings |
| Zabrak | 14 | Brow height, face length | Eye liner under Eyes and Nose |

All 43 selectable female models have **Torso** under **Body**, after Weight. Image Designer uses the same slider at Body skill 9. Female Mon Calamari and Trandoshans retain their original shape at the left endpoint, where `blend_flat_chest` is 255.

Female Ithorians and Wookiees have their original proportions at the left endpoint (+155), moderate fullness at the default center (0) and the fullest bust at the right endpoint (−155). Saved slider values still work, though the revised contours change how they look. The upper torso has extra vertices so that each side rounds out independently of the sternum. Clothing follows the wearer through `/shared_owner/blend_flat_chest`. Check the front and side views at each endpoint with **Hide clothing** on and off, then repeat with a fitted shirt in Image Designer.

For each model, try **Body Pattern** on Body and **Face Paint** under Markings, Tattoos or Grooming. Both offer the plain option and eleven designs. Each regional accent has seven designs plus off. Move a selector off its first position to see its dye on the same panel. Scars add five independent choices. Eye Detail adds a dark rim, flecks or streaks. On Ithorians the first setting retains the original eye and the other three accept Eye Color. Look for Eye Detail on Eyes and Nose, except under Tattoos on Zabraks and Cosmetic on female Twi'leks.

Bothan, Ithorian, Mon Calamari, Rodian, Trandoshan and Wookiee models gain four age settings. Age is under Face except on female Mon Calamari, where it is under Body. The female Sullustan uses the existing age slider for her head as well as her face. Sullustans retain bare heads. Some fine facial features fade out on the most distant meshes.

The original species now have 185 of 238 styles at creation. Image Designer keeps all permissions including the 53 styles at skill 10 or 12. Humans can select Hair Trim Color on compatible styles. Twenty-two palettes exclusive to the original species offer 96 creation swatches and keep their existing Image Designer tiers.

Each player template selects a separate appearance that inherits the original customization variables, skeletons and animation links. The new shape pairs and pattern selectors start at zero. The 328 additions include 148 paired sliders, four Torso sliders, 112 selectors and 64 color pickers. Three redundant swatches were consolidated, one on the female Twi'lek and one on each Zabrak. This brings the total from 465 to 790 panel entries while retaining all original bindings. The male Twi'lek has brow weights on the close head mesh for the eyebrow arch emote. NPC body models, species descriptions, attribute budgets and profession bonuses are unchanged.

When testing, compare an existing character with a new one. Check age and each pattern with clothing on and off, switch styles, try a facial emote and repeat after an Image Designer session and a relog.

### Age in character creation and Image Designer

Each available model of the species below has four age settings. The first uses the base face for that model. Random and Random All leave age alone. The control uses `/private/index_age` (ID 36, values 0–3) and requires face skill 12 in Image Designer.

| Menu location | Species |
| --- | --- |
| Face → Age | Cerean |
| Body → Age | Abyssin, Aqualish, Arcona, Bith, Chiss, Duros, Feeorin, Firrerreo, Gotal, Gran, Gungan, Iktotchi, Ishi Tib, Kel Dor, Klatooinian, Kubaz, Marauder, Nautolan, Neimoidian, Nikto, Quarren, Nightsister, Palliduvan, Singing Mountain Clan Witch, Togruta, Weequay, Dantari, Devaronian, Undead, Gamorrean, Jenet, Talz |

Age is under Body on models that use all seven Face sliders for shape controls. Both menus keep Cerean age under Face.

Abyssin, Aqualish, Arcona, Bith, Duros, Feeorin, Firrerreo, Gotal, Gran, Gungan, Iktotchi, Ishi Tib, Kel Dor, Klatooinian, Kubaz, Marauder, Nautolan, Neimoidian, Nikto and Quarren use a separate detail layer so Skin Pattern and Complexion remain independent. Their player head materials select the original pattern with `MAIN` and the matching age detail with `DETA`. Keep the `pc_face_age` effects, pixel programs and detail textures together. The full-size and distant detail maps use gray 128 for neutral skin.

### Body patterns and facial markings

The [roster](creation_roster.md) lists the individual sliders and colors on each model. For Abyssin through Gungan, both menus offer 21 paired controls for the head and face, including built-in hair and fur shapes where available. Test facial shapes at close range. The lower detail levels simplify the face, most visibly on Chiss and Cerean.

**Body Pattern** has four settings independent of Age and Complexion. The first uses the original skin. Skin Accent Color controls the tint on exposed body skin and hands. Abyssin and Aqualish keep their original Body pickers, with Skin Accent Color under Markings. The other models have it under Body. The shared body pattern variable is `index_texture` except on Firrerreo and Gotal, where hair or horns already use that variable. Those models use `index_style_beard` for their body pattern to retain the original saved selections.

Character creation and Image Designer share 2,702 controls on the 63 custom models. The table below summarizes the additions. The [full roster](creation_roster.md) lists every slider and swatch selector. A control is counted once per model. A longer list of options within a selector adds no controls.

The 22 species from Abyssin through Quarren now have **Pattern** and **Marking Color**. Position 1 restores the unmarked face. The next 11 designs use a separate texture layer, so a player can keep their complexion and age. **Eye Detail** offers four choices on the previously missing models. On Kel Dor, **Lens Detail** changes the mask lenses. Swatches can be on a different panel from their pattern. For a new regional pattern, choose a nonzero setting before adjusting the dye.

| Species | Additional choices |
| --- | --- |
| Abyssin | Fur highlights and dye, eight ear patterns |
| Aqualish | Tusk tips and dye, hand markings, separate male wrist fur color |
| Arcona | Crest edge patterns and color, hand markings |
| Bith | Eight dome patterns |
| Cerean | Ponytail streaks, male moustache color and female lip style |
| Chiss | Hair trim, more skin and eye colors, female hairstyles |
| Duros | Neck markings and dye, hand markings |
| Feeorin | Separate chin tendril patterns and dye |
| Firrerreo | Eight hair streak patterns, brow and lip styles and dyes |
| Gotal | Separate wrist fur color |
| Gran | Center eye color and stalk bands |
| Gungan | Ear tip patterns and dye |
| Iktotchi | Eight horn patterns with rings and asymmetric bands |
| Ishi Tib | Beak patterns, fin patterns and dye |
| Kel Dor | Lens finishes and respirator wear on all three masks |
| Klatooinian | Separate rear horn color |
| Kubaz | Snout tip patterns, goggle finishes and a larger eye palette |
| Marauder | Brow and lip styles and dyes, male beard markings |
| Nautolan | Eye rim and lip styles and dyes, hand markings |
| Neimoidian | Eye rims and neck markings with independent dyes, lip style and hand markings |
| Nikto | Lip style and hand markings |
| Quarren | Hand markings and rear fin patterns over the shared base |
| Nightsister and Singing Mountain Clan Witch | Hair trim and six additional clan designs with matching hand sigils |
| Palliduvan | Six additional face patterns and four ponytail patterns with matching metal finishes |
| Togruta | Six additional face patterns and eight settings each for montrals, front lekku and rear lekku |
| Weequay | Six additional face patterns and braid arrangements, eight ridge patterns and eight hand patterns |

The regional overlays keep the original material passes and use the same geometry, including its facial animations. In the first position, hands and rear fins still follow the shared base. On female models with a new Hand Pattern slider, look for Complexion or Skin Pattern under Markings, or under Grooming for Nautolan. Wrist Fur Color appears under Fur.

### Chiss

Male Chiss have 36 controls and females have 37. Both palettes retain their original eight entries and add 24 shades. Female Chiss can choose from 29 styles at creation and 68 with Image Designer. The additional 30 styles use the same skill tiers as the two witches. Some have bangs that cover the eyes. Hair Trim Color changes fabric ties or metal accents on styles that support the second dye.

Chiss have player-only customization records, mesh links and skin shaders. Their face and wrinkle maps change together. Age stays visible with bump mapping off, and complexion can change without affecting age.

### Abyssin

Both player models use species ID 8, the shared `all_b` body skeleton and the corresponding Human face skeleton. The female body uses Human female geometry with the original Abyssin skin material. Its neck and wrists meet a fitted Abyssin head and hands. The male model has 39 controls and the female has 40. The new shape sliders cover brow height and depth, eye depth, chin and dome depth, head width and height, ear tilt, cheek height and muzzle depth. The ear markings and complexion have separate selectors and dyes.

Both models use the NGE Abyssin head texture at `texture/pc_abyssin_head.dds` through `shader/pc_abyssin_head.sht` and `shader/pc_abyssin_head_sm.sht`. These player-only paths preserve the original NPC appearance. Complexion and age have separate texture layers. The native skin is the first setting for both.

The player head meshes include the hands. Both preview states use the full head and body materials. The retained medium-detail source meshes lack hand tangent indices and have their own non-bump hand materials. Their marking selectors and palette bindings match the full body materials. Levels 2 and 3 keep the smaller body maps.

The client derives the skin shader for clothing from the wearer's appearance name. Keep both `_body.sht` and `_body_sm.sht` for each `pc_abyssin_` appearance. The two player appearances and their body, head, ear and fur materials share `/shared_owner/index_color_skin` (ID 20) with the original Abyssin palette. This lets clothing draw exposed skin in the wearer's selected color. Older test characters with only the private skin value (ID 42) may need to reselect their color in Image Designer. Restart Core3 with the same patch as the client to reload these customization bindings.

The male starts in the Human outfit with shirt `s04`. Only the female has `blend_flat_chest` in the creation table, appearance variables and body meshes. This keeps the male torso out of initial randomization, Random, Random All and Image Designer. Profession outfits are unchanged.

Character creation and Image Designer share the following controls.

- The eye has its own material at all four detail levels. Its `/private/index_color_2` uses `pc_eye_hum` with amber at index 7 as the default. The eye tint leaves the vertical pupil and surrounding skin intact.
- **Body → Hair Color** appears below **Skin Color** and tints the native scalp and nape on both models and the male sideburns. Keep the two Body colors in that order in `customization_data.iff`. The female head omits the sideburn strands and samples adjacent Abyssin skin for the jaw at each detail level. The separate fur shaders preserve the NGE texture and leave the mouth, teeth and eye independent.
- Both models use the creature variable `/private/index_color_hair` with `IS_VAR_HAIR_COLOR` set to 0. Keep the hairstyle loadouts empty and `allow_bald` enabled so neither model needs a hair object. The default off-white is index 7 in `pc_skin_wke`.
- Creation offers 32 eye colors and 20 native hair colors. Image Designer uses the existing skill and palette tables. The hair tint requires hair 1, the eye tint requires face 2 and the female torso requires body 9. The server applies the client slider ranges and saves signed torso values separately from the color values.

### Aqualish

Both player appearances use copies of the Aqualish 01 meshes. The existing Aqualish Lua registrations load the new shared player templates. NPCs retain their original models. Character creation and Image Designer read the same controls.

The male model has 42 controls and the female has 41. Eye tilt and depth, jaw width, tusk sweep, head width and height, dome depth, cheek height, chin depth, muzzle length and bridge width supplement the original shapes. The male keeps facial fur length and color. The female has chin length and torso controls.

**Eyes and Nose → Eye Color** offers 32 clickable swatches in both menus. Existing eye indices 0–2 retain the original black, green or teal, and violet choices. Skin Color uses the 48 swatches in the original palette.

**Skin Pattern** retains the three original choices for the face, body, hands and tusks. The four Body Pattern settings add markings on top of these choices. Markings includes Tusk Pattern and Tusk Accent Color. Cosmetic includes Tusk Color. The tusk surfaces have their own material at all four detail levels. The spotted male pattern retains the original fur underneath the sideburns at the closest two detail levels.

The male length slider affects the facial strands and leaves the hand fur in place. The female torso uses the matching Human torso adjustment on the Aqualish body, retaining the Aqualish textures. The most distant model omits the strands and torso adjustment just as the base meshes do.

### Arcona

Both models use species ID 10 and player-specific appearances. The female uses the Human female body shape with a fitted Arcona head, hands and feet. Both models use Arcona textures, including exposed skin on clothing. The male starts in shirt `s04` and the female in dress `s06`.

Character creation and Image Designer share 39 controls on the male and 40 on the female.

| Panel | Both models | Female only |
| --- | --- | --- |
| Body | Height, weight, muscle, age, complexion, body pattern, skin color and skin accent color | Torso |
| Eyes and Nose | Eye size, shape, spacing, tilt and color, brow height, nose width and protrusion | — |
| Face | Crest width and height, cheek width, jaw width, chin, mouth width, lip fullness and face accent color | — |
| Cosmetic | Crest depth, sweep and tip curl, eye depth, nose length, lower face height and head height | — |
| Markings | Crest pattern and crest accent color | — |

**Skin Accent Color** offers 32 swatches for the highlights and ridges. Index 0 preserves the original neutral tint. **Eye Color** has 256 swatches and keeps the original Arcona eye indices. Both palettes are specific to Arcona players. The original 64 skin colors remain available. All 21 facial sliders work at all four detail levels. As on the base bodies, the most distant mesh omits the muscle, skinny and female torso adjustments.

### Bith

The existing Bith Lua templates use the player appearances `pc_bith_m` and `pc_bith_f`. NPCs keep the original assets. Character creation and Image Designer offer 36 controls on the male and 37 on the female.

| Panel | Both models | Female only |
| --- | --- | --- |
| Body | Height, muscle, weight, complexion, age, body pattern, skin color and skin accent color | Torso |
| Eyes and Nose | Eye size, shape, spacing, tilt, depth and color, brow height and bridge width | — |
| Face | Dome width, height and depth, cheek width, fold depth, mouth width, jaw width and face accent color | — |
| Cosmetic | Dome slope, temple width, bridge height and depth, cheek height, chin length and fold width | — |
| Markings | Dome pattern and dome accent color | — |

**Complexion** retains the two native Bith faces at positions 0 and 1. The first uses the original face for that model and the second uses the other model's skin. The last two choices add mottling and bands. Dome markings and eye reflections have their own materials.

The skin picker uses one 32-color entry for `npc_species_bith`. The 64 skin accents use `npc_dark_trooper_phase2` and the 16 eye colors use `hologram_rim`. Their neutral swatches are 0 and 10 respectively. These palettes affect only color. The models retain the original Bith textures on the body, hands, eyes and exposed skin on clothing.

The male neck and wrists follow the adjoining meshes at all weights. The female torso uses the Human female adjustment fitted to the Bith body. The most distant body omits that adjustment. The female Entertainer shirt `s38` drops it one detail level earlier.

### Cerean

The male keeps the native Cerean textures and starter shirt. The female uses the Human female rig and starter dress with a reshaped Cerean crown and skin detail fitted from the male texture. Her skin and highlight palettes keep the same 48 creation slots with adjusted tones. Both models have a separate 32-color eye picker. Character creation and Image Designer offer 38 male controls and 43 female controls.

| Panel | Both models | Male only | Female only |
| --- | --- | --- | --- |
| Body | Height, muscle, weight, cranial height and width, body pattern, skin and skin accent colors | — | Torso |
| Eyes and Nose | Eye size, shape, spacing and color, brow height, nose length, width and protrusion | — | — |
| Face | Cheek width, jaw width, chin size, ear size, mouth width, lip fullness and age | — | — |
| Cosmetic | — | Ponytail length and width, beard length and fullness, moustache length, eyebrow fullness, hair and beard colors | Eyeshadow style and color, lip color, chin depth, ear tilt, nose tip and cheek height |
| Grooming | — | — | Ponytail length and width, hair color, eyebrow style and color |
| Markings | Crown pattern and crown accent color | — | — |

Both models have a fixed ponytail. The female appearance includes the ponytail mesh, which follows cranial height and width. The old female hair templates remain registered only to load existing saves. Those items are invisible. On load, the server preserves an existing ponytail color or copies the old hair dye and removes the obsolete freckle value. The creation hairstyle list and Image Designer style list must remain empty for both models.

**Face → Age** has four settings on both models. Character creation and Image Designer use the same private age variable (ID 36). Age starts at zero and stays out of randomization. The male keeps his original face at zero. The other settings add wrinkles to the visible skin at both texture resolutions while preserving the beard tint. The female uses four face textures and matching wrinkle maps in close views, with a simplified face at a distance. Age remains visible close up with bump mapping disabled.

The male ponytail and brows share the hair color. The moustache and pointed beard share a separate tint. The beard is part of the face texture. The two closest detail levels show the independent irises, eyebrow strands and moustache. The more distant models simplify these details.

Use the matching server code with this TRE. On load, existing male Cerean players with private skin variable 42 move to shared skin variable 20 so exposed skin on clothes matches the wearer. Existing shared skin and separate beard colors take precedence. The new beard fullness pair uses customization IDs 118 and 119.

### Duros and Feeorin

Both species have distinct male and female player appearances. The female models use reshaped species heads fitted to the female player skeleton and body. Duros keep their native hands. Feeorin use the head and tendrils from Nym with a separate player body and hands. The skin visible through clothing uses the `body` and `body_sm` shaders named after each player appearance.

Character creation and Image Designer share 39 male and 40 female controls for each species.

| Panel | Both species | Duros | Feeorin |
| --- | --- | --- | --- |
| Body | Height, muscle, weight, complexion, age, body pattern, skin and skin accent colors, plus female torso | — | — |
| Eyes and Nose | Eye size, shape, spacing, tilt, depth and color, brow height and bridge width | — | — |
| Face | Cheek width, jaw width, mouth width, lip fullness and face accent color | Chin size, bridge height and depth | Chin length, head width and crest height |
| Cosmetic | — | Dome width, height, depth and slope, temple width, cheek height and lower face height | Tendril length, spread, thickness, curl, sweep and color, chin tendril length and chin depth |
| Markings | — | Dome pattern and accent color | Tendril pattern and accent color |

Each model has four complexions and four independent ages. The two skin controls have 64 base and 32 accent swatches. Eye Color has 32 swatches. The 64 Feeorin tendril colors apply to the long strands. The short chin tendrils follow skin color until a chin pattern is selected. All colors are stored on the player. Neither species requires a hair item.

On login, Core3 moves a saved male Duros skin color from private ID 42 to shared ID 20. An existing shared selection takes priority. The palette and default index 53 are unchanged. Existing Feeorin keep their gear and get no automatic replacement for the old built-in outfit.

### Firrerreo and Gotal

Character creation and Image Designer share 42 male and 43 female Firrerreo controls, plus 41 male and 42 female Gotal controls. Both species use player-specific heads and clothing materials. The female models use the female player skeleton with fitted heads, necks and hands. Gotal now has a single Lua registration for each gender in `humanoid_players.lua`. The male keeps the previous template path, skills and attributes.

| Panel | Firrerreo | Gotal |
| --- | --- | --- |
| Body | Height, weight, muscle, female torso, complexion, age, body pattern, skin and skin accent colors | Same |
| Eyes and Nose | Eye size, shape, spacing, tilt and color, nose width, length and protrusion | Eye size, shape, spacing, tilt, depth and color, brow height and bridge width |
| Face | Cheek width, jaw width, chin length, mouth width, lip fullness, brow height, ear size and face accent color | Cheek width, jaw width, chin length, mouth width, lip fullness, muzzle length, protrusion and face accent color |
| Cosmetic | Head width, chin depth, nose tip, ear tilt, hair length, volume and sweep | Head width and height, horn length, spread and thickness, beard length and fullness, fur tuft color and forehead accent color |
| Markings | Hair and cheek patterns, hair color and highlight color | Horn and forehead patterns, horn color and horn accent color |

Each model has four ages, four complexions and either eight Firrerreo hair patterns or four Gotal horn patterns. These selectors use separate variables. The swept hair, horns and fur are built into the models. Their colors are saved on the character without a hair item. Turn the preview sideways to see the highlight patterns. The Gotal fur tufts appear at the first three detail levels. Age also lightens the beard and cheek fur.

Both species have 32 eye swatches and 64 base skin swatches. The Gotal palette keeps its existing indexes and default of 1. Character creation and every Image Designer tier now use the full 64-entry palette. The previous table offered 36 at creation and up to 256 in Image Designer.

### Gran and Gungan

Gran have 42 male and 43 female controls. Gungans have 41 male and 42 female controls. Both menus use the same settings. The female models have reshaped heads fitted to the female face and body skeletons. Gran retain their three eyes and native hands. The standard Gungan uses a wearable player body with a fitted neck and long ears. The separate Ankura Gungan remains disabled for new characters.

| Panel | Both species | Gran | Gungan |
| --- | --- | --- | --- |
| Body | Muscle, height, weight, female torso, complexion, age, body pattern, skin color and skin accent color | — | — |
| Eyes and Nose | Eye size, shape and spacing, stalk length, eye color and stalk color | Stalk tilt and thickness, top eye height | Stalk angle, brow height and snout width |
| Face | Cheek width, jaw width, chin length, mouth width, lip fullness and face accent color | Muzzle length and width | Snout length and depth |
| Cosmetic | Head width and height, ear length, spread and width | Horn length and spread, ear color | Ear sweep and tip curl |
| Markings | Two patterns, base color and accent color | Horns and ears | Ears and eye stalks |

Each model has four complexions, four ages, four body patterns and four horn or ear patterns. Change them independently. To see a body pattern, check the hands and exposed skin. Turn a Gungan around to see the outer ear markings. The colors and markings are saved on the character without a hair item.

Each species uses 28 skin swatches and 32 eye swatches. The Gran skin picker now matches the 28 entries in the original palette at every Image Designer tier. The old table allowed up to 256. The existing male Gran keeps his template path, skills and body settings. Both Gran templates now use `humanoid_players.lua`.

On the first login after a Core3 rebuild, the male Gungan moves the saved skin color from private ID 2 to shared ID 20 and drops the old fixed white accent at ID 34. A saved shared skin color takes precedence. The old built-in outfit is gone. Existing Gungans keep their equipped gear and may need clothes if they have none equipped.

### Iktotchi and Ishi Tib

Character creation and Image Designer share 39 male and 40 female Iktotchi controls, plus 43 male and 44 female Ishi Tib controls. Each female has a reshaped head and native hands fitted to the female player body. Both original male templates keep their shared skin, weight and muscle settings. Ishi Tib now use the shared Lua registration for both genders.

| Panel | Both species | Iktotchi | Ishi Tib |
| --- | --- | --- | --- |
| Body | Muscle, height, weight, female torso, complexion, age, body pattern, skin color and skin accent color | — | — |
| Eyes and Nose | Eye size, shape, spacing, tilt and color, nose width | Nose protrusion and brow height | Stalk length, height and color |
| Face | Cheek width, jaw width, chin length and face accent color | Nose length and tip size, mouth width and lip fullness | Beak length, width, depth and color, nose depth |
| Cosmetic | Head width and height | Horn length, spread, thickness, sweep and tip curl, crown accent color | Fin length and spread, chin spike, crest length and width |
| Markings | Two pattern selectors and two colors | Horn pattern, crown pattern, horn color and horn accent color | Crest pattern, stalk pattern, crest color and crest accent color |

The Iktotchi horn selector has eight settings. Complexion, age, body pattern, crown, crest and stalk patterns each have four. Rotate the preview to see the crown or crest. The body pattern continues onto the hands. Neither species requires a hair item. Both have 32 eye swatches. Iktotchi keep their 64 skin swatches. The Ishi Tib skin picker now matches the 28 colors in its original palette at every Image Designer tier.

### Kel Dor and Klatooinian

Character creation and Image Designer share 42 male and 43 female Kel Dor controls, plus a choice of three masks. Klatooinian have 40 male and 41 female controls. Both species use their own hands and skin on the player body. The female models have reshaped heads and a separate torso adjustment. Existing male characters keep their shared skin, weight and muscle settings.

| Panel | Both species | Kel Dor | Klatooinian |
| --- | --- | --- | --- |
| Body | Muscle, height, weight, female torso, complexion, age, body pattern, skin color and skin accent color | — | — |
| Eyes and Nose | Brow height | Lens size, shape, spacing, tilt, depth and color, bridge width | Eye size, shape, spacing, tilt and color, nose protrusion and width |
| Face | Cheek width, jaw width, chin length and face accent color | Respirator depth, width and height, bridge height | Muzzle length and width, mouth width and lip fullness |
| Cosmetic | Head width and height, horn spread | Horn height and thickness, tendril length and curl, frill accent color | Front and rear horn length, chin depth, crown ridge height and crown accent color |
| Markings | Horn pattern, horn color and horn accent color | Frill pattern | Crown pattern |
| Mask | — | Style, mask color and trim color | — |

Complexion, age, body pattern and both marking patterns each have four settings. The body pattern extends to the hands. Turn the model around to see the frills or the crown. Kel Dor have 64 skin swatches and Klatooinian have 28. Both lens and eye color pickers have 32 swatches.

Kel Dor masks use the hair slot. Each gender has three fitted styles that follow the head controls. The player carries the lens, shell and trim colors so the same dyes apply across styles. An empty slot shows the first mask. Equipping a mask hides that fallback at all four detail levels. Klatooinian have no hair item.

### Kubaz and Marauder

Kubaz have 43 male and 44 female controls, plus optional goggles. The new female model has a narrower head, a shorter snout and a softer brow. Marauders have 45 male and 44 female controls. The original male and female heads retain their distinct hairstyles. All four models have 21 paired shape controls and separate four-step selectors for age, complexion, body pattern and two types of markings.

| Panel | Shared controls | Kubaz | Marauder |
| --- | --- | --- | --- |
| Body | Height, weight, muscle, female torso, age, complexion, body pattern, skin and skin accent colors | — | — |
| Eyes and Nose | Eye size, shape, spacing, tilt and color | Eye depth, brow height and bridge width | Nose width, length and protrusion |
| Face | Cheek width, jaw width, chin length and face accent color | Snout length and width, tip width and height | Brow height, ear size, mouth width and lip fullness |
| Cosmetic | Head width and chin depth | Head height, ear length and spread, snout curl, angle and tip color | Nose tip, ear tilt, hair length, volume and sweep, male facial hair color |
| Markings | — | Snout and ear patterns with independent accents | Cheek pattern and color |
| Mask | — | Removable goggles, frame and lens colors | — |
| Grooming | — | — | Hair pattern, hair color and highlight color |

Kubaz keep the original 64 skin tones and the first 12 eye swatches in a palette of 256. Goggles occupy the hair slot and are fitted separately for each model. Both start with goggles in the preview. Remove them under **Mask** to see the eye controls clearly. The character keeps the frame and lens colors when the goggles are removed. The player lenses use a translucent effect that responds to the lens dye.

Marauder hair shares vertices with the scalp. The shape controls adjust the ponytail or long hair in place. The beard and sideburns have their own dye. Both models retain the original skin and hair color variables. Creation offers 48 skin, 20 hair and 32 eye colors. Image Designer unlocks up to 256 colors for each. The male age detail uses the difference between the native young and old faces.

### Nautolan and Neimoidian

Creation and Image Designer share 47 male and 48 female Nautolan controls, and 45 male and 46 female Neimoidian controls. Each model has 21 paired shape sliders. The female bodies have a separate torso slider. Both species keep their own hands.

| Panel | Shared controls | Nautolan | Neimoidian |
| --- | --- | --- | --- |
| Body | Height, weight, muscle, female torso, age, complexion, body pattern, skin and skin accent colors | — | — |
| Eyes and Nose | Eye color, size, shape, spacing, tilt and depth, brow height and bridge width | — | — |
| Face | Cheek width, jaw width, chin length, mouth width, lip fullness and face accent color | Nose length and tip | Muzzle length and width, lip color |
| Cosmetic | Head width and height, chin depth | Tendril length, spread, volume, sweep and tip color | Crown height and depth, cheek height and brow depth |
| Markings | Eye detail | Tendril and tip patterns, tendril color and accent | Cheek and crown patterns with independent colors |
| Grooming | — | Band pattern, band and trim colors | — |

**Eye Color** has 32 swatches. **Eye Detail** changes the iris or pupil pattern independently of the color. Eye Detail has four positions. Turn the Nautolan to see the tendril tips and the bands behind the shoulders. The bands are part of the tendrils and use the character's dyes. Neither species needs a hair item.

Both native skin palettes contain 64 colors. Nautolan skin keeps its existing indices. The Neimoidian skin palette is entry 255 in the one-byte range table in the asset customization manager. All 255 entries are now in use. Reuse existing types for additional bindings.

The player Neimoidian now wears regular equipment in place of the fixed robe. New characters get the starter outfit and profession gear. Older characters retain their inventory and may need to equip clothing. The former robe's private color slots are unused, so an old clothing tint cannot change skin or eye color.

### Nikto and Quarren

Character creation and Image Designer share 47 controls per male and 48 per female. Each model has 21 paired head and facial sliders, 12 color pickers and eleven discrete selectors, including Age. Age starts at the youngest stage and stays out of randomization. Both models use the species' own textures and hands. The horns, fins and tendrils are part of the head and require no hair item.

| Panel | Shared controls | Nikto | Quarren |
| --- | --- | --- | --- |
| Body | Height, muscle, weight, female torso, age, complexion, body pattern, skin and skin accent colors | — | — |
| Eyes and Nose | Eye size, shape, spacing, tilt, depth and color, brow height and bridge width | — | — |
| Face | Cheek and jaw width, chin length, mouth width and face accent color | Muzzle length and width, lip fullness and color | Fin height, sweep and length, neck accent color |
| Cosmetic | Head width and height, chin depth | Brow and cheek horn lengths, horn spread and sweep, separate horn tip colors | Tendril length, spread, volume and sweep, tendril tip and fang colors |
| Markings | Eye detail | Cheek and crown patterns and accent colors | Tendril and tip patterns, tendril and accent colors |
| Grooming | — | Independent patterns and colors for brow and cheek horns | Fin and neck patterns, fin and trim colors |

**Eye Color** offers 256 swatches. **Eye Detail** selects the pupil pattern independently. Each skin palette has 64 swatches at every Image Designer tier. The first 20 Nikto and 24 Quarren swatches retain their original values and positions. These two palettes are shared with NPCs, so NPCs that pick from the full palette can also use the new colors.

Quarren fins and tendrils have separate base colors. Select the same swatch as the skin to match them. Rear Fin Pattern adds a separate layer over the shared fin trim and pattern. Turn the model to see the neck markings behind the fins.

### Nightsister, Palliduvan and Singing Mountain Clan Witch

All three choices stay locked to the female icon. Each witch has 47 controls and a separate hairstyle picker. Palliduvan has 48 controls and a built-in ponytail. Character creation and Image Designer share the controls.

| Panel | What to adjust |
| --- | --- |
| Body | Height, muscle, weight, torso, age, complexion, body pattern, skin and skin accent colors |
| Eyes and Nose | Eye and nose shapes, eye color and eye shadow color |
| Face | Mouth, chin, jaw and cheek shapes, lip and cheek colors |
| Cosmetic | Additional head and facial proportions, eyebrows and face accent colors. The Palliduvan ponytail length and volume are here. |
| Markings | Face pattern and marking color, eye detail, eyeshadow, eyebrows, lip style, cheek pattern and neck pattern. The second color changes the witches' neck accent or the Palliduvan hair band and antenna. |
| Hair | Each witch has 29 styles at creation and 68 with Image Designer, plus a bald option. Hair color belongs to the selected item. |
| Grooming | Palliduvan hair pattern, base color and tip color |

**Pattern** has 18 positions including an unmarked face. The first seven Nightsister and first six Singing Mountain Clan Witch positions retain their original order and saved marking colors. The new face paint effects add a separate pass over the face, lips, brows, eye makeup and cheeks. This lets markings cross these regions while age and complexion change independently. Keep both sizes of the `pc_face_paint` effect with the `pc_face_age` pixel programs.

The two witches and female Chiss share 38 Human styles and 30 dyeable player styles. The latter include replacements for the three fixed-color clan styles. A character wearing an old fixed-color item can select the replacement in Image Designer to dye it. The original NPC items keep their existing appearance. Human and clan creation unlocks are independent. Some thin braids lose detail at the farthest viewing distance.

Palliduvan keeps the species' face, white skin, hands, hair and antenna. A separate player body replaces the fixed costume. New characters receive starter clothing and profession equipment. Existing characters keep their inventory and may need to equip clothes.

### Togruta and Weequay

Both species have 47 controls on the male model and 48 on the female model. Character creation and Image Designer share these controls, including 12 color pickers, 21 paired shape sliders, four ages and 18 face patterns. The female models also have a torso slider. The male Togruta has shorter lekku and taller montrals. The female Weequay has a narrower jaw and softer brow.

| Panel | Shared controls | Togruta | Weequay |
| --- | --- | --- | --- |
| Body | Height, muscle, weight, female torso, age, body pattern, skin and skin accent colors | Hands follow body pattern | Independent hand pattern |
| Eyes and Nose | Eye size, shape, spacing, tilt and depth, brow height, bridge width, eye and eye shadow colors | — | — |
| Face | Nose length and tip width, cheeks, jaw, chin, mouth and lip shapes, face accent and lip colors | — | — |
| Cosmetic | Head width and height, chin depth | Montral height, spread, base and stripe colors | Ridge depth and color, braid length, spread, sweep and band color |
| Markings | Complexion, eye detail, eye shadow, lip style, face and neck patterns and their colors | The first face pattern keeps the original markings. The second clears them. | Ridge pattern. The first face pattern is unmarked. |
| Grooming | — | Montral pattern, front and rear lekku lengths, patterns and stripe colors | Braid style, hair and tip colors |

Choose **Grooming** to compare the Togruta head-tails from the front and back. The light areas of the lekku follow Marking Color. The original female Togruta keeps her private marking dye and skin indices. Both species have 64 skin colors and 256 eye colors. The first 32 Weequay skin colors retain their original order.

Each Weequay has 17 braid arrangements and a shaved setting at position 12. Males start with all seven braids and females with two. The hair, metal bands and tips use the same visibility mask. The braids belong to the head mesh and use player variables in Image Designer.

### Dantari, Devaronian and Undead

The six models share 263 controls between creation and Image Designer. Each supports height, weight, muscle, age, complexion, eye color, body markings and 21 head and face controls. Female models also have a torso slider. Each model with hair has a bald option. Hair Trim Color requires a compatible style.

| Species | Male controls | Female controls | Details to check |
| --- | ---: | ---: | --- |
| Dantari | 42 | 45 | Choose from 144 skin tones and adjust face paint, body patterns, scars and freckles independently. |
| Devaronian | 42 | 43 | Males can adjust horn length, spread, thickness, sweep and curvature. Females have a hornless head with eight forehead spot settings and separate center and rim colors. |
| Undead | 45 | 46 | Body Decay works independently of age. Face, neck, body and hand wounds each have their own pattern and dye. |

Dantari use the native complexion and facial proportions on a player mesh that accepts separate clothes. Existing female Dantari may need to reselect skin color and equip clothes because the previous appearance included a dress and stored skin color separately. Dantari and Undead have 32 male and 28 female hairstyles at creation, with 40 and 38 respectively in Image Designer. Female Devaronians use the same female styles.

Check **Next** with both Undead models, then change hair, test the profession outfit and compare the saved character after logging back in. Check that the zombie idle, walk and combat motions still play alongside facial expressions and social actions. Test **Hide Clothing** and the zoom slider across the tabs, including **Wounds**.

### Gamorrean, Jenet and Talz

All six models have 21 paired head and face sliders, eye color pickers and four ages. Body controls include height, weight, muscle, hand and body patterns, plus Torso on females. The new models use the same controls and palettes in creation and Image Designer. Their horns, mane and facial fur are part of the head mesh. They require no separate hairstyle item.

| Species | Male controls | Female controls | Details to check |
| --- | ---: | ---: | --- |
| Gamorrean | 42 | 43 | Change snout shape, jowls, horns, tusks and tip colors. Test war paint and scalp scars separately. The new base body replaces the permanent guard outfit and helmet. |
| Jenet | 44 | 45 | Vary muzzle width, length and angle. Check ear shape, mane length and volume, tooth wear and scars. Fur Color and Mane Color are independent. |
| Talz | 43 | 44 | Adjust each pair of eyes independently. Check the crown, cheeks, chin, proboscis, rings and fur density. |

Both Talz models use the original Muftak body and a player copy of its skeleton with weapon attachments on both hands. The female model has a reshaped waist, hips and shoulders. The layered coat follows the body sliders, including female Torso. The eye controls for the upper and lower pairs are independent. Jenet use the player gestures, while Talz and Gamorreans add head and neck reactions. All six close-up heads use gender-specific facial skeletons and the standard facial animations. Both eyes on each side of the Talz face move together. Blinks can leave the eyes partly open.

Gamorreans and Jenet have separate starter outfits. Talz keep their full coat, claws and feet in every profession preview. Their client data hides clothing and armor that would cut through the fur. **Hide clothing** has no visible effect on Talz. The server still tracks equipped gear. After upgrading from 024, check the colors on older characters since the previous Jenet linked fur and mane color, and the previous Talz used a different coat.

### Outfits and animation

The player-specific `pc_` files keep appearance changes separate from NPCs.

- Duros, Feeorin, Firrerreo, Gotal, Gran, Gungan, Iktotchi, Ishi Tib, Kel Dor, Klatooinian, Kubaz, Marauder, Nautolan, Neimoidian, Nikto, Quarren, Nightsister, Palliduvan, Singing Mountain Clan Witch, Togruta, Weequay, Dantari, Devaronian, Undead, Gamorrean and Jenet use the standard Human starter outfits and all seven profession wardrobes. The male preview starts in shirt `s04`, pants `s05` and shoes `s01`. The female preview starts in dress `s06` and shoes `s07`. The Feeorin player no longer wears Nym’s fixed outfit. Existing characters keep their equipped items.
- The standard Tusken outfit includes a robe, helmet, belt, bandolier, gloves, boots and two bracers. The robe supports a clothing tint. Fitted gear can replace the covered regions. The Tusken King appearance stays with the NPC.
- The first expansion from 44 to 84 choices added 47 player models. Firrerreo, Gungan and Palliduvan use the normal profession wardrobe. The other 44 have their own complete bodies or fitted outfits. Their client data files use baked wearables to keep Human clothing meshes off the model. A transparent attachment locks the visible outfit where the body already includes clothing. The server still tracks equipped gear and its effects. Seventeen models use fitted clothing or accessories, including the two Chadra-Fan outfits and Ewok headdresses.
- The remaining 42 experimental choices include two alternate body types, 14 creatures and 26 droids with fixed silhouettes. These models use the male slot for their single appearance. The latest group is marked in the Lua registry and listed separately in the [testing guide](creation_roster.md).
- The male Dulok uses player-only loincloth and shoulder meshes. Both original garments hide the hand regions, even though neither garment contains replacement hand geometry. Their player copies no longer hide the hands or the front of the torso.
- Gorax, Graul, Rancor and Wampa have smaller player meshes, skeletons and animation clips. Keep the matching player `.ans` files under `appearance/animation/` when packaging this group.
- Each new model has both weapon attachment points. Some grips are mirrored or approximate. Most of the specialist rigs have fewer actions than Human. Tulgah and Palowick use walking motion at running speed. Palowick, Tulgah, Chevin, Kowakian Monkey-Lizard and Yoda’s Species have particularly limited attack or incapacitation poses. Some models use fallback poses for swimming, sitting and weapon actions.
- Gungan and Kitonak retain the standard equipment joints at every detail level.

### Social emotes

The English and Japanese `socials.stf` files select an animation for each of the 382 registered socials with no target, self targeted and another character targeted. Lines 1–3 after the command name hold those actions. The command names, IDs and chat messages are unchanged. Some commands use a related gesture, such as a bow for `/oneknee`. The client still applies its usual mount and posture restrictions. Private chat handles the whisper social separately.

The new tables keep the existing body and face skeletons. `pc_glance.lat` adds five small head movements to support eye expressions. `pc_react.lat` covers all 23 facial actions on models with limited facial movement. These clips use the head and neck mask. The Aqualish and Arcona eye rims move with the eyelid joints on the closest head mesh. Their eyes narrow without fully closing. Cerean and Chiss use their original facial animation tables. Duros use the glance cues and Feeorin use the reaction cues. Both pair the body table with the native face table. At the closest detail level their eyes, eyelids, brows, lips, smile corners and jaw follow the corresponding facial joints. More distant models rely on head and body movements. Firrerreo use the standard player body and face tables. Gotal use the glance cues and the standard face table. A narrow strip of the eye may remain visible on a Gotal blink.

Gran use the glance cues and Gungans use the reaction cues. The closest heads also use the standard facial animations for the eyes, lids, brows, mouth and jaw. A Gran blink narrows all three eyes. The middle eye follows both sides and the lids may stay partially open.

Iktotchi use the standard player body table. Ishi Tib pair the glance cues with the standard facial table. At the closest detail level the eyelids, eyes, brows and jaw respond to facial actions. A small gap can remain between the Iktotchi eyelids at large eye sizes. The Ishi Tib beak opens with the jaw.

Kel Dor and Klatooinian use the reaction cues and the standard facial table. At close range, the Kel Dor mask moves with the brow, eyes and jaw. The mask covers much of the face, so the head and neck reactions help convey the expression. Klatooinian have moving eyelids, eyes, brows, lips and jaws. A few pixels of the eye can remain visible during a blink at extreme settings.

Kubaz pair head and neck reactions with facial motion at close range. Their eyelids share the eye sockets and close partway. Marauders use the standard player gestures and facial animations. A small opening can remain when blinking at wide eye settings. Both species have moving eyes, lids, brows, jaw and mouth at close range.

Nautolan use the glance cues. Neimoidian use the head and neck reaction cues. At close range, both have moving eyes, lids, brows, lips and jaws. The eyelids share the edges of the eye sockets, so blinking narrows the eyes without closing them completely.

Nikto and Quarren use the head and neck reaction cues and a gender-specific face skeleton. The closest head meshes use 14 facial joints. Blinks and winks narrow the eyes and may leave them partly open. Watch the Nikto jaw and the base of the Quarren tendrils during mouth movements.

Nightsister, Palliduvan and Singing Mountain Clan Witch use the full player gesture table. Their close-up heads have 14 facial joints for eye, lid, brow, lip and jaw motion.

Togruta and Weequay combine the player head and neck reactions with 14 facial joints on each close-up mesh. A small opening may remain during blinks on wide eye settings. The longer braids and lekku follow the chest and head during motion.

Dantari and Devaronians use player gestures and facial expressions. The Undead keep their zombie movement and combat animations and use the player motions for drinking, searching and clawing. Each of the six models connects 23 facial and 190 body actions to weighted joints.

Creatures and droids reuse gestures from their own skeletons. A Rancor can greet a target with a vocalization, while an EG-6 can turn toward one side. Multiple commands can share a motion. Mouse Droids, CLE-004 and INS-444 have seven new gestures. Some NPCs share appearance files or animation tables with players and can also use the new mappings.

`verify_emotes.py` reads the configured archives in priority order. It compares localized messages with the earlier patches and checks each action through the animation hierarchy, logical animation tables, clips and skeleton joints for each player model. It cannot verify how a motion looks in the game.

For a client test, stand on foot and try `/wave`, `/cower`, `/flirt`, `/pet` and `/hero` with each target type. Zoom in for `/blink`, `/wink`, `/batlashes`, `/rolleyes`, `/smile` and `/closeeyes` on both models of Abyssin, Aqualish, Arcona, Bith, Cerean, Chiss, Duros, Feeorin, Firrerreo, Gotal, Gran, Gungan, Iktotchi, Ishi Tib, Kel Dor, Klatooinian, Kubaz, Marauder, Nautolan, Neimoidian, Nikto, Quarren, Togruta, Weequay, Dantari, Devaronian and Undead. If you have existing Rancor or Mouse Droid characters, compare `/wave`, `/laugh` and `/dance` on them. Observers need the same client patch to see the new gestures.

### In-game checks

1. Confirm the menu starts at Abyssin, ends at Zabrak and has no droids. Switch between Togruta and Weequay and check the fixed female icon on Nightsister.
2. Try both Sullustans. Check the bare head, randomization, the original age slider and the absence of a hairstyle picker in creation and Image Designer. Try a shared Human and Chiss style and the Kel Dor masks.
3. Log in with an existing character from a disabled species and check equipment and stats.

4. On each Abyssin model, select **Body** and click a **Hair Color** swatch below **Skin Color**. Confirm the two colors change independently and the eye tint stays fixed. Try **Random** and **Random All**. Check that only the female has a torso slider and neither model has a hairstyle picker.
5. With a master Image Designer, change an Abyssin's native hair color under **Body**. Check the eye and teeth, then adjust the face, height, weight and female torso. Verify the recipient preview and check the saved appearance after logging back in.
6. On each Aqualish model, try the three skin patterns with each eye color. Change the facial sliders, male fur length and female torso. Check the starter clothes, exposed skin, gloves and helmets at several distances. Repeat with a master Image Designer and compare the recipient preview with the appearance after relogging.
7. Switch between both Arcona models, click **Next** and try **Random All**. Check the crest at both extremes, especially with headgear. Change the skin accent and eye colors independently, try the female torso and inspect the uncovered neck, hands and feet. Repeat with a master Image Designer and check the saved appearance after relogging.
8. On each Bith, pick an eye color and switch complexion and skin accent. Check that the eyes retain their color. Try extreme weight and muscle settings, inspect the neck and wrists at several distances and check headgear with the largest dome. Test the female torso in the starter dress. Repeat with a master Image Designer and compare the saved appearance after relogging.
9. Switch between both Cereans, click **Next** and try **Random All**. Check the male beard and ponytail at maximum weight, check the female ponytail controls in **Grooming** and try all four age settings. Test the tallest and widest crowns with hats, partial helmets and full helmets. Check gloves and bare wrists at different distances. Confirm the eye, hair and beard colors stay independent. Have a master Image Designer change the ponytail length, width and dye and age on both models, then verify the appearance after relogging.
10. Check Age at all four settings on both models of each species in the Age table. Try bump mapping on and off, change the Aqualish pattern and Bith complexion, then compare the Image Designer preview with the saved face after logging back in. Confirm that Random All keeps the chosen age.
11. For Duros and Feeorin, switch genders, select **Next** and try **Random All** on each model. Change professions and check exposed skin at the neckline, wrists and ankles. Try gloves and a helmet, then remove the outfit and check the bare body. Compare the Image Designer preview with the saved appearance after logging back in. Check an existing male Feeorin with and without his equipped gear.
12. For Firrerreo and Gotal, try both genders and the eight Firrerreo hair patterns and four Gotal horn patterns under **Markings**. Check color changes from the front and side. Combine them with **Body → Age** and **Body → Complexion**. Try the longest hair or horns with a helmet and a high collar. Verify that an existing male Gotal retains skin color and body shape after login.
13. For Gran and Gungan, switch genders and try **Next** and **Random All**. Try the largest eyes and longest stalks with the widest horns or ears. Check helmets, high collars and gloves. Test the four patterns on the hands independently of the horns or ears. With an Image Designer, adjust the colors, shape and age, then check the result after logging back in. Confirm that an existing male Gungan retains his skin color and can equip and remove a shirt.
14. Switch genders on Iktotchi and Ishi Tib, select **Next** and try **Random All**. Use the side and rear views to check each marking separately. Test eye color, winks and yawns, then try the longest horns, stalks and fins with helmets and high collars. Check bare wrists and gloves at different distances. Use Image Designer to change the patterns and the face accent, then confirm that the saved colors and patterns persist after logging back in.
15. Try both genders of Kel Dor and Klatooinian. Select **Next**, try **Random All** and compare the four age and pattern settings. Change the lens, mask and trim colors independently, then switch between the three masks. Check the fit at maximum horn and tendril sizes with a helmet and high collar. Try a wink, a smile and a yawn. Have an Image Designer change a mask, the colors and a pattern, then verify the appearance after logging back in.
16. Compare existing and newly created characters for Abyssin through Gungan. In both menus, try body and head markings independently with contrasting swatches, then change age. On Chiss, check complexion, hairstyle changes and all 32 skin and 32 eye swatches. On Aqualish, check that tusk colors stay off the neck. Test a wink, a scowl and a yawn before and after saving the new appearance.
17. Switch genders on Kubaz and Marauder and try **Next** and **Random All**. Remove and replace the goggles, then test frame, lens and eye dyes independently. Compare the snout in profile at both extremes. For Marauder, turn to the side to check hair length and sweep and try contrasting hair, beard and highlight colors. Check age, a wink and a yawn on all four models. Change goggles and markings in Image Designer, save and check the results after logging back in.
18. Try both genders of Nautolan and Neimoidian in creation and Image Designer. Check **Next** and **Random All**, then compare eye detail, eye color, complexion and age. Turn the Nautolan to check the bands and tendril tips at the shortest and longest settings. Check the Neimoidian lip, cheek and crown colors separately. Try a wink, smile and yawn, check gloves and clothing, then log back in to confirm the saved settings.
19. Try **Next**, **Random All** and Image Designer on both genders of Nikto and Quarren. Set different colors on each Nikto horn and tip, then try Quarren fin trim, fang color, neck markings and tendril tips. Compare Age with Eye Detail and complexion held fixed. Check gloves and starter clothes, try a wink and yawn at close range, then log back in to check the saved colors and shapes.
20. Select Nightsister, Palliduvan and Singing Mountain Clan Witch. Confirm the female icon stays locked through **Next** and **Random All**. Check all 18 face pattern positions, the eye color picker and age in both menus. Switch witch hairstyles, dye the hair and zoom out. Adjust the Palliduvan ponytail and try gloves and a different shirt. Check a wink, smile and yawn at close range, then log back in to verify the saved choices.
21. Try both models of Togruta and Weequay in creation and Image Designer. Compare the shortest and longest lekku in side view. Change braid style through the shaved setting and check that all bands disappear. Test **Next**, **Random All**, a wink and a yawn. Check armor clearance during a turn and confirm the saved shapes and colors after logging back in.
22. In both menus, try a Chiss hairstyle with a cloth tie, then metal trim and a style without trim. Check that the second picker follows the selected item. On Gran, change the middle eye independently. Try each Kel Dor mask and Kubaz goggles. Save an Image Designer change and check it again after relogging.
23. Try both models of Dantari, Devaronian and Undead in creation and Image Designer. Change Dantari body and face paint, Devaronian horns or forehead spots, and each Undead wound setting. Compare the colors on bare skin, under starter clothes and after logging back in.
24. Switch genders on Gamorrean, Jenet and Talz. Try **Random All**, **Hide clothing**, **Next** and a profession outfit. Check the knees, bare feet and neckline. On Talz, check that the coat stays intact with either checkbox setting and at both extremes of the body sliders. Try a wink and a yawn in close-up, equip a weapon, then save an Image Designer change and check the result after logging back in.
