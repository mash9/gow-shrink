from __future__ import annotations

import bisect
import os
import struct
import zlib
from dataclasses import dataclass

from . import farmhash

MAGIC = b'IDCL'
VERSION = 13
HEAD = 0x88
ENTRY = 0x90
STORED = 0
OODLE = 2
COMP_AT = 0x70
VARIATION_AT = 0x72


class IdclError(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    index: int
    type: str
    name: str
    offset: int
    size: int
    usize: int
    comp: int
    variation: int = 0


@dataclass
class Container:
    path: str
    count: int
    entries: list[Entry]


def _strings(table: bytes, name: str) -> list[str]:
    if len(table) < 8:
        raise IdclError(f'{name}: string table cut short')
    n = struct.unpack_from('<Q', table, 0)[0]
    base = 8 + 8 * n
    if base > len(table):
        raise IdclError(f'{name}: string table cut short')
    out = []
    for o in struct.unpack_from(f'<{n}Q', table, 8):
        s = base + o
        if s > len(table):
            raise IdclError(f'{name}: string offset out of range')
        e = table.find(b'\0', s)
        out.append(table[s:e if e >= 0 else len(table)].decode('utf-8', 'replace'))
    return out


def read(path: str, types: set[str] | None = None) -> Container:
    name = os.path.basename(path)
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        h = f.read(HEAD)
        if len(h) < HEAD or h[:4] != MAGIC:
            raise IdclError(f'{name}: not an IDCL resource container')
        version = struct.unpack_from('<I', h, 4)[0]
        if version != VERSION:
            raise IdclError(f'{name}: IDCL version {version} (expected {VERSION})')
        count, _, _, nidx = struct.unpack_from('<4I', h, 0x24)
        table_size = struct.unpack_from('<I', h, 0x3C)[0]
        table_off, _, entry_off = struct.unpack_from('<3Q', h, 0x44)
        idx_end = struct.unpack_from('<Q', h, 0x78)[0]
        idx_off = idx_end - nidx * 8
        if (entry_off + count * ENTRY > size or table_off + table_size > size
                or idx_off < HEAD or idx_end > size):
            raise IdclError(f'{name}: tables run past the end of the file')
        f.seek(table_off)
        strings = _strings(f.read(table_size), name)
        f.seek(idx_off)
        idx = struct.unpack(f'<{nidx}Q', f.read(nidx * 8))
        f.seek(entry_off)
        raw = f.read(count * ENTRY)
    entries = []
    for i in range(count):
        o = i * ENTRY
        s = struct.unpack_from('<Q', raw, o + 0x20)[0]
        if s + 1 >= nidx or idx[s] >= len(strings) or idx[s + 1] >= len(strings):
            raise IdclError(f'{name}: entry {i} names a string that does not exist')
        t = strings[idx[s]]
        if types is not None and t not in types:
            continue
        off, csize, usize = struct.unpack_from('<3Q', raw, o + 0x38)
        if off + csize > size:
            raise IdclError(f'{name}: entry {i} runs past the end of the file')
        entries.append(Entry(i, t, strings[idx[s + 1]], off, csize, usize, raw[o + COMP_AT],
                             struct.unpack_from('<H', raw, o + VARIATION_AT)[0]))
    return Container(path, count, entries)


def read_data(f, e: Entry) -> bytes:
    f.seek(e.offset)
    raw = f.read(e.size)
    if len(raw) != e.size:
        raise IdclError(f'{e.name}: data cut short')
    if e.comp == STORED:
        return raw
    if e.comp == OODLE:
        import ooz
        try:
            out = ooz.decompress(raw, e.usize)
        except RuntimeError as x:
            raise IdclError(f'{e.name}: {x}')
        if len(out) != e.usize:
            raise IdclError(f'{e.name}: decompressed to the wrong size')
        return out
    raise IdclError(f'{e.name}: compression mode {e.comp}')


DATA_AT = 0x6C
ENTRIES_AT = 0x54
COUNT_AT = 0x24
OFFSET_AT = 0x38
PAGE = 4096
COPY = 8 << 20
HEAD_HASH_AT = 0x08
HEAD_HASHED = 0x14
META_HASH_AT = 0x80
META_END_AT = 0x78
META_TAIL = 4


@dataclass
class Layout:
    path: str
    head: bytes
    tables: bytes
    entry_off: int
    count: int
    data_off: int
    size: int

    def fields(self, i: int) -> tuple[int, int, int, int]:
        o = self.entry_off + i * ENTRY
        off, csize, usize = struct.unpack_from('<3Q', self.tables, o + OFFSET_AT)
        return off, csize, usize, self.tables[o + COMP_AT]


def layout(path: str) -> Layout:
    name = os.path.basename(path)
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        head = f.read(HEAD)
        if len(head) < HEAD or head[:4] != MAGIC:
            raise IdclError(f'{name}: not an IDCL resource container')
        count = struct.unpack_from('<I', head, COUNT_AT)[0]
        entry_off = struct.unpack_from('<Q', head, ENTRIES_AT)[0]
        data_off = struct.unpack_from('<Q', head, DATA_AT)[0]
        if entry_off + count * ENTRY > data_off or data_off > size:
            raise IdclError(f'{name}: the entry table does not end before the data')
        f.seek(0)
        tables = f.read(data_off)
    return Layout(path, head, tables, entry_off, count, data_off, size)


def _meta_end(tables: bytes) -> int:
    return struct.unpack_from('<Q', tables, META_END_AT)[0] + META_TAIL


def head_hash(tables: bytes) -> int:
    return farmhash.hash64(bytes(tables[HEAD_HASHED:HEAD]))


def meta_hash(tables: bytes) -> int:
    return farmhash.hash64(bytes(tables[HEAD:_meta_end(tables)]))


def check_hashes(tables: bytes, name: str) -> list[str]:
    errs = []
    if meta_hash(tables) != struct.unpack_from('<Q', tables, META_HASH_AT)[0]:
        errs.append(f'{name}: metadata hash does not match')
    if head_hash(tables) != struct.unpack_from('<Q', tables, HEAD_HASH_AT)[0]:
        errs.append(f'{name}: header hash does not match')
    return errs


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a


def _alignment(off: int) -> int:
    return min(PAGE, off & -off) if off else PAGE


@dataclass
class Run:
    src: int
    dst: int
    length: int
    crc: int = 0


def _plan(lay: Layout, empty: set[int]) -> tuple[dict[int, int], list[Run]]:
    blocks: dict[int, int] = {}
    for i in range(lay.count):
        if i in empty:
            continue
        off, csize, _, _ = lay.fields(i)
        if csize:
            blocks[off] = max(blocks.get(off, off), off + csize)
    moved: dict[int, int] = {}
    runs: list[Run] = []
    pos = lay.data_off
    for off in sorted(blocks):
        end = blocks[off]
        if runs and off < runs[-1].src + runs[-1].length:
            r = runs[-1]
            moved[off] = r.dst + off - r.src
            r.length = max(r.length, end - r.src)
            pos = r.dst + r.length
            continue
        new = _align(pos, _alignment(off))
        if runs and new - off == runs[-1].dst - runs[-1].src:
            r = runs[-1]
            r.length = end - r.src
        else:
            runs.append(Run(off, new, end - off))
        moved[off] = new
        pos = new + end - off
    return moved, runs


def new_size(lay: Layout, empty: set[int]) -> int:
    _, runs = _plan(lay, empty)
    return runs[-1].dst + runs[-1].length if runs else lay.data_off


@dataclass
class Written:
    path: str
    size: int
    runs: list[Run]


def _entries(lay: Layout, empty: set[int], moved: dict[int, int]) -> bytes:
    t = bytearray(lay.tables)
    for i in range(lay.count):
        o = lay.entry_off + i * ENTRY
        off, csize, usize, comp = lay.fields(i)
        if i in empty:
            struct.pack_into('<3Q', t, o + OFFSET_AT, lay.data_off, 0, 0)
            t[o + COMP_AT] = STORED
        elif csize:
            struct.pack_into('<Q', t, o + OFFSET_AT, moved[off])
    struct.pack_into('<Q', t, META_HASH_AT, meta_hash(t))
    struct.pack_into('<Q', t, HEAD_HASH_AT, head_hash(t))
    return bytes(t)


def rewrite(lay: Layout, source: str, out: str, empty: set[int], progress=None) -> Written:
    moved, runs = _plan(lay, empty)
    total = sum(r.length for r in runs)
    done = 0
    with open(source, 'rb') as f, open(out, 'wb') as g:
        g.write(_entries(lay, empty, moved))
        for r in runs:
            g.write(b'\0' * (r.dst - g.tell()))
            f.seek(r.src)
            n = r.length
            crc = 0
            while n:
                b = f.read(min(n, COPY))
                if not b:
                    raise IdclError(f'{os.path.basename(source)}: data cut short')
                g.write(b)
                crc = zlib.crc32(b, crc)
                n -= len(b)
                done += len(b)
                if progress:
                    progress(done, total)
            r.crc = crc
        end = g.tell()
    return Written(out, end, runs)


def verify(w: Written, lay: Layout, empty: set[int]) -> list[str]:
    name = os.path.basename(w.path)
    try:
        out = layout(w.path)
    except (IdclError, OSError) as e:
        return [str(e)]
    if out.size != w.size or out.data_off != lay.data_off or out.count != lay.count:
        return [f'{name}: size, data offset or entry count differs from the plan']
    errs = check_hashes(out.tables, name)
    if errs:
        return errs
    a, b = bytearray(lay.tables), bytearray(out.tables)
    for t in (a, b):
        t[HEAD_HASH_AT:HEAD_HASH_AT + 8] = bytes(8)
        t[META_HASH_AT:META_HASH_AT + 8] = bytes(8)
    for i in range(lay.count):
        o = lay.entry_off + i * ENTRY
        for t in (a, b):
            t[o + OFFSET_AT:o + OFFSET_AT + 24] = bytes(24)
            t[o + COMP_AT] = 0
    if a != b:
        return [f'{name}: header or tables changed outside the entry offsets and sizes']
    starts = sorted(w.runs, key=lambda r: r.src)
    keys = [r.src for r in starts]
    for i in range(lay.count):
        off, csize, usize, comp = lay.fields(i)
        noff, ncsize, nusize, ncomp = out.fields(i)
        if i in empty:
            if ncsize or nusize:
                return [f'{name}: entry {i} was to be emptied but still has data']
            continue
        if (ncsize, nusize, ncomp) != (csize, usize, comp):
            return [f'{name}: entry {i} changed its size or compression']
        if not csize:
            continue
        k = bisect.bisect_right(keys, off) - 1
        r = starts[k] if k >= 0 else None
        if r is None or off + csize > r.src + r.length or noff - r.dst != off - r.src:
            return [f'{name}: entry {i} does not point at its data']
    with open(w.path, 'rb') as g:
        for r in w.runs:
            g.seek(r.dst)
            n = r.length
            c = 0
            while n:
                buf = g.read(min(n, COPY))
                if not buf:
                    break
                c = zlib.crc32(buf, c)
                n -= len(buf)
            if n or c != r.crc:
                return [f'{name}: data at {r.dst:#x} does not match the source']
    return []
