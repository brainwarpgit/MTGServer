"""Sync character creation choices with Core3, retaining all existing character data."""

import re
import xml.etree.ElementTree as ET

from build import SOURCE, resource_path
from verify_creation import check_menu, enabled_species, registered_models


def new_row(name, genders):
    # Restore a previously hidden species using the standard camera and names.
    both = len(genders) == 2
    attrs = {"canChangeGender": "true" if both else "false"}
    if not both:
        fixed = next(iter(genders)).title()
        attrs["fixedGenderStyle"] = f"/Styles.buttons.gender{fixed}.rs_default"
    for gender in ("female", "male"):
        model = gender if both else next(iter(genders))
        attrs[f"appearance{gender}"] = f"object/creature/player/shared_{name}_{model}.iff"
    attrs.update(cameraoffsetmaxy="1.6", cameraoffsetmaxz="1", cameraoffsety="0.9", cameraoffsetz="5",
                 description=f"@player_species:desc_{name}", localdescription=f"[@player_species:desc_{name}]",
                 LocalText=f"[@player_species:name_{name}]", Name=name, skill=f"species_{name}",
                 Text=f"@player_species:name_{name}")
    props = "".join(f"\t\t\t\t{k}='{v}'\r\n" for k, v in attrs.items())
    return f"\t\t\t<Data\r\n{props}\t\t\t/>\r\n".encode()


def sync(data, enabled, registered):
    section = re.search(rb"<DataSource\s+Name='SpeciesSelection'\s*>\r?\n(.*?)\t\t</DataSource>", data, re.S)
    if not section:
        raise ValueError("No SpeciesSelection data source")
    existing = {}
    for row in re.findall(rb"\t\t\t<Data\s+.*?/>\r?\n", section[1], re.S):
        existing[ET.fromstring(row).attrib["Name"]] = row
    if b"".join(existing.values()) != section[1]:
        raise ValueError("Unexpected or duplicate species row")
    if set(enabled) - registered.keys():
        raise ValueError(f"Unregistered creation species {set(enabled) - registered.keys()}")
    rows = b"".join(existing.get(name) or new_row(name, registered[name]) for name in enabled)
    return data[:section.start(1)] + rows + data[section.end(1):]


if __name__ == "__main__":
    path = SOURCE / "ui/ui_avatardata.inc"
    before = resource_path("ui/ui_avatardata.inc").read_bytes()
    after = sync(before, enabled_species(), registered_models())
    if after != before:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(after)
    check_menu()
