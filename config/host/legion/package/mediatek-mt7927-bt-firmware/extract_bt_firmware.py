"""Copy one firmware file out of the mtkwlan.dat container in MediaTek's Windows driver zip.

Usage: python extract_bt_firmware.py <driver zip> <file name> <output file>

mtkwlan.dat lists its files as entries: the file's name (ASCII, NUL padded),
an optional 14-digit timestamp, then, at the next 4-byte boundary, the file's
offset and size in the container (two little-endian u32).
"""

import struct
import sys
import zipfile


def extract(container: bytes, name: str) -> bytes:
    """Return the file ``name`` stored in ``container``."""
    start = container.find(name.encode() + b"\0")
    if start == -1 or container.find(name.encode() + b"\0", start + 1) != -1:
        raise SystemExit(f"{name}: not exactly one entry in mtkwlan.dat")
    position = start + len(name)
    while position < len(container) and container[position] == 0:
        position += 1
    timestamp = container[position:position + 14]
    if len(timestamp) == 14 and timestamp.isdigit():
        position += 14
    position = (position + 3) & ~3
    if position + 8 > len(container):
        raise SystemExit(f"{name}: entry cut short")
    offset, size = struct.unpack_from("<II", container, position)
    if size == 0 or offset + size > len(container):
        raise SystemExit(f"{name}: offset {offset} and size {size} are outside the container")
    return container[offset:offset + size]


def main() -> None:
    driver_zip, name, output = sys.argv[1:]
    with zipfile.ZipFile(driver_zip) as archive:
        container = archive.read("mtkwlan.dat")
    with open(output, "wb") as stream:
        stream.write(extract(container, name))


if __name__ == "__main__":
    main()
