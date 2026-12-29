"""Check the packaged MTG player roster against the menu, Lua and client data."""

import io
import re
import struct
import xml.etree.ElementTree as ET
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


def read_registry():
    data = read("misc/object_template_crc_string_table.iff")
    if data[8:12] != b"CSTB" or data[20:24] != b"0000":
        raise ValueError("Unexpected template registry format")
    pos = 24
    chunks = {}
    while pos < len(data):
        tag, size = struct.unpack_from(">4sI", data, pos)
        pos += 8
        chunks[tag] = data[pos:pos + size]
        pos += size
    count, = struct.unpack("<I", chunks[b"DATA"])
    crcs = struct.unpack(f"<{count}I", chunks[b"CRCT"])
    offsets = struct.unpack(f"<{count}I", chunks[b"STRT"])
    if list(crcs) != sorted(set(crcs)):
        raise ValueError("Unsorted or duplicate object template CRCs")
    return dict(zip(crcs, offsets)), chunks[b"STNG"]


def check_player_assets(appearances):
    # Shared NPC resources come from the base archives. Player-only overrides
    # and their private mesh and skeleton references must travel together.
    pending = list(appearances)
    checked = set()
    while pending:
        path = pending.pop()
        if path in checked or b"/pc_" not in path:
            continue
        data = read(path.decode("ascii"))
        checked.add(path)
        pending.extend(re.findall(rb"(appearance/(?:mesh/|skeleton/)?pc_[a-z0-9_]+\.(?:sat|lmg|mgn|skt))\0", data))
    print(f"{len(checked)} player-specific appearance resources verified")


def check_templates(models):
    lua = SOURCE.parents[1] / "bin/scripts/object/creature/player/humanoid_players.lua"
    players = re.findall(r'^addAppearance\("([a-z_]+)", "(male|female)"\)', lua.read_text(), re.M)
    if not players or len(players) != len(set(players)):
        raise ValueError("Missing or duplicate Lua player registrations")
    expected = {(name, gender) for name, _ in players for gender in models[name]}
    if set(players) != expected:
        raise ValueError(f"Menu and Lua differ for {expected ^ set(players)}")

    lookup, strings = read_registry()
    loadouts = {
        path.name: path.read_bytes() for path in (SOURCE / "creation").glob("*.iff")
        if path.name.startswith(("profession_defaults_", "default_pc_"))
    }
    if not {"default_pc_equipment.iff", "default_pc_hairstyles.iff"} <= loadouts.keys():
        raise ValueError("Missing creation loadouts")
    appearances = set()
    for name, gender in players:
        key = f"{name}_{gender}"
        shared = f"object/creature/player/shared_{key}.iff"
        template = read(shared)
        appearance = re.search(rb"appearanceFilename\x00\x01([^\x00]+)", template)[1]
        gender_field = b"gender\0\x01 " + struct.pack("<I", int(gender == "female"))
        if appearance in appearances or gender_field not in template:
            raise ValueError(f"Duplicate appearance or incorrect gender for {key}")
        appearances.add(appearance)
        for filename in (shared, shared.replace("shared_", "")):
            path = filename.encode()
            if not strings.startswith(path + b"\0", lookup[filename_crc(path)]):
                raise ValueError(f"CRC mapping mismatch for {filename}")
        for table, contents in loadouts.items():
            if contents.count(shared.encode() + b"\0") != 1:
                raise ValueError(f"Expected one {key} record in {table}")
    print(f"{len(players)} humanoid templates have distinct appearances, CRCs and loadout records")
    check_player_assets(appearances)


if __name__ == "__main__":
    check_archive()
    check_templates(check_menu())
