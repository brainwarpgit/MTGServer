# MTG patch 024

Edit the files in `mtg_patch_024/` directly. Each path under this directory is a game resource path. Keep tools and notes outside the patch folder. Existing base TREs stay in place.

## Rebuild

From `MMOCoreORB`, run the following command with Python 3.9 or newer.

```sh
python3 treupdate/build.py
python3 treupdate/verify_creation.py
```

The builder packs the entire folder into `/home/swgemu/workspace/tre/mtg_patch_024.tre`. It skips hidden paths, lowercases resource names, and checks for duplicate names. An empty file in a TRE can mark a resource as deleted.

The verifier compares the archive with the source folder. It checks gender locks, starting skills, attributes, loadouts, height controls and hairstyle availability. It also checks the player templates added by patch 024 against the server registrations, appearance references and CRC entries.

Both server configurations load this archive first. Restart the server to pick up a new archive on startup. Clients also need the updated TRE to see UI changes.

## Client installation

Copy `mtg_patch_024.tre` alongside the MTG archives. In the client's `[SharedFile]` section, give the patch an unused priority higher than `mtg_patch_023.tre`, within `maxSearchPriority`. For example, if patch 023 uses priority 23 and 24 is free, add `searchTree_00_24=mtg_patch_024.tre`. Keep only one entry for this patch. Check for loose UI overrides, then restart the client.

## Character creation

The client reads both appearance fields in `ui/ui_avatardata.inc` before the selection script runs. For a single model, point both fields at that template and set the icon for the disabled button.

| Available models | `canChangeGender` | `fixedGenderStyle` |
| --- | --- | --- |
| Both | `true` | Omit |
| Male only | `false` | `/Styles.buttons.genderMale.rs_default` |
| Female only | `false` | `/Styles.buttons.genderFemale.rs_default` |

The species list in `ui/ui_avatar_creation.inc` keeps the original button visible. It sets `Enabled` and `GetsInput` together and uses `RStyleDisabled` for the fixed icon. The normal button style retains the player's choice for species with both options.

To check the menu, select Human, Devaronian, Togruta and Human again. Devaronian should show the male icon and Togruta the female icon. Clicking or pressing Space should leave both fixed icons unchanged. Human should retain the previous choice and allow switching again. Repeat starting with the other Human gender.

### Roster and customization

The menu lists 82 organic choices followed by 45 droid chassis. See the [roster and creation controls](creation_roster.md) for every model, height range, tint, slider and style count. Of the 82 organic choices, 24 have both models, 52 are male only and six are female only. Droids use one locked male slot and the standard player rules for damage, healing and gear. Their templates use the Human numeric ID to avoid the server's NPC droid immunities.

The server registers 111 player templates for 101 choices in `bin/scripts/object/creature/player/humanoid_players.lua`. Each template's `speciesName` links the player to skills and attributes even when the numeric species ID is shared. The 16 earlier MTG additions have their own Lua files. All 117 non-stock choices have the eight starter weapon certifications. The stock species retain their existing skills and bonuses.

The hair table keys each style by both the player template and the hair template. Human, Chiss, Undead, Nightsister and Singing Mountain Clan characters share some styles. Sullustans have 18 styles per gender. Kel Dor use the style picker for three breathing masks with a fallback mask during preview.

Models that offer both hairstyles and a bald option need a starting hairstyle in `creation/default_pc_hairstyles.iff`. Put a creation-enabled style in `DEFA` between `NAME` and `ITMS`. Starting bald can leave an empty hair object in the preview when the client randomizes the character on **Next**. Undead and Sullustan models start with their respective `s01` styles and still allow baldness.

### Outfits and animation

The player-specific `pc_` files keep appearance changes separate from NPCs.

- The standard Tusken outfit includes a robe, helmet, belt, bandolier, gloves, boots and two bracers. The robe supports a clothing tint. Fitted gear can replace the covered regions. The Tusken King appearance stays with the NPC.
- The first expansion from 44 to 84 choices added 47 player models. Firrerreo uses the normal profession wardrobe. The other 46 have their own complete bodies or fitted outfits. Their client data files use baked wearables to keep Human clothing meshes off the model. A transparent attachment locks the visible outfit where the body already includes clothing. The server still tracks equipped gear and its effects. Seventeen models use fitted clothing or accessories, including the two Chadra-Fan outfits and Ewok headdresses.
- The latest 43 experimental choices add 44 models. Both Undead variants support Human gear and hairstyles. The two alternate body types, 14 creatures and 26 droids have fixed silhouettes. These models use the male slot for their single appearance. The latest group is marked in the Lua registry and listed separately in the [testing guide](creation_roster.md).
- The male Dulok uses player-only loincloth and shoulder meshes. Both original garments hide the hand regions, even though neither garment contains replacement hand geometry. Their player copies no longer hide the hands or the front of the torso.
- Gorax, Graul, Rancor and Wampa have smaller player meshes, skeletons and animation clips. Keep the matching player `.ans` files under `appearance/animation/` when packaging this group.
- Each new model has both weapon attachment points. Some grips are mirrored or approximate. Most of the specialist rigs have fewer actions than Human. Tulgah and Palowick use walking motion at running speed. Palowick, Tulgah, Chevin, Kowakian Monkey-Lizard and Yoda’s Species have particularly limited attack or incapacitation poses. Some models use fallback poses for swimming, sitting and weapon actions.
- Jenet and Neimoidian use NGE appearance definitions with MTG meshes. Gungan, Gamorrean and Kitonak retain the standard equipment joints at every detail level.

### In-game checks

1. Try an Ewok of each gender and change pattern, fur and height. Switch to a droid and back. Check the locked icon, restored gender and camera framing.
2. Check both Sullustans, a shared Human and Chiss style, the three Kel Dor masks and both Togruta tints. Create a character and confirm the settings survive a logout.
3. Try the Tusken with and without armor at several camera distances. Check a two-handed weapon, posture changes and equipped gear on a short species and a droid. Check that the outfit stays fitted and armor bonuses still apply.
