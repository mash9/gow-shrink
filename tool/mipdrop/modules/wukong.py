from __future__ import annotations

import collections
from dataclasses import dataclass, field

from ...package import uepak
from ...package.modules import wukong as wpak
from .. import ue5
from ..ue4 import PackageError

UI_DIRS = ('/UI/', '/UIDev/')
PARTS = ('.uasset', '.uexp', '.ubulk')


class TextureError(Exception):
    pass


@dataclass(frozen=True)
class Dim:
    max_dim: int


@dataclass
class TexturePlan:
    path: str
    width: int
    height: int
    drop: int
    cut: int
    saved: int
    pixel_format: str
    virtual: bool

    @property
    def max_dim(self) -> int:
        return max(self.width, self.height)


@dataclass
class PakPlan:
    path: str
    source: str
    pak: uepak.Pak
    changes: dict
    textures: list[TexturePlan]
    skipped: dict[str, int] = field(default_factory=dict)
    ui: int = 0
    split: int = 0

    @property
    def removed(self) -> int:
        return sum(t.saved for t in self.textures)


def is_ui(path: str) -> bool:
    return any(d in path for d in UI_DIRS)


def split_packages(paks: list[uepak.Pak]) -> set[str]:
    where: dict[str, dict[str, set[int]]] = collections.defaultdict(lambda: collections.defaultdict(set))
    for i, pak in enumerate(paks):
        for p, _ in pak.files():
            for ext in PARTS:
                if p.endswith(ext):
                    where[p[:-len(ext)]][ext].add(i)
    out = set()
    for base, parts in where.items():
        if '.ubulk' not in parts:
            continue
        holders = set().union(*parts.values())
        if any(parts.get(ext, set()) != holders for ext in PARTS):
            out.add(base)
    return out


def _trim(u: uepak.Entry, cut: int) -> tuple[int, int, uepak.Change | None]:
    if u.encrypted:
        raise PackageError('encrypted ubulk')
    if not u.method:
        return cut, cut, uepak.Change(cut=cut)
    k = min(cut // u.block_size, len(u.blocks) - 1)
    if k <= 0:
        return 0, 0, None
    return k * u.block_size, sum(u.blocks[:k]), uepak.Change(skip_blocks=k)


def _plan_texture(policy, ua: bytes, ux: bytes, u: uepak.Entry):
    try:
        tex = ue5.parse(ua, ux, u.usize)
    except PackageError as e:
        if str(e) != 'virtual texture':
            raise
        v = ue5.parse_virtual(ua, ux, u.usize)
        chain = [Dim(max(v.mip_dims(i))) for i in reversed(range(v.num_mips))]
        n = min(policy.count(chain), v.droppable())
        if n <= 0:
            return None
        trim, saved, change = _trim(u, sum(c.size for c in v.chunks[:n]))
        if change is None:
            return None
        d = ue5.drop_virtual(v, n, ua, ux, trim)
        err = ue5.check_virtual(d, v, n, u.usize)
        if err:
            raise TextureError(err)
        return d, change, saved, TexturePlan('', v.width, v.height, n, d.cut, saved, v.pixel_format, True)
    streamed = tex.streamed
    n = min(policy.count(list(reversed(tex.mips))), len(streamed) - 1)
    if n <= 0:
        return None
    trim, saved, change = _trim(u, sum(m.size for m in tex.mips[:n]))
    if change is None:
        return None
    d = ue5.drop(tex, n, ua, ux, trim)
    err = ue5.check(d, tex, n, u.usize)
    if err:
        raise TextureError(err)
    return d, change, saved, TexturePlan('', tex.width, tex.height, n, d.cut, saved, tex.pixel_format, False)


def plan_pak(path: str, source: str, policy, split: set[str], progress=None) -> PakPlan:
    pak = wpak.open_pak(source)
    method = uepak.slot_methods(pak.names)
    files = dict(pak.files())
    plan = PakPlan(path, source, pak, {}, [])
    bulks = [k for k in files if k.endswith('.ubulk')]
    with open(source, 'rb') as f:
        for i, k in enumerate(bulks):
            if progress:
                progress(i + 1, len(bulks))
            base = k[:-6]
            a, x, u = files.get(base + '.uasset'), files.get(base + '.uexp'), files[k]
            if a is None or x is None:
                continue
            ua = uepak.read_entry(f, a, method)
            try:
                s = ue5.read_summary(ua)
            except PackageError:
                continue
            if [e.cls for e in s.exports] != list(ue5.TEXTURE_CLASSES):
                continue
            if is_ui(base):
                plan.ui += 1
                continue
            if base in split:
                plan.split += 1
                continue
            ux = uepak.read_entry(f, x, method)
            try:
                got = _plan_texture(policy, ua, ux, u)
            except PackageError as e:
                reason = str(e)
                plan.skipped[reason] = plan.skipped.get(reason, 0) + 1
                continue
            except TextureError as e:
                raise TextureError(f'{base}: {e}') from None
            if got is None:
                continue
            d, change, saved, tp = got
            plan.changes[a.loc] = uepak.Change(data=d.uasset)
            plan.changes[x.loc] = uepak.Change(data=d.uexp)
            plan.changes[u.loc] = change
            tp.path = base
            plan.textures.append(tp)
    return plan
