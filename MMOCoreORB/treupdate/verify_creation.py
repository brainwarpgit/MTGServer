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


def enabled_species():
    lua = SOURCE.parents[1] / "bin/scripts/managers/player_creation_manager.lua"
    text = re.sub(r"--[^\n]*", "", lua.read_text())
    table = re.search(r"\bcreationSpecies\s*=\s*\{([^}]*)\}", text)
    if not table:
        raise ValueError(f"Missing creationSpecies in {lua}")
    names = [s.strip().strip('"') for s in table[1].rstrip().rstrip(",").split(",")]
    if len(set(names)) != len(names) or not all(re.fullmatch("[a-z0-9_]+", name) for name in names):
        raise ValueError("Invalid or duplicate creationSpecies entry")
    return names


def registered_models():
    # Keep testing the full roster. Existing characters still need their
    # templates, customization controls and emotes when creation is disabled.
    models = {}
    for tag, body in chunks(read("creation/default_pc_equipment.iff"), 24):
        if tag != b"FORM" or body[:4] != b"PTMP":
            raise ValueError("Unexpected equipment record")
        path = dict(chunks(body, 4))[b"NAME"].rstrip(b"\0").decode()
        entry = re.fullmatch(r"object/creature/player/shared_([a-z0-9_]+)_(male|female)\.iff", path)
        if not entry:
            raise ValueError(f"Unknown player template {path}")
        models.setdefault(entry[1], set()).add(entry[2])
    return models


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
    available = registered_models()
    if list(models) != enabled_species() or any(available.get(k) != v for k, v in models.items()):
        raise ValueError("Creation menu and server allowlist differ. Run treupdate/sync_species.py")
    print(f"New characters can select {len(models)} species and {sum(map(len, models.values()))} models")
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
    # Stock Sullustans have neither a hair object nor a baldness choice.
    sullustans = {"sullustan_male", "sullustan_female"}
    if set(bald) != keys - sullustans or any(not allowed and key not in styled for key, allowed in bald.items()):
        raise ValueError("Missing bald setting or required hairstyle without any selectable styles")
    if any((key, "hair") in groups for key in sullustans) or any(
            Path(owner).stem.removeprefix("shared_") in sullustans for owner, _ in styles):
        raise ValueError("Unexpected Sullustan hairstyle controls")
    listed = set()
    for tag, body in chunks(read("creation/default_pc_hairstyles.iff"), 24):
        if tag != b"FORM" or body[:4] != b"PTMP":
            raise ValueError("Unexpected hairstyle record")
        parts = list(chunks(body, 4))
        fields = dict(parts)
        owner = fields[b"NAME"].rstrip(b"\0").decode()
        key = Path(owner).stem.removeprefix("shared_")
        if key in sullustans and len(parts) != 1:
            raise ValueError(f"Expected a NAME-only hairstyle record for {key}")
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
        raise ValueError("Registered models and species skill requirements differ")
    print(f"Attribute limits, racial modifiers and starting skills verified for {len(models)} species")


def direct_asset_variables(appearance, *, four_step_textures=()):
    # These player SATs register their own variables directly. All the table
    # references below are one-based except the list and string offsets.
    fields = dict(chunks(read("customization/asset_customization_manager.iff"), 24))
    asset = dict(struct.iter_unpack("<IH", fields[b"CIDX"]))[filename_crc(appearance.encode())]
    start, count = next((pos, size) for key, pos, size in struct.iter_unpack("<HHB", fields[b"UIDX"])
                        if key == asset)
    def name(table, entry):
        offset, = struct.unpack_from("<H", fields[table], (entry - 1) * 2)
        return fields[b"NAME"][offset:fields[b"NAME"].index(0, offset)].decode()

    variables = {}
    for index in range(start, start + count):
        ref, = struct.unpack_from("<H", fields[b"ULST"], index * 2)
        variable, kind, default = struct.unpack_from("BBB", fields[b"UCMP"], (ref - 1) * 3)
        range_id, = struct.unpack_from("<H", fields[b"RTYP"], (kind - 1) * 2)
        palette = name(b"PNOF", range_id & 0x7fff) if range_id & 0x8000 else None
        value, = struct.unpack_from("<i", fields[b"DEFV"], (default - 1) * 4)
        path = name(b"VNOF", variable)
        if path == "/private/index_age" or path in four_step_textures:
            bounds = None if palette else struct.unpack_from("<ii", fields[b"IRNG"], (range_id - 1) * 8)
            if bounds != (0, 4) or value != 0:
                raise ValueError(f"Expected four stages starting at zero for {appearance}/{path}")
        variables[path] = (palette, value)
    return variables


def check_texture_selectors(path, forms, names, selectors):
    textures = dict(chunks(forms[b"TXTR"]))
    expected = struct.pack("<h", len(names)) + b"".join(names)
    if (textures[b"DATA"] != expected or textures[b"FORM"][:4] != b"CUST"
            or list(chunks(textures[b"FORM"], 4)) != [(b"TX1D", item) for item in selectors]):
        raise ValueError(f"Incorrect texture list or selectors in {path}")


def check_age_maps(names, dimensions):
    # The player-only maps are BGRA. Age changes color, preserving the alpha
    # channel used for tinting skin, fur and markings.
    height, width = dimensions
    pixels = []
    for name in names:
        data = read(name)
        if (not data.startswith(b"DDS ") or struct.unpack_from("<II", data, 12) != dimensions
                or len(data) < 128 + height * width * 4):
            raise ValueError(f"Invalid Age texture {name}")
        pixels.append(data[128:128 + height * width * 4])
    if len(set(pixels)) != len(names) or len({p[3::4] for p in pixels}) != 1:
        raise ValueError(f"Repeated Age texture or changed tint mask for {names[0]}")
    return pixels[0]


def check_diffuse_age(path, original, stem, suffix, *, wrinkles=False):
    forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
    stages = [f"texture/pc_{stem}_s{i:02}{suffix}.dds" for i in (2, 3, 4)]
    names = [name.encode() + b"\0" for name in [original, *stages]]
    if names[0] not in forms[b"SSHT"]:
        raise ValueError(f"Incorrect default face texture in {path}")
    selectors = []
    if wrinkles:
        # Chiss keep the stock normal-map switch in sync with their diffuse age.
        names = [f"texture/wrinkles_f_s{i:02}.dds\0".encode() for i in range(1, 5)] + names
        selectors.append(b"LMRN" + struct.pack("<hh", 0, 4) + b"index_age\0\x01\0\0")
    selectors.append(b"NIAM" + struct.pack("<hh", len(names) - 4, 4) + b"index_age\0\x01\0\0")
    check_texture_selectors(path, forms, names, selectors)
    size = 64 if suffix else 256
    check_age_maps(stages, (256, 128) if wrinkles else (size, size))


def check_age_effects():
    # The two head effects share the old MAIN texture with the pattern
    # slider. Every rendering path must also sample the DETA age layer.
    for suffix, variants in (("", ("bump", "flat")), ("_sm", ("far",))):
        effect = read(f"effect/pc_face_age{suffix}.eft")
        implementations = [data for tag, data in chunks(effect, 24) if tag == b"FORM" and data[:4] == b"IMPL"]
        if not implementations or any(b"ATED" not in data for data in implementations):
            raise ValueError("Age texture is missing from a face effect")
        for variant in variants:
            name = f"pixel_program/pc_face_age_{variant}.psh"
            program = read(name)
            code = dict(chunks(program, 24))[b"PEXE"]
            if (name.encode() + b"\0" not in effect or not program.startswith(b"FORM")
                    or not code.startswith(b"\0\x02\xff\xff") or not code.endswith(b"\xff\xff\0\0")):
                raise ValueError(f"Invalid or unreferenced age pixel program {name}")


def check_complexion_age(path, forms, names, selector, species, suffix, dimensions=None):
    # A second texture stage applies age without replacing the complexion.
    stages = [f"texture/pc_{species}_age_s{i:02}{suffix}.dds" for i in range(1, 5)]
    age = b"ATED" + struct.pack("<hh", len(names), 4) + b"index_age\0\x01\0\0"
    check_texture_selectors(path, forms, names + [s.encode() + b"\0" for s in stages], [selector, age])
    effect = f"effect/pc_face_age{suffix}.eft"
    size = 64 if suffix else 256
    height, width = dimensions or (size, size)
    default = check_age_maps(stages, (height, width))
    if (stages[0].encode() + b"\0" not in forms[b"SSHT"] or b"ATED" not in forms[b"SSHT"]
            or effect.encode() + b"\0" not in forms[b"SSHT"].replace(b"\\", b"/")
            or default != b"\x80\x80\x80\xff" * (width * height)):
        raise ValueError(f"Missing age layer or non-neutral default complexion in {path}")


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
    for path, suffix in zip(head_shaders, ("", "_sm")):
        shader = read(path)
        if (head_texture.encode() + b"\0" not in shader
                or b"palette/npc_abyssin.pal\0" not in shader):
            raise ValueError(f"Incorrect Abyssin head material in {path}")
        check_diffuse_age(path, "texture/abyssin_sm.dds" if suffix else head_texture, "abyssin_face", suffix)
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
    required.update(("/private/index_color_skin", "/private/index_color_2", "/private/index_color_hair",
                     "/private/index_age"))
    if set(direct_asset_variables(appearance)) != required:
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


def check_aqualish_shader(stem, part, suffix):
    # Both selectors switch the diffuse texture. Skin also follows the owner
    # into the skin_body proxy on clothing, while eyes are private to the head.
    path = f"shader/{stem}_{part}{suffix}.sht"
    shader = read(path)
    forms = {v[:4]: v[4:] for tag, v in chunks(shader, 24) if tag == b"FORM"}
    slot = b"index_patterns\0\x01" if part == "eye" else b"index_texture_1\0\x00"
    operation = b"NIAM" + struct.pack("<hh", 0, 3) + slot + b"\0\0"
    sex = stem[-1]
    # The spotted male face has a different fur line. Keep the original
    # backing under the sideburns on the two detailed models.
    variants = (1, 2, 1) if part == "sideburn" else (1, 2, 3)
    pattern = {"body": sex + "_0{}_body", "hand": "hand_s0{}"}.get(part, sex + "_head_s0{}")
    names = [f"texture/aqualish_{pattern.format(i)}{suffix}.dds\0".encode() for i in variants]
    if part == "head":
        check_complexion_age(path, forms, names, operation, "aqualish", suffix)
    else:
        check_texture_selectors(path, forms, names, [operation])
    if names[0] not in forms[b"SSHT"]:
        raise ValueError(f"Incorrect Aqualish textures in {path}")
    if (b"palette/npc_skin_aqualish.pal\0" in shader) != (part not in ("eye", "tusk")):
        raise ValueError(f"Incorrect Aqualish skin tint in {path}")
    if (b"index_color_hair\0\x01BEUH" in shader) != (sex == "m" and part in ("head", "sideburn")):
        raise ValueError(f"Incorrect Aqualish fur tint in {path}")


def mesh_controls(mesh):
    shaders = set()
    blends = set()
    for tag, data in chunks(read(mesh), 24):
        if tag == b"FORM" and data[:4] == b"PSDT":
            shaders.add(dict(chunks(data, 4))[b"NAME"][:-1].decode())
        elif tag == b"FORM" and data[:4] == b"BLTS":
            for _, target in chunks(data, 4):
                fields = dict(chunks(target, 4))
                if fields.get(b"POSN"):
                    blends.add(fields[b"INFO"][8:-1].decode())
    return shaders, blends


def player_meshes(appearance, parts=("body", "arms", "head")):
    """Follow a player SAT and inspect each detail level's shaders and morphs."""
    stem = Path(appearance).stem
    sat = dict(chunks(read(appearance), 24))
    for part in parts:
        base = f"appearance/mesh/{stem}_{part}"
        if f"{base}.lmg".encode() not in sat[b"MSGN"].split(b"\0"):
            raise ValueError(f"Missing {part} model for {stem}")
        levels = [v[:-1].decode() for t, v in chunks(read(base + ".lmg"), 24) if t == b"NAME"]
        if levels != [f"{base}_l{i}.mgn" for i in range(4)]:
            raise ValueError(f"Missing mesh detail level for {base}")
        for level, mesh in enumerate(levels):
            suffix = "_sm" if level >= 2 else ""
            found, blends = mesh_controls(mesh)
            yield part, level, suffix, mesh, found, blends


def check_aqualish(gender, appearance):
    male = gender == "male"
    key = f"aqualish_{gender}"
    stem = f"pc_aqualish_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Incorrect Aqualish player appearance for {key}")
    rows = [row for row in table_rows("customization/customization_data") if row[0] == key]
    labels = {"height", "muscle", "weight", "color_skin", "eye_size", "eye_shape", "eye_spacing",
              "color_eyes", "muzzle_width", "muzzle_depth", "brow_height", "cheek_width",
              "tusk_width", "tusk_length", "skin_pattern", "age"}
    labels.update({"color_hair", "fur_length"} if male else {"chest"})
    if len(rows) != len(labels) or {row[3] for row in rows} != labels:
        raise ValueError(f"Missing or duplicate creation or Image Designer controls for {key}")
    selectors = {"color_eyes": "index_patterns", "skin_pattern": "index_texture_1"}
    for row in rows:
        label = row[3]
        kind = "color" if label in ("color_skin", "color_hair", "color_eyes") else "hslider"
        if (row[2] != kind or row[14] or row[6] != (label == "chest")
                or row[11] != (label in ("skin_pattern", "age"))
                or (label in selectors and row[4] != selectors[label])):
            raise ValueError(f"Incorrect Aqualish control {key}/{label}")
    variables = {name for row in rows for name in row[4].split(",") if name}
    private = {"index_patterns", "index_color_hair", "index_age"}
    required = {("/private/" if name in private else "/shared_owner/") + name for name in variables}
    bindings = direct_asset_variables(appearance)
    if len(required) != (28 if male else 26) or set(bindings) != required:
        raise ValueError(f"Appearance variables differ from the controls for {key}")

    # The color picker writes the same three saved indices used by the eye
    # texture selector. Keep both creation and every Image Designer level in range.
    palette = f"pc_eye_aqualish_{gender[0]}"
    path = f"palette/{palette}.pal"
    colors = [row[3] for row in rows if row[1:3] == ["eyes_nose", "color"]]
    if colors != ["color_eyes"] or bindings["/private/index_patterns"] != (path, 0):
        raise ValueError(f"Incorrect Eyes and Nose picker for {key}")
    columns = [row[1:] for row in table_rows("customization/palette_columns") if row[0] == palette]
    swatches = read(path)
    header = struct.pack("<4sI8sIHH", b"RIFF", 28, b"PAL data", 16, 0x300, 3)
    if (columns != [[3, 3] * 7] or len(swatches) != 36 or not swatches.startswith(header)
            or len({swatches[i:i + 3] for i in range(24, 36, 4)}) != 3):
        raise ValueError(f"Expected three distinct Aqualish eye swatches in {path}")

    for part, level, suffix, mesh, found, blends in player_meshes(appearance):
        parts = {"body"} if part != "head" else {"head", "eye", "hand"}
        if male and part == "head" and level < 3:
            parts.add("tusk")
            if level < 2:
                parts.add("sideburn")
        materials = {f"shader/{stem}_{p}{suffix}.sht" for p in parts}
        if "tusk" in parts:
            materials.add("shader/aqualish_hair_sm_hs8.sht" if suffix else "shader/aqualish_hair_hasa21.sht")
        if found != materials:
            raise ValueError(f"Incorrect Aqualish materials in {mesh}: {materials ^ found}")
        # The stock far mesh has no separate fur, muscle, skinny or chest targets.
        body = {"blend_muscle", "blend_skinny", "blend_fat"}
        if part == "head":
            expected = {v for v in variables if v.startswith("blend_") and v != "blend_flat_chest"}
            if level == 3:
                expected -= body | {"blend_chinsize_0", "blend_chinsize_1"}
        elif part == "body":
            expected = {"blend_fat"} if level == 3 else body | (set() if male else {"blend_flat_chest"})
        else:
            expected = set()
        if blends != expected:
            raise ValueError(f"Incorrect Aqualish morphs in {mesh}: {blends ^ expected}")
        if level in (0, 2) and part != "arms":
            for material in parts:
                check_aqualish_shader(stem, material, suffix)


def check_arcona_shader(stem, part, suffix):
    path = f"shader/{stem}_{part}{suffix}.sht"
    forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
    if f"texture/arcona_{part}{suffix}.dds\0".encode() not in forms[b"SSHT"]:
        raise ValueError(f"Missing Arcona skin or eye texture in {path}")
    if part == "head":
        check_diffuse_age(path, f"texture/arcona_head{suffix}.dds", "arcona_face", suffix)
    # The close eye uses the second tint, the distant eye uses the first.
    # Keep both separate from the two skin tints, including on clothing.
    if part == "eye":
        slot = b"NIAM" if suffix else b"BEUH"
        factors = {b"index_color_1\0\0" + slot + b"palette/pc_eye_arcona.pal\0" + struct.pack("<I", 0)}
    else:
        factors = {
            b"index_color_skin\0\0NIAMpalette/npc_skin_arcona.pal\0" + struct.pack("<I", 19),
            b"index_color_pattern\0\0BEUHpalette/pc_arcona_accent.pal\0" + struct.pack("<I", 0),
        }
    if {v for tag, v in chunks(forms[b"TFAC"]) if tag == b"PAL "} != factors:
        raise ValueError(f"Incorrect Arcona color bindings in {path}")


def check_face_controls(key, appearance, panels, palettes, *, complexion=False, extra_controls=None,
                        four_step_textures=(), private=(), eye_color="color_eyes"):
    """Check the slider layout and color pickers in both menus."""
    controls = {
        "muscle": ("body", "hslider", "blend_muscle"),
        "height": ("body", "hslider", ""),
        "weight": ("body", "hslider", "blend_skinny,blend_fat"),
        "age": ("body", "hslider", "index_age"),
        "color_skin": ("body", "color", "index_color_skin"),
        eye_color: ("eyes_nose", "color", "index_color_1"),
    }
    if key.endswith("_female"):
        controls["chest"] = ("body", "hslider", "blend_flat_chest")
    if complexion:
        controls["complexion"] = ("body", "hslider", "index_texture_1")
    if any(name == "index_color_pattern" for name, *_ in palettes):
        controls["color_skin_secondary"] = ("body", "color", "index_color_pattern")
    if extra_controls:
        controls.update(extra_controls)
    facial = set()
    for panel, labels in panels.items():
        for label, name in labels.items():
            pair = [f"blend_{name}_{side}" for side in (0, 1)]
            facial.update(pair)
            controls[label] = (panel, "hslider", ",".join(pair))
    rows = [r for r in table_rows("customization/customization_data") if r[0] == key]
    if len(rows) != len(controls) or {r[3]: (r[1], r[2], r[4]) for r in rows} != controls:
        raise ValueError(f"Incorrect creation or Image Designer controls for {key}")
    # Count all widgets, including the extra skin and marking selectors.
    for (panel, widget), count in Counter((r[1], r[2]) for r in rows).items():
        if count > (2 if widget == "color" else 7):
            raise ValueError(f"Too many {widget} controls for {key}/{panel}")
    selectors = {"index_texture_1", "index_texture", "index_patterns", "index_style_tattoo", "index_age"}
    for row in rows:
        if (row[5] != (row[3] == "height") or row[6] != (row[3] == "chest")
                or row[11] != (row[4] in selectors) or row[14]):
            raise ValueError(f"Incorrect slider or hair setting for {key}/{row[3]}")

    def variable_path(name):
        return ("/private/" if name == "index_age" or name in private else "/shared_owner/") + name

    bindings = direct_asset_variables(appearance, four_step_textures=four_step_textures)
    names = {variable_path(v) for row in rows for v in row[4].split(",") if v}
    if set(bindings) != names:
        raise ValueError(f"Appearance variables differ from the controls for {key}")
    if complexion and bindings["/shared_owner/index_texture_1"] != (None, 0):
        raise ValueError(f"Incorrect default complexion for {key}")
    for variable, palette, default, columns, size in palettes:
        path = f"palette/{palette}.pal"
        settings = [r[1:] for r in table_rows("customization/palette_columns") if r[0] == palette]
        if bindings[variable_path(variable)] != (path, default) or settings != [[columns, size] * 7]:
            raise ValueError(f"Incorrect palette or swatch count for {key}/{variable}")
        if palette.startswith("pc_"):
            data = read(path)
            header = struct.pack("<4sI8sIHH", b"RIFF", 16 + size * 4, b"PAL data", 4 + size * 4, 0x300, size)
            if len(data) != 24 + size * 4 or not data.startswith(header):
                raise ValueError(f"Incorrect palette file {path}")
    return facial


def check_arcona(gender, appearance):
    key = f"arcona_{gender}"
    stem = f"pc_arcona_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Incorrect Arcona player appearance for {key}")
    panels = {
        "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
                      "eye_tilt": "sensor", "brow_height": "brow", "nose_width": "nosewidth",
                      "nose_protrusion": "nosedepth"},
        "face": {"crest_width": "headsize", "crest_height": "ears", "cheek_width": "cheeks",
                 "jaw_width": "jaw", "chin": "chinsize", "mouth_width": "lipwidth", "lip_volume": "lipfullness"},
    }
    facial = check_face_controls(key, appearance, panels, (
        ("index_color_skin", "npc_skin_arcona", 19, 8, 64),
        ("index_color_pattern", "pc_arcona_accent", 0, 4, 32),
        ("index_color_1", "pc_eye_arcona", 0, 16, 256),
    ))

    for part, level, suffix, mesh, materials, blends in player_meshes(appearance):
        parts = {"head", "eye", "hand"} if part == "head" else {"body"}
        if materials != {f"shader/{stem}_{p}{suffix}.sht" for p in parts}:
            raise ValueError(f"Incorrect Arcona materials in {mesh}")
        if level in (0, 2) and part != "arms":
            for material in parts:
                check_arcona_shader(stem, material, suffix)
        body = {"blend_fat"} if level == 3 else {"blend_muscle", "blend_skinny", "blend_fat"}
        if part == "head":
            expected = facial | body if gender == "male" else facial
        elif part == "body":
            expected = body | ({"blend_flat_chest"} if gender == "female" and level < 3 else set())
        else:
            expected = body if gender == "male" and level == 0 else set()
        if blends != expected:
            raise ValueError(f"Incorrect Arcona morphs in {mesh}: {blends ^ expected}")


def check_bith_shader(stem, part, suffix):
    path = f"shader/{stem}_{part}{suffix}.sht"
    forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
    # The eye triangles retain their own original head texture. Only the face
    # switches between the two Bith diffuse maps, with the native map first.
    sex = stem[-1]
    source = "head" if part == "eye" else part
    texture = "bith_body" if sex == "m" and source == "body" else f"bith_{sex}_{source}"
    if f"texture/{texture}_hue{suffix}.dds\0".encode() not in forms[b"SSHT"]:
        raise ValueError(f"Incorrect Bith texture in {path}")
    if (b"TXTR" in forms) != (part == "head"):
        raise ValueError(f"Incorrect Bith complexion material in {path}")
    if part == "head":
        order = "mf" if sex == "m" else "fm"
        maps = [f"texture/bith_{s}_head_hue{suffix}.dds\0".encode() for s in order]
        selector = b"NIAM" + struct.pack("<hh", 0, 2) + b"index_texture_1\0\0\0\0"
        check_complexion_age(path, forms, maps, selector, "bith", suffix)
    secondary = (b"index_color_1\0\0BEUHpalette/hologram_rim.pal\0" + struct.pack("<I", 10)
                 if part == "eye" else
                 b"index_color_pattern\0\0BEUHpalette/npc_dark_trooper_phase2.pal\0" + struct.pack("<I", 0))
    skin = b"index_color_skin\0\0NIAMpalette/npc_species_bith.pal\0" + struct.pack("<I", 0)
    if {v for tag, v in chunks(forms[b"TFAC"]) if tag == b"PAL "} != {skin, secondary}:
        raise ValueError(f"Incorrect Bith color bindings in {path}")


def check_bith(gender, appearance):
    key = f"bith_{gender}"
    stem = f"pc_bith_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Incorrect Bith player appearance for {key}")
    panels = {
        "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
                      "eye_tilt": "sensor", "eye_depth": "nosedepth", "brow_height": "brow",
                      "bridge_width": "nosewidth"},
        "face": {"dome_width": "headsize", "dome_height": "ears", "dome_depth": "chinsize",
                 "cheek_width": "cheeks", "fold_depth": "lipfullness", "mouth_width": "lipwidth",
                 "jaw_width": "jaw"},
    }
    facial = check_face_controls(key, appearance, panels, (
        ("index_color_skin", "npc_species_bith", 0, 8, 32),
        ("index_color_pattern", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_1", "hologram_rim", 10, 4, 16),
    ), complexion=True)
    for part, level, suffix, mesh, materials, blends in player_meshes(appearance):
        parts = {"head", "eye", "hand"} if part == "head" else {"body"}
        if materials != {f"shader/{stem}_{p}{suffix}.sht" for p in parts}:
            raise ValueError(f"Incorrect Bith materials in {mesh}")
        if level in (0, 2) and part != "arms":
            for material in parts:
                check_bith_shader(stem, material, suffix)
        expected = set()
        if part == "head":
            expected.update(facial)
        if part != "arms" and level < 3:
            expected.update(("blend_muscle", "blend_skinny", "blend_fat"))
        if part == "body":
            expected.add("blend_fat")
            if gender == "female" and level < 3:
                expected.add("blend_flat_chest")
        if blends != expected:
            raise ValueError(f"Incorrect Bith morphs in {mesh}: {blends ^ expected}")


BODY_PATTERN_SPECIES = ("gran", "gungan", "iktotchi", "ishi_tib", "kel_dor", "klatooinian")


def player_map_dimensions(species, part, suffix):
    """Return DDS height and width for the model's full or distant texture sheet."""
    if species in ("iktotchi", "kel_dor", "klatooinian") and part == "body":
        return (256, 256) if suffix else (512, 512)
    if species in ("duros", "gotal", "iktotchi", "kel_dor"):
        return (64, 128) if suffix else (256, 512)
    if part == "body" and species in ("gran", "gungan"):
        return (256, 128) if suffix else (512, 256)
    if part == "hands":
        if species in ("ishi_tib", "klatooinian"):
            return (32, 32) if suffix else (64, 64)
        if species == "gran":
            return (64, 64) if suffix else (128, 128)
        return (128, 64) if suffix else (256, 128)
    size = 128 if suffix else (512 if species == "feeorin" else 256)
    return size, size


def check_player_material(species, path, suffix, palettes):
    data = read(path)
    stem = Path(path).stem.removesuffix("_sm")
    part = stem.rsplit("_", 1)[1]
    if species == "kel_dor" and part in ("s01", "s02", "s03"):
        part = stem.split("_")[-2]
        if b"LMRN" in data or b"bump" in data:
            raise ValueError(f"Unexpected bump map on mask in {path}")
        # The lens dye uses MAIN. Opaque alpha would select the undyed HUEB instead.
        if part == "lens" and min(read(f"texture/{stem}.dds")[131::4]) >= 128:
            raise ValueError(f"Lens texture hides the color swatch in {path}")
    if part == "mouth":
        if data[8:12] != b"SSHT":
            raise ValueError(f"Expected uncolored mouth in {path}")
        if species in ("iktotchi", "ishi_tib", "kel_dor", "klatooinian"):
            texture = f"texture/{stem}{suffix}.dds"
            if texture.encode() + b"\0" not in data or not read(texture).startswith(b"DDS "):
                raise ValueError(f"Incorrect mouth texture in {path}")
        return

    forms = {v[:4]: v[4:] for tag, v in chunks(data, 24) if tag == b"FORM"}
    markings = part in ("hair", "horns", "crest") or (species == "gungan" and part == "ears")
    secondary = part in ("crown", "frills") or (species == "ishi_tib" and part == "stalks")
    if part in ("eyes", "lens"):
        slots = {"index_color_1": b"NIAM"}
        if species == "gungan" and (b"LMRN" in forms[b"SSHT"] or b"bump" in forms[b"SSHT"]):
            raise ValueError(f"Unexpected bump map on Gungan eyes in {path}")
    elif species == "kel_dor" and part == "horns":
        slots = {"index_color_tattoo": b"NIAM", "index_color_patterns": b"BEUH"}
    elif markings or part == "mask":
        slots = {"index_color_2": b"NIAM", "index_color_3": b"BEUH"}
    elif part in ("stalks", "crown"):
        slots = {"index_color_skin": b"NIAM", "index_color_0": b"BEUH"}
    elif part == "ears" or (part == "head" and species in ("iktotchi", "ishi_tib", "kel_dor", "klatooinian")):
        slots = {"index_color_skin": b"NIAM", "index_color_4": b"BEUH"}
    elif part in ("beak", "frills"):
        slots = {"index_color_skin": b"NIAM", "index_color_5": b"BEUH"}
    elif part == "fur":
        slots = {"index_color_0": b"NIAM"}
    elif species == "firrerreo":
        slots = {"index_color_skin": b"NIAM"}
        if part == "head":
            slots["index_color_2"] = b"BEUH"  # Hairline and sideburns
    else:
        primary = "index_color_2" if part == "tendrils" else "index_color_skin"
        slots = {primary: b"NIAM", "index_color_pattern": b"BEUH"}
    # The Kel Dor mask reads shared colors. Its wearer's horn colors stay on the head.
    private = {"index_color_4", "index_color_5", "index_color_tattoo", "index_color_patterns"}
    expected = [(b"PAL ", key.encode() + bytes((0, key in private)) + slots[key]
                 + f"palette/{palette}.pal\0".encode() + struct.pack("<i", default))
                for key, palette, default, _, _ in palettes if key in slots]
    if len(expected) != len(slots) or sorted(chunks(forms[b"TFAC"])) != sorted(expected):
        raise ValueError(f"Incorrect player color bindings in {path}")
    for texture in re.findall(rb"texture/pc_[a-z0-9_]+\.dds\0", forms[b"SSHT"]):
        if not read(texture[:-1].decode()).startswith(b"DDS "):
            raise ValueError(f"Invalid texture {texture} in {path}")
    if part == "fur":
        stages = [f"texture/pc_gotal_fur_age_s0{i}.dds" for i in range(2, 5)]
        check_age_maps(stages, (64, 64))
        names = [b"texture/gotal_hair_hue.dds\0"] + [s.encode() + b"\0" for s in stages]
        check_texture_selectors(path, forms, names, [b"NIAM" + struct.pack("<hh", 0, 4) + b"index_age\0\x01\0\0"])
    elif part == "head" or markings or secondary or (species in BODY_PATTERN_SPECIES and part in ("body", "hands")):
        height, width = player_map_dimensions(species, part, suffix)
        texture = stem.replace("_head", "_face").replace("pc_gran_m_body", "pc_gran_body")
        names = [f"texture/{texture}_s0{i}{suffix}.dds" for i in range(1, 5)]
        images = [read(name) for name in names]
        if (len(set(images)) != 4 or names[0].encode() + b"\0" not in forms[b"SSHT"]
                or any(not d.startswith(b"DDS ") or struct.unpack_from("<II", d, 12) != (height, width)
                       for d in images)):
            raise ValueError(f"Missing or repeated textures in {path}")
        paths = [s.encode() + b"\0" for s in names]
        selector = b"NIAM" + struct.pack("<hh", 0, 4)
        if part == "head":
            check_complexion_age(path, forms, paths, selector + b"index_texture_1\0\0\0\0",
                                 species, suffix, (height, width))
        elif secondary:
            check_texture_selectors(path, forms, paths, [selector + b"index_style_tattoo\0\x01\0\0"])
        elif markings and species in BODY_PATTERN_SPECIES:
            check_texture_selectors(path, forms, paths, [selector + b"index_patterns\0\x01\0\0"])
        else:
            check_texture_selectors(path, forms, paths, [selector + b"index_texture\0\0\0\0"])
    elif species in BODY_PATTERN_SPECIES and f"texture/{stem}{suffix}.dds\0".encode() not in forms[b"SSHT"]:
        raise ValueError(f"Missing {part} texture in {path}")


def check_firrerreo_gotal(species, gender, appearance):
    gotal = species == "gotal"
    eyes = {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection", "eye_tilt": "sensor"}
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "lip_volume": "lipfullness",
            "mouth_width": "lipwidth", "chin_length": "chinsize"}
    if gotal:
        eyes.update(eye_depth="nosedepth", brow_height="brow", bridge_width="nosewidth")
        face.update(muzzle_length="noselength", muzzle_depth="nosesize")
        cosmetic = {"head_width": "headsize", "head_height": "head", "horn_length": "ears",
                    "horn_spread": "ear", "horn_thickness": "chin", "beard_length": "beard",
                    "beard_fullness": "lipfulness"}
        colors = {"color_ruff": ("cosmetic", "color", "index_color_0"),
                  "color_horns": ("markings", "color", "index_color_2"),
                  "color_horn_tips": ("markings", "color", "index_color_3")}
        palettes = [
            ("index_color_skin", "npc_character_species_gotal", 1, 8, 64),
            ("index_color_pattern", "pc_arcona_accent", 0, 4, 32),
            ("index_color_1", "pc_arcona_accent", 9, 4, 32),
            ("index_color_2", "npc_togorian", 7, 8, 64),
            ("index_color_3", "pc_arcona_accent", 1, 4, 32),
            ("index_color_0", "npc_character_species_gotal", 1, 8, 64),
        ]
    else:
        eyes.update(nose_protrusion="nosedepth", nose_length="noselength", nose_width="nosewidth")
        face.update(brow_height="brow", ear_size="ears")
        cosmetic = {"head_width": "headsize", "chin_depth": "chin", "nose_tip": "nosesize",
                    "ear_tilt": "ear", "mane_length": "head", "mane_volume": "beard", "mane_sweep": "lipfulness"}
        colors = {"color_hair": ("markings", "color", "index_color_2"),
                  "color_streaks": ("markings", "color", "index_color_3")}
        palettes = [
            ("index_color_skin", "npc_character_species_iktotchi", 5, 8, 64),
            ("index_color_1", "pc_arcona_accent", 6, 4, 32),
            ("index_color_2", "pc_arcona_accent", 0, 4, 32),
            ("index_color_3", "pc_arcona_accent", 24, 4, 32),
        ]
    panels = {"eyes_nose": eyes, "face": face, "cosmetic": cosmetic}
    pattern = "horn_pattern" if gotal else "hair_pattern"
    extras = {**colors, pattern: ("markings", "hslider", "index_texture")}
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras,
                                 four_step_textures=("/shared_owner/index_texture_1", "/shared_owner/index_texture"))
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_gran_gungan(species, gender, appearance):
    gran = species == "gran"
    if species == "gungan" and gender == "male":
        # The load-time migration copies the original skin swatch and drops
        # the fixed white accent. Keep the serialized IDs in sync with it.
        ids = dict(chunks(read("customization/customization_id_manager.iff"), 24))[b"DATA"]
        for number, name in ((2, "/private/index_color_1"), (20, "/shared_owner/index_color_skin"),
                             (34, "/private/index_color_0")):
            if struct.pack("<H", number) + name.encode() + b"\0" not in ids:
                raise ValueError(f"Incorrect saved Gungan color ID for {name}")
    eyes = {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection"}
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "lip_volume": "lipfullness",
            "mouth_width": "lipwidth", "chin_length": "chinsize"}
    cosmetic = {"head_width": "headsize", "head_height": "head", "ear_length": "ears",
                "ear_spread": "ear", "ear_width": "chin"}
    extras = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "color_stalks": ("eyes_nose", "color", "index_color_0"),
        "horn_pattern" if gran else "ear_pattern": ("markings", "hslider", "index_patterns"),
        "color_horns" if gran else "color_ears": ("markings", "color", "index_color_2"),
        "color_horn_tips" if gran else "color_ear_markings": ("markings", "color", "index_color_3"),
    }
    palettes = [
        ("index_color_skin", f"npc_skin_{species}", 0 if gran else 1, 4, 28),
        ("index_color_pattern", "pc_arcona_accent", 0, 4, 32),
        ("index_color_0", "pc_arcona_accent", 0, 4, 32),
        ("index_color_1", "pc_arcona_accent", 3 if gran else 9, 4, 32),
        ("index_color_3", "pc_arcona_accent", 1 if gran else 0, 4, 32),
    ]
    if gran:
        eyes.update(stalk_tilt="sensor", stalk_length="nosedepth", top_eye_height="brow", stalk_thickness="nosewidth")
        face.update(muzzle_length="noselength", muzzle_width="nosesize")
        cosmetic.update(horn_length="beard", horn_spread="lipfulness")
        extras["color_ears"] = ("cosmetic", "color", "index_color_4")
        palettes.extend([("index_color_2", "npc_togorian", 7, 8, 64),
                         ("index_color_4", "pc_arcona_accent", 0, 4, 32)])
    else:
        eyes.update(stalk_length="sensor", stalk_angle="nosedepth", brow_height="brow", snout_width="nosewidth")
        face.update(snout_length="noselength", snout_depth="nosesize")
        cosmetic.update(ear_sweep="beard", ear_tip_curl="lipfulness")
        palettes.append(("index_color_2", "npc_skin_gungan", 1, 4, 28))
    panels = {"eyes_nose": eyes, "face": face, "cosmetic": cosmetic}
    textures = ("/shared_owner/index_texture_1", "/shared_owner/index_texture", "/private/index_patterns")
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=textures,
                                 private=("index_patterns", "index_color_4"))
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_iktotchi_ishi_tib(species, gender, appearance):
    iktotchi = species == "iktotchi"
    eyes = {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
            "eye_tilt": "sensor", "nose_width": "nosewidth"}
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "chin_length": "chinsize"}
    cosmetic = {"head_width": "headsize", "head_height": "head"}
    extras = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "horn_pattern" if iktotchi else "crest_pattern": ("markings", "hslider", "index_patterns"),
        "crown_pattern" if iktotchi else "stalk_pattern": ("markings", "hslider", "index_style_tattoo"),
        "color_horns" if iktotchi else "color_crest": ("markings", "color", "index_color_2"),
        "color_horn_tips" if iktotchi else "color_crest_markings": ("markings", "color", "index_color_3"),
    }
    palettes = [
        ("index_color_pattern", "pc_arcona_accent", 0, 4, 32),
        ("index_color_0", "pc_arcona_accent", 1 if iktotchi else 0, 4, 32),
        ("index_color_1", "pc_arcona_accent", 9 if iktotchi else 13, 4, 32),
        ("index_color_3", "pc_arcona_accent", 1 if iktotchi else 4, 4, 32),
        ("index_color_4", "pc_arcona_accent", 1 if iktotchi else 0, 4, 32),
    ]
    if iktotchi:
        eyes.update(nose_protrusion="nosedepth", brow_height="brow")
        face.update(nose_length="noselength", nose_tip_size="nosesize", mouth_width="lipwidth",
                    lip_volume="lipfullness")
        cosmetic.update(horn_length="ears", horn_spread="ear", horn_thickness="chin", horn_sweep="beard",
                        horn_tip_curl="lipfulness")
        extras["color_crown"] = ("cosmetic", "color", "index_color_0")
        palettes.extend([("index_color_skin", "npc_character_species_iktotchi", 1, 8, 64),
                         ("index_color_2", "npc_togorian", 7, 8, 64)])
    else:
        eyes.update(stalk_length="nosedepth", stalk_height="brow")
        face.update(beak_length="noselength", nose_depth="nosesize", beak_width="lipwidth",
                    beak_depth="lipfullness")
        cosmetic.update(fin_length="ears", fin_spread="ear", chin_spike="chin", crest_length="beard",
                        crest_width="lipfulness")
        extras["color_stalks"] = ("eyes_nose", "color", "index_color_0")
        extras["color_beak"] = ("face", "color", "index_color_5")
        palettes.extend([("index_color_skin", "npc_skin_ishi_tib", 1, 4, 28),
                         ("index_color_2", "npc_skin_ishi_tib", 1, 4, 28),
                         ("index_color_5", "pc_arcona_accent", 8, 4, 32)])
    panels = {"eyes_nose": eyes, "face": face, "cosmetic": cosmetic}
    textures = ("/shared_owner/index_texture_1", "/shared_owner/index_texture",
                "/private/index_patterns", "/private/index_style_tattoo")
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=textures,
                                 private=("index_color_4", "index_color_5", "index_patterns", "index_style_tattoo"))
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_kel_dor_klatooinian(species, gender, appearance):
    kel_dor = species == "kel_dor"
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "chin_length": "chinsize"}
    cosmetic = {"head_width": "headsize", "head_height": "head"}
    extras = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "horn_pattern": ("markings", "hslider", "index_patterns"),
        "frill_pattern" if kel_dor else "crown_pattern": ("markings", "hslider", "index_style_tattoo"),
        "color_horns": ("markings", "color", "index_color_tattoo" if kel_dor else "index_color_2"),
        "color_horn_tips": ("markings", "color", "index_color_patterns" if kel_dor else "index_color_3"),
    }
    palettes = [
        ("index_color_pattern", "pc_arcona_accent", 0, 4, 32),
        ("index_color_1", "pc_arcona_accent", 13 if kel_dor else 16, 4, 32),
        ("index_color_3", "pc_arcona_accent", 5 if kel_dor else 1, 4, 32),
        ("index_color_4", "pc_arcona_accent", 0, 4, 32),
    ]
    private = {"index_color_4", "index_patterns", "index_style_tattoo"}
    if kel_dor:
        eyes = {"lens_size": "eyesize", "lens_shape": "eyeshape", "lens_spacing": "eyedirection",
                "lens_tilt": "sensor", "lens_depth": "nosedepth", "brow_height": "brow", "bridge_width": "nosewidth"}
        face.update(respirator_depth="noselength", bridge_height="nosesize", respirator_width="lipwidth",
                    respirator_height="lipfullness")
        cosmetic.update(horn_height="ears", horn_spread="ear", horn_thickness="chin", tendril_length="beard",
                        tendril_curl="lipfulness")
        extras["color_frills"] = ("cosmetic", "color", "index_color_5")
        # These belong to the player so they persist across mask changes.
        extras["color_mask"] = ("mask", "color", "index_color_2")
        extras["color_mask_trim"] = ("mask", "color", "index_color_3")
        private.update(("index_color_5", "index_color_tattoo", "index_color_patterns"))
        palettes.extend([("index_color_skin", "npc_character_species_kel_dor", 1, 8, 64),
                         ("index_color_2", "pc_arcona_accent", 1, 4, 32),
                         ("index_color_5", "pc_arcona_accent", 1, 4, 32),
                         ("index_color_tattoo", "npc_character_species_kel_dor", 1, 8, 64),
                         ("index_color_patterns", "pc_arcona_accent", 0, 4, 32)])
    else:
        eyes = {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
                "eye_tilt": "sensor", "nose_protrusion": "nosedepth", "brow_height": "brow", "nose_width": "nosewidth"}
        face.update(muzzle_length="noselength", muzzle_width="nosesize", mouth_width="lipwidth",
                    lip_volume="lipfullness")
        cosmetic.update(front_horn_length="ears", rear_horn_length="ear", chin_depth="chin",
                        crown_ridge_height="beard", horn_spread="lipfulness")
        extras["color_crown"] = ("cosmetic", "color", "index_color_0")
        palettes.extend([("index_color_skin", "npc_skin_barada", 0, 4, 28),
                         ("index_color_0", "pc_arcona_accent", 1, 4, 32),
                         ("index_color_2", "npc_togorian", 7, 8, 64)])
    panels = {"eyes_nose": eyes, "face": face, "cosmetic": cosmetic}
    textures = ("/shared_owner/index_texture_1", "/shared_owner/index_texture",
                "/private/index_patterns", "/private/index_style_tattoo")
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=textures, private=private,
                                 eye_color="color_lenses" if kel_dor else "color_eyes")
    check_humanoid_meshes(species, gender, appearance, facial, palettes)
    if kel_dor:
        check_kel_dor_masks(gender, appearance, facial, palettes)


def check_kel_dor_masks(gender, appearance, facial, palettes):
    player = dict(chunks(read(appearance), 24))
    prefix = "pc_kel_dor_f_mask" if gender == "female" else "pc_kel_dor_mask"
    body = b"appearance/skeleton/all_b.skt\0"
    face = f"appearance/skeleton/hum_{gender[0]}_face.skt\0".encode()
    for style in ("base", "s01", "s02", "s03"):
        # The head includes a fallback for characters with an empty hair slot.
        # Equipping any fitted mask must hide that fallback at every distance.
        stem = f"{prefix}_{style}"
        base = f"appearance/mesh/{stem}"
        link = f"{base}.lmg".encode()
        fallback = style == "base"
        if fallback:
            if link not in player[b"MSGN"].split(b"\0"):
                raise ValueError(f"Missing default mask in {appearance}")
        else:
            sat = dict(chunks(read(f"appearance/{stem}.sat"), 24))
            if sat[b"MSGN"] != link + b"\0" or sat[b"SKTI"] != player[b"SKTI"]:
                raise ValueError(f"Incorrect mask attachment for {stem}")
        levels = [v[:-1].decode() for t, v in chunks(read(link.decode()), 24) if t == b"NAME"]
        if levels != [f"{base}_l{i}.mgn" for i in range(4)]:
            raise ValueError(f"Missing mask detail level in {stem}")
        color = "s01" if fallback else style
        expected = {f"shader/pc_kel_dor_{part}_{color}.sht" for part in ("mask", "lens")}
        for path in expected:
            check_player_material("kel_dor", path, "", palettes)
        for level, mesh in enumerate(levels):
            fields = dict(chunks(read(mesh), 24))
            # The mask follows facial joints only at the closest level, like the head.
            if fields[b"SKTM"] != (body + face if level == 0 else body) or mesh_controls(mesh) != (expected, facial):
                raise ValueError(f"Incorrect mask skeleton, morphs or materials for {mesh}")
            zone = fields[b"OZN "].split(b"\0").index(b"pc_kel_dor_mask")
            if fallback:
                valid = fields.get(b"FOZC") == struct.pack("<HH", 1, zone) and b"ZTO " not in fields
            else:
                valid = fields.get(b"ZTO ") == struct.pack("<H", zone) and b"FOZC" not in fields
            if not valid:
                raise ValueError(f"Incorrect fallback mask occlusion in {mesh}")


def check_duros_feeorin(species, gender, appearance):
    key = f"{species}_{gender}"
    duros = species == "duros"
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "lip_volume": "lipfullness", "mouth_width": "lipwidth"}
    if duros:
        face.update(bridge_height="noselength", bridge_depth="nosesize", chin="chinsize")
        cosmetic = {"dome_width": "headsize", "dome_height": "ears", "dome_depth": "chin"}
    else:
        face.update(head_width="headsize", crest_height="head", chin_length="chinsize")
        cosmetic = {"tendril_length": "ears", "tendril_spread": "ear",
                    "tendril_thickness": "noselength", "chin_tendrils": "beard"}
    panels = {
        "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
                      "eye_tilt": "sensor", "eye_depth": "nosedepth", "brow_height": "brow",
                      "bridge_width": "nosewidth"},
        "face": face,
        "cosmetic": cosmetic,
    }
    palettes = [
        ("index_color_skin", "npc_character_species_duros" if duros else "npc_toydarian1", 53 if duros else 34, 8, 64),
        ("index_color_pattern", "pc_arcona_accent", 0 if duros else 2, 4, 32),
        ("index_color_1", "pc_arcona_accent", 8 if duros else 9, 4, 32),
    ]
    if not duros:
        palettes.append(("index_color_2", "npc_toydarian1", 35, 8, 64))
    extra = {} if duros else {"color_tendrils": ("cosmetic", "color", "index_color_2")}
    facial = check_face_controls(key, appearance, panels, palettes, complexion=True, extra_controls=extra,
                                 four_step_textures=("/shared_owner/index_texture_1",))
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_humanoid_meshes(species, gender, appearance, facial, palettes):
    stem = f"pc_{species}_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Incorrect player appearance for {species}_{gender}")
    embedded_hands = species in ("duros", "gotal", "gran", "iktotchi", "ishi_tib", "kel_dor", "klatooinian")
    parts = ("body", "arms", "head") if embedded_hands else ("body", "arms", "hands", "head")
    face = "f_head" if gender == "female" else "head"
    surfaces = {
        "duros": ("head", "eyes", "hands"),
        "feeorin": ("head", "eyes", "tendrils"),
        "firrerreo": (face, "eyes", "mouth", "hair"),
        "gotal": ("head", "eyes", "mouth", "hands", "horns"),
        "gran": ("head", "eyes", "ears", "stalks", "hands", "horns"),
        "gungan": ("head", "eyes", "ears", "stalks", "mouth"),
        "iktotchi": (face, "eyes", "hands", "horns", "crown"),
        "ishi_tib": ("head", "eyes", "hands", "stalks", "beak", "crest", "mouth"),
        "kel_dor": ("head", "eyes", "hands", "horns", "frills", "mouth"),
        "klatooinian": (face, "eyes", "hands", "horns", "crown", "mouth"),
    }[species]
    checked = set()
    for part, level, suffix, mesh, materials, blends in player_meshes(appearance, parts):
        if part == "head":
            expected = {f"shader/pc_{species}_{s}{suffix}.sht" for s in surfaces}
            if species == "gotal" and level < 3:
                expected.add("shader/pc_gotal_fur.sht")
            if species in ("gran", "iktotchi") and level < 2:
                expected.add(f"shader/pc_{species}_mouth.sht")
        else:
            # Clothing resolves skin_body through the SAT basename. The most
            # distant female Feeorin and Gungan hands share the body UV sheet.
            body_uv = species in ("feeorin", "gungan") and level == 3 and gender == "female"
            hand = part == "hands" and not body_uv
            expected = {f"shader/{stem}_{'hands' if hand else 'body'}{suffix}.sht"}
        if materials != expected:
            raise ValueError(f"Incorrect materials in {mesh}: {materials ^ expected}")
        for material in materials - checked:
            check_player_material(species, material, suffix, palettes)
            checked.add(material)
        shapes = set(facial) if part == "head" else set()
        neck_blends = not embedded_hands or (gender == "male" and level < 3)
        if part == "body" or (part == "head" and neck_blends):
            shapes.add("blend_fat")
            if level < 3:
                shapes.update(("blend_muscle", "blend_skinny"))
                if gender == "female" and (part == "body" or species != "gungan"):
                    shapes.add("blend_flat_chest")
        if blends != shapes:
            raise ValueError(f"Incorrect morphs in {mesh}: {shapes ^ blends}")


def check_cerean_female(crown, tail, appearance):
    # The former hairpieces only exist to load earlier characters. The new
    # ponytail is always present and its color is on the character.
    key = "cerean_female"
    owner = f"object/creature/player/shared_{key}.iff"
    if (any(row[1] == owner for row in table_rows("customization/hair_assets_skill_mods"))
            or not dict(table_rows("customization/allow_bald"))[key]
            or ["grooming", 0, 0] not in table_rows("customization/customization_group_shared")):
        raise ValueError("Unexpected Cerean hairstyle requirement or missing Grooming panel")
    for _, data in chunks(read("creation/default_pc_hairstyles.iff"), 24):
        fields = dict(chunks(data, 4))
        if fields[b"NAME"] == owner.encode() + b"\0" and len(fields) != 1:
            raise ValueError("Unexpected female Cerean hair object")
    meshes = dict(chunks(read(appearance), 24))[b"MSGN"].rstrip(b"\0").split(b"\0")
    parts = ("arms", "body", "hands", "head", "tail")
    if sorted(meshes) != sorted(f"appearance/mesh/pc_cerean_f_{part}.lmg".encode() for part in parts):
        raise ValueError("Missing Cerean player mesh")
    for level in range(4):
        suffix = "_sm" if level >= 2 else ""
        path = f"appearance/mesh/pc_cerean_f_tail_l{level}.mgn"
        shader = f"shader/pc_cerean_f_tail{suffix}.sht"
        if mesh_controls(path) != ({shader}, crown | tail):
            raise ValueError(f"Incorrect fitted ponytail in {path}")
        material = read(shader)
        if b"index_color_hair\0\x01NIAMpalette/pc_hair_hum.pal\0" not in material:
            raise ValueError(f"Incorrect dye in {shader}")
        for part in parts[:-1]:
            mesh = read(f"appearance/mesh/pc_cerean_f_{part}_l{level}.mgn")
            if b"shader/hum_f_body" in mesh or b"shader/hum_f_head" in mesh:
                raise ValueError(f"Incorrect Cerean {part} skin at detail {level}")
            if part == "head" and level < 2 and b"texturerenderer/pc_cerean_f_face.trt\0" not in mesh:
                raise ValueError("Missing Cerean face renderer")
    # The normal-map switch alone is invisible on lower graphics settings.
    renderer = read("texturerenderer/pc_cerean_f_face.trt")
    if (b"index_age\0\x04\0\0\0" not in renderer or b"freckles" in renderer
            or b"index_age\0" not in read("shader/pc_cerean_f_face.sht")):
        raise ValueError("Incorrect Cerean face layers")
    textures = [f"texture/pc_cerean_f_face_s{i:02}.dds" for i in range(1, 5)]
    if (b"\0".join(t.replace("/", "\\").encode() for t in textures) not in renderer
            or len({read(t) for t in textures}) != 4):
        raise ValueError("Expected four distinct Cerean age textures")
    for material in [renderer, *(read(f"shader/pc_cerean_f_{part}.sht")
                                  for part in ("body", "body_sm", "head", "head_sm", "face", "face_lod_sm"))]:
        for path in re.findall(rb"(?:texture/pc_cerean_f_|palette/pc_skin_cerean_f)[a-z0-9_]*\.(?:dds|pal)", material.replace(b"\\", b"/")):
            if not read(path.decode()).startswith((b"DDS ", b"RIFF")):
                raise ValueError(f"Missing Cerean appearance resource {path}")


def check_cerean(gender, appearance):
    key = f"cerean_{gender}"
    stem = f"pc_cerean_{gender[0]}"
    female = gender == "female"
    panels = {
        "body": "height muscle weight cranial_height cranial_width color_skin",
        "eyes_nose": "eye_size eye_shape eye_spacing brow_height nose_width nose_length nose_protrusion color_eyes",
        "face": "cheek_width jaw_width chin ears lip_volume mouth_width cerean_age",
    }
    if female:
        panels["body"] += " chest"
        panels["cosmetic"] = "eyeshadow color_eye_shadow color_lip"
        panels["grooming"] = "ponytail_length ponytail_width eyebrows color_hair color_eyebrows"
    else:
        panels["cosmetic"] = ("ponytail_length ponytail_width beard_length beard_fullness moustache_length "
                              "brow_fullness color_hair color_cerean_beard")
    rows = [r for r in table_rows("customization/customization_data") if r[0] == key]
    expected = Counter((panel, name) for panel, names in panels.items() for name in names.split())
    if appearance != f"appearance/{stem}.sat" or Counter((r[1], r[3]) for r in rows) != expected:
        raise ValueError(f"Incorrect appearance or creation and Image Designer controls for {key}")
    bindings = direct_asset_variables(appearance)
    age = next(r for r in rows if r[3] == "cerean_age")
    if (age[4] != "index_age" or not age[11] or age[15:18] != ["face", 12, "physical"]
            or bindings.get("/private/index_age") != (None, 0)):
        raise ValueError(f"Incorrect Age control for {key}")
    required = set()
    head = set()
    for row in rows:
        kind, label, variable = row[2:5]
        if (row[14] or row[6] != (label == "chest")
                or kind != ("color" if label.startswith("color_") else "hslider")):
            raise ValueError(f"Incorrect control type or target for {key}/{label}")
        if row[14] or row[5]:
            continue
        for name in variable.split(","):
            shared = name.startswith("blend_") or name == "index_color_skin"
            required.add(("/shared_owner/" if shared else "/private/") + name)
            if name.startswith("blend_") and label not in ("weight", "muscle", "chest"):
                head.add(name)
    if set(bindings) != required:
        raise ValueError(f"Incorrect customization variables for {key}")
    eye = "/private/index_color_2" if female else "/private/index_color_eye"
    skin = "palette/pc_skin_cerean_f.pal" if female else "palette/pc_skin_hum.pal"
    if (bindings[eye] != ("palette/pc_eye_hum.pal", 1)
            or bindings["/shared_owner/index_color_skin"] != (skin, 0)
            or bindings["/private/index_color_facial_hair"] != ("palette/pc_hair_hum.pal", 0)):
        raise ValueError(f"Incorrect eye, skin or facial hair picker for {key}")
    for suffix in ("", "_sm"):
        if b"index_color_skin\0\0NIAM" + skin.encode() + b"\0" not in read(f"shader/{stem}_body{suffix}.sht"):
            raise ValueError(f"Incorrect clothing skin material for {key}")
    crown = {f"blend_{part}_{side}" for part in ("headsize", "sensor") for side in (0, 1)}
    if female:
        tail = {f"blend_{part}_{side}" for part in ("head", "nosesize") for side in (0, 1)}
        if not tail <= head or bindings["/private/index_color_hair"] != ("palette/pc_hair_hum.pal", 0):
            raise ValueError("Missing Cerean ponytail controls")
        head -= tail
        check_cerean_female(crown, tail, appearance)
    for level in range(4):
        mesh = f"appearance/mesh/{stem}_head_l{level}.mgn"
        shaders, blends = mesh_controls(mesh)
        zones = set(dict(chunks(read(mesh), 24))[b"OZN "].split(b"\0"))
        if not {b"skull", b"face", b"neck", b"l_hand", b"r_hand"} <= zones or not crown <= blends:
            raise ValueError(f"Missing visibility zones or crown shape in {mesh}")
        if level == 0 and not head <= blends:
            raise ValueError(f"Missing morphs in {mesh}: {head - blends}")
        if level < 2 and ("shader/hum_b_eye.sht" if female else "shader/pc_cerean_m_eye.sht") not in shaders:
            raise ValueError(f"Missing independent eye material in {mesh}")
        if not female and f"shader/{stem}_head{'_sm' if level >= 2 else ''}.sht" not in shaders:
            raise ValueError(f"Missing age-enabled material in {mesh}")
    if not female:
        for suffix in ("", "_sm"):
            check_diffuse_age(f"shader/{stem}_head{suffix}.sht", f"texture/cerean_m_head{suffix}.dds",
                              "cerean_m_face", suffix)
        # Saved character colors and the new beard pair depend on these IDs.
        data = dict(chunks(read("customization/customization_id_manager.iff"), 24))[b"DATA"]
        entries = {}
        pos = 0
        while pos < len(data):
            number, = struct.unpack_from("<H", data, pos)
            if number != len(entries) + 1 or number >= 128:
                raise ValueError(f"Nonconsecutive or unencodable customization ID {number}")
            end = data.index(0, pos + 2)
            entries[number] = data[pos + 2:end].decode()
            pos = end + 1
        ids = {1: "private/index_color_2", 2: "private/index_color_1", 20: "shared_owner/index_color_skin",
               31: "private/index_color_facial_hair", 36: "private/index_age", 37: "private/index_style_freckles",
               42: "private/index_color_skin", 50: "private/index_color_hair",
               118: "shared_owner/blend_beard_0", 119: "shared_owner/blend_beard_1"}
        if any(entries.get(k) != "/" + v for k, v in ids.items()):
            raise ValueError("Unexpected Cerean customization IDs")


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


def check_chiss(gender, appearance):
    stem = f"chiss_{gender[0]}"
    original = f"appearance/{stem}.sat"
    # The player SAT shares the original's linked customization records.
    fields = dict(chunks(read("customization/asset_customization_manager.iff"), 24))
    index = dict(struct.iter_unpack("<IH", fields[b"CIDX"]))
    asset = index[filename_crc(original.encode())]
    if (appearance != f"appearance/pc_{stem}.sat" or index.get(filename_crc(appearance.encode())) != asset
            or not any(key == asset and count for key, _, count in struct.iter_unpack("<HHB", fields[b"LIDX"]))):
        raise ValueError(f"Missing linked Chiss customization records for {appearance}")
    head = f"appearance/mesh/pc_{stem}_head"
    meshes = dict(chunks(read(appearance), 24))[b"MSGN"].rstrip(b"\0").decode().split("\0")
    expected = [f"appearance/mesh/{stem}_{part}.lmg" for part in ("arms", "body", "hands")]
    levels = [v[:-1].decode() for t, v in chunks(read(head + ".lmg"), 24) if t == b"NAME"]
    if sorted(meshes) != sorted(expected + [head + ".lmg"]) or levels != [f"{head}_l{i}.mgn" for i in range(4)]:
        raise ValueError(f"Incorrect player head or body meshes for {stem}")
    for suffix in ("", "_sm"):
        body = read(f"shader/pc_{stem}_body{suffix}.sht")
        if f"texture/{stem}_body.dds\0".encode() not in body or b"palette/npc_chiss_skin.pal\0" not in body:
            raise ValueError(f"Incorrect clothing skin shader for {stem}")
    for suffix, used in (("", (0, 2)), ("_lod", (1, 2, 3))):
        face = f"{stem}_face{suffix}"
        path = f"shader/pc_{face}.sht"
        check_diffuse_age(path, f"texture/{face}.dds", face, "", wrinkles=True)
        for level, mesh in enumerate(levels):
            if (path in mesh_controls(mesh)[0]) != (level in used):
                raise ValueError(f"Incorrect Chiss face material in {mesh}")


def check_templates(models):
    lua = SOURCE.parents[1] / "bin/scripts/object/creature/player/humanoid_players.lua"
    players = re.findall(r'^addAppearance\("([a-z0-9_]+)", "(male|female)"\)', lua.read_text(), re.M)
    # These species predate the bulk helper and have their own Lua templates.
    includes = (lua.parent / "serverobjects.lua").read_text()
    for species in ("aqualish", "bith", "chiss"):
        for gender in ("male", "female"):
            key = f"{species}_{gender}"
            registration = (lua.parent / f"{key}.lua").read_text()
            template = f'ObjectTemplates:addTemplate(object_creature_player_{key}, "object/creature/player/{key}.iff")'
            if includes.count(f'includeFile("creature/player/{key}.lua")') != 1 or template not in registration:
                raise ValueError(f"Missing Lua registration for {key}")
            players.append((species, gender))
    if not players or len(players) != len(set(players)):
        raise ValueError("Missing or duplicate Lua player registrations")
    expected = {(name, gender) for name, _ in players for gender in models[name]}
    if set(players) != expected:
        raise ValueError(f"Registered models and Lua differ for {expected ^ set(players)}")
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
    registered_paths = Counter(
        f"object/creature/player/shared_{name}_{gender}.iff".encode()
        for name, genders in models.items() for gender in genders
    )
    bald = dict(table_rows("customization/allow_bald"))
    for name in BODY_PATTERN_SPECIES:
        if models.get(name) != {"male", "female"}:
            raise ValueError(f"Missing male or female player model for {name}")
        allow_bald = 0 if name == "kel_dor" else 1
        if any(bald.get(f"{name}_{gender}") != allow_bald for gender in models[name]):
            raise ValueError(f"Unexpected hair requirement for {name}")
    # Kel Dor use the hair slot for a required mask. Each model has its own
    # three styles, selectable both at creation and by an Image Designer.
    groups = [row for row in table_rows("customization/customization_group_shared") if row[0] == "mask"]
    if groups != [["mask", 0, 1]]:
        raise ValueError("The Kel Dor mask panel must show the style picker")
    masks = {}
    permissions = set()
    for gender in ("male", "female"):
        owner = f"object/creature/player/shared_kel_dor_{gender}.iff"
        paths = []
        for style in ("s01", "s02", "s03"):
            item = f"object/tangible/hair/kel_dor/shared_hair_kel_dor_{gender}_{style}.iff"
            stem = "pc_kel_dor" if gender == "male" else "pc_kel_dor_f"
            appearance = f"appearance/{stem}_mask_{style}.sat"
            if b"appearanceFilename\0\x01" + appearance.encode() + b"\0" not in read(item):
                raise ValueError(f"Incorrect Kel Dor mask appearance for {item}")
            permissions.add((item, owner, 1, 1))
            paths.append(item.encode() + b"\0")
        masks[gender] = [(b"DEFA", paths[0]), (b"ITMS", b"".join(paths))]
    actual = {tuple(row[:4]) for row in table_rows("customization/hair_assets_skill_mods")
              if "/kel_dor/" in row[0] or "/shared_kel_dor_" in row[1]}
    if actual != permissions:
        raise ValueError("Incorrect Kel Dor mask permissions for creation or Image Designer")
    for table, contents in loadouts.items():
        paths = Counter()
        items = {}
        for tag, body in chunks(contents, 24):
            if tag != b"FORM" or body[:4] != b"PTMP":
                continue
            (label, path), *gear = chunks(body, 4)
            if label != b"NAME" or not path.endswith(b"\0"):
                raise ValueError(f"Missing template name in {table}")
            paths[path[:-1]] += 1
            items[Path(path[:-1].decode()).stem] = gear
        if paths != registered_paths:
            raise ValueError(f"Loadout mismatch in {table}: {registered_paths - paths}, {paths - registered_paths}")
        hair = table == "default_pc_hairstyles.iff"
        for gender in ("male", "female"):
            for name in BODY_PATTERN_SPECIES:
                expected = items[f"shared_human_{gender}"]
                if hair:
                    expected = masks[gender] if name == "kel_dor" else []
                if (not hair and not expected) or items[f"shared_{name}_{gender}"] != expected:
                    raise ValueError(f"Incorrect {table} loadout for {name}_{gender}")
    print(f"Verified {len(loadouts)} loadout lists for all {len(registered_paths)} models")
    age_rows = [r for r in table_rows("customization/customization_data") if r[3] == "age" or r[4] == "index_age"]
    body_age = ("arcona", "bith", "duros", "feeorin", "firrerreo", "gotal", *BODY_PATTERN_SPECIES)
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
        if name in body_age or name in ("abyssin", "aqualish", "chiss"):
            panel = "body" if name in body_age else "face"
            rows = [r for r in age_rows if r[0] == key]
            if (len(rows) != 1 or rows[0][1:7] != [panel, "hslider", "age", "index_age", 0, 0]
                    or rows[0][11:18] != [1, 0, 0, 0, "face", 12, "physical"]):
                raise ValueError(f"Incorrect Age setting or Image Designer requirement for {key}")
        if name == "abyssin":
            check_abyssin(gender, appearance.decode())
        elif name == "aqualish":
            check_aqualish(gender, appearance.decode())
        elif name == "arcona":
            check_arcona(gender, appearance.decode())
        elif name == "bith":
            check_bith(gender, appearance.decode())
        elif name == "cerean":
            check_cerean(gender, appearance.decode())
        elif name == "chiss":
            check_chiss(gender, appearance.decode())
        elif name in ("duros", "feeorin"):
            check_duros_feeorin(name, gender, appearance.decode())
        elif name in ("firrerreo", "gotal"):
            check_firrerreo_gotal(name, gender, appearance.decode())
        elif name in ("gran", "gungan"):
            check_gran_gungan(name, gender, appearance.decode())
        elif name in ("iktotchi", "ishi_tib"):
            check_iktotchi_ishi_tib(name, gender, appearance.decode())
        elif name in ("kel_dor", "klatooinian"):
            check_kel_dor_klatooinian(name, gender, appearance.decode())
        assets.update(re.findall(rb"clientdata/player/pc_[a-z0-9_]+\.cdf", template))
        check_crc(shared)
    print(f"{len(players)} patch player templates have distinct appearances and valid CRCs")
    check_player_assets(appearances | assets)


if __name__ == "__main__":
    check_archive()
    check_menu()
    roster = registered_models()
    check_templates(roster)
    check_age_effects()
    check_starting_data(roster)
    check_customization(roster)
