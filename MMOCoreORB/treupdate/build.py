"""Pack the current incremental MTG patch into a version 5 TRE archive."""

import hashlib
import os
from pathlib import Path
import struct
import tempfile
import zlib

SOURCE = Path(__file__).resolve().parent / "mtg_patch_025"
# Keep the preceding patch separate. The client resolves matching paths
# from the highest-priority archive first, including zero-byte overrides.
LAYERS = (SOURCE, SOURCE.with_name("mtg_patch_024"))
OUTPUT = Path("/home/swgemu/workspace/tre") / (SOURCE.name + ".tre")
HEADER = struct.Struct("<8s7I")
RECORD = struct.Struct("<6I")


def resource_path(name):
    for layer in LAYERS:
        path = layer / name
        if path.is_file():
            return path
    return SOURCE / name


def resource_names(pattern):
    return sorted({p.relative_to(layer).as_posix() for layer in LAYERS
                   for p in layer.glob(pattern) if p.is_file()})


def filename_crc(name):
    # SWG uses the non-reflected CRC-32/BZIP2 variant for resource names.
    crc = 0xFFFFFFFF
    for byte in name:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return crc ^ 0xFFFFFFFF


def collect_files(source):
    files = {}
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if not path.is_file() or any(part.startswith(".") for part in relative.parts):
            continue
        name = relative.as_posix().lower().encode("ascii")
        if name in files:
            raise ValueError(f"Duplicate TRE name for {path} and {files[name]}")
        files[name] = path
    if not files:
        raise ValueError(f"No patch files found in {source}")
    return sorted((filename_crc(name), name, path) for name, path in files.items())


def pack(stream, entries):
    records, names, checksums = bytearray(), bytearray(), bytearray()
    stream.seek(HEADER.size)
    for crc, name, path in entries:
        raw = path.read_bytes()
        stored = zlib.compress(raw, 9)
        codec = 2
        if len(stored) >= len(raw):
            stored, codec = raw, 0
        records += RECORD.pack(crc, len(raw), stream.tell(), codec,
                               len(stored) if codec else 0, len(names))
        names += name + b"\0"
        checksums += hashlib.md5(stored, usedforsecurity=False).digest()
        stream.write(stored)

    offset = stream.tell()
    stream.write(records)
    stream.write(names)
    stream.write(checksums)
    stream.seek(0)
    stream.write(HEADER.pack(b"EERT5000", len(entries), offset, 0, len(records),
                             0, len(names), len(names)))


def build(source=SOURCE, output=OUTPUT):
    entries = collect_files(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Replace the active archive only after the whole patch has been written.
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        temporary = Path(staging) / output.name
        with temporary.open("wb") as stream:
            pack(stream, entries)
        os.replace(temporary, output)
    print(f"Packed {len(entries)} files into {output}")


if __name__ == "__main__":
    build()
