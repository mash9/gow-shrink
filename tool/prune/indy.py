from __future__ import annotations

import collections
import os
import re
from dataclasses import dataclass, field
from typing import Callable

from ..mipdrop.indy import find_root, resource_files
from ..package import idcl

Progress = Callable[[int, int], None]

GROUP = re.compile(r'(.*?)(?:_patch(\d+))?_pc\.resources$')
LIPSYNC_TYPE = 'rs_emb_sfile'
LIPSYNC_MARK = '.rts#'
LIPSYNC_CODES = {
    'german': '195',
    'english': '197',
    'spanish(spain)': '198',
    'spanish(mexico)': '199',
    'french': '19c',
    'italian': '1a0',
    'japanese': '1a1',
    'polish': '1a6',
    'portuguese(brazil)': '1a7',
}

@dataclass
class FilePlan:
    path: str
    source: str
    rel: str
    size: int
    empty: set[int] = field(default_factory=set)
    after: int = 0
    layout: idcl.Layout | None = None

    @property
    def saved(self) -> int:
        return self.size - self.after


@dataclass
class Plan:
    root: str
    files: list[FilePlan]
    entries: int = 0
    errors: list[str] = field(default_factory=list)

    def targets(self) -> list[FilePlan]:
        return [f for f in self.files if f.empty or f.source != f.path]

    @property
    def saved(self) -> int:
        return sum(f.saved for f in self.files)


def _group(path: str) -> tuple[str, str, int]:
    m = GROUP.match(os.path.basename(path))
    if not m:
        return os.path.dirname(path), os.path.basename(path), 0
    return os.path.dirname(path), m.group(1), int(m.group(2) or 0)


def _finish(root: str, sources: dict[str, str], empties: dict[str, set[int]], errors: list[str]) -> Plan:
    pl = Plan(root, [], errors=errors)
    for p in resource_files(root):
        src = sources.get(p, p)
        empty = empties.get(p, set())
        try:
            lay = idcl.layout(src)
        except (idcl.IdclError, OSError) as e:
            pl.errors.append(str(e))
            continue
        fp = FilePlan(p, src, os.path.relpath(p, root), lay.size, empty, lay.size, lay)
        if empty or src != p:
            fp.after = idcl.new_size(lay, empty)
        pl.entries += len(empty)
        pl.files.append(fp)
    return pl


def superseded(root: str, sources: dict[str, str], progress: Progress | None = None) -> Plan:
    groups: dict[tuple[str, str], list[tuple[int, str]]] = collections.defaultdict(list)
    files = resource_files(root)
    for p in files:
        d, b, n = _group(p)
        groups[(d, b)].append((n, p))
    empties: dict[str, set[int]] = {}
    errors: list[str] = []
    done = 0
    for members in groups.values():
        later: set[tuple[str, str, int]] = set()
        for _, p in sorted(members, reverse=True):
            try:
                c = idcl.read(sources.get(p, p))
            except (idcl.IdclError, OSError) as e:
                errors.append(str(e))
                continue
            mine = {e.index for e in c.entries if e.size and (e.type, e.name, e.variation) in later}
            later |= {(e.type, e.name, e.variation) for e in c.entries}
            if mine:
                empties[p] = mine
            done += 1
            if progress:
                progress(done, len(files))
    return _finish(root, sources, empties, errors)


def lipsync(root: str, keep: set[str], sources: dict[str, str], progress: Progress | None = None) -> Plan:
    codes = {LIPSYNC_CODES[k] for k in keep if k in LIPSYNC_CODES}
    empties: dict[str, set[int]] = {}
    errors: list[str] = []
    files = resource_files(root)
    for k, p in enumerate(files):
        try:
            c = idcl.read(sources.get(p, p), {LIPSYNC_TYPE})
        except (idcl.IdclError, OSError) as e:
            errors.append(str(e))
            continue
        mine = set()
        for e in c.entries:
            if LIPSYNC_MARK not in e.name or not e.size:
                continue
            if e.name.rsplit('#', 1)[1] not in codes:
                mine.add(e.index)
        if mine:
            empties[p] = mine
        if progress:
            progress(k + 1, len(files))
    return _finish(root, sources, empties, errors)


@dataclass
class Result:
    path: str
    size: int
    errors: list[str]


def write(pl: Plan, outs: dict[str, str], progress: Progress | None = None) -> list[Result]:
    work = pl.targets()
    total = sum(f.after for f in work)
    base = 0
    results = []
    for f in work:
        def step(done: int, _total: int, base=base) -> None:
            if progress:
                progress(base + done, total)
        try:
            w = idcl.rewrite(f.layout, f.source, outs[f.path], f.empty, step)
            errs = idcl.verify(w, f.layout, f.empty)
            results.append(Result(f.path, w.size, errs))
        except (idcl.IdclError, OSError) as x:
            results.append(Result(f.path, 0, [f'{f.rel}: {type(x).__name__}: {x}']))
        base += f.after
        if results[-1].errors:
            break
    return results
