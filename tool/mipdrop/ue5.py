from __future__ import annotations

import re
import struct
from dataclasses import dataclass

from .ue4 import (AT_END, BLOCK_BYTES, COMPRESSED, DUPLICATE, FILTER_EDITOR_ONLY, OPTIONAL, SEPARATE, SIZE64, TAG,
                  TEXTURE_CLASSES, UNUSED, Export, Mip, PackageError, Summary, Texture, _mip_size, _Reader)

LEGACY = -8
IMPORT_SIZE = 32
EXPORT_SIZE = 108
PLACEHOLDER = 16
_PF = re.compile(rb'PF_[A-Za-z0-9_]{1,40}\x00')


def read_summary(b: bytes) -> Summary:
    r = _Reader(b)
    if r.take('<I') != TAG:
        raise PackageError('not a package (bad tag)')
    legacy = r.take('<i')
    if legacy != LEGACY:
        raise PackageError(f'legacy file version {legacy} is not supported')
    r.take('<i')
    r.take('<iii')
    n = r.take('<i')
    r.p += 20 * n
    total = r.take('<i')
    r.fstring()
    flags = r.take('<I')
    if not flags & FILTER_EDITOR_ONLY:
        raise PackageError('not a cooked package')
    name_count, name_off = r.take('<ii')
    r.take('<ii')
    export_count, export_off, import_count, import_off, depends_off = r.take('<iiiii')
    if export_count and depends_off - export_off != EXPORT_SIZE * export_count:
        raise PackageError('export map size is not the UE 5.0 layout')
    soft_count, soft_off = r.take('<ii')
    r.p += 4 * 2 + 16
    n = r.take('<i')
    r.p += 8 * n
    for _ in range(2):
        r.p += 10
        r.fstring()
    r.take('<I')
    if r.take('<i'):
        raise PackageError('compressed chunks are not supported')
    r.take('<I')
    for _ in range(r.take('<i')):
        r.fstring()
    r.take('<i')
    bulk_start_pos = r.p
    bulk_start = r.take('<q')
    r.p = name_off
    names = []
    for _ in range(name_count):
        names.append(r.fstring())
        r.p += 4
    imports = []
    for i in range(import_count):
        pos = import_off + i * IMPORT_SIZE
        cn, on = struct.unpack_from('<i', b, pos + 8)[0], struct.unpack_from('<i', b, pos + 20)[0]
        imports.append((names[cn], names[on]))
    soft_refs = [names[struct.unpack_from('<i', b, soft_off + 8 * i)[0]] for i in range(soft_count)]
    exports = []
    for i in range(export_count):
        pos = export_off + i * EXPORT_SIZE
        ci = struct.unpack_from('<i', b, pos)[0]
        on = struct.unpack_from('<i', b, pos + 16)[0]
        size, offset = struct.unpack_from('<qq', b, pos + 28)
        cls = imports[-ci - 1][1] if ci < 0 else ''
        exports.append(Export(pos, cls, names[on], size, offset))
    return Summary(total, flags, names, exports, bulk_start, bulk_start_pos, imports, soft_refs)


def _platform_data(b: bytes, end: int, names: list[str]) -> tuple[str, int, int, int]:
    none_idx = names.index('None')
    found = None
    for m in _PF.finditer(b, 0, end):
        st = m.start() - 4
        if st - 12 - PLACEHOLDER - 16 < 0 or struct.unpack_from('<i', b, st)[0] != m.end() - m.start():
            continue
        pf = m.group()[:-1].decode()
        if pf not in names:
            continue
        pd = st - 12
        if any(b[pd - PLACEHOLDER:pd]):
            continue
        skip_loc = pd - PLACEHOLDER - 8
        idx, num = struct.unpack_from('<ii', b, skip_loc - 8)
        if idx != names.index(pf) or num != 0:
            continue
        target = skip_loc + struct.unpack_from('<q', b, skip_loc)[0]
        if not pd < target <= end - 8 or struct.unpack_from('<ii', b, target) != (none_idx, 0):
            continue
        if found is not None:
            raise PackageError('several platform data blocks')
        found = (pf, pd, skip_loc, target)
    if found is None:
        raise PackageError('no texture platform data')
    return found


def parse(uasset: bytes, uexp: bytes, ubulk_size: int | None = None) -> Texture:
    s = read_summary(uasset)
    if len(uasset) != s.total:
        raise PackageError('uasset size does not match the header size')
    if len(s.exports) != 1:
        raise PackageError(f'{len(s.exports)} exports')
    ex = s.exports[0]
    if ex.cls not in TEXTURE_CLASSES:
        raise PackageError(f'export class {ex.cls}')
    if ex.offset != s.total or ex.size + 4 != len(uexp) or struct.unpack_from('<I', uexp, len(uexp) - 4)[0] != TAG:
        raise PackageError('export does not span the uexp')
    if s.bulk_start != s.total + ex.size:
        raise PackageError('bulk data start is not the end of the export')
    if 'None' not in s.names:
        raise PackageError('no None name')
    b = uexp
    pf, pd, skip_loc, target = _platform_data(b, ex.size, s.names)
    sx, sy, packed = struct.unpack_from('<iiI', b, pd)
    if packed & ~0xffff:
        raise PackageError(f'unsupported packed data {packed:#x}')
    r = _Reader(b, pd + 12)
    r.fstring()
    first = r.take('<i')
    if not 0 <= first < 16:
        raise PackageError(f'bad first mip {first}')
    num_mips_off = r.p
    n = r.take('<i')
    if n == 0:
        raise PackageError('virtual texture')
    if not 0 < n <= 16:
        raise PackageError(f'bad mip count {n}')
    mips = []
    for _ in range(n):
        rec = r.p
        flags = r.take('<I')
        if flags & (COMPRESSED | OPTIONAL | DUPLICATE):
            raise PackageError(f'unsupported bulk flags {flags:#x}')
        if flags & SIZE64:
            count, size = r.take('<qq')
        else:
            count, size = r.take('<ii')
        offset = r.take('<q')
        if flags & UNUSED:
            raise PackageError('unused bulk data')
        if count != size:
            raise PackageError('bulk element count differs from size on disk')
        if not flags & AT_END:
            if offset != s.total + r.p:
                raise PackageError('inline payload offset is not its position in the package')
            r.p += size
            if flags & SEPARATE:
                raise PackageError('inline payload marked as separate')
        elif not flags & SEPARATE:
            raise PackageError('end-of-file payload in the uexp')
        w, h, d = r.take('<iii')
        mips.append(Mip(rec, r.p - rec, w, h, d, flags, size, offset))
    if r.take('<i') != 0:
        raise PackageError('virtual texture')
    if r.p != target:
        raise PackageError('platform data does not end at the skip offset')
    if (max(1, sx >> first), max(1, sy >> first)) != (mips[0].width, mips[0].height):
        raise PackageError('platform size does not match mip 0')
    floor = BLOCK_BYTES.get(pf, (1, 0))[0]
    for a, c in zip(mips, mips[1:]):
        want = (max(1, a.width // 2), max(1, a.height // 2))
        if (c.width, c.height) != want and (c.width, c.height) != (max(floor, want[0]), max(floor, want[1])):
            raise PackageError('mip chain is not a halving chain')
    for m in mips:
        want = _mip_size(pf, m.width, m.height, m.depth)
        if want is not None and want != m.size:
            raise PackageError(f'mip {m.width}x{m.height} size {m.size} != {want}')
    streamed = [m for m in mips if m.separate]
    if any(m.separate for m in mips[len(streamed):]):
        raise PackageError('streamed mips are not the top mips')
    pos = streamed[0].offset if streamed else 0
    for m in streamed:
        if m.offset != pos:
            raise PackageError('streamed mips are not contiguous in the ubulk')
        pos += m.size
    if ubulk_size is not None and streamed and pos != ubulk_size:
        raise PackageError(f'streamed mips end at {pos} of {ubulk_size} ubulk bytes')
    return Texture(s, ex, pd, skip_loc, target, pf, first, num_mips_off, mips)


@dataclass
class VtChunk:
    head: bytes
    size: int
    flags: int
    offset: int


@dataclass
class Virtual:
    summary: Summary
    export: Export
    pd_off: int
    skip_loc: int
    skip_target: int
    pixel_format: str
    size_x: int
    size_y: int
    start: int
    prefix: bytes
    tile_data: list[int]
    num_mips: int
    width: int
    height: int
    chunk_of_mip: list[int]
    base_of_mip: list[int]
    tiles: list[bytes]
    middle: bytes
    chunks: list[VtChunk]

    @property
    def streamed_size(self) -> int:
        return sum(c.size for c in self.chunks)

    def mip_dims(self, i: int) -> tuple[int, int]:
        return max(1, self.width >> i), max(1, self.height >> i)

    def chunk_sizes(self) -> list[int]:
        return [c.size for c in self.chunks]

    def droppable(self) -> int:
        n = 0
        while n < self.num_mips - 1 and self.chunk_of_mip[n] == n and n not in self.chunk_of_mip[n + 1:]:
            n += 1
        return n


def _u32s(r: _Reader) -> list[int]:
    n = r.take('<i')
    if not 0 <= n <= 1 << 16:
        raise PackageError(f'bad array size {n}')
    return [r.take('<I') for _ in range(n)]


def _pack_u32s(v: list[int]) -> bytes:
    return struct.pack(f'<i{len(v)}I', len(v), *v)


def parse_virtual(uasset: bytes, uexp: bytes, ubulk_size: int | None = None) -> Virtual:
    s = read_summary(uasset)
    if len(uasset) != s.total:
        raise PackageError('uasset size does not match the header size')
    if len(s.exports) != 1:
        raise PackageError(f'{len(s.exports)} exports')
    ex = s.exports[0]
    if ex.cls not in TEXTURE_CLASSES:
        raise PackageError(f'export class {ex.cls}')
    if ex.offset != s.total or ex.size + 4 != len(uexp) or struct.unpack_from('<I', uexp, len(uexp) - 4)[0] != TAG:
        raise PackageError('export does not span the uexp')
    if 'None' not in s.names:
        raise PackageError('no None name')
    b = uexp
    pf, pd, skip_loc, target = _platform_data(b, ex.size, s.names)
    sx, sy, packed = struct.unpack_from('<iiI', b, pd)
    if packed & ~0xffff:
        raise PackageError(f'unsupported packed data {packed:#x}')
    r = _Reader(b, pd + 12)
    r.fstring()
    if r.take('<ii') != (0, 0):
        raise PackageError('not a virtual texture')
    if r.take('<i') != 1:
        raise PackageError('not a virtual texture')
    start = r.p
    if r.take('<i') != 1:
        raise PackageError('virtual texture data is not cooked')
    layers = r.take('<I')
    if layers != 1:
        raise PackageError(f'{layers} virtual texture layers')
    r.take('<IIII')
    prefix = b[start:r.p]
    tile_data = _u32s(r)
    num_mips, width, height = r.take('<III')
    if not 0 < num_mips <= 16:
        raise PackageError(f'bad virtual mip count {num_mips}')
    chunk_of_mip = _u32s(r)
    base_of_mip = _u32s(r)
    n = r.take('<i')
    if not (len(chunk_of_mip) == len(base_of_mip) == n == num_mips):
        raise PackageError('virtual texture tables do not match the mip count')
    tiles = []
    for _ in range(n):
        t0 = r.p
        r.take('<III')
        _u32s(r)
        _u32s(r)
        tiles.append(b[t0:r.p])
    m0 = r.p
    for _ in range(3):
        if _u32s(r):
            raise PackageError('legacy virtual texture tile tables')
    r.fstring()
    r.take('<ffff')
    middle = b[m0:r.p]
    chunks = []
    for _ in range(r.take('<i')):
        h0 = r.p
        r.p += 20
        size = r.take('<I')
        r.take('<I')
        r.p += 5
        flags = r.take('<I')
        if flags & (COMPRESSED | OPTIONAL | DUPLICATE | SIZE64) or not flags & SEPARATE or not flags & AT_END:
            raise PackageError(f'unsupported chunk bulk flags {flags:#x}')
        count, disk = r.take('<ii')
        offset = r.take('<q')
        if not count == disk == size:
            raise PackageError('chunk size differs from its bulk data size')
        chunks.append(VtChunk(b[h0:h0 + 33], size, flags, offset))
    if r.p != target:
        raise PackageError('virtual texture data does not end at the skip offset')
    if not chunks or sorted(set(chunk_of_mip)) != list(range(len(chunks))) or chunk_of_mip != sorted(chunk_of_mip):
        raise PackageError('virtual texture chunks are not in mip order')
    pos = chunks[0].offset
    for c in chunks:
        if c.offset != pos:
            raise PackageError('virtual texture chunks are not contiguous in the ubulk')
        pos += c.size
    if ubulk_size is not None and pos != ubulk_size:
        raise PackageError(f'virtual texture chunks end at {pos} of {ubulk_size} ubulk bytes')
    return Virtual(s, ex, pd, skip_loc, target, pf, sx, sy, start, prefix, tile_data, num_mips, width, height,
                   chunk_of_mip, base_of_mip, tiles, middle, chunks)


def _virtual_bytes(v: Virtual, n: int, trim: int, gone: int) -> bytes:
    out = [v.prefix, _pack_u32s(v.tile_data),
           struct.pack('<III', v.num_mips - n, max(1, v.width >> n), max(1, v.height >> n)),
           _pack_u32s([c - gone for c in v.chunk_of_mip[n:]]), _pack_u32s(v.base_of_mip[n:]),
           struct.pack('<i', v.num_mips - n), *v.tiles[n:], v.middle, struct.pack('<i', len(v.chunks) - gone)]
    for c in v.chunks[gone:]:
        out.append(c.head + struct.pack('<Iiiq', c.flags, c.size, c.size, c.offset - trim))
    return b''.join(out)


def drop_virtual(v: Virtual, n: int, uasset: bytes, uexp: bytes, trim: int | None = None,
                 resize: bool = False) -> Drop:
    if not 0 < n <= v.droppable():
        raise PackageError(f'cannot drop {n} virtual mips (at most {v.droppable()})')
    gone = n
    cut = sum(c.size for c in v.chunks[:gone])
    trim = cut if trim is None else trim
    if not 0 <= trim <= cut + v.chunks[0].offset:
        raise PackageError(f'cannot trim {trim} ubulk bytes')
    new = _virtual_bytes(v, n, trim, gone)
    old_len = v.skip_target - v.start
    removed = old_len - len(new)
    b = bytearray(uexp)
    b[v.start:v.skip_target] = new
    if resize:
        struct.pack_into('<ii', b, v.pd_off, max(1, v.size_x >> n), max(1, v.size_y >> n))
    skip = struct.unpack_from('<q', b, v.skip_loc)[0]
    struct.pack_into('<q', b, v.skip_loc, skip - removed)
    a = bytearray(uasset)
    ex = v.export
    struct.pack_into('<q', a, ex.pos + 28, ex.size - removed)
    struct.pack_into('<q', a, v.summary.bulk_start_pos, v.summary.bulk_start - removed)
    return Drop(bytes(a), bytes(b), cut, trim, removed)


def check_virtual(d: Drop, v: Virtual, n: int, ubulk_size: int) -> str | None:
    try:
        new = parse_virtual(d.uasset, d.uexp, ubulk_size - d.trim)
    except PackageError as e:
        return str(e)
    if new.num_mips != v.num_mips - n or (new.width, new.height) != v.mip_dims(n):
        return 'virtual mip chain differs after the drop'
    if new.chunk_sizes() != v.chunk_sizes()[n:] or new.tiles != v.tiles[n:] or new.base_of_mip != v.base_of_mip[n:]:
        return 'virtual texture tables differ after the drop'
    if new.chunks[0].offset != v.chunks[n].offset - d.trim:
        return 'first remaining chunk moved in the ubulk'
    return None


@dataclass
class Drop:
    uasset: bytes
    uexp: bytes
    cut: int
    trim: int
    removed: int


def drop(tex: Texture, n: int, uasset: bytes, uexp: bytes, trim: int | None = None) -> Drop:
    streamed = tex.streamed
    if not 0 < n < len(streamed):
        raise PackageError(f'cannot drop {n} of {len(streamed)} streamed mips')
    gone = tex.mips[:n]
    cut = sum(m.size for m in gone)
    trim = cut if trim is None else trim
    if not 0 <= trim <= cut + streamed[0].offset:
        raise PackageError(f'cannot trim {trim} ubulk bytes')
    lo = gone[0].rec_off
    hi = gone[-1].rec_off + gone[-1].rec_len
    removed = hi - lo
    b = bytearray(uexp)
    struct.pack_into('<ii', b, tex.num_mips_off - 4, tex.first_mip + n, len(tex.mips) - n)
    for m in tex.mips[n:]:
        off = m.rec_off + 4 + (16 if m.flags & SIZE64 else 8)
        struct.pack_into('<q', b, off, m.offset - (trim if m.separate else removed))
    skip = struct.unpack_from('<q', b, tex.skip_loc)[0]
    struct.pack_into('<q', b, tex.skip_loc, skip - removed)
    del b[lo:hi]
    a = bytearray(uasset)
    ex = tex.export
    struct.pack_into('<q', a, ex.pos + 28, ex.size - removed)
    struct.pack_into('<q', a, tex.summary.bulk_start_pos, tex.summary.bulk_start - removed)
    return Drop(bytes(a), bytes(b), cut, trim, removed)


def check(d: Drop, tex: Texture, n: int, ubulk_size: int) -> str | None:
    try:
        new = parse(d.uasset, d.uexp, ubulk_size - d.trim)
    except PackageError as e:
        return str(e)
    old = tex.mips[n:]
    if [(m.width, m.height, m.size) for m in new.mips] != [(m.width, m.height, m.size) for m in old]:
        return 'mip chain differs after the drop'
    if new.pixel_format != tex.pixel_format or new.first_mip != tex.first_mip + n:
        return 'pixel format or first mip changed'
    if new.streamed and new.streamed[0].offset != tex.streamed[n].offset - d.trim:
        return 'first remaining mip moved in the ubulk'
    return None
