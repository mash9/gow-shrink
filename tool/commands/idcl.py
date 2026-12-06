from __future__ import annotations

import importlib
import os

from .. import cli as base
from .replace import Run

RESOURCE_MODULES = {'indy': 'tool.prune.indy'}


def _module(game: str):
    name = RESOURCE_MODULES.get(game)
    if name is None:
        raise SystemExit(f'{base.GAMES[game]}: no module for its .resources files')
    return importlib.import_module(name)


def _root(mod, path: str, game: str) -> str:
    root = mod.find_root(path, base.GAME_EXE[game])
    if root is None:
        raise SystemExit(f'give the {base.GAMES[game]} folder (the one with {base.GAME_EXE[game]})')
    return root


def _sources(backup: str | None, root: str, paths: list[str]) -> dict[str, str]:
    out = {}
    if backup:
        for p in paths:
            b = os.path.join(backup, os.path.relpath(p, root))
            if os.path.isfile(b):
                out[p] = b
    return out


def _report(pl, what: str) -> None:
    changed = [f for f in pl.files if f.empty]
    backed = sum(1 for f in pl.files if f.source != f.path)
    note = f'; {backed} of them start from the backup' if backed else ''
    print(f'{pl.entries} {what} in {len(changed)} of {len(pl.files)} .resources files, '
          f'saves about {base.fmt_size(pl.saved).strip()}{note}')
    for e in pl.errors[:20]:
        print(f'  [FAIL] {e}')


def _apply(args, pl, record: dict) -> int:
    if pl.errors:
        print('[FAIL] the files above could not be read; nothing was written')
        return 1
    work = pl.targets()
    if args.dry_run or not work:
        if not work:
            print('nothing to change')
        return 0
    mod = _module(args.game)
    targets = [f.path for f in work]
    run = Run(args, pl.root, targets, {f.path: f.after for f in work}, record, root=pl.root)
    try:
        results = mod.write(pl, run.outs, progress=base.Progress('writing .resources files'))
        errs = [e for r in results for e in r.errors]
        if len(results) != len(work) and not errs:
            errs.append(f'{len(work) - len(results)} .resources files were not written')
    except Exception as e:
        errs = [f'{type(e).__name__}: {e}']
    if errs:
        return run.fail(errs)
    before = sum(run.sizes[t] for t in targets)
    now = sum(r.size for r in results)
    print(f'{len(results)} .resources files: output verified ({base.fmt_size(before).strip()} -> '
          f'{base.fmt_size(now).strip()}, saves {base.fmt_size(before - now).strip()})')
    r = run.replace(targets)
    if not r:
        print(f'replaced {len(targets)} .resources files' + ('' if args.backup else ' (no backup)'))
    return r


def prune(args) -> int:
    mod = _module(args.game)
    root = _root(mod, args.dir, args.game)
    files = mod.resource_files(root)
    if not files:
        raise SystemExit(f'no .resources files found in {root}')
    pl = mod.superseded(root, _sources(args.backup, root, files),
                        progress=base.Progress('reading .resources files', rate=False))
    _report(pl, 'entries replaced by a later patch file')
    return _apply(args, pl, {'prune': True})


def lipsync(args, keep: set[str]) -> int:
    mod = _module(args.game)
    root = _root(mod, args.exec_dir, args.game)
    files = mod.resource_files(root)
    pl = mod.lipsync(root, keep, _sources(args.backup, root, files),
                     progress=base.Progress('reading .resources files', rate=False))
    _report(pl, 'lip sync entries of removed voice languages')
    return _apply(args, pl, {'lipsync': sorted(keep)})
