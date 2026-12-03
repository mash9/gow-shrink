from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b'DDS '
HEAD = 128
DX10_HEAD = 20
PITCH = 0x8
LINEAR = 0x80000
FOURCC = 0x4
CUBEMAP = 0x200
VOLUME = 0x200000
DX10_CUBE = 0x4
BLOCK = {b'DXT1': 8, b'DXT2': 16, b'DXT3': 16, b'DXT4': 16, b'DXT5': 16,
         b'ATI1': 8, b'BC4U': 8, b'BC4S': 8, b'ATI2': 16, b'BC5U': 16, b'BC5S': 16}
DXGI_BLOCK = {**{f: 8 for f in (70, 71, 72, 79, 80, 81)},
              **{f: 16 for f in (73, 74, 75, 76, 77, 78, 82, 83, 84, 94, 95, 96, 97, 98, 99)}}
DXGI_BITS = {2: 128, 10: 64, 11: 64, 13: 64, 16: 64, 24: 32, 26: 32, 28: 32, 29: 32, 31: 32, 41: 32, 49: 16,
             54: 16, 56: 16, 61: 8, 65: 8, 87: 32, 88: 32, 91: 32, 93: 32}


@dataclass(frozen=True)
class Info:
    width: int
    height: int
    mips: int
    levels: tuple[int, ...]
    head: int
    flags: int
    block: int
    bits: int

    @property
    def max_dim(self) -> int:
        return max(self.width, self.height)


def _level(w: int, h: int, block: int, bits: int) -> int:
    if block:
        return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block
    return w * h * bits // 8


def info(data: bytes, size: int | None = None) -> Info | str:
    if len(data) < HEAD or data[:4] != MAGIC:
        return 'no DDS header'
    flags, height, width, _, depth, mips = struct.unpack_from('<6I', data, 8)
    pf_flags, = struct.unpack_from('<I', data, 80)
    fourcc = data[84:88]
    bits, = struct.unpack_from('<I', data, 88)
    caps2, = struct.unpack_from('<I', data, 112)
    if caps2 & CUBEMAP:
        return 'cube map'
    if caps2 & VOLUME or depth > 1:
        return 'volume texture'
    head = HEAD
    block = 0
    if pf_flags & FOURCC and fourcc == b'DX10':
        if len(data) < HEAD + DX10_HEAD:
            return 'DX10 header is cut short'
        fmt, dim, misc, count, _ = struct.unpack_from('<5I', data, HEAD)
        head = HEAD + DX10_HEAD
        if misc & DX10_CUBE:
            return 'cube map'
        if count > 1:
            return 'texture array'
        if dim != 3:
            return f'DX10 resource dimension {dim}'
        if fmt in DXGI_BLOCK:
            block = DXGI_BLOCK[fmt]
        elif fmt in DXGI_BITS:
            bits = DXGI_BITS[fmt]
        else:
            return f'DXGI format {fmt}'
    elif pf_flags & FOURCC:
        if fourcc not in BLOCK:
            return f'format {fourcc!r}'
        block = BLOCK[fourcc]
    elif bits not in (8, 16, 24, 32):
        return f'{bits}-bit uncompressed format'
    if not width or not height:
        return 'zero size'
    mips = max(1, mips)
    levels = []
    w, h = width, height
    for _ in range(mips):
        levels.append(_level(w, h, block, bits))
        w, h = max(1, w // 2), max(1, h // 2)
    if head + sum(levels) != (len(data) if size is None else size):
        return 'size does not match its mip chain'
    return Info(width, height, mips, tuple(levels), head, flags, block, bits)


def drop(data: bytes, d: Info, n: int) -> bytes:
    if not 0 < n < d.mips:
        raise ValueError(f'cannot remove {n} of {d.mips} mip levels')
    out = bytearray(data[:d.head])
    w, h = max(1, d.width >> n), max(1, d.height >> n)
    struct.pack_into('<II', out, 12, h, w)
    struct.pack_into('<I', out, 28, d.mips - n)
    if d.flags & LINEAR:
        struct.pack_into('<I', out, 20, d.levels[n])
    elif d.flags & PITCH:
        pitch = max(1, (w + 3) // 4) * d.block if d.block else (w * d.bits + 7) // 8
        struct.pack_into('<I', out, 20, pitch)
    out += data[d.head + sum(d.levels[:n]):]
    return bytes(out)
