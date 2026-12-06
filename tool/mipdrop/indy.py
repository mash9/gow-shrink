from __future__ import annotations

import collections
import glob
import os
import struct
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from ..package import idcl, streamdb
from ..texpack import DropPolicy

Progress = Callable[[int, int], None]

BASE = 'base'
IMAGE = 'image'
BIM = b'BIM'
BIM_VERSION = 0x1F
BIM_HEAD = 0x44
OLD_HEADS = (0x40,)
MIP = 0x2C
MIP_ID = 0x18
PLAIN = 0
CUBE = 2
STREAMED = 1
SKIP_PREFIXES = ('textures/guis/', 'generated/swf/')


class FormatError(Exception):
    pass


@dataclass(frozen=True)
class Mip:
    width: int
    height: int
    id: int
    streamed: bool

    @property
    def max_dim(self) -> int:
        return max(self.width, self.height)


def parse_bim(d: bytes) -> list[Mip] | str:
    if len(d) < BIM_HEAD or d[:3] != BIM:
        return 'not a BIM image'
    if d[3] != BIM_VERSION:
        return f'BIM version {d[3]:#x}'
    kind, layers, mips = struct.unpack_from('<I', d, 4)[0], *struct.unpack_from('<II', d, 0x18)
    if kind == CUBE:
        return 'cube maps'
    if kind != PLAIN:
        return f'image type {kind}'
    if layers > 1:
        return 'texture arrays'
    if not mips:
        return 'empty images'
    if len(d) < BIM_HEAD + mips * MIP:
        return 'header cut short'
    out = []
    for k in range(mips):
        _, w, h, _, _, mid, flag = struct.unpack_from('<QIIIIQI', d, BIM_HEAD + k * MIP)
        out.append(Mip(w, h, mid, flag == STREAMED))
    return out


def record_ids(d: bytes) -> set[int]:
    out = set()
    for head in OLD_HEADS + (BIM_HEAD,):
        for o in range(head + MIP_ID, len(d) - 7, MIP):
            out.add(struct.unpack_from('<Q', d, o)[0])
    return out


def skip_reason(name: str) -> str | None:
    if name.lower().startswith(SKIP_PREFIXES):
        return 'UI textures (textures/guis, generated/swf)'
    return None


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


def resource_files(root: str) -> list[str]:
    base = os.path.join(root, BASE)
    return sorted(glob.glob(os.path.join(base, '*.resources'))
                  + glob.glob(os.path.join(base, 'game', '**', '*.resources'), recursive=True))


def streamdb_files(root: str) -> list[str]:
    return sorted(glob.glob(os.path.join(root, BASE, '*.streamdb')))


def _scan_resources(path: str) -> tuple[list[tuple[str, list[Mip]]], set[int], collections.Counter, list[str]]:
    images = []
    pinned: set[int] = set()
    skipped: collections.Counter = collections.Counter()
    try:
        c = idcl.read(path, {IMAGE})
        with open(path, 'rb') as f:
            for e in c.entries:
                if not e.size:
                    continue
                if e.comp not in (idcl.STORED, idcl.OODLE):
                    skipped[f'images in compression mode {e.comp}'] += 1
                    continue
                d = idcl.read_data(f, e)
                m = parse_bim(d)
                if isinstance(m, str):
                    skipped[m] += 1
                    pinned |= record_ids(d)
                    continue
                images.append((e.name, m))
    except (idcl.IdclError, OSError) as x:
        return [], set(), skipped, [f'{os.path.basename(path)}: {x}']
    return images, pinned, skipped, []


def drop_count(mips: list[Mip], present: set[int], policy: DropPolicy) -> int:
    chain = [m for m in mips if not m.streamed or m.id in present]
    top = 0
    while top < len(chain) and chain[top].streamed:
        top += 1
    return max(0, min(policy.count(chain[::-1]), top - 1))


@dataclass
class DbPlan:
    path: str
    source: str
    rel: str
    size: int
    drop: set[int] = field(default_factory=set)
    after: int = 0

    @property
    def estimate(self) -> int:
        return self.size - self.after if self.drop else 0


@dataclass
class Plan:
    root: str
    dbs: list[DbPlan]
    skipped: collections.Counter = field(default_factory=collections.Counter)
    resolutions: collections.Counter = field(default_factory=collections.Counter)
    errors: list[str] = field(default_factory=list)
    textures: int = 0
    shared: int = 0

    def targets(self) -> list[DbPlan]:
        return [d for d in self.dbs if d.drop or d.source != d.path]

    @property
    def estimate(self) -> int:
        return sum(d.estimate for d in self.dbs)


def scan_images(root: str, workers: int | None = None, progress: Progress | None = None):
    files = resource_files(root)
    results = {}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_scan_resources, p): p for p in files}
        for k, fut in enumerate(as_completed(futs)):
            results[futs[fut]] = fut.result()
            if progress:
                progress(k + 1, len(files))
    images: list[tuple[str, list[Mip]]] = []
    pinned: set[int] = set()
    skipped: collections.Counter = collections.Counter()
    errors: list[str] = []
    for p in files:
        im, pi, sk, er = results[p]
        images += im
        pinned |= pi
        skipped.update(sk)
        errors += er
    return files, images, pinned, skipped, errors


def plan(root: str, paths: list[str], sources: dict[str, str], policy: DropPolicy, workers: int | None = None,
         progress: Progress | None = None) -> Plan:
    pl = Plan(root, [])
    dbs = {}
    for p in streamdb_files(root):
        try:
            dbs[p] = streamdb.read(sources.get(p, p))
        except (streamdb.StreamDbError, OSError) as e:
            pl.errors.append(str(e))
    files, images, pinned, skipped, errors = scan_images(root, workers, progress)
    pl.skipped.update(skipped)
    pl.errors += errors
    if not files:
        pl.errors.append(f'no .resources files under {os.path.join(root, BASE)}')
    present = {i for db in dbs.values() for i in db.ids}
    drop: set[int] = set()
    keep: set[int] = pinned & present
    seen: dict[str, tuple[int, int]] = {}
    passed: dict[str, str] = {}
    for name, mips in images:
        chain = [m for m in mips if not m.streamed or m.id in present]
        why = skip_reason(name)
        n = 0
        if why:
            passed[name] = why
        elif not any(m.streamed for m in chain):
            passed[name] = 'images without streamed mip levels'
        elif sum(m.streamed for m in chain) == 1:
            passed[name] = 'images with one streamed mip level left'
        else:
            n = drop_count(mips, present, policy)
            if not n:
                passed[name] = 'kept by the size limits'
        drop.update(m.id for m in chain[:n])
        keep.update(m.id for m in chain[n:])
        if n:
            seen[name] = (chain[0].max_dim, chain[n].max_dim)
    pl.skipped.update(why for name, why in passed.items() if name not in seen)
    pl.textures = len(seen)
    pl.resolutions.update(seen.values())
    pl.shared = len(drop & keep)
    drop -= keep
    files_only = {os.path.abspath(p) for p in paths if not os.path.isdir(p)}
    for p, db in dbs.items():
        mine = {i for i in db.ids if i in drop}
        if files_only and os.path.abspath(p) not in files_only:
            mine = set()
        dp = DbPlan(p, sources.get(p, p), os.path.relpath(p, root), db.size, mine)
        dp.after = streamdb.new_size(db, mine) if mine else db.size
        pl.dbs.append(dp)
    return pl


@dataclass
class Result:
    path: str
    size: int
    errors: list[str]


def write(pl: Plan, outs: dict[str, str], workers: int | None = None,
          progress: Progress | None = None) -> list[Result]:
    work = pl.targets()
    total = sum(d.after for d in work)
    base = 0
    results = []
    for d in work:
        def step(done: int, _total: int, base=base) -> None:
            if progress:
                progress(base + done, total)
        try:
            db = streamdb.read(d.source)
            w = streamdb.write(db, outs[d.path], d.drop, step)
            errs = streamdb.verify(w, db, d.drop)
            results.append(Result(d.path, w.size, errs))
        except (streamdb.StreamDbError, OSError) as x:
            results.append(Result(d.path, 0, [f'{d.rel}: {type(x).__name__}: {x}']))
        base += d.after
        if results[-1].errors:
            break
    return results


def check_containers(root: str) -> list[str]:
    errs = []
    for p in resource_files(root):
        try:
            errs += idcl.check_hashes(idcl.layout(p).tables, os.path.relpath(p, root))
        except (idcl.IdclError, OSError) as e:
            errs.append(str(e))
    return errs


def check_images(root: str, workers: int | None = None,
                 progress: Progress | None = None) -> tuple[list[str], list[str]]:
    errs = []
    present = set()
    for p in streamdb_files(root):
        try:
            present.update(streamdb.read(p).ids)
        except (streamdb.StreamDbError, OSError) as e:
            errs.append(str(e))
    _, images, _, _, errors = scan_images(root, workers, progress)
    errs += errors
    holes = []
    for name, mips in images:
        streamed = [m.id in present for m in mips if m.streamed]
        k = streamed.index(True) if True in streamed else len(streamed)
        if not all(streamed[k:]) and name not in holes:
            holes.append(name)
    return errs, holes
