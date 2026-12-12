from __future__ import annotations

import bisect
import hashlib
import os
import struct
import zlib
from dataclasses import dataclass, field
from typing import Callable

import lz4.block

Progress = Callable[[int, int], None]
Produce = Callable[[int, bytes], bytes]

DSAR = b'DSAR'
PSAR = b'PSAR'
DSAR_VERSION = (3, 1)
DSAR_HEAD = 32
DSAR_ENTRY = 32
PAD = b'PADDING*'
RAW = 0
LZ4 = 3
ZERO = 254
KINDS = (RAW, LZ4, ZERO)
CHUNK = 0x40000
MERGE = CHUNK + CHUNK // 4
FILE_ALIGN = 0x10000
BLOCK_ALIGN = 16
PSAR_HEAD = 32
LZ4_LEVEL = 9
EXT = '.psarc'
COPY_CHUNK = 8 << 20


class PsarcError(Exception):
    pass


@dataclass
class Block:
    uoff: int
    coff: int
    usize: int
    csize: int
    kind: int


@dataclass
class Entry:
    index: int
    md5: bytes
    zindex: int
    size: int
    offset: int
    name: str = ''


@dataclass
class Archive:
    path: str
    file_size: int
    dsar: bool
    total: int
    blocks: list[Block]
    version: tuple[int, int]
    compression: bytes
    entry_size: int
    block_size: int
    flags: int
    toc_size: int
    entries: list[Entry]
    zsizes: list[int]
    starts: list[int] = field(default_factory=list, repr=False)

    def files(self) -> list[Entry]:
        return self.entries[1:]

    def order(self) -> list[Entry]:
        return sorted(self.entries, key=lambda e: (e.offset, e.index))

    def blocks_of(self, e: Entry) -> list[int]:
        if not self.dsar or not e.size:
            return []
        i = bisect.bisect_left(self.starts, e.offset)
        if i >= len(self.blocks) or self.blocks[i].uoff != e.offset:
            return []
        end = e.offset + e.size
        out = []
        while i < len(self.blocks) and self.blocks[i].uoff < end:
            out.append(i)
            i += 1
        last = self.blocks[out[-1]]
        if last.uoff + last.usize != end:
            return []
        return out


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a


def _pad(n: int) -> bytes:
    return (PAD * (n // len(PAD) + 1))[:n]


def unpack_block(raw: bytes, b: Block) -> bytes:
    if b.kind == ZERO:
        return bytes(b.usize)
    if b.kind == RAW:
        d = raw
    elif b.kind == LZ4:
        try:
            d = lz4.block.decompress(raw, uncompressed_size=b.usize)
        except lz4.block.LZ4BlockError as x:
            raise PsarcError(f'block at {b.coff:#x}: {x}')
    else:
        raise PsarcError(f'block at {b.coff:#x}: compression type {b.kind} is not supported')
    if len(d) != b.usize:
        raise PsarcError(f'block at {b.coff:#x}: {len(d)} bytes after decompression, the table says {b.usize}')
    return d


class Reader:
    def __init__(self, arc: Archive, f):
        self.arc = arc
        self.f = f
        self.cached = -1
        self.data = b''

    def raw(self, b: Block) -> bytes:
        self.f.seek(b.coff)
        raw = self.f.read(b.csize)
        if len(raw) != b.csize:
            raise PsarcError(f'block at {b.coff:#x} is cut short')
        return raw

    def block(self, i: int) -> bytes:
        if i != self.cached:
            b = self.arc.blocks[i]
            self.data = unpack_block(self.raw(b) if b.kind != ZERO else b'', b)
            self.cached = i
        return self.data

    def read(self, off: int, n: int) -> bytes:
        if not self.arc.dsar:
            self.f.seek(off)
            d = self.f.read(n)
            if len(d) != n:
                raise PsarcError(f'{self.arc.path}: data at {off:#x} is cut short')
            return d
        out = bytearray()
        i = bisect.bisect_right(self.arc.starts, off) - 1
        while n > 0:
            if i < 0 or i >= len(self.arc.blocks):
                raise PsarcError(f'{self.arc.path}: data at {off:#x} lies outside the blocks')
            b = self.arc.blocks[i]
            d = self.block(i)
            a = off - b.uoff
            take = min(n, b.usize - a)
            out += d[a:a + take]
            off += take
            n -= take
            i += 1
        return bytes(out)

    def file(self, e: Entry, n: int | None = None) -> bytes:
        return self.read(e.offset, e.size if n is None else min(n, e.size))


def _read_blocks(f, path: str, file_size: int) -> tuple[list[Block], int]:
    head = f.read(DSAR_HEAD)
    if len(head) < DSAR_HEAD:
        raise PsarcError(f'{path}: header is cut short')
    magic, major, minor, count, head_size, total = struct.unpack_from('<4sHHIIQ', head)
    if (major, minor) != DSAR_VERSION:
        raise PsarcError(f'{path}: DSAR version {major}.{minor} is not supported')
    if head_size != DSAR_HEAD + count * DSAR_ENTRY or head_size > file_size:
        raise PsarcError(f'{path}: DSAR block table does not fit the file')
    table = f.read(count * DSAR_ENTRY)
    blocks = []
    uoff = 0
    for i in range(count):
        b = Block(*struct.unpack_from('<QQIIB', table, i * DSAR_ENTRY))
        if b.kind not in KINDS:
            raise PsarcError(f'{path}: block {i} uses compression type {b.kind}')
        if b.uoff != uoff or b.coff + b.csize > file_size or (b.kind != ZERO and b.coff < head_size):
            raise PsarcError(f'{path}: block {i} lies outside the file or out of order')
        blocks.append(b)
        uoff += b.usize
    if uoff != total:
        raise PsarcError(f'{path}: blocks hold {uoff} bytes, the header says {total}')
    return blocks, total


def read(path: str, names: bool = True) -> Archive:
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        magic = f.read(4)
        f.seek(0)
        if magic == DSAR:
            blocks, total = _read_blocks(f, path, size)
            dsar = True
        elif magic == PSAR:
            blocks, total, dsar = [], size, False
        else:
            raise PsarcError(f'{path}: not a PSARC file')
        arc = Archive(path, size, dsar, total, blocks, (0, 0), b'', 0, 0, 0, 0, [], [])
        arc.starts = [b.uoff for b in blocks]
        r = Reader(arc, f)
        head = r.read(0, PSAR_HEAD)
        magic, major, minor, comp, toc_size, es, count, bs, flags = struct.unpack('>4sHH4sIIIII', head)
        if magic != PSAR:
            raise PsarcError(f'{path}: no PSAR header inside')
        if es != 30 or count < 1 or toc_size < PSAR_HEAD + count * es or toc_size > total:
            raise PsarcError(f'{path}: PSAR table does not fit')
        toc = r.read(PSAR_HEAD, toc_size - PSAR_HEAD)
        if bs != 0x10000:
            raise PsarcError(f'{path}: PSAR block size {bs} is not supported')
        entries = []
        for i in range(count):
            p = i * es
            e = Entry(i, toc[p:p + 16], int.from_bytes(toc[p + 16:p + 20], 'big'),
                      int.from_bytes(toc[p + 20:p + 25], 'big'), int.from_bytes(toc[p + 25:p + 30], 'big'))
            if e.offset + e.size > total:
                raise PsarcError(f'{path}: entry {i} lies outside the archive')
            entries.append(e)
        zt = toc[count * es:]
        zsizes = list(struct.unpack(f'>{len(zt) // 2}H', zt[:len(zt) // 2 * 2]))
        arc.version = (major, minor)
        arc.compression = comp
        arc.entry_size = es
        arc.block_size = bs
        arc.flags = flags
        arc.toc_size = toc_size
        arc.entries = entries
        arc.zsizes = zsizes
        for e in entries:
            n = _zcount(e.size, bs)
            if e.zindex + n > len(zsizes) or zsizes[e.zindex:e.zindex + n] != _ztable(e.size, bs):
                raise PsarcError(f'{path}: entry {e.index} is stored compressed inside the PSAR, '
                                 f'which is not supported')
        if names:
            listing = r.file(entries[0]).split(b'\0')
            if len(listing) < count - 1:
                raise PsarcError(f'{path}: the file list names {len(listing)} files, the table has {count - 1}')
            by_md5 = {e.md5: e for e in entries[1:]}
            for n in listing[:count - 1]:
                e = by_md5.get(hashlib.md5(n).digest())
                if e is None:
                    raise PsarcError(f'{path}: no entry has the hash of {n.decode("utf-8", "replace")}')
                e.name = n.decode('utf-8', 'replace')
    return arc


def _zcount(size: int, bs: int) -> int:
    return (size + bs - 1) // bs


def _ztable(size: int, bs: int) -> list[int]:
    n = _zcount(size, bs)
    return [0 if (k + 1) * bs <= size else size - k * bs for k in range(n)]


def find_psarcs(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += [os.path.join(p, n) for n in sorted(os.listdir(p)) if n.lower().endswith(EXT)]
        elif p.lower().endswith(EXT) and os.path.isfile(p):
            out.append(p)
    return list(dict.fromkeys(os.path.abspath(p) for p in out))


def split(size: int) -> list[int]:
    if size <= MERGE:
        return [size] if size else []
    out = [CHUNK] * (size // CHUNK)
    if size % CHUNK:
        out.append(size % CHUNK)
    return out


def pack(data: bytes, level: int = LZ4_LEVEL) -> tuple[bytes, int]:
    return lz4.block.compress(data, mode='high_compression', compression=level, store_size=False), LZ4


@dataclass
class _Plan:
    entry: Entry
    size: int
    offset: int
    gap: int
    wide: bool
    copy: list[int]
    zindex: int = 0


@dataclass
class Written:
    size: int
    blocks: int
    total: int
    sizes: dict[int, int]
    crcs: dict[int, int]


def _place(arc: Archive, order: list[Entry], sizes: dict[int, int], toc_size: int) -> tuple[list[_Plan], int]:
    pos = toc_size
    plans = []
    for e in order:
        size = sizes.get(e.index, e.size)
        first = arc.blocks_of(e)
        aligned = e.offset % FILE_ALIGN == 0 and e.index != 0
        off = _align(pos, FILE_ALIGN) if aligned else pos
        wide = bool(first) and first[0] > 0 and arc.blocks[first[0] - 1].kind == ZERO \
            and arc.blocks[first[0]].coff % FILE_ALIGN == 0
        copy = first if e.index not in sizes else []
        if e.index not in sizes and e.size and not first:
            raise PsarcError(f'{arc.path}: entry {e.index} does not start on its own block')
        plans.append(_Plan(e, size, off, off - pos, wide, copy))
        pos = off + size
    return plans, pos


def _layout(arc: Archive, sizes: dict[int, int]) -> tuple[list[_Plan], int, list[int]]:
    order = arc.order()
    fixed = sum(_zcount(sizes.get(e.index, e.size), arc.block_size) for e in order)
    gaps = sum(1 for e in order if e.offset % FILE_ALIGN == 0 and e.index != 0)
    for _ in range(16):
        toc_size = PSAR_HEAD + len(arc.entries) * arc.entry_size + 2 * (fixed + gaps)
        plans, total = _place(arc, order, sizes, toc_size)
        now = sum(1 for p in plans if p.gap)
        if now == gaps:
            break
        gaps = now
    else:
        raise PsarcError(f'{arc.path}: could not settle the PSAR layout')
    if toc_size >= 1 << 32:
        raise PsarcError(f'{arc.path}: PSAR table is too large')
    zsizes: list[int] = []
    for p in plans:
        if p.gap:
            zsizes.append(p.gap)
        p.zindex = len(zsizes)
        zsizes += _ztable(p.size, arc.block_size)
    return plans, total, zsizes


def _toc(arc: Archive, plans: list[_Plan], zsizes: list[int]) -> bytes:
    toc_size = PSAR_HEAD + len(arc.entries) * arc.entry_size + 2 * len(zsizes)
    out = bytearray(struct.pack('>4sHH4sIIIII', PSAR, arc.version[0], arc.version[1], arc.compression, toc_size,
                                arc.entry_size, len(arc.entries), arc.block_size, arc.flags))
    by_index = {p.entry.index: p for p in plans}
    for e in arc.entries:
        p = by_index[e.index]
        out += e.md5 + p.zindex.to_bytes(4, 'big') + p.size.to_bytes(5, 'big') + p.offset.to_bytes(5, 'big')
    out += struct.pack(f'>{len(zsizes)}H', *zsizes)
    return bytes(out)


def write(arc: Archive, out: str, sizes: dict[int, int], produce: Produce,
          progress: Progress | None = None, level: int = LZ4_LEVEL) -> Written:
    if not arc.dsar:
        raise PsarcError(f'{arc.path}: only DSAR-compressed archives can be rewritten')
    plans, total, zsizes = _layout(arc, sizes)
    toc = _toc(arc, plans, zsizes)
    count = 1 + sum(len(p.copy) if p.copy else len(split(p.size)) for p in plans) \
        + sum(1 for p in plans if p.gap)
    head_size = DSAR_HEAD + count * DSAR_ENTRY
    table: list[Block] = []
    crcs: dict[int, int] = {}
    work = sum(p.size for p in plans)
    done = 0
    with open(arc.path, 'rb') as f, open(out, 'wb') as o:
        r = Reader(arc, f)
        o.write(bytes(head_size))
        pos = head_size
        uoff = 0

        def put(blob: bytes, usize: int, kind: int, wide: bool = False) -> None:
            nonlocal pos, uoff
            near = _align(pos, BLOCK_ALIGN)
            coff = _align(near, FILE_ALIGN) if wide else near
            o.write(_pad(near - pos) + _pad(coff - near))
            o.write(blob)
            table.append(Block(uoff, coff, usize, len(blob), kind))
            pos = coff + len(blob)
            uoff += usize

        blob, kind = pack(toc, level)
        put(blob, len(toc), kind)
        for p in plans:
            if p.gap:
                table.append(Block(uoff, _align(pos, BLOCK_ALIGN), p.gap, 0, ZERO))
                uoff += p.gap
            if uoff != p.offset:
                raise PsarcError(f'{out}: entry {p.entry.index} written at the wrong offset')
            if p.copy:
                crc = 0
                for k, i in enumerate(p.copy):
                    b = arc.blocks[i]
                    raw = r.raw(b) if b.kind != ZERO else b''
                    crc = zlib.crc32(raw, crc)
                    put(raw, b.usize, b.kind, p.wide and k == 0)
                crcs[p.entry.index] = crc
            elif p.entry.index in sizes:
                data = produce(p.entry.index, r.file(p.entry))
                if len(data) != p.size:
                    raise PsarcError(f'{out}: entry {p.entry.index} came out {len(data)} bytes, '
                                     f'planned {p.size}')
                crcs[p.entry.index] = zlib.crc32(data)
                at = 0
                for k, n in enumerate(split(p.size)):
                    blob, kind = pack(data[at:at + n], level)
                    put(blob, n, kind, p.wide and k == 0)
                    at += n
            done += p.size
            if progress:
                progress(done, work)
        if len(table) != count or uoff != total:
            raise PsarcError(f'{out}: wrote {len(table)} blocks for {uoff} bytes, planned {count} for {total}')
        o.seek(0)
        o.write(struct.pack('<4sHHIIQ', DSAR, *DSAR_VERSION, count, head_size, total) + PAD)
        o.write(b''.join(struct.pack('<QQIIB', b.uoff, b.coff, b.usize, b.csize, b.kind) + b'\x55' * 7
                         for b in table))
    return Written(pos, count, total, {p.entry.index: p.size for p in plans}, crcs)


def verify(out: str, arc: Archive, expect: Written, deep: set[int]) -> list[str]:
    errs = []
    try:
        got = read(out)
    except (PsarcError, OSError) as e:
        return [str(e)]
    if got.file_size != expect.size or len(got.blocks) != expect.blocks or got.total != expect.total:
        errs.append(f'{out}: {got.file_size} bytes in {len(got.blocks)} blocks, '
                    f'expected {expect.size} in {expect.blocks}')
    if len(got.entries) != len(arc.entries):
        return errs + [f'{out}: {len(got.entries)} entries, expected {len(arc.entries)}']
    with open(out, 'rb') as f:
        r = Reader(got, f)
        for a, b in zip(arc.entries, got.entries):
            if a.md5 != b.md5 or a.name != b.name:
                errs.append(f'{out}: entry {a.index} ({a.name}) changed its name')
                continue
            if b.size != expect.sizes[a.index]:
                errs.append(f'{out}: entry {a.name} is {b.size} bytes, expected {expect.sizes[a.index]}')
                continue
            if a.index in deep:
                if zlib.crc32(r.file(b)) != expect.crcs[a.index]:
                    errs.append(f'{out}: entry {a.name} does not match what was written')
            elif b.size:
                crc = 0
                for i in got.blocks_of(b):
                    bl = got.blocks[i]
                    crc = zlib.crc32(r.raw(bl) if bl.kind != ZERO else b'', crc)
                if not got.blocks_of(b) or crc != expect.crcs.get(a.index):
                    errs.append(f'{out}: entry {a.name} was not copied as it was')
            if len(errs) > 20:
                break
    return errs


def check(path: str, progress: Progress | None = None) -> list[str]:
    try:
        arc = read(path)
    except (PsarcError, OSError) as e:
        return [str(e)]
    if not arc.dsar:
        return []
    errs = []
    with open(path, 'rb') as f:
        r = Reader(arc, f)
        for i, b in enumerate(arc.blocks):
            try:
                r.block(i)
            except PsarcError as e:
                errs.append(f'{path}: {e}')
                if len(errs) > 20:
                    break
            if progress and i % 256 == 0:
                progress(b.uoff, arc.total)
    return errs
