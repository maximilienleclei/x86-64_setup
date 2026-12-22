"""The largest icon of a Windows program (its resources), written as a PNG: extract_icon.py <exe> <png>.
Fails if it has no PNG icon (the setups of today have one)."""

import struct
import sys


def largest_icon(exe: bytes) -> bytes | None:
    pe = struct.unpack_from("<I", exe, 0x3C)[0]
    if exe[pe:pe + 4] != b"PE\0\0":
        return None
    sections, optional_size = struct.unpack_from("<H", exe, pe + 6)[0], struct.unpack_from("<H", exe, pe + 20)[0]
    optional = pe + 24
    directories = optional + (96 if struct.unpack_from("<H", exe, optional)[0] == 0x10B else 112)
    resources = struct.unpack_from("<I", exe, directories + 2 * 8)[0]  # The third data directory
    table = [struct.unpack_from("<8sIIII", exe, optional + optional_size + 40 * i) for i in range(sections)]

    def offset(rva: int) -> int:
        for _, virtual_size, address, raw_size, raw in table:
            if address <= rva < address + max(virtual_size, raw_size):
                return rva - address + raw
        raise ValueError(f"RVA {rva:#x} in no section")
    base = offset(resources)

    def entries(at: int):
        named, numbered = struct.unpack_from("<HH", exe, at + 12)
        return [struct.unpack_from("<II", exe, at + 16 + 8 * i) for i in range(named + numbered)]

    def data(target: int) -> bytes:
        while target & 0x80000000:  # A directory: its first entry (the first language)
            target = entries(base + (target & 0x7FFFFFFF))[0][1]
        rva, size = struct.unpack_from("<II", exe, base + target)
        return exe[offset(rva):offset(rva) + size]
    icons, groups = {}, []
    for kind, target in entries(base):
        if kind in (3, 14):  # RT_ICON, RT_GROUP_ICON
            for name, item in entries(base + (target & 0x7FFFFFFF)):
                if kind == 3:
                    icons[name] = data(item)
                else:
                    groups.append(data(item))
    png = []
    for group in groups:
        for i in range(struct.unpack_from("<H", group, 4)[0]):
            width, *_, icon_id = struct.unpack_from("<BBBBHHIH", group, 6 + 14 * i)
            if icons.get(icon_id, b"").startswith(b"\x89PNG\r\n\x1a\n"):
                png.append((width or 256, icons[icon_id]))
    return max(png, key=lambda p: p[0])[1] if png else None


if __name__ == "__main__":
    with open(sys.argv[1], "rb") as file:
        icon = largest_icon(file.read())
    if icon is None:
        sys.exit(f"{sys.argv[1]}: no PNG icon")
    with open(sys.argv[2], "wb") as file:
        file.write(icon)
