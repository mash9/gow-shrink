from __future__ import annotations

import os
import struct
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

import lz4.block

MAGIC = b'LSPK'
VERSION = 18
HEADER = struct.Struct('<4sIQIBB16sH')
ENTRY = struct.Struct('<256sIHBBII')
INFO = struct.Struct('<IHBBII')
NAME_LEN = 256
ALIGN = 64
PART_LIMIT = (1 << 32) - (1 << 20)
FLAG_TABLE = 0x10
METHOD_NONE = 0
METHOD_ZLIB = 1
METHOD_LZ4 = 2
METHOD_ZSTD = 3
LEVEL_MAX = 0x40
ZSTD_LEVEL = 9
LZ4_LEVEL = 9
EXT = '.pak'
COPY = 1 << 22
PAD = 0xad


class PakError(Exception):
    pass


def part_path(path: str, part: int) -> str:
    if part == 0:
        return path
    stem, ext = os.path.splitext(path)
    return f'{stem}_{part}{ext}'


def _align(pos: int, base: int) -> int:
    return base + (pos - base + ALIGN - 1) // ALIGN * ALIGN


@dataclass
class Entry:
    name: str
    offset: int
    part: int
    flags: int
    size: int
    usize: int
    key: int | None = None
    crc: int | None = None

    @property
    def method(self) -> int:
        return self.flags & 0x0f

    @property
    def length(self) -> int:
        return self.usize if self.method else self.size

    def info(self) -> bytes:
        return INFO.pack(self.offset & 0xffffffff, self.offset >> 32, self.part, self.flags, self.size, self.usize)

    def record(self) -> bytes:
        name = self.name.encode('utf-8')
        if len(name) >= NAME_LEN:
            raise PakError(f'{self.name}: name longer than {NAME_LEN - 1} bytes')
        return ENTRY.pack(name, self.offset & 0xffffffff, self.offset >> 32, self.part, self.flags, self.size, self.usize)


@dataclass
class Pak:
    path: str
    version: int
    flags: int
    priority: int
    md5: bytes
    entries: list[Entry]
    part_paths: list[str]
    part_sizes: list[int]
    list_offset: int
    tail_size: int
    index: dict[str, Entry] = field(default_factory=dict)

    @property
    def parts(self) -> int:
        return len(self.part_paths)

    @property
    def file_size(self) -> int:
        return sum(self.part_sizes)

    @property
    def has_table(self) -> bool:
        return bool(self.flags & FLAG_TABLE)

    def entry(self, name: str) -> Entry | None:
        return self.index.get(name.lower())

    @classmethod
    def open(cls, path: str, part_paths: list[str] | None = None) -> 'Pak':
        with open(path, 'rb') as f:
            head = f.read(HEADER.size)
            if len(head) < HEADER.size:
                raise PakError(f'{os.path.basename(path)}: too small for an LSPK header')
            magic, version, list_off, list_size, flags, prio, md5, parts = HEADER.unpack(head)
            if magic != MAGIC:
                raise PakError(f'{os.path.basename(path)}: not an LSPK package')
            if version != VERSION:
                raise PakError(f'{os.path.basename(path)}: LSPK version {version} is not supported (only {VERSION})')
            size0 = os.fstat(f.fileno()).st_size
            if list_off + list_size != size0 or list_size < 8:
                raise PakError(f'{os.path.basename(path)}: file list at {list_off} (+{list_size}) does not end the file '
                               f'({size0} bytes)')
            f.seek(list_off)
            tail = f.read(list_size)
        count, csize = struct.unpack_from('<II', tail)
        if 8 + csize > len(tail):
            raise PakError(f'{os.path.basename(path)}: file list runs past the end of the file')
        try:
            raw = lz4.block.decompress(tail[8:8 + csize], uncompressed_size=count * ENTRY.size)
        except lz4.block.LZ4BlockError as e:
            raise PakError(f'{os.path.basename(path)}: file list does not decompress: {e}')
        if len(raw) != count * ENTRY.size:
            raise PakError(f'{os.path.basename(path)}: file list has {len(raw)} bytes, expected {count * ENTRY.size}')
        entries = []
        for i in range(count):
            name, o1, o2, part, fl, size, usize = ENTRY.unpack_from(raw, i * ENTRY.size)
            entries.append(Entry(name.split(b'\0', 1)[0].decode('utf-8'), o1 | (o2 << 32), part, fl, size, usize))
        if part_paths is None:
            part_paths = [part_path(path, i) for i in range(parts)]
        if len(part_paths) != parts:
            raise PakError(f'{os.path.basename(path)}: header lists {parts} parts, {len(part_paths)} were given')
        sizes = [size0]
        for p in part_paths[1:]:
            if not os.path.isfile(p):
                raise PakError(f'{os.path.basename(path)}: part {os.path.basename(p)} is missing')
            sizes.append(os.path.getsize(p))
        pak = cls(path, version, flags, prio, md5, entries, list(part_paths), sizes, list_off, list_size)
        pak._check_bounds()
        if flags & FLAG_TABLE:
            pak._read_table(tail[8 + csize:])
        elif len(tail) != 8 + csize:
            raise PakError(f'{os.path.basename(path)}: {len(tail) - 8 - csize} unknown bytes after the file list')
        for e in entries:
            pak.index.setdefault(e.name.lower(), e)
        return pak

    def _check_bounds(self) -> None:
        for e in self.entries:
            if e.part >= self.parts:
                raise PakError(f'{e.name}: part {e.part} of {self.parts}')
            end = self.list_offset if e.part == 0 else self.part_sizes[e.part]
            if e.offset + e.size > end or (e.part == 0 and e.offset < HEADER.size):
                raise PakError(f'{e.name}: data at {e.offset} (+{e.size}) is outside part {e.part}')

    def _read_table(self, blob: bytes) -> None:
        name = os.path.basename(self.path)
        if len(blob) < 4:
            raise PakError(f'{name}: lookup table is missing')
        csize, = struct.unpack_from('<I', blob)
        if 4 + csize != len(blob):
            raise PakError(f'{name}: lookup table is {csize} bytes but {len(blob) - 4} follow the file list')
        n = len(self.entries)
        try:
            raw = lz4.block.decompress(blob[4:], uncompressed_size=4 + 24 * n)
        except lz4.block.LZ4BlockError as e:
            raise PakError(f'{name}: lookup table does not decompress: {e}')
        if len(raw) != 4 + 24 * n or struct.unpack_from('<I', raw)[0] != n:
            raise PakError(f'{name}: lookup table does not list the {n} entries')
        keys = struct.unpack_from(f'<{n}Q', raw, 4)
        if list(keys) != sorted(keys):
            raise PakError(f'{name}: lookup table keys are not sorted')
        by_info = {e.info(): e for e in self.entries}
        if len(by_info) != n:
            raise PakError(f'{name}: several entries share one location')
        base = 4 + 8 * n
        for i, k in enumerate(keys):
            e = by_info.get(raw[base + 16 * i:base + 16 * i + 16])
            if e is None or e.key is not None:
                raise PakError(f'{name}: lookup table record {i} does not match an entry')
            e.key = k

    def table_blob(self, entries: list[Entry]) -> bytes:
        if any(e.key is None for e in entries):
            raise PakError(f'{os.path.basename(self.path)}: an entry has no lookup key')
        rows = sorted(entries, key=lambda e: e.key)
        raw = struct.pack('<I', len(rows)) + b''.join(struct.pack('<Q', e.key) for e in rows) \
            + b''.join(e.info() for e in rows)
        packed = lz4.block.compress(raw, mode='high_compression', compression=12, store_size=False)
        return struct.pack('<I', len(packed)) + packed

    def read_raw(self, e: Entry, handles: dict | None = None) -> bytes:
        f = _handle(handles, self.part_paths[e.part]) if handles is not None else open(self.part_paths[e.part], 'rb')
        try:
            f.seek(e.offset)
            data = f.read(e.size)
        finally:
            if handles is None:
                f.close()
        if len(data) != e.size:
            raise PakError(f'{e.name}: short read')
        return data

    def read(self, e: Entry, handles: dict | None = None) -> bytes:
        return decode(e, self.read_raw(e, handles))

    def read_head(self, e: Entry, size: int, handles: dict) -> bytes:
        if e.method == METHOD_NONE:
            return self.read_range(e, 0, min(size, e.size), handles)
        step = 4096
        while True:
            n = min(e.size, step)
            f = _handle(handles, self.part_paths[e.part])
            f.seek(e.offset)
            blob = f.read(n)
            out = _head(e, blob, size)
            if len(out) >= min(size, e.usize) or n == e.size:
                return out[:size]
            step *= 4

    def read_range(self, e: Entry, offset: int, size: int, handles: dict) -> bytes:
        if e.method:
            raise PakError(f'{e.name}: compressed entries cannot be read in parts')
        if offset < 0 or offset + size > e.size:
            raise PakError(f'{e.name}: range {offset} (+{size}) is outside the {e.size} byte entry')
        f = _handle(handles, self.part_paths[e.part])
        f.seek(e.offset + offset)
        data = f.read(size)
        if len(data) != size:
            raise PakError(f'{e.name}: short read')
        return data


def _zstd():
    try:
        import zstandard
    except ImportError:
        raise PakError('zstd data needs the zstandard package (pip install zstandard)') from None
    return zstandard


def _handle(handles: dict, path: str):
    key = (threading.get_ident(), path)
    f = handles.get(key)
    if f is None:
        f = handles[key] = open(path, 'rb')
    return f


def _lz4_head(src: bytes, size: int) -> bytes:
    out = bytearray()
    i = 0
    n = len(src)
    while i < n and len(out) < size:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while i < n:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        out += src[i:i + lit]
        i += lit
        if i + 2 > n or len(out) >= size:
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        ml = (token & 15) + 4
        if token & 15 == 15:
            while i < n:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        if not off or off > len(out):
            raise PakError('LZ4 data is corrupt')
        start = len(out) - off
        for k in range(ml):
            out.append(out[start + k])
    return bytes(out)


def _head(e: Entry, blob: bytes, size: int) -> bytes:
    m = e.method
    if m == METHOD_LZ4:
        return _lz4_head(blob, size)
    if m == METHOD_ZLIB:
        return zlib.decompressobj().decompress(blob, size)
    if m == METHOD_ZSTD:
        zstandard = _zstd()
        try:
            return zstandard.ZstdDecompressor().decompressobj().decompress(blob)[:size]
        except zstandard.ZstdError as x:
            raise PakError(f'{e.name}: {x}')
    raise PakError(f'{e.name}: unknown compression method {m}')


def close_all(handles: dict) -> None:
    for f in handles.values():
        f.close()
    handles.clear()


def decode(e: Entry, data: bytes) -> bytes:
    m = e.method
    if m == METHOD_NONE:
        return data
    if m == METHOD_LZ4:
        out = lz4.block.decompress(data, uncompressed_size=e.usize)
    elif m == METHOD_ZLIB:
        out = zlib.decompress(data)
    elif m == METHOD_ZSTD:
        zstandard = _zstd()
        try:
            out = zstandard.ZstdDecompressor().decompress(data, max_output_size=e.usize)
        except zstandard.ZstdError as x:
            raise PakError(f'{e.name}: {x}')
    else:
        raise PakError(f'{e.name}: unknown compression method {m}')
    if len(out) != e.usize:
        raise PakError(f'{e.name}: decompressed to {len(out)} bytes, expected {e.usize}')
    return out


def compress(method: int, data: bytes, level: int | None = None) -> bytes:
    if method == METHOD_LZ4:
        return lz4.block.compress(data, mode='high_compression', compression=level or LZ4_LEVEL, store_size=False)
    if method == METHOD_ZSTD:
        return _zstd().ZstdCompressor(level=level or ZSTD_LEVEL).compress(data)
    if method == METHOD_ZLIB:
        return zlib.compress(data, level or 9)
    raise PakError(f'writing compression method {method} is not supported')


def encode(e: Entry, data: bytes) -> tuple[bytes, int]:
    if e.method == METHOD_NONE:
        return data, 0
    try:
        return compress(e.method, data), len(data)
    except PakError as x:
        raise PakError(f'{e.name}: {x}')


@dataclass
class Stored:
    blob: bytes
    flags: int
    usize: int


@dataclass
class Late:
    make: Callable[[], bytes | Stored]


def find_paks(paths: list[str], names: tuple[str, ...]) -> list[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            for n in names:
                q = os.path.join(p, n)
                if os.path.isfile(q):
                    out.append(os.path.abspath(q))
        elif os.path.isfile(p) and p.lower().endswith(EXT):
            out.append(os.path.abspath(p))
    return list(dict.fromkeys(out))


@dataclass
class Written:
    entries: list[Entry]
    part_sizes: list[int]
    tail: bytes


def _lz4_bound(n: int) -> int:
    return n + n // 255 + 16


def _tail_reserve(n: int, table: bool) -> int:
    size = 8 + _lz4_bound(n * ENTRY.size)
    if table:
        size += 4 + _lz4_bound(4 + 24 * n)
    return size + ALIGN


def _produce(e: Entry, make) -> Stored:
    out = make()
    if isinstance(out, Stored):
        return out
    blob, usize = encode(e, out)
    return Stored(blob, e.flags, usize)


def write(pak: Pak, outs: Callable[[int], str], replace: dict[str, Callable[[], bytes | Stored] | None],
          handles: dict, progress=None, limit: int = PART_LIMIT, workers: int = 1) -> Written:
    keep = [e for e in pak.entries if replace.get(e.name, ...) is not None]
    late = {e.name for e in keep if isinstance(replace.get(e.name), Late)}
    order = sorted(keep, key=lambda e: (e.name in late, e.part, e.offset))
    pool = ThreadPoolExecutor(max(1, workers)) if workers > 1 else None
    pending: dict[int, object] = {}
    window = max(1, workers) * 4
    ahead = 0
    reserve = _tail_reserve(len(keep), pak.has_table)
    total = sum(e.size for e in order) or 1
    news: dict[int, Entry] = {}
    files = []
    part = 0
    f = open(outs(0), 'wb')
    files.append(f)
    f.write(b'\0' * HEADER.size)
    pos = HEADER.size
    sizes = []
    done = 0
    try:
        for n, e in enumerate(order):
            if pool is not None:
                while ahead < len(order) and ahead < n + window:
                    x = order[ahead]
                    mk = replace.get(x.name, ...)
                    if mk is not ... and not isinstance(mk, Late):
                        pending[ahead] = pool.submit(_produce, x, mk)
                    ahead += 1
            make = replace.get(e.name, ...)
            flags = e.flags
            if make is ...:
                blob = None
                size, usize = e.size, e.usize
            elif isinstance(make, Late):
                st = _produce(e, make.make)
                blob, flags, usize = st.blob, st.flags, st.usize
                size = len(blob)
            else:
                st = pending.pop(n).result() if pool is not None else _produce(e, make)
                blob, flags, usize = st.blob, st.flags, st.usize
                size = len(blob)
            base = HEADER.size if part == 0 else 0
            at = _align(pos, base)
            cap = limit - (reserve if part == 0 else 0)
            if at + size > cap and pos > base:
                sizes.append(pos)
                part += 1
                f = open(outs(part), 'wb')
                files.append(f)
                pos = at = 0
            if at + size > (limit - (reserve if part == 0 else 0)):
                raise PakError(f'{e.name}: {size} bytes do not fit in one part')
            if at > pos:
                f.write(bytes([PAD]) * (at - pos))
            crc = 0
            if blob is None:
                src = _handle(handles, pak.part_paths[e.part])
                src.seek(e.offset)
                left = e.size
                while left:
                    chunk = src.read(min(COPY, left))
                    if not chunk:
                        raise PakError(f'{e.name}: short read')
                    crc = zlib.crc32(chunk, crc)
                    f.write(chunk)
                    left -= len(chunk)
            else:
                crc = zlib.crc32(blob)
                f.write(blob)
            news[id(e)] = Entry(e.name, at, part, flags, size, usize, e.key, crc)
            pos = at + size
            done += e.size
            if progress:
                progress(done, total)
        entries = [news[id(e)] for e in keep]
        records = b''.join(n.record() for n in entries)
        packed = lz4.block.compress(records, mode='high_compression', compression=12, store_size=False)
        tail = struct.pack('<II', len(entries), len(packed)) + packed
        if pak.has_table:
            tail += pak.table_blob(entries)
        f0 = files[0]
        if part == 0:
            list_off = _align(pos, HEADER.size)
            f0.write(bytes([PAD]) * (list_off - pos))
        else:
            sizes.append(pos)
            end0 = sizes[0]
            f0.seek(end0)
            list_off = _align(end0, HEADER.size)
            f0.write(bytes([PAD]) * (list_off - end0))
        if list_off + len(tail) > limit:
            raise PakError(f'{os.path.basename(pak.path)}: the file list does not fit in the first part')
        f0.write(tail)
        f0.seek(0)
        f0.write(HEADER.pack(MAGIC, VERSION, list_off, len(tail), pak.flags, pak.priority, pak.md5, part + 1))
        if part == 0:
            sizes.append(list_off + len(tail))
        else:
            sizes[0] = list_off + len(tail)
    finally:
        if pool is not None:
            for fut in pending.values():
                fut.cancel()
            pool.shutdown(wait=True)
        for x in files:
            x.close()
    if progress:
        progress(total, total)
    return Written(entries, sizes, tail)


def verify(out_paths: list[str], expect: Written, progress=None) -> list[str]:
    errs = []
    try:
        got = Pak.open(out_paths[0], out_paths)
    except PakError as e:
        return [str(e)]
    if len(got.entries) != len(expect.entries):
        return [f'{len(got.entries)} entries, expected {len(expect.entries)}']
    for a, b in zip(got.entries, expect.entries):
        if (a.name, a.offset, a.part, a.flags, a.size, a.usize) != (b.name, b.offset, b.part, b.flags, b.size, b.usize):
            errs.append(f'{b.name}: file list entry does not match what was written')
        elif b.key is not None and a.key != b.key:
            errs.append(f'{b.name}: lookup key does not match')
        if len(errs) > 20:
            return errs
    if got.part_sizes != expect.part_sizes:
        errs.append(f'part sizes {got.part_sizes} do not match {expect.part_sizes}')
    if errs:
        return errs
    handles: dict = {}
    total = sum(e.size for e in got.entries) or 1
    done = 0
    try:
        for a, b in sorted(zip(got.entries, expect.entries), key=lambda x: (x[0].part, x[0].offset)):
            f = _handle(handles, got.part_paths[a.part])
            f.seek(a.offset)
            crc = 0
            left = a.size
            while left:
                chunk = f.read(min(COPY, left))
                if not chunk:
                    break
                crc = zlib.crc32(chunk, crc)
                left -= len(chunk)
            if left or crc != b.crc:
                errs.append(f'{a.name}: data does not match what was written')
                if len(errs) > 20:
                    break
            done += a.size
            if progress:
                progress(done, total)
    finally:
        close_all(handles)
    if progress:
        progress(total, total)
    return errs
