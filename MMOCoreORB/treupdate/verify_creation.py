"""Check the packaged MTG player roster against the menu, Lua and client data."""

import io
import re
import struct
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from build import OUTPUT, SOURCE, collect_files, filename_crc, pack, resource_names, resource_path


def check_archive():
    # The builder is deterministic, including record order and checksums.
    expected = io.BytesIO()
    entries = collect_files(SOURCE)
    pack(expected, entries)
    if OUTPUT.read_bytes() != expected.getvalue():
        raise ValueError(f"{OUTPUT} does not match the patch folder")
    print(f"{len(entries)} packaged resources match the source folder")


def read(name):
    return resource_path(name).read_bytes()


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
        if (row.get("description") != f"@player_species:desc_{name}"
                or row.get("Text") != f"@player_species:name_{name}"):
            raise ValueError(f"Incorrect species name or description for {name}")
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


def table_rows(name, data=None):
    if data is None:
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
            code = kind[:1].lower()
            if code == b"s":
                end = rows.index(0, pos)
                row.append(rows[pos:end].decode("latin1"))
                pos = end + 1
            else:
                fmt = {b"b": "<i", b"i": "<i", b"e": "<i", b"f": "<f"}[code]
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
    torsos = Counter()
    enabled = set(enabled_species())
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
        if (label == "chest" or "blend_flat_chest" in variables.split(",")) and key.rsplit("_", 1)[0] in enabled:
            if (row[1:7] != ["body", "hslider", "chest", "blend_flat_chest", 0, 1]
                    or row[14:] != [0, "body", 9, "physical"]):
                raise ValueError(f"Incorrect Torso slider or Image Designer requirement for {key}")
            torsos[key] += 1
    if scales != Counter(keys):
        raise ValueError("Expected one height control per player model")
    expected = Counter(f"{name}_female" for name in enabled if "female" in models[name])
    if torsos != expected:
        raise ValueError(f"Missing Torso controls {expected - torsos}, unexpected controls {torsos - expected}")
    for key in torsos:
        template = read(f"object/creature/player/shared_{key}.iff")
        sat = template.split(b"appearanceFilename\0\1", 1)[1].split(b"\0", 1)[0].decode()
        base = f"appearance/mesh/{Path(sat).stem}_body"
        if (base + ".lmg").encode() not in dict(chunks(read(sat), 24))[b"MSGN"].split(b"\0"):
            raise ValueError(f"Missing body mesh group on {key}")
        # The first two preview levels share the full mesh. The most distant
        # mesh, like Human's, can omit the torso deformation.
        for mesh in player_mesh_sources(base)[0:3:2]:
            if "blend_flat_chest" not in mesh_controls(mesh)[1]:
                raise ValueError(f"Missing Torso deformation on {mesh}")
    for name in ("pc_ith_f_body_l0", "ith_underwear_top_f_l0", "pc_preview_ith_underwear_top_f_l1",
                 "ith_dress_s02_f_l0", "pc_wke_f_body_l0", "wke_shirt_s01_f_l0",
                 "wke_shirt_s02_f_l0", "wke_shirt_s03_f_l0", "wke_shirt_s04_f_l0"):
        check_torso_shape(f"appearance/mesh/{name}.mgn")
    print(f"Torso sliders and body meshes verified for {len(torsos)} selectable female models")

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


def direct_asset_variables(appearance, *, four_step_textures=(), texture_counts=None, ranges=None):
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
        if ranges and path in ranges:
            bounds = None if palette else struct.unpack_from("<ii", fields[b"IRNG"], (range_id - 1) * 8)
            if (bounds, value) != ranges[path]:
                raise ValueError(f"Unexpected range or default for {appearance}/{path}")
        count = (texture_counts or {}).get(path)
        if path == "/private/index_age" or path in four_step_textures or count:
            count = count or 4
            bounds = None if palette else struct.unpack_from("<ii", fields[b"IRNG"], (range_id - 1) * 8)
            if bounds != (0, count) or value != 0:
                raise ValueError(f"Expected {count} stages starting at zero for {appearance}/{path}")
        variables[path] = (palette, value)
    return variables


# Detail controls on the first 22 custom species. The remaining five already
# have a face-paint selector. Their expanded series are checked separately.
HAND_PATTERN = {"aqualish", "arcona", "duros", "nautolan", "neimoidian", "nikto", "quarren"}
EXTENDED_SERIES = {"abyssin": "ear", "bith": "dome", "firrerreo": "hair", "iktotchi": "horns"}


def detail_controls(key):
    species, gender = key.rsplit("_", 1)
    if species in ("nightsister", "smc", "palliduvan", "togruta", "weequay"):
        return {}
    result = {}

    def add(name, variable, shared=False):
        result[name] = ("/shared_owner/" if shared else "/private/") + "index_" + variable

    add("pattern", "style_hair" if species in ("quarren", "nikto") else "style_beard_2", True)
    add("color_markings", "color_tat")
    if species not in ("nautolan", "neimoidian", "nikto", "quarren", "kel_dor"):
        cerean = species == "cerean"
        add("eye_detail", "style_beard" if cerean else "style_eyebrow", cerean)
    if species in HAND_PATTERN:
        add("hand_pattern", "style_freckles")
    if species in ("aqualish", "gotal") and key != "aqualish_female":
        add("color_wrist_fur", "color_fur")
    if species in ("duros", "neimoidian"):
        add("neck_pattern", "style_beard", True)
        add("color_neck_accent", "color_eyeshadow")
    if species in ("firrerreo", "marauder"):
        add("brow_style", "style_eyeshadow")
        add("color_brow_tint", "color_eyebrow")
    if species in ("firrerreo", "marauder", "nautolan"):
        add("color_lip", "color_lips")
    if species in ("nautolan", "neimoidian"):
        add("eye_rim", "style_eyeshadow")
        add("color_eye_rim", "color_eyebrow")
    if species in ("firrerreo", "marauder", "nautolan", "neimoidian") or key == "cerean_female":
        add("lip_style", "style_hair", True)
    if species in ("kel_dor", "kubaz"):
        add("lens_detail", "style_hair", True)
    if species == "kel_dor":
        add("mask_wear", "style_beard", True)
    if key == "cerean_male":
        add("color_moustache", "color_eyebrow")
    if key == "marauder_male":
        add("beard_pattern", "style_freckles")
    local = {
        "abyssin": {"fur_highlights": "patterns", "color_fur_highlights": "color_fur"},
        "aqualish": {"tusk_tip_pattern": "style_eyeshadow", "color_tusk_tips": "color_patterns"},
        "arcona": {"crest_edge": "patterns", "color_crest_edge": "color_patterns"},
        "cerean": {"tail_streaks": "patterns"},
        "feeorin": {"chin_pattern": "patterns", "color_chin_tendrils": "color_patterns"},
        "gran": {"color_center_eye": "color_eye", "stalk_pattern": "style_eyeshadow"},
        "gungan": {"ear_tip_pattern": "style_eyeshadow", "color_ear_tips": "color_patterns"},
        "ishi_tib": {"beak_pattern": "style_eyeshadow", "fin_pattern": "style_freckles",
                     "color_fin_accent": "color_patterns"},
        "klatooinian": {"color_rear_horns": "color_patterns"},
        "kubaz": {"tip_pattern": "style_eyeshadow"},
        "nikto": {"lip_style": "style_eyeshadow"},
        "quarren": {"rear_fin_pattern": "style_eyeshadow"},
    }
    for name, variable in local.get(species, {}).items():
        add(name, variable)
    return result


def check_details(key, appearance, rows):
    """Match the menus, saved variable ranges and visible material inputs."""
    details = detail_controls(key)
    if not details:
        return {}
    by_name = {r[3]: r for r in rows}
    species = key.rsplit("_", 1)[0]
    sizes = {path: 12 if name == "pattern" else 4 for name, path in details.items()
             if not name.startswith("color_")}
    if species in EXTENDED_SERIES:
        variable = by_name[EXTENDED_SERIES[species].removesuffix("s") + "_pattern"][4]
        sizes[("/shared_owner/" if variable == "index_texture" else "/private/") + variable] = 8
    bindings = direct_asset_variables(appearance, texture_counts=sizes)
    controls = {}
    for name, path in details.items():
        row = by_name.get(name)
        color = name.startswith("color_")
        if (not row or path not in bindings or row[4] != path.split("/")[-1] or row[14]
                or row[2] != ("color" if color else "hslider") or bool(row[11]) == color
                or bool(bindings[path][0]) != color or row[17] != "cosmetic"):
            raise ValueError(f"Invalid detail control {key}/{name}")
        controls[name] = (row[1], row[2], row[4])
    # Wearable masks read shared owner variables. The body and the wearable
    # may reference the same color without duplicating a saved field.
    materials = set()
    for part in ("head", "tail", "goggles"):
        for level in range(4):
            mesh = f"appearance/mesh/{Path(appearance).stem}_{part}_l{level}.mgn"
            if resource_path(mesh).is_file():
                materials.update(mesh_controls(mesh)[0])
    if species == "kel_dor":
        for i in range(1, 4):
            materials.update(f"shader/pc_kel_dor_{part}_s{i:02}.sht" for part in ("lens", "mask"))
    found = set()
    for material in materials:
        if not material.startswith("shader/pc_"):
            continue
        data = read(material)
        if data[8:12] != b"CSHD":
            continue
        forms = {v[:4]: v[4:] for t, v in chunks(data, 24) if t == b"FORM"}
        for tag, field in chunks(forms.get(b"TFAC", b"")):
            if tag != b"PAL ":
                continue
            var, value = field.split(b"\0", 1)
            path = ("/private/" if value[0] else "/shared_owner/") + var.decode()
            if path in details.values() or value[1:5] in DETAIL_LAYERS:
                expected = value[5:-5].decode(), struct.unpack("<i", value[-4:])[0]
                if bindings.get(path) != expected:
                    raise ValueError(f"Material dye differs from {key}/{path} in {material}")
                found.add(path)
        if b"TXTR" not in forms:
            continue
        textures = dict(chunks(forms[b"TXTR"]))
        paths = textures[b"DATA"][2:-1].decode().split("\0")
        layers = []
        end = 0
        for tag, field in chunks(textures[b"FORM"], 4):
            start, count = struct.unpack_from("<HH", field, 4)
            var, flags = field[8:].split(b"\0", 1)
            path = ("/private/" if flags[0] else "/shared_owner/") + var.decode()
            if tag != b"TX1D" or start != end or start + count > len(paths):
                raise ValueError(f"Invalid texture range in {material}")
            end = start + count
            if field[:4] in DETAIL_LAYERS:
                layers.append(field[:4])
                if path not in sizes or paths[start] != "texture/pc_clear_detail.dds":
                    raise ValueError(f"Missing neutral regional pattern in {material}")
            if path in sizes:
                if count != sizes[path] or paths[start].encode() + b"\0" not in forms[b"SSHT"]:
                    raise ValueError(f"Wrong range or first texture for {material}/{path}")
                selected = paths[start:end]
                for texture in selected[1:]:
                    if not read(texture).startswith(b"DDS "):
                        raise ValueError(f"Invalid detail texture {texture}")
                if len(set(selected)) != count:
                    raise ValueError(f"Repeated detail texture in {material}")
                found.add(path)
        if end != len(paths) or end != struct.unpack_from("<H", textures[b"DATA"])[0]:
            raise ValueError(f"Invalid texture count in {material}")
        if layers:
            check_detail_effect(material, forms, layers)
    missing = (set(details.values()) | set(sizes)) - found
    if missing:
        raise ValueError(f"Missing visible detail inputs in {key}: {missing}")
    return controls


DETAIL_LAYERS = (b"1ROC", b"2ROC")


def check_detail_effect(material, forms, layers):
    # Every lighting fallback must draw the same overlays on the base geometry.
    match = re.search(rb"effect[\\/]([a-z0-9_]+\.eft)\0", forms[b"SSHT"])
    if not match or layers != list(DETAIL_LAYERS[:len(layers)]):
        raise ValueError(f"Missing effect or incorrect layer order in {material}")
    path = "effect/" + match[1].decode()
    implementations = [v for t, v in chunks(read(path), 24) if t == b"FORM" and v[:4] == b"IMPL"]
    if not implementations or any(forms[b"SSHT"].count(k) != 2 or forms[b"TFAC"].count(k) != 1 for k in layers):
        raise ValueError(f"Missing dye or texture layer in {material}")
    for impl in implementations:
        passes = [v for t, v in chunks(impl, 16) if t == b"FORM" and v[:4] == b"PASS"]
        if (len(passes) <= len(layers) or len(passes) != dict(chunks(impl, 16))[b"DATA"][0]
                or any(p.count(k) != 2 for p, k in zip(passes[-len(layers):], layers))):
            raise ValueError(f"Incomplete pattern rendering path in {path}")


def base_dyes(forms):
    # The additional regional dyes are independently checked in check_details.
    return [(tag, data) for tag, data in chunks(forms[b"TFAC"])
            if tag != b"PAL " or data.split(b"\0", 1)[1][1:5] not in DETAIL_LAYERS]


def check_texture_selectors(path, forms, names, selectors):
    textures = dict(chunks(forms[b"TXTR"]))
    data = textures[b"DATA"]
    paths = [name + b"\0" for name in data[2:-1].split(b"\0")]
    if (textures[b"FORM"][:4] != b"CUST" or struct.unpack_from("<H", data)[0] != len(paths)
            or data[-1:] != b"\0"):
        raise ValueError(f"Incorrect texture list in {path}")
    # Check the original series at its own offset, even when new options
    # extend an earlier selector and shift subsequent texture offsets.
    fields = list(chunks(textures[b"FORM"], 4))
    if len(fields) < len(selectors):
        raise ValueError(f"Missing texture selectors in {path}")
    expanded = any(Path(path).stem.removesuffix("_sm").endswith("_" + part)
                   and path.startswith(f"shader/pc_{species}_") for species, part in EXTENDED_SERIES.items())
    for i, expected in enumerate(selectors):
        tag, field = fields[i]
        old, size = struct.unpack_from("<HH", expected, 4)
        start, count = struct.unpack_from("<HH", field, 4)
        if (tag != b"TX1D" or field[:4] != expected[:4] or field[8:] != expected[8:]
                or count != (8 if expanded and i == 0 else size)
                or start != old + (4 if expanded and i else 0)
                or paths[start:start + size] != names[old:old + size]):
            raise ValueError(f"Incorrect texture selector {i} in {path}")
    for tag, field in fields[len(selectors):]:
        if tag != b"TX1D" or field[:4] not in (*DETAIL_LAYERS, b"KNIF"):
            raise ValueError(f"Unexpected texture selector in {path}")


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


FACE_PAINT_DYE = b"index_color_tat\0\x01KNIFpalette/pc_tat_zab.pal\0" + struct.pack("<i", 6)


def check_paint_effect(path, forms, effect):
    """Validate the alpha pass without conflating extra regional dyes with the face markings."""
    material = forms[b"SSHT"].replace(b"\\", b"/")
    if (material.count(b"KNIF") != 2 or (b"PAL ", FACE_PAINT_DYE) not in chunks(forms[b"TFAC"])
            or not re.search(rb"effect/" + effect.encode() + rb"(?:_1(?:23?)?d)?\.eft\x00", material)):
        raise ValueError(f"Incorrect face markings or dye in {path}")


def check_ink_effects():
    # Chiss and Cerean retain their original skin, age and normal-map passes.
    # Reuse the original vertex program so the paint follows the same moving face.
    for base in ("h_color2w_specmap_bump", "h_color2w", "a_specmap_bump", "h_spec"):
        name = f"effect/pc_ink_{base}.eft"
        implementations = [v for t, v in chunks(read(name), 24) if t == b"FORM" and v[:4] == b"IMPL"]
        if not implementations:
            raise ValueError(f"Missing face paint implementations in {name}")
        for layer in implementations:
            passes = [p for t, p in chunks(layer, 16) if t == b"FORM" and p[:4] == b"PASS"]
            if (len(passes) < 2 or len(passes) != dict(chunks(layer, 16))[b"DATA"][0]
                    or passes[-1].count(b"KNIF") != 2 or any(b"KNIF" in p for p in passes[:-1])):
                raise ValueError(f"Incorrect face paint passes in {name}")
            def vertex_passes(p):
                return [v for t, v in chunks(p, 16) if t == b"FORM" and v[:4] == b"PVSH"]
            if vertex_passes(passes[0]) != vertex_passes(passes[-1]):
                raise ValueError(f"Face paint position mismatch in {name}")


def check_diffuse_age(path, original, stem, suffix, *, wrinkles=False, complexion=False):
    forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
    check_paint_effect(path, forms, "pc_ink_h_color2w" if suffix else "pc_ink_h_color2w_specmap_bump")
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
    if complexion:
        masks = [f"texture/pc_{stem}_hue_s{i:02}.dds" for i in range(1, 5)]
        check_accent_masks(path, forms, masks, private=True)
        selectors.append(b"BEUH" + struct.pack("<hh", len(names), 4) + b"index_texture_1\0\0\0\0")
        names.extend(name.encode() + b"\0" for name in masks)
    check_texture_selectors(path, forms, names, selectors)
    size = 64 if suffix else 256
    check_age_maps(stages, (256, 128) if wrinkles else (size, size))


def check_age_effects():
    check_ink_effects()
    # The two head effects share the old MAIN texture with the pattern
    # slider. Every rendering path must also sample the DETA age layer.
    for suffix, variants in (("", ("bump", "flat")), ("_sm", ("far",))):
        effect = read(f"effect/pc_face_age{suffix}.eft")
        implementations = [data for tag, data in chunks(effect, 24) if tag == b"FORM" and data[:4] == b"IMPL"]
        if not implementations or any(b"ATED" not in data for data in implementations):
            raise ValueError("Age texture is missing from a face effect")
        # Custom species layer markings over the same geometry.
        # All distance and lighting paths must keep the original age passes.
        painted = read(f"effect/pc_face_paint{suffix}.eft")
        layers = [data for tag, data in chunks(painted, 24) if tag == b"FORM" and data[:4] == b"IMPL"]
        if len(layers) != len(implementations):
            raise ValueError("Missing face paint rendering path")
        for base, layer in zip(implementations, layers):
            original = [p for t, p in chunks(base, 16) if t == b"FORM" and p[:4] == b"PASS"]
            passes = [p for t, p in chunks(layer, 16) if t == b"FORM" and p[:4] == b"PASS"]
            if (passes[:-1] != original or dict(chunks(layer, 16))[b"DATA"][0] != len(passes)
                    or passes[-1].count(b"KNIF") != 2):
                raise ValueError("Missing face paint or altered age pass")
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
    part = Path(path).stem.removesuffix("_sm").rsplit("_", 1)[-1]
    # Keep the separate ear, snout, neck and jaw materials on the age effect.
    if part in ("ear", "ears", "snout", "neck") or (species == "nikto" and part == "cheek"):
        if f"effect/pc_face_age{suffix}.eft\0".encode() not in forms[b"SSHT"].replace(b"\\", b"/"):
            raise ValueError(f"Missing age effect in {path}")
    else:
        check_paint_effect(path, forms, f"pc_face_paint{suffix}")
    size = 64 if suffix else 256
    height, width = dimensions or (size, size)
    default = check_age_maps(stages, (height, width))
    if (stages[0].encode() + b"\0" not in forms[b"SSHT"] or b"ATED" not in forms[b"SSHT"]
            or default != b"\x80\x80\x80\xff" * (width * height)):
        raise ValueError(f"Missing age layer or non-neutral default complexion in {path}")


def player_texture_series(stem, suffix, first, last):
    """Return the texture paths for a selector and reject duplicate player maps."""
    names = [f"texture/{stem}_s{i:02}{suffix}.dds" for i in range(first, last + 1)]
    maps = [read(name) for name in names]
    if len(set(maps)) != len(names) or any(not data.startswith(b"DDS ") for data in maps):
        raise ValueError(f"Invalid or repeated textures for {stem}{suffix}")
    return [name.encode() + b"\0" for name in names]


def check_abyssin(gender, appearance):
    key = f"abyssin_{gender}"
    stem = f"pc_abyssin_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Wrong player appearance for {stem}")
    panels = {
        "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "nose_length": "noselength",
                      "nose_width": "nosewidth", "nose_protrusion": "nosedepth", "brow_height": "brow",
                      "eye_depth": "eyedirection"},
        "face": {"lip_fullness": "lipfullness", "lip_width": "lipwidth", "chin": "chinsize", "jaw": "jaw",
                 "cheeks": "cheeks", "ears": "ears", "chin_depth": "chin"},
        "cosmetic": {"head_width": "headsize", "head_height": "head", "dome_depth": "beard",
                     "ear_tilt": "ear", "brow_depth": "sensor", "cheek_height": "lipfulness",
                     "muzzle_depth": "nosesize"},
    }
    extras = {
        "color_eyes": ("eyes_nose", "color", "index_color_2"),
        "color_hair": ("body", "color", "index_color_hair"),
        "body_pattern": ("body", "hslider", "index_texture"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "ear_pattern": ("markings", "hslider", "index_style_tattoo"),
        "color_skin_secondary": ("markings", "color", "index_color_pattern"),
        "color_ear_accent": ("markings", "color", "index_color_5"),
    }
    palettes = [("index_color_skin", "npc_abyssin", 1, 8, 64)]
    palettes.extend((name, "npc_dark_trooper_phase2", 0, 8, 64)
                    for name in ("index_color_pattern", "index_color_4", "index_color_5"))
    # Clothing renders exposed skin with the wearer's shared palette.
    private = {"index_color_2", "index_color_hair", "index_color_4",
               "index_color_5", "index_style_tattoo"}
    textures = ("/shared_owner/index_texture_1", "/shared_owner/index_texture", "/private/index_style_tattoo")
    facial = check_face_controls(key, appearance, panels, palettes, complexion=True, extra_controls=extras,
                                 four_step_textures=textures, private=private)
    bindings = direct_asset_variables(appearance)
    if (bindings["/private/index_color_2"] != ("palette/pc_eye_hum.pal", 7)
            or bindings["/private/index_color_hair"] != ("palette/pc_skin_wke.pal", 7)):
        raise ValueError(f"Incorrect Abyssin eye or fur palette for {key}")

    # The default complexion and ear maps keep the NGE artwork, including
    # its original distant texture. Both use the same independent age layer.
    head_texture = "texture/pc_abyssin_head.dds"
    if not read(head_texture).startswith(b"DDS "):
        raise ValueError("Invalid Abyssin player head texture")
    shared_skin = b"index_color_skin\0\0NIAMpalette/npc_abyssin.pal\0" + struct.pack("<I", 1)
    for suffix in ("", "_sm"):
        for part in ("body", "head", "ear"):
            body = part == "body"
            shader = f"{stem}_body" if body else f"pc_abyssin_{part}"
            path = f"shader/{shader}{suffix}.sht"
            forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
            if body:
                # Wearables and bare skin share the SAT's body shader.
                first = f"texture/abyssin_body{suffix}.dds"
                series = f"{stem}_body_mark"
                selector = b"index_texture\0\0\0\0"
                accent = b"index_color_pattern\0\0"
            else:
                first = "texture/abyssin_sm.dds" if suffix else head_texture
                series = "pc_abyssin_ear" if part == "ear" else "pc_abyssin_complexion"
                selector = b"index_style_tattoo\0\x01\0\0" if part == "ear" else b"index_texture_1\0\0\0\0"
                accent = b"index_color_5\0\x01" if part == "ear" else b"index_color_4\0\x01"
            names = [first.encode() + b"\0"] + player_texture_series(series, suffix, 2, 4)
            if (names[0] not in forms[b"SSHT"]
                    or shared_skin not in forms[b"TFAC"]
                    or accent + b"BEUHpalette/npc_dark_trooper_phase2.pal\0" not in forms[b"TFAC"]):
                raise ValueError(f"Incorrect Abyssin skin material in {path}")
            operation = b"NIAM" + struct.pack("<hh", 0, 4) + selector
            if body:
                check_texture_selectors(path, forms, names, [operation])
                if not suffix:
                    # Level 1 hands have no tangent indices. They need the
                    # full body maps and dyes with the non-bump effect.
                    hands = read(f"shader/{stem}_hands.sht")
                    sections = {v[:4]: v[4:] for tag, v in chunks(hands, 24) if tag == b"FORM"}
                    if (b"effect\\h_color2_specmap.eft\0" not in sections[b"SSHT"]
                            or names[0] not in sections[b"SSHT"] or b"_sm.dds\0" in hands
                            or any(sections[k] != forms[k] for k in (b"TXTR", b"TFAC"))):
                        raise ValueError(f"Incorrect full-size Abyssin hand material for {stem}")
            else:
                check_complexion_age(path, forms, names, operation, "abyssin", suffix)
    eye_shaders = ("shader/pc_abyssin_eye.sht", "shader/pc_abyssin_eye_sm.sht")
    for path in eye_shaders:
        shader = read(path)
        if path.endswith("_sm.sht"):
            check_eye_detail(path, "abyssin", "pc_abyssin_iris", "_sm")
        else:
            check_eye_detail(path, "pc_abyssin_head", "pc_abyssin_iris")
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
                or (path in fur_shaders and shared_skin not in shader)
                or b"index_color_hair\0\x01" + factor + b"palette/pc_skin_wke.pal\0" not in shader):
            raise ValueError(f"Missing native Abyssin hair tint in {path}")

    # Creation and Image Designer assign the two body pickers in row order.
    colors = [r[3] for r in table_rows("customization/customization_data") if r[:3] == [key, "body", "color"]]
    if colors != ["color_skin", "color_hair"]:
        raise ValueError(f"Incorrect body picker order for {key}")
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
                or not any(server_wearable(item) == "object/tangible/wearables/shirt/shirt_s04.iff"
                           for tag, item in outfit if tag == b"ITEM")):
            raise ValueError("Abyssin male is missing the Human starter outfit")

    sat = dict(chunks(read(appearance), 24))
    if f"appearance/skeleton/hum_{gender[0]}_face.skt\0".encode() not in sat[b"SKTI"]:
        raise ValueError(f"Incorrect face skeleton for {stem}")
    body = {"blend_skinny", "blend_fat", "blend_muscle"}
    for part, level, suffix, mesh, materials, blends in player_meshes(appearance):
        if part == "head":
            expected = set(facial)
            if gender == "male" and level < 3:
                expected.update(body)
            shaders = {f"shader/pc_abyssin_{piece}{suffix}.sht" for piece in ("head", "ear", "eye", "fur")}
            # The hands are attached to the head mesh.
            surface = "hands" if level == 1 else f"body{suffix}"
            shaders.add(f"shader/{stem}_{surface}.sht")
            if level < 3:
                shaders.add(strands)
                # Female Abyssin retain the rear strands only.
                triangles = (120, 72, 36) if gender == "female" else (232, 136, 54)
                for tag, data in chunks(read(mesh), 24):
                    if tag != b"FORM" or data[:4] != b"PSDT" or strands.encode() + b"\0" not in data:
                        continue
                    primitives = next(v for t, v in chunks(data, 4) if t == b"FORM" and v[:4] == b"PRIM")
                    indices = dict(chunks(primitives, 4))[b"ITL "]
                    if struct.unpack_from("<I", indices)[0] != triangles[level]:
                        raise ValueError(f"Incorrect Abyssin hair geometry in {mesh}")
        else:
            shaders = {f"shader/{stem}_body{suffix}.sht"}
            expected = set(body) if part == "body" else set()
            if gender == "female" and part == "body":
                expected.add("blend_flat_chest")
        if blends != expected or materials != shaders:
            raise ValueError(f"Incorrect Abyssin morphs or materials in {mesh}: {blends ^ expected}, {materials ^ shaders}")


def check_eye_detail(path, original, stem, suffix="", *, variable="index_style_eyebrow"):
    """The original texture stays first, followed by three custom alternatives."""
    forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
    first = f"texture/{original}{suffix}.dds\0".encode()
    if first not in forms[b"SSHT"]:
        raise ValueError(f"Incorrect original eye texture in {path}")
    names = [first] + player_texture_series(stem, suffix, 2, 4)
    selector = b"NIAM" + struct.pack("<hh", 0, 4) + variable.encode() + bytes((0, variable == "index_style_eyebrow", 0, 0))
    check_texture_selectors(path, forms, names, [selector])


def check_visor_finish(path, forms, stem, part):
    original = "kubaz_goggles_lens" if part == "lenses" else stem
    variable = "index_style_beard" if part == "mask" else "index_style_hair"
    stages = [read(f"texture/{stem}_finish_{i:02}.dds") for i in range(2, 5)]
    if len(set(stages)) != 3 or any(not stage.startswith(b"DDS ") for stage in stages):
        raise ValueError(f"Invalid or repeated mask finish in {path}")
    if part == "lens" and any(min(stage[131::4]) >= 128 for stage in stages):
        raise ValueError(f"Lens finish hides dye in {path}")
    names = [f"texture/{original}.dds\0".encode()] + [f"texture/{stem}_finish_{i:02}.dds\0".encode() for i in range(2, 5)]
    selector = b"NIAM" + struct.pack("<hh", 0, 4) + variable.encode() + bytes(4)
    check_texture_selectors(path, forms, names, [selector])


def check_aqualish_shader(stem, part, suffix):
    path = f"shader/{stem}_{part}{suffix}.sht"
    forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
    sex = stem[-1]
    # The spotted male pattern retains the native backing beneath the sideburns.
    variants = (1, 2, 1) if part == "sideburn" else (1, 2, 3)
    pattern = {"body": sex + "_0{}_body", "hand": "hand_s0{}"}.get(part, sex + "_head_s0{}")
    names = [f"texture/aqualish_{pattern.format(i)}{suffix}.dds\0".encode() for i in variants]
    skin = b"NIAM" + struct.pack("<hh", 0, 3) + b"index_texture_1\0\0\0\0"
    accent = None
    if part == "eye":
        # Old eye indices 0–2 still resolve to the original Aqualish eyes.
        names += player_texture_series(f"{stem}_eye", suffix, 4, 32)
        eye = b"NIAM" + struct.pack("<hh", 0, 32) + b"index_patterns\0\x01\0\0"
        gloss = player_texture_series("pc_aqualish_gloss", suffix, 1, 4)
        if (gloss[0] not in forms[b"SSHT"] or b"KNIF" not in forms[b"SSHT"]
                or any(read(gloss[0][:-1].decode())[131::4])):
            raise ValueError(f"Aqualish eye gloss changes the original swatches in {path}")
        detail = b"KNIF" + struct.pack("<hh", 32, 4) + b"index_style_eyebrow\0\x01\0\0"
        check_texture_selectors(path, forms, names + gloss, [eye, detail])
    elif part in ("head", "brow"):
        if part == "brow":
            names = player_texture_series(f"{stem}_brow", suffix, 1, 3)
            accent = b"index_color_4\0\x01"
        check_complexion_age(path, forms, names, skin, "aqualish", suffix)
    elif part in ("body", "hand", "tusk"):
        # The original three skin textures occupy DETA. The four independent
        # marking textures occupy MAIN, including on clothing with exposed skin.
        if part == "tusk":
            series = f"{stem}_tusk"
            selector = b"index_style_tattoo\0\x01\0\0"
            accent = b"index_color_5\0\x01"
            if b"index_color_3\0\0NIAMpalette/npc_dark_trooper_phase2.pal\0" not in forms[b"TFAC"]:
                raise ValueError(f"Incorrect Aqualish tusk tint in {path}")
        else:
            series = f"{stem}_{part}_mark"
            selector = b"index_texture\0\0\0\0"
            accent = b"index_color_pattern\0\0"
        operations = [b"NIAM" + struct.pack("<hh", 0, 4) + selector,
                      b"ATED" + struct.pack("<hh", 4, 3) + b"index_texture_1\0\0\0\0"]
        if names[0] not in forms[b"SSHT"] or b"ATED" not in forms[b"SSHT"]:
            raise ValueError(f"Missing Aqualish skin layer in {path}")
        names = player_texture_series(series, suffix, 1, 4) + names
        check_texture_selectors(path, forms, names, operations)
    else:
        check_texture_selectors(path, forms, names, [skin])
    if names[0] not in forms[b"SSHT"]:
        raise ValueError(f"Incorrect Aqualish textures in {path}")
    factors = forms[b"TFAC"]
    if accent and accent + b"BEUHpalette/npc_dark_trooper_phase2.pal\0" not in factors:
        raise ValueError(f"Incorrect Aqualish accent in {path}")
    if (b"index_color_skin\0\0NIAMpalette/npc_skin_aqualish.pal\0" in factors) != (part not in ("eye", "tusk")):
        raise ValueError(f"Incorrect Aqualish skin tint in {path}")
    if (b"index_color_hair\0\x01BEUH" in factors) != (sex == "m" and part in ("head", "sideburn")):
        raise ValueError(f"Incorrect Aqualish fur tint in {path}")


def check_torso_shape(mesh):
    # A single forward bulge moves the sternum just as far as the two sides.
    # Check the actual travel in meters across the reversed -155..155 slider.
    parts = list(chunks(read(mesh), 24))
    positions = dict(parts)[b"POSN"]
    left = center = right = 0.0
    for tag, data in parts:
        if tag != b"FORM" or data[:4] != b"BLTS":
            continue
        for _, target in chunks(data, 4):
            fields = dict(chunks(target, 4))
            if fields[b"INFO"][8:-1] != b"blend_flat_chest":
                continue
            for index, _, _, dz in struct.iter_unpack("<Ifff", fields[b"POSN"]):
                x, _, _ = struct.unpack_from("<fff", positions, index * 12)
                travel = -dz * 310 / 255
                if abs(x) < 0.012:
                    center = max(center, travel)
                elif -0.12 < x < -0.04:
                    left = max(left, travel)
                elif 0.04 < x < 0.12:
                    right = max(right, travel)
    if min(left, right) < max(0.045, center + 0.01):
        raise ValueError(f"Missing independent left and right Torso contours in {mesh}")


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


def player_mesh_sources(base):
    # Preview levels 0 and 1 must point to the same full mesh. Continue
    # checking all four source assets, including the unused medium source.
    sources = [f"{base}_l{i}.mgn" for i in range(4)]
    refs = [v[:-1].decode() for t, v in chunks(read(base + ".lmg"), 24) if t == b"NAME"]
    if refs != [sources[i] for i in (0, 0, 2, 3)]:
        raise ValueError(f"Incorrect full-detail mesh pair or distant levels for {base}")
    return sources


def player_meshes(appearance, parts=("body", "arms", "head")):
    """Follow a player SAT and inspect each source mesh's shaders and morphs."""
    stem = Path(appearance).stem
    sat = dict(chunks(read(appearance), 24))
    for part in parts:
        base = f"appearance/mesh/{stem}_{part}"
        if f"{base}.lmg".encode() not in sat[b"MSGN"].split(b"\0"):
            raise ValueError(f"Missing {part} model for {stem}")
        for level, mesh in enumerate(player_mesh_sources(base)):
            suffix = "_sm" if level >= 2 else ""
            found, blends = mesh_controls(mesh)
            yield part, level, suffix, mesh, found, blends


def check_aqualish(gender, appearance):
    male = gender == "male"
    key = f"aqualish_{gender}"
    stem = f"pc_aqualish_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Incorrect Aqualish player appearance for {key}")
    panels = {
        "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
                      "muzzle_width": "nosewidth", "muzzle_depth": "nosedepth", "eye_tilt": "sensor",
                      "eye_depth": "ear"},
        "face": {"brow_height": "brow", "cheek_width": "cheeks", "tusk_width": "lipwidth",
                 "tusk_length": "lipfullness", "jaw_width": "jaw", "tusk_sweep": "lipfulness",
                 "fur_length" if male else "chin_length": "chinsize"},
        "cosmetic": {"head_width": "headsize", "head_height": "head", "dome_depth": "beard",
                     "cheek_height": "ears", "chin_depth": "chin", "muzzle_length": "noselength",
                     "bridge_width": "nosesize"},
    }
    extras = {
        "skin_pattern": ("body", "hslider", "index_texture_1"),
        "body_pattern": ("body", "hslider", "index_texture"),
        "color_eyes": ("eyes_nose", "color", "index_patterns"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "color_tusks": ("cosmetic", "color", "index_color_3"),
        "tusk_pattern": ("markings", "hslider", "index_style_tattoo"),
        "color_skin_secondary": ("markings", "color", "index_color_pattern"),
        "color_tusk_accent": ("markings", "color", "index_color_5"),
    }
    if male:
        extras["color_hair"] = ("body", "color", "index_color_hair")
    palette = f"pc_eye_aqualish_{gender[0]}"
    palettes = [("index_patterns", palette, 0, 4, 32), ("index_color_skin", "npc_skin_aqualish", 0, 8, 48)]
    palettes.extend((name, "npc_dark_trooper_phase2", 0, 8, 64)
                    for name in ("index_color_pattern", "index_color_3", "index_color_4", "index_color_5"))
    private = {"index_patterns", "index_color_hair", "index_color_4", "index_color_5", "index_style_tattoo"}
    textures = ("/shared_owner/index_texture", "/private/index_style_tattoo")
    facial = check_face_controls(key, appearance, panels, palettes, extra_controls=extras,
                                 four_step_textures=textures, private=private)
    swatches = read(f"palette/{palette}.pal")
    if len({swatches[i:i + 3] for i in range(24, len(swatches), 4)}) != 32:
        raise ValueError(f"Expected 32 distinct Aqualish eye swatches in {palette}")
    if male and direct_asset_variables(appearance)["/private/index_color_hair"] != ("palette/pc_hair_hum.pal", 0):
        raise ValueError("Incorrect Aqualish fur palette")

    for part, level, suffix, mesh, found, blends in player_meshes(appearance):
        parts = {"body"} if part != "head" else {"head", "brow", "eye", "hand", "tusk"}
        fur = male and part == "head" and level < 3
        if fur and level < 2:
            parts.add("sideburn")
        materials = {f"shader/{stem}_{p}{suffix}.sht" for p in parts}
        if fur:
            if level < 2:
                materials.add("shader/pc_aqualish_m_wrist_fur.sht")
            materials.add("shader/aqualish_hair_sm_hs8.sht" if suffix else "shader/aqualish_hair_hasa21.sht")
        if found != materials:
            raise ValueError(f"Incorrect Aqualish materials in {mesh}: {materials ^ found}")
        body = {"blend_muscle", "blend_skinny", "blend_fat"}
        if part == "head":
            expected = set(facial)
            if level < 3:
                expected.update(body)
            elif male:
                # Only the male uses this pair for the fur omitted at the far level.
                expected -= {"blend_chinsize_0", "blend_chinsize_1"}
        elif part == "body":
            expected = {"blend_fat"} if level == 3 else body | (set() if male else {"blend_flat_chest"})
        else:
            expected = set()
        if blends != expected:
            raise ValueError(f"Incorrect Aqualish morphs in {mesh}: {blends ^ expected}")
        if level in (0, 2) and part != "arms":
            for material in parts:
                check_aqualish_shader(stem, material, suffix)


def check_pattern_layers(path, forms, first, stem, suffix, variable, *, age=None, dimensions=None):
    """Keep the original diffuse at index zero and check three additional patterns."""
    names = [f"texture/{first}{suffix}.dds"]
    names.extend(f"texture/{stem}_s0{i}{suffix}.dds" for i in range(2, 5))
    images = [read(name) for name in names if resource_path(name).is_file()]
    if (len(images) < 3 or len(set(images)) != len(images)
            or len({img[12:20] for img in images}) != 1 or any(not img.startswith(b"DDS ") for img in images)
            or names[0].encode() + b"\0" not in forms[b"SSHT"]):
        raise ValueError(f"Incorrect or repeated texture in {path}")
    paths = [name.encode() + b"\0" for name in names]
    private = variable in ("index_style_tattoo", "index_patterns", "index_style_eyebrow")
    selector = b"NIAM" + struct.pack("<hh", 0, 4) + variable.encode() + bytes((0, private, 0, 0))
    if age:
        check_complexion_age(path, forms, paths, selector, age, suffix, dimensions)
    else:
        check_texture_selectors(path, forms, paths, [selector])


def check_arcona_shader(stem, part, suffix):
    path = f"shader/{stem}_{part}{suffix}.sht"
    forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
    if part == "eye":
        if f"texture/arcona_eye{suffix}.dds\0".encode() not in forms[b"SSHT"]:
            raise ValueError(f"Missing Arcona eye texture in {path}")
        check_eye_detail(path, "arcona_eye", "pc_arcona_iris", suffix)
        slot = b"NIAM" if suffix else b"BEUH"
        factors = {b"index_color_1\0\0" + slot + b"palette/pc_eye_arcona.pal\0" + struct.pack("<I", 0)}
    else:
        if part in ("head", "crest"):
            head = part == "head"
            check_pattern_layers(path, forms, "arcona_head", "pc_arcona_complexion" if head else "pc_arcona_crest",
                                 suffix, "index_texture_1" if head else "index_style_tattoo", age="arcona")
            accent = b"index_color_4\0\x01" if head else b"index_color_5\0\x01"
        else:
            check_pattern_layers(path, forms, f"arcona_{part}", f"{stem}_{part}_mark", suffix, "index_texture")
            accent = b"index_color_pattern\0\0"
        factors = {
            b"index_color_skin\0\0NIAMpalette/npc_skin_arcona.pal\0" + struct.pack("<I", 19),
            accent + b"BEUHpalette/pc_arcona_accent.pal\0" + struct.pack("<I", 0),
        }
    if part in ("head", "crest"):
        factors.add(FACE_PAINT_DYE)
    if {v for tag, v in base_dyes(forms) if tag == b"PAL "} != factors:
        raise ValueError(f"Incorrect Arcona color bindings in {path}")


def check_face_controls(key, appearance, panels, palettes, *, complexion=False, extra_controls=None,
                        four_step_textures=(), texture_counts=None, private=(), eye_color="color_eyes", wearable_hair=False):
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
    details = check_details(key, appearance, rows)
    controls.update(details)
    species = key.rsplit("_", 1)[0]
    if species in HAND_PATTERN and key.endswith("_female"):
        label = "skin_pattern" if species == "aqualish" else "complexion"
        controls[label] = ("grooming" if species == "nautolan" else "markings", *controls[label][1:])
    if len(rows) != len(controls) or {r[3]: (r[1], r[2], r[4]) for r in rows} != controls:
        raise ValueError(f"Incorrect creation or Image Designer controls for {key}")
    # Count all widgets, including the extra skin and marking selectors.
    for (panel, widget), count in Counter((r[1], r[2]) for r in rows).items():
        if count > (2 if widget == "color" else 7):
            raise ValueError(f"Too many {widget} controls for {key}/{panel}")
    selectors = {"index_texture_1", "index_texture", "index_patterns", "index_style_tattoo",
                 "index_age", "index_style_beard", "index_style_beard_2", "index_style_eyebrow"}
    selectors.update(var for _, widget, var in details.values() if widget == "hslider")
    detail_paths = detail_controls(key)
    private = set(private) | {path.split("/")[-1] for path in detail_paths.values() if path.startswith("/private/")}
    if species in EXTENDED_SERIES:
        variable = controls[EXTENDED_SERIES[species].removesuffix("s") + "_pattern"][2]
        texture_counts = {**(texture_counts or {}), next(k for k in four_step_textures if k.endswith("/" + variable)): 8}
    selectors.update(path.rsplit("/", 1)[1] for path in texture_counts or ())
    for row in rows:
        if (row[5] != (row[3] == "height") or row[6] != (row[3] == "chest")
                or row[11] != (row[2] == "hslider" and row[4] in selectors)
                or row[14] != (wearable_hair and row[3] in ("color_hair", "color_hair_trim"))):
            raise ValueError(f"Incorrect slider or hair setting for {key}/{row[3]}")

    def variable_path(name):
        return ("/private/" if name == "index_age" or name in private else "/shared_owner/") + name

    bindings = direct_asset_variables(appearance, four_step_textures=four_step_textures, texture_counts=texture_counts)
    # A wearable style owns its dye. Built-in hair uses the player's variables.
    names = {variable_path(v) for row in rows if not row[14] for v in row[4].split(",") if v}
    if set(bindings) != names:
        raise ValueError(f"Appearance variables differ from the controls for {key}")
    if complexion and bindings["/shared_owner/index_texture_1"] != (None, 0):
        raise ValueError(f"Incorrect default complexion for {key}")
    for variable, palette, default, columns, size in palettes:
        path = f"palette/{palette}.pal"
        settings = [r[1:] for r in table_rows("customization/palette_columns") if r[0] == palette]
        # Stock palettes unlock more colors at higher Image Designer tiers.
        tiered = palette in ("pc_skin_hum", "pc_eye_hum", "pc_hair_hum", "pc_lips_hum", "pc_tat_zab", "pc_eye_zab")
        tiers = [columns, size, 16, 96, 16, 128, 16, 160, 16, 192, 16, 224, 16, 256] if tiered else [columns, size] * 7
        if bindings[variable_path(variable)] != (path, default) or settings != [tiers]:
            raise ValueError(f"Incorrect palette or swatch count for {key}/{variable}")
        if (palette.startswith("pc_") and not tiered) or palette in ("npc_skin_nikto", "npc_skin_quarren", "npc_weequay_m"):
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
        "cosmetic": {"crest_depth": "chin", "crest_sweep": "ear", "crest_tip_curl": "lipfulness",
                     "eye_depth": "beard", "nose_length": "noselength", "lower_face_height": "nosesize",
                     "head_height": "head"},
    }
    extra = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "crest_pattern": ("markings", "hslider", "index_style_tattoo"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "color_crest_accent": ("markings", "color", "index_color_5"),
    }
    facial = check_face_controls(key, appearance, panels, (
        ("index_color_skin", "npc_skin_arcona", 19, 8, 64),
        ("index_color_pattern", "pc_arcona_accent", 0, 4, 32),
        ("index_color_1", "pc_eye_arcona", 0, 16, 256),
        ("index_color_4", "pc_arcona_accent", 0, 4, 32),
        ("index_color_5", "pc_arcona_accent", 0, 4, 32),
    ), complexion=True, extra_controls=extra, private=("index_color_4", "index_color_5", "index_style_tattoo"),
        four_step_textures=("/shared_owner/index_texture", "/private/index_style_tattoo", "/shared_owner/index_texture_1"))

    for part, level, suffix, mesh, materials, blends in player_meshes(appearance):
        parts = {"head", "eye", "hand", "crest"} if part == "head" else {"body"}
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
    sex = stem[-1]
    source = "head" if part in ("eye", "dome") else part
    texture = "bith_body" if sex == "m" and source == "body" else f"bith_{sex}_{source}"
    if f"texture/{texture}_hue{suffix}.dds\0".encode() not in forms[b"SSHT"]:
        raise ValueError(f"Incorrect Bith texture in {path}")
    if part == "eye":
        iris = "pc_bith_iris_f" if sex == "f" else "pc_bith_iris"
        check_eye_detail(path, texture + "_hue", iris, suffix)
        secondary = b"index_color_1\0\0BEUHpalette/hologram_rim.pal\0" + struct.pack("<I", 10)
    else:
        if part == "head":
            order = "mf" if sex == "m" else "fm"
            maps = [f"texture/bith_{s}_head_hue{suffix}.dds\0".encode() for s in order]
            maps.extend(player_texture_series(f"{stem}_complexion", suffix, 3, 4))
            selector = b"NIAM" + struct.pack("<hh", 0, 4) + b"index_texture_1\0\0\0\0"
            check_complexion_age(path, forms, maps, selector, "bith", suffix)
            accent = b"index_color_4\0\x01"
        elif part == "dome":
            check_pattern_layers(path, forms, texture + "_hue", "pc_bith_dome", suffix, "index_style_tattoo", age="bith")
            accent = b"index_color_5\0\x01"
        else:
            check_pattern_layers(path, forms, texture + "_hue", f"{stem}_{part}_mark", suffix, "index_texture")
            accent = b"index_color_pattern\0\0"
        secondary = accent + b"BEUHpalette/npc_dark_trooper_phase2.pal\0" + struct.pack("<I", 0)
    skin = b"index_color_skin\0\0NIAMpalette/npc_species_bith.pal\0" + struct.pack("<I", 0)
    factors = {skin, secondary}
    if part in ("head", "dome"):
        factors.add(FACE_PAINT_DYE)
    if {v for tag, v in base_dyes(forms) if tag == b"PAL "} != factors:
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
        "cosmetic": {"dome_slope": "head", "temple_width": "ear", "bridge_height": "noselength",
                     "bridge_depth": "nosesize", "cheek_height": "beard", "chin_length": "chin",
                     "fold_width": "lipfulness"},
    }
    extra = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "dome_pattern": ("markings", "hslider", "index_style_tattoo"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "color_dome_accent": ("markings", "color", "index_color_5"),
    }
    facial = check_face_controls(key, appearance, panels, (
        ("index_color_skin", "npc_species_bith", 0, 8, 32),
        ("index_color_pattern", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_1", "hologram_rim", 10, 4, 16),
        ("index_color_4", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_5", "npc_dark_trooper_phase2", 0, 8, 64),
    ), complexion=True, extra_controls=extra, private=("index_color_4", "index_color_5", "index_style_tattoo"),
        four_step_textures=("/shared_owner/index_texture", "/private/index_style_tattoo", "/shared_owner/index_texture_1"))

    for part, level, suffix, mesh, materials, blends in player_meshes(appearance):
        parts = {"head", "eye", "hand", "dome"} if part == "head" else {"body"}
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


BODY_PATTERN_SPECIES = ("gran", "gungan", "iktotchi", "ishi_tib", "kel_dor", "klatooinian",
                        "kubaz", "marauder", "nautolan", "neimoidian", "nikto", "quarren",
                        "nightsister", "smc", "palliduvan", "togruta", "weequay")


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


def check_extra_markings(species, gender, appearance, panels, palettes, extras, private=()):
    """Check the second marking selector without changing saved hair or horn slots."""
    detail = {
        "duros": "dome", "feeorin": "tendril", "firrerreo": "cheek",
        "gotal": "forehead", "gran": "ear", "gungan": "stalk",
    }[species]
    shared = ["/shared_owner/index_texture_1", "/shared_owner/index_texture"]
    private = set(private) | {"index_style_tattoo", "index_color_4", "index_color_5"}
    if species in ("gran", "gungan"):
        shared.append("/private/index_patterns")
    else:
        # Firrerreo and Gotal already use index_texture for hair and horns.
        key = "index_texture"
        if species in ("firrerreo", "gotal"):
            key = "index_style_beard"
            shared.append("/shared_owner/" + key)
        extras["body_pattern"] = ("body", "hslider", key)
    if species == "firrerreo":
        palettes.append(("index_color_pattern", "npc_dark_trooper_phase2", 0, 8, 64))
    extras[detail + "_pattern"] = ("markings", "hslider", "index_style_tattoo")
    shared.append("/private/index_style_tattoo")
    color = "index_color_5" if species == "gran" else "index_color_4"
    extras["color_face_accent"] = ("face", "color", color)
    accent = ("pc_arcona_accent", 2 if species == "feeorin" else 0, 4, 32)
    face_palette = ("npc_dark_trooper_phase2", 0, 8, 64) if species == "firrerreo" else accent
    palettes.append((color, *face_palette))
    if species in ("duros", "feeorin", "gotal"):
        panel = "cosmetic" if species == "gotal" else "markings"
        extras[f"color_{detail}_accent"] = (panel, "color", "index_color_5")
        palettes.append(("index_color_5", *accent))
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=shared, private=private)
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_new_pattern_material(species, path, forms, part, stem, suffix):
    # Older bodies and hands keep the existing skin and palette at position zero.
    if part in ("body", "hands"):
        original = {
            "duros": "duros_body_hue" if part == "body" else "duros_head_hands_hue",
            "feeorin": stem,
            "firrerreo": f"pc_firrerreo_{part}",
            "gotal": ("gotal_head_hands_hue" if part == "hands" else
                      "gotal_body_hue" if stem == "pc_gotal_m_body" else stem),
        }[species]
        selector = "index_style_beard" if species in ("firrerreo", "gotal") else "index_texture"
        check_pattern_layers(path, forms, original, stem + "_mark", suffix, selector)
    elif part in ("dome", "cheek", "forehead"):
        first = stem + "_s01" if part == "cheek" else f"pc_{species}_face_s01"
        check_pattern_layers(path, forms, first, stem, suffix, "index_style_tattoo",
                             age=species, dimensions=player_map_dimensions(species, "head", suffix))
    else:
        original = "pc_feeorin_face_s01" if part == "tendrils" else stem
        check_pattern_layers(path, forms, original, stem + "_mark", suffix, "index_style_tattoo")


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
    if part == "mouth" and species not in ("marauder", "nikto"):
        if data[8:12] != b"SSHT":
            raise ValueError(f"Expected uncolored mouth in {path}")
        if species in ("iktotchi", "ishi_tib", "kel_dor", "klatooinian", "nautolan", "neimoidian"):
            texture = f"texture/{stem}{suffix}.dds"
            if texture.encode() + b"\0" not in data or not read(texture).startswith(b"DDS "):
                raise ValueError(f"Incorrect mouth texture in {path}")
        return

    forms = {v[:4]: v[4:] for tag, v in chunks(data, 24) if tag == b"FORM"}
    markings = part in ("hair", "horns", "crest") or (species == "gungan" and part == "ears")
    secondary = part in ("crown", "frills") or (species == "ishi_tib" and part == "stalks")
    if stem == "pc_gotal_wrist_fur":
        slots = {"index_color_fur": b"NIAM"}
        palettes = [("index_color_fur", "npc_character_species_gotal", 1, 8, 64)]
    elif stem == "pc_klatooinian_rear_horns":
        slots = {"index_color_patterns": b"NIAM", "index_color_3": b"BEUH"}
        palettes = [*palettes, ("index_color_patterns", "npc_togorian", 7, 8, 64)]
    elif species == "kubaz" and part in ("eyes", "snout", "ears", "tip", "goggles", "lenses"):
        slots = {
            "eyes": {"index_color_eye": b"NIAM"},
            "snout": {"index_color_skin": b"NIAM", "index_color_tattoo": b"BEUH"},
            "ears": {"index_color_skin": b"NIAM", "index_color_patterns": b"BEUH"},
            "tip": {"index_color_skin": b"NIAM", "index_color_5": b"BEUH"},
            "goggles": {"index_color_2": b"NIAM"},
            "lenses": {"index_color_3": b"NIAM"},
        }[part]
    elif species == "marauder" and part in ("cheek", "mouth", "hair", "beard"):
        slots = {
            "cheek": {"index_color_skin": b"NIAM", "index_color_5": b"BEUH"},
            "mouth": {"index_color_skin": b"NIAM"},
            "hair": {"index_color_hair": b"NIAM", "index_color_3": b"BEUH"},
            "beard": {"index_color_facial_hair": b"NIAM"},
        }[part]
    elif species == "nautolan" and part in ("eyes", "tendrils", "tips", "bands"):
        slots = {
            "eyes": {"index_color_eye": b"NIAM"},
            "tendrils": {"index_color_2": b"NIAM", "index_color_3": b"BEUH"},
            "tips": {"index_color_2": b"NIAM", "index_color_5": b"BEUH"},
            "bands": {"index_color_tattoo": b"NIAM", "index_color_patterns": b"BEUH"},
        }[part]
    elif species == "neimoidian" and part in ("eyes", "cheek", "crown", "lips"):
        slots = {
            "eyes": {"index_color_eye": b"NIAM", "index_color_skin": b"BEUH"},
            "cheek": {"index_color_skin": b"NIAM", "index_color_tattoo": b"BEUH"},
            "crown": {"index_color_skin": b"NIAM", "index_color_patterns": b"BEUH"},
            "lips": {"index_color_skin": b"NIAM", "index_color_lips": b"BEUH"},
        }[part]
    elif species in ("nikto", "quarren") and part not in ("head", "body", "hands"):
        # The main and accent dye slots are chosen per surface. Both sides of
        # the Quarren fins share their dyes, but have separate texture layouts.
        main, accent = {
            "eyes": ("eye", "skin"),
            "mouth": ("skin", "lips"),
            "cheek": ("skin", "tattoo"),
            "crown": ("skin", "patterns"),
            "browhorns": ("2", "5"),
            "cheekhorns": ("3", "eyeshadow"),
            "fangs": ("skin", "eyeshadow"),
            "neck": ("skin", "lips"),
            "tendrils": ("2", "3"),
            "tips": ("2", "5"),
            "fins": ("tattoo", "patterns"),
            "rearfins": ("tattoo", "patterns"),
        }[part]
        slots = {f"index_color_{main}": b"NIAM", f"index_color_{accent}": b"BEUH"}
    elif species == "gran" and part == "eye":
        palettes = [*palettes, ("index_color_eye", "pc_arcona_accent", 3, 4, 32)]
        slots = {"index_color_eye": b"NIAM"}
    elif part in ("eyes", "lens"):
        slots = {"index_color_1": b"NIAM"}
        if species == "gungan" and (b"LMRN" in forms[b"SSHT"] or b"bump" in forms[b"SSHT"]):
            raise ValueError(f"Unexpected bump map on Gungan eyes in {path}")
    elif species == "kel_dor" and part == "horns":
        slots = {"index_color_tattoo": b"NIAM", "index_color_patterns": b"BEUH"}
    elif markings or part == "mask":
        slots = {"index_color_2": b"NIAM", "index_color_3": b"BEUH"}
    elif part in ("stalks", "crown"):
        slots = {"index_color_skin": b"NIAM", "index_color_0": b"BEUH"}
    elif part == "head" and species == "firrerreo":
        slots = {"index_color_skin": b"NIAM", "index_color_2": b"BEUH"}  # Hairline and sideburns
    elif part == "head" and species == "gran":
        slots = {"index_color_skin": b"NIAM", "index_color_5": b"BEUH"}
    elif part in ("ears", "head", "cheek"):
        slots = {"index_color_skin": b"NIAM", "index_color_4": b"BEUH"}
    elif part in ("beak", "frills", "dome", "forehead"):
        slots = {"index_color_skin": b"NIAM", "index_color_5": b"BEUH"}
    elif part == "tendrils":
        slots = {"index_color_2": b"NIAM", "index_color_5": b"BEUH"}
    elif part == "fur":
        slots = {"index_color_0": b"NIAM"}
    else:
        slots = {"index_color_skin": b"NIAM", "index_color_pattern": b"BEUH"}
    # Wearable masks and goggles read shared dyes. Built-in hair uses the player's private dyes.
    private = {"index_color_4", "index_color_5", "index_color_tattoo", "index_color_patterns",
               "index_color_fur", "index_color_eye", "index_color_hair", "index_color_facial_hair", "index_color_lips", "index_color_eyeshadow"}
    expected = [(b"PAL ", key.encode() + bytes((0, key in private)) + slots[key]
                 + f"palette/{palette}.pal\0".encode() + struct.pack("<i", default))
                for key, palette, default, _, _ in palettes if key in slots]
    actual = base_dyes(forms)
    if (b"PAL ", FACE_PAINT_DYE) in actual:
        # The independent paint slot is validated with its effect in check_complexion_age.
        actual.remove((b"PAL ", FACE_PAINT_DYE))
    if len(expected) != len(slots) or sorted(actual) != sorted(expected):
        raise ValueError(f"Incorrect player color bindings in {path}")
    for texture in re.findall(rb"texture/pc_[a-z0-9_]+\.dds\0", forms[b"SSHT"]):
        if not read(texture[:-1].decode()).startswith(b"DDS "):
            raise ValueError(f"Invalid texture {texture} in {path}")
    if part in ("eyes", "eye") and species not in ("nautolan", "neimoidian", "nikto", "quarren"):
        original = "pc_gran_eyes" if part == "eye" else stem
        iris = f"pc_{species}_iris"
        if stem == "pc_marauder_f_eyes":
            iris += "_f"
        if species == "kel_dor":
            check_eye_detail(path, original, iris + "_under", suffix, variable="index_style_hair")
        else:
            check_eye_detail(path, original, iris, suffix)
        return
    if part in ("lens", "lenses", "mask"):
        check_visor_finish(path, forms, stem, part)
    if species in ("kubaz", "marauder", "nautolan", "neimoidian", "nikto", "quarren"):
        selector = {"head": "index_texture_1", "body": "index_texture", "hands": "index_texture",
                    "snout": "index_patterns", "hair": "index_patterns",
                    "ears": "index_style_tattoo", "tendrils": "index_patterns", "tips": "index_style_tattoo",
                    "crown": "index_style_tattoo", "bands": "index_style_beard",
                    "browhorns": "index_style_beard", "cheekhorns": "index_style_beard_2",
                    "fins": "index_style_beard", "rearfins": "index_style_beard", "neck": "index_style_beard_2",
                    "cheek": "index_patterns" if species in ("neimoidian", "nikto") else "index_style_tattoo"}.get(part)
        if part == "eyes" and species in ("nautolan", "neimoidian", "nikto", "quarren"):
            selector = "index_style_eyebrow"
            # Eye detail uses a tintable non-bump effect, including on meshes without tangents.
            effect = b"h_envmask.eft" if species == "nautolan" else b"h_color2.eft"
            if b"LMRN" in data or effect + b"\0" not in forms[b"SSHT"]:
                raise ValueError(f"Incorrect eye effect in {path}")
        if selector:
            base = stem.removesuffix("_head") + "_face" if part == "head" else stem
            age = None
            if part in ("head", "snout", "ears", "cheek", "crown"):
                age = stem[3:].rsplit("_", 1)[0] if species == "marauder" else species
            check_pattern_layers(path, forms, base + "_s01", base, suffix, selector, age=age)
        elif part in ("goggles", "lenses"):
            lens = "_lens" if part == "lenses" else ""
            if f"texture/kubaz_goggles{lens}.dds\0".encode() not in forms[b"SSHT"] or b"LMRN" in forms[b"SSHT"]:
                raise ValueError(f"Incorrect goggle texture in {path}")
            # The NPC lens has a palette entry but its reflection effect ignores the dye.
            if lens and b"effect\\h_alpha.eft\0" not in forms[b"SSHT"]:
                raise ValueError(f"Missing tintable lens effect in {path}")
        elif f"texture/{stem}{suffix}.dds\0".encode() not in forms[b"SSHT"]:
            raise ValueError(f"Missing {part} texture in {path}")
    elif part == "fur":
        stages = [f"texture/pc_gotal_fur_age_s0{i}.dds" for i in range(2, 5)]
        check_age_maps(stages, (64, 64))
        names = [b"texture/gotal_hair_hue.dds\0"] + [s.encode() + b"\0" for s in stages]
        check_texture_selectors(path, forms, names, [b"NIAM" + struct.pack("<hh", 0, 4) + b"index_age\0\x01\0\0"])
    elif ((species in ("duros", "feeorin", "firrerreo", "gotal") and part in ("body", "hands"))
          or part in ("tendrils", "dome", "cheek", "forehead")
          or (species, part) in (("gran", "ears"), ("gungan", "stalks"))):
        check_new_pattern_material(species, path, forms, part, stem, suffix)
    elif part == "head" or markings or secondary or (species in BODY_PATTERN_SPECIES and part in ("body", "hands")):
        height, width = player_map_dimensions(species, part, suffix)
        texture = stem.replace("_head", "_face").replace("pc_gran_m_body", "pc_gran_body")
        texture = texture.replace("klatooinian_rear_horns", "klatooinian_horns")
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
    check_extra_markings(species, gender, appearance, panels, palettes, extras)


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
    check_extra_markings(species, gender, appearance, panels, palettes, extras, private=("index_patterns",))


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
        levels = player_mesh_sources(base)
        color = "s01" if fallback else style
        expected = {f"shader/pc_kel_dor_{part}_{color}.sht" for part in ("mask", "lens")}
        for path in expected:
            check_player_material("kel_dor", path, "", palettes)
        for level, mesh in enumerate(levels):
            fields = dict(chunks(read(mesh), 24))
            # Both preview slots use the full source with facial joints.
            if fields[b"SKTM"] != (body + face if level == 0 else body) or mesh_controls(mesh) != (expected, facial):
                raise ValueError(f"Incorrect mask skeleton, morphs or materials for {mesh}")
            zone = fields[b"OZN "].split(b"\0").index(b"pc_kel_dor_mask")
            if fallback:
                valid = fields.get(b"FOZC") == struct.pack("<HH", 1, zone) and b"ZTO " not in fields
            else:
                valid = fields.get(b"ZTO ") == struct.pack("<H", zone) and b"FOZC" not in fields
            if not valid:
                raise ValueError(f"Incorrect fallback mask occlusion in {mesh}")


def check_kubaz_marauder(species, gender, appearance):
    kubaz = species == "kubaz"
    eyes = {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection", "eye_tilt": "sensor"}
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "chin_length": "chinsize"}
    cosmetic = {"head_width": "headsize", "chin_depth": "chin"}
    extras = {"body_pattern": ("body", "hslider", "index_texture"),
              "color_face_accent": ("face", "color", "index_color_4")}
    palettes = [
        ("index_color_pattern", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_4", "npc_dark_trooper_phase2", 0, 8, 64),
    ]
    private = {"index_color_4", "index_color_5", "index_patterns", "index_style_tattoo"}
    if kubaz:
        eyes.update(eye_depth="nosedepth", brow_height="brow", bridge_width="nosewidth")
        face.update(snout_length="noselength", snout_width="nosesize", snout_tip_width="lipwidth",
                    snout_tip_height="lipfullness")
        cosmetic.update(head_height="head", ear_length="ears", ear_spread="ear", snout_curl="beard",
                        snout_angle="lipfulness")
        # Retain the original private eye dye. The wearable only reads the two shared goggle dyes.
        private.update(("index_color_eye", "index_color_tattoo", "index_color_patterns"))
        extras.update(color_eyes=("eyes_nose", "color", "index_color_eye"),
                      color_snout_tip=("cosmetic", "color", "index_color_5"),
                      snout_pattern=("markings", "hslider", "index_patterns"),
                      ear_pattern=("markings", "hslider", "index_style_tattoo"),
                      color_snout_accent=("markings", "color", "index_color_tattoo"),
                      color_ear_accent=("markings", "color", "index_color_patterns"),
                      color_goggle_frame=("mask", "color", "index_color_2"),
                      color_lenses=("mask", "color", "index_color_3"))
        palettes.extend([("index_color_skin", "npc_skin_kubaz", 12, 8, 64),
                         ("index_color_eye", "pc_eye_arcona", 5, 16, 256),
                         ("index_color_2", "pc_arcona_accent", 1, 4, 32),
                         ("index_color_3", "pc_arcona_accent", 24, 4, 32)])
        palettes.extend((key, "npc_dark_trooper_phase2", 0, 8, 64)
                        for key in ("index_color_5", "index_color_tattoo", "index_color_patterns"))
        check_kubaz_goggles(gender, palettes)
    else:
        eyes.update(nose_protrusion="nosedepth", nose_length="noselength", nose_width="nosewidth")
        face.update(brow_height="brow", ear_size="ears", mouth_width="lipwidth", lip_volume="lipfullness")
        cosmetic.update(nose_tip="nosesize", ear_tilt="ear", hair_length="head", hair_volume="beard",
                        hair_sweep="lipfulness")
        private.update(("index_color_hair", "index_color_facial_hair"))
        extras.update(cheek_pattern=("markings", "hslider", "index_style_tattoo"),
                      color_cheek_pattern=("markings", "color", "index_color_5"),
                      hair_pattern=("grooming", "hslider", "index_patterns"),
                      color_hair=("grooming", "color", "index_color_hair"),
                      color_streaks=("grooming", "color", "index_color_3"))
        palettes.extend([("index_color_skin", "pc_skin_hum", 0, 8, 48),
                         ("index_color_1", "pc_eye_hum", 3 if gender == "male" else 18, 4, 32),
                         ("index_color_hair", "pc_hair_hum", 14, 5, 20),
                         ("index_color_3", "pc_arcona_accent", 4, 4, 32),
                         ("index_color_5", "pc_arcona_accent", 14, 4, 32)])
        if gender == "male":
            extras["color_facial_hair"] = ("cosmetic", "color", "index_color_facial_hair")
            palettes.append(("index_color_facial_hair", "pc_hair_hum", 14, 5, 20))
    panels = {"eyes_nose": eyes, "face": face, "cosmetic": cosmetic}
    selectors = ("/shared_owner/index_texture_1", "/shared_owner/index_texture",
                 "/private/index_patterns", "/private/index_style_tattoo")
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=selectors, private=private)
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_kubaz_goggles(gender, palettes):
    stem = f"pc_kubaz_{gender[0]}_goggles"
    sat = dict(chunks(read(f"appearance/{stem}.sat"), 24))
    link = f"appearance/mesh/{stem}.lmg"
    if sat[b"MSGN"] != link.encode() + b"\0" or sat[b"SKTI"] != b"appearance/skeleton/all_b.skt\0\0":
        raise ValueError(f"Incorrect goggles attachment for {stem}")
    levels = player_mesh_sources(f"appearance/mesh/{stem}")
    expected = {"shader/pc_kubaz_goggles.sht", "shader/pc_kubaz_lenses.sht"}
    for path in expected:
        check_player_material("kubaz", path, "", palettes)
    for level, mesh in enumerate(levels):
        blends = {f"blend_{name}_{i}" for name in ("eyedirection", "nosedepth", "brow", "headsize", "head")
                  for i in (0, 1)}
        if gender == "male" and level < 3:
            blends.update(("blend_skinny", "blend_fat", "blend_muscle"))
        if mesh_controls(mesh) != (expected, blends):
            raise ValueError(f"Incorrect goggles materials or fit in {mesh}")


def check_nautolan_neimoidian(species, gender, appearance):
    nautolan = species == "nautolan"
    eyes = {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
            "eye_tilt": "sensor", "eye_depth": "nosedepth", "brow_height": "brow", "bridge_width": "nosewidth"}
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "chin_length": "chinsize",
            "mouth_width": "lipwidth", "lip_volume": "lipfullness"}
    cosmetic = {"head_width": "headsize", "head_height": "head", "chin_depth": "chin"}
    extras = {"body_pattern": ("body", "hslider", "index_texture"),
              "color_face_accent": ("face", "color", "index_color_4"),
              "color_eyes": ("eyes_nose", "color", "index_color_eye"),
              "eye_detail": ("markings", "hslider", "index_style_eyebrow")}
    palettes = [
        ("index_color_skin", f"npc_skin_{species}", 1 if nautolan else 32, 8, 64),
        ("index_color_pattern", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_4", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_eye", "pc_arcona_accent", 3 if nautolan else 9, 4, 32),
        ("index_color_tattoo", "pc_arcona_accent", 6 if nautolan else 2, 4, 32),
        ("index_color_patterns", "pc_arcona_accent", 8 if nautolan else 1, 4, 32),
    ]
    private = {"index_color_4", "index_color_eye", "index_color_tattoo", "index_color_patterns",
               "index_patterns", "index_style_tattoo", "index_style_eyebrow"}
    selectors = ["/shared_owner/index_texture_1", "/shared_owner/index_texture",
                 "/private/index_patterns", "/private/index_style_tattoo", "/private/index_style_eyebrow"]
    if nautolan:
        face.update(nose_length="noselength", nose_tip="nosesize")
        cosmetic.update(tendril_length="ears", tendril_spread="ear", tendril_volume="beard",
                        tendril_sweep="lipfulness")
        extras.update(tendril_pattern=("markings", "hslider", "index_patterns"),
                      tip_pattern=("markings", "hslider", "index_style_tattoo"),
                      color_tendrils=("markings", "color", "index_color_2"),
                      color_tendril_accent=("markings", "color", "index_color_3"),
                      color_tendril_tips=("cosmetic", "color", "index_color_5"),
                      band_pattern=("grooming", "hslider", "index_style_beard"),
                      color_bands=("grooming", "color", "index_color_tattoo"),
                      color_band_trim=("grooming", "color", "index_color_patterns"))
        private.add("index_color_5")
        selectors.append("/shared_owner/index_style_beard")
        palettes.extend([("index_color_2", "npc_skin_nautolan", 1, 8, 64),
                         ("index_color_3", "pc_arcona_accent", 2, 4, 32),
                         ("index_color_5", "pc_arcona_accent", 3, 4, 32)])
    else:
        # The earlier robe's private dye slots must not become skin or eye dyes.
        face.update(muzzle_length="noselength", muzzle_width="nosesize")
        cosmetic.update(crown_height="ears", crown_depth="ear", cheek_height="beard", brow_depth="lipfulness")
        extras.update(color_lip=("face", "color", "index_color_lips"),
                      cheek_pattern=("markings", "hslider", "index_patterns"),
                      crown_pattern=("markings", "hslider", "index_style_tattoo"),
                      color_cheek_pattern=("markings", "color", "index_color_tattoo"),
                      color_crown=("markings", "color", "index_color_patterns"))
        private.add("index_color_lips")
        palettes.append(("index_color_lips", "pc_arcona_accent", 7, 4, 32))
    panels = {"eyes_nose": eyes, "face": face, "cosmetic": cosmetic}
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=selectors, private=private)
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_female_customization(species, appearance):
    """Verify the female-only player heads, dyes and wearable versus built-in hair."""
    palliduvan = species == "palliduvan"
    key = f"{species}_female"
    player = f"pc_{species}_f"
    if appearance != f"appearance/{player}.sat":
        raise ValueError(f"Unexpected appearance for {key}")
    extras = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "complexion": ("body", "hslider", "index_style_beard"),
        "color_eyes": ("eyes_nose", "color", "index_color_eye"),
        "color_eye_shadow": ("eyes_nose", "color", "index_color_eyeshadow"),
        "color_lip": ("face", "color", "index_color_lips"),
        "color_cheek_accent": ("face", "color", "index_color_tattoo"),
        "color_eyebrows": ("cosmetic", "color", "index_color_eyebrow"),
        "color_face_accent": ("cosmetic", "color", "index_color_4"),
        "pattern": ("markings", "hslider", "index_texture_1"),
        "eye_detail": ("markings", "hslider", "index_style_tattoo"),
        "eyeshadow": ("markings", "hslider", "index_style_eyeshadow"),
        "eyebrows": ("markings", "hslider", "index_style_eyebrow"),
        "lip_style": ("markings", "hslider", "index_style_freckles"),
        "cheek_pattern": ("markings", "hslider", "index_patterns"),
        "neck_pattern": ("markings", "hslider", "index_style_beard_2"),
        "color_markings": ("markings", "color", "index_color_tat"),
    }
    clan = species == "smc"
    palettes = [
        ("index_color_skin", "npc_skin_sing_mt_clan" if clan else "npc_skin_nightsister",
         63 if clan else 75 if palliduvan else 24, 16, 256),
        ("index_color_eye", "pc_eye_zab", 10, 4, 20) if clan else ("index_color_eye", "pc_eye_arcona", 13 if palliduvan else 10, 16, 256),
        ("index_color_pattern", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_4", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_lips", "pc_lips_hum", 10, 8, 96),
        ("index_color_eyeshadow", "pc_arcona_accent", 3, 4, 32),
        ("index_color_eyebrow", "pc_hair_hum", 0 if palliduvan else 10, 5, 20),
        ("index_color_tattoo", "pc_arcona_accent", 13, 4, 32),
        ("index_color_tat", "pc_tat_zab", 26 if clan else 6 if palliduvan else 57, 8, 64),
        ("index_color_patterns", "pc_arcona_accent", 2 if palliduvan else 11, 4, 32),
    ]
    if palliduvan:
        panels = {
            "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
                          "eye_tilt": "sensor", "eye_depth": "nosedepth", "brow_height": "brow", "bridge_width": "nosewidth"},
            "face": {"cheek_width": "cheeks", "jaw_width": "jaw", "chin_length": "chinsize", "mouth_width": "lipwidth",
                     "lip_volume": "lipfullness", "nose_length": "noselength", "nose_tip": "nosesize"},
            "cosmetic": {"head_width": "headsize", "head_height": "head", "ear_length": "ears", "ear_spread": "ear",
                         "chin_depth": "chin", "ponytail_length": "beard", "ponytail_volume": "lipfulness"},
        }
        extras.update(color_metal=("markings", "color", "index_color_patterns"),
                      hair_pattern=("grooming", "hslider", "index_style_hair"),
                      color_hair=("grooming", "color", "index_color_hair"),
                      color_hair_tips=("grooming", "color", "index_color_3"))
        palettes.extend([("index_color_hair", "pc_hair_hum", 7, 5, 20),
                         ("index_color_3", "pc_arcona_accent", 6, 4, 32)])
    else:
        panels = {
            "eyes_nose": {"eye_size": "eyesize", "eye_direction": "eyedirection", "nose_length": "noselength",
                          "nose_width": "nosewidth", "nose_protrusion": "nosedepth", "eye_shape": "eyeshape", "eye_spacing": "sensor"},
            "face": {"lip_fullness": "lipfullness", "lip_width": "lipwidth", "chin": "chinsize", "jaw": "jaw",
                     "cheeks": "cheeks", "ears": "ears", "chin_depth": "chin"},
            "cosmetic": {"face_width": "headsize", "face_length": "head", "brow_height": "brow", "nose_tip": "nosesize",
                         "cheek_height": "beard", "ear_spread": "ear", "mouth_height": "lipfulness"},
        }
        extras.update(color_neck_accent=("markings", "color", "index_color_patterns"),
                      color_hair=("hair", "color", "index_color_1"),
                      color_hair_trim=("hair", "color", "index_color_2"))
    private = {"index_color_eye", "index_color_lips", "index_color_eyeshadow", "index_color_eyebrow",
               "index_color_4", "index_color_tat", "index_color_tattoo", "index_color_patterns", "index_color_hair",
               "index_style_eyebrow", "index_style_tattoo", "index_style_eyeshadow", "index_style_freckles",
               "index_texture_1", "index_patterns"}
    counts = {"index_texture_1": 18, "index_style_hair": 8}
    sizes = {("/private/" if name in private else "/shared_owner/") + name: counts.get(name, 4)
             for _, widget, name in extras.values() if widget == "hslider"}
    facial = check_face_controls(key, appearance, panels, palettes, extra_controls=extras, private=private,
                                 texture_counts=sizes, wearable_hair=not palliduvan)
    # Each surface has its own primary selector and up to two dye slots.
    # The five facial regions also read the same age and tattoo arrays.
    painted = {
        "head": ("index_style_beard", "4"), "lips": ("index_style_freckles", "lips"),
        "cheek": ("index_patterns", "tattoo"), "brows": ("index_style_eyebrow", "eyebrow"),
        "eyeshadow": ("index_style_eyeshadow", "eyeshadow"),
    }
    materials = {part: (selector, ("skin", dye)) for part, (selector, dye) in painted.items()}
    materials.update(eyes=("index_style_tattoo", ("eye",)), hands=("index_texture", ("skin", "pattern")),
                     neck=("index_style_beard_2", ("skin", "pattern" if palliduvan else "patterns")))
    if palliduvan:
        metal = ("index_style_hair", ("patterns",))
        materials.update(hair=("index_style_hair", ("hair", "3")), band=metal, antenna=metal,
                         mouth=(None, ()), eyelash=(None, ()))
    head_parts = set(materials)
    parts = ("body", "arms", "head")
    if not palliduvan:
        head_parts.remove("hands")
        parts += ("hands",)
    materials["body"] = ("index_texture", ("skin", "pattern"))
    base = "pc_palliduvan" if palliduvan else player
    for part, level, suffix, mesh, shaders, blends in player_meshes(appearance, parts):
        expected = set()
        if part == "head":
            expected = {f"shader/{base}_{surface}{suffix}.sht" for surface in head_parts}
            if not palliduvan and not level:
                expected.add("shader/nightsister_f_mouth_as8.sht")
        elif part == "hands":
            expected.add(f"shader/{player}_hands{suffix}.sht")
        else:
            expected.add(f"shader/{player}_body{suffix}.sht")
        shapes = set(facial) if part == "head" else set()
        if part == "body":
            shapes.add("blend_fat")
            if level < 3:
                shapes.update(("blend_skinny", "blend_muscle", "blend_flat_chest"))
        if expected != shaders or shapes != blends:
            raise ValueError(f"Incorrect surfaces or shape controls in {mesh}: {expected ^ shaders}, {shapes ^ blends}")
    dyes = {name: (pal, default) for name, pal, default, _, _ in palettes}
    for surface, (selector, colors) in materials.items():
        stem = f"{player if surface == 'body' else base}_{surface}"
        for suffix in ("", "_sm"):
            path = f"shader/{stem}{suffix}.sht"
            data = read(path)
            if not colors:
                texture = "aurra_eyelash" if surface == "eyelash" else "aurra_body"
                if data[8:12] != b"SSHT" or f"texture/{texture}.dds\0".encode() not in data:
                    raise ValueError(f"Unexpected material for {path}")
                continue
            forms = {v[:4]: v[4:] for tag, v in chunks(data, 24) if tag == b"FORM"}
            layers = [(b"NIAM", selector, stem)]
            colors_here = colors
            sigil = not palliduvan and surface == "hands"
            if surface in painted or sigil:
                colors_here = (*colors, "tat")
                if sigil:
                    # Hand ink follows face paint. The effect uses a fixed neutral detail map here.
                    if f"texture/{base}_age_s01{suffix}.dds\0".encode() not in forms[b"SSHT"]:
                        raise ValueError(f"Missing neutral hand detail in {path}")
                    layers.append((b"KNIF", "index_texture_1", base + "_sigil"))
                else:
                    layers += [(b"ATED", "index_age", base + "_age"), (b"KNIF", "index_texture_1", base + "_paint")]
                if f"effect\\pc_face_paint{suffix}.eft\0".encode() not in forms[b"SSHT"]:
                    raise ValueError(f"Missing paint effect in {path}")
            expected = []
            for tag, color in zip((b"NIAM", b"BEUH", b"KNIF"), colors_here):
                name = f"index_color_{color}"
                palette, default = dyes[name]
                expected.append(name.encode() + bytes((0, name in private)) + tag
                                + f"palette/{palette}.pal\0".encode() + struct.pack("<i", default))
            if list(chunks(forms[b"TFAC"])) != [(b"PAL ", item) for item in expected]:
                raise ValueError(f"Incorrect dye slots in {path}")
            names, selectors = [], []
            for tag, variable, texture in layers:
                count = counts.get(variable, 4)
                selectors.append(tag + struct.pack("<hh", len(names), count) + variable.encode()
                                 + bytes((0, variable in private or variable == "index_age", 0, 0)))
                if surface in ("band", "antenna"):
                    # Preserve the metal finish on the four existing ponytail patterns.
                    original = f"texture/{base}_metal{suffix}.dds"
                    images = [original.encode() + b"\0"] * 4 + player_texture_series(base + "_metal", suffix, 5, count)
                    if any(read(original) == read(name[:-1].decode()) for name in images[4:]):
                        raise ValueError(f"Repeated metal finish in {path}")
                elif sigil and tag == b"KNIF":
                    # No sigil on the first twelve face styles.
                    clear, = player_texture_series(texture, suffix, 1, 1)
                    images = [clear] * 12 + player_texture_series(texture, suffix, 13, count)
                    if any(read(clear[:-1].decode())[131::4]) or not all(
                            any(read(name[:-1].decode())[131::4]) for name in images[12:]):
                        raise ValueError(f"Incorrect hand sigils in {path}")
                else:
                    images = player_texture_series(texture, suffix, 1, count)
                if images[0] not in forms[b"SSHT"]:
                    raise ValueError(f"Incorrect default texture in {path}")
                if variable == "index_age":
                    size = 64 if suffix else 256
                    dimensions = (size, size // 2 if palliduvan else size)
                    neutral = check_age_maps([n[:-1].decode() for n in images], dimensions)
                    if neutral != b"\x80\x80\x80\xff" * (dimensions[0] * dimensions[1]):
                        raise ValueError(f"Incorrect default age for {key}")
                names.extend(images)
            check_texture_selectors(path, forms, names, selectors)


def check_nikto_quarren(species, gender, appearance):
    nikto = species == "nikto"
    eyes = {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
            "eye_tilt": "sensor", "eye_depth": "nosedepth", "brow_height": "brow", "bridge_width": "nosewidth"}
    face = {"cheek_width": "cheeks", "jaw_width": "jaw", "chin_length": "chinsize", "mouth_width": "lipwidth"}
    cosmetic = {"head_width": "headsize", "head_height": "head", "chin_depth": "chin"}
    extras = {"body_pattern": ("body", "hslider", "index_texture"),
              "color_face_accent": ("face", "color", "index_color_4"),
              "color_eyes": ("eyes_nose", "color", "index_color_eye"),
              "eye_detail": ("markings", "hslider", "index_style_eyebrow")}
    palette = f"npc_skin_{species}"
    palettes = [
        ("index_color_skin", palette, 0, 8, 64),
        ("index_color_pattern", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_4", "npc_dark_trooper_phase2", 0, 8, 64),
        ("index_color_eye", "pc_eye_arcona", 11 if nikto else 10, 16, 256),
    ]
    if nikto:
        face.update(muzzle_length="noselength", muzzle_width="nosesize", lip_volume="lipfullness")
        cosmetic.update(brow_horn_length="ears", cheek_horn_length="ear", horn_spread="beard", horn_sweep="lipfulness")
        extras.update(color_lip=("face", "color", "index_color_lips"),
                      color_brow_tip=("cosmetic", "color", "index_color_5"),
                      color_cheek_tip=("cosmetic", "color", "index_color_eyeshadow"),
                      cheek_pattern=("markings", "hslider", "index_patterns"),
                      crown_pattern=("markings", "hslider", "index_style_tattoo"),
                      color_cheek_pattern=("markings", "color", "index_color_tattoo"),
                      color_crown=("markings", "color", "index_color_patterns"),
                      brow_horn_pattern=("grooming", "hslider", "index_style_beard"),
                      cheek_horn_pattern=("grooming", "hslider", "index_style_beard_2"),
                      color_brow_horn=("grooming", "color", "index_color_2"),
                      color_cheek_horn=("grooming", "color", "index_color_3"))
        accents = {"lips": 7, "5": 6, "eyeshadow": 6, "tattoo": 6, "patterns": 8, "2": 4, "3": 4}
    else:
        face.update(fin_height="noselength", fin_sweep="nosesize", fin_length="lipfullness")
        cosmetic.update(tendril_length="ears", tendril_spread="ear", tendril_volume="beard", tendril_sweep="lipfulness")
        extras.update(color_neck_accent=("face", "color", "index_color_lips"),
                      color_tendril_tips=("cosmetic", "color", "index_color_5"),
                      color_fang=("cosmetic", "color", "index_color_eyeshadow"),
                      tendril_pattern=("markings", "hslider", "index_patterns"),
                      tip_pattern=("markings", "hslider", "index_style_tattoo"),
                      color_tendrils=("markings", "color", "index_color_2"),
                      color_tendril_accent=("markings", "color", "index_color_3"),
                      fin_pattern=("grooming", "hslider", "index_style_beard"),
                      neck_pattern=("grooming", "hslider", "index_style_beard_2"),
                      color_fin=("grooming", "color", "index_color_tattoo"),
                      color_fin_trim=("grooming", "color", "index_color_patterns"))
        accents = {"lips": 6, "5": 5, "eyeshadow": 4, "patterns": 6, "3": 12}
        palettes.extend([("index_color_tattoo", palette, 0, 8, 64), ("index_color_2", palette, 0, 8, 64)])
    palettes.extend((f"index_color_{name}", "pc_arcona_accent", default, 4, 32) for name, default in accents.items())
    private = {"index_color_4", "index_color_5", "index_color_eye", "index_color_lips", "index_color_eyeshadow",
               "index_color_tattoo", "index_color_patterns", "index_patterns", "index_style_tattoo", "index_style_eyebrow"}
    selectors = ["/shared_owner/index_texture_1", "/shared_owner/index_texture", "/shared_owner/index_style_beard",
                 "/shared_owner/index_style_beard_2", "/private/index_patterns", "/private/index_style_tattoo",
                 "/private/index_style_eyebrow"]
    panels = {"eyes_nose": eyes, "face": face, "cosmetic": cosmetic}
    facial = check_face_controls(f"{species}_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=selectors, private=private)
    check_humanoid_meshes(species, gender, appearance, facial, palettes)


def check_togruta_weequay(species, gender, appearance):
    """Check the player faces, built-in braids and head-tails at every detail level."""
    togruta = species == "togruta"
    female = gender == "female"
    key = f"{species}_{gender}"
    base = f"pc_{species}"
    player = f"{base}_{gender[0]}"
    if appearance != f"appearance/{player}.sat":
        raise ValueError(f"Wrong player appearance for {key}")
    panels = {
        "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_spacing": "eyedirection",
                      "eye_tilt": "sensor", "eye_depth": "nosedepth", "brow_height": "brow", "bridge_width": "nosewidth"},
        "face": {"cheek_width": "cheeks", "jaw_width": "jaw", "chin_length": "chinsize", "mouth_width": "lipwidth",
                 "nose_length": "noselength", "nose_tip_width": "nosesize", "lip_volume": "lipfullness"},
        "cosmetic": {"head_width": "headsize", "head_height": "head", "chin_depth": "chin"},
    }
    # The original Togruta saves use the private marking dye, not the shared slot of the same name.
    ink = "2" if togruta else "tat"
    controls = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "color_eyes": ("eyes_nose", "color", "index_color_eye"),
        "color_eye_shadow": ("eyes_nose", "color", "index_color_eyeshadow"),
        "color_lip": ("face", "color", "index_color_lips"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "complexion": ("markings", "hslider", "index_style_beard"),
        "eye_detail": ("markings", "hslider", "index_style_eyebrow"),
        "eyeshadow": ("markings", "hslider", "index_style_eyeshadow"),
        "lip_style": ("markings", "hslider", "index_style_freckles"),
        "pattern": ("markings", "hslider", "index_texture_1"),
        "neck_pattern": ("markings", "hslider", "index_style_beard_2"),
        "color_neck_accent": ("markings", "color", "index_color_patterns"),
        "color_markings": ("markings", "color", f"index_color_{ink}"),
    }
    white = "npc_dark_trooper_phase2"
    palettes = [
        ("index_color_pattern", white, 0, 8, 64),
        ("index_color_4", white, 0, 8, 64),
        ("index_color_eye", "pc_eye_arcona", 11 if togruta else 12, 16, 256),
    ]
    accents = {"eyeshadow": 3, "lips": 14 if togruta else 7, "patterns": 12 if togruta else 6}
    painted = {"head", "eyeshadow", "lips"}
    materials = {
        "body": ("index_texture", ("skin", "pattern")),
        "hands": ("index_texture" if togruta else "index_style_tattoo", ("skin", "pattern")),
        "head": ("index_style_beard", ("skin", "4")),
        "eyes": ("index_style_eyebrow", ("eye",)),
        "eyeshadow": ("index_style_eyeshadow", ("skin", "eyeshadow")),
        "lips": ("index_style_freckles", ("skin", "lips")),
        "neck": ("index_style_beard_2", ("skin", "patterns")),
    }
    if togruta:
        panels["cosmetic"].update(montral_height="ears", montral_spread="ear")
        panels["grooming"] = {"front_lekku_length": "beard", "rear_lekku_length": "lipfulness"}
        controls.update(montral_pattern=("grooming", "hslider", "index_style_tattoo"),
                        front_lekku_pattern=("grooming", "hslider", "index_patterns"),
                        rear_lekku_pattern=("grooming", "hslider", "index_style_hair"),
                        color_montral_stripes=("cosmetic", "color", "index_color_tattoo"),
                        color_crest_base=("cosmetic", "color", "index_color_tat"),
                        color_front_stripes=("grooming", "color", "index_color_3"),
                        color_rear_stripes=("grooming", "color", "index_color_5"))
        palettes.extend([("index_color_skin", "npc_togruta", 23, 8, 64),
                         ("index_color_2", "npc_togruta", 1, 8, 64),
                         ("index_color_tat", white, 0, 8, 64)])
        accents.update({"tattoo": 27, "3": 27, "5": 27})
        materials.update(montrals=("index_style_tattoo", ("tat", "tattoo")),
                         lekku=("index_patterns", ("2", "3")), back=("index_style_hair", ("2", "5")))
    else:
        panels["cosmetic"].update(braid_length="ears", braid_spread="ear", braid_sweep="beard", ridge_depth="lipfulness")
        controls.update(hand_pattern=("body", "hslider", "index_style_tattoo"),
                        ridge_pattern=("markings", "hslider", "index_patterns"),
                        braid_style=("grooming", "hslider", "index_style_hair"),
                        color_ridges=("cosmetic", "color", "index_color_tattoo"),
                        color_bands=("cosmetic", "color", "index_color_3"),
                        color_hair=("grooming", "color", "index_color_hair"),
                        color_hair_tips=("grooming", "color", "index_color_5"))
        palettes.extend([("index_color_skin", "npc_weequay_m", 6 if female else 1, 8, 64),
                         ("index_color_tat", "pc_tat_zab", 6, 8, 64)])
        accents.update({"tattoo": 6, "hair": 7, "3": 8, "5": 7})
        painted.add("ridges")
        materials["ridges"] = ("index_patterns", ("skin", "tattoo"))
        for part, color in (("hair", "hair"), ("bands", "3"), ("tips", "5")):
            materials[part] = ("index_style_hair", (color,))
    palettes.extend((f"index_color_{n}", "pc_arcona_accent", default, 4, 32) for n, default in accents.items())
    dyes = {name: (pal, default) for name, pal, default, _, _ in palettes}
    private = {"index_texture_1", "index_patterns", "index_age", "index_style_freckles", "index_style_eyebrow",
               "index_style_eyeshadow", "index_style_tattoo"}
    private.update(dyes.keys() - {"index_color_skin", "index_color_pattern", "index_color_3"})
    counts = {"index_texture_1": 18, "index_style_hair": 8 if togruta else 18,
              "index_patterns": 8, "index_style_tattoo": 8}
    sizes = {("/private/" if var in private else "/shared_owner/") + var: counts.get(var, 4)
             for _, kind, var in controls.values() if kind == "hslider"}
    facial = check_face_controls(key, appearance, panels, palettes, extra_controls=controls,
                                 texture_counts=sizes, private=private)

    def stem(part):
        if part == "body" or (not togruta and female and part not in ("eyes", "mouth")):
            return f"{player}_{part}"
        return f"{base}_{part}"

    for part, level, suffix, mesh, shaders, blends in player_meshes(appearance):
        head = part == "head"
        parts = (set(materials) - {"body"}) | {"mouth"} if head else {"body"}
        expected = {f"shader/{stem(p)}{suffix}.sht" for p in parts}
        shapes = set(facial) if head else set()
        # Togruta head-tails follow body shape changes at the shoulders and chest.
        if part == "body" or (head and (togruta or (not female and level < 3))):
            shapes.add("blend_fat")
            if level < 3:
                shapes.update(("blend_skinny", "blend_muscle"))
                if female:
                    shapes.add("blend_flat_chest")
        if expected != shaders or shapes != blends:
            raise ValueError(f"Incorrect surfaces or shape controls in {mesh}: {expected ^ shaders}, {shapes ^ blends}")

    for suffix in ("", "_sm"):
        mouth = read(f"shader/{stem('mouth')}{suffix}.sht")
        texture = "togruta_f_mouth" if togruta else f"pc_weequay_mouth{suffix}"
        if mouth[8:12] != b"SSHT" or f"texture/{texture}.dds\0".encode() not in mouth:
            raise ValueError(f"Incorrect mouth texture for {key}")
        for part, (selector, colors) in materials.items():
            path = f"shader/{stem(part)}{suffix}.sht"
            forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
            braid = part in ("hair", "bands", "tips")
            texture = stem("body") if part == "body" else f"{base}_{'braid' if braid else part}"
            layers = [(b"NIAM", selector, texture)]
            if part in painted:
                colors = (*colors, ink)
                layers += [(b"ATED", "index_age", base + "_age"), (b"KNIF", "index_texture_1", base + "_paint")]
                if f"effect\\pc_face_paint{suffix}.eft\0".encode() not in forms[b"SSHT"]:
                    raise ValueError(f"Missing face paint effect in {path}")
            slots = []
            for tag, color in zip((b"NIAM", b"BEUH", b"KNIF"), colors):
                name = f"index_color_{color}"
                palette, default = dyes[name]
                slots.append((b"PAL ", name.encode() + bytes((0, name in private)) + tag
                              + f"palette/{palette}.pal\0".encode() + struct.pack("<i", default)))
            if list(chunks(forms[b"TFAC"])) != slots:
                raise ValueError(f"Incorrect dye slots in {path}")
            names, selectors = [], []
            for tag, variable, series in layers:
                count = counts.get(variable, 4)
                images = player_texture_series(series, suffix, 1, count)
                if braid:
                    # All three sections switch together, including the fully shaved style.
                    if female:
                        images[0], images[9] = images[9], images[0]
                    # Existing saved style 12 stays shaved even after adding more arrangements.
                    bald = [i for i, image in enumerate(images) if not any(read(image[:-1].decode())[131::4])]
                    if b"h_alpha.eft" not in forms[b"SSHT"] or bald != [11]:
                        raise ValueError(f"Incorrect braid visibility in {path}")
                if images[0] not in forms[b"SSHT"]:
                    raise ValueError(f"Incorrect default texture in {path}")
                if variable == "index_age":
                    size = 64 if suffix else 256
                    check_age_maps([n[:-1].decode() for n in images], (size, size))
                selectors.append(tag + struct.pack("<hh", len(names), count) + variable.encode()
                                 + bytes((0, variable in private, 0, 0)))
                names.extend(images)
            check_texture_selectors(path, forms, names, selectors)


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
    if duros:
        cosmetic.update(dome_slope="head", temple_width="ear", cheek_height="beard", lower_face_height="lipfulness")
    else:
        cosmetic.update(tendril_curl="lipfulness", tendril_sweep="nosesize", chin_depth="chin")
    check_extra_markings(species, gender, appearance, panels, palettes, extra)


def check_humanoid_meshes(species, gender, appearance, facial, palettes):
    stem = f"pc_{species}_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Incorrect player appearance for {species}_{gender}")
    embedded_hands = species not in ("feeorin", "firrerreo", "gungan")
    parts = ("body", "arms", "head") if embedded_hands else ("body", "arms", "hands", "head")
    face = "f_head" if gender == "female" else "head"
    surfaces = {
        "duros": ("head", "eyes", "hands", "dome"),
        "feeorin": ("head", "eyes", "tendrils"),
        "firrerreo": (face, "eyes", "mouth", "hair", "f_cheek" if gender == "female" else "cheek"),
        "gotal": ("head", "eyes", "mouth", "hands", "horns", "forehead"),
        "gran": ("head", "eyes", "center_eye", "ears", "stalks", "hands", "horns"),
        "gungan": ("head", "eyes", "ears", "stalks", "mouth"),
        "iktotchi": (face, "eyes", "hands", "horns", "crown"),
        "ishi_tib": ("head", "eyes", "hands", "stalks", "beak", "crest", "mouth"),
        "kel_dor": ("head", "eyes", "hands", "horns", "frills", "mouth"),
        "klatooinian": (face, "eyes", "hands", "horns", "crown", "mouth"),
        "kubaz": ("head", "eyes", "hands", "snout", "tip", "ears"),
        "marauder": ("head", "eyes", "hands", "mouth", "hair", "cheek"),
        "nautolan": ("head", "eyes", "hands", "bands", "tendrils", "tips"),
        "neimoidian": ("head", "eyes", "hands", "mouth", "cheek", "crown", "lips"),
        "nikto": ("head", "eyes", "hands", "mouth", "browhorns", "cheekhorns", "cheek", "crown"),
        "quarren": ("head", "eyes", "hands", "fangs", "neck", "fins", "rearfins", "tendrils", "tips"),
    }[species]
    checked = set()
    for part, level, suffix, mesh, materials, blends in player_meshes(appearance, parts):
        if part == "head":
            prefix = stem if species == "marauder" else f"pc_{species}"
            expected = {f"shader/{prefix}_{s}{suffix}.sht" for s in surfaces}
            if species == "marauder" and gender == "male":
                expected.add(f"shader/{stem}_beard{suffix}.sht")
            if species == "gotal" and level < 3:
                expected.add("shader/pc_gotal_fur.sht")
                if level < 2:
                    expected.add("shader/pc_gotal_wrist_fur.sht")
            if species == "klatooinian":
                expected.add(f"shader/pc_klatooinian_rear_horns{suffix}.sht")
            if (species in ("gran", "iktotchi") and level < 2) or (species == "nautolan" and level == 0):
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
        full_neck = species in ("marauder", "neimoidian")
        neck_blends = not embedded_hands or full_neck or (gender == "male" and level < 3)
        if part == "body" or (part == "head" and neck_blends):
            shapes.add("blend_fat")
            if level < 3:
                shapes.update(("blend_muscle", "blend_skinny"))
                if gender == "female" and (part == "body" or (not full_neck and species != "gungan")):
                    shapes.add("blend_flat_chest")
        if blends != shapes:
            raise ValueError(f"Incorrect morphs in {mesh}: {shapes ^ blends}")


def check_accent_masks(path, forms, masks, *, private):
    """The two-color effect reads the accent from the second texture's alpha."""
    variable = b"index_color_4\0\x01" if private else b"index_color_pattern\0\0"
    palette = variable + b"BEUHpalette/pc_arcona_accent.pal\0" + struct.pack("<i", 0)
    if (palette not in forms[b"TFAC"] or b"h_color2w" not in forms[b"SSHT"]
            or masks[0].encode() + b"\0" not in forms[b"SSHT"]):
        raise ValueError(f"Incorrect accent dye or default pattern in {path}")
    alpha = set()
    for name in masks:
        data = read(name)
        if not data.startswith(b"DDS "):
            raise ValueError(f"Invalid pattern texture {name}")
        height, width = struct.unpack_from("<II", data, 12)
        values = data[131:128 + 4 * width * height:4]
        if len(values) != width * height or not any(values):
            raise ValueError(f"Missing tint mask in {name}")
        alpha.add(values)
    if len(alpha) != len(masks):
        raise ValueError(f"Repeated tint masks in {path}")


def check_cerean_chiss_patterns(appearance, skin):
    stem = Path(appearance).stem
    cerean = stem.startswith("pc_cerean_")
    embedded = stem == "pc_cerean_m"
    parts = ("arms", "body", "head") if embedded else ("arms", "body", "hands", "head")
    checked = set()
    for part, level, suffix, mesh, shaders, _ in player_meshes(appearance, parts):
        # Male Cerean hands share the head mesh. At the last detail level
        # female hands use the body texture instead of their own UV sheet.
        if part == "head":
            expected = {"crown"} if cerean else set()
            if embedded:
                expected.add("hands")
        else:
            hand = part == "hands" and not (level == 3 and stem.endswith("_f"))
            expected = {"hands" if hand else "body"}
        for surface in expected:
            path = f"shader/{stem}_{surface}{suffix}.sht"
            if path not in shaders:
                raise ValueError(f"Missing {surface} pattern in {mesh}")
            if path in checked:
                continue
            checked.add(path)
            forms = {v[:4]: v[4:] for tag, v in chunks(read(path), 24) if tag == b"FORM"}
            if b"index_color_skin\0\0NIAM" + skin.encode() + b"\0" not in forms[b"TFAC"]:
                raise ValueError(f"Incorrect skin material for {path}")
            base = f"texture/{stem}_{surface}_base{suffix}.dds"
            if not (embedded and surface in ("hands", "crown")):
                if base.encode() + b"\0" not in forms[b"SSHT"] or not read(base).startswith(b"DDS "):
                    raise ValueError(f"Missing player skin texture in {path}")
            crown = surface == "crown"
            if embedded and crown:
                check_paint_effect(path, forms, "pc_ink_h_color2w" if suffix else "pc_ink_h_color2w_specmap_bump")
            masks = [f"texture/{stem}_{surface}_s{i:02}{suffix}.dds" for i in range(1, 5)]
            check_accent_masks(path, forms, masks, private=crown)
            variable = b"index_style_tattoo\0\x01" if crown else b"index_texture\0\0"
            selector = b"BEUH" + struct.pack("<hh", 0, 4) + variable + b"\0\0"
            check_texture_selectors(path, forms, [s.encode() + b"\0" for s in masks], [selector])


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
    for face, effect in (("face", "a_specmap_bump"), ("face_lod_sm", "h_spec")):
        path = f"shader/pc_cerean_f_{face}.sht"
        forms = {v[:4]: v[4:] for t, v in chunks(read(path), 24) if t == b"FORM"}
        check_paint_effect(path, forms, f"pc_ink_{effect}")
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
                                  for part in ("crown", "crown_sm", "face", "face_lod_sm"))]:
        for path in re.findall(rb"(?:texture/pc_cerean_f_|palette/pc_skin_cerean_f)[a-z0-9_]*\.(?:dds|pal)", material.replace(b"\\", b"/")):
            if not read(path.decode()).startswith((b"DDS ", b"RIFF")):
                raise ValueError(f"Missing Cerean appearance resource {path}")


def check_cerean(gender, appearance):
    key = f"cerean_{gender}"
    stem = f"pc_cerean_{gender[0]}"
    female = gender == "female"
    panels = {
        "body": "height muscle weight cranial_height cranial_width body_pattern color_skin color_skin_secondary",
        "markings": "crown_pattern color_crown",
        "eyes_nose": "eye_size eye_shape eye_spacing brow_height nose_width nose_length nose_protrusion color_eyes",
        "face": "cheek_width jaw_width chin ears lip_volume mouth_width cerean_age",
    }
    if female:
        panels["body"] += " chest"
        panels["cosmetic"] = "eyeshadow color_eye_shadow color_lip chin_depth ear_tilt nose_tip cheek_height"
        panels["grooming"] = "ponytail_length ponytail_width eyebrows color_hair color_eyebrows"
    else:
        panels["cosmetic"] = ("ponytail_length ponytail_width beard_length beard_fullness moustache_length "
                              "brow_fullness color_hair color_cerean_beard")
    rows = [r for r in table_rows("customization/customization_data") if r[0] == key]
    details = check_details(key, appearance, rows)
    expected = Counter((panel, name) for panel, names in panels.items() for name in names.split())
    expected.update((panel, name) for name, (panel, _, _) in details.items())
    if appearance != f"appearance/{stem}.sat" or Counter((r[1], r[3]) for r in rows) != expected:
        raise ValueError(f"Incorrect appearance or creation and Image Designer controls for {key}")
    textures = ("/shared_owner/index_texture", "/private/index_style_tattoo")
    bindings = direct_asset_variables(appearance, four_step_textures=textures)
    targets = {"body_pattern": "index_texture", "color_skin_secondary": "index_color_pattern",
               "crown_pattern": "index_style_tattoo", "color_crown": "index_color_4"}
    if female:
        for label, part in (("chin_depth", "chin"), ("ear_tilt", "ear"),
                            ("nose_tip", "lipfulness"), ("cheek_height", "beard")):
            targets[label] = f"blend_{part}_0,blend_{part}_1"
    if any(row[4] != targets[row[3]] for row in rows if row[3] in targets):
        raise ValueError(f"Incorrect pattern or shape binding for {key}")
    age = next(r for r in rows if r[3] == "cerean_age")
    if (age[4] != "index_age" or not age[11] or age[15:18] != ["face", 12, "physical"]
            or bindings.get("/private/index_age") != (None, 0)):
        raise ValueError(f"Incorrect Age control for {key}")
    required = set()
    head = set()
    for row in rows:
        kind, label, variable = row[2:5]
        if (row[14] or row[6] != (label == "chest")
                or (label in ("body_pattern", "crown_pattern") and not row[11])
                or kind != ("color" if label.startswith("color_") else "hslider")):
            raise ValueError(f"Incorrect control type or target for {key}/{label}")
        if row[14] or row[5]:
            continue
        for name in variable.split(","):
            shared = (name.startswith("blend_") or name in ("index_color_skin", "index_color_pattern", "index_texture")
                      or "/shared_owner/" + name in detail_controls(key).values())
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
    for name in ("/shared_owner/index_color_pattern", "/private/index_color_4"):
        if bindings[name] != ("palette/pc_arcona_accent.pal", 0):
            raise ValueError(f"Incorrect {name} for {key}")
    check_cerean_chiss_patterns(appearance, skin)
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
        if level < 2:
            eye_shader = f"shader/{stem}_eye.sht"
            if eye_shader not in shaders:
                raise ValueError(f"Missing independent eye material in {mesh}")
            check_eye_detail(eye_shader, "hum_b_eye", "pc_cerean_iris", variable="index_style_beard")
        if not female and f"shader/{stem}_head{'_sm' if level >= 2 else ''}.sht" not in shaders:
            raise ValueError(f"Missing age-enabled material in {mesh}")
    if not female:
        # This normal map stores all three components in RGB.
        for surface in ("head", "hands", "crown"):
            shader = read(f"shader/{stem}_{surface}.sht")
            if b"h_color2w_specmap_bump.eft\0" not in shader or b"LMRN" not in shader or b"MRNC" in shader:
                raise ValueError(f"Incorrect Cerean normal map on {surface}")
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
    # The original Chiss SAT keeps its existing records. Only players get the new variables.
    fields = dict(chunks(read("customization/asset_customization_manager.iff"), 24))
    index = dict(struct.iter_unpack("<IH", fields[b"CIDX"]))
    if (appearance != f"appearance/pc_{stem}.sat"
            or index[filename_crc(original.encode())] == index[filename_crc(appearance.encode())]):
        raise ValueError(f"Missing player-only Chiss customization records for {appearance}")
    panels = {
        "eyes_nose": {"eye_size": "eyesize", "eye_shape": "eyeshape", "eye_direction": "eyedirection",
                      "nose_length": "noselength", "nose_width": "nosewidth", "nose_protrusion": "nosedepth",
                      "brow_height": "brow"},
        "face": {"lip_fullness": "lipfullness", "lip_width": "lipwidth", "chin": "chinsize",
                 "jaw": "jaw", "cheeks": "cheeks", "ears": "ears", "lower_face_height": "lipfulness"},
        "cosmetic": {"chin_depth": "chin", "ear_tilt": "ear", "nose_tip": "nosesize", "cheek_height": "beard",
                     "eye_tilt": "sensor", "eye_depth": "head", "bridge_width": "headsize"},
    }
    extras = {
        "body_pattern": ("body", "hslider", "index_texture"),
        "color_eyes": ("eyes_nose", "color", "index_color_2"),
        "color_face_accent": ("face", "color", "index_color_4"),
        "color_hair": ("hair", "color", "index_color_1"),
        "color_hair_trim": ("hair", "color", "index_color_2"),
    }
    palettes = (
        ("index_color_skin", "npc_chiss_skin", 4, 4, 32),
        ("index_color_2", "npc_chiss_eyes", 6, 4, 32),
        ("index_color_4", "pc_arcona_accent", 0, 4, 32),
        ("index_color_pattern", "pc_arcona_accent", 0, 4, 32),
    )
    textures = ("/shared_owner/index_texture", "/shared_owner/index_texture_1")
    facial = check_face_controls(f"chiss_{gender}", appearance, panels, palettes, complexion=True,
                                 extra_controls=extras, four_step_textures=textures, wearable_hair=True,
                                 private=("index_color_2", "index_color_4"))
    check_cerean_chiss_patterns(appearance, "palette/npc_chiss_skin.pal")
    levels = [f"appearance/mesh/pc_{stem}_head_l{i}.mgn" for i in range(4)]
    for level, mesh in enumerate(levels):
        distant = level >= (2 if gender == "female" else 1)
        part = f"pc_{stem}_eye" + ("_lod" if distant else "")
        eye = f"shader/{part}.sht"
        if eye not in mesh_controls(mesh)[0]:
            raise ValueError(f"Missing Chiss eye color in {mesh}")
        if distant:
            check_eye_detail(eye, part + "_s01", part)
        else:
            check_eye_detail(eye, "chiss_b_eye", "pc_chiss_iris")
    # The original second detail level has no eye shape pair.
    for level, mesh in enumerate(levels[:2]):
        expected = facial - ({"blend_eyeshape_0", "blend_eyeshape_1"} if level else set())
        if not expected <= mesh_controls(mesh)[1]:
            raise ValueError(f"Missing Chiss facial controls in {mesh}")
    for suffix, used in (("", (0, 2)), ("_lod", (1, 2, 3))):
        face = f"{stem}_face{suffix}"
        path = f"shader/pc_{face}.sht"
        check_diffuse_age(path, f"texture/pc_{face}_s01.dds", face, "", wrinkles=True, complexion=True)
        for level, mesh in enumerate(levels):
            if (path in mesh_controls(mesh)[0]) != (level in used):
                raise ValueError(f"Incorrect Chiss face material in {mesh}")


# Original player models inherit their complete pre-patch variable lists. The
# player SAT adds only the new controls and leaves the shared NPC SAT alone.
ORIGINAL_MODELS = {
    # SAT stem, new paired head sliders, male and female panel row counts
    "bothan": ("bth", 9, 37, 38), "human": ("hum", 6, 39, 42),
    "ithorian": ("ith", 6, 41, 42), "moncal": ("mon", 9, 40, 42),
    "rodian": ("rod", 9, 38, 39), "sullustan": ("sul", 5, 38, 43),
    "trandoshan": ("trn", 9, 33, 34), "twilek": ("twk", 6, 39, 44),
    "wookiee": ("wke", 9, 40, 41), "zabrak": ("zab", 6, 38, 42),
}


def check_original_material(material, selectors, dyes):
    forms = {v[:4]: v[4:] for t, v in chunks(read(material), 24) if t == b"FORM"}
    fields = dict(chunks(forms[b"TXTR"]))
    paths = fields[b"DATA"][2:-1].decode().split("\0")
    if len(paths) != struct.unpack_from("<H", fields[b"DATA"])[0]:
        raise ValueError(f"Invalid texture list in {material}")
    layers = []
    for tag, data in chunks(fields[b"FORM"], 4):
        if tag != b"TX1D":
            continue
        slot = data[:4]
        start, size = struct.unpack_from("<HH", data, 4)
        name = data[8:-4].decode()
        if slot[1:] != b"ROC" and name != "index_age":
            continue
        names = paths[start:start + size]
        if len(set(names)) != size or data[-2:] != b"\0\0":
            raise ValueError(f"Invalid selection for {name} on {material}")
        if slot[1:] == b"ROC":
            layers.append(slot)
            if forms[b"SSHT"].count(slot) != 2 or not names[0].endswith("clear.dds"):
                raise ValueError(f"Missing neutral overlay for {name} on {material}")
        for path in names:
            if path.startswith("texture/pc_") and not read(path).startswith(b"DDS "):
                raise ValueError(f"Bad texture {path}")
        selectors.add((name, bool(data[-3]), size))
    for tag, data in chunks(forms.get(b"TFAC", b"")):
        if tag == b"PAL ":
            name, rest = data.split(b"\0", 1)
            if rest[1:5] in layers:
                dyes.add((name.decode(), bool(rest[0]), rest[5:-5].decode()))
    if layers:
        effect = re.search(rb"effect/pc_orig_\w+\.eft", forms[b"SSHT"])[0].decode()
        implementations = [v for t, v in chunks(read(effect), 24) if t == b"FORM" and v[:4] == b"IMPL"]
        if not implementations:
            raise ValueError(f"Missing effect implementations for {material}")
        for impl in implementations:
            passes = [p for t, p in chunks(impl, 16) if t == b"FORM" and p[:4] == b"PASS"]
            if (len(passes) <= len(layers) or len(passes) != dict(chunks(impl, 16))[b"DATA"][0]
                    or any(p.count(k) != 2 for p, k in zip(passes[-len(layers):], layers))):
                raise ValueError(f"Incomplete rendering path in {effect}")


def check_original_models():
    fields = dict(chunks(read("customization/asset_customization_manager.iff"), 24))
    index = dict(struct.iter_unpack("<IH", fields[b"CIDX"]))
    links = {k: (pos, n) for k, pos, n in struct.iter_unpack("<HHB", fields[b"LIDX"])}
    controls = list(table_rows("customization/customization_data"))
    available = list(table_rows("customization/hair_assets_skill_mods"))
    total = shapes = styles = unlocked = 0
    for species, (stem, pairs, male, female) in ORIGINAL_MODELS.items():
        for gender, expected in (("male", male), ("female", female)):
            key = f"{species}_{gender}"
            base = f"{stem}_{gender[0]}"
            sat = f"appearance/pc_{base}.sat"
            owner = f"object/creature/player/shared_{key}.iff"
            if b"appearanceFilename\0\1" + sat.encode() + b"\0" not in read(owner):
                raise ValueError(f"Unexpected original player appearance for {key}")
            pos, count = links[index[filename_crc(sat.encode())]]
            original = index[filename_crc(f"appearance/{base}.sat".encode())]
            if count != 1 or struct.unpack_from("<H", fields[b"LLST"], 2 * pos)[0] != original:
                raise ValueError(f"Missing original variable inheritance for {key}")
            rows = [r for r in controls if r[0] == key]
            widgets = Counter((r[1], r[2]) for r in rows)
            if (len(rows) != expected or len({r[1] for r in rows}) > 6
                    or any(n > (2 if widget == "color" else 7) for (_, widget), n in widgets.items())):
                raise ValueError(f"Incorrect customization panel sizes for {key}")
            total += len(rows)
            selected = {r[3]: r[4] for r in rows if not r[14]}
            counts = {"eye_detail": 4, "face_paint": 12, "body_pattern": 12, "face_scars": 6,
                      f"pc_{species}_accent": 8}
            if selected.get("age") != "index_age":
                raise ValueError(f"Missing age slider on {key}")
            if species not in ("human", "twilek", "sullustan", "zabrak"):
                counts["age"] = 4
            variables = direct_asset_variables(sat)
            paths = {p.split("/")[-1]: p for p in variables}
            sizes = {paths[selected[name]]: n for name, n in counts.items()}
            morphs = {v for name, values in selected.items() if name.startswith("pc_")
                      and values.startswith("blend_") for v in values.split(",")}
            if len(morphs) != pairs * 2:
                raise ValueError(f"Missing or reused shape controls on {key}")
            sizes.update({"/shared_owner/" + name: 256 for name in morphs})
            colors = ["color_body_ink", "color_face_paint", f"pc_{species}_color"]
            if species == "ithorian":
                colors.append("color_eyes")
            expected_dyes = {paths[selected[name]] for name in colors}
            ranges = {}
            if gender == "female" and species in ("ithorian", "moncal", "trandoshan", "wookiee"):
                # The original Mon Calamari and Trandoshan appearances fixed
                # this value at 255. Preserve that default on existing saves.
                fixed = species in ("moncal", "trandoshan")
                ranges["/shared_owner/blend_flat_chest"] = ((-155, 256), 255) if fixed else ((-155, 156), 0)
            if set(variables) != set(sizes) | expected_dyes | set(ranges):
                raise ValueError(f"Missing or unused player variables on {key}")
            direct_asset_variables(sat, texture_counts=sizes, ranges=ranges)
            shapes += pairs
            materials = {f"shader/pc_{base}_body{suffix}.sht" for suffix in ("", "_sm")}
            for _, level, _, mesh, shaders, blends in player_meshes(sat, ("head",)):
                if level < 3 and not morphs <= blends:
                    raise ValueError(f"Missing head deformations on {mesh}")
                materials.update(sh for sh in shaders if sh.startswith("shader/pc_"))
            selectors, dyes = set(), set()
            for material in materials:
                check_original_material(material, selectors, dyes)
            for code, size in counts.items():
                name = selected[code]
                if (name, paths[name].startswith("/private/"), size) not in selectors:
                    raise ValueError(f"Unbound {code} on {key}")
            for path in expected_dyes:
                palette, default = variables[path]
                if default or (path.split("/")[-1], path.startswith("/private/"), palette) not in dyes:
                    raise ValueError(f"Unbound dye {path} on {key}")
            for _, player, level, enabled, *_ in available:
                if player == owner:
                    if enabled != int(level <= 8):
                        raise ValueError(f"Incorrect creation unlock for {key} at hair level {level}")
                    styles += 1
                    unlocked += enabled
    print(f"Original species verified with {total} panel rows, {shapes} added shapes "
          f"and {unlocked}/{styles} styles available at creation")


def server_wearable(item):
    # Mirror PlayerCreationManager::loadDefaultCharacterItems, including its
    # removal of the first shared_ anywhere in the path.
    return item[4:-1].decode().replace("shared_", "", 1)


def preview_bounds(widget):
    x, y = map(int, widget.attrib["Location"].split(","))
    w, h = map(int, widget.attrib["Size"].split(","))
    return x, y, x + w, y + h


def check_preview_controls(page, top, toggle, viewer, row_bottom):
    # The stock atlas includes a vertical divider beside each checkbox.
    style = page.find(f"./CheckboxStyle[@Name='{toggle.get('Style')}']")
    if style is None or toggle.text != "Hide clothing":
        raise ValueError("Missing local Hide clothing style or unexpected label")
    for state, rect in (("Checked", "424,153,439,166"), ("Unchecked", "405,153,420,166")):
        image = page.find(f"./ImageStyle[@Name='{style.get('Normal' + state + 'Image')}']")
        if image is None or image.get("Source") != "ui_rebel_final" or image.get("SourceRect") != rect:
            raise ValueError(f"Incorrect Hide clothing icon crop for {state}")

    label = page.find(f"{top}/Text[@Name='zoomLabel']")
    zoom = page.find(f"{top}/Sliderbar[@Name='previewZoom']")
    if (label is None or label.text != "Zoom" or zoom is None or page.find("./Sliderbar") is not None
            or zoom.get("Style") != "/Styles.New.Slider.default.zoom.style"
            or zoom.get("Visible") == "false" or zoom.get("GetsInput") == "false"
            or zoom.get("ValueUpdateContinuous") != "true" or zoom.get("PackSize") != "a,f"):
        raise ValueError("Expected a visible, draggable Zoom slider in the customization panel")
    width, height = map(int, page.find(top).attrib["Size"].split(","))
    lx, ly, right, bottom = preview_bounds(label)
    sx, sy, end, base = preview_bounds(zoom)
    if not (0 <= lx < right < sx < end <= width and row_bottom < ly == sy < bottom == base <= height):
        raise ValueError("The Zoom row must fit below the randomization controls")

    # The top section is fixed-height. Leave room for at least one row of
    # hairstyles at 800x600 and keep the panel anchored on taller displays.
    main = page.find("./Page[@Name='main']")
    hair = main.find("./Composite[@Name='window']/Page[@Name='pageHair']")
    volume = hair.find("./VolumePage[@Name='volume']")
    nav = page.find("./Page[@Name='pageButtonsBottom']")
    _, main_y, _, main_bottom = preview_bounds(main)
    nav_height = int(nav.attrib["Size"].split(",")[1])
    min_height = int(main.attrib["MinimumSize"].split(",")[1])
    min_grid = int(volume.attrib["MinimumScrollExtent"].split(",")[1])
    fixed_height = main_bottom - main_y - int(volume.attrib["Size"].split(",")[1])
    if (main.get("PackLocation") != "fpf,nfn" or main.get("PackSize") != "p,a"
            or preview_bounds(hair)[1] < preview_bounds(page.find(top))[3]
            or min_height - fixed_height < min_grid or main_y + min_height > 600 - nav_height):
        raise ValueError("The Zoom row must leave space for hair options and bottom navigation")

    # UIWidget consumes scrolling before the native slider or viewer can
    # change zoom. A zero line size keeps the content itself stationary.
    for widget in (zoom, viewer):
        minimum = int(widget.attrib["MinimumScrollExtent"].split(",")[1])
        if (minimum <= int(widget.attrib["Size"].split(",")[1])
                or widget.get("ScrollSizeLine") != "0,0" or widget.get("ScrollSizePage") != f"0,{minimum}"):
            raise ValueError(f"Wheel input could change {widget.get('Name')}")

    check_preview_camera(page, zoom, toggle)


def check_preview_camera(page, zoom, toggle):
    group = page.find("./Button[@Name='sampleGroupButton']")
    outfit = page.find("./Button[@Name='previewOutfit']")
    camera = page.find("./Button[@Name='previewCamera']")
    if group is None or any(w is None or w.get("Visible") != "false" for w in (camera, outfit)):
        raise ValueError("Missing preview tab, camera or clothing handler")
    for widget in (zoom, group, toggle, camera, outfit, page):
        if any("?" in value for key, value in widget.items() if key.startswith("On")):
            raise ValueError(f"Unsupported pre-CU conditional on {widget.get('Name')}")

    # Manual distances are in world units. Never feed the previous distance
    # back into the next slider step or refit against a moving skeleton.
    up = "parent." * 4
    drag = camera.get("OnPress", "").split()
    if (zoom.get("Value") != "0" or camera.get("ZoomScale") != "1"
            or zoom.get("OnSliderChange") != up + "previewCamera.press=true"
            or zoom.get("OnActivate") or zoom.get("OnDeactivate")
            or any("FitDistanceFactor" in line for line in drag[:-1])
            or drag[-3:] != ["parent.viewer.CameraAutoZoom=false", "parent.viewer.CameraForceTarget=true",
                             "parent.viewer.FitDistanceFactor=scaledDistance/denominator"]):
        raise ValueError("Dragging Zoom must use a direct distance with automatic fitting disabled")
    if (drag[:-3] != ["zoomPosition=parent.main.window.top.previewZoom.Value",
                      "numerator=150-zoomPosition", "denominator=150+zoomPosition*2",
                      "ZoomScale=numerator/denominator", "parent.previewOutfit.press=true",
                      "aspect=parent.viewer.SizeX/parent.viewer.SizeY", "span=DetailSpan+parent.previewOutfit.BodyOffset",
                      "distance=span*aspect", "distance=distance*TabFit+0.3", "scaledDistance=distance*numerator"]):
        raise ValueError("Unexpected slider position or viewport calculation")
    low, high = int(zoom.attrib["LowerLimit"]), int(zoom.attrib["UpperLimit"])
    if not 0 < high == -low < 75:
        raise ValueError("Zoom needs a centered default and a positive camera distance")
    near = (150 - high) / (150 + 2 * high)
    # A zero bias disables detail scaling in the client, exposing the outfit.
    # Check all the live camera targets, including Ithorian and Togruta.
    if (camera.get("OnActivate") != "DetailSpan=0.8" or camera.get("OnDeactivate") != "DetailSpan=2"
            or outfit.get("OnActivate") != "BodyOffset=3.2" or outfit.get("OnDeactivate") != "BodyOffset=0"
            or outfit.get("OnPress", "").split() != [
                "Activated=parent.viewer.CameraLookAtBone==root",
                "parent.previewCamera.Activated=parent.viewer.CameraLookAtBone==head",
                "dressedBias=3-HideAmount*3", "previewSpan=parent.previewCamera.DetailSpan+BodyOffset",
                "previewSpan=previewSpan*parent.previewCamera.TabFit+0.15",
                "previewSpan=previewSpan*parent.previewCamera.ZoomScale", "previewBias=previewSpan*0.025",
                "parent.viewer.CameraLodBias=dressedBias+HideAmount*previewBias"]):
        raise ValueError("Missing view and distance compensation for hidden clothing")
    for model, panel, _, _, bone, fit in table_rows("customization/customization_group_instance"):
        span = 5.2 if bone == "root" else 0.8 if bone == "head" else 2
        if round(round((span * fit + 0.15) * near, 2) * 0.025, 2) <= 0:
            raise ValueError(f"Hidden clothing bias reaches zero for {model}/{panel}")

    # Restore the native fit multiplier before the tab handler runs. Only
    # read the next multiplier after the client has selected the new view.
    tab = "parent." * 7
    reset = [up + "previewZoom.Value=0", tab + "viewer.CameraForceTarget=false",
             tab + "viewer.CameraAutoZoom=true", tab + "viewer.FitDistanceFactor=" + tab + "previewCamera.TabFit"]
    capture = "previewCamera.TabFit=viewer.FitDistanceFactor"
    if (page.get("OnShow") != capture or group.get("OnDeactivate", "").split() != reset
            or group.get("OnPress", "").split() != [tab + "previewCamera.TabFit=" + tab + "viewer.FitDistanceFactor",
                                                   tab + "previewOutfit.press=true"]):
        raise ValueError("The preview must restore automatic camera framing when changing tabs")
    if (toggle.get("Checked") != "false" or outfit.get("HideAmount") != "0"
            or toggle.get("OnSet", "").split() != [up + "previewOutfit.HideAmount=1", up + "previewOutfit.press=true"]
            or toggle.get("OnUnset", "").split() != [up + "previewOutfit.HideAmount=0", up + "viewer.CameraLodBias=3"]
            or page.get("OnHide", "").split() != ["main.window.top.hideClothing.checked=false",
                                                  "previewOutfit.HideAmount=0", "main.window.top.previewZoom.Value=0",
                                                  "viewer.CameraForceTarget=false", "viewer.CameraAutoZoom=true",
                                                  "viewer.FitDistanceFactor=1", "viewer.CameraLodBias=3", "previewCamera.TabFit=1"]):
        raise ValueError("Clothing must persist across tab changes and reset when leaving customization")


def thigh_seams(mesh):
    """Find the edges where preview garments replace the player's upper legs."""
    blocks = list(chunks(read(mesh), 24))
    fields = dict(blocks)
    positions = list(struct.iter_unpack("<fff", fields[b"POSN"]))
    names = fields[b"OZN "].rstrip(b"\0").split(b"\0")
    indices = iter(n for n, in struct.iter_unpack("<h", fields[b"OZC "]))
    zones = [{names[next(indices)] for _ in range(size)} for size in indices]
    thighs, lower = set(), set()
    for tag, data in blocks:
        if tag != b"FORM" or data[:4] != b"PSDT":
            continue
        section = dict(chunks(data, 4))
        points = [n for n, in struct.iter_unpack("<I", section[b"PIDX"][4:])]
        for chunk, prim in chunks(section[b"FORM"], 4):
            if chunk != b"OITL":
                continue
            for index, a, b, c in struct.iter_unpack("<hIII", prim[4:]):
                if index < 0:
                    continue
                region = thighs if zones[index] & {b"l_thigh", b"r_thigh"} else lower
                for i in (a, b, c):
                    point = positions[points[i]]
                    if point[1] < 0.6:
                        region.add(tuple(round(x, 4) for x in point))
    return thighs & lower


def check_preview_skin(mesh):
    # The high-resolution owner shader needs tangent indices on the skin
    # section itself, even when the garment uses a different material.
    blocks = list(chunks(read(mesh), 24))
    skin = [dict(chunks(data, 4)) for tag, data in blocks
            if tag == b"FORM" and data.startswith(b"PSDT") and b"shader/skin_body" in data]
    if len(skin) != 1 or skin[0].get(b"NAME") != b"shader/skin_body.sht\0":
        raise ValueError(f"Missing full-size owner skin shader in {mesh}")
    count, = struct.unpack_from("<I", dict(blocks)[b"DOT3"])
    indices = skin[0][b"DOT3"]
    if (not indices or len(indices) != len(skin[0][b"PIDX"]) - 4
            or any(i >= count for i, in struct.iter_unpack("<I", indices))):
        raise ValueError(f"Invalid skin tangent data in {mesh}")
    if "pc_preview_ith_underwear_" in mesh:
        gender = Path(mesh).stem.split("_")[-2]
        cloth = f"shader/pc_preview_ith_underwear_{gender}.sht"
        fabric = read(cloth)
        texture = b"texture/underwear_f.dds\0" if gender == "f" else b"texture/underwear.dds\0"
        if (cloth not in mesh_controls(mesh)[0] or texture not in fabric
                or b"effect\\h_simple.eft\0" not in fabric or b"_sm.dds\0" in fabric):
            raise ValueError(f"Incorrect full-size Ithorian fabric in {mesh}")


def check_outfit_preview():
    # The viewer limits the entire scene to levels 0 and 1 if one of its
    # objects has GOT_jewelry. Only the UI pedestal carries this override.
    pedestal = read("object/tangible/ui/shared_ui_char_cust_pedestal.iff")
    shot = next(v for t, v in chunks(pedestal, 12) if t == b"FORM" and v.startswith(b"SHOT"))
    fields = next(v for t, v in chunks(shot, 4) if t == b"FORM" and v.startswith(b"0007"))
    values = [v for t, v in chunks(fields, 4) if t == b"XXXX"]
    if (b"gameObjectType\0\x01 " + struct.pack("<I", 0x00200000) not in values
            or b"appearanceFilename\0\x01appearance/ui_pedestal.apt\0" not in values):
        raise ValueError("Missing full-detail preview pedestal or incorrect appearance")

    page = ET.fromstring(read("ui/ui_avatar_customize.inc"))
    top = "./Page[@Name='main']/Composite[@Name='window']/Page[@Name='top']"
    toggle = page.find(f"{top}/Checkbox[@Name='hideClothing']")
    left = page.find(f"{top}/Button[@Name='buttonRandom']")
    right = page.find(f"{top}/Button[@Name='buttonRandomAll']")
    if left is None or right is None or toggle is None or len(page.findall(".//Checkbox[@Name='hideClothing']")) != 1:
        raise ValueError("Expected one clothing toggle on the randomization row")
    boxes = [preview_bounds(widget) for widget in (left, toggle, right)]
    if (boxes[0][2] > boxes[1][0] or boxes[1][2] > boxes[2][0]
            or max(box[1] for box in boxes) >= min(box[3] for box in boxes)):
        raise ValueError("Hide clothing must fit between Random and Randomize All")
    viewer = page.find("./CuiWidget3dObjectListViewer[@Name='viewer']")
    if viewer is None or viewer.get("cameraLodBiasOverride") != "true":
        raise ValueError("Missing preview viewer or clothing detail override")
    check_preview_controls(page, top, toggle, viewer, max(box[3] for box in boxes))

    registry, names = read_registry()
    active = set(enabled_species())
    dressed = 0
    checked_skin = set()
    for _, record in chunks(read("creation/default_pc_equipment.iff"), 24):
        (_, owner), *gear = chunks(record, 4)
        key = Path(owner[:-1].decode()).stem.removeprefix("shared_")
        species, gender = key.rsplit("_", 1)
        if species not in active:
            continue
        if species in ("wookiee", "talz"):
            if gear:
                raise ValueError(f"Unexpected default outfit for {key}")
            continue
        male = gender == "male"
        prefix = "ith_" if species == "ithorian" else ""
        if prefix:
            items = ["ithorian/ith_shirt_s01", "ithorian/ith_pants_s01"] if male else ["ithorian/ith_dress_s02"]
        else:
            items = ["shirt/shirt_s04", "pants/pants_s05"] if male else ["dress/dress_s06"]
            if species != "trandoshan":
                items.append("shoes/shoes_s01" if male else "shoes/shoes_s07")
        expected = [f"object/tangible/wearables/{item}.iff" for item in items]
        if [server_wearable(v) for _, v in gear] != expected:
            raise ValueError(f"Incorrect starter equipment for {key}")
        levels = [[], [], [], []]
        for tag, item in gear:
            path = item[4:-1]
            offset = registry.get(filename_crc(path))
            if tag != b"ITEM" or offset is None or not names.startswith(path + b"\0", offset):
                raise ValueError(f"Missing preview object for {key}: {path}")
            obj = read(path.decode())
            stem = f"{Path(path.decode()).stem}_{gender[0]}"
            sat = f"appearance/pc_preview_{stem}.sat"
            if b"appearanceFilename\0\1" + sat.encode() + b"\0" not in obj:
                raise ValueError(f"Incorrect preview appearance for {path}")
            fields = dict(chunks(read(sat), 24))
            meshes = fields[b"MSGN"][:-1].decode().split("\0")
            if struct.unpack_from("<I", fields[b"INFO"])[0] != len(meshes):
                raise ValueError(f"Invalid preview mesh count in {sat}")
            for mesh in meshes:
                header, *refs = chunks(read(mesh), 24)
                if header != (b"INFO", struct.pack("<H", len(refs))) or len(refs) not in (1, 4):
                    raise ValueError(f"Invalid preview detail count in {mesh}")
                for level, (_, ref) in enumerate(refs):
                    model = ref[:-1].decode()
                    if model in ("appearance/mesh/pc_invisible_wearable_l0.mgn",
                                 "appearance/mesh/pc_preview_ith_blank.mgn"):
                        if level or b"ZTO " in dict(chunks(read(model), 24)):
                            raise ValueError(f"Unexpected occlusion by {model}")
                    else:
                        if level and model.startswith("appearance/mesh/pc_preview_") and model not in checked_skin:
                            check_preview_skin(model)
                            checked_skin.add(model)
                        levels[level].append(Path(model).stem)
        if levels[0] != [f"{Path(item).name}_{gender[0]}_l0" for item in items]:
            raise ValueError(f"Incorrect visible outfit for {key}")
        parts = ["bottom"] if male else ["top", "bottom"]
        for level in range(1, 4):
            copied = level >= 2 or (species == "ithorian" and not male)
            stem = "pc_preview_" + prefix if copied else prefix
            source = level if copied else 0
            expected = [f"{stem}underwear_{part}_{gender[0]}_l{source}" for part in parts]
            if levels[level] != expected:
                raise ValueError(f"Expected only underclothes for {key} at detail level {level}, got {levels[level]}")
        dressed += 1
    print(f"Preview zoom controls, clothing toggle and starter equipment verified for {dressed} dressed models")


# These species have sculpted features in the head mesh, separate from the
# equipment slots. No hairstyle item is needed in creation or Image Designer.
SCULPTED_FEATURES = {
    "gamorrean": {"snout_length", "snout_width", "snout_depth", "pc_jowl_spread", "horn_length",
                  "horn_sweep", "tusk_width", "tusk_sweep", "tusk_length", "scalp_scars",
                  "gamorrean_war_paint", "gamorrean_paint_color", "color_skin", "color_eyes"},
    "jenet": {"jenet_muzzle_length", "jenet_muzzle_width", "jenet_mane_length", "jenet_mane_color",
              "jenet_mane_volume", "jenet_mane_style", "ear_tilt", "ear_size", "ear_shape",
              "face_scars", "color_fur", "color_eyes"},
    "talz": {"talz_upper_eye_size", "talz_lower_eye_size", "talz_upper_eye_spacing",
             "talz_lower_eye_spacing", "talz_upper_eye_color", "talz_lower_eye_color",
             "talz_upper_eye_detail", "talz_lower_eye_detail", "talz_proboscis_size",
             "talz_proboscis_length", "talz_fur_density", "talz_facial_fur", "color_fur", "fur_length"},
}


def uses_human_hairstyles(name, gender):
    return name in HUMANOID_CONTROLS and name not in SCULPTED_FEATURES and (name, gender) != ("devaronian", "male")


# Expected rows per model, including height and any hair-item color controls.
HUMANOID_CONTROLS = {
    "dantari": {"male": 42, "female": 45},
    "devaronian": {"male": 42, "female": 43},
    "undead": {"male": 45, "female": 46},
    "gamorrean": {"male": 42, "female": 43},
    "jenet": {"male": 44, "female": 45},
    "talz": {"male": 43, "female": 44},
}


def check_talz_body(gender, appearance):
    # The full furred model includes its own hands and feet. Human underclothes
    # would occlude parts of the coat and leave a gap at the knees.
    base = f"appearance/mesh/pc_talz_{gender[0]}"
    groups = dict(chunks(read(appearance), 24))[b"MSGN"]
    if groups != f"{base}_head.lmg\0{base}_body.lmg\0".encode():
        raise ValueError(f"Unexpected body parts in {appearance}")
    if b"appearance/mesh/pc_invisible_wearable.lmg\0" not in read(f"clientdata/player/pc_fixed_{gender}.cdf"):
        raise ValueError(f"Missing wardrobe override for {appearance}")
    levels = player_mesh_sources(base + "_body")
    for mesh in (levels[0], levels[2], levels[3]):
        data = read(mesh)
        fields = dict(chunks(data, 24))
        if fields[b"SKTM"] != b"appearance/skeleton/pc_talz.skt\0" or b"OZC " in fields or b"OITL" in data:
            raise ValueError(f"Incorrect skeleton or clothing occlusion in {mesh}")
        x, y, _ = zip(*struct.iter_unpack("<fff", fields[b"POSN"]))
        if min(x) > -0.70 or max(x) < 0.70 or min(y) > 0.01:
            raise ValueError(f"Missing outstretched arms or feet in {mesh}")
    shaders, _ = mesh_controls(levels[0])
    if not {"shader/pc_talz_coat.sht", "shader/pc_talz_hands.sht"} <= shaders:
        raise ValueError(f"Missing fur or hand material in {appearance}")
    if gender == "female":
        check_torso_shape(levels[0])


def check_humanoid_controls(name, gender, appearance):
    key = f"{name}_{gender}"
    stem = f"pc_{name}_{gender[0]}"
    if appearance != f"appearance/{stem}.sat":
        raise ValueError(f"Wrong player appearance for {key}")
    rows = [r for r in table_rows("customization/customization_data") if r[0] == key]
    labels = {r[3] for r in rows}
    if len(labels) != len(rows) or len(rows) != HUMANOID_CONTROLS[name][gender]:
        raise ValueError(f"Missing or duplicate controls for {key}")
    groups = {r[1] for r in table_rows("customization/customization_group_instance") if r[0] == key}
    if groups != {r[1] for r in rows}:
        raise ValueError(f"Missing or empty customization panel for {key}")
    counts = Counter((r[1], r[2]) for r in rows)
    if any(n > (2 if kind == "color" else 7) for (_, kind), n in counts.items()):
        raise ValueError(f"More controls than the panel can display on {key}")
    required = {"muscle", "weight", "height", "age", "body_pattern"}
    if name not in SCULPTED_FEATURES:
        required.update(("color_skin", "color_eyes", "complexion", "eye_detail"))
    if gender == "female":
        required.add("chest")
    if uses_human_hairstyles(name, gender):
        required.update(("color_hair", "color_hair_trim"))
    if name in SCULPTED_FEATURES:
        required.update(SCULPTED_FEATURES[name])
        if name == "talz":
            check_talz_body(gender, appearance)
        else:
            # The underclothes replace the thighs down to the Human knee seam.
            knee = thigh_seams(f"appearance/mesh/pc_hum_{gender[0]}_body_l0.mgn")
            if not knee or not knee <= thigh_seams(f"appearance/mesh/{stem}_body_l0.mgn"):
                raise ValueError(f"Leg gap when hiding clothes on {key}")
        if groups != {"body", "face", "eyes_nose", "cosmetic", "markings"} or any(r[14] for r in rows):
            raise ValueError(f"Incorrect panels or hairstyle dependency for {key}")
        if any("eye" in r[3] and "color" in r[3] and (r[1], r[2]) != ("eyes_nose", "color") for r in rows):
            raise ValueError(f"Missing eye color picker for {key}")
    elif name == "undead":
        required.add("undead_decay")
        required.update(f"undead_{part}_wounds" for part in ("body", "face", "neck", "hand"))
    elif name == "dantari":
        required.update(("face_scars", "face_paint", "color_body_ink", "color_face_paint"))
    elif gender == "male":
        required.update(("horn_length", "horn_curvature", "horn_thickness", "horn_pattern", "color_horns"))
    else:
        required.update(("forehead_spots", "color_forehead_spots", "color_spot_rims"))
        if any("horn" in label for label in labels):
            raise ValueError("Female Devaronians should be hornless")
    if required - labels or ("chest" in labels) != (gender == "female"):
        raise ValueError(f"Incorrect body or species controls on {key}: {required - labels}")

    # Check the actual high-detail meshes, including baked texture selectors.
    # The Dantari face renderer supplies variables outside the shader files.
    groups = dict(chunks(read(appearance), 24))[b"MSGN"][:-1].decode().split("\0")
    morphs, materials = set(), set()
    for path in groups:
        header, *slots = chunks(read(path), 24)
        if header != (b"INFO", b"\x04\x00") or len(slots) != 4 or slots[0] != slots[1]:
            raise ValueError(f"Incorrect clothing preview levels on {path}")
        mesh = slots[0][1][:-1].decode()
        shaders, blends = mesh_controls(mesh)
        morphs.update(blends)
        materials.update(s for s in shaders if s.startswith("shader/pc_"))
        materials.update(p.decode() for p in re.findall(rb"texturerenderer/pc_\w+\.trt", read(mesh)))
    ranges = {"/shared_owner/blend_flat_chest": ((-155, 156), 0)} if name in SCULPTED_FEATURES else {}
    variables = direct_asset_variables(appearance, ranges=ranges)
    bound = {k.split("/")[-1] for k in variables}
    targets = {v for r in rows if not r[14] for v in r[4].split(",") if v}
    pairs = [r for r in rows if r[4].startswith("blend_") and "," in r[4] and r[3] != "weight"]
    if name in SCULPTED_FEATURES:
        if bound != targets or len(bound) != len(variables) or ("blend_flat_chest" in bound) != (gender == "female"):
            raise ValueError(f"Unexpected customization variables for {key}")
        for row in rows:
            if row[2] == "color" and not any(k.endswith("/" + row[4]) and pal for k, (pal, _) in variables.items()):
                raise ValueError(f"Missing palette for {key}/{row[3]}")
    if len(pairs) != 21 or targets - bound or {v for v in targets if v.startswith("blend_")} - morphs:
        raise ValueError(f"Missing shape or variable binding for {key}")
    data = b"".join(read(material) for material in materials)
    for field in targets:
        if field.startswith("index_") and field.encode() + b"\0" not in data:
            raise ValueError(f"Unused material control {field} on {key}")
    palette, default = variables["/shared_owner/index_color_skin"]
    for suffix in ("", "_sm"):
        shader = read(f"shader/{stem}_body{suffix}.sht")
        if (b"index_color_skin\0\0" not in shader
                or palette.encode() + b"\0" + struct.pack("<i", default) not in shader):
            raise ValueError(f"Exposed skin on clothing differs from {key}")


def check_templates(models):
    scripts = SOURCE.parents[1] / "bin/scripts/object"
    lua = scripts / "creature/player/humanoid_players.lua"
    players = re.findall(r'^addAppearance\("([a-z0-9_]+)", "(male|female)"\)', lua.read_text(), re.M)
    # The shared registration also grants access to gender-appropriate humanoid gear.
    witches = ("nightsister", "smc")
    female_only = (*witches, "palliduvan")
    human_templates = ("nautolan", "neimoidian", "nikto", "quarren", "togruta", "weequay", *female_only)
    for name in (*human_templates, *HUMANOID_CONTROLS):
        required = {"female"} if name in female_only else {"male", "female"}
        if {gender for species, gender in players if species == name} != required:
            raise ValueError(f"Missing humanoid player registration for {name}")
    includes = (lua.parent / "serverobjects.lua").read_text()
    clients = (lua.parent / "objects.lua").read_text()
    for name, gender in players:
        key = f"{name}_{gender}"
        if f"/player/{key}.lua" in includes or f"shared_{key}.iff" in clients:
            raise ValueError(f"Duplicate standalone template registration for {key}")
    # These species predate the bulk helper and have their own Lua templates.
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
    templates = {Path(p).stem.removeprefix("shared_") for p in resource_names("object/creature/player/shared_*.iff")}
    originals = {(name, gender) for name in ORIGINAL_MODELS for gender in ("male", "female")}
    if any(models[name] != {"male", "female"} for name in ORIGINAL_MODELS):
        raise ValueError("Missing original player gender")
    if templates != {f"{name}_{gender}" for name, gender in set(players) | originals}:
        raise ValueError("Patch player templates differ from the Lua registrations")

    lookup, strings = read_registry()

    def check_crc(shared):
        for filename in (shared, shared.replace("shared_", "")):
            path = filename.encode()
            offset = lookup.get(filename_crc(path))
            if offset is None or not strings.startswith(path + b"\0", offset):
                raise ValueError(f"CRC mapping mismatch for {filename}")

    loadouts = {
        Path(path).name: read(path) for path in resource_names("creation/*.iff")
        if Path(path).name.startswith(("profession_defaults_", "default_pc_"))
    }
    required = {"default_pc_equipment.iff", "default_pc_hairstyles.iff"}
    required.update(f"profession_defaults_{profession}.iff" for profession in (
        "combat_brawler", "combat_marksman", "crafting_artisan", "jedi", "outdoors_scout",
        "science_medic", "social_entertainer",
    ))
    if missing := required - loadouts.keys():
        raise ValueError(f"Missing creation loadouts: {sorted(missing)}")
    registered_paths = Counter(
        f"object/creature/player/shared_{name}_{gender}.iff".encode()
        for name, genders in models.items() for gender in genders
    )
    bald = dict(table_rows("customization/allow_bald"))
    for name in (*BODY_PATTERN_SPECIES, *HUMANOID_CONTROLS):
        if models.get(name) != ({"female"} if name in female_only else {"male", "female"}):
            raise ValueError(f"Incorrect player genders for {name}")
        allow_bald = 0 if name == "kel_dor" else 1
        if any(bald.get(f"{name}_{gender}") != allow_bald for gender in models[name]):
            raise ValueError(f"Unexpected hair requirement for {name}")
    # The hair slot holds a required Kel Dor mask or optional Kubaz goggles.
    # Both must have a default style at creation, even when removal is allowed.
    groups = [row for row in table_rows("customization/customization_group_shared") if row[0] == "mask"]
    if groups != [["mask", 0, 1]]:
        raise ValueError("The mask panel must show the style picker for Kel Dor and Kubaz")
    hair_scripts = "custom_content/tangible/hair"
    for parent, child in (("allobjects.lua", "objects.lua"),
                          (f"{hair_scripts}/serverobjects.lua", "serverobjects.lua")):
        includes = (scripts / parent).read_text()
        for folder in ("kubaz", "witch"):
            path = f"{hair_scripts}/{folder}/{child}"
            if includes.count(f'includeFile("{path}")') != 1 or not (scripts / path).is_file():
                raise ValueError(f"Missing or duplicate Lua registration for {path}")
    styles = {"kel_dor": ("s01", "s02", "s03"), "kubaz": ("s01",)}
    hair_loadouts = {}
    permissions = set()
    for name, choices in styles.items():
        for gender in ("male", "female"):
            owner = f"object/creature/player/shared_{name}_{gender}.iff"
            paths = []
            for style in choices:
                item = f"object/tangible/hair/{name}/shared_hair_{name}_{gender}_{style}.iff"
                if name == "kubaz":
                    appearance = f"appearance/pc_kubaz_{gender[0]}_goggles.sat"
                else:
                    stem = "pc_kel_dor" if gender == "male" else "pc_kel_dor_f"
                    appearance = f"appearance/{stem}_mask_{style}.sat"
                if b"appearanceFilename\0\x01" + appearance.encode() + b"\0" not in read(item):
                    raise ValueError(f"Incorrect mask or goggles appearance for {item}")
                permissions.add((item, owner, 1, 1))
                paths.append(item.encode() + b"\0")
            hair_loadouts[name, gender] = [(b"DEFA", paths[0]), (b"ITMS", b"".join(paths))]

    # Both witches retain the Human style tiers. The first three additional
    # slots replace the fixed-color clan styles with dyeable player copies.
    hair_table = list(table_rows("customization/hair_assets_skill_mods"))
    # The custom models sharing Human assets retain their original skill gates.
    human_hair = [(item, level, int(level == 1)) for item, owner, level, _, *_ in hair_table
                  if owner == "object/creature/player/shared_human_female.iff"]
    extra_hair = []
    levels = {1: (43, 44, 45, 46, 47, 50, 57, 60, 61, 62, 63, 69, 72, 75),
              4: (51, 71), 5: (52,), 6: (55, 56, 70), 8: (54, 65, 66, 76),
              10: (53, 68), 12: (49, 59, 64, 67)}
    witch_lua = (scripts / hair_scripts / "witch/objects.lua").read_text()
    style_list = re.search(r"ipairs\(\{([^}]+)\}\)", witch_lua)
    expected_styles = sorted(n for ids in levels.values() for n in ids)
    if not style_list or sorted(map(int, style_list[1].split(","))) != expected_styles:
        raise ValueError("Witch hairstyle IDs differ from the Lua registrations")
    for level, numbers in levels.items():
        for number in numbers:
            item = f"object/tangible/hair/witch/shared_hair_witch_female_s{number}.iff"
            appearance = f"appearance/pc_witch_hair_s{number}.sat"
            if (b"appearanceFilename\0\x01" + appearance.encode() + b"\0" not in read(item)
                    or direct_asset_variables(appearance).get("/private/index_color_1") != ("palette/pc_hair_hum.pal", 0)):
                raise ValueError(f"Incorrect hairstyle or unavailable dye for {item}")
            extra_hair.append((item, level, int(level == 1)))
    grant = (scripts / hair_scripts / "witch/serverobjects.lua").read_text()
    if any(f'"object/creature/player/{name}_female.iff"' not in grant for name in (*witches, "chiss")):
        raise ValueError("Missing female hairstyle permission in server templates")
    for name in (*witches, "chiss"):
        owner = f"object/creature/player/shared_{name}_female.iff"
        permissions.update((item, owner, level, enabled) for item, level, enabled in human_hair + extra_hair)
        paths = [item.encode() + b"\0" for item, key, *_ in hair_table if key == owner]
        if len(paths) != 68 or paths[0] != b"object/tangible/hair/human/shared_hair_human_female_s01.iff\0":
            raise ValueError(f"Incomplete hairstyle list or incorrect default for {name}")
        hair_loadouts[name, "female"] = [(b"DEFA", paths[0]), (b"ITMS", b"".join(paths))]
    for name in HUMANOID_CONTROLS:
        for gender in models[name]:
            if not uses_human_hairstyles(name, gender):
                continue
            human = f"object/creature/player/shared_human_{gender}.iff"
            owner = human.replace("shared_human_", f"shared_{name}_")
            permissions.update((item, owner, level, enabled) for item, key, level, enabled, *_ in hair_table
                               if key == human)
    checked_styles = (*styles, "witch", "marauder", *human_templates, *HUMANOID_CONTROLS)
    actual = {tuple(row[:4]) for row in hair_table
              if row[1].endswith("/shared_chiss_female.iff") or any(
                  f"/{name}/" in row[0] or f"/shared_{name}_" in row[1] for name in checked_styles)}
    if actual != permissions:
        raise ValueError(f"Incorrect style permissions for creation or Image Designer: {actual ^ permissions}")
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
        for name in (*BODY_PATTERN_SPECIES, *HUMANOID_CONTROLS):
            for gender in models[name]:
                if name == "talz":
                    if items[f"shared_{name}_{gender}"]:
                        raise ValueError(f"Unexpected {table} loadout for {name}_{gender}")
                    continue
                expected = items[f"shared_human_{gender}"]
                if hair and not uses_human_hairstyles(name, gender):
                    expected = hair_loadouts.get((name, gender), [])
                if (not hair and not expected) or items[f"shared_{name}_{gender}"] != expected:
                    raise ValueError(f"Incorrect {table} loadout for {name}_{gender}")
    print(f"Verified {len(loadouts)} loadout lists for all {len(registered_paths)} models")
    age_rows = [r for r in table_rows("customization/customization_data") if r[3] == "age" or r[4] == "index_age"]
    body_age = ("abyssin", "aqualish", "chiss", "arcona", "bith", "duros", "feeorin", "firrerreo", "gotal", *BODY_PATTERN_SPECIES)
    appearances = set()
    assets = set()
    species_ids = {"kubaz": 39, "marauder": 40, "dantari": 16, "devaronian": 49, "undead": 0,
                   "gamorrean": 25, "jenet": 0, "talz": 0, **dict.fromkeys(human_templates, 0)}
    for path in resource_names("object/tangible/hair/**/shared_*.iff"):
        assets.add(re.search(rb"appearanceFilename\x00\x01([^\x00]+)", read(path))[1])
        check_crc(path)
    for name, gender in players:
        key = f"{name}_{gender}"
        shared = f"object/creature/player/shared_{key}.iff"
        template = read(shared)
        appearance = re.search(rb"appearanceFilename\x00\x01([^\x00]+)", template)[1]
        gender_field = b"gender\0\x01 " + struct.pack("<I", int(gender == "female"))
        if appearance in appearances or gender_field not in template:
            raise ValueError(f"Duplicate appearance or incorrect gender for {key}")
        if name in species_ids:
            species_field = b"species\0\x01 " + struct.pack("<I", species_ids[name])
            label = b"objectName\0\x01\x01species\0\x01" + name.encode() + b"\0"
            if species_field not in template or label not in template:
                raise ValueError(f"Incorrect species ID or name for {key}")
        if name in human_templates or name in HUMANOID_CONTROLS:
            if name == "talz":
                data = f"clientdata/player/pc_fixed_{gender}.cdf"
            else:
                data = f"clientdata/player/client_shared_player_human_{gender[0]}.cdf"
            if b"clientDataFile\0\x01" + data.encode() + b"\0" not in template:
                raise ValueError(f"Incorrect wearable client data for {key}")
            scale = (0.89, 1.11) if gender == "male" else (0.83, 1.08)
            if name == "talz":
                scale = (1.10, 1.30) if gender == "male" else (1.05, 1.25)
            if name in ("palliduvan", "undead"):
                scale = (0.90, 1.10)
            if b"scale\0\x03 " + struct.pack("<ff", *scale) not in template:
                raise ValueError(f"Incorrect height range for {key}")
        appearances.add(appearance)
        if name in body_age or name in HUMANOID_CONTROLS:
            panel = "body"
            rows = [r for r in age_rows if r[0] == key]
            if (len(rows) != 1 or rows[0][1:7] != [panel, "hslider", "age", "index_age", 0, 0]
                    or rows[0][11:18] != [1, 0, 0, 0, "face", 12, "physical"]):
                raise ValueError(f"Incorrect Age setting or Image Designer requirement for {key}")
        if name in HUMANOID_CONTROLS:
            check_humanoid_controls(name, gender, appearance.decode())
        elif name == "abyssin":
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
        elif name in ("kubaz", "marauder"):
            check_kubaz_marauder(name, gender, appearance.decode())
        elif name in ("nautolan", "neimoidian"):
            check_nautolan_neimoidian(name, gender, appearance.decode())
        elif name in ("nikto", "quarren"):
            check_nikto_quarren(name, gender, appearance.decode())
        elif name in ("togruta", "weequay"):
            check_togruta_weequay(name, gender, appearance.decode())
        elif name in ("nightsister", "smc", "palliduvan"):
            check_female_customization(name, appearance.decode())
        assets.update(re.findall(rb"clientdata/player/pc_[a-z0-9_]+\.cdf", template))
        check_crc(shared)
    print(f"{len(players)} patch player templates have distinct appearances and valid CRCs")
    check_player_assets(appearances | assets)


if __name__ == "__main__":
    check_archive()
    check_menu()
    roster = registered_models()
    check_outfit_preview()
    check_templates(roster)
    check_original_models()
    check_age_effects()
    check_starting_data(roster)
    check_customization(roster)
