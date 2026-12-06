from __future__ import annotations

import os
import struct
import zlib
from dataclasses import dataclass
from typing import Callable

Progress = Callable[[int, int], None]

MAGIC = b'ARC\0'
VERSION = 7
HEAD = 8
ENTRY = 80
NAME = 64
SIZE_BITS = 29
SIZE_MASK = (1 << SIZE_BITS) - 1
DATA_ALIGN = 0x8000
EXT = '.arc'
LEVEL = 6
COPY_CHUNK = 8 << 20


class ArcError(Exception):
    pass


@dataclass
class Entry:
    index: int
    raw_name: bytes
    type_hash: int
    csize: int
    dsize: int
    flags: int
    offset: int

    @property
    def name(self) -> str:
        return self.raw_name.split(b'\0')[0].decode('ascii', 'replace')


@dataclass
class Arc:
    path: str
    version: int
    entries: list[Entry]
    data_start: int
    file_size: int

    def order(self) -> list[Entry]:
        return sorted(self.entries, key=lambda e: (e.offset, e.index))


@dataclass
class Written:
    size: int
    crcs: list[int]


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a


def parse(head: bytes, path: str, file_size: int) -> Arc:
    if len(head) < HEAD or head[:4] != MAGIC:
        raise ArcError(f'{path}: not an ARC file')
    version, count = struct.unpack_from('<HH', head, 4)
    if version != VERSION:
        raise ArcError(f'{path}: ARC version {version} is not supported (expected {VERSION})')
    table_end = HEAD + count * ENTRY
    if len(head) < table_end:
        raise ArcError(f'{path}: entry table is cut short')
    entries = []
    for i in range(count):
        p = HEAD + i * ENTRY
        th, cs, ds, off = struct.unpack_from('<IIII', head, p + NAME)
        e = Entry(i, bytes(head[p:p + NAME]), th, cs, ds & SIZE_MASK, ds >> SIZE_BITS, off)
        if off < table_end or off + cs > file_size:
            raise ArcError(f'{path}: entry {e.name} lies outside the data area')
        entries.append(e)
    data_start = min((e.offset for e in entries), default=_align(table_end, DATA_ALIGN))
    arc = Arc(path, version, entries, data_start, file_size)
    end = data_start
    for e in arc.order():
        if e.offset < end:
            raise ArcError(f'{path}: entry {e.name} overlaps the one before it')
        end = e.offset + e.csize
    return arc


def read(path: str) -> Arc:
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        head = f.read(HEAD)
        if len(head) == HEAD and head[:4] == MAGIC:
            count, = struct.unpack_from('<H', head, 6)
            head += f.read(count * ENTRY)
    return parse(head, path, size)


def find_arcs(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs.sort()
                out += [os.path.join(root, n) for n in sorted(files) if n.lower().endswith(EXT)]
        elif p.lower().endswith(EXT) and os.path.isfile(p):
            out.append(p)
    return list(dict.fromkeys(os.path.abspath(p) for p in out))


def read_raw(f, e: Entry) -> bytes:
    f.seek(e.offset)
    raw = f.read(e.csize)
    if len(raw) != e.csize:
        raise ArcError(f'entry {e.name} is cut short')
    return raw


def unpack(raw: bytes, e: Entry) -> bytes:
    try:
        d = zlib.decompress(raw)
    except zlib.error as x:
        raise ArcError(f'entry {e.name}: {x}')
    if len(d) != e.dsize:
        raise ArcError(f'entry {e.name}: {len(d)} bytes after decompression, the table says {e.dsize}')
    return d


def unpack_head(raw: bytes, n: int) -> bytes:
    return zlib.decompressobj().decompress(raw, n)


def pack(data: bytes, level: int = LEVEL) -> bytes:
    return zlib.compress(data, level)


def layout(arc: Arc, sizes: dict[int, int]) -> tuple[dict[int, int], int]:
    offs = {}
    pos = arc.data_start
    for e in arc.order():
        offs[e.index] = pos
        pos += sizes.get(e.index, e.csize)
    return offs, pos


def write(arc: Arc, source: str, out: str, new: dict[int, tuple[bytes, int]],
          progress: Progress | None = None) -> Written:
    sizes = {i: len(b) for i, (b, _) in new.items()}
    offs, total = layout(arc, sizes)
    head = bytearray(arc.data_start)
    head[:HEAD] = MAGIC + struct.pack('<HH', arc.version, len(arc.entries))
    for e in arc.entries:
        p = HEAD + e.index * ENTRY
        blob, dsize = new.get(e.index, (None, e.dsize))
        if dsize > SIZE_MASK:
            raise ArcError(f'entry {e.name} is too large for the ARC table')
        head[p:p + NAME] = e.raw_name
        struct.pack_into('<IIII', head, p + NAME, e.type_hash, sizes.get(e.index, e.csize),
                         (e.flags << SIZE_BITS) | dsize, offs[e.index])
    crcs = [0] * len(arc.entries)
    done = 0
    with open(source, 'rb') as f, open(out, 'wb') as o:
        o.write(head)
        for e in arc.order():
            if o.tell() != offs[e.index]:
                raise ArcError(f'{out}: entry {e.name} written at the wrong offset')
            blob = new[e.index][0] if e.index in new else read_raw(f, e)
            crcs[e.index] = zlib.crc32(blob)
            o.write(blob)
            done += len(blob)
            if progress:
                progress(done, total - arc.data_start)
    return Written(total, crcs)


def verify(out: str, arc: Arc, expect: Written, deep: set[int]) -> list[str]:
    errs = []
    try:
        got = read(out)
    except (ArcError, OSError) as e:
        return [str(e)]
    if got.file_size != expect.size:
        errs.append(f'{out}: {got.file_size} bytes, expected {expect.size}')
    if len(got.entries) != len(arc.entries):
        return errs + [f'{out}: {len(got.entries)} entries, expected {len(arc.entries)}']
    with open(out, 'rb') as f:
        for a, b in zip(arc.entries, got.entries):
            if (a.raw_name, a.type_hash, a.flags) != (b.raw_name, b.type_hash, b.flags):
                errs.append(f'{out}: entry {a.index} ({a.name}) changed its name, type or flags')
                continue
            raw = read_raw(f, b)
            if zlib.crc32(raw) != expect.crcs[a.index]:
                errs.append(f'{out}: entry {a.name} does not match what was written')
            elif a.index in deep:
                try:
                    unpack(raw, b)
                except ArcError as e:
                    errs.append(f'{out}: {e}')
            elif b.csize != a.csize or b.dsize != a.dsize:
                errs.append(f'{out}: entry {a.name} changed size although it was copied')
            if len(errs) > 20:
                break
    return errs
