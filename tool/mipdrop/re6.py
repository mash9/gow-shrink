from __future__ import annotations

import collections
import os
import struct
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from ..package import mtarc
from ..texpack import DropPolicy

Progress = Callable[[int, int], None]

ARC_DIRS = (('nativePC', 'arc'), ('nativePC_dlc', 'arc'))
TEXTURE = 0x241F5DEB
MAGIC = b'TEX\0'
VERSION = 0x9A
TYPE_2D = 2
TYPE_VOLUME = 3
TYPE_CUBE = 6
HEAD = 16
PEEK_IN = 4096
PEEK_OUT = 512
BLOCK = {0x13: 8, 0x14: 8, 0x19: 8,
         0x17: 16, 0x18: 16, 0x1F: 16, 0x23: 16, 0x25: 16, 0x2B: 16, 0x2F: 16}
PIXEL = {0x0E: 4, 0x27: 4, 0x28: 4}
SKIP_PREFIXES = ('data\\id\\', 'soft\\', 'system\\', 'etc\\')
NOMIP = 'nomip'


class FormatError(Exception):
    pass


@dataclass
class Tex:
    a: int
    b: int
    c: int
    width: int
    height: int
    mips: int
    kind: int
    fmt: int
    offsets: list[int]

    @property
    def max_dim(self) -> int:
        return max(self.width, self.height)

    @property
    def head_size(self) -> int:
        return HEAD + 4 * self.mips


def parse_head(d: bytes) -> Tex | str:
    if len(d) < HEAD or d[:4] != MAGIC:
        return 'not a TEX resource'
    a, b, c = struct.unpack_from('<III', d, 4)
    if a & 0xFFF != VERSION:
        return f'TEX version {a & 0xFFF:#x}'
    kind = a >> 28
    if kind == TYPE_CUBE:
        return 'cube maps'
    if kind == TYPE_VOLUME:
        return 'volume textures'
    if kind != TYPE_2D:
        return f'texture type {kind}'
    mips, width, height = b & 0x3F, (b >> 6) & 0x1FFF, (b >> 19) & 0x1FFF
    faces, fmt, depth = c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0x1FFF
    if faces != 1 or depth != 1:
        return 'texture arrays'
    if not mips or not width or not height:
        return 'empty textures'
    if len(d) < HEAD + 4 * mips:
        return 'header cut short'
    offsets = list(struct.unpack_from(f'<{mips}I', d, HEAD))
    return Tex(a, b, c, width, height, mips, kind, fmt, offsets)


def level_size(fmt: int, w: int, h: int) -> int:
    if fmt in BLOCK:
        return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * BLOCK[fmt]
    return w * h * PIXEL[fmt]


def level_sizes(t: Tex) -> list[int]:
    return [level_size(t.fmt, max(1, t.width >> k), max(1, t.height >> k)) for k in range(t.mips)]


def check(t: Tex, size: int) -> str | None:
    if t.fmt not in BLOCK and t.fmt not in PIXEL:
        return f'format {t.fmt:#04x}'
    if t.offsets[0] != t.head_size:
        return 'mip data does not follow the header'
    ends = t.offsets[1:] + [size]
    if [e - o for o, e in zip(t.offsets, ends)] != level_sizes(t):
        return 'mip sizes do not match the format'
    return None


def skip_reason(name: str) -> str | None:
    low = name.lower()
    if low.startswith(SKIP_PREFIXES):
        return 'UI textures (data\\id, soft, system, etc)'
    if NOMIP in low:
        return 'textures marked NOMIP'
    return None


@dataclass(frozen=True)
class _Level:
    max_dim: int


def drop_count(t: Tex, policy: DropPolicy) -> int:
    return policy.count([_Level(max(1, t.max_dim >> k)) for k in range(t.mips)][::-1])


def dropped(d: bytes, t: Tex, n: int) -> bytes:
    if not 0 < n < t.mips:
        raise FormatError(f'cannot remove {n} of {t.mips} mip levels')
    mips = t.mips - n
    w, h = max(1, t.width >> n), max(1, t.height >> n)
    head = HEAD + 4 * mips
    shift = t.offsets[n] - head
    out = bytearray(d[:4])
    out += struct.pack('<III', t.a, mips | (w << 6) | (h << 19), t.c)
    out += struct.pack(f'<{mips}I', *(o - shift for o in t.offsets[n:]))
    out += d[t.offsets[n]:]
    return bytes(out)


@dataclass
class Drop:
    index: int
    name: str
    width: int
    height: int
    n: int
    removed: int
    csize: int
    dsize: int


@dataclass
class ArcPlan:
    path: str
    source: str
    rel: str
    size: int
    drops: list[Drop] = field(default_factory=list)

    @property
    def estimate(self) -> int:
        return sum(d.csize * d.removed // max(1, d.dsize) for d in self.drops)


@dataclass
class Plan:
    root: str
    arcs: list[ArcPlan]
    sources: dict[str, str]
    skipped: collections.Counter = field(default_factory=collections.Counter)
    resolutions: collections.Counter = field(default_factory=collections.Counter)
    errors: list[str] = field(default_factory=list)

    def targets(self) -> list[ArcPlan]:
        return [a for a in self.arcs if a.drops or a.source != a.path]

    @property
    def textures(self) -> int:
        return sum(len(a.drops) for a in self.arcs)

    @property
    def estimate(self) -> int:
        return sum(a.estimate for a in self.arcs)


def arc_dirs(root: str) -> list[str]:
    return [d for d in (os.path.join(root, *p) for p in ARC_DIRS) if os.path.isdir(d)]


def find_root(path: str, exe: str) -> str | None:
    d = os.path.abspath(path)
    for _ in range(4):
        if os.path.isfile(os.path.join(d, exe)):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None


def _scan_arc(source: str, policy: DropPolicy) -> tuple[list[tuple], collections.Counter, list[str]]:
    drops = []
    skipped: collections.Counter = collections.Counter()
    try:
        arc = mtarc.read(source)
        with open(source, 'rb') as f:
            for e in arc.entries:
                if e.type_hash != TEXTURE:
                    continue
                why = skip_reason(e.name)
                if why:
                    skipped[why] += 1
                    continue
                f.seek(e.offset)
                head = mtarc.unpack_head(f.read(min(e.csize, PEEK_IN)), PEEK_OUT)
                t = parse_head(head)
                if isinstance(t, str):
                    skipped[t] += 1
                    continue
                why = check(t, e.dsize)
                if why:
                    skipped[why] += 1
                    continue
                if t.mips == 1:
                    skipped['single mip level'] += 1
                    continue
                n = drop_count(t, policy)
                if not n:
                    skipped['kept by the size limits'] += 1
                    continue
                drops.append((e.index, e.name, t.width, t.height, n, t.offsets[n] - t.head_size + 4 * n,
                              e.csize, e.dsize))
    except (mtarc.ArcError, zlib.error, OSError) as x:
        return [], skipped, [f'{os.path.basename(source)}: {x}']
    return drops, skipped, []


def plan(root: str, paths: list[str], sources: dict[str, str], policy: DropPolicy, workers: int | None = None,
         progress: Progress | None = None) -> Plan:
    pl = Plan(root, [], sources)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_scan_arc, sources.get(p, p), policy): p for p in paths}
        done = 0
        results = {}
        for fut in as_completed(futs):
            results[futs[fut]] = fut.result()
            done += 1
            if progress:
                progress(done, len(paths))
    for p in paths:
        drops, skipped, errs = results[p]
        pl.skipped.update(skipped)
        pl.errors += errs
        ap = ArcPlan(p, sources.get(p, p), os.path.relpath(p, root), os.path.getsize(sources.get(p, p)),
                     [Drop(*d) for d in drops])
        for d in ap.drops:
            pl.resolutions[(max(d.width, d.height), max(1, max(d.width, d.height) >> d.n))] += 1
        pl.arcs.append(ap)
    return pl


@dataclass
class Result:
    path: str
    size: int
    errors: list[str]


def _rewrite(path: str, source: str, out: str, drops: list[tuple[int, int]]) -> Result:
    try:
        arc = mtarc.read(source)
        new: dict[int, tuple[bytes, int]] = {}
        expect: dict[int, tuple[int, int, int, int]] = {}
        with open(source, 'rb') as f:
            for index, n in drops:
                e = arc.entries[index]
                d = mtarc.unpack(mtarc.read_raw(f, e), e)
                t = parse_head(d)
                if isinstance(t, str) or check(t, len(d)) or n >= t.mips:
                    return Result(path, 0, [f'{e.name}: changed since it was read'])
                nd = dropped(d, t, n)
                new[index] = (mtarc.pack(nd), len(nd))
                expect[index] = (max(1, t.width >> n), max(1, t.height >> n), t.mips - n,
                                 zlib.crc32(d[t.offsets[n]:]))
        w = mtarc.write(arc, source, out, new)
        errs = mtarc.verify(out, arc, w, set(new))
        if not errs:
            errs = _verify_textures(out, expect)
        return Result(path, w.size, errs)
    except (mtarc.ArcError, FormatError, OSError, zlib.error) as x:
        return Result(path, 0, [f'{os.path.basename(path)}: {type(x).__name__}: {x}'])


def _verify_textures(out: str, expect: dict[int, tuple[int, int, int, int]]) -> list[str]:
    errs = []
    arc = mtarc.read(out)
    with open(out, 'rb') as f:
        for index, (w, h, mips, crc) in expect.items():
            e = arc.entries[index]
            d = mtarc.unpack(mtarc.read_raw(f, e), e)
            t = parse_head(d)
            if isinstance(t, str):
                errs.append(f'{e.name}: {t}')
                continue
            why = check(t, len(d))
            if why or (t.width, t.height, t.mips) != (w, h, mips) or zlib.crc32(d[t.head_size:]) != crc:
                errs.append(f'{e.name}: texture in the output does not match ({why or "header or data differ"})')
    return errs


def write(pl: Plan, outs: dict[str, str], workers: int | None = None,
          progress: Progress | None = None) -> list[Result]:
    work = pl.targets()
    total = sum(a.size for a in work)
    done = 0
    results = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_rewrite, a.path, a.source, outs[a.path], [(d.index, d.n) for d in a.drops]): a
                for a in work}
        for fut in as_completed(futs):
            r = fut.result()
            results.append(r)
            done += futs[fut].size
            if progress:
                progress(done, total)
            if r.errors:
                for f in futs:
                    f.cancel()
                break
    return results
