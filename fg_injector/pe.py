"""Tiny PE reader: list DLLs a Windows exe imports (normal + delay-load).

Used to guess the graphics API (DX12 / DX11 / Vulkan) of a game.
"""
from __future__ import annotations

import struct
from pathlib import Path

GRAPHICS = {
    "d3d12.dll": "DX12",
    "d3d11.dll": "DX11",
    "vulkan-1.dll": "Vulkan",
    "d3d9.dll": "DX9",
    "opengl32.dll": "OpenGL",
}


def imported_dlls(path: str | Path) -> set[str]:
    data = Path(path).read_bytes()
    if data[:2] != b"MZ":
        return set()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return set()
    nsec, opt_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    dd = opt + (112 if magic == 0x20B else 96)
    sections = []
    sec = opt + opt_size
    for i in range(nsec):
        vsize, va, rsize, raw = struct.unpack_from("<IIII", data, sec + i * 40 + 8)
        sections.append((va, max(vsize, rsize), raw))

    def off(rva: int) -> int | None:
        for va, size, raw in sections:
            if va <= rva < va + size:
                return rva - va + raw
        return None

    def cstr(o: int) -> str:
        end = data.find(b"\0", o, o + 260)
        return data[o:end].decode("ascii", "replace").lower()

    names: set[str] = set()
    # (data directory index, descriptor size, offset of name RVA inside descriptor)
    for idx, size, name_at in ((1, 20, 12), (13, 32, 4)):
        rva = struct.unpack_from("<I", data, dd + idx * 8)[0]
        o = off(rva) if rva else None
        while o is not None and o + size <= len(data):
            desc = data[o:o + size]
            if desc == b"\0" * size:
                break
            n = off(struct.unpack_from("<I", desc, name_at)[0])
            if n is not None:
                names.add(cstr(n))
            o += size
    return names


def graphics_apis(exe: str | Path) -> list[str]:
    try:
        dlls = imported_dlls(exe)
    except (OSError, struct.error):
        return []
    return [api for dll, api in GRAPHICS.items() if dll in dlls]
