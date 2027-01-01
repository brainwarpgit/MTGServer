"""Resolve each social against the configured TREs for every creation model."""

from functools import lru_cache
from pathlib import Path
import re
import struct
import zlib

from build import HEADER, LAYERS, OUTPUT, RECORD, filename_crc
from verify_creation import (HUMANOID_CONTROLS, ORIGINAL_MODELS, SCULPTED_FEATURES, check_menu, chunks,
                             registered_models, table_rows)


def archive_index(path):
    with path.open("rb") as source:
        version, count, offset, rc, rs, nc, ns, length = HEADER.unpack(source.read(HEADER.size))
        if version != b"EERT5000":
            raise ValueError(f"Expected version 5 TRE in {path}")
        source.seek(offset)
        records, names = source.read(rs), source.read(ns)
    if rc:
        records = zlib.decompress(records)
    if nc:
        names = zlib.decompress(names)
    if len(records) != count * RECORD.size or len(names) != length:
        raise ValueError(f"Bad index in {path}")
    for _, size, pos, codec, compressed, start in RECORD.iter_unpack(records):
        key = names[start:names.index(0, start)].decode("latin1").lower().replace("\\", "/")
        if key.startswith(("appearance/", "object/creature/player/", "object/tangible/hair/", "datatables/chat/",
                           "datatables/creation/", "string/")):
            yield key, (path, pos, size, codec, compressed)


def resource(record):
    path, pos, size, codec, compressed = record
    with path.open("rb") as source:
        source.seek(pos)
        data = source.read(compressed if codec else size)
    if codec:
        data = zlib.decompress(data)
    if not size or len(data) != size:
        raise ValueError(f"Empty or truncated record in {path} at {pos}")
    return data


def load_archives(include_patch=True):
    conf = Path(__file__).resolve().parents[1] / "bin/conf"
    paths = {}
    patches = [layer.name + ".tre" for layer in LAYERS]
    files = []
    for name in ("config.lua", "config-local.lua"):
        path = conf / name
        if not path.is_file():
            continue
        text = re.sub(r"--[^\n]*", "", path.read_text())
        section = re.search(r"\bTreFiles\s*=\s*\{([^}]+)\}", text)
        if not section:
            continue
        latest = re.search(r'\bLatestTre\s*=\s*"([^"]+)"', text)
        files = re.findall(r'^\s*"([^"]+\.tre)"', section[1], re.M)
        if (not latest or latest[1] != OUTPUT.name or files[:len(patches)] != patches
                or set(patches).intersection(files[len(patches):])):
            raise ValueError(f"Expected LatestTre {OUTPUT.name} and priority order {patches} in {path}")
    if not files:
        raise ValueError(f"No TreFiles list found in {conf}")
    for filename in reversed(files[len(patches):]):
        paths.update(archive_index(OUTPUT.parent / filename))
    # Keep comparing the localized social text against the pre-024 originals.
    original = {k: v for k, v in paths.items() if k.endswith("/socials.stf")}
    for filename in reversed(patches if include_patch else patches[1:]):
        paths.update(archive_index(OUTPUT.parent / filename))
    return paths, original


def stf(data):
    count, = struct.unpack_from("<I", data, 9)
    pos = 13
    rows = {}
    for _ in range(count):
        number, crc, size = struct.unpack_from("<III", data, pos)
        pos += 12
        rows[number] = (crc, data[pos:pos + size * 2].decode("utf-16le").split("\n"))
        pos += size * 2
    result = {}
    for _ in range(count):
        number, size = struct.unpack_from("<II", data, pos)
        pos += 8
        result[data[pos:pos + size].decode()] = (number, *rows[number])
        pos += size
    if pos != len(data) or len(result) != count:
        raise ValueError("Invalid social string table")
    return result


def social_slots(read, original):
    rows = dict(chunks(read("datatables/chat/social_types.iff"), 24))[b"ROWS"]
    count, = struct.unpack_from("<I", rows)
    names = {key.decode().lower() for key in rows[4:-1].split(b"\0")[::2]}
    if len(names) != count:
        raise ValueError("Unexpected social types table")
    expected = {}
    for lang in ("en", "ja"):
        path = f"string/{lang}/socials.stf"
        before, after = stf(resource(original[path])), stf(read(path))
        if before.keys() != after.keys() or not names <= after.keys():
            raise ValueError(f"Changed or missing social keys in {path}")
        for key, (number, crc, lines) in after.items():
            old_num, old_crc, old = before[key]
            if (number, crc, lines[0], lines[4:]) != (old_num, old_crc, old[0], old[4:]):
                raise ValueError(f"Changed command or message in {path} for {key}")
            if key not in names:
                if lines != old:
                    raise ValueError(f"Changed unregistered entry {key}")
                continue
            values = tuple(line.strip() for line in lines[1:4])
            if len(values) != 3 or not all(re.fullmatch("[a-z0-9_]+", v) for v in values):
                raise ValueError(f"Invalid animation in {lang} for {key} {values}")
            if expected.setdefault(key, values) != values:
                raise ValueError(f"Language mismatch for {key}")
    print(f"{count} socials with matching animations in English and Japanese, original messages preserved")
    return {action for values in expected.values() for action in values}


def action_map(data):
    # The root action block includes MVAC pairs for standing and moving.
    root = next(chunks(data, 24))[1]
    block = next(v for t, v in chunks(root, 4) if t == b"FORM" and v[:4] == b"ACTS")
    actions = {}
    for tag, body in chunks(block, 4):
        if tag == b"ACTN":
            entries = [body]
        elif tag == b"FORM" and body[:4] == b"MVAC":
            entries = [v for t, v in chunks(body, 4) if t == b"ACTN"]
        else:
            continue
        name = entries[0].split(b"\0")[0].decode()
        actions[name] = {v.split(b"\0")[1].decode() for v in entries}
    return actions


def fields(data):
    for tag, value in chunks(data):
        if tag == b"FORM":
            yield from fields(value[4:])
        else:
            yield tag, value


PLAYER_BODY_TABLES = {
    "gamorrean": "pc_react", "jenet": "pc_all_m", "talz": "pc_react",
    "dantari": "all_m", "devaronian": "pc_all_m", "undead": "pc_zombie",
    "duros": "pc_glance", "feeorin": "pc_react",
    "firrerreo": "pc_all_m", "gotal": "pc_glance",
    "gran": "pc_glance", "gungan": "pc_react",
    "iktotchi": "pc_all_m", "ishi_tib": "pc_glance",
    "kel_dor": "pc_react", "klatooinian": "pc_react",
    "kubaz": "pc_react", "marauder": "pc_all_m",
    "nautolan": "pc_glance", "neimoidian": "pc_react",
    "nikto": "pc_react", "quarren": "pc_react",
    "togruta": "pc_react", "weequay": "pc_react",
    "nightsister": "pc_all_m", "smc": "pc_all_m", "palliduvan": "pc_all_m",
}


def check_player_face(read, species, gender, sat, paths):
    # A LAT may resolve every action even when no mesh vertex moves with
    # the face. Check the closest head mesh where facial detail is present.
    face = f"appearance/skeleton/hum_{gender[0]}_face.skt"
    body = "appearance/skeleton/pc_talz.skt" if species == "talz" else "appearance/skeleton/all_b.skt"
    table = PLAYER_BODY_TABLES[species]
    if paths != [body, f"appearance/lat/{table}.lat", face, "appearance/lat/hum_m_face.lat"]:
        raise ValueError(f"Incorrect player emote tables in {sat}")
    head = f"appearance/mesh/{Path(sat).stem}_head_l0.mgn"
    fields = dict(chunks(read(head), 24))
    if fields[b"SKTM"] != f"{body}\0{face}\0".encode():
        raise ValueError(f"Incorrect head skeletons in {head}")
    names = fields[b"XFNM"].rstrip(b"\0").decode().split("\0")
    weighted = {names[i] for i, weight in struct.iter_unpack("<If", fields[b"TWDT"]) if weight > 0}
    required = {"jaw", "uppercenterlip"}
    required.update(side + part for side in "lr" for part in ("eye", "lid", "brow1", "brow2", "smile", "lowerlip"))
    if required - weighted:
        raise ValueError(f"Unused facial joints in {head}: {sorted(required - weighted)}")


def moving_joints(data):
    """Exclude identity tracks which reference a joint but leave it at rest."""
    compressed = data[8:12] == b"CKAT"
    fmt = "<BhB3h" if compressed else "<BiI3i"
    identity = bytes.fromhex("9f9f9ffffce73f") if compressed else struct.pack("<4f", 1, 0, 0, 0)
    values = dict(fields(data))
    for tag, block in fields(data):
        if tag != b"XFIN":
            continue
        name, _, record = block.partition(b"\0")
        rotation, index, translation, *offsets = struct.unpack(fmt, record)
        i = index * len(identity)
        if (rotation or translation or values[b"SROT"][i:i + len(identity)] != identity
                or any(abs(struct.unpack_from("<f", values[b"STRN"], j * 4)[0]) > 1e-5 for j in offsets)):
            yield name.lower()


def check_original_face(read, sat, paths, actions, bones, table, moving):
    base = sat.replace("/pc_", "/")
    if dict(chunks(read(sat), 24))[b"LATX"] != dict(chunks(read(base), 24))[b"LATX"]:
        raise ValueError(f"Changed native animation tables for {sat}")
    check_face_motion(read, sat, paths, actions, bones, table, moving)


def check_face_motion(read, sat, paths, actions, bones, table, moving):
    head = f"appearance/mesh/{Path(sat).stem}_head_l0.mgn"
    parts = dict(chunks(read(head), 24))
    names = parts[b"XFNM"].rstrip(b"\0").lower().split(b"\0")
    weighted = {names[i] for i, weight in struct.iter_unpack("<If", parts[b"TWDT"]) if weight > 0}
    skeleton, lat = paths[-2:]
    animated = weighted & bones(skeleton)
    for action in actions:
        if not any(animated & moving(clip.decode().lower()) for clip in table(lat).get(action, ())):
            raise ValueError(f"No weighted facial movement for {action} on {head}")


def check_preview_rigs(read, models):
    """The two outfit states must have the same geometry and animated joints."""
    players = {f"object/creature/player/shared_{species}_{gender}.iff"
               for species, genders in models.items() for gender in genders}
    hair = {item for item, owner, *_ in table_rows("customization/hair_assets_skill_mods")
            if owner in players}

    @lru_cache(None)
    def joints(path):
        data = read(path)
        header, *levels = chunks(data, 24)
        if (data[8:12] != b"SLOD" or header != (b"INFO", struct.pack("<H", len(levels)))
                or len(levels) < 2 or levels[0] != levels[1]
                or levels[0][0] != b"FORM" or not levels[0][1].startswith(b"SKTM")):
            raise ValueError(f"Outfit toggle changes or drops the skeleton in {path}")
        names = dict(chunks(levels[0][1], 16))[b"NAME"]
        return set(names.lower().rstrip(b"\0").split(b"\0"))

    @lru_cache(None)
    def mesh_joints(path):
        header, *levels = chunks(read(path), 24)
        if (header != (b"INFO", struct.pack("<H", len(levels))) or len(levels) < 2
                or levels[0][0] != b"NAME" or levels[0] != levels[1]):
            raise ValueError(f"Outfit toggle changes the model in {path}")
        mesh = levels[0][1][:-1].decode()
        names = dict(chunks(read(mesh), 24))[b"XFNM"]
        return set(names.lower().rstrip(b"\0").split(b"\0"))

    for obj in sorted(players | hair):
        sat = re.search(rb"appearanceFilename\0\x01([^\0]+)", read(obj))[1].decode()
        parts = dict(chunks(read(sat), 24))
        rigs = parts[b"SKTI"][:-1].decode().split("\0")[::2]
        available = set().union(*(joints(path) for path in rigs))
        for path in parts[b"MSGN"][:-1].decode().split("\0"):
            missing = mesh_joints(path) - available
            if missing:
                raise ValueError(f"Missing preview joints on {sat} for {path}: {sorted(missing)}")
    print(f"Identical preview meshes and rigs verified for {len(players)} models and {len(hair)} hair objects "
          f"({mesh_joints.cache_info().currsize} mesh groups, {joints.cache_info().currsize} skeletons)")


def main():
    index, original = load_archives()

    def read(path):
        return resource(index[path])

    requested = social_slots(read, original)
    actions = action_map(read("appearance/ash/all_b.ash"))
    required = set().union(*(actions[action] for action in requested))

    @lru_cache(None)
    def table(path):
        header, *records = chunks(read(path), 24)
        if header != (b"INFO", b"appearance/ash/all_b.ash\0" + struct.pack("<H", len(records))):
            raise ValueError(f"Bad action hierarchy or row count in {path}")
        entries = {}
        crcs = []
        for tag, value in records:
            if tag != b"FORM" or value[:4] != b"ANIM":
                raise ValueError(f"Invalid logical animation in {path}")
            name = next(chunks(value, 4))[1][:-1]
            crcs.append(filename_crc(name))
            if name.decode() in required:
                entries[name.decode()] = re.findall(rb"appearance/animation/[^\0]+?\.ans", value)
        if crcs != sorted(crcs) or (index[path][0] == OUTPUT and len(set(crcs)) != len(crcs)):
            raise ValueError(f"Unsorted or duplicate animation names in {path}")
        return entries

    @lru_cache(None)
    def bones(path):
        return set(next(v for t, v in fields(read(path)) if t == b"NAME").lower().split(b"\0"))

    @lru_cache(None)
    def tracks(path):
        data = read(path)
        if data[8:12] not in (b"KFAT", b"CKAT"):
            raise ValueError(f"Unknown animation format in {path}")
        return {v.split(b"\0")[0].lower() for t, v in fields(data) if t == b"XFIN"}

    @lru_cache(None)
    def moving(path):
        return set(moving_joints(read(path)))

    faces = {action for action in required if action.startswith("face_")}
    checked = 0
    check_preview_rigs(read, check_menu())
    for species, genders in registered_models().items():
        for gender in genders:
            player = read(f"object/creature/player/shared_{species}_{gender}.iff")
            sat = re.search(rb"appearanceFilename\0\x01([^\0]+)", player)[1].decode()
            links = dict(chunks(read(sat), 24))[b"LATX"]
            count, = struct.unpack_from("<H", links)
            paths = links[2:-1].decode().split("\0")
            if len(paths) != 2 * count:
                raise ValueError(f"Incomplete animation links in {sat}")
            if species in PLAYER_BODY_TABLES:
                check_player_face(read, species, gender, sat, paths)
            if species in SCULPTED_FEATURES:
                standard = table("appearance/lat/all_m.lat")
                if not {b"hold_l", b"hold_r"} <= bones(paths[0]):
                    raise ValueError(f"Missing weapon attachments on {sat}")
                for action in required - faces:
                    if not standard.get(action) or table(paths[1]).get(action) != standard[action]:
                        raise ValueError(f"Missing player gesture {action} on {sat}")
            if species in HUMANOID_CONTROLS:
                check_face_motion(read, sat, paths, faces, bones, table, moving)
                if species == "undead":
                    for action in ("emt_drink_01_ag", "emt_claw", "emt_search"):
                        if table(paths[1]).get(action) != table("appearance/lat/all_m.lat").get(action):
                            raise ValueError(f"Unexpected Undead emote mapping for {action}")
            if species in ORIGINAL_MODELS:
                check_original_face(read, sat, paths, faces, bones, table, moving)
                checked += 1
            resolved = set()
            for skeleton, lat in zip(paths[::2], paths[1::2]):
                for name, clips in table(lat).items():
                    for clip in clips:
                        if not tracks(clip.decode().lower()) & bones(skeleton):
                            raise ValueError(f"{clip} has no matching joint on {skeleton}")
                        resolved.add(name)
            if required - resolved:
                raise ValueError(f"Unresolved actions on {sat} {sorted(required - resolved)}")
    print(f"{len(faces)} facial actions drive weighted joints on all {checked} original player models")
    print(f"Verified facial motion on both models of {', '.join(HUMANOID_CONTROLS)}")
    print(f"{len(requested)} actions, {len(required)} logical animations and "
          f"{tracks.cache_info().currsize} clips resolved across the roster")


if __name__ == "__main__":
    main()
