# MTG patch 024

Edit the files in `mtg_patch_024/` directly. Each path under this directory is a game resource path. Keep tools and notes outside the patch folder. Existing base TREs stay in place.

## Rebuild

From `MMOCoreORB`, run the following command with Python 3.9 or newer.

```sh
python3 treupdate/build.py
```

The builder packs the entire folder into `/home/swgemu/workspace/tre/mtg_patch_024.tre`. It skips hidden paths, lowercases resource names, and checks for duplicate names. An empty file in a TRE can mark a resource as deleted.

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
