from __future__ import annotations

import glob
import hashlib
import os
import struct
from dataclasses import dataclass, field

TAG = 0x9E2A83C1
TAG_BYTES = struct.pack('<I', TAG)
COMPRESS_NONE = 0
COMPRESS_ZLIB = 1
COMPRESS_LZO = 2
LEVEL_FAST = 1
LEVEL_BEST = 9
EXTS = ('.upk', '.u', '.umap')


class PackageError(Exception):
    pass


def _lzo():
    try:
        import lzo
    except ImportError:
        raise PackageError('the python-lzo package is needed for Unreal Engine 3 packages: '
                           'pip install python-lzo') from None
    return lzo


def lzo_decompress(raw: bytes, usize: int) -> bytes:
    try:
        out = _lzo().decompress(raw, False, usize)
    except Exception as e:
        raise PackageError(f'LZO block does not decompress: {e}') from None
    if len(out) != usize:
        raise PackageError(f'LZO block decompresses to {len(out)} bytes, expected {usize}')
    return out


def lzo_compress(plain: bytes, level: int) -> bytes:
    return _lzo().compress(plain, level, False)


@dataclass
class Block:
    csize: int
    usize: int
    pos: int


@dataclass
class Chunk:
    uoff: int
    usize: int
    coff: int
    csize: int
    block_size: int = 0
    blocks: list[Block] = field(default_factory=list)


def read_chunk(f, coff: int, csize: int | None = None) -> tuple[int, list[Block]]:
    f.seek(coff)
    head = f.read(16)
    if len(head) != 16:
        raise PackageError(f'compressed chunk at {coff:#x} is cut short')
    tag, block_size, csum, usum = struct.unpack('<Iiii', head)
    if tag != TAG or block_size <= 0 or csum < 0 or usum < 0:
        raise PackageError(f'no compressed chunk at {coff:#x}')
    n = (usum + block_size - 1) // block_size
    table = f.read(8 * n)
    if len(table) != 8 * n:
        raise PackageError(f'compressed chunk at {coff:#x} is cut short')
    pos = coff + 16 + 8 * n
    blocks = []
    for i in range(n):
        c, u = struct.unpack_from('<ii', table, 8 * i)
        if c < 0 or u <= 0 or u > block_size:
            raise PackageError(f'compressed chunk at {coff:#x}: bad block {i}')
        blocks.append(Block(c, u, pos))
        pos += c
    if sum(b.usize for b in blocks) != usum or sum(b.csize for b in blocks) != csum:
        raise PackageError(f'compressed chunk at {coff:#x}: block sizes do not add up')
    if csize is not None and pos - coff != csize:
        raise PackageError(f'compressed chunk at {coff:#x} is {pos - coff} bytes, expected {csize}')
    return block_size, blocks


def chunk_bytes(block_size: int, parts: list[tuple[bytes, int]]) -> bytes:
    head = struct.pack('<Iiii', TAG, block_size, sum(len(c) for c, _ in parts), sum(u for _, u in parts))
    table = b''.join(struct.pack('<ii', len(c), u) for c, u in parts)
    return head + table + b''.join(c for c, _ in parts)


def decompress_chunk(f, coff: int, csize: int | None = None) -> bytes:
    _, blocks = read_chunk(f, coff, csize)
    out = []
    for b in blocks:
        f.seek(b.pos)
        out.append(lzo_decompress(f.read(b.csize), b.usize))
    return b''.join(out)


def compress_chunk(plain: bytes, block_size: int, level: int) -> bytes:
    parts = []
    for i in range(0, len(plain), block_size):
        u = plain[i:i + block_size]
        parts.append((lzo_compress(u, level), len(u)))
    return chunk_bytes(block_size, parts)


def _fstring(b: bytes, o: int) -> tuple[str, int]:
    n, = struct.unpack_from('<i', b, o)
    o += 4
    if n < 0:
        return b[o:o - 2 * n].decode('utf-16le').rstrip('\0'), o - 2 * n
    return b[o:o + n].decode('latin-1').rstrip('\0'), o + n


@dataclass
class Package:
    path: str
    file_size: int
    version: int
    licensee: int
    header_size: int
    flags: int
    name_count: int
    name_offset: int
    export_count: int
    export_offset: int
    import_count: int
    import_offset: int
    depends_offset: int
    compression: int
    chunk_table: int
    chunks: list[Chunk]
    data_start: int

    @classmethod
    def open(cls, path: str) -> Package:
        size = os.path.getsize(path)
        with open(path, 'rb') as f:
            head = f.read(min(size, 1 << 16))
            try:
                return cls._parse(path, size, head, f)
            except struct.error:
                raise PackageError(f'{os.path.basename(path)}: package summary is cut short') from None

    @classmethod
    def _parse(cls, path: str, size: int, b: bytes, f) -> Package:
        tag, version, licensee, header_size = struct.unpack_from('<IHHi', b, 0)
        if tag != TAG:
            raise PackageError(f'{os.path.basename(path)}: not an Unreal Engine 3 package')
        if version < 584:
            raise PackageError(f'{os.path.basename(path)}: package version {version} is not supported')
        _, o = _fstring(b, 12)
        flags, nc, no, ec, eo, ic, io, do = struct.unpack_from('<I7i', b, o)
        o += 32
        if version >= 623:
            o += 12
        o += 4 + 16
        gens, = struct.unpack_from('<i', b, o)
        o += 4 + 12 * gens + 8
        compression, count = struct.unpack_from('<Ii', b, o)
        chunk_table = o + 4
        o += 8
        if count < 0 or o + 16 * count > len(b):
            raise PackageError(f'{os.path.basename(path)}: bad compressed chunk table')
        chunks = [Chunk(*struct.unpack_from('<4i', b, o + 16 * i)) for i in range(count)]
        if count and compression != COMPRESS_LZO:
            raise PackageError(f'{os.path.basename(path)}: compression {compression} is not supported')
        pkg = cls(path, size, version, licensee, header_size, flags, nc, no, ec, eo, ic, io, do,
                  compression, chunk_table, chunks, chunks[0].coff if chunks else size)
        pkg._check_chunks(f)
        return pkg

    def _check_chunks(self, f) -> None:
        name = os.path.basename(self.path)
        upos, cpos = (self.chunks[0].uoff, self.data_start) if self.chunks else (0, 0)
        for c in self.chunks:
            if c.uoff != upos or c.coff != cpos:
                raise PackageError(f'{name}: compressed chunks are not contiguous')
            c.block_size, c.blocks = read_chunk(f, c.coff, c.csize)
            if sum(b.usize for b in c.blocks) != c.usize:
                raise PackageError(f'{name}: chunk at {c.coff:#x} holds a different size than the table says')
            upos += c.usize
            cpos += c.csize
        if self.chunks and cpos != self.file_size:
            raise PackageError(f'{name}: {self.file_size - cpos} bytes after the last compressed chunk')

    @property
    def compressed(self) -> bool:
        return bool(self.chunks)

    @property
    def plain_size(self) -> int:
        if not self.chunks:
            return self.file_size
        return self.chunks[-1].uoff + self.chunks[-1].usize

    def read_plain(self, source: str | None = None) -> bytearray:
        with open(source or self.path, 'rb') as f:
            if not self.chunks:
                return bytearray(f.read())
            out = bytearray(self.plain_size)
            out[:self.chunks[0].uoff] = f.read(self.chunks[0].uoff)
            for c in self.chunks:
                q = c.uoff
                for b in c.blocks:
                    f.seek(b.pos)
                    out[q:q + b.usize] = lzo_decompress(f.read(b.csize), b.usize)
                    q += b.usize
            return out


@dataclass
class Export:
    index: int
    cls: int
    outer: int
    name: str
    serial_size: int
    serial_offset: int
    entry: int


@dataclass
class Tables:
    names: list[str]
    imports: list[tuple[str, str, int, str]]
    exports: list[Export]

    def name_at(self, plain, o: int) -> str:
        i, n = struct.unpack_from('<ii', plain, o)
        if not 0 <= i < len(self.names):
            raise PackageError(f'name index {i} out of range at {o:#x}')
        return self.names[i] + (f'_{n - 1}' if n else '')

    def object_name(self, ref: int) -> str:
        if ref < 0:
            return self.imports[-ref - 1][3]
        if ref > 0:
            return self.exports[ref - 1].name
        return 'None'


EXPORT_SIZE_AT = 32


def read_tables(pkg: Package, plain, export_extra: int = 0) -> Tables:
    try:
        o = pkg.name_offset
        names = []
        for _ in range(pkg.name_count):
            n, = struct.unpack_from('<i', plain, o)
            o += 4
            if n < 0:
                names.append(bytes(plain[o:o - 2 * n]).decode('utf-16le').rstrip('\0'))
                o -= 2 * n
            else:
                names.append(bytes(plain[o:o + n]).decode('latin-1').rstrip('\0'))
                o += n
            o += 8
        t = Tables(names, [], [])
        for i in range(pkg.import_count):
            p = pkg.import_offset + 28 * i
            t.imports.append((t.name_at(plain, p), t.name_at(plain, p + 8),
                              struct.unpack_from('<i', plain, p + 16)[0], t.name_at(plain, p + 20)))
        o = pkg.export_offset
        at = EXPORT_SIZE_AT + export_extra
        for i in range(pkg.export_count):
            cls, _, outer = struct.unpack_from('<3i', plain, o)
            size, offset = struct.unpack_from('<ii', plain, o + at)
            nets, = struct.unpack_from('<i', plain, o + at + 12)
            t.exports.append(Export(i, cls, outer, t.name_at(plain, o + 12), size, offset, o))
            o += at + 16 + 4 * nets + 20
    except struct.error:
        raise PackageError(f'{os.path.basename(pkg.path)}: name, import or export table is cut short') from None
    if o != pkg.depends_offset:
        raise PackageError(f'{os.path.basename(pkg.path)}: export table ends at {o:#x}, '
                           f'expected {pkg.depends_offset:#x}')
    return t


def export_serial_at(export_extra: int) -> int:
    return EXPORT_SIZE_AT + export_extra


def find_packages(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += [q for q in glob.glob(os.path.join(p, '*')) if q.lower().endswith(EXTS)]
        elif p.lower().endswith(EXTS) and os.path.isfile(p):
            out.append(p)
    return sorted(dict.fromkeys(os.path.abspath(p) for p in out))


def _dirty_blocks(chunk: Chunk, dirty: list[tuple[int, int]]) -> list[bool]:
    out = []
    q = chunk.uoff
    for b in chunk.blocks:
        lo, hi = q, q + b.usize
        out.append(any(s < hi and e > lo for s, e in dirty))
        q = hi
    return out


@dataclass
class WriteResult:
    plain_sha1: str
    blocks: int
    recompressed: int


def write(pkg: Package, source: str, out: str, plain, dirty: list[tuple[int, int]],
          level: int = LEVEL_BEST, recompress_all: bool = False) -> WriteResult:
    if len(plain) != pkg.plain_size:
        raise PackageError(f'{os.path.basename(pkg.path)}: new contents are {len(plain)} bytes, '
                           f'expected {pkg.plain_size}')
    sha = plain_sha1(pkg, plain)
    if not pkg.compressed:
        with open(out, 'wb') as g:
            g.write(plain)
        return WriteResult(sha, 0, 0)
    blocks = recompressed = 0
    with open(source, 'rb') as f, open(out, 'wb') as g:
        head = bytearray(f.read(pkg.data_start))
        if bytes(head[:pkg.chunks[0].uoff]) != bytes(plain[:pkg.chunks[0].uoff]):
            raise PackageError(f'{os.path.basename(pkg.path)}: the package summary may not change')
        g.write(head)
        cpos = pkg.data_start
        for i, c in enumerate(pkg.chunks):
            parts = []
            q = c.uoff
            for b, d in zip(c.blocks, _dirty_blocks(c, dirty)):
                u = bytes(plain[q:q + b.usize])
                f.seek(b.pos)
                raw = f.read(b.csize)
                if d or recompress_all:
                    new = lzo_compress(u, level)
                    if d or len(new) < len(raw):
                        raw = new
                        recompressed += 1
                parts.append((raw, b.usize))
                blocks += 1
                q += b.usize
            data = chunk_bytes(c.block_size, parts)
            g.write(data)
            struct.pack_into('<ii', head, pkg.chunk_table + 4 + 16 * i + 8, cpos, len(data))
            cpos += len(data)
        g.seek(0)
        g.write(head)
    return WriteResult(sha, blocks, recompressed)


def plain_sha1(pkg: Package, plain) -> str:
    start = pkg.chunks[0].uoff if pkg.chunks else 0
    return hashlib.sha1(memoryview(plain)[start:]).hexdigest()


def verify(path: str, expect_sha1: str | None = None, plain_size: int | None = None) -> list[str]:
    try:
        pkg = Package.open(path)
        plain = pkg.read_plain()
    except (PackageError, OSError) as e:
        return [str(e)]
    errs = []
    if plain_size is not None and len(plain) != plain_size:
        errs.append(f'{os.path.basename(path)}: decompresses to {len(plain)} bytes, expected {plain_size}')
    if expect_sha1 is not None and plain_sha1(pkg, plain) != expect_sha1:
        errs.append(f'{os.path.basename(path)}: contents differ from what was written')
    return errs
