from __future__ import annotations

import collections
import os
import re
from dataclasses import dataclass, field

from ..package import uepak

PACKAGE_EXTS = ('.uasset', '.uexp', '.ubulk', '.umap', '.uptnl')
_CHUNK = re.compile(r'pakchunk(\d+)', re.I)


def pak_order(path: str) -> tuple:
    name = os.path.basename(path)
    m = _CHUNK.match(name)
    return (0, int(m.group(1)), name.lower()) if m else (1, 0, name.lower())


def group_of(path: str) -> str:
    base, ext = os.path.splitext(path)
    return base if ext.lower() in PACKAGE_EXTS else path


@dataclass
class PakDedup:
    path: str
    pak: uepak.Pak
    remove: set[str] = field(default_factory=set)
    saved_bytes: int = 0

    def saved(self) -> int:
        return self.saved_bytes

    @property
    def emptied(self) -> bool:
        return bool(self.remove) and len(self.remove) == len(list(self.pak.files()))


@dataclass
class Plan:
    paks: list[PakDedup]
    groups: int
    skipped: dict[str, int]
    kept_in: collections.Counter


def scan(paths: list[str], progress=None) -> Plan:
    paths = sorted(paths, key=pak_order)
    scans = [PakDedup(p, uepak.Pak.open(p)) for p in paths]
    holders: dict[str, dict[int, dict[str, uepak.Entry]]] = collections.defaultdict(dict)
    for i, s in enumerate(scans):
        for p, e in s.pak.files():
            holders[group_of(p)].setdefault(i, {})[p] = e
    shared = {g: h for g, h in holders.items() if len(h) > 1}
    need: dict[int, list[uepak.Entry]] = collections.defaultdict(list)
    for h in shared.values():
        for i, fl in h.items():
            need[i].extend(fl.values())
    hashes: dict[tuple[int, int], bytes] = {}
    total = sum(len(v) for v in need.values())
    done = 0
    for i, entries in need.items():
        with open(scans[i].path, 'rb') as f:
            for e in sorted(entries, key=lambda e: e.offset):
                hashes[i, e.loc] = uepak._read_hash(f, e)
                done += 1
                if progress:
                    progress(done, total)
    skipped: collections.Counter = collections.Counter()
    kept_in: collections.Counter = collections.Counter()
    groups = 0
    for g, h in shared.items():
        order = sorted(h)
        names = {frozenset(h[i]) for i in order}
        if len(names) > 1:
            skipped['the copies hold different files of the package'] += 1
            continue

        def key(i, p):
            e = h[i][p]
            return e.usize, e.method, e.stored(), hashes[i, e.loc]

        if any(hashes[i, e.loc] == bytes(20) for i in order for e in h[i].values()):
            skipped['an entry has no checksum'] += 1
            continue
        if any(len({key(i, p) for i in order}) > 1 for p in h[order[0]]):
            skipped['the copies differ'] += 1
            continue
        keep = order[0]
        groups += 1
        kept_in[os.path.basename(scans[keep].path)] += 1
        for i in order[1:]:
            s = scans[i]
            for p, e in h[i].items():
                s.remove.add(p)
                s.saved_bytes += e.head_size() + e.stored()
    return Plan(scans, groups, dict(skipped), kept_in)

