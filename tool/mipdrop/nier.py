from __future__ import annotations

import collections
import os
import struct
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from ..package import cpk as C
from ..texpack import DropPolicy

Progress = Callable[[int, int], None]

SKIP_DIRS = ('ui', 'font', 'misctex', 'credit', 'core')
DDS = b'DDS '
DDS_HEAD = 128
PITCH = 0x8
LINEAR = 0x80000
FOURCC = 0x4
CUBEMAP = 0x200
VOLUME = 0x200000
BLOCK = {b'DXT1': 8, b'DXT2': 16, b'DXT3': 16, b'DXT4': 16, b'DXT5': 16,
         b'ATI1': 8, b'BC4U': 8, b'ATI2': 16, b'BC5U': 16}
WTA_MAGIC = b'WTB\0'
MAX_ALIGN = 4096


class FormatError(Exception):
    pass


@dataclass
class Dat:
    count: int
    tables: tuple[int, ...]
    names: list[str]
    offsets: list[int]
    sizes: list[int]
    size: int

    @property
    def files_off(self) -> int:
        return self.tables[0]

    @property
    def sizes_off(self) -> int:
        return self.tables[3]

    @property
    def head_end(self) -> int:
        live = [o for o, s in zip(self.offsets, self.sizes) if s]
        return min(live) if live else self.size


def parse_dat(b: bytes, size: int | None = None) -> Dat:
    if b[:4] != b'DAT\0' or len(b) < 0x20:
        raise FormatError('not a DAT file')
    n, fo, eo, no, so, ho = struct.unpack_from('<6I', b, 4)
    if n > 100000 or max(fo, so, no) + 4 * n > len(b):
        raise FormatError('DAT tables lie outside the header')
    offs = list(struct.unpack_from(f'<{n}I', b, fo))
    sizes = list(struct.unpack_from(f'<{n}I', b, so))
    nl, = struct.unpack_from('<I', b, no)
    if no + 4 + nl * n > len(b):
        raise FormatError('DAT names lie outside the header')
    names = [b[no + 4 + nl * i:no + 4 + nl * (i + 1)].split(b'\0')[0].decode('utf-8', 'replace')
             for i in range(n)]
    total = len(b) if size is None else size
    for o, s in zip(offs, sizes):
        if s and o + s > total:
            raise FormatError('DAT file entry runs past the end')
    d = Dat(n, (fo, eo, no, so, ho), names, offs, sizes, total)
    if any(t >= d.head_end for t in (fo, eo, no, so)):
        raise FormatError('DAT tables lie after the first file')
    return d


def _lowbit(n: int) -> int:
    return MAX_ALIGN if n == 0 else min(MAX_ALIGN, n & -n)


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a


def dat_layout(d: Dat, new_sizes: dict[int, int]) -> tuple[list[int], int]:
    order = sorted((i for i in range(d.count) if d.sizes[i]), key=lambda i: d.offsets[i])
    offs = list(d.offsets)
    pos = d.head_end
    end_orig = d.head_end
    for i in order:
        if d.offsets[i] < end_orig:
            raise FormatError('DAT file entries overlap')
        a = min(_lowbit(d.offsets[i]), MAX_ALIGN)
        pos = _align(pos, a)
        offs[i] = pos
        pos += new_sizes.get(i, d.sizes[i])
        end_orig = d.offsets[i] + d.sizes[i]
    tail = min(16, _lowbit(d.size))
    return offs, _align(pos, tail)


def rebuild_dat(data: bytes, d: Dat, new_files: dict[int, bytes]) -> bytes:
    sizes = {i: len(b) for i, b in new_files.items()}
    offs, total = dat_layout(d, sizes)
    out = bytearray(total)
    out[:d.head_end] = data[:d.head_end]
    for i in range(d.count):
        if not d.sizes[i]:
            continue
        body = new_files.get(i)
        if body is None:
            body = data[d.offsets[i]:d.offsets[i] + d.sizes[i]]
        out[offs[i]:offs[i] + len(body)] = body
    struct.pack_into(f'<{d.count}I', out, d.files_off, *offs)
    struct.pack_into(f'<{d.count}I', out, d.sizes_off, *[sizes.get(i, d.sizes[i]) for i in range(d.count)])
    return bytes(out)


@dataclass
class Wta:
    count: int
    offs_at: int
    sizes_at: int
    offsets: list[int]
    sizes: list[int]


def parse_wta(b: bytes) -> Wta:
    if b[:4] != WTA_MAGIC or len(b) < 0x20:
        raise FormatError('not a WTA file')
    n, oo, so = struct.unpack_from('<3I', b, 8)
    if max(oo, so) + 4 * n > len(b):
        raise FormatError('WTA tables run past the end')
    return Wta(n, oo, so, list(struct.unpack_from(f'<{n}I', b, oo)), list(struct.unpack_from(f'<{n}I', b, so)))


@dataclass
class DdsInfo:
    width: int
    height: int
    mips: int
    levels: list[int]
    flags: int
    fourcc: bytes
    bits: int


def dds_info(h: bytes, size: int) -> DdsInfo | str:
    if len(h) < DDS_HEAD or h[:4] != DDS:
        return 'no DDS header'
    flags, height, width, _, _, mips = struct.unpack_from('<6I', h, 8)
    pf_flags, = struct.unpack_from('<I', h, 80)
    fourcc = h[84:88]
    bits, = struct.unpack_from('<I', h, 88)
    caps2, = struct.unpack_from('<I', h, 112)
    if caps2 & CUBEMAP:
        return 'cube map'
    if caps2 & VOLUME:
        return 'volume texture'
    if pf_flags & FOURCC and fourcc == b'DX10':
        return 'DX10 header'
    if pf_flags & FOURCC and fourcc not in BLOCK:
        return f'format {fourcc!r}'
    if not pf_flags & FOURCC and bits not in (8, 16, 24, 32):
        return f'{bits}-bit uncompressed format'
    mips = max(1, mips)
    levels = []
    w, hh = width, height
    for _ in range(mips):
        if pf_flags & FOURCC:
            levels.append(max(1, (w + 3) // 4) * max(1, (hh + 3) // 4) * BLOCK[fourcc])
        else:
            levels.append(w * hh * bits // 8)
        w, hh = max(1, w // 2), max(1, hh // 2)
    if DDS_HEAD + sum(levels) != size:
        return 'size does not match its mip chain'
    return DdsInfo(width, height, mips, levels, flags, fourcc if pf_flags & FOURCC else b'', bits)


@dataclass(frozen=True)
class _Level:
    max_dim: int


def drop_count(info: DdsInfo, policy: DropPolicy) -> int:
    chain = [_Level(max(1, max(info.width, info.height) >> k)) for k in range(info.mips)][::-1]
    return policy.count(chain)


def dropped_header(h: bytes, info: DdsInfo, n: int) -> bytes:
    out = bytearray(h[:DDS_HEAD])
    w, hh = max(1, info.width >> n), max(1, info.height >> n)
    struct.pack_into('<II', out, 12, hh, w)
    struct.pack_into('<I', out, 28, info.mips - n)
    if info.flags & LINEAR:
        struct.pack_into('<I', out, 20, info.levels[n])
    elif info.flags & PITCH:
        pitch = max(1, (w + 3) // 4) * BLOCK[info.fourcc] if info.fourcc else (w * info.bits + 7) // 8
        struct.pack_into('<I', out, 20, pitch)
    return bytes(out)


@dataclass
class Tex:
    index: int
    offset: int
    size: int
    max_dim: int
    drop: int
    skip: int
    head: bytes
    new_offset: int = 0

    @property
    def new_size(self) -> int:
        return self.size - self.skip


@dataclass
class WtpPlan:
    inner: int
    name: str
    textures: list[Tex]
    new_size: int


@dataclass
class PairPlan:
    key: str
    dtt: tuple[str, int]
    dat: tuple[str, int]
    wtps: list[WtpPlan] = field(default_factory=list)
    dat_new: C.Replacement | None = None
    dtt_size: int = 0
    dtt_new_size: int = 0
    skipped: collections.Counter = field(default_factory=collections.Counter)
    errors: list[str] = field(default_factory=list)

    @property
    def textures(self) -> list[Tex]:
        return [t for w in self.wtps for t in w.textures if t.drop]

    @property
    def removed(self) -> int:
        return self.dtt_size - self.dtt_new_size


def _read_at(f, pos: int, n: int) -> bytes:
    f.seek(pos)
    return f.read(n)


def _dat_head(f, e: C.Entry) -> tuple[bytes, Dat]:
    first = _read_at(f, e.offset, min(e.size, 0x20))
    if first[:4] != b'DAT\0' or len(first) < 0x20:
        raise FormatError('not a DAT file')
    n, fo, eo, no, so, ho = struct.unpack_from('<6I', first, 4)
    want = min(e.size, max(fo, so) + 4 * n + 64)
    head = _read_at(f, e.offset, want)
    offs = struct.unpack_from(f'<{n}I', head, fo)
    sizes = struct.unpack_from(f'<{n}I', head, so)
    live = [o for o, s in zip(offs, sizes) if s]
    end = min(live) if live else e.size
    head = _read_at(f, e.offset, min(e.size, max(end, want)))
    return head, parse_dat(head, e.size)


def _wtp_align(offsets: list[int]) -> int:
    a = MAX_ALIGN
    for o in offsets:
        if o:
            a = min(a, _lowbit(o))
    return max(a, 16)


def plan_pair(job: tuple) -> PairPlan:
    key, dtt_src, dtt_e, dat_src, dat_e, policy, targets = job
    pp = PairPlan(key, targets[0], targets[1], dtt_size=dtt_e.size, dtt_new_size=dtt_e.size)
    try:
        with open(dat_src, 'rb') as f:
            stored = _read_at(f, dat_e.offset, dat_e.size)
        plain = C.decompress(stored) if dat_e.compressed else stored
        dat = parse_dat(plain)
        wtas = {}
        for i, nm in enumerate(dat.names):
            if nm.lower().endswith('.wta') and dat.sizes[i]:
                wtas.setdefault(nm[:-4].lower(), []).append(i)
        with open(dtt_src, 'rb') as f:
            _, dtt = _dat_head(f, dtt_e)
            new_plain = bytearray(plain)
            limit = 0
            new_sizes = {}
            for wi, nm in enumerate(dtt.names):
                if not nm.lower().endswith('.wtp') or not dtt.sizes[wi]:
                    continue
                cand = wtas.get(nm[:-4].lower(), [])
                if len(cand) != 1:
                    pp.skipped['no single matching .wta'] += 1
                    continue
                ai = cand[0]
                wta_off = dat.offsets[ai]
                wta = parse_wta(plain[wta_off:wta_off + dat.sizes[ai]])
                base = dtt_e.offset + dtt.offsets[wi]
                wtp_size = dtt.sizes[wi]
                texs = []
                bad = None
                for ti, (o, s) in enumerate(zip(wta.offsets, wta.sizes)):
                    if o + s > wtp_size:
                        bad = f'{nm}: texture {ti} runs past the end of the .wtp'
                        break
                    info = dds_info(_read_at(f, base + o, DDS_HEAD), s)
                    if isinstance(info, str):
                        if info == 'no DDS header':
                            bad = f'{nm}: texture {ti} has no DDS header at {o:#x}'
                            break
                        pp.skipped[info] += 1
                        texs.append(Tex(ti, o, s, 0, 0, 0, b''))
                        continue
                    n = drop_count(info, policy)
                    texs.append(Tex(ti, o, s, max(info.width, info.height), n, sum(info.levels[:n]),
                                    dropped_header(_read_at(f, base + o, DDS_HEAD), info, n) if n else b''))
                if bad:
                    pp.errors.append(bad)
                    continue
                order = sorted(texs, key=lambda t: t.offset)
                for a, b in zip(order, order[1:]):
                    if a.offset + a.size > b.offset:
                        pp.errors.append(f'{nm}: textures {a.index} and {b.index} overlap')
                        break
                else:
                    if not any(t.drop for t in texs):
                        continue
                    align = _wtp_align(wta.offsets)
                    pos = 0
                    for t in order:
                        pos = _align(pos, align)
                        t.new_offset = pos
                        pos += t.new_size
                    pp.wtps.append(WtpPlan(wi, nm, texs, pos))
                    new_sizes[wi] = pos
                    struct.pack_into(f'<{wta.count}I', new_plain, wta_off + wta.offs_at,
                                     *[t.new_offset for t in texs])
                    struct.pack_into(f'<{wta.count}I', new_plain, wta_off + wta.sizes_at,
                                     *[t.new_size for t in texs])
                    limit = max(limit, wta_off + dat.sizes[ai])
        if pp.errors or not pp.wtps:
            pp.wtps = []
            return pp
        _, pp.dtt_new_size = dat_layout(dtt, new_sizes)
        new_plain = bytes(new_plain)
        new_stored = C.recompress_head(stored, new_plain, limit) if dat_e.compressed else new_plain
        if len(new_stored) >= len(new_plain) or not C.inplace_safe(new_stored):
            new_stored = new_plain
        elif C.decompress(new_stored) != new_plain:
            raise FormatError('re-encoded .dat does not decode to the new data')
        pp.dat_new = C.replacement(new_stored, len(new_plain))
    except (FormatError, C.CpkError, struct.error, OSError, IndexError) as e:
        pp.errors.append(f'{type(e).__name__}: {e}')
        pp.wtps = []
    return pp


def rebuild_dtt(data: bytes, pp: PairPlan) -> bytes:
    d = parse_dat(data)
    files = {}
    for w in pp.wtps:
        src = data[d.offsets[w.inner]:d.offsets[w.inner] + d.sizes[w.inner]]
        out = bytearray(w.new_size)
        for t in w.textures:
            body = src[t.offset:t.offset + t.size]
            if t.drop:
                body = t.head + body[DDS_HEAD + t.skip:]
            out[t.new_offset:t.new_offset + len(body)] = body
        files[w.inner] = bytes(out)
    new = rebuild_dat(data, d, files)
    if len(new) != pp.dtt_new_size:
        raise FormatError(f'{pp.key}.dtt: rebuilt size {len(new)} != planned {pp.dtt_new_size}')
    return new


def check_dtt(data: bytes, pp: PairPlan) -> list[str]:
    errs = []
    d = parse_dat(data)
    for w in pp.wtps:
        if d.sizes[w.inner] != w.new_size:
            errs.append(f'{pp.key}/{w.name}: size {d.sizes[w.inner]} != {w.new_size}')
            continue
        base = d.offsets[w.inner]
        for t in w.textures:
            info = dds_info(data[base + t.new_offset:base + t.new_offset + DDS_HEAD], t.new_size)
            if isinstance(info, str) and (t.drop or info == 'no DDS header'):
                errs.append(f'{pp.key}/{w.name}: texture {t.index}: {info}')
    return errs


@dataclass
class Plan:
    cpks: dict[str, C.Cpk]
    sources: dict[str, str]
    pairs: list[PairPlan]
    skipped: collections.Counter
    errors: list[str]

    def changes(self, target: str) -> dict[int, object]:
        out: dict[int, object] = {}
        source = self.cpks[target]
        for pp in self.pairs:
            if pp.dat[0] == target and pp.dat_new is not None:
                out[pp.dat[1]] = pp.dat_new
            if pp.dtt[0] == target:
                e = source.entries[pp.dtt[1]]

                def build(pp=pp, e=e, source=source):
                    new = rebuild_dtt(source.read(e), pp)
                    return C.replacement(new, len(new))
                out[pp.dtt[1]] = build
        return out

    def removed(self, target: str) -> int:
        n = 0
        for pp in self.pairs:
            if pp.dtt[0] == target:
                n += pp.removed
            if pp.dat[0] == target and pp.dat_new is not None:
                n += self.cpks[target].entries[pp.dat[1]].size - len(pp.dat_new.data)
        return n

    def targets(self) -> list[str]:
        used = {pp.dtt[0] for pp in self.pairs} | {pp.dat[0] for pp in self.pairs}
        return [t for t in self.cpks if t in used]


def _top_dir(path: str) -> str:
    return path.split('/', 1)[0].lower()


def plan(targets: list[str], sources: dict[str, str], policy: DropPolicy, workers: int | None = None,
         progress: Progress | None = None) -> Plan:
    cpks = {t: C.Cpk.open(sources.get(t, t)) for t in targets}
    found: dict[str, dict[str, list[tuple[str, C.Entry]]]] = collections.defaultdict(lambda: {'dtt': [], 'dat': []})
    for t, c in cpks.items():
        for e in c.entries:
            stem, _, ext = e.path.lower().rpartition('.')
            if ext in ('dtt', 'dat'):
                found[stem][ext].append((t, e))
    skipped: collections.Counter = collections.Counter()
    jobs = []
    for stem, g in sorted(found.items()):
        if not g['dtt']:
            continue
        if _top_dir(stem) in SKIP_DIRS:
            skipped[f'{_top_dir(stem)}/ (left as it is)'] += 1
            continue
        if len(g['dtt']) != 1 or len(g['dat']) != 1:
            skipped['stored in several .cpk entries'] += 1
            continue
        (tt, te), (at, ae) = g['dtt'][0], g['dat'][0]
        if not te.size:
            continue
        if te.compressed:
            skipped['compressed .dtt'] += 1
            continue
        jobs.append((stem, sources.get(tt, tt), te, sources.get(at, at), ae, policy, ((tt, te.index), (at, ae.index))))
    pairs = []
    errors = []
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for i, pp in enumerate(ex.map(plan_pair, jobs, chunksize=4)):
            for k, v in pp.skipped.items():
                skipped[f'textures: {k}'] += v
            errors += [f'{pp.key}: {e}' for e in pp.errors]
            if pp.wtps:
                pairs.append(pp)
            if progress:
                progress(i + 1, len(jobs))
    if progress and not jobs:
        progress(0, 0)
    return Plan(cpks, sources, pairs, skipped, errors)


def write(p: Plan, target: str, out: str, progress: Progress | None = None) -> dict:
    return C.write(p.cpks[target], p.sources.get(target, target), out, p.changes(target), progress)


def verify(p: Plan, target: str, out: str, expect: dict, progress: Progress | None = None) -> list[str]:
    changed = set(p.changes(target))
    errs = C.verify(out, expect, deep=changed, progress=progress)
    if errs:
        return errs
    c = C.Cpk.open(out)
    with open(out, 'rb') as f:
        for pp in p.pairs:
            if pp.dtt[0] == target:
                errs += check_dtt(c.read(c.entries[pp.dtt[1]], f), pp)
            if pp.dat[0] == target and pp.dat_new is not None:
                if c.read(c.entries[pp.dat[1]], f) != pp.dat_new.data:
                    errs.append(f'{pp.key}.dat: written data differs')
            if len(errs) > 20:
                break
    return errs
