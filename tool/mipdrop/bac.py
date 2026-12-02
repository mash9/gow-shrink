from __future__ import annotations

import collections
import os
import struct
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from ..package import tfc, upk
from ..texpack import DropPolicy

Progress = Callable[[int, int], None]

VERSION = (805, 101)
EXPORT_EXTRA = 4
SERIAL_AT = upk.export_serial_at(EXPORT_EXTRA)
TEXTURE_CLASSES = frozenset({'Texture2D', 'TextureFlipBook', 'LightMapTexture2D', 'ShadowMapTexture2D',
                             'Texture2DComposite', 'Texture2DDynamic', 'TerrainWeightMapTexture'})
DROP_CLASSES = frozenset({'Texture2D', 'TextureFlipBook'})
LIGHTMAP_CLASSES = frozenset({'LightMapTexture2D', 'ShadowMapTexture2D'})
KINDS = {'mipdrop': DROP_CLASSES, 'lightmap': LIGHTMAP_CLASSES}
TAILS = {'LightMapTexture2D': 24}
TAIL = 20
CDO_PREFIX = 'Default__'

P_TAGGED, P_INT, P_BOOL, P_FLOAT, P_NAME = 1, 2, 3, 4, 6
SIZE_X, SIZE_Y = 0xe0, 0xe4
TFC_NAME = 0x104
MIP_TAIL = 0x138
TFC_MIPS = 0x140
LOD_GROUP = 0x7e
UI_GROUP = 'TEXTUREGROUP_UI'

F_SEPARATE = 0x01
F_UNUSED = 0x20
MIP_ENTRY = 24
MAX_MIPS = 16


class FormatError(Exception):
    pass


@dataclass
class Prop:
    kind: int
    offset: int
    name: str | None
    at: int
    size: int


def parse_props(plain, o: int, t: upk.Tables) -> tuple[dict[tuple[int, int], Prop], int]:
    out = {}
    while True:
        kind, off = struct.unpack_from('<HH', plain, o)
        if kind == 0:
            return out, o + 2
        o += 4
        if kind == P_TAGGED:
            name = t.name_at(plain, o)
            size, = struct.unpack_from('<i', plain, o + 8)
            o += 16
        elif kind == P_BOOL:
            name = t.name_at(plain, o)
            size = 1
            o += 16
        elif kind in (P_INT, P_FLOAT):
            name, size = None, 4
        elif kind == P_NAME:
            name, size = None, 8
        else:
            raise FormatError(f'unknown property type {kind} at {o - 4:#x}')
        if size < 0:
            raise FormatError(f'bad property size at {o:#x}')
        out[(kind, off)] = Prop(kind, off, name, o, size)
        o += size


@dataclass
class Mip:
    at: int
    flags: int
    count: int
    size: int
    offset: int
    sx: int
    sy: int

    @property
    def separate(self) -> bool:
        return bool(self.flags & F_SEPARATE)

    @property
    def unused(self) -> bool:
        return bool(self.flags & F_UNUSED)

    @property
    def stored(self) -> bool:
        return self.separate and not self.unused

    @property
    def max_dim(self) -> int:
        return max(self.sx, self.sy)


@dataclass
class Texture:
    export: int
    cls: str
    name: str
    tfc: str | None
    group: str | None
    ints: dict[int, int]
    sa_at: int
    count_at: int
    mips: list[Mip]
    props_at: dict[int, int] = field(default_factory=dict)

    @property
    def leading_unused(self) -> int:
        n = 0
        while n < len(self.mips) and self.mips[n].separate and self.mips[n].unused:
            n += 1
        return n

    @property
    def stored_run(self) -> list[Mip]:
        u = self.leading_unused
        out = []
        for m in self.mips[u:]:
            if not m.stored:
                break
            out.append(m)
        return out

    @property
    def max_dim(self) -> int:
        run = self.stored_run
        return run[0].max_dim if run else 0


def _int(plain, p: Prop) -> int:
    return struct.unpack_from('<i', plain, p.at)[0]


def parse_texture(plain, t: upk.Tables, e: upk.Export, cls: str) -> Texture:
    end = e.serial_offset + e.serial_size
    o = e.serial_offset + 4
    props, o = parse_props(plain, o, t)
    ints = {p.offset: _int(plain, p) for (k, _), p in props.items() if k == P_INT}
    props_at = {p.offset: p.at for (k, _), p in props.items() if k == P_INT}
    name = props.get((P_NAME, TFC_NAME))
    cache = t.name_at(plain, name.at) if name else None
    g = props.get((P_TAGGED, LOD_GROUP))
    group = t.name_at(plain, g.at) if g and g.size == 8 else None
    sa_at = o
    flags, _, size, _ = struct.unpack_from('<Iiii', plain, o)
    o += 16 + (0 if flags & (F_SEPARATE | F_UNUSED) else size)
    count_at = o
    n, = struct.unpack_from('<i', plain, o)
    o += 4
    if not 0 <= n <= MAX_MIPS:
        raise FormatError(f'{n} mips')
    mips = []
    for _ in range(n):
        flags, count, size, offset = struct.unpack_from('<Iiii', plain, o)
        at = o
        o += 16 + (0 if flags & (F_SEPARATE | F_UNUSED) else size)
        sx, sy = struct.unpack_from('<ii', plain, o)
        o += 8
        mips.append(Mip(at, flags, count, size, offset, sx, sy))
    if end - o != TAILS.get(cls, TAIL):
        raise FormatError(f'{end - o} bytes after the mips')
    if any(m.stored for m in mips) and cache is None:
        raise FormatError('mips in a texture file cache without its name')
    return Texture(e.index, cls, e.name, cache, group, ints, sa_at, count_at, mips, props_at)


def read_textures(pkg: upk.Package, plain) -> tuple[upk.Tables, list[Texture], list[str]]:
    t = upk.read_tables(pkg, plain, EXPORT_EXTRA)
    out, errs = [], []
    for e in t.exports:
        cls = t.object_name(e.cls) if e.cls else ''
        if cls not in TEXTURE_CLASSES or e.name.startswith(CDO_PREFIX):
            continue
        try:
            out.append(parse_texture(plain, t, e, cls))
        except (FormatError, upk.PackageError, struct.error) as ex:
            errs.append(f'{os.path.basename(pkg.path)}: {cls} {e.name}: {ex}')
    return t, out, errs


def drop_count(tex: Texture, policy: DropPolicy, classes: frozenset = DROP_CLASSES) -> tuple[int, str | None]:
    if tex.cls not in classes:
        return 0, None
    run = tex.stored_run
    if len(run) < 2:
        return 0, None
    if tex.group == UI_GROUP:
        return 0, 'UI textures'
    d = policy.count(list(reversed(run)))
    if not d:
        return 0, None
    if any(k not in tex.ints for k in (SIZE_X, SIZE_Y, MIP_TAIL, TFC_MIPS)):
        return 0, 'textures without their size or mip properties'
    u = tex.leading_unused
    if tex.ints[TFC_MIPS] != u + len(run) or tex.ints[MIP_TAIL] < u + d:
        return 0, 'textures whose mip properties do not match their mips'
    if (tex.ints[SIZE_X], tex.ints[SIZE_Y]) != (tex.mips[0].sx, tex.mips[0].sy):
        return 0, 'textures whose size does not match their top mip'
    return u + d, None


@dataclass
class PackageScan:
    path: str
    source: str
    size: int
    textures: list[Texture]
    errors: list[str]
    note: str | None = None
    compressed: bool = False


def scan_package(job: tuple[str, str]) -> PackageScan:
    path, source = job
    try:
        with open(source, 'rb') as f:
            if f.read(4) != upk.TAG_BYTES:
                return PackageScan(path, source, os.path.getsize(source), [], [], 'not a package')
        pkg = upk.Package.open(source)
        if (pkg.version, pkg.licensee) != VERSION:
            return PackageScan(path, source, pkg.file_size, [], [],
                               f'package version {pkg.version}/{pkg.licensee}')
        plain = pkg.read_plain()
        _, texs, errs = read_textures(pkg, plain)
    except (upk.PackageError, OSError, struct.error) as e:
        return PackageScan(path, source, 0, [], [f'{os.path.basename(path)}: {e}'])
    for tx in texs:
        tx.ints = {k: v for k, v in tx.ints.items() if k in (SIZE_X, SIZE_Y, MIP_TAIL, TFC_MIPS)}
        tx.props_at = {}
    return PackageScan(path, source, pkg.file_size, texs, errs, None, pkg.compressed)


@dataclass
class Plan:
    folder: str
    policy: DropPolicy
    packages: dict[str, PackageScan]
    drops: dict[str, dict[int, int]]
    layouts: dict[str, tfc.Layout]
    refs: dict[str, dict[int, int]]
    sources: dict[str, str]
    unused: dict[str, int] = field(default_factory=dict)
    skipped: collections.Counter = field(default_factory=collections.Counter)
    errors: list[str] = field(default_factory=list)
    resolutions: collections.Counter = field(default_factory=collections.Counter)

    @property
    def removed(self) -> int:
        return sum(l.removed_bytes for l in self.layouts.values())

    @property
    def texture_count(self) -> int:
        return sum(1 for d in self.drops.values() for n in d.values() if n)

    def tfc_targets(self) -> list[str]:
        return sorted(l.path for l in self.layouts.values()
                      if l.removed or self.sources.get(l.path, l.path) != l.path)

    def repack_targets(self) -> list[str]:
        return sorted(p for p, ps in self.packages.items() if ps.compressed and not ps.note)

    def package_targets(self) -> list[str]:
        moved = {n for n, l in self.layouts.items() if l.removed}
        out = []
        for path, ps in self.packages.items():
            if self.drops.get(path) or ps.source != path or any(
                    tx.tfc and tx.tfc.lower() in moved and any(m.stored for m in tx.mips) for tx in ps.textures):
                out.append(path)
        return sorted(out)


def _cache_key(name: str) -> str:
    return name.lower()


def _unreferenced(refs: dict[int, int], size: int) -> list[tuple[int, int]]:
    out = []
    end = 0
    for off in sorted(refs):
        if off > end:
            out.append((end, off - end))
        end = max(end, off + refs[off])
    if end < size:
        out.append((end, size - end))
    return out


def plan(folder: str, sources: dict[str, str], policy: DropPolicy, classes: frozenset = DROP_CLASSES,
         workers: int | None = None, progress: Progress | None = None) -> Plan:
    paths = upk.find_packages([folder])
    if not paths:
        raise FormatError(f'no packages in {folder}')
    jobs = [(p, sources.get(p, p)) for p in paths]
    scans: dict[str, PackageScan] = {}
    with ProcessPoolExecutor(max_workers=workers or max(1, (os.cpu_count() or 2) - 1)) as ex:
        futs = [ex.submit(scan_package, j) for j in jobs]
        for i, fu in enumerate(as_completed(futs)):
            ps = fu.result()
            scans[ps.path] = ps
            if progress:
                progress(i + 1, len(futs))
    pl = Plan(folder, policy, dict(sorted(scans.items())), {}, {}, {}, {})
    caches: dict[str, str] = {}
    kept: dict[str, set[int]] = collections.defaultdict(set)
    gone: dict[str, dict[int, int]] = collections.defaultdict(dict)
    users: dict[str, set[str]] = collections.defaultdict(set)
    for path, ps in pl.packages.items():
        pl.errors += ps.errors
        drops = {}
        for tx in ps.textures:
            n, reason = drop_count(tx, policy, classes)
            if reason:
                pl.skipped[reason] += 1
            if n:
                drops[tx.export] = n
                pl.resolutions[(tx.max_dim, tx.mips[n].max_dim)] += 1
            for i, m in enumerate(tx.mips):
                if not m.stored:
                    continue
                key = _cache_key(tx.tfc)
                caches.setdefault(key, tx.tfc)
                users[key].add(tx.cls)
                refs = pl.refs.setdefault(key, {})
                if refs.setdefault(m.offset, m.size) != m.size:
                    pl.errors.append(f'{os.path.basename(path)}: {tx.name}: chunk at {m.offset:#x} of '
                                     f'{tx.tfc}{tfc.EXT} has two different sizes')
                if i < n:
                    gone[key][m.offset] = m.size
                else:
                    kept[key].add(m.offset)
        if drops:
            pl.drops[path] = drops
    on_disk = {n.lower(): n for n in os.listdir(folder)}
    for key, refs in pl.refs.items():
        name = caches[key]
        path = os.path.join(folder, on_disk.get(key + tfc.EXT, name + tfc.EXT))
        if not os.path.isfile(path):
            pl.errors.append(f'{name}{tfc.EXT} is referenced by the packages but missing')
            continue
        src = sources.get(path, path)
        pl.sources[path] = src
        pl.errors += tfc.check_refs(src, refs)
        size = os.path.getsize(src)
        removed = [(o, s) for o, s in gone[key].items() if o not in kept[key]]
        if classes and users[key] <= classes:
            spans = _unreferenced(refs, size)
            pl.unused[key] = sum(n for _, n in spans)
            removed += spans
        pl.layouts[key] = tfc.Layout(path, size, removed)
    for path, src in sources.items():
        if path.lower().endswith(tfc.EXT) and path not in pl.sources:
            pl.errors.append(f'{os.path.basename(path)} is in the backup but no package uses it')
    return pl


_TABLES: dict[str, tuple] = {}


def init_worker(tables: dict[str, tuple]) -> None:
    global _TABLES
    _TABLES = tables


def _remap(key: str, off: int, size: int) -> tuple[int, int]:
    t = _TABLES.get(key)
    if t is None:
        return off, size
    kind, table = t
    if kind == 'cut':
        return tfc.new_offset(table, off), size
    if off not in table:
        raise FormatError(f'chunk at {off:#x} of {key}{tfc.EXT} is not in the repacked file')
    return table[off]


def patch_texture(plain: bytearray, t: upk.Tables, tx: Texture, n: int, dirty: list[tuple[int, int]]) -> None:
    e = t.exports[tx.export]
    start, end = e.serial_offset, e.serial_offset + e.serial_size
    body = bytearray(plain[start:end])
    key = _cache_key(tx.tfc) if tx.tfc else ''
    changed = False
    for m in tx.mips[n:]:
        if m.stored:
            off, size = _remap(key, m.offset, m.size)
            if (off, size) != (m.offset, m.size):
                struct.pack_into('<ii', body, m.at - start + 8, size, off)
                changed = True
    if n:
        top = tx.mips[n]
        shift = MIP_ENTRY * n
        if tx.mips[n].at - tx.mips[0].at != shift:
            raise FormatError(f'{tx.name}: the removed mips are not {MIP_ENTRY} bytes each')
        for off, value in ((SIZE_X, top.sx), (SIZE_Y, top.sy), (MIP_TAIL, tx.ints[MIP_TAIL] - n),
                           (TFC_MIPS, tx.ints[TFC_MIPS] - n)):
            struct.pack_into('<i', body, tx.props_at[off] - start, value)
        struct.pack_into('<i', body, tx.count_at - start, len(tx.mips) - n)
        flags, _, size, sa_off = struct.unpack_from('<Iiii', body, tx.sa_at - start)
        if not flags & (F_SEPARATE | F_UNUSED):
            if sa_off != tx.sa_at + 16:
                raise FormatError(f'{tx.name}: source art offset {sa_off:#x} does not point after its header')
            struct.pack_into('<i', body, tx.sa_at - start + 12, sa_off + shift)
        del body[tx.mips[0].at - start:tx.mips[n].at - start]
        body[:0] = bytes(shift)
        struct.pack_into('<ii', plain, e.entry + SERIAL_AT, e.serial_size - shift, e.serial_offset + shift)
        dirty.append((e.entry + SERIAL_AT, e.entry + SERIAL_AT + 8))
        changed = True
    if changed:
        plain[start:end] = body
        dirty.append((start, end))


def _expected(tx: Texture, n: int) -> list[tuple]:
    key = _cache_key(tx.tfc) if tx.tfc else ''
    out = []
    for m in tx.mips[n:]:
        off, size = _remap(key, m.offset, m.size) if m.stored else (m.offset, m.size)
        out.append((m.flags, m.count, size, off, m.sx, m.sy))
    return out


def check_textures(pkg: upk.Package, plain, before: list[Texture], drops: dict[int, int]) -> list[str]:
    name = os.path.basename(pkg.path)
    try:
        _, after, errs = read_textures(pkg, plain)
    except (upk.PackageError, struct.error) as e:
        return [f'{name}: {e}']
    if errs:
        return errs
    got = {tx.export: tx for tx in after}
    out = []
    for tx in before:
        n = drops.get(tx.export, 0)
        a = got.get(tx.export)
        if a is None:
            out.append(f'{name}: {tx.name} is no longer readable')
            continue
        mips = [(m.flags, m.count, m.size, m.offset, m.sx, m.sy) for m in a.mips]
        if mips != _expected(tx, n):
            out.append(f'{name}: {tx.name}: mips differ from the plan')
        if n:
            top = tx.mips[n]
            want = {SIZE_X: top.sx, SIZE_Y: top.sy, MIP_TAIL: tx.ints[MIP_TAIL] - n,
                    TFC_MIPS: tx.ints[TFC_MIPS] - n}
            if any(a.ints.get(k) != v for k, v in want.items()):
                out.append(f'{name}: {tx.name}: size or mip properties differ from the plan')
        elif {k: a.ints.get(k) for k in tx.ints} != tx.ints:
            out.append(f'{name}: {tx.name}: properties changed')
        if len(out) >= 20:
            break
    return out


@dataclass
class Written:
    path: str
    out: str
    sha1: str
    plain_size: int
    size: int
    textures: int
    errors: list[str]
    changed: bool = True


def rewrite_package(job: tuple) -> Written:
    path, source, out, drops, level, recompress = job
    name = os.path.basename(path)
    try:
        pkg = upk.Package.open(source)
        plain = pkg.read_plain()
        t, texs, errs = read_textures(pkg, plain)
        if errs:
            return Written(path, out, '', 0, 0, 0, errs)
        by_export = {tx.export: tx for tx in texs}
        missing = [i for i in drops if i not in by_export]
        if missing:
            return Written(path, out, '', 0, 0, 0, [f'{name}: export {missing[0]} is not a texture'])
        dirty: list[tuple[int, int]] = []
        for tx in texs:
            patch_texture(plain, t, tx, drops.get(tx.export, 0), dirty)
        errs = check_textures(pkg, plain, texs, drops)
        if errs:
            return Written(path, out, '', 0, 0, 0, errs)
        r = upk.write(pkg, source, out, plain, dirty, level, recompress_all=recompress)
        errs = upk.verify(out, r.plain_sha1, len(plain))
        return Written(path, out, r.plain_sha1, len(plain), os.path.getsize(out), len(drops), errs,
                       bool(dirty) or r.recompressed > 0)
    except (upk.PackageError, FormatError, OSError, struct.error) as e:
        return Written(path, out, '', 0, 0, 0, [f'{name}: {type(e).__name__}: {e}'])


def write_packages(pl: Plan, targets: list[str], outs: dict[str, str], level: int = upk.LEVEL_BEST,
                   workers: int | None = None, progress: Progress | None = None,
                   maps: dict[str, dict[int, tuple[int, int]]] | None = None) -> list[Written]:
    if maps is None:
        tables = {k: ('cut', l.table()) for k, l in pl.layouts.items() if l.removed}
    else:
        tables = {k: ('map', m) for k, m in maps.items()}
    recompress = maps is not None
    jobs = [(p, pl.packages[p].source, outs[p], pl.drops.get(p, {}), level, recompress) for p in targets]
    out = []
    with ProcessPoolExecutor(max_workers=workers or max(1, (os.cpu_count() or 2) - 1),
                             initializer=init_worker, initargs=(tables,)) as ex:
        futs = [ex.submit(rewrite_package, j) for j in jobs]
        for i, fu in enumerate(as_completed(futs)):
            out.append(fu.result())
            if progress:
                progress(i + 1, len(futs))
    return sorted(out, key=lambda w: w.path)
