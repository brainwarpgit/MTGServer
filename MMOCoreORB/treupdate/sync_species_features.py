"""Apply the custom species profiles to the current patch, or verify them with --check."""

import argparse
import configparser
import re
import struct
from pathlib import Path

from build import SOURCE, resource_path
from verify_creation import chunks, read, registered_models, table_rows
from verify_emotes import load_archives, resource, stf

PROFILES = Path(__file__).with_name("species_features.ini")
ATTRIBUTES = "Health Strength Constitution Action Quickness Stamina Mind Focus Willpower".split()
BASE_MAX = (1000, 500, 400, 1000, 450, 400, 1000, 500, 500)
STOCK = set("bothan human ithorian moncal rodian sullustan trandoshan twilek wookiee zabrak".split())
# Core3 reads these in DamageOverTimeList and DotPackCommand. They have client
# labels and help text but do not appear in the stock skill boxes.
CONDITION_MODS = {"dissipation_bleeding", "resistance_poison"}


def datatable(name, rows):
    """Keep the original column definitions and row order of these string/integer tables."""
    fields = dict(chunks(read(f"datatables/{name}.iff"), 24))
    values = bytearray(struct.pack("<I", len(rows)))
    for row in rows:
        for value in row:
            if isinstance(value, str):
                values += value.encode("latin1") + b"\0"
            else:
                values += struct.pack("<i", value)
    fields[b"ROWS"] = values

    def chunk(tag, body):
        return struct.pack(">4sI", tag, len(body)) + body

    body = b"".join(chunk(tag, data) for tag, data in fields.items())
    return chunk(b"FORM", b"DTII" + chunk(b"FORM", b"0001" + body))


def strings(name, updates):
    """Replace only the requested string records, keeping IDs and the name index intact."""
    data = read(f"string/en/{name}.stf")
    index = stf(data)
    replacements = {index[key][0]: value.encode("utf-16le") for key, value in updates.items()}
    pos = 13
    output = bytearray(data[:pos])
    for _ in index:
        number, crc, length = struct.unpack_from("<III", data, pos)
        pos += 12
        value = replacements.pop(number, data[pos:pos + 2 * length])
        output += struct.pack("<III", number, crc, len(value) // 2) + value
        pos += 2 * length
    return output + data[pos:]


def guide(config, player_strings, labels):
    """Render the review copy from the same profiles and English labels as the client."""
    attributes, bonuses, entries = [], [], []
    for key in config.sections():
        profile = config[key]
        name = player_strings["name_" + key][2][0]
        link = f"[{name}](#{name.lower().replace(' ', '-')})"
        values = " | ".join(profile["attributes"].split())
        attributes.append(f"| {link} | {values} |")
        mods = []
        for item in profile["specials"].split(","):
            mod, amount = item.split("=")
            mods.append(f"{labels[mod][2][0]} +{amount}")
        bonuses.append(f"| {link} | {', '.join(mods)} |")
        entries.extend([f"### {name}", *profile["description"].splitlines(),
                        f"**Species features**\n\n{profile['feature']}",
                        f"**Design notes and sources**\n\n{profile['basis']}"])

    return "\n\n".join([
        f"# Character creation for the {len(config.sections())} custom species",
        "Select a species in either table to read its creation text, skill description and sources. "
        "The numbers are MTG balance choices informed by the lore. Both models share the same profile. "
        "Nightsister, Palliduvan and Singing Mountain Clan Witch are female only.",
        "## Starting attribute bonuses",
        "Each species adds **900 points** to a starting template of 4,500. Strength, Quickness and "
        "Focus reduce costs for Health, Action and Mind respectively. Constitution, Stamina and Willpower "
        "speed up recovery. See the [SWG manual on the nine attributes]"
        "(https://swgreckoning.org/archive/data/20070128130746/manual_printview_005.html).",
        "\n".join(["| Species | " + " | ".join(ATTRIBUTES) + " |",
                   "| --- |" + " ---: |" * len(ATTRIBUTES), *attributes]),
        "## Species features",
        "Each species has **25 skill modifier points**, following Human's Leadership +10 and Artisan "
        "Experimentation +15. These improve existing mechanics. They grant no new commands, Force powers "
        "or equipment. Group defenses require a trained Squad Leader leading the group. Vendor capacity "
        "requires an earned vendor. Weapon defenses depend on the weapon equipped.",
        "\n".join(["| Species | Skill bonuses |", "| --- | --- |", *bonuses]),
        "## Descriptions and sources", *entries,
        "## In-game checks",
        "An Abyssin Brawler starts with 1,200 Health, 600 Strength and 700 Constitution. "
        "Check the three species bonuses against the table above.",
        "A Singing Mountain Clan Witch Medic starts with 1,100 Mind, 700 Focus and 750 Willpower. "
        "Stat migration should allow Focus from 500 to 700 and Willpower from 550 to 750, "
        "with 5,400 total points.",
        "This guide is generated from the [editable profiles](species_features.ini). "
        "See the [patch instructions](README.md#species-features) for syncing and verification.",
    ]) + "\n"


def profiles():
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(PROFILES.read_text(encoding="utf-8"))
    models = registered_models()
    names = config.sections()
    if len(names) != 33 or set(names) & STOCK or set(names) - models.keys():
        raise ValueError("Expected 33 registered custom species")

    # Only use base TREs for resources missing from the unpacked folder.
    archives, _ = load_archives(include_patch=False)

    def game_file(name):
        return read(name) if resource_path(name).is_file() else resource(archives[name])

    profession_file = "datatables/creation/profession_mods.iff"
    professions = list(table_rows(profession_file, game_file(profession_file)))
    if not professions:
        raise ValueError("No profession modifiers found")
    labels = stf(game_file("string/en/stat_n.stf"))
    help_text = stf(game_file("string/en/stat_d.stf"))
    tables = {name: list(table_rows(name)) for name in
              ("creation/racial_mods", "creation/attribute_limits", "skill/skills")}
    racial = {r[0].rsplit("_", 1)[0]: r for r in tables["creation/racial_mods"]}
    bounds = {r[0].rsplit("_", 1)[0]: r for r in tables["creation/attribute_limits"]}
    skills = tables["skill/skills"]
    species = {r[18]: r for r in skills if r[0].startswith("species_")}
    known = {mod.split("=")[0] for r in skills if r[18] not in names for mod in r[22].split(",")}
    known.update(CONDITION_MODS)
    player_strings = stf(read("string/en/player_species.stf"))
    descriptions, titles, details = {}, {}, {}
    spreads, bonuses = set(), set()
    combinations = 0
    for key in names:
        profile = config[key]
        values = list(map(int, profile["attributes"].split()))
        if len(values) != 9 or min(values) < 0 or sum(values) != 900 or tuple(values) in spreads:
            raise ValueError(f"Invalid or duplicate +900 attributes for {key}")
        spreads.add(tuple(values))
        skill = species[key]
        skill_id = "species_" + key
        if (skill[0] != skill_id or skill[21] != species["human"][21]
                or racial[key][:2] != bounds[key][:2]
                or set(racial[key][:2]) != {key + "_" + gender for gender in models[key]}):
            raise ValueError(f"Incorrect skill, starter certifications or template pair for {key}")
        mods = profile["specials"].split(",")
        if any(not re.fullmatch(r"[a-z0-9_]+=(5|10|15)", mod) for mod in mods):
            raise ValueError(f"Malformed special for {key}")
        points = {k: int(v) for k, v in (mod.split("=") for mod in mods)}
        if (len(points) != len(mods) or sum(points.values()) != 25 or frozenset(points) in bonuses
                or points.keys() - known
                or any(k not in table or not table[k][2][0] for k in points for table in (labels, help_text))):
            raise ValueError(f"Invalid or duplicate species features for {key}")
        bonuses.add(frozenset(points))

        racial[key][2:] = values
        skill[22] = profile["specials"]
        # Stock specialized species add the same offset to both migration bounds.
        ranges = [(300 + n, maximum + n) for n, maximum in zip(values, BASE_MAX)]
        bounds[key][2:] = [n for pair in ranges for n in pair] + [5400]
        for profession, *base in professions:
            start = [offset + value for offset, value in zip(base, values)]
            if (len(base) != 9 or sum(start) != bounds[key][20]
                    or any(not lo <= value <= hi for (lo, hi), value in zip(ranges, start))):
                raise ValueError(f"Invalid starting attributes for {key}/{profession}")
            combinations += len(models[key])

        # The client appends the species skill title and localized modifiers itself.
        lines = [f"\\>024{label}: \\>128+{n}\\>000" for label, n in zip(ATTRIBUTES, values)]
        lore = profile["description"].replace("\n", "\n\n")
        descriptions["desc_" + key] = lore + "\n\n  ATTRIBUTES\n\n" + "\n".join(lines)
        titles[skill_id] = player_strings["name_" + key][2][0] + " Species Features"
        details[skill_id] = profile["feature"]

    result = {f"datatables/{name}.iff": datatable(name, rows) for name, rows in tables.items()}
    result["string/en/player_species.stf"] = strings("player_species", descriptions)
    result["string/en/skl_n.stf"] = strings("skl_n", titles)
    result["string/en/skl_d.stf"] = strings("skl_d", details)
    print(f"{len(names)} distinct +900 profiles, {sum(map(len, bonuses))} bonuses "
          f"and {combinations} model/profession combinations checked")
    return result, guide(config, player_strings, labels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail on stale resources without writing")
    args = parser.parse_args()
    resources, review = profiles()
    changes = {SOURCE / name: value for name, value in resources.items() if value != read(name)}
    document = PROFILES.with_suffix(".md")
    if not document.is_file() or document.read_bytes() != review.encode("utf-8"):
        changes[document] = review.encode("utf-8")
    if args.check and changes:
        raise ValueError(f"Resources out of sync with {PROFILES.name}: {list(changes)}")
    for path, value in changes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        print(f"Updated {path}")
