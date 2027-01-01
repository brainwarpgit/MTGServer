# Core3

- Leave Core3 builds, rebuilds, starts and restarts to the user unless they explicitly request the specific action. Packaging a TRE does not authorize a Core3 build or startup.

# TRE updates

- Keep using `treupdate/mtg_patch_025/` for every TRE change until the user explicitly asks for a different patch. Keep all current patch files unpacked here with their original game-relative paths.
- Edit existing files in this folder directly. For a new override, start with the latest applicable game asset, checking `mtg_patch_024/` before older TREs. Leave patch 024 unchanged. Preserve earlier changes when adding new files.
- Run `python3 treupdate/build.py` from `MMOCoreORB` to rebuild the full folder into `/home/swgemu/workspace/tre/mtg_patch_025.tre`. Verify the packaged contents match the folder.
- Keep `mtg_patch_025.tre` first in `Core3.TreFiles` immediately ahead of `mtg_patch_024.tre` and set as `Core3.TreManager.LatestTre` in both `bin/conf/config.lua` and the local `bin/conf/config-local.lua`.
