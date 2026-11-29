from __future__ import annotations

import glob
import hashlib
import os
import re
import struct
import zlib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Union

Progress = Callable[[int, int], None]
Blob = tuple[int, int]
Payload = Union[bytes, list]

PAK_MAGIC = b'KPKA'
PAK_HEADER = struct.Struct('<4sBBHII')
PAK_ENTRY = struct.Struct('<IIQQQQQ')
CHUNK_HEAD = struct.Struct('<II')
METHOD_STORE = 0
METHOD_DEFLATE = 1
METHOD_ZSTD = 2
METHODS = (METHOD_STORE, METHOD_DEFLATE, METHOD_ZSTD)
ATTR_CHUNKED = 0x1000000
FLAG_EXTRA = 0x4
FLAG_ENCRYPTED = 0x8
FLAG_CHUNKS = 0x20
V42_FLAGS = FLAG_EXTRA | FLAG_ENCRYPTED | FLAG_CHUNKS
EXTRA = bytes.fromhex('000000000102005757')
KEY_SIZE = 128
BLOCK_OFFSET_MASK = (1 << 40) - 1
BLOCK_SIZE_SHIFT = 42
DEFLATE_LEVEL = 6
ZSTD_LEVEL = 3
COPY_CHUNK = 16 << 20
GAME_EXE = 're8.exe'
RSA_EXPONENT = 0x10001
CIPHER_PERIOD = 256 * 29


class PakError(Exception):
    pass


_M = 0xffffffff


def murmur3_32(data: bytes, seed: int = 0) -> int:
    h = seed
    n = len(data) // 4
    for (k,) in struct.iter_unpack('<I', data[:n * 4]):
        k = (k * 0xcc9e2d51) & _M
        k = ((k << 15) | (k >> 17)) & _M
        k = (k * 0x1b873593) & _M
        h ^= k
        h = ((h << 13) | (h >> 19)) & _M
        h = (h * 5 + 0xe6546b64) & _M
    tail = data[n * 4:]
    if tail:
        k = int.from_bytes(tail, 'little')
        k = (k * 0xcc9e2d51) & _M
        k = ((k << 15) | (k >> 17)) & _M
        k = (k * 0x1b873593) & _M
        h ^= k
    h ^= len(data)
    h ^= h >> 16
    h = (h * 0x85ebca6b) & _M
    h ^= h >> 13
    h = (h * 0xc2b2ae35) & _M
    h ^= h >> 16
    return h


def path_hash(path: str) -> tuple[int, int]:
    return (murmur3_32(path.lower().encode('utf-16le'), _M),
            murmur3_32(path.upper().encode('utf-16le'), _M))


KEYS: tuple[int, ...] = ()


def parse_key(text: str) -> int:
    raw = bytes.fromhex(re.sub(r'\s+', '', text))
    if len(raw) != KEY_SIZE:
        raise PakError(f'a pak key must be {KEY_SIZE} bytes of hex, got {len(raw)} bytes')
    return int.from_bytes(raw, 'little')


def set_keys(keys: Iterable[int]) -> None:
    global KEYS
    KEYS = tuple(dict.fromkeys(keys))


def table_key(key: bytes, modulus: int) -> bytes:
    return pow(int.from_bytes(key, 'little'), RSA_EXPONENT, modulus).to_bytes(KEY_SIZE + 1, 'little')


def table_cipher(key: bytes, modulus: int) -> bytes:
    k = table_key(key, modulus)
    return bytes((i + k[i % 32] * k[i % 29]) & 0xff for i in range(CIPHER_PERIOD))


def _plausible(raw: bytes, size: int) -> bool:
    for t in PAK_ENTRY.iter_unpack(raw):
        e = Entry(*t)
        if e.method not in METHODS or (not e.chunked and e.offset + e.csize > size):
            return False
    return True


def open_table(raw: bytes, key: bytes, size: int, keys: Iterable[int]) -> tuple[bytes, int]:
    fallback = None
    for n in keys:
        k = table_key(key, n)
        dec = xor_stream(raw, table_cipher(key, n))
        if hashlib.sha3_256(dec).digest() == k[:32]:
            return dec, n
        if fallback is None and _plausible(dec, size):
            fallback = dec, n
    if fallback is None:
        raise PakError('the entry table is encrypted and no pak key opens it; '
                       'set "pak_key" for this game in keys.json')
    return fallback


def xor_stream(data: bytes, stream: bytes) -> bytes:
    n = len(data)
    if not n:
        return data
    pad = stream * (n // len(stream) + 1)
    return (int.from_bytes(data, 'little') ^ int.from_bytes(pad[:n], 'little')).to_bytes(n, 'little')


@dataclass(frozen=True)
class Entry:
    lo: int
    hi: int
    offset: int
    csize: int
    size: int
    attr: int
    checksum: int
    chunks: tuple[tuple[int, int], ...] = ()
    block_size: int = 0

    @property
    def key(self) -> tuple[int, int]:
        return self.lo, self.hi

    @property
    def method(self) -> int:
        return self.attr & 0xf

    @property
    def chunked(self) -> bool:
        return bool(self.attr & ATTR_CHUNKED)

    @property
    def blob(self) -> Blob:
        if self.chunked:
            return (self.chunks[0][0] if self.chunks else -1 - self.offset), self.csize
        return self.offset, self.csize


def block_count(size: int, block_size: int) -> int:
    return -(-size // block_size) if block_size else 0


@dataclass
class Pak:
    path: str
    major: int
    minor: int
    flags: int
    tag: int
    entries: list[Entry]
    file_size: int
    extra: bytes = b''
    key: bytes = b''
    block_size: int = 0
    blocks: list[int] = field(default_factory=list)
    data_start: int = 0
    modulus: int = 0

    @classmethod
    def open(cls, path: str, keys: Iterable[int] | None = None) -> Pak:
        size = os.path.getsize(path)
        name = os.path.basename(path)
        with open(path, 'rb') as f:
            head = f.read(PAK_HEADER.size)
            if len(head) < PAK_HEADER.size:
                raise PakError(f'{name}: too short')
            magic, major, minor, flags, count, tag = PAK_HEADER.unpack(head)
            if magic != PAK_MAGIC:
                raise PakError(f'{name}: not a KPKA pak')
            if (major, minor) == (4, 0):
                if flags:
                    raise PakError(f'{name}: pak flags {flags:#x} (encrypted table?) are not supported')
            elif (major, minor) == (4, 2):
                if flags & ~V42_FLAGS:
                    raise PakError(f'{name}: pak flags {flags:#x} are not supported')
            else:
                raise PakError(f'{name}: pak version {major}.{minor} is not supported')
            raw = f.read(count * PAK_ENTRY.size)
            if len(raw) != count * PAK_ENTRY.size:
                raise PakError(f'{name}: entry table runs past the end of the file')
            extra = key = b''
            modulus = 0
            if flags & FLAG_EXTRA:
                extra = f.read(len(EXTRA))
                if extra != EXTRA:
                    raise PakError(f'{name}: unknown data after the entry table ({extra.hex()})')
            if flags & FLAG_ENCRYPTED:
                key = f.read(KEY_SIZE)
                if len(key) != KEY_SIZE:
                    raise PakError(f'{name}: table key runs past the end of the file')
                try:
                    raw, modulus = open_table(raw, key, size, KEYS if keys is None else keys)
                except PakError as e:
                    raise PakError(f'{name}: {e}') from None
            block_size = 0
            blocks: list[int] = []
            if flags & FLAG_CHUNKS:
                ch = f.read(CHUNK_HEAD.size)
                if len(ch) != CHUNK_HEAD.size:
                    raise PakError(f'{name}: chunk table runs past the end of the file')
                block_size, n = CHUNK_HEAD.unpack(ch)
                tb = f.read(n * 8)
                if len(tb) != n * 8:
                    raise PakError(f'{name}: chunk table runs past the end of the file')
                blocks = list(struct.unpack(f'<{n}Q', tb))
            data_start = f.tell()
        entries = []
        for t in PAK_ENTRY.iter_unpack(raw):
            e = Entry(*t)
            if e.chunked:
                n = block_count(e.size, block_size)
                if not block_size or e.offset + n > len(blocks):
                    raise PakError(f'{name}: entry {e.lo:08x}{e.hi:08x} points past the chunk table')
                chunks = tuple((b & BLOCK_OFFSET_MASK, b >> BLOCK_SIZE_SHIFT) for b in blocks[e.offset:e.offset + n])
                e = replace(e, chunks=chunks, block_size=block_size)
            entries.append(e)
        return cls(path, major, minor, flags, tag, entries, size, extra, key, block_size, blocks, data_start, modulus)

    @property
    def table_end(self) -> int:
        return self.data_start

    def blobs(self) -> list[Blob]:
        return sorted({e.blob for e in self.entries})

    def unique(self) -> list[Entry]:
        return list({e.blob: e for e in self.entries}.values())

    def check_layout(self) -> list[str]:
        errs = []
        units = {e.blob for e in self.entries if not e.chunked}
        units |= {(b & BLOCK_OFFSET_MASK, b >> BLOCK_SIZE_SHIFT) for b in self.blocks}
        end = self.data_start
        for off, cs in sorted(units):
            if off < end:
                errs.append(f'data at {off:#x} overlaps the previous entry or the table')
            elif off > end:
                errs.append(f'{off - end} unused bytes before {off:#x}')
            end = max(end, off + cs)
            if len(errs) > 20:
                return errs
        if end != self.file_size:
            errs.append(f'data ends at {end:#x}, file size is {self.file_size:#x}')
        bad_bits = sum(1 for b in self.blocks if (b >> 40) & 3)
        if bad_bits:
            errs.append(f'{bad_bits} chunk blocks have unknown flag bits')
        groups: dict[int, int] = {}
        for e in self.entries:
            if e.chunked and groups.setdefault(e.offset, len(e.chunks)) != len(e.chunks):
                errs.append(f'chunked entries at block {e.offset} disagree on their length')
        pos = 0
        for start in sorted(groups):
            if start < pos:
                errs.append(f'chunked entries overlap at block {start}')
            elif start > pos:
                errs.append(f'{start - pos} unused chunk blocks before block {start}')
            pos = max(pos, start + groups[start])
        if pos != len(self.blocks):
            errs.append(f'chunked entries end at block {pos}, the chunk table has {len(self.blocks)}')
        for e in self.entries:
            name = f'entry {e.lo:08x}{e.hi:08x}'
            if e.chunked:
                if e.method != METHOD_STORE:
                    errs.append(f'{name}: chunked entry with compression {e.method}')
                elif e.csize != sum(cs for _, cs in e.chunks):
                    errs.append(f'{name}: chunk sizes do not add up to csize')
                elif any(cs > self.block_size for _, cs in e.chunks):
                    errs.append(f'{name}: chunk larger than the block size')
            elif e.method not in METHODS:
                errs.append(f'{name}: compression {e.method} is not supported')
            elif e.method == METHOD_STORE and e.csize != e.size and self.minor == 0:
                errs.append(f'{name}: stored entry with csize {e.csize} != size {e.size}')
            if len(errs) > 20:
                break
        return errs


def _zstd():
    try:
        import zstandard
    except ImportError:
        raise PakError('zstd data needs the zstandard package (pip install zstandard)') from None
    return zstandard


def decode(method: int, raw: bytes, size: int) -> bytes:
    if method == METHOD_STORE:
        return raw
    if method == METHOD_DEFLATE:
        data = zlib.decompress(raw, -15)
    elif method == METHOD_ZSTD:
        zstandard = _zstd()
        try:
            data = zstandard.ZstdDecompressor().decompress(raw, max_output_size=max(size, 1))
        except zstandard.ZstdError as e:
            raise PakError(f'zstd: {e}') from None
    else:
        raise PakError(f'compression {method} is not supported')
    if len(data) != size:
        raise PakError(f'entry decompresses to {len(data)} bytes, expected {size}')
    return data


def encode(method: int, data: bytes) -> bytes:
    if method == METHOD_STORE:
        return data
    if method == METHOD_ZSTD:
        return _zstd().ZstdCompressor(level=ZSTD_LEVEL).compress(data)
    co = zlib.compressobj(DEFLATE_LEVEL, zlib.DEFLATED, -15)
    return co.compress(data) + co.flush()


def decode_block(raw: bytes, block_size: int) -> bytes:
    if len(raw) == block_size:
        return raw
    zstandard = _zstd()
    try:
        data = zstandard.ZstdDecompressor().decompress(raw, max_output_size=block_size)
    except zstandard.ZstdError as e:
        raise PakError(f'zstd chunk: {e}') from None
    if len(data) != block_size:
        raise PakError(f'chunk decompresses to {len(data)} bytes, expected {block_size}')
    return data


def encode_blocks(data: bytes, block_size: int) -> list[bytes]:
    co = _zstd().ZstdCompressor(level=ZSTD_LEVEL)
    out = []
    for pos in range(0, len(data), block_size):
        block = data[pos:pos + block_size]
        block += b'\0' * (block_size - len(block))
        packed = co.compress(block)
        out.append(packed if len(packed) < block_size else block)
    return out


def encode_entry(e: Entry, data: bytes) -> Payload:
    if e.chunked:
        return encode_blocks(data, e.block_size)
    return encode(e.method, data)


def read_parts(f, e: Entry) -> list[bytes]:
    spans = e.chunks if e.chunked else ((e.offset, e.csize),)
    out = []
    for off, cs in spans:
        f.seek(off)
        raw = f.read(cs)
        if len(raw) != cs:
            raise PakError(f'data at {off:#x}: runs past the end of the file')
        out.append(raw)
    return out


def decode_parts(e: Entry, parts: list[bytes]) -> bytes:
    if not e.chunked:
        return decode(e.method, parts[0], e.size)
    data = b''.join(decode_block(p, e.block_size) for p in parts)
    return data[:e.size]


def read_entry(f, e: Entry) -> bytes:
    return decode_parts(e, read_parts(f, e))


def read_head(f, e: Entry, n: int) -> bytes:
    if e.chunked:
        out = b''
        for off, cs in e.chunks:
            if len(out) >= n:
                break
            f.seek(off)
            out += decode_block(f.read(cs), e.block_size)
        return out[:min(n, e.size)]
    if e.method == METHOD_STORE:
        f.seek(e.offset)
        return f.read(min(n, e.csize))
    take = min(e.csize, max(1024, n * 2))
    while True:
        f.seek(e.offset)
        raw = f.read(take)
        try:
            if e.method == METHOD_ZSTD:
                zstandard = _zstd()
                try:
                    out = zstandard.ZstdDecompressor().decompressobj().decompress(raw)[:n]
                except zstandard.ZstdError:
                    out = b''
            else:
                out = zlib.decompressobj(-15).decompress(raw, n)
        except zlib.error:
            return b''
        if len(out) >= min(n, e.size) or take >= e.csize:
            return out
        take = min(e.csize, take * 4)


def find_root(path: str, exe: str = GAME_EXE) -> str | None:
    d = os.path.abspath(path)
    if not os.path.isdir(d):
        d = os.path.dirname(d)
    for _ in range(4):
        if os.path.isfile(os.path.join(d, exe)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def pak_order(path: str) -> tuple:
    name = os.path.basename(path).lower()
    in_dlc = os.path.basename(os.path.dirname(os.path.abspath(path))).lower() == 'dlc'
    m = re.match(r'(.*\.pak)\.patch_(\d+)\.pak$', name)
    if m:
        return (in_dlc, m.group(1), int(m.group(2)))
    return (in_dlc, name, -1)


def is_blank(path: str) -> bool:
    return os.path.getsize(path) == 0


def root_paks(root: str) -> list[str]:
    found = glob.glob(os.path.join(root, '*.pak')) + glob.glob(os.path.join(root, 'dlc', '*.pak'))
    return sorted((os.path.abspath(p) for p in found if not is_blank(p)), key=pak_order)


def find_paks(paths: Iterable[str]) -> list[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += root_paks(p)
        elif p.lower().endswith('.pak') and os.path.isfile(p) and not is_blank(p):
            out.append(p)
    return sorted(dict.fromkeys(os.path.abspath(p) for p in out), key=pak_order)


def workers_for(workers: int | None) -> int:
    return workers or max(1, (os.cpu_count() or 2) - 1)


def write(pak: Pak, source: str, out: str, changes: dict[Blob, tuple],
          worker: Callable[[tuple], tuple[Payload, int]] | None, progress: Progress | None = None,
          workers: int | None = None, remove: set[tuple[int, int]] | None = None) -> dict[tuple[int, int], int]:
    entries = [e for e in pak.entries if not remove or e.key not in remove]
    groups: dict[Blob, Entry] = {}
    plain: dict[Blob, Entry] = {}
    for e in entries:
        (groups if e.chunked else plain).setdefault(e.blob, e)
    units = [(b[0], 0, b) for b in plain]
    for b, e in groups.items():
        if b in changes:
            units.append((e.chunks[0][0] if e.chunks else pak.file_size, 1, b))
        else:
            units += [(off, 2, (b, j)) for j, (off, _) in enumerate(e.chunks)]
    units.sort()
    total = sum(b[1] for b in plain) + sum(e.csize for e in groups.values())
    placed: dict[Blob, tuple[int, int, int]] = {}
    crcs: dict[Blob, int] = {}
    new_blocks: dict[Blob, list[tuple[int, int] | None]] = {b: [None] * len(e.chunks) for b, e in groups.items()}
    new_sizes: dict[Blob, int] = {}
    done = 0
    window = max(8, workers_for(workers) * 4)
    it = iter([b for b in sorted(plain) if b in changes])
    pending: dict[Blob, object] = {}
    with open(source, 'rb') as f, open(out, 'wb') as o, \
            ProcessPoolExecutor(max_workers=workers_for(workers)) as ex:
        chunk_jobs = [b for b in groups if b in changes]
        results = ex.map(worker, [changes[b] for b in chunk_jobs]) if chunk_jobs else []
        for b, (blocks, usize) in zip(chunk_jobs, results):
            if not isinstance(blocks, list):
                raise PakError('chunked entry was not re-encoded as blocks')
            new_blocks[b] = blocks
            new_sizes[b] = usize
        n_blocks = sum(len(v) for v in new_blocks.values())
        if n_blocks and not pak.flags & FLAG_CHUNKS:
            raise PakError(f'{os.path.basename(source)}: chunked entries in a pak without a chunk table')
        data_start = (PAK_HEADER.size + len(entries) * PAK_ENTRY.size + len(pak.extra) + len(pak.key)
                      + (CHUNK_HEAD.size + n_blocks * 8 if pak.flags & FLAG_CHUNKS else 0))

        def fill() -> None:
            while len(pending) < window:
                b = next(it, None)
                if b is None:
                    return
                pending[b] = ex.submit(worker, changes[b])

        def copy(off: int, size: int, crc: int) -> int:
            f.seek(off)
            left = size
            while left:
                chunk = f.read(min(left, COPY_CHUNK))
                if not chunk:
                    raise PakError(f'{os.path.basename(source)}: unexpected end of file')
                crc = zlib.crc32(chunk, crc)
                o.write(chunk)
                left -= len(chunk)
            return crc

        fill()
        o.write(b'\0' * data_start)
        chunk_crc: dict[Blob, int] = {}
        for _, kind, ref in units:
            pos = o.tell()
            if kind == 0:
                b = ref
                if b in changes:
                    data, usize = pending.pop(b).result()
                    fill()
                    if isinstance(data, list):
                        raise PakError('plain entry was re-encoded as blocks')
                    o.write(data)
                    placed[b] = (pos, len(data), usize)
                    crcs[b] = zlib.crc32(data)
                else:
                    crcs[b] = copy(b[0], b[1], 0)
                    placed[b] = (pos, b[1], plain[b].size)
                done += b[1]
            elif kind == 1:
                b = ref
                crc = 0
                spans = []
                for block in new_blocks[b]:
                    spans.append((o.tell(), len(block)))
                    o.write(block)
                    crc = zlib.crc32(block, crc)
                new_blocks[b] = spans
                crcs[b] = crc
                done += groups[b].csize
            else:
                b, j = ref
                off, cs = groups[b].chunks[j]
                chunk_crc[b] = copy(off, cs, chunk_crc.get(b, 0))
                new_blocks[b][j] = (pos, cs)
                if j == len(groups[b].chunks) - 1:
                    crcs[b] = chunk_crc[b]
                done += cs
            if progress:
                progress(done, total)
        for b, e in groups.items():
            if not e.chunks and b not in changes:
                crcs[b] = 0
        table: list[int] = []
        starts: dict[Blob, int] = {}
        for b, e in sorted(groups.items(), key=lambda kv: kv[1].offset):
            starts[b] = len(table)
            table += [(cs << BLOCK_SIZE_SHIFT) | off for off, cs in new_blocks[b]]
        rows = []
        for e in entries:
            if e.chunked:
                cs = sum(c for _, c in new_blocks[e.blob])
                rows.append(PAK_ENTRY.pack(e.lo, e.hi, starts[e.blob], cs, new_sizes.get(e.blob, e.size),
                                           e.attr, e.checksum))
            else:
                pos, cs, size = placed[e.blob]
                rows.append(PAK_ENTRY.pack(e.lo, e.hi, pos, cs, size, e.attr, e.checksum))
        raw = b''.join(rows)
        if pak.flags & FLAG_ENCRYPTED:
            raw = xor_stream(raw, table_cipher(pak.key, pak.modulus))
        o.seek(0)
        o.write(PAK_HEADER.pack(PAK_MAGIC, pak.major, pak.minor, pak.flags, len(entries), pak.tag))
        o.write(raw + pak.extra + pak.key)
        if pak.flags & FLAG_CHUNKS:
            o.write(CHUNK_HEAD.pack(pak.block_size, len(table)))
            o.write(struct.pack(f'<{len(table)}Q', *table))
    st = os.stat(source)
    os.utime(out, (st.st_atime, st.st_mtime))
    return {e.key: crcs[e.blob] for e in entries}


Check = Callable[[bytes], 'str | None']


def _check_job(job: tuple[str, list[tuple[Entry, int | None, bool]], Check | None]) -> list[str]:
    path, items, check = job
    errs = []
    with open(path, 'rb') as f:
        for e, want, deep in items:
            where = f'data at {e.blob[0]:#x}'
            try:
                parts = read_parts(f, e)
            except PakError as ex:
                errs.append(str(ex))
                continue
            if want is not None:
                crc = 0
                for p in parts:
                    crc = zlib.crc32(p, crc)
                if crc != want:
                    errs.append(f'{where}: CRC differs from what was written')
                    continue
            if not deep:
                continue
            try:
                data = decode_parts(e, parts)
            except (PakError, zlib.error) as ex:
                errs.append(f'{where}: {ex}')
                continue
            msg = check(data) if check else None
            if msg:
                errs.append(f'{where}: {msg}')
    return errs


def verify(path: str, crcs: dict | None = None, deep: bool = True, deep_keys: set | None = None,
           check: Check | None = None, progress: Progress | None = None,
           workers: int | None = None) -> list[str]:
    try:
        pak = Pak.open(path)
    except (PakError, OSError) as e:
        return [str(e)]
    errs = pak.check_layout()
    if errs:
        return errs
    if crcs is not None and {e.key for e in pak.entries} != set(crcs):
        return ['entry set differs from the source']
    seen: dict[Blob, list] = {}
    for e in pak.entries:
        d = deep or (deep_keys is not None and e.key in deep_keys)
        item = seen.setdefault(e.blob, [e, crcs.get(e.key) if crcs else None, d])
        item[2] = item[2] or d
    items = sorted((tuple(v) for v in seen.values() if v[1] is not None or v[2]), key=lambda t: t[0].blob)
    jobs = [(path, items[k:k + 256], check) for k in range(0, len(items), 256)]
    with ProcessPoolExecutor(max_workers=workers_for(workers)) as ex:
        for n, found in enumerate(ex.map(_check_job, jobs), 1):
            errs += found
            if progress:
                progress(n, len(jobs))
            if len(errs) > 20:
                break
    return errs