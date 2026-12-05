from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

from . import ue4

SUMMARY = struct.Struct('<IIQIIiiiii')
NAME_BATCH_OFF = 0x2c
EXPORT_ENTRY_SIZE = 72
UI_GROUP = 'TEXTUREGROUP_UI'
_PF = re.compile(rb'PF_[A-Za-z0-9_]{1,40}\x00')


class ZenError(Exception):
    pass


@dataclass
class Mip:
    rec_off: int
    rec_len: int
    width: int
    height: int
    depth: int
    flags: int
    size: int
    offset: int

    @property
    def inline(self) -> bool:
        return not self.flags & ue4.SEPARATE

    @property
    def max_dim(self) -> int:
        return max(self.width, self.height)

    @property
    def offset_pos(self) -> int:
        return self.rec_off + 4 + (16 if self.flags & ue4.SIZE64 else 8)


@dataclass
class TexturePackage:
    data: bytes
    header_size: int
    export_map_off: int
    export_size: int
    skip_loc: int
    pd_off: int
    pixel_format: str
    num_mips_off: int
    mips: list[Mip] = field(default_factory=list)

    @property
    def width(self) -> int:
        return self.mips[0].width

    @property
    def height(self) -> int:
        return self.mips[0].height

    @property
    def streamed(self) -> list[Mip]:
        return [m for m in self.mips if not m.inline]


def _names(b: bytes) -> list[str]:
    count, nbytes = struct.unpack_from('<II', b, NAME_BATCH_OFF)
    if count == 0:
        return []
    p = NAME_BATCH_OFF + 16 + 8 * count
    heads = struct.unpack_from(f'>{count}H', b, p)
    p += 2 * count
    end = p + nbytes
    out = []
    for h in heads:
        n = h & 0x7fff
        if h & 0x8000:
            out.append(b[p:p + 2 * n].decode('utf-16-le', 'replace'))
            p += 2 * n
        else:
            out.append(b[p:p + n].decode('latin-1'))
            p += n
    if p != end:
        raise ZenError('name batch size mismatch')
    return out


def parse(data: bytes, ubulk_size: int | None = None) -> TexturePackage:
    b = data
    try:
        return _parse(b, ubulk_size)
    except (struct.error, ue4.PackageError) as e:
        raise ZenError(f'truncated package ({e})') from None


def _parse(b: bytes, ubulk_size: int | None) -> TexturePackage:
    if len(b) < 0x40:
        raise ZenError('package is too short')
    has_ver, header_size, _, _, cooked_header_size, _, _, export_map_off, bundles_off, _ = SUMMARY.unpack_from(b, 0)
    if has_ver:
        raise ZenError('unsupported package summary (versioning info present)')
    names = _names(b)
    n_exports, rem = divmod(bundles_off - export_map_off, EXPORT_ENTRY_SIZE)
    if rem:
        raise ZenError('bad export map size')
    if n_exports != 1:
        raise ZenError(f'{n_exports} exports')
    serial_off, serial_size = struct.unpack_from('<QQ', b, export_map_off)
    if serial_off != cooked_header_size or header_size + serial_size != len(b):
        raise ZenError('export does not span the package')
    if 'None' not in names:
        raise ZenError('no None name')
    if UI_GROUP in names:
        raise ZenError('UI texture')
    none_idx = names.index('None')
    delta = cooked_header_size - header_size

    found = None
    for m in _PF.finditer(b, header_size):
        s = m.start() - 4
        if struct.unpack_from('<i', b, s)[0] != m.end() - m.start():
            continue
        pf = m.group()[:-1].decode()
        if pf not in names:
            continue
        pd = s - 12
        q = pd - 24
        if q - 8 < header_size or struct.unpack_from('<II', b, q - 8) != (names.index(pf), 0):
            continue
        if b[q + 8:pd] != bytes(16):
            continue
        t = q + struct.unpack_from('<q', b, q)[0]
        if not pd < t <= len(b) - 8 or struct.unpack_from('<II', b, t) != (none_idx, 0):
            continue
        if found is not None:
            raise ZenError('several platform data blocks')
        found = (pf, pd, q, t)
    if found is None:
        raise ZenError('no texture platform data')
    pf, pd, skip_loc, target = found
    sx, sy, packed = struct.unpack_from('<iiI', b, pd)
    if packed != 1:
        raise ZenError(f'unsupported packed data {packed:#x}')
    r = ue4._Reader(b, pd + 12)
    r.fstring()
    if r.take('<i') != 0:
        raise ZenError('first mip to serialize is not 0')
    num_mips_off = r.p
    n = r.take('<i')
    if not 0 < n <= 16:
        raise ZenError(f'bad mip count {n}')
    mips = []
    for _ in range(n):
        rec = r.p
        flags = r.take('<I')
        if flags & (ue4.COMPRESSED | ue4.DUPLICATE | ue4.UNUSED | ue4.OPTIONAL):
            raise ZenError(f'unsupported bulk flags {flags:#x}')
        count, size = r.take('<qq') if flags & ue4.SIZE64 else r.take('<ii')
        offset = r.take('<q')
        if count != size:
            raise ZenError('bulk element count differs from size on disk')
        if flags & ue4.SEPARATE:
            if not flags & ue4.AT_END:
                raise ZenError('separate payload not marked end-of-file')
        else:
            if flags & ue4.AT_END:
                raise ZenError('end-of-file payload in the export')
            if offset != r.p + delta:
                raise ZenError('inline payload offset is not its position in the package')
            r.p += size
        w, h, d = r.take('<iii')
        mips.append(Mip(rec, r.p - rec, w, h, d, flags, size, offset))
    if r.take('<i') != 0:
        raise ZenError('virtual texture')
    if r.p != target:
        raise ZenError('platform data does not end at the skip offset')
    tex = TexturePackage(b, header_size, export_map_off, serial_size, skip_loc, pd, pf, num_mips_off, mips)
    _check(tex, sx, sy, ubulk_size)
    return tex


def _check(tex: TexturePackage, sx: int, sy: int, ubulk_size: int | None) -> None:
    mips = tex.mips
    pf = tex.pixel_format
    if (sx, sy) != (mips[0].width, mips[0].height):
        raise ZenError('platform size does not match mip 0')
    floor = ue4.BLOCK_BYTES.get(pf, (1, 0))[0]
    for a, c in zip(mips, mips[1:]):
        want = (max(1, a.width // 2), max(1, a.height // 2))
        if (c.width, c.height) not in (want, (max(floor, want[0]), max(floor, want[1]))) or c.depth != 1:
            raise ZenError('mip chain is not a halving chain')
    for m in mips:
        want = ue4._mip_size(pf, m.width, m.height, m.depth)
        if want is not None and want != m.size:
            raise ZenError(f'mip {m.width}x{m.height} size {m.size} != {want}')
    streamed = tex.streamed
    if any(not m.inline for m in mips[len(streamed):]):
        raise ZenError('streamed mip after inline mip')
    pos = 0
    for m in streamed:
        if m.offset != pos:
            raise ZenError('streamed mips are not contiguous')
        pos += m.size
    if ubulk_size is not None and pos != ubulk_size:
        raise ZenError(f'streamed size {pos} != bulk chunk {ubulk_size}')


def removed_bytes(tex: TexturePackage, drop: int) -> int:
    return sum(m.rec_len for m in tex.mips[:drop])


def rebuilt_size(tex: TexturePackage, drop: int) -> int:
    return len(tex.data) - removed_bytes(tex, drop)


def rebuild(tex: TexturePackage, drop: int) -> bytes:
    if drop <= 0:
        return tex.data
    if drop >= len(tex.streamed):
        raise ZenError('cannot drop every streamed mip')
    gone = tex.mips[:drop]
    kept = tex.mips[drop:]
    cut = sum(m.size for m in gone)
    removed = removed_bytes(tex, drop)
    b = bytearray(tex.data)
    for m in kept:
        struct.pack_into('<q', b, m.offset_pos, m.offset - (removed if m.inline else cut))
    struct.pack_into('<i', b, tex.num_mips_off, len(kept))
    struct.pack_into('<ii', b, tex.pd_off, kept[0].width, kept[0].height)
    skip = struct.unpack_from('<q', b, tex.skip_loc)[0]
    struct.pack_into('<q', b, tex.skip_loc, skip - removed)
    struct.pack_into('<Q', b, tex.export_map_off + 8, tex.export_size - removed)
    del b[gone[0].rec_off:gone[-1].rec_off + gone[-1].rec_len]
    return bytes(b)
