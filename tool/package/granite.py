from __future__ import annotations

import array
import struct
from dataclasses import dataclass
from typing import Callable

GTS_MAGIC = b'GRPG'
GTP_MAGIC = b'GRAP'
GTS_VERSION = 5
GTP_VERSION = 4
GTP_HEADER = 24
GTS_EXT = '.gts'
GTP_EXT = '.gtp'
FALLBACK = 0x80000000
INDEX = 0x7fffffff
EMPTY = 0xffffffff
KEEP = 255
FLAT = struct.Struct('<HHHHI')
LEVEL = struct.Struct('<IIQ')
PAGE_FILE = struct.Struct('<512sI16sI')
CHUNK = struct.Struct('<III')
PARAM = struct.Struct('<IIIQ')
CODEC_BC = 9
CODER_AT = 2
CODER_NAME = 16
CODER_END = CODER_AT + 2 * CODER_NAME
FASTLZ = ('lz77', 'fastlz0.1.0')
LZ4 = ('lz4', 'lz40.1.0')
H_MAX_CHUNK = 0x40
H_PARAMS = 0x9c
H_LAYERS = 0x1c
H_LEVELS = 0x28
H_TILE = 0x34
H_FLAT = 0x44
H_PACKED = 0x58
H_PAGE_SIZE = 0x80
H_PAGE_FILES = 0x84
H_FOURCC = 0x90


class GraniteError(Exception):
    pass


@dataclass(frozen=True)
class Texture:
    name: str
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class PageFile:
    name: str
    pages: int
    guid: bytes
    extra: int

    def pack(self, pages: int | None = None) -> bytes:
        raw = self.name.encode('utf-16le')
        if len(raw) >= 512:
            raise GraniteError(f'{self.name}: page file name is too long')
        return PAGE_FILE.pack(raw, self.pages if pages is None else pages, self.guid, self.extra)


def packed_id(layer: int, level: int, x: int, y: int) -> int:
    return layer | (level << 4) | (y << 8) | (x << 20)


def _fourcc(data: bytes, o: int, end: int) -> list:
    out = []
    while o < end:
        if o + 8 > end:
            raise GraniteError('metadata entry runs past its parent')
        tag = data[o:o + 4].decode('latin-1')
        fmt, ext, size = data[o + 4], data[o + 5], struct.unpack_from('<H', data, o + 6)[0]
        head = 8
        if ext:
            size |= struct.unpack_from('<I', data, o + 8)[0] << 16
            head = 12
        start, stop = o + head, o + head + size
        if stop > end:
            raise GraniteError(f'metadata entry {tag} runs past its parent')
        if fmt == 1:
            val = _fourcc(data, start, stop)
        elif fmt == 2:
            val = data[start:stop].decode('utf-16le').rstrip('\0')
        elif fmt == 3:
            val = struct.unpack_from('<I', data, start)[0]
        else:
            val = data[start:stop]
        out.append((tag, val))
        o = stop + (-size % 4)
    return out


def _child(node: list, tag: str):
    for t, v in node:
        if t == tag:
            return v
    return None


class TileSet:
    def __init__(self, data: bytes, name: str = ''):
        self.name = name
        self.data = bytes(data)
        d = self.data
        if len(d) < 0xc0 or d[:4] != GTS_MAGIC:
            raise GraniteError(f'{name}: not a Granite tile set')
        ver, = struct.unpack_from('<I', d, 4)
        if ver != GTS_VERSION:
            raise GraniteError(f'{name}: tile set version {ver} is not supported (only {GTS_VERSION})')
        self.layers, self.layers_off = struct.unpack_from('<IQ', d, H_LAYERS)
        nlev, self.levels_off = struct.unpack_from('<IQ', d, H_LEVELS)
        self.tile_width, self.tile_height, self.border = struct.unpack_from('<III', d, H_TILE)
        nflat, self.flat_off = struct.unpack_from('<IQ', d, H_FLAT)
        npacked, self.packed_off = struct.unpack_from('<IQ', d, H_PACKED)
        self.page_size, npf, self.page_files_off = struct.unpack_from('<IIQ', d, H_PAGE_SIZE)
        fsize, foff = struct.unpack_from('<IQ', d, H_FOURCC)
        if not self.layers or not nlev or self.tile_width != self.tile_height or self.tile_width <= 2 * self.border:
            raise GraniteError(f'{name}: unexpected tile set layout')
        self._span(self.levels_off, nlev * LEVEL.size, 'level table')
        self.levels = [LEVEL.unpack_from(d, self.levels_off + i * LEVEL.size) for i in range(nlev)]
        self.index = []
        for i, (w, h, off) in enumerate(self.levels):
            if i and (w != max(1, (self.levels[i - 1][0] + 1) // 2) or h != max(1, (self.levels[i - 1][1] + 1) // 2)):
                raise GraniteError(f'{name}: level {i} is {w}x{h} tiles, not half of level {i - 1}')
            n = w * h * self.layers
            self._span(off, 4 * n, f'level {i} index')
            a = array.array('I')
            a.frombytes(d[off:off + 4 * n])
            self.index.append(a)
        self._span(self.flat_off, nflat * FLAT.size, 'tile table')
        self.flat = [FLAT.unpack_from(d, self.flat_off + i * FLAT.size) for i in range(nflat)]
        self._span(self.packed_off, 4 * npacked, 'tile id table')
        self.packed = array.array('I')
        self.packed.frombytes(d[self.packed_off:self.packed_off + 4 * npacked])
        self._span(self.page_files_off, npf * PAGE_FILE.size, 'page file table')
        self.page_files = []
        for i in range(npf):
            raw, pages, guid, extra = PAGE_FILE.unpack_from(d, self.page_files_off + i * PAGE_FILE.size)
            self.page_files.append(PageFile(raw.decode('utf-16le').split('\0', 1)[0], pages, guid, extra))
        self._span(foff, fsize, 'metadata')
        self.textures = self._textures(_fourcc(d, foff, foff + fsize))
        self.max_chunk, = struct.unpack_from('<I', d, H_MAX_CHUNK)
        nparams, self.params_off = struct.unpack_from('<IQ', d, H_PARAMS)
        self._span(self.params_off, nparams * PARAM.size, 'parameter block table')
        self.params = [PARAM.unpack_from(d, self.params_off + i * PARAM.size) for i in range(nparams)]
        for pid, codec, size, off in self.params:
            self._span(off, size, f'parameter block {pid}')

    def coders(self) -> set[tuple[str, str]]:
        out = set()
        for _, codec, size, off in self.params:
            if codec != CODEC_BC:
                continue
            if size < CODER_END:
                raise GraniteError(f'{self.name}: parameter block of {size} bytes is too short')
            raw = self.data[off + CODER_AT:off + CODER_END]
            out.add(tuple(raw[i:i + CODER_NAME].split(b'\0', 1)[0].decode('latin-1')
                          for i in (0, CODER_NAME)))
        return out

    def _span(self, off: int, size: int, what: str) -> None:
        if off + size > len(self.data):
            raise GraniteError(f'{self.name}: {what} at {off} (+{size}) is outside the file')

    def _textures(self, tree: list) -> list[Texture]:
        meta = _child(tree, 'META')
        atlas = _child(meta, 'ATLS') if meta else None
        items = _child(atlas, 'TXTS') if atlas else None
        if items is None:
            raise GraniteError(f'{self.name}: texture list is missing from the metadata')
        out = []
        for tag, node in items:
            if tag != 'TXTR':
                continue
            vals = dict(node)
            try:
                out.append(Texture(vals['NAME'], vals['XXXX'], vals['YYYY'], vals['WDTH'], vals['HGHT']))
            except KeyError as e:
                raise GraniteError(f'{self.name}: texture entry without {e.args[0]}')
        return out

    @property
    def tile_size(self) -> int:
        return self.tile_width - 2 * self.border

    def size(self, level: int) -> tuple[int, int]:
        return self.levels[level][0], self.levels[level][1]

    def level_drops(self, drops: list[int]) -> list[bytearray]:
        out = []
        for lvl, (w, h, _) in enumerate(self.levels):
            m = bytearray([KEEP]) * (w * h)
            span = self.tile_size << lvl
            for t, d in zip(self.textures, drops):
                if t.width <= 0 or t.height <= 0:
                    continue
                x0, x1 = t.x // span, min(w - 1, (t.x + t.width - 1) // span)
                y0, y1 = t.y // span, min(h - 1, (t.y + t.height - 1) // span)
                for y in range(y0, y1 + 1):
                    row = y * w
                    for x in range(x0, x1 + 1):
                        if d < m[row + x]:
                            m[row + x] = d
            out.append(m)
        return out

    def refs(self, index: list[array.array] | None = None) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        nl = self.layers
        for lvl, a in enumerate(index or self.index):
            w = self.levels[lvl][0]
            for i, v in enumerate(a):
                if v == EMPTY or v & FALLBACK:
                    continue
                t = i // nl
                out.setdefault(v, []).append(packed_id(i % nl, lvl, t % w, t // w))
        return out

    def check(self) -> list[str]:
        errs = []
        nl = self.layers
        nflat = len(self.flat)
        for lvl, a in enumerate(self.index):
            w = self.levels[lvl][0]
            up = self.index[lvl + 1] if lvl + 1 < len(self.index) else None
            w1 = self.levels[lvl + 1][0] if up is not None else 0
            for i, v in enumerate(a):
                if v == EMPTY:
                    continue
                if not v & FALLBACK:
                    if v >= nflat:
                        errs.append(f'level {lvl} slot {i}: tile {v} of {nflat}')
                    continue
                if up is None:
                    errs.append(f'level {lvl} slot {i}: the last level falls back')
                    continue
                t = i // nl
                p = up[((t // w) // 2 * w1 + (t % w) // 2) * nl + i % nl]
                if p == EMPTY or (v & INDEX) != (p & INDEX):
                    errs.append(f'level {lvl} slot {i}: falls back to {v & INDEX}, the level above has {p & INDEX}')
                if len(errs) > 20:
                    return errs
        refs = self.refs()
        if len(refs) != nflat:
            errs.append(f'{nflat - len(refs)} of {nflat} tiles are not used by any level')
        cum = 0
        seen = set()
        for i, (pf, page, chunk, count, first) in enumerate(self.flat):
            if first != cum or self.packed[first:first + count].tolist() != refs.get(i, []):
                errs.append(f'tile {i}: tile id list does not match the levels that use it')
            cum += count
            if pf >= len(self.page_files) or page >= self.page_files[pf].pages:
                errs.append(f'tile {i}: page {page} of page file {pf} does not exist')
            if (pf, page, chunk) in seen:
                errs.append(f'tile {i}: chunk {chunk} of page {page} in page file {pf} is used twice')
            seen.add((pf, page, chunk))
            if len(errs) > 20:
                return errs
        if cum != len(self.packed):
            errs.append(f'tile ids: {cum} used, {len(self.packed)} stored')
        return errs


@dataclass
class Shrink:
    index: list[array.array]
    keep: list[int]
    refs: dict[int, list[int]]
    removed_tiles: int


def shrink(ts: TileSet, drops: list[bytearray]) -> Shrink:
    nl = ts.layers
    index = [array.array('I', a) for a in ts.index]
    top = max((lvl + 1 for lvl, m in enumerate(drops) if any(lvl < d < KEEP for d in m)), default=0)
    if top >= len(index):
        raise GraniteError(f'{ts.name}: the last level cannot be removed')
    for lvl in range(top - 1, -1, -1):
        a = index[lvl]
        up = index[lvl + 1]
        w = ts.levels[lvl][0]
        w1 = ts.levels[lvl + 1][0]
        m = drops[lvl]
        for i, v in enumerate(a):
            if v == EMPTY:
                continue
            t = i // nl
            if v & FALLBACK or lvl < m[t] < KEEP:
                p = up[((t // w) // 2 * w1 + (t % w) // 2) * nl + i % nl]
                if p == EMPTY:
                    raise GraniteError(f'{ts.name}: level {lvl} slot {i} has no tile above it')
                a[i] = FALLBACK | (p & INDEX)
    refs = ts.refs(index)
    keep = [i for i in range(len(ts.flat)) if i in refs]
    return Shrink(index, keep, refs, len(ts.flat) - len(keep))


def page_layout(read: Callable[[int, int], bytes], page_size: int, pages: int, total: int) -> list[list[tuple[int, int]]]:
    out = []
    for p in range(pages):
        base = p * page_size
        head = GTP_HEADER if p == 0 else 0
        n, = struct.unpack('<I', read(base + head, 4))
        if head + 4 + 4 * n > page_size:
            raise GraniteError(f'page {p}: {n} chunks do not fit in the page')
        offs = struct.unpack(f'<{n}I', read(base + head + 4, 4 * n)) if n else ()
        chunks = []
        at = head + 4 + 4 * n
        for k, o in enumerate(offs):
            if o < at:
                raise GraniteError(f'page {p}: chunk {k} at {o} overlaps the one before it')
            if k + 1 < len(offs):
                size = offs[k + 1] - o
            else:
                _, _, body = CHUNK.unpack(read(base + o, CHUNK.size))
                size = CHUNK.size + body
            if o + size > page_size or base + o + size > total:
                raise GraniteError(f'page {p}: chunk {k} runs past the end of the page')
            chunks.append((base + o, size))
            at = o + size
        out.append(chunks)
    return out


def check_chunks(layout: list[list[tuple[int, int]]], read: Callable[[int, int], bytes]) -> list[str]:
    errs = []
    for p, chunks in enumerate(layout):
        for k, (o, size) in enumerate(chunks):
            _, _, body = CHUNK.unpack(read(o, CHUNK.size))
            if CHUNK.size + body != size:
                errs.append(f'page {p} chunk {k}: header says {CHUNK.size + body} bytes, the page table {size}')
    return errs


def pack(sizes: list[int], page_size: int) -> list[tuple[int, int]]:
    out = []
    page = 0
    used = GTP_HEADER + 4
    count = 0
    for s in sizes:
        if count and used + 4 + s > page_size:
            page += 1
            used = 4
            count = 0
        if used + 4 + s > page_size:
            raise GraniteError(f'a chunk of {s} bytes does not fit in a {page_size} byte page')
        out.append((page, count))
        used += 4 + s
        count += 1
    return out


def page_count(sizes: list[int], page_size: int) -> int:
    where = pack(sizes, page_size)
    return where[-1][0] + 1 if where else 0


def build_gtp(header: bytes, chunks: list[bytes], page_size: int) -> bytes:
    where = pack([len(c) for c in chunks], page_size)
    pages = where[-1][0] + 1 if where else 0
    out = bytearray(page_size * pages)
    out[:GTP_HEADER] = header
    groups: list[list[bytes]] = [[] for _ in range(pages)]
    for (p, _), c in zip(where, chunks):
        groups[p].append(c)
    for p, group in enumerate(groups):
        base = p * page_size
        head = GTP_HEADER if p == 0 else 0
        at = head + 4 + 4 * len(group)
        offs = []
        for c in group:
            offs.append(at)
            out[base + at:base + at + len(c)] = c
            at += len(c)
        struct.pack_into(f'<I{len(group)}I', out, base + head, len(group), *offs)
    return bytes(out)


def gtp_header(data: bytes, name: str = '') -> bytes:
    if len(data) < GTP_HEADER or data[:4] != GTP_MAGIC:
        raise GraniteError(f'{name}: not a Granite page file')
    ver, = struct.unpack_from('<I', data, 4)
    if ver != GTP_VERSION:
        raise GraniteError(f'{name}: page file version {ver} is not supported (only {GTP_VERSION})')
    return data[:GTP_HEADER]


def write_gts(ts: TileSet, sh: Shrink, where: dict[int, tuple[int, int, int]], page_files: list[tuple[PageFile, int]]) -> bytes:
    out = bytearray(ts.data)
    new_of = {old: new for new, old in enumerate(sh.keep)}
    for lvl, a in enumerate(sh.index):
        b = array.array('I', a)
        for i, v in enumerate(b):
            if v == EMPTY:
                continue
            if v & FALLBACK:
                b[i] = FALLBACK | new_of[v & INDEX]
            else:
                b[i] = new_of[v]
        off = ts.levels[lvl][2]
        out[off:off + 4 * len(b)] = b.tobytes()
    flat = bytearray()
    packed = array.array('I')
    for old in sh.keep:
        ids = sh.refs[old]
        pf, page, chunk = where[old]
        flat += FLAT.pack(pf, page, chunk, len(ids), len(packed))
        packed.extend(ids)
    _put(out, ts.flat_off, flat, len(ts.flat) * FLAT.size)
    _put(out, ts.packed_off, packed.tobytes(), len(ts.packed) * 4)
    pfs = b''.join(pf.pack(pages) for pf, pages in page_files)
    _put(out, ts.page_files_off, pfs, len(ts.page_files) * PAGE_FILE.size)
    struct.pack_into('<I', out, H_FLAT, len(sh.keep))
    struct.pack_into('<I', out, H_PACKED, len(packed))
    struct.pack_into('<I', out, H_PAGE_FILES, len(page_files))
    return bytes(out)


def relocate_gts(ts: TileSet, where: list[tuple[int, int, int]], pages: list[int], coder: tuple[str, str],
                 max_chunk: int) -> bytes:
    if len(where) != len(ts.flat) or len(pages) != len(ts.page_files):
        raise GraniteError(f'{ts.name}: new tile positions do not cover the tile set')
    out = bytearray(ts.data)
    for i, ((_, _, _, count, first), (pf, page, chunk)) in enumerate(zip(ts.flat, where)):
        FLAT.pack_into(out, ts.flat_off + i * FLAT.size, pf, page, chunk, count, first)
    for k, (pf, n) in enumerate(zip(ts.page_files, pages)):
        out[ts.page_files_off + k * PAGE_FILE.size:ts.page_files_off + (k + 1) * PAGE_FILE.size] = pf.pack(n)
    names = b''.join(s.encode('latin-1').ljust(CODER_NAME, b'\0') for s in coder)
    for _, codec, size, off in ts.params:
        if codec == CODEC_BC:
            out[off + CODER_AT:off + CODER_END] = names
    struct.pack_into('<I', out, H_MAX_CHUNK, max(ts.max_chunk, max_chunk))
    return bytes(out)


def _put(out: bytearray, off: int, blob: bytes, old: int) -> None:
    if len(blob) > old:
        raise GraniteError('a rebuilt table is larger than the original')
    out[off:off + len(blob)] = blob
    out[off + len(blob):off + old] = bytes(old - len(blob))
