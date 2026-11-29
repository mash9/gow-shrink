from __future__ import annotations

import collections
import functools
import os
import re
import struct
import zlib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Iterable

from ..package import kpka
from ..package.kpka import Entry, Pak, PakError, Progress, path_hash, read_entry, read_head

TEX_MAGIC = b'TEX\0'
TEX_HEADER = 0x28
TEX_MIP = struct.Struct('<QII')
TEX_PACKED = struct.Struct('<II')
PACKED_VERSIONS = frozenset({250813143, 251111100})
GDEFLATE_MAGIC = b'\x04\xfb'
GDEFLATE_TILE = 1 << 16
MDF_MAGIC = b'MDF\0'
BASE_PREFIX = 'natives/stm/'
STREAM_PREFIX = 'natives/stm/streaming/'
TEX_PATH = re.compile(rb'(?:[\x20-\x7e]\x00){4,}\.\x00[tT]\x00[eE]\x00[xX]\x00')


class TexError(Exception):
    pass


@dataclass(frozen=True)
class Tex:
    width: int
    height: int
    depth: int
    images: int
    mips: int
    fmt: int
    flags: int
    table: tuple[tuple[int, int, int], ...]
    packed: tuple[int, ...] = ()

    @property
    def header_size(self) -> int:
        return TEX_HEADER + TEX_MIP.size * len(self.table)

    @property
    def data_size(self) -> int:
        return self.header_size + sum(t[2] for t in self.table)

    def stored_size(self, index: int) -> int:
        return self.packed[index] if self.packed else self.table[index][2]

    def max_dim(self, level: int = 0) -> int:
        return max(self.width >> level, self.height >> level, 1)

    @property
    def has_stream(self) -> bool:
        return bool(self.flags & 1)


def is_packed(version: int) -> bool:
    return version in PACKED_VERSIONS


def tex_header_size(head: bytes, version: int) -> int:
    if len(head) < TEX_HEADER or head[:4] != TEX_MAGIC:
        raise TexError('not a TEX resource')
    n = head[14] * (head[15] >> 4)
    return TEX_HEADER + (TEX_MIP.size + (TEX_PACKED.size if is_packed(version) else 0)) * n


def tex_suffix(version: int) -> str:
    return f'.{version}'


def read_tex(f, e: Entry, version: int) -> Tex:
    head = read_head(f, e, 64)
    hs = tex_header_size(head, version)
    if hs > len(head):
        head = read_head(f, e, hs)
    return parse_tex(head[:hs], version, e.size)


def parse_tex(head: bytes, version: int, size: int | None = None) -> Tex:
    hs = tex_header_size(head, version)
    found, width, height, depth = struct.unpack_from('<IHHH', head, 4)
    if found != version:
        raise TexError(f'TEX version {found}, expected {version}')
    if len(head) < hs:
        raise TexError('header is cut short')
    images, mips = head[14], head[15] >> 4
    n = images * mips
    fmt = struct.unpack_from('<I', head, 0x10)[0]
    flags = struct.unpack_from('<I', head, 0x1c)[0]
    table = tuple(TEX_MIP.unpack_from(head, TEX_HEADER + TEX_MIP.size * i) for i in range(n))
    packed: tuple[int, ...] = ()
    if is_packed(version):
        base = TEX_HEADER + TEX_MIP.size * n
        rows = [TEX_PACKED.unpack_from(head, base + TEX_PACKED.size * i) for i in range(n)]
        pos = 0
        for (cs, off), (_, _, sz) in zip(rows, table):
            if off != pos:
                raise TexError('packed mip data is not contiguous')
            if not cs or (cs > sz and depth == 1):
                raise TexError('packed mip is empty or larger than its raw size')
            pos += cs
        packed = tuple(cs for cs, _ in rows)
    tex = Tex(width, height, depth, images, mips, fmt, flags, table, packed)
    if not mips or not images:
        raise TexError('no mips')
    if packed and depth != 1:
        return tex
    pos = tex.header_size
    for off, pitch, sz in table:
        if off != pos:
            raise TexError('mip data is not contiguous')
        pos += sz
    if packed:
        pos += TEX_PACKED.size * n
    if size is not None and pos != size:
        raise TexError(f'mip data ends at {pos}, resource size is {size}')
    return tex


def stored_length(tex: Tex) -> int:
    if tex.packed:
        return tex.header_size + TEX_PACKED.size * len(tex.packed) + sum(tex.packed)
    return tex.data_size


def resource_size(tex: Tex) -> int:
    return tex.data_size + TEX_PACKED.size * len(tex.packed)


def stream_size(head: bytes) -> int | None:
    if len(head) < 8 or head[:2] != GDEFLATE_MAGIC:
        return None
    tiles = struct.unpack_from('<H', head, 2)[0]
    last = (struct.unpack_from('<I', head, 4)[0] >> 2) & 0x3ffff
    return (tiles - 1) * GDEFLATE_TILE + (last or GDEFLATE_TILE) if tiles else 0


def load_tex(data: bytes, version: int) -> Tex:
    tex = parse_tex(data, version)
    if len(data) != stored_length(tex):
        raise TexError(f'resource is {len(data)} bytes, its layout needs {stored_length(tex)}')
    if tex.packed and tex.depth == 1:
        pos = tex.header_size + TEX_PACKED.size * len(tex.packed)
        for k, cs in enumerate(tex.packed):
            raw = tex.table[k][2]
            if cs != raw and stream_size(data[pos:pos + 8]) != raw:
                raise TexError(f'packed mip {k} is not a GDeflate stream of {raw} bytes')
            pos += cs
    return tex


def rebuild_tex(data: bytes, drop: int, version: int) -> bytes:
    tex = load_tex(data, version)
    if drop <= 0:
        return data
    if drop >= tex.mips:
        raise TexError(f'cannot drop {drop} of {tex.mips} mips')
    if tex.depth != 1:
        raise TexError('volume texture')
    keep = tex.mips - drop
    kept = [i * tex.mips + m for i in range(tex.images) for m in range(drop, tex.mips)]
    hs = TEX_HEADER + TEX_MIP.size * len(kept)
    head = bytearray(data[:TEX_HEADER])
    struct.pack_into('<HH', head, 8, max(tex.width >> drop, 1), max(tex.height >> drop, 1))
    head[15] = (keep << 4) | (data[15] & 0xf)
    pos = hs
    for k in kept:
        _, pitch, sz = tex.table[k]
        head += TEX_MIP.pack(pos, pitch, sz)
        pos += sz
    if not tex.packed:
        return bytes(head) + b''.join(data[tex.table[k][0]:tex.table[k][0] + tex.table[k][2]] for k in kept)
    base = tex.header_size + TEX_PACKED.size * len(tex.packed)
    starts = [0]
    for cs in tex.packed:
        starts.append(starts[-1] + cs)
    pos = 0
    body = []
    for k in kept:
        cs = tex.packed[k]
        head += TEX_PACKED.pack(cs, pos)
        body.append(data[base + starts[k]:base + starts[k] + cs])
        pos += cs
    return bytes(head) + b''.join(body)


def check_tex(version: int, data: bytes) -> str | None:
    if data[:4] != TEX_MAGIC or len(data) < TEX_HEADER:
        return None
    if struct.unpack_from('<I', data, 4)[0] != version or not data[14] or not data[15] >> 4:
        return None
    try:
        load_tex(data, version)
    except TexError as e:
        return f'texture: {e}'
    return None


def _names_job(job: tuple[str, list[Entry]]) -> set[str]:
    path, items = job
    out: set[str] = set()
    with open(path, 'rb') as f:
        for e in items:
            if read_head(f, e, 4) != MDF_MAGIC:
                continue
            try:
                data = read_entry(f, e)
            except (PakError, zlib.error):
                continue
            for m in TEX_PATH.findall(data):
                out.add(m.decode('utf-16le'))
    return out


def clean_name(name: str) -> str:
    n = name.replace('\\', '/').lstrip('@/')
    i = n.lower().find(BASE_PREFIX)
    if i >= 0:
        n = n[i + len(BASE_PREFIX):]
    if n.lower().startswith('streaming/'):
        n = n[len('streaming/'):]
    return n


def texture_names(paks: dict[str, Pak], workers: int | None = None, progress: Progress | None = None) -> set[str]:
    jobs = []
    for src, pak in paks.items():
        items = [e for e in pak.unique() if e.size < (16 << 20)]
        jobs += [(src, items[k:k + 2000]) for k in range(0, len(items), 2000)]
    names: set[str] = set()
    with ProcessPoolExecutor(max_workers=kpka.workers_for(workers)) as ex:
        for n, found in enumerate(ex.map(_names_job, jobs), 1):
            names |= found
            if progress:
                progress(n, len(jobs))
    return {clean_name(n) for n in names}


def stream_map(names: Iterable[str], version: int) -> dict[tuple[int, int], tuple[int, int]]:
    suffix = tex_suffix(version)
    out = {}
    for n in names:
        out[path_hash(STREAM_PREFIX + n + suffix)] = path_hash(BASE_PREFIX + n + suffix)
    return out


def drop_count(tex: Tex, policy, floor_dim: int) -> int:
    n = policy.drop
    if policy.max_res is not None:
        m = 0
        while m < tex.mips - 1 and tex.max_dim(m) > policy.max_res:
            m += 1
        n = max(n, m)
    n = min(n, tex.mips - 1)
    while n > 0 and tex.max_dim(n) < policy.min_res:
        n -= 1
    while n > 0 and tex.max_dim(n) < floor_dim:
        n -= 1
    return max(n, 0)


@dataclass
class Texture:
    key: tuple[int, int]
    blob: tuple[int, int]
    tex: Tex
    drop: int

    @property
    def kept_dim(self) -> int:
        return self.tex.max_dim(self.drop)


@dataclass
class PakPlan:
    path: str
    source: str
    pak: Pak
    version: int
    textures: list[Texture] = field(default_factory=list)
    drops: dict[tuple[int, int], int] = field(default_factory=dict)
    skipped: collections.Counter = field(default_factory=collections.Counter)

    @property
    def changed(self) -> list[Texture]:
        return [t for t in self.textures if t.blob in self.drops]

    def estimate(self) -> int:
        saved = 0
        for t in self.textures:
            if t.blob not in self.drops:
                continue
            removed = sum(t.tex.stored_size(i * t.tex.mips + m) for i in range(t.tex.images) for m in range(t.drop))
            if t.tex.packed:
                saved += removed + (TEX_MIP.size + TEX_PACKED.size) * t.tex.images * t.drop
            else:
                saved += int(t.blob[1] * removed / max(t.tex.data_size, 1))
        return self.pak.file_size - saved


@dataclass
class Plan:
    names: int
    streams: int
    paks: list[PakPlan]


def base_headers(paks: dict[str, Pak], keys: set[tuple[int, int]], version: int) -> dict[tuple[int, int], Tex]:
    out: dict[tuple[int, int], Tex] = {}
    for src in sorted(paks, key=kpka.pak_order):
        pak = paks[src]
        with open(src, 'rb') as f:
            for e in pak.entries:
                if e.key not in keys:
                    continue
                try:
                    out[e.key] = read_tex(f, e, version)
                except TexError:
                    continue
    return out


def make_plan(targets: list[str], context: list[str], policy, version: int, sources: dict[str, str] | None = None,
              workers: int | None = None, progress: Progress | None = None) -> Plan:
    sources = sources or {}
    paks: dict[str, Pak] = {}
    for p in dict.fromkeys(context + targets):
        src = sources.get(p, p)
        paks[src] = Pak.open(src)
    names = texture_names(paks, workers, progress)
    smap = stream_map(names, version)
    present = {e.key for pak in paks.values() for e in pak.entries}
    smap = {s: b for s, b in smap.items() if s in present and b in present}
    bases = base_headers(paks, set(smap.values()), version)
    plan = Plan(len(names), len(smap), [])
    for path in targets:
        src = sources.get(path, path)
        pak = paks[src]
        pp = PakPlan(path, src, pak, version)
        errs = pak.check_layout()
        if errs:
            raise PakError(f'{os.path.basename(src)}: ' + '; '.join(errs[:3]))
        by_blob: dict[tuple[int, int], list[Entry]] = collections.defaultdict(list)
        for e in pak.entries:
            by_blob[e.blob].append(e)
        with open(src, 'rb') as f:
            for blob, group in by_blob.items():
                if not any(e.key in smap for e in group):
                    continue
                e = group[0]
                try:
                    tex = read_tex(f, e, version)
                except TexError as ex:
                    pp.skipped[f'streamed texture: {ex}'] += 1
                    continue
                linked = [bases.get(smap[g.key]) if g.key in smap else None for g in group]
                if any(b is None for b in linked) and len(group) > 1:
                    pp.skipped['data shared with another resource'] += 1
                    continue
                base = linked[0]
                if base is None:
                    pp.skipped['base texture not found'] += 1
                    continue
                if any(b.max_dim() != base.max_dim() for b in linked):
                    pp.skipped['data shared with another resource'] += 1
                    continue
                if tex.depth != 1:
                    pp.skipped['volume texture'] += 1
                    continue
                if base.fmt != tex.fmt or base.images != tex.images:
                    pp.skipped['base texture has another format'] += 1
                    continue
                n = drop_count(tex, policy, base.max_dim())
                pp.textures.append(Texture(e.key, blob, tex, n))
                if n:
                    pp.drops[blob] = n
        plan.paks.append(pp)
    return plan


def _rebuild_job(job: tuple[str, Entry, int, int]) -> tuple[kpka.Payload, int]:
    src, e, drop, version = job
    with open(src, 'rb') as f:
        data = read_entry(f, e)
    new = rebuild_tex(data, drop, version)
    return kpka.encode_entry(e, new), resource_size(parse_tex(new, version))


def write(pp: PakPlan, out: str, progress: Progress | None = None, workers: int | None = None) -> dict:
    by_blob = {e.blob: e for e in pp.pak.entries}
    changes = {b: (pp.source, by_blob[b], n, pp.version) for b, n in pp.drops.items()}
    return kpka.write(pp.pak, pp.source, out, changes, _rebuild_job, progress, workers)


def verify(path: str, version: int, crcs: dict | None = None, deep: bool = True, deep_keys: set | None = None,
           progress: Progress | None = None, workers: int | None = None) -> list[str]:
    return kpka.verify(path, crcs, deep, deep_keys, functools.partial(check_tex, version), progress, workers)
