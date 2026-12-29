# MTG patch 024

Edit the files in `mtg_patch_024/` directly. Each path under this directory is a game resource path. Keep tools and notes outside the patch folder. Existing base TREs stay in place.

## Rebuild

From `MMOCoreORB`, run the following command with Python 3.9 or newer.

```sh
python3 treupdate/build.py
python3 treupdate/verify_creation.py
```

The builder packs the entire folder into `/home/swgemu/workspace/tre/mtg_patch_024.tre`. It skips hidden paths, lowercases resource names, and checks for duplicate names. An empty file in a TRE can mark a resource as deleted.

The verifier compares the archive with the source folder and checks the menu's gender locks. It also checks the new humanoid registrations against their player templates, appearance references, CRC entries and loadouts.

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

### Humanoid additions

The server registers 20 player templates for 18 added species in `bin/scripts/object/creature/player/humanoid_players.lua`. The template's `speciesName` links the player to the correct skills and attributes, including names like `kel_dor` and `tusken_raider`. Cerean, Iktotchi, Kel Dor, Jenet, Mustafarian and Neimoidian use the Human numeric ID in the client. All 18 species use Human starting attribute limits, Basic and the standard starter weapon certifications.

| Species | Models | Creation controls |
| --- | --- | --- |
| Marauder | Male and female | Height, weight, muscle, skin and hair color |
| Dantari | Male | Height |
| Dantari | Female | Height, skin and dress color |
| Cerean | Male | Height, weight, muscle, skin and hair color |
| Arcona and Kubaz | Male | Height, weight, muscle, skin and eye color |
| Abyssin, Duros, Iktotchi, Kel Dor and Klatooinian | Male | Height, weight, muscle and skin color |
| Jenet | Male | Height, weight, muscle and a shared fur and hair color |
| Neimoidian | Male | Height and clothing color |
| Mustafarian | Male | Height, body and armor color |
| Gungan and Kitonak | Male | Height and skin color |
| Gamorrean, Feeorin and Tusken Raider | Male | Height |

Hair is part of the model. The hair records have no separate styles. Dantari, Neimoidian, Mustafarian, Gungan, Kitonak, Gamorrean, Feeorin and Tusken Raider have built-in outfits, so their default and profession clothing lists are empty. The other ten use the corresponding Human outfits.

The appearance choices for Marauder male, Kel Dor, Klatooinian, Kubaz, Mustafarian and Feeorin are `marauder_m_01.sat`, `kel_dor_m_s01.sat`, `barada.sat`, `kubaz_m.sat`, `mustifarian_c.sat` and `nym.sat`.

The `pc_` appearance files in patch 024 keep the following changes separate from the NPCs.

- Jenet and Neimoidian use the NGE appearance definitions with MTG meshes. The high-detail Jenet mesh now names the Human face skeleton used by its appearance.
- The Tusken Raider uses the full Tusken King model. At the two lowest detail levels, weights for missing right-arm joints move to their nearest surviving parents.
- The Gungan, Gamorrean and Kitonak skeletons retain both hand attachments and the standard humanoid equipment joints at every detail level.

For an in-game check, switch from female Marauder to Kel Dor and back. Confirm the locked male icon on Kel Dor and the restored female selection on Marauder. Try both Dantari models, change height and colors, and confirm that the changes survive creation and a logout. Check armor and helmet fit on the new body shapes.

For the second group, check the Tusken Raider at several camera distances, try a two-handed weapon on Kitonak, Gungan and Gamorrean, and verify that Jenet fur and hair change color together.
