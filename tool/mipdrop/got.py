from __future__ import annotations

import collections
import os
import struct
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

import lz4.block

from ..package import psarc
from ..texpack import DropPolicy

Progress = Callable[[int, int], None]

PSARC_DIR = ('cache_pc', 'psarc')
TEXTURE_PACK = 'gapack_bitmaps_'
TEXTURE_EXT = '.sps'
MAGIC = b'XTBS'
VERSION = 0x1D01
MARK = b'\x13\xad\xdb\xba'
NAME_AT = 0x28
HEAD_TAIL = 32
PEEK = 1024
BLOCK = {6: 8, 9: 8, 8: 16, 10: 16, 11: 16, 12: 16, 14: 16}
UI_PREFIXES = ('art', 'background', 'color', 'compass', 'controller', 'debugfont', 'divider', 'encounter', 'flicker',
               'focus', 'gear', 'gradient', 'hud', 'icon', 'interact', 'interaction', 'lang', 'legendsmode', 'main',
               'meter', 'mission', 'multishot', 'objective', 'overlay', 'photomode', 'progression', 'rarity',
               'reticle', 'roster', 'select', 'sequence', 'sharpshooter', 'spyglass', 'story', 'sumi', 'talent',
               'task', 'technique', 'trainer', 'tsu', 'ui', 'waypoint', 'wc')
UI_WORDS = ('_icon', 'bow_dot', 'fog_of_war', 'map_water', 'mask_blur', 'mask_hovered', 'mask_ink', 'mask_legends',
            'mask_rectangle', 'mask_vignette', 'mask_wipe', '_proto_map', 'world_map')
DATA_WORDS = ('lut', 'bluenoise', 'colorchecker', 'xrite')
KEEP_WORDS = ('katana',)


class FormatError(Exception):
    pass


@dataclass
class Tex:
    head_size: int
    params: int
    fmt: int
    width: int
    height: int
    mips: int

    @property
    def max_dim(self) -> int:
        return max(self.width, self.height)


def parse_head(d: bytes) -> Tex | str:
    if len(d) < NAME_AT or d[:4] != MAGIC:
        return 'not an XTBS texture'
    version, = struct.unpack_from('<I', d, 4)
    if version != VERSION:
        return f'texture version {version:#x}'
    head_size, one, packed, _ = struct.unpack_from('<IIII', d, 0x18)
    mark = NAME_AT + packed
    if one != 1 or head_size != mark + HEAD_TAIL or len(d) < head_size:
        return 'other header layouts'
    if d[mark:mark + 4] != MARK or d[head_size - 4:head_size] != MARK:
        return 'other header layouts'
    params = mark + 16
    a, fmt, _, _, w, h, depth, _, mips, g = struct.unpack_from('<BBBBHHBBBB', d, params)
    if depth != 1:
        return 'volume textures'
    if a or g:
        return 'cube maps'
    if not w or not h or not mips:
        return 'empty textures'
    return Tex(head_size, params, fmt, w, h, mips)


def level_size(fmt: int, w: int, h: int) -> int:
    return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * BLOCK[fmt]


def level_sizes(t: Tex) -> list[int]:
    return [level_size(t.fmt, max(1, t.width >> k), max(1, t.height >> k)) for k in range(t.mips)]


def check(t: Tex, size: int) -> str | None:
    if t.fmt not in BLOCK:
        return f'format {t.fmt}'
    if size - t.head_size != sum(level_sizes(t)):
        return 'mip sizes do not match the format'
    return None


def skip_reason(name: str) -> str | None:
    base = name.rsplit('/', 1)[-1].lower()
    if not base.endswith(TEXTURE_EXT):
        return None
    if base.split('_', 1)[0].split('.', 1)[0] in UI_PREFIXES or any(w in base for w in UI_WORDS):
        return 'UI textures'
    if any(w in base for w in DATA_WORDS):
        return 'lookup and noise textures'
    if any(w in base for w in KEEP_WORDS):
        return 'katanas'
    return None


@dataclass(frozen=True)
class _Level:
    max_dim: int


def drop_count(t: Tex, policy: DropPolicy) -> int:
    return policy.count([_Level(max(1, t.max_dim >> k)) for k in range(t.mips)][::-1])


def dropped(d: bytes, t: Tex, n: int) -> bytes:
    if not 0 < n < t.mips:
        raise FormatError(f'cannot remove {n} of {t.mips} mip levels')
    cut = t.head_size + sum(level_sizes(t)[:n])
    head = bytearray(d[:t.head_size])
    struct.pack_into('<HH', head, t.params + 4, max(1, t.width >> n), max(1, t.height >> n))
    head[t.params + 10] = t.mips - n
    return bytes(head) + d[cut:]


@dataclass
class Drop:
    index: int
    name: str
    width: int
    height: int
    n: int
    removed: int
    size: int


@dataclass
class PackPlan:
    path: str
    source: str
    rel: str
    size: int
    ratio: float
    drops: list[Drop] = field(default_factory=list)

    @property
    def estimate(self) -> int:
        return int(sum(d.removed for d in self.drops) * self.ratio)


@dataclass
class Plan:
    root: str
    packs: list[PackPlan]
    sources: dict[str, str]
    skipped: collections.Counter = field(default_factory=collections.Counter)
    resolutions: collections.Counter = field(default_factory=collections.Counter)
    errors: list[str] = field(default_factory=list)

    def targets(self) -> list[PackPlan]:
        return [a for a in self.packs if a.drops or a.source != a.path]

    @property
    def textures(self) -> int:
        return sum(len(a.drops) for a in self.packs)

    @property
    def estimate(self) -> int:
        return sum(a.estimate for a in self.packs)


def psarc_dirs(root: str) -> list[str]:
    d = os.path.join(root, *PSARC_DIR)
    return [d] if os.path.isdir(d) else []


def texture_packs(paths: list[str]) -> list[str]:
    return [p for p in paths if os.path.basename(p).lower().startswith(TEXTURE_PACK)]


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


def _scan_pack(source: str, policy: DropPolicy) -> tuple[list[tuple], collections.Counter, float, list[str]]:
    drops = []
    skipped: collections.Counter = collections.Counter()
    try:
        arc = psarc.read(source)
        ratio = arc.file_size / max(1, arc.total)
        with open(source, 'rb') as f:
            r = psarc.Reader(arc, f)
            for e in arc.files():
                if not e.name.lower().endswith(TEXTURE_EXT):
                    continue
                why = skip_reason(e.name)
                if why:
                    skipped[why] += 1
                    continue
                t = parse_head(r.file(e, PEEK))
                if isinstance(t, str):
                    skipped[t] += 1
                    continue
                why = check(t, e.size)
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
                drops.append((e.index, e.name, t.width, t.height, n, sum(level_sizes(t)[:n]), e.size))
    except (psarc.PsarcError, lz4.block.LZ4BlockError, OSError) as x:
        return [], skipped, 1.0, [f'{os.path.basename(source)}: {x}']
    return drops, skipped, ratio, []


def plan(root: str, paths: list[str], sources: dict[str, str], policy: DropPolicy, workers: int | None = None,
         progress: Progress | None = None) -> Plan:
    pl = Plan(root, [], sources)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_scan_pack, sources.get(p, p), policy): p for p in paths}
        done = 0
        results = {}
        for fut in as_completed(futs):
            results[futs[fut]] = fut.result()
            done += 1
            if progress:
                progress(done, len(paths))
    for p in paths:
        drops, skipped, ratio, errs = results[p]
        pl.skipped.update(skipped)
        pl.errors += errs
        src = sources.get(p, p)
        pp = PackPlan(p, src, os.path.relpath(p, root), os.path.getsize(src), ratio, [Drop(*d) for d in drops])
        for d in pp.drops:
            pl.resolutions[(max(d.width, d.height), max(1, max(d.width, d.height) >> d.n))] += 1
        pl.packs.append(pp)
    return pl


@dataclass
class Result:
    path: str
    size: int
    errors: list[str]


def _rewrite(path: str, source: str, out: str, drops: list[tuple[int, int, int, int]]) -> Result:
    try:
        arc = psarc.read(source)
        want = {i: (n, size, removed) for i, n, size, removed in drops}
        sizes = {}
        for e in arc.files():
            if e.index in want:
                n, size, removed = want[e.index]
                if e.size != size:
                    return Result(path, 0, [f'{e.name}: changed since it was read'])
                sizes[e.index] = size - removed
        expect: dict[int, tuple[int, int, int]] = {}

        def produce(index: int, d: bytes) -> bytes:
            n = want[index][0]
            t = parse_head(d)
            if isinstance(t, str) or check(t, len(d)) or n >= t.mips:
                raise FormatError(f'{arc.entries[index].name}: changed since it was read')
            expect[index] = (max(1, t.width >> n), max(1, t.height >> n), t.mips - n)
            return dropped(d, t, n)

        w = psarc.write(arc, out, sizes, produce)
        errs = psarc.verify(out, arc, w, set(sizes))
        if not errs:
            errs = _verify_textures(out, expect)
        return Result(path, w.size, errs)
    except (psarc.PsarcError, FormatError, lz4.block.LZ4BlockError, OSError) as x:
        return Result(path, 0, [f'{os.path.basename(path)}: {type(x).__name__}: {x}'])


def _verify_textures(out: str, expect: dict[int, tuple[int, int, int]]) -> list[str]:
    errs = []
    arc = psarc.read(out)
    with open(out, 'rb') as f:
        r = psarc.Reader(arc, f)
        for index, (w, h, mips) in expect.items():
            e = arc.entries[index]
            t = parse_head(r.file(e, PEEK))
            if isinstance(t, str):
                errs.append(f'{e.name}: {t}')
                continue
            why = check(t, e.size)
            if why or (t.width, t.height, t.mips) != (w, h, mips):
                errs.append(f'{e.name}: texture in the output does not match ({why or "header differs"})')
    return errs


def write(pl: Plan, outs: dict[str, str], workers: int | None = None,
          progress: Progress | None = None) -> list[Result]:
    work = pl.targets()
    total = sum(a.size for a in work)
    done = 0
    results = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_rewrite, a.path, a.source, outs[a.path], [(d.index, d.n, d.size, d.removed) for d in a.drops]): a
                for a in sorted(work, key=lambda a: -a.size)}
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
