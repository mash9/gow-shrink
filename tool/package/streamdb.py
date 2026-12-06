from __future__ import annotations

import os
import struct
import zlib
from dataclasses import dataclass
from typing import Callable

from ..mipdrop.b3hash import blake3_256

MAGIC = bytes.fromhex('51a5c2292ef3c761')
HEAD = 0x88
COUNT_AT = 0x18
SHIFT_AT = 0x14
HASHED = 0x68
HASH_AT = 0x68
INDEX_HASH_AT = 0x28
INDEX_TAIL = 4
RECORD = 20
SHIFT = 4
ALIGN = 1 << SHIFT
COPY = 8 << 20

Progress = Callable[[int, int], None]


class StreamDbError(Exception):
    pass


def align(n: int) -> int:
    return (n + ALIGN - 1) & ~(ALIGN - 1)


@dataclass
class StreamDb:
    path: str
    head: bytes
    ids: list[int]
    offsets: list[int]
    sizes: list[int]
    kinds: list[int]
    size: int

    @property
    def count(self) -> int:
        return len(self.ids)

    @property
    def index_end(self) -> int:
        return HEAD + self.count * RECORD + INDEX_TAIL


def read(path: str) -> StreamDb:
    name = os.path.basename(path)
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        head = f.read(HEAD)
        if len(head) < HEAD or head[:8] != MAGIC:
            raise StreamDbError(f'{name}: not a .streamdb file')
        if struct.unpack_from('<I', head, SHIFT_AT)[0] != SHIFT:
            raise StreamDbError(f'{name}: offset shift {struct.unpack_from("<I", head, SHIFT_AT)[0]} '
                                f'(expected {SHIFT})')
        n = struct.unpack_from('<I', head, COUNT_AT)[0]
        if HEAD + n * RECORD > size:
            raise StreamDbError(f'{name}: index runs past the end of the file')
        ids = list(struct.unpack(f'<{n}Q', f.read(8 * n)))
        recs = struct.unpack(f'<{3 * n}I', f.read(12 * n))
    return StreamDb(path, head, ids, [o << SHIFT for o in recs[0::3]], list(recs[1::3]), list(recs[2::3]), size)


def head_hash(head: bytes) -> bytes:
    return blake3_256(head[:HASHED])


def index_hash(db: StreamDb) -> bytes:
    with open(db.path, 'rb') as f:
        f.seek(HEAD)
        return blake3_256(f.read(db.index_end - HEAD))


def check(db: StreamDb) -> list[str]:
    name = os.path.basename(db.path)
    errs = []
    if head_hash(db.head) != db.head[HASH_AT:HASH_AT + 32]:
        errs.append(f'{name}: header hash does not match')
    if index_hash(db) != db.head[INDEX_HASH_AT:INDEX_HASH_AT + 32]:
        errs.append(f'{name}: index hash does not match')
    if any(a >= b for a, b in zip(db.ids, db.ids[1:])):
        errs.append(f'{name}: chunk ids are not in ascending order')
    end = db.index_end - INDEX_TAIL
    for i in sorted(range(db.count), key=db.offsets.__getitem__):
        o, s = db.offsets[i], db.sizes[i]
        if o < end:
            errs.append(f'{name}: chunk {db.ids[i]:016x} overlaps the index or another chunk')
            break
        end = o + s
    if end > db.size:
        errs.append(f'{name}: chunks run past the end of the file')
    return errs


def _runs(db: StreamDb, keep: list[int]) -> list[list[int]]:
    runs: list[list[int]] = []
    prev = None
    for i in sorted(keep, key=db.offsets.__getitem__):
        if prev is not None and db.offsets[i] == align(db.offsets[prev] + db.sizes[prev]) and runs:
            runs[-1].append(i)
        else:
            runs.append([i])
        prev = i
    return runs


def new_size(db: StreamDb, drop: set[int]) -> int:
    keep = [i for i in range(db.count) if db.ids[i] not in drop]
    pos = align(HEAD + len(keep) * RECORD + INDEX_TAIL)
    end = pos
    for i in sorted(keep, key=db.offsets.__getitem__):
        end = pos + db.sizes[i]
        pos = align(end)
    return end


@dataclass
class Written:
    path: str
    size: int
    count: int
    runs: list[tuple[int, int, int]]


def _copy(f, g, n: int, crc: int, done: list[int], total: int, progress: Progress | None) -> int:
    while n:
        b = f.read(min(n, COPY))
        if not b:
            raise StreamDbError(f'{os.path.basename(f.name)}: chunk data cut short')
        g.write(b)
        crc = zlib.crc32(b, crc)
        n -= len(b)
        done[0] += len(b)
        if progress:
            progress(done[0], total)
    return crc


def write(db: StreamDb, out: str, drop: set[int], progress: Progress | None = None) -> Written:
    keep = [i for i in range(db.count) if db.ids[i] not in drop]
    start = align(HEAD + len(keep) * RECORD + INDEX_TAIL)
    runs = _runs(db, keep)
    offsets = {}
    pos = start
    spans = []
    for run in runs:
        first = db.offsets[run[0]]
        for i in run:
            offsets[i] = pos + db.offsets[i] - first
        length = db.offsets[run[-1]] + db.sizes[run[-1]] - first
        spans.append((first, pos, length))
        pos = align(pos + length)
    end = spans[-1][1] + spans[-1][2] if spans else start
    index = struct.pack(f'<{len(keep)}Q', *(db.ids[i] for i in keep))
    index += b''.join(struct.pack('<III', offsets[i] >> SHIFT, db.sizes[i], db.kinds[i]) for i in keep)
    index += bytes(INDEX_TAIL)
    head = bytearray(db.head)
    struct.pack_into('<I', head, COUNT_AT, len(keep))
    head[INDEX_HASH_AT:INDEX_HASH_AT + 32] = blake3_256(index)
    head[HASH_AT:HASH_AT + 32] = head_hash(head)
    total = sum(s[2] for s in spans)
    done = [0]
    crcs = []
    with open(db.path, 'rb') as f, open(out, 'wb') as g:
        g.write(head)
        g.write(index)
        for src, dst, length in spans:
            g.write(b'\0' * (dst - g.tell()))
            f.seek(src)
            crcs.append((dst, length, _copy(f, g, length, 0, done, total, progress)))
        g.truncate(end)
    return Written(out, end, len(keep), crcs)


def verify(w: Written, db: StreamDb, drop: set[int]) -> list[str]:
    name = os.path.basename(w.path)
    try:
        out = read(w.path)
    except (StreamDbError, OSError) as e:
        return [str(e)]
    errs = check(out)
    keep = [i for i in range(db.count) if db.ids[i] not in drop]
    if out.ids != [db.ids[i] for i in keep]:
        errs.append(f'{name}: chunk ids differ from the source minus the removed ones')
    elif out.sizes != [db.sizes[i] for i in keep] or out.kinds != [db.kinds[i] for i in keep]:
        errs.append(f'{name}: chunk sizes or kinds differ from the source')
    if out.size != w.size:
        errs.append(f'{name}: file size {out.size} (expected {w.size})')
    if errs:
        return errs
    with open(w.path, 'rb') as g:
        for dst, length, crc in w.runs:
            g.seek(dst)
            c = 0
            n = length
            while n:
                b = g.read(min(n, COPY))
                if not b:
                    break
                c = zlib.crc32(b, c)
                n -= len(b)
            if n or c != crc:
                return [f'{name}: chunk data at {dst:#x} does not match the source']
    return []
