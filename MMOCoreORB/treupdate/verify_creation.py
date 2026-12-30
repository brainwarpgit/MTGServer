"""Check the packaged MTG player roster against the menu, Lua and client data."""

import io
import re
import struct
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from build import OUTPUT, SOURCE, collect_files, filename_crc, pack


def check_archive():
    # The builder is deterministic, including record order and checksums.
    expected = io.BytesIO()
    entries = collect_files(SOURCE)
    pack(expected, entries)
    if OUTPUT.read_bytes() != expected.getvalue():
        raise ValueError(f"{OUTPUT} does not match the patch folder")
    print(f"{len(entries)} packaged resources match the source folder")


def read(name):
    return (SOURCE / name).read_bytes()


def check_menu():
    data = read("ui/ui_avatardata.inc")
    section = re.search(rb"<DataSource\s+Name='SpeciesSelection'\s*>(.*?)</DataSource>", data, re.S)
    rows = ET.fromstring(b"<rows>" + section[1] + b"</rows>")
    models = {}
    for row in rows:
        name = row.attrib["Name"]
        if name in models:
            raise ValueError(f"Duplicate species {name}")
        if row.get("skill") != f"species_{name}":
            raise ValueError(f"Incorrect species skill for {name}")
        male = row.attrib["appearancemale"]
        female = row.attrib["appearancefemale"]
        genders = {"male", "female"} if male != female else {Path(male).stem.rsplit("_", 1)[1]}
        fixed = None
        if len(genders) == 1:
            gender = next(iter(genders))
            if gender not in ("male", "female"):
                raise ValueError(f"Invalid gender for {name}")
            fixed = f"/Styles.buttons.gender{gender.title()}.rs_default"
        if (row.get("canChangeGender") != ("true" if len(genders) == 2 else "false")
                or row.get("fixedGenderStyle") != fixed):
            raise ValueError(f"Incorrect gender lock for {name}")
        for gender in genders:
            if row.get("appearance" + gender) != f"object/creature/player/shared_{name}_{gender}.iff":
                raise ValueError(f"Unexpected {gender} model for {name}")
        models[name] = genders
    print(f"{len(models)} species and {sum(map(len, models.values()))} player models")
    return models


def chunks(data, pos=0):
    while pos < len(data):
        tag, size = struct.unpack_from(">4sI", data, pos)
        pos += 8
        if size > len(data) - pos:
            raise ValueError(f"Truncated IFF chunk {tag!r}")
        yield tag, data[pos:pos + size]
        pos += size


def read_registry():
    data = read("misc/object_template_crc_string_table.iff")
    if data[8:12] != b"CSTB" or data[20:24] != b"0000":
        raise ValueError("Unexpected template registry format")
    fields = dict(chunks(data, 24))
    count, = struct.unpack("<I", fields[b"DATA"])
    crcs = struct.unpack(f"<{count}I", fields[b"CRCT"])
    offsets = struct.unpack(f"<{count}I", fields[b"STRT"])
    if list(crcs) != sorted(set(crcs)):
        raise ValueError("Unsorted or duplicate object template CRCs")
    return dict(zip(crcs, offsets)), fields[b"STNG"]


def table_rows(name):
    data = read(f"datatables/{name}.iff")
    if data[8:12] != b"DTII" or data[20:24] != b"0001":
        raise ValueError(f"Unexpected datatable format for {name}")
    fields = dict(chunks(data, 24))
    types = fields[b"TYPE"].rstrip(b"\0").split(b"\0")
    rows = fields[b"ROWS"]
    count, = struct.unpack_from("<I", rows)
    pos = 4
    for _ in range(count):
        row = []
        for kind in types:
            if kind.startswith(b"s"):
                end = rows.index(0, pos)
                row.append(rows[pos:end].decode("latin1"))
                pos = end + 1
            else:
                fmt = {b"b": "<i", b"i": "<i", b"e": "<i", b"f": "<f"}[kind[:1]]
                row.append(struct.unpack_from(fmt, rows, pos)[0])
                pos += 4
        yield row
    if pos != len(rows):
        raise ValueError(f"Unexpected trailing data in {name}")


def check_customization(models):
    keys = {f"{name}_{gender}" for name, genders in models.items() for gender in genders}
    groups = {(key, group) for key, group, *_ in table_rows("customization/customization_group_instance")}
    # Image Designer skill modifiers accumulate through the Entertainer and
    # Image Designer trees. A creation control must be reachable at mastery.
    skill_limits = Counter()
    for row in table_rows("skill/skills"):
        if row[0].startswith(("social_entertainer_", "social_imagedesigner_")):
            for skill, value in re.findall(r"\b(body|face|hair|markings)=(\d+)", row[22]):
                skill_limits[skill] += int(value)
    scales = Counter()
    controls = set()
    for row in table_rows("customization/customization_data"):
        key, group, _, label, variables, is_scale = row[:6]
        control = (key, group, variables, row[14])  # Hair and body can use the same variable name.
        if key not in keys or (key, group) not in groups or control in controls:
            raise ValueError(f"Invalid or duplicate {label} in {key}/{group}")
        skill, level, kind = row[15:18]
        if (skill not in skill_limits or not 0 <= level <= skill_limits[skill]
                or kind not in ("physical", "cosmetic")):
            raise ValueError(f"Invalid Image Designer requirement for {key}/{label}")
        controls.add(control)
        if is_scale:
            scales[key] += 1
    if scales != Counter(keys):
        raise ValueError("Expected one height control per player model")

    styles = set()
    available = set()
    for shared, owner, level, enabled, server, player in table_rows("customization/hair_assets_skill_mods"):
        pair = (owner, shared)
        if (pair in styles or shared.replace("shared_", "") != server
                or owner.replace("shared_", "") != player or Path(player).stem not in keys):
            raise ValueError(f"Invalid or duplicate hairstyle {pair}")
        styles.add(pair)
        if not 0 <= level <= skill_limits["hair"]:
            raise ValueError(f"Unreachable Image Designer hairstyle {pair}")
        if enabled:
            available.add(pair)
    bald = dict(table_rows("customization/allow_bald"))
    styled = {Path(owner).stem.removeprefix("shared_") for owner, _ in available}
    if set(bald) != keys or any(not allowed and key not in styled for key, allowed in bald.items()):
        raise ValueError("Missing bald setting or required hairstyle without any selectable styles")
    listed = set()
    for tag, body in chunks(read("creation/default_pc_hairstyles.iff"), 24):
        if tag != b"FORM" or body[:4] != b"PTMP":
            raise ValueError("Unexpected hairstyle record")
        parts = list(chunks(body, 4))
        fields = dict(parts)
        owner = fields[b"NAME"].rstrip(b"\0").decode()
        key = Path(owner).stem.removeprefix("shared_")
        # When initial randomization replaces an empty bald preview, the client
        # can retain a null hair object and crash while preloading the styles.
        if key in styled and bald[key] and b"DEFA" not in fields:
            raise ValueError(f"{key} offers hairstyles and a bald option but lacks a default hairstyle")
        if b"DEFA" in fields and [tag for tag, _ in parts] != [b"NAME", b"DEFA", b"ITMS"]:
            raise ValueError(f"Expected NAME, DEFA, ITMS in that order for {key}")
        listed.update((owner, item.decode()) for item in fields.get(b"ITMS", b"").split(b"\0") if item)
        if b"DEFA" in fields and (owner, fields[b"DEFA"].rstrip(b"\0").decode()) not in available:
            raise ValueError(f"Unavailable default hairstyle for {owner}")
    if not available <= listed <= styles:
        raise ValueError("Hair loadouts and style permissions differ")
    print(f"{len(controls)} customization controls, {len(available)} creation styles "
          f"and {len(styles)} Image Designer style permissions verified")


def check_starting_data(models):
    # The client expects both columns even when a species has only one model.
    expected = Counter()
    for name, genders in models.items():
        male = f"{name}_male" if "male" in genders else f"{name}_female"
        female = f"{name}_female" if "female" in genders else male
        expected[male, female] += 1
    for table in ("creation/attribute_limits", "creation/racial_mods"):
        pairs = Counter((row[0], row[1]) for row in table_rows(table))
        if pairs != expected:
            raise ValueError(f"Missing or duplicate player rows in {table}: {expected - pairs}, {pairs - expected}")
    skills = Counter((row[0], row[18]) for row in table_rows("skill/skills") if row[0].startswith("species_"))
    if skills != Counter((f"species_{name}", name) for name in models):
        raise ValueError("Menu and species skill requirements differ")
    print(f"Attribute limits, racial modifiers and starting skills verified for {len(models)} species")


def direct_asset_variables(appearance):
    # These player SATs register their own variables directly. All the table
    # references below are one-based except the list and string offsets.
    fields = dict(chunks(read("customization/asset_customization_manager.iff"), 24))
    asset = dict(struct.iter_unpack("<IH", fields[b"CIDX"]))[filename_crc(appearance.encode())]
    start, count = next((pos, size) for key, pos, size in struct.iter_unpack("<HHB", fields[b"UIDX"])
                        if key == asset)
    names = set()
    for index in range(start, start + count):
        ref, = struct.unpack_from("<H", fields[b"ULST"], index * 2)
        variable = fields[b"UCMP"][(ref - 1) * 3]
        offset, = struct.unpack_from("<H", fields[b"VNOF"], (variable - 1) * 2)
        names.add(fields[b"NAME"][offset:fields[b"NAME"].index(0, offset)].decode())
    return names


def check_abyssin(gender, appearance):
    # Wearables with exposed skin build these shader paths from the wearer's
    # SAT name. They are not referenced explicitly by the body meshes.
    stem = f"pc_abyssin_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Wrong player appearance for {stem}")
    for suffix in ("body", "body_sm"):
        shader = read(f"shader/{stem}_{suffix}.sht")
        if (f"texture/abyssin_{suffix}.dds\0".encode() not in shader
                or b"palette/npc_abyssin.pal\0" not in shader):
            raise ValueError(f"Incorrect clothing skin shader for {stem}_{suffix}")

    # The two player head shaders share the NGE color map. The distant
    # shader also samples the original small map, already identical to NGE.
    head_texture = "texture/pc_abyssin_head.dds"
    if not read(head_texture).startswith(b"DDS "):
        raise ValueError("Invalid Abyssin player head texture")
    head_shaders = ("shader/pc_abyssin_head.sht", "shader/pc_abyssin_head_sm.sht")
    for path in head_shaders:
        shader = read(path)
        if (head_texture.encode() + b"\0" not in shader
                or b"palette/npc_abyssin.pal\0" not in shader):
            raise ValueError(f"Incorrect Abyssin head material in {path}")
    eye_shaders = ("shader/pc_abyssin_eye.sht", "shader/pc_abyssin_eye_sm.sht")
    for path in eye_shaders:
        shader = read(path)
        if (head_texture.encode() + b"\0" not in shader
                or b"index_color_2\0\x01NIAMpalette/pc_eye_hum.pal\0" not in shader):
            raise ValueError(f"Incorrect Abyssin eye material in {path}")
    fur_shaders = ("shader/pc_abyssin_fur.sht", "shader/pc_abyssin_fur_sm.sht")
    strands = "shader/pc_abyssin_hair_ha7.sht"
    for path in fur_shaders + (strands,):
        shader = read(path)
        factor = b"NIAM" if path == strands else b"BEUH"
        texture = "texture/abyssin_hair.dds" if path == strands else head_texture
        if (texture.encode() + b"\0" not in shader
                or b"index_color_hair\0\x01" + factor + b"palette/pc_skin_wke.pal\0" not in shader):
            raise ValueError(f"Missing native Abyssin hair tint in {path}")

    key = f"abyssin_{gender}"
    controls = [row for row in table_rows("customization/customization_data") if row[0] == key]
    # Creation and Image Designer assign picker0 and picker1 in group row order.
    # Both Body colors must target the creature even when no hair is equipped.
    colors = {}
    for row in controls:
        if row[2] == "color":
            colors.setdefault(row[1], []).append((row[3], row[4], row[14]))
    if colors != {
        "body": [("color_skin", "index_color_skin", 0), ("color_hair", "index_color_hair", 0)],
        "eyes_nose": [("color_eyes", "index_color_2", 0)],
    }:
        raise ValueError(f"Incorrect creation or Image Designer color pickers for {key}")
    # Native hair lives on the head. There is no hair object or style picker.
    if (any(Path(row[5]).stem == key for row in table_rows("customization/hair_assets_skill_mods"))
            or any(row[:2] == [key, "hair"] for row in table_rows("customization/customization_group_instance"))
            or not dict(table_rows("customization/allow_bald"))[key]):
        raise ValueError(f"Expected native hair only for {key}")
    for _, body in chunks(read("creation/default_pc_hairstyles.iff"), 24):
        parts = dict(chunks(body, 4))
        if parts[b"NAME"] == f"object/creature/player/shared_{key}.iff\0".encode() and len(parts) != 1:
            raise ValueError(f"Unexpected starting hair object for {key}")
    if gender == "male":
        outfits = {}
        for _, body in chunks(read("creation/default_pc_equipment.iff"), 24):
            parts = list(chunks(body, 4))
            outfits[Path(parts[0][1][:-1].decode()).stem] = parts[1:]
        outfit = outfits["shared_abyssin_male"]
        if (outfit != outfits["shared_human_male"]
                or not any(b"shared_shirt_s04.iff\0" in item for _, item in outfit)):
            raise ValueError("Abyssin male is missing the Human starter outfit")

    sat = dict(chunks(read(appearance), 24))
    if f"appearance/skeleton/hum_{gender[0]}_face.skt\0".encode() not in sat[b"SKTI"]:
        raise ValueError(f"Incorrect face skeleton for {stem}")
    expected = {name.encode() for row in controls for name in row[4].split(",") if name.startswith("blend_")}
    if (b"blend_flat_chest" in expected) != (gender == "female"):
        raise ValueError(f"Torso customization must be female only for {stem}")
    required = {"/shared_owner/" + name.decode() for name in expected}
    required.update(("/private/index_color_skin", "/private/index_color_2", "/private/index_color_hair"))
    if direct_asset_variables(appearance) != required:
        raise ValueError(f"Registered appearance variables differ from the controls for {stem}")
    by_level = [set() for _ in range(4)]
    for path in sat[b"MSGN"].rstrip(b"\0").split(b"\0"):
        levels = [value.rstrip(b"\0").decode() for tag, value in chunks(read(path.decode()), 24)
                  if tag == b"NAME"]
        if len(levels) != len(by_level):
            raise ValueError(f"Missing mesh detail level in {path!r}")
        for level, mesh in enumerate(levels):
            found = by_level[level]
            materials = set()
            for tag, body in chunks(read(mesh), 24):
                if tag != b"FORM":
                    continue
                if body[:4] == b"PSDT":
                    shader = dict(chunks(body, 4))[b"NAME"].rstrip(b"\0").decode()
                    materials.add(shader)
                    if shader == strands:
                        # The female keeps the rear strands only. The lowest level uses the scalp alone.
                        triangles = (120, 72, 36, 0) if gender == "female" else (232, 136, 54, 0)
                        primitives = next(v for t, v in chunks(body, 4) if t == b"FORM" and v[:4] == b"PRIM")
                        indices = dict(chunks(primitives, 4))[b"ITL "]
                        if struct.unpack_from("<I", indices)[0] != triangles[level]:
                            raise ValueError(f"Incorrect Abyssin hair geometry in {mesh}")
                    elif shader not in head_shaders + eye_shaders + fur_shaders and not shader.startswith("shader/abyssin_body"):
                        raise ValueError(f"Unexpected skin material in {mesh}: {shader!r}")
                elif body[:4] == b"BLTS":
                    for _, target in chunks(body, 4):
                        parts = dict(chunks(target, 4))
                        if parts.get(b"POSN"):
                            found.add(parts[b"INFO"][8:-1])
            if path.endswith(b"_head.lmg"):
                required_materials = {pair[level // 2] for pair in (head_shaders, eye_shaders, fur_shaders)}
                if not required_materials <= materials or (strands in materials) != (level < 3):
                    raise ValueError(f"Incorrect Abyssin head, eye or hair shaders in {mesh}")
    for level, found in enumerate(by_level):
        if found != expected:
            raise ValueError(f"{stem} detail level {level} has mismatched controls: {found ^ expected}")


def check_dulok_outfit(data):
    # The original shoulder pads and loincloth both hide the bare hands.
    # Neither piece supplies replacement geometry. Check each detail level.
    for tag, body in chunks(data, 24):
        if tag != b"FORM" or body[:4] != b"WEAR":
            continue
        for field, value in chunks(body, 4):
            if field != b"MESH":
                continue
            garment = value.rstrip(b"\0").decode()
            if not any(piece in garment for piece in ("loin_cloth", "shoulder_pads")):
                continue
            if not garment.startswith("appearance/mesh/pc_dulok_m_"):
                raise ValueError(f"Dulok garment needs the player visibility fix: {garment}")
            for kind, lod in chunks(read(garment), 24):
                if kind != b"NAME":
                    continue
                mesh = lod.rstrip(b"\0").decode()
                if not mesh.startswith("appearance/mesh/pc_"):
                    # The stock lowest-detail shoulder pads have no occlusion.
                    if mesh != "appearance/mesh/dulok_m_shoulder_pads_s02_l3.mgn":
                        raise ValueError(f"Unexpected stock Dulok mesh: {mesh}")
                    continue
                fields = dict(chunks(read(mesh), 24))
                zones = fields[b"OZN "].split(b"\0")
                hidden = {zones[i] for i, in struct.iter_unpack("<H", fields.get(b"ZTO ", b""))}
                if hidden & {b"l_hand", b"r_hand", b"torso_f"}:
                    raise ValueError(f"Dulok garment hides exposed body parts: {mesh}")


def check_player_assets(appearances):
    # Shared NPC resources come from the base archives. Player-only overrides
    # and their private mesh, skeleton and animation references must travel together.
    pending = list(appearances)
    checked = set()
    while pending:
        path = pending.pop()
        if path in checked or b"/pc_" not in path:
            continue
        data = read(path.decode("ascii"))
        checked.add(path)
        if path == b"clientdata/player/pc_dulok_m.cdf":
            check_dulok_outfit(data)
        pending.extend(re.findall(
            rb"(appearance/(?:mesh/|skeleton/|lat/|animation/)?pc_[a-z0-9_]+\.(?:sat|lmg|mgn|skt|lat|ans))\0",
            data,
        ))
    print(f"{len(checked)} player-specific appearance resources verified")


def check_templates(models):
    lua = SOURCE.parents[1] / "bin/scripts/object/creature/player/humanoid_players.lua"
    players = re.findall(r'^addAppearance\("([a-z0-9_]+)", "(male|female)"\)', lua.read_text(), re.M)
    if not players or len(players) != len(set(players)):
        raise ValueError("Missing or duplicate Lua player registrations")
    expected = {(name, gender) for name, _ in players for gender in models[name]}
    if set(players) != expected:
        raise ValueError(f"Menu and Lua differ for {expected ^ set(players)}")
    templates = {p.stem.removeprefix("shared_") for p in (SOURCE / "object/creature/player").glob("shared_*.iff")}
    if templates != {f"{name}_{gender}" for name, gender in players}:
        raise ValueError("Patch player templates differ from the Lua registrations")

    lookup, strings = read_registry()

    def check_crc(shared):
        for filename in (shared, shared.replace("shared_", "")):
            path = filename.encode()
            if not strings.startswith(path + b"\0", lookup[filename_crc(path)]):
                raise ValueError(f"CRC mapping mismatch for {filename}")

    loadouts = {
        path.name: path.read_bytes() for path in (SOURCE / "creation").glob("*.iff")
        if path.name.startswith(("profession_defaults_", "default_pc_"))
    }
    if not {"default_pc_equipment.iff", "default_pc_hairstyles.iff"} <= loadouts.keys():
        raise ValueError("Missing creation loadouts")
    menu_paths = Counter(
        f"object/creature/player/shared_{name}_{gender}.iff".encode()
        for name, genders in models.items() for gender in genders
    )
    for table, contents in loadouts.items():
        paths = Counter(
            dict(chunks(body, 4))[b"NAME"].rstrip(b"\0")
            for tag, body in chunks(contents, 24) if tag == b"FORM" and body[:4] == b"PTMP"
        )
        if paths != menu_paths:
            raise ValueError(f"Loadout mismatch in {table}: {menu_paths - paths}, {paths - menu_paths}")
    print(f"Verified {len(loadouts)} loadout lists for all {len(menu_paths)} models")
    appearances = set()
    assets = set()
    for path in (SOURCE / "object/tangible/hair").rglob("shared_*.iff"):
        assets.add(re.search(rb"appearanceFilename\x00\x01([^\x00]+)", path.read_bytes())[1])
        check_crc(path.relative_to(SOURCE).as_posix())
    for name, gender in players:
        key = f"{name}_{gender}"
        shared = f"object/creature/player/shared_{key}.iff"
        template = read(shared)
        appearance = re.search(rb"appearanceFilename\x00\x01([^\x00]+)", template)[1]
        gender_field = b"gender\0\x01 " + struct.pack("<I", int(gender == "female"))
        if appearance in appearances or gender_field not in template:
            raise ValueError(f"Duplicate appearance or incorrect gender for {key}")
        appearances.add(appearance)
        if name == "abyssin":
            check_abyssin(gender, appearance.decode())
        assets.update(re.findall(rb"clientdata/player/pc_[a-z0-9_]+\.cdf", template))
        check_crc(shared)
    print(f"{len(players)} patch player templates have distinct appearances and valid CRCs")
    check_player_assets(appearances | assets)


if __name__ == "__main__":
    check_archive()
    roster = check_menu()
    check_templates(roster)
    check_starting_data(roster)
    check_customization(roster)
