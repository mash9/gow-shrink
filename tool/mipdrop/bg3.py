from __future__ import annotations

import collections
import os
import random
import threading
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field

import lz4.block

from ..package import fastlz, granite, lsf, lspk
from ..texpack import DropPolicy
from . import dds

VT_PAK = 'VirtualTextures.pak'
DDS_PAK = 'Textures.pak'
PAKS = (VT_PAK, DDS_PAK)
REPACK = {VT_PAK: ('.gtp',), DDS_PAK: ('.dds',)}
REPACK_KINDS = ('gtp', 'dds')
TILE_LEVEL = 12
BANK_PAKS = ('Shared.pak', 'Gustav.pak', 'GustavX.pak', 'Engine.pak')
VT_DIR = 'generated/public/virtualtextures/'
DDS_EXT = '.dds'
HEAD_BYTES = dds.HEAD + dds.DX10_HEAD
MIN_GAIN = 0.01
SAMPLES = 96
FormatError = granite.GraniteError
PAK_ERRORS = (lspk.PakError, granite.GraniteError, lsf.LsfError, fastlz.FastLzError)


@dataclass(frozen=True)
class _Level:
    max_dim: int


def _chain(m: int, levels: int) -> list[_Level]:
    n = max(1, min(levels, m.bit_length()))
    return [_Level(max(1, m >> k)) for k in range(n)][::-1]


def drop_count(t: granite.Texture, levels: int, policy: DropPolicy) -> int:
    return policy.count(_chain(max(t.width, t.height), levels))


def _bucket(m: int) -> int:
    return 1 << (m - 1).bit_length()


def tile_sets(pak: lspk.Pak) -> list[lspk.Entry]:
    return [e for e in pak.entries if e.name.lower().startswith(VT_DIR) and e.name.lower().endswith(granite.GTS_EXT)]


def _page_entry(pak: lspk.Pak, gts: lspk.Entry, pf: granite.PageFile) -> lspk.Entry:
    name = gts.name.rsplit('/', 1)[0] + '/' + pf.name
    e = pak.entry(name)
    if e is None:
        raise FormatError(f'{os.path.basename(gts.name)}: page file {pf.name} is not in the package')
    return e


def _layout(pak: lspk.Pak, e: lspk.Entry, ts: granite.TileSet, pf: granite.PageFile, handles: dict):
    if e.length != pf.pages * ts.page_size:
        raise FormatError(f'{pf.name}: {e.length} bytes, the tile set lists {pf.pages} pages of {ts.page_size}')
    if e.method:
        data = pak.read(e, handles)

        def read(o: int, n: int) -> bytes:
            return data[o:o + n]
    else:
        def read(o: int, n: int) -> bytes:
            return pak.read_range(e, o, n, handles)
    head = read(0, granite.GTP_HEADER)
    granite.gtp_header(head, pf.name)
    if head[8:24] != pf.guid:
        raise FormatError(f'{pf.name}: GUID does not match the tile set')
    return granite.page_layout(read, ts.page_size, pf.pages, e.length)


@dataclass
class SetPlan:
    entry: lspk.Entry
    ts: granite.TileSet
    drops: list[int]
    shrink: granite.Shrink
    where: dict[int, tuple[int, int, int]]
    page_files: list[tuple[granite.PageFile, int]]
    changed: dict[str, list[int]]
    removed: list[str]
    before: int
    after: int

    @property
    def name(self) -> str:
        return os.path.basename(self.entry.name)


@dataclass
class _Plan:
    target: str
    pak: lspk.Pak
    errors: list[str] = field(default_factory=list)
    skipped: collections.Counter = field(default_factory=collections.Counter)
    resolutions: collections.Counter = field(default_factory=collections.Counter)
    workers: int = 1

    @property
    def source(self) -> str:
        return self.pak.path

    def close(self) -> None:
        pass

    def _estimate(self, new: dict[str, int | None]) -> int:
        size = lspk.HEADER.size + self.pak.tail_size
        for e in self.pak.entries:
            n = new.get(e.name.lower(), e.size)
            if n is not None:
                size += n + lspk.ALIGN // 2
        return size


@dataclass
class Plan(_Plan):
    policy: DropPolicy = field(default_factory=DropPolicy)
    sets: list[SetPlan] = field(default_factory=list)

    @property
    def texture_count(self) -> int:
        return sum(1 for s in self.sets for d in s.drops if d)

    @property
    def what(self) -> str:
        return f'textures in {len(self.sets)} tile sets'

    def changes(self) -> bool:
        return any(s.changed or s.removed for s in self.sets)

    def estimate(self) -> int:
        new: dict[str, int | None] = {}
        for s in self.sets:
            d = s.entry.name.rsplit('/', 1)[0].lower() + '/'
            for n in s.removed:
                new[d + n.lower()] = None
            for pf, pages in s.page_files:
                e = _page_entry(self.pak, s.entry, pf)
                new[d + pf.name.lower()] = e.size if pages == pf.pages else \
                    round(e.size * pages / pf.pages) if e.method else pages * s.ts.page_size
        return self._estimate(new)

    def rows(self, fmt) -> list[str]:
        return [f'{s.name}: {sum(1 for d in s.drops if d)} of {len(s.ts.textures)} textures, '
                f'{s.shrink.removed_tiles} of {len(s.ts.flat)} tiles, {len(s.removed)} of {len(s.ts.page_files)} '
                f'page files removed, {fmt(s.before)} -> {fmt(s.after)}' for s in self.sets]

    def replacements(self, handles: dict) -> dict:
        out: dict = {}
        for s in self.sets:
            if not (s.changed or s.removed):
                continue
            base = s.entry.name.rsplit('/', 1)[0] + '/'
            out[s.entry.name] = _gts_maker(s)
            for name, tiles in s.changed.items():
                out[base + name] = _gtp_maker(self.pak, s, name, tiles, handles)
            for name in s.removed:
                out[base + name] = None
        return out


def _plan_set(pak: lspk.Pak, e: lspk.Entry, policy: DropPolicy, handles: dict, pl: Plan) -> SetPlan:
    ts = granite.TileSet(pak.read(e, handles), os.path.basename(e.name))
    errs = ts.check()
    if errs:
        raise FormatError(f'{ts.name}: ' + '; '.join(errs[:3]))
    drops = [drop_count(t, len(ts.levels), policy) for t in ts.textures]
    for t, d in zip(ts.textures, drops):
        m = max(t.width, t.height)
        if d:
            pl.resolutions[(_bucket(m), max(1, _bucket(m) >> d))] += 1
        elif m <= 1:
            pl.skipped['virtual textures of 1x1 pixel have no lower level'] += 1
        else:
            pl.skipped['virtual textures kept at full size by the removal options'] += 1
    sh = granite.shrink(ts, ts.level_drops(drops))
    kept = set(sh.keep)
    by_file: dict[int, list[int]] = collections.defaultdict(list)
    for i, (pf, page, chunk, _, _) in enumerate(ts.flat):
        by_file[pf].append(i)
    where: dict[int, tuple[int, int, int]] = {}
    page_files: list[tuple[granite.PageFile, int]] = []
    changed: dict[str, list[int]] = {}
    removed: list[str] = []
    before = after = 0
    for k, pf in enumerate(ts.page_files):
        tiles = sorted(by_file.get(k, []), key=lambda i: ts.flat[i][1:3])
        ent = _page_entry(pak, e, pf)
        before += ent.size
        left = [i for i in tiles if i in kept]
        if not left:
            removed.append(pf.name)
            continue
        idx = len(page_files)
        if len(left) == len(tiles):
            for i in left:
                where[i] = (idx, ts.flat[i][1], ts.flat[i][2])
            page_files.append((pf, pf.pages))
            after += ent.size
            continue
        lay = _layout(pak, ent, ts, pf, handles)
        sizes = []
        for i in left:
            _, page, chunk, _, _ = ts.flat[i]
            if page >= len(lay) or chunk >= len(lay[page]):
                raise FormatError(f'{pf.name}: tile {i} points at a chunk the page file does not have')
            sizes.append(lay[page][chunk][1])
        places = granite.pack(sizes, ts.page_size)
        for i, (page, chunk) in zip(left, places):
            where[i] = (idx, page, chunk)
        pages = places[-1][0] + 1
        page_files.append((pf, pages))
        changed[pf.name] = left
        after += round(ent.size * pages / pf.pages) if ent.method else pages * ts.page_size
    return SetPlan(e, ts, drops, sh, where, page_files, changed, removed, before, after)


def _plan_vt(target: str, pak: lspk.Pak, policy: DropPolicy, progress=None) -> Plan:
    pl = Plan(target, pak, policy=policy)
    sets = tile_sets(pak)
    if not sets:
        raise FormatError(f'{os.path.basename(pak.path)}: no virtual texture tile sets')
    handles: dict = {}
    try:
        for n, e in enumerate(sets):
            try:
                pl.sets.append(_plan_set(pak, e, policy, handles, pl))
            except PAK_ERRORS as ex:
                pl.errors.append(str(ex))
            if progress:
                progress(n + 1, len(sets))
    finally:
        lspk.close_all(handles)
    return pl


def _gtp_maker(pak: lspk.Pak, s: SetPlan, name: str, tiles: list[int], handles: dict):
    def make() -> bytes:
        k = next(i for i, pf in enumerate(s.ts.page_files) if pf.name == name)
        pf = s.ts.page_files[k]
        e = _page_entry(pak, s.entry, pf)
        data = pak.read(e, handles)
        head = granite.gtp_header(data, name)
        lay = granite.page_layout(lambda o, n: data[o:o + n], s.ts.page_size, pf.pages, len(data))
        chunks = []
        for i in tiles:
            _, page, chunk, _, _ = s.ts.flat[i]
            o, n = lay[page][chunk]
            chunks.append(data[o:o + n])
        out = granite.build_gtp(head, chunks, s.ts.page_size)
        pages = len(out) // s.ts.page_size
        new = granite.page_layout(lambda o, n: out[o:o + n], s.ts.page_size, pages, len(out))
        for i, c in zip(tiles, chunks):
            _, page, chunk = s.where[i]
            o, n = new[page][chunk]
            if out[o:o + n] != c:
                raise FormatError(f'{name}: rebuilt page file does not hold tile {i} where the tile set says')
        if sum(len(p) for p in new) != len(tiles):
            raise FormatError(f'{name}: rebuilt page file has {sum(len(p) for p in new)} chunks, expected {len(tiles)}')
        return out
    return make


def _gts_maker(s: SetPlan):
    def make() -> bytes:
        out = granite.write_gts(s.ts, s.shrink, s.where, s.page_files)
        ts = granite.TileSet(out, s.name)
        errs = ts.check()
        if errs:
            raise FormatError(f'{s.name}: rebuilt tile set is inconsistent: ' + '; '.join(errs[:3]))
        if ts.textures != s.ts.textures or len(ts.flat) != len(s.shrink.keep):
            raise FormatError(f'{s.name}: rebuilt tile set does not match the plan')
        return out
    return make


def texture_banks(data_dir: str, progress=None) -> dict[str, bool]:
    out: dict[str, bool] = {}
    paks = [p for p in (os.path.join(data_dir, n) for n in BANK_PAKS) if os.path.isfile(p)]
    if not paks:
        raise FormatError(f'{data_dir}: none of {", ".join(BANK_PAKS)} is there to read the texture resources from')
    for n, path in enumerate(paks):
        pak = lspk.Pak.open(path)
        handles: dict = {}
        try:
            for e in pak.entries:
                low = e.name.lower()
                if not low.endswith('.lsf') or '/content/' not in low:
                    continue
                raw = pak.read(e, handles)
                if b'TextureBank' not in raw or (lsf.version(raw) or 0) < 6:
                    continue
                try:
                    nodes = lsf.read(raw)
                except lsf.LsfError as x:
                    raise lsf.LsfError(f'{e.name}: {x}')
                for node in nodes:
                    if node.name != 'Resource' or 'SourceFile' not in node.attrs or 'Width' not in node.attrs:
                        continue
                    src = node.str('SourceFile').replace('\\', '/').lower()
                    streamed = bool(node.int('Streaming')) if 'Streaming' in node.attrs else True
                    out[src] = out.get(src, True) and streamed
        finally:
            lspk.close_all(handles)
        if progress:
            progress(n + 1, len(paks))
    return out


@dataclass
class DdsPlan(_Plan):
    policy: DropPolicy = field(default_factory=DropPolicy)
    items: list[tuple[lspk.Entry, dds.Info, int]] = field(default_factory=list)
    total: int = 0

    @property
    def texture_count(self) -> int:
        return len(self.items)

    @property
    def what(self) -> str:
        return 'textures'

    def changes(self) -> bool:
        return bool(self.items)

    def _new_size(self, e: lspk.Entry, d: dds.Info, n: int) -> int:
        cut = sum(d.levels[:n])
        return max(1, round(e.size * (e.length - cut) / e.length))

    def estimate(self) -> int:
        return self._estimate({e.name.lower(): self._new_size(e, d, n) for e, d, n in self.items})

    def rows(self, fmt) -> list[str]:
        before = sum(e.size for e, _, _ in self.items)
        after = sum(self._new_size(e, d, n) for e, d, n in self.items)
        return [f'{len(self.items)} of {self.total} textures shrunk, {fmt(before)} -> about {fmt(after)}']

    def replacements(self, handles: dict) -> dict:
        return {e.name: _dds_maker(self.pak, e, d, n, handles) for e, d, n in self.items}


def _dds_maker(pak: lspk.Pak, e: lspk.Entry, d: dds.Info, n: int, handles: dict):
    def make() -> bytes:
        raw = pak.read(e, handles)
        now = dds.info(raw)
        if now != d:
            raise lspk.PakError(f'{e.name}: DDS header changed since the plan was made')
        out = dds.drop(raw, d, n)
        got = dds.info(out)
        if isinstance(got, str) or got.mips != d.mips - n or got.max_dim != max(1, d.max_dim >> n):
            raise lspk.PakError(f'{e.name}: rebuilt DDS does not check out ({got})')
        return out
    return make


def _plan_dds(target: str, pak: lspk.Pak, policy: DropPolicy, progress=None) -> DdsPlan:
    pl = DdsPlan(target, pak, policy=policy)
    banks = texture_banks(os.path.dirname(target))
    ents = [e for e in pak.entries if e.name.lower().endswith(DDS_EXT)]
    pl.total = len(ents)
    handles: dict = {}
    try:
        for k, e in enumerate(ents):
            streamed = banks.get(e.name.lower())
            if streamed is None:
                pl.skipped['textures not listed by a texture resource'] += 1
                continue
            if not streamed:
                pl.skipped['textures that are not streamed'] += 1
                continue
            try:
                d = dds.info(pak.read_head(e, HEAD_BYTES, handles), e.length)
            except lspk.PakError as x:
                pl.errors.append(str(x))
                continue
            if isinstance(d, str):
                pl.skipped[f'textures skipped: {d}'] += 1
                continue
            n = policy.count(_chain(d.max_dim, d.mips))
            if not n:
                pl.skipped['textures kept at full size by the removal options' if d.mips > 1
                           else 'textures without lower mip levels'] += 1
                continue
            pl.items.append((e, d, n))
            pl.resolutions[(_bucket(d.max_dim), max(1, _bucket(d.max_dim) >> n))] += 1
            if progress and k % 200 == 0:
                progress(k, len(ents))
    finally:
        lspk.close_all(handles)
    if progress:
        progress(len(ents), len(ents))
    return pl


def plan(target: str, source: str, policy: DropPolicy, progress=None):
    pak = lspk.Pak.open(source)
    if os.path.basename(target).lower() == VT_PAK.lower():
        return _plan_vt(target, pak, policy, progress)
    if os.path.basename(target).lower() == DDS_PAK.lower():
        return _plan_dds(target, pak, policy, progress)
    raise FormatError(f'{os.path.basename(target)}: no textures to shrink in this package')


@dataclass
class RepackPlan(_Plan):
    method: int = lspk.METHOD_ZSTD
    items: list[lspk.Entry] = field(default_factory=list)
    ratio: float = 1.0

    @property
    def texture_count(self) -> int:
        return len(self.items)

    @property
    def what(self) -> str:
        return 'entries to compress'

    def changes(self) -> bool:
        return bool(self.items)

    def estimate(self) -> int:
        return self._estimate({e.name.lower(): round(e.size * self.ratio) for e in self.items})

    def rows(self, fmt) -> list[str]:
        kinds = collections.Counter(os.path.splitext(e.name)[1].lower() for e in self.items)
        size = sum(e.size for e in self.items)
        return [', '.join(f'{n} {k}' for k, n in sorted(kinds.items())) +
                f' ({fmt(size)}), about {self.ratio * 100:.0f} % of their current size afterwards (estimated from samples)']

    def replacements(self, handles: dict) -> dict:
        return {e.name: _repack_maker(self.pak, e, self.method, handles) for e in self.items}


def _repack_maker(pak: lspk.Pak, e: lspk.Entry, method: int, handles: dict):
    def make() -> lspk.Stored:
        raw = pak.read_raw(e, handles)
        data = lspk.decode(e, raw)
        blob = lspk.compress(method, data)
        if len(blob) > e.size * (1 - MIN_GAIN):
            return lspk.Stored(raw, e.flags, e.usize)
        probe = lspk.Entry(e.name, 0, 0, method | lspk.LEVEL_MAX, len(blob), len(data))
        if lspk.decode(probe, blob) != data:
            raise lspk.PakError(f'{e.name}: compressed data does not decompress to the original')
        return lspk.Stored(blob, method | lspk.LEVEL_MAX, len(data))
    return make


def recode_chunks(chunks: list[bytes]) -> list[bytes]:
    out = []
    for c in chunks:
        codec, param, size = granite.CHUNK.unpack_from(c)
        if codec != granite.CODEC_BC:
            out.append(c)
            continue
        raw = fastlz.decompress(c[granite.CHUNK.size:granite.CHUNK.size + size])
        new = lz4.block.compress(raw, mode='high_compression', compression=TILE_LEVEL, store_size=False)
        if lz4.block.decompress(new, uncompressed_size=len(raw)) != raw:
            raise FormatError('a recompressed tile does not decompress to the original')
        out.append(granite.CHUNK.pack(codec, param, len(new)) + new)
    return out


@dataclass
class TileSetRecode:
    entry: lspk.Entry
    ts: granite.TileSet
    files: list[lspk.Entry]
    tiles: list[list[int]]
    where: list = field(default_factory=list)
    pages: list = field(default_factory=list)
    max_chunk: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def name(self) -> str:
        return os.path.basename(self.entry.name)


@dataclass
class TilePlan(_Plan):
    sets: list[TileSetRecode] = field(default_factory=list)
    ratio: float = 1.0
    pool: ProcessPoolExecutor | None = None

    @property
    def texture_count(self) -> int:
        return sum(len(s.ts.flat) for s in self.sets)

    @property
    def what(self) -> str:
        return f'tiles in {len(self.sets)} tile sets'

    def changes(self) -> bool:
        return bool(self.sets)

    def estimate(self) -> int:
        return self._estimate({e.name.lower(): round(e.size * self.ratio) for s in self.sets for e in s.files})

    def rows(self, fmt) -> list[str]:
        if not self.sets:
            return []
        size = sum(e.size for s in self.sets for e in s.files)
        return [f'{sum(len(s.files) for s in self.sets)} page files ({fmt(size)}): tiles recompressed from '
                f'{"/".join(granite.FASTLZ)} to {"/".join(granite.LZ4)}, about {self.ratio * 100:.0f} % of their '
                f'current size afterwards (estimated from samples)']

    def replacements(self, handles: dict) -> dict:
        if self.workers > 1 and self.pool is None:
            self.pool = ProcessPoolExecutor(self.workers)
        out: dict = {}
        for s in self.sets:
            s.where = [None] * len(s.ts.flat)
            s.pages = [None] * len(s.ts.page_files)
            s.max_chunk = 0
            for k, e in enumerate(s.files):
                out[e.name] = _tile_maker(self, s, k, handles)
            out[s.entry.name] = lspk.Late(_relocate_maker(s))
        return out

    def close(self) -> None:
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)
            self.pool = None


def _tile_maker(pl: TilePlan, s: TileSetRecode, k: int, handles: dict):
    def make() -> lspk.Stored:
        pf = s.ts.page_files[k]
        data = pl.pak.read(s.files[k], handles)
        if not s.tiles[k]:
            with s.lock:
                s.pages[k] = pf.pages
            return lspk.Stored(data, 0, 0)
        head = granite.gtp_header(data, pf.name)
        if head[8:24] != pf.guid:
            raise FormatError(f'{pf.name}: GUID does not match the tile set')
        lay = granite.page_layout(lambda o, n: data[o:o + n], s.ts.page_size, pf.pages, len(data))
        if sum(len(p) for p in lay) != len(s.tiles[k]):
            raise FormatError(f'{pf.name}: {sum(len(p) for p in lay)} chunks, the tile set uses {len(s.tiles[k])}')
        chunks = []
        for i in s.tiles[k]:
            _, page, chunk, _, _ = s.ts.flat[i]
            o, n = lay[page][chunk]
            chunks.append(data[o:o + n])
        new = pl.pool.submit(recode_chunks, chunks).result() if pl.pool is not None else recode_chunks(chunks)
        out = granite.build_gtp(head, new, s.ts.page_size)
        places = granite.pack([len(c) for c in new], s.ts.page_size)
        with s.lock:
            for i, (page, chunk) in zip(s.tiles[k], places):
                s.where[i] = (k, page, chunk)
            s.pages[k] = len(out) // s.ts.page_size
            s.max_chunk = max([s.max_chunk] + [len(c) for c in new])
        return lspk.Stored(out, 0, 0)
    return make


def _relocate_maker(s: TileSetRecode):
    def make() -> lspk.Stored:
        if any(w is None for w in s.where) or any(p is None for p in s.pages):
            raise FormatError(f'{s.name}: not every page file was recompressed before the tile set')
        out = granite.relocate_gts(s.ts, s.where, s.pages, granite.LZ4, s.max_chunk)
        ts = granite.TileSet(out, s.name)
        errs = ts.check()
        if errs:
            raise FormatError(f'{s.name}: rebuilt tile set is inconsistent: ' + '; '.join(errs[:3]))
        if ts.textures != s.ts.textures or ts.coders() != {granite.LZ4}:
            raise FormatError(f'{s.name}: rebuilt tile set does not match the plan')
        return lspk.Stored(out, 0, 0)
    return make


def _plan_tiles(target: str, pak: lspk.Pak, progress=None) -> TilePlan:
    pl = TilePlan(target, pak)
    sets = tile_sets(pak)
    if not sets:
        raise FormatError(f'{os.path.basename(pak.path)}: no virtual texture tile sets')
    handles: dict = {}
    try:
        for e in sets:
            try:
                ts = granite.TileSet(pak.read(e, handles), os.path.basename(e.name))
                errs = ts.check()
                if errs:
                    raise FormatError(f'{ts.name}: ' + '; '.join(errs[:3]))
                coders = ts.coders()
                if coders == {granite.LZ4}:
                    pl.skipped['tile sets already use LZ4 tiles'] += 1
                    continue
                if coders != {granite.FASTLZ}:
                    raise FormatError(f'{ts.name}: tile compression {sorted(coders)} is not supported')
                tiles: list[list[int]] = [[] for _ in ts.page_files]
                for i, f in enumerate(ts.flat):
                    tiles[f[0]].append(i)
                for t in tiles:
                    t.sort(key=lambda i: ts.flat[i][1:3])
                files = [_page_entry(pak, e, pf) for pf in ts.page_files]
                pl.sets.append(TileSetRecode(e, ts, files, tiles))
            except PAK_ERRORS as ex:
                pl.errors.append(str(ex))
        pool = [(s, k) for s in pl.sets for k in range(len(s.files))]
        rng = random.Random(len(pool))
        sample = rng.choices(pool, weights=[s.files[k].size or 1 for s, k in pool], k=SAMPLES) if pool else []
        before = after = 0
        for n, (s, k) in enumerate(sample):
            pf = s.ts.page_files[k]
            e = s.files[k]
            lay = _layout(pak, e, s.ts, pf, handles)
            chunks = [c for page in lay for c in page]
            o, size = chunks[rng.randrange(len(chunks))]
            c = pak.read_range(e, o, size, handles) if not e.method else pak.read(e, handles)[o:o + size]
            before += len(c)
            after += len(recode_chunks([c])[0])
            if progress:
                progress(n + 1, len(sample))
    finally:
        lspk.close_all(handles)
    pl.ratio = after / before if before else 1.0
    return pl


def plan_repack(target: str, source: str, method: int, kinds: tuple[str, ...], progress=None):
    pak = lspk.Pak.open(source)
    if os.path.basename(target).lower() == VT_PAK.lower():
        return _plan_tiles(target, pak, progress)
    exts = tuple(x for x in REPACK.get(os.path.basename(target), ()) if x[1:] in kinds)
    pl = RepackPlan(target, pak, method=method)
    for e in pak.entries:
        if not e.name.lower().endswith(exts):
            continue
        if e.method == method:
            pl.skipped[f'{os.path.splitext(e.name)[1].lower()} entries already use this compression'] += 1
            continue
        pl.items.append(e)
    rng = random.Random(len(pl.items))
    sample = rng.choices(pl.items, weights=[e.size or 1 for e in pl.items], k=SAMPLES) if pl.items else []
    handles: dict = {}
    ratios = []
    try:
        for k, e in enumerate(sample):
            data = pak.read(e, handles)
            new = len(lspk.compress(method, data))
            ratios.append(new / e.size if e.size and new <= e.size * (1 - MIN_GAIN) else 1.0)
            if progress:
                progress(k + 1, len(sample))
    finally:
        lspk.close_all(handles)
    pl.ratio = sum(ratios) / len(ratios) if ratios else 1.0
    return pl


@dataclass
class Check:
    sets: int = 0
    textures: int = 0
    page_files: int = 0
    tiles: int = 0
    entries: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.sets:
            return (f'{self.sets} tile sets with {self.textures} textures, {self.tiles} tiles in {self.page_files} '
                    f'page files match their page tables')
        return f'{self.entries} compressed entries decompress to their size'


def _check_vt(pak: lspk.Pak, out: Check, progress=None) -> None:
    sets = tile_sets(pak)
    listed = set()
    handles: dict = {}
    try:
        for n, e in enumerate(sets):
            try:
                ts = granite.TileSet(pak.read(e, handles), os.path.basename(e.name))
                errs = ts.check()
                if errs:
                    out.errors += [f'{ts.name}: {x}' for x in errs[:5]]
                    continue
                by_file = collections.Counter(f[0] for f in ts.flat)
                lays = []
                for k, pf in enumerate(ts.page_files):
                    ent = _page_entry(pak, e, pf)
                    listed.add(ent.name.lower())
                    lay = _layout(pak, ent, ts, pf, handles)
                    lays.append(lay)
                    if sum(len(p) for p in lay) != by_file.get(k, 0):
                        out.errors.append(f'{pf.name}: {sum(len(p) for p in lay)} chunks, the tile set uses '
                                          f'{by_file.get(k, 0)}')
                for i, (k, page, chunk, _, _) in enumerate(ts.flat):
                    if page >= len(lays[k]) or chunk >= len(lays[k][page]):
                        out.errors.append(f'{ts.name}: tile {i} points at chunk {chunk} of page {page} in '
                                          f'{ts.page_files[k].name}, which does not exist')
                        break
                out.sets += 1
                out.textures += len(ts.textures)
                out.page_files += len(ts.page_files)
                out.tiles += len(ts.flat)
            except PAK_ERRORS as ex:
                out.errors.append(str(ex))
            if progress:
                progress(n + 1, len(sets))
    finally:
        lspk.close_all(handles)
    orphans = [x.name for x in pak.entries if x.name.lower().startswith(VT_DIR)
               and x.name.lower().endswith(granite.GTP_EXT) and x.name.lower() not in listed]
    if orphans and not out.errors:
        out.errors.append(f'{len(orphans)} page files are not listed by any tile set, e.g. {orphans[0]}')
    coders = set()
    for e in sets:
        try:
            coders |= granite.TileSet(pak.read(e), os.path.basename(e.name)).coders()
        except PAK_ERRORS:
            pass
    if len(coders) > 1:
        out.errors.append(f'tile sets use different tile compression: {sorted(coders)}')
    packed = [x.name for x in pak.entries if x.method and x.name.lower().startswith(VT_DIR)
              and x.name.lower().endswith((granite.GTS_EXT, granite.GTP_EXT))]
    if packed:
        out.errors.append(f'{len(packed)} tile sets or page files are compressed, e.g. {packed[0]}; the game reads '
                          f'them only uncompressed, so restore the package from the backup of repack')


def _check_entries(pak: lspk.Pak, out: Check, progress=None) -> None:
    ents = [e for e in pak.entries if e.method]
    handles: dict = {}
    try:
        for k, e in enumerate(ents):
            try:
                pak.read(e, handles)
                out.entries += 1
            except Exception as ex:
                out.errors.append(f'{e.name}: {type(ex).__name__}: {ex}')
                if len(out.errors) > 20:
                    break
            if progress and k % 500 == 0:
                progress(k, len(ents))
    finally:
        lspk.close_all(handles)
    if progress:
        progress(len(ents), len(ents))


def check(pak: lspk.Pak, progress=None) -> Check:
    out = Check()
    if tile_sets(pak):
        _check_vt(pak, out, progress)
    else:
        _check_entries(pak, out, progress)
    return out
