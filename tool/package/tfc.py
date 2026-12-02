from __future__ import annotations

import bisect
import os
import zlib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from typing import Callable

from .upk import PackageError, chunk_bytes, lzo_compress, lzo_decompress, read_chunk

EXT = '.tfc'
COPY = 8 << 20
BATCH = 32 << 20

Progress = Callable[[int, int], None]


def tfc_path(folder: str, name: str) -> str:
    return os.path.join(folder, name + EXT)


def check_refs(path: str, refs: dict[int, int]) -> list[str]:
    errs = []
    size = os.path.getsize(path)
    end = 0
    name = os.path.basename(path)
    with open(path, 'rb') as f:
        for off in sorted(refs):
            n = refs[off]
            if off < end:
                errs.append(f'{name}: chunk at {off:#x} overlaps the one before it')
            elif off + n > size:
                errs.append(f'{name}: chunk at {off:#x} ends past the end of the file')
            else:
                try:
                    read_chunk(f, off, n)
                except PackageError as e:
                    errs.append(f'{name}: {e}')
            end = max(end, off + n)
            if len(errs) >= 20:
                break
    return errs


@dataclass
class Layout:
    path: str
    file_size: int
    removed: list[tuple[int, int]]

    def __post_init__(self) -> None:
        self.removed.sort()
        before = [0]
        for _, n in self.removed:
            before.append(before[-1] + n)
        self._table = ([o for o, _ in self.removed], [n for _, n in self.removed], before)

    @property
    def removed_bytes(self) -> int:
        return self._table[2][-1]

    @property
    def new_size(self) -> int:
        return self.file_size - self.removed_bytes

    def new_offset(self, off: int) -> int:
        try:
            return new_offset(self._table, off)
        except PackageError as e:
            raise PackageError(f'{os.path.basename(self.path)}: {e}') from None

    def table(self) -> tuple[list[int], list[int], list[int]]:
        return self._table

    def kept(self) -> list[tuple[int, int]]:
        out = []
        pos = 0
        for o, n in self.removed:
            if o > pos:
                out.append((pos, o))
            pos = o + n
        if pos < self.file_size:
            out.append((pos, self.file_size))
        return out


def new_offset(table: tuple[list[int], list[int], list[int]], off: int) -> int:
    starts, sizes, before = table
    i = bisect.bisect_right(starts, off)
    if i and off < starts[i - 1] + sizes[i - 1]:
        raise PackageError(f'offset {off:#x} lies in a removed chunk')
    return off - before[i]


def write(layout: Layout, source: str, out: str, progress: Progress | None = None) -> int:
    crc = 0
    done = 0
    total = layout.new_size
    with open(source, 'rb') as f, open(out, 'wb') as g:
        for lo, hi in layout.kept():
            f.seek(lo)
            left = hi - lo
            while left:
                b = f.read(min(COPY, left))
                if not b:
                    raise PackageError(f'{os.path.basename(source)} is shorter than expected')
                g.write(b)
                crc = zlib.crc32(b, crc)
                left -= len(b)
                done += len(b)
                if progress:
                    progress(done, total)
    return crc


def verify(path: str, layout: Layout, crc: int, refs: dict[int, int], progress: Progress | None = None) -> list[str]:
    name = os.path.basename(path)
    size = os.path.getsize(path)
    if size != layout.new_size:
        return [f'{name}: {size} bytes, expected {layout.new_size}']
    got = 0
    done = 0
    with open(path, 'rb') as f:
        while True:
            b = f.read(COPY)
            if not b:
                break
            got = zlib.crc32(b, got)
            done += len(b)
            if progress:
                progress(done, size)
    if got != crc:
        return [f'{name}: contents differ from what was written']
    gone = {o for o, _ in layout.removed}
    return check_refs(path, {layout.new_offset(o): n for o, n in refs.items() if o not in gone})


def _repack_batch(job: tuple[str, list[tuple[int, int]], int]) -> list[bytes | None]:
    path, chunks, level = job
    out = []
    with open(path, 'rb') as f:
        for off, size in chunks:
            block_size, blocks = read_chunk(f, off, size)
            parts = []
            changed = False
            for b in blocks:
                f.seek(b.pos)
                raw = f.read(b.csize)
                plain = lzo_decompress(raw, b.usize)
                new = lzo_compress(plain, level)
                if len(new) < len(raw):
                    if lzo_decompress(new, b.usize) != plain:
                        raise PackageError(f'{os.path.basename(path)}: chunk at {off:#x} does not round-trip')
                    raw = new
                    changed = True
                parts.append((raw, b.usize))
            out.append(chunk_bytes(block_size, parts) if changed else None)
    return out


def _pieces(refs: dict[int, int], size: int) -> list[tuple[int, int, bool]]:
    out = []
    end = 0
    for off in sorted(refs):
        if off < end:
            raise PackageError(f'chunk at {off:#x} overlaps the one before it')
        if off > end:
            out.append((end, off - end, False))
        out.append((off, refs[off], True))
        end = off + refs[off]
    if end < size:
        out.append((end, size - end, False))
    return out


@dataclass
class Repacked:
    map: dict[int, tuple[int, int]]
    crc: int
    size: int


def repack(source: str, out: str, refs: dict[int, int], level: int, workers: int | None = None,
           progress: Progress | None = None) -> Repacked:
    pieces = _pieces(refs, os.path.getsize(source))
    batches: list[list[tuple[int, int]]] = []
    cur: list[tuple[int, int]] = []
    held = 0
    for off, n, chunk in pieces:
        if chunk:
            cur.append((off, n))
            held += n
            if held >= BATCH:
                batches.append(cur)
                cur, held = [], 0
    if cur:
        batches.append(cur)
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    mapping: dict[int, tuple[int, int]] = {}
    crc = 0
    pos = 0
    total = sum(n for _, n, _ in pieces)
    done = 0
    with ProcessPoolExecutor(max_workers=workers) as ex, open(source, 'rb') as f, open(out, 'wb') as g:
        futs = [ex.submit(_repack_batch, (source, b, level)) for b in batches[:workers * 2]]
        nxt = len(futs)
        results: list[bytes | None] = []
        for off, n, chunk in pieces:
            if chunk:
                if not results:
                    results = futs.pop(0).result()
                    if nxt < len(batches):
                        futs.append(ex.submit(_repack_batch, (source, batches[nxt], level)))
                        nxt += 1
                data = results.pop(0)
                if data is None:
                    f.seek(off)
                    data = f.read(n)
                mapping[off] = (pos, len(data))
                g.write(data)
                crc = zlib.crc32(data, crc)
                pos += len(data)
            else:
                f.seek(off)
                left = n
                while left:
                    b = f.read(min(COPY, left))
                    g.write(b)
                    crc = zlib.crc32(b, crc)
                    pos += len(b)
                    left -= len(b)
            done += n
            if progress:
                progress(done, total)
    return Repacked(mapping, crc, pos)


def verify_repacked(path: str, r: Repacked, progress: Progress | None = None) -> list[str]:
    name = os.path.basename(path)
    size = os.path.getsize(path)
    if size != r.size:
        return [f'{name}: {size} bytes, expected {r.size}']
    got = 0
    done = 0
    with open(path, 'rb') as f:
        while True:
            b = f.read(COPY)
            if not b:
                break
            got = zlib.crc32(b, got)
            done += len(b)
            if progress:
                progress(done, size)
    if got != r.crc:
        return [f'{name}: contents differ from what was written']
    return check_refs(path, dict(r.map.values()))
