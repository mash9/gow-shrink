from __future__ import annotations

import importlib
import os

from .. import cli as base
from ..package import streamdb
from .replace import Run

TEXTURE_MODULES = {'indy': 'tool.mipdrop.indy'}


def _textures(game: str):
    name = TEXTURE_MODULES.get(game)
    if name is None:
        raise SystemExit(f'{base.GAMES[game]}: no texture module for its .streamdb files')
    return importlib.import_module(name)


def _root(args) -> str:
    texture = _textures(args.game)
    root = texture.find_root(args.paths[0], base.GAME_EXE[args.game])
    if root is None:
        raise SystemExit(f'give the {base.GAMES[args.game]} folder (the one with {base.GAME_EXE[args.game]}) '
                         f'or .streamdb files inside it')
    for p in args.paths:
        if os.path.relpath(os.path.abspath(p), root).startswith('..'):
            raise SystemExit(f'{p} is not inside {root}')
    return root


def _sources(backup: str | None, root: str, paths: list[str]) -> dict[str, str]:
    out = {}
    if backup:
        for p in paths:
            b = os.path.join(backup, os.path.relpath(p, root))
            if os.path.isfile(b):
                out[p] = b
    return out


def _plan(args, policy, use_backup: bool):
    texture = _textures(args.game)
    root = _root(args)
    dbs = texture.streamdb_files(root)
    if not dbs:
        raise SystemExit(f'no .streamdb files found in {root}')
    sources = _sources(args.backup, root, dbs) if use_backup else {}
    return texture.plan(root, args.paths, sources, policy, workers=getattr(args, 'workers', None),
                        progress=base.Progress('reading .resources files', rate=False))


def _report(pl) -> None:
    for reason, n in sorted(pl.skipped.items(), key=lambda x: -x[1]):
        print(f'  [SKIP] {n} {reason}')
    if pl.shared:
        print(f'  [KEEP] {pl.shared} chunks that another image still uses as a lower mip level')
    backed = sum(1 for d in pl.dbs if d.source != d.path)
    note = f'; {backed} of them start from the backup' if backed else ''
    print(f'total: {pl.textures} textures in {sum(1 for d in pl.dbs if d.drop)} of {len(pl.dbs)} .streamdb files, '
          f'saves about {base.fmt_size(pl.estimate).strip()}{note}')
    for (a, b), n in sorted(pl.resolutions.items(), reverse=True):
        if n >= 10:
            print(f'  {a:5d} -> {b:5d}: {n} textures')
    for e in pl.errors[:20]:
        print(f'  [FAIL] {e}')
    if len(pl.errors) > 20:
        print(f'  ... {len(pl.errors) - 20} more')


def scan(args) -> int:
    args.backup = None
    pl = _plan(args, base.policy_from(args), False)
    _report(pl)
    return 1 if pl.errors else 0


def verify(args) -> int:
    texture = _textures(args.game)
    root = _root(args)
    paths = texture.streamdb_files(root)
    bad = 0
    for p in paths:
        try:
            errs = streamdb.check(streamdb.read(p))
        except (streamdb.StreamDbError, OSError) as e:
            errs = [str(e)]
        for e in errs:
            print(f'[FAIL] {e}')
        bad += bool(errs)
    if not bad:
        print(f'[OK]   {len(paths)} .streamdb files: header and index hashes, index order and chunk bounds')
    if not args.quick:
        errs = texture.check_containers(root)
        for e in errs:
            print(f'[FAIL] {e}')
        if not errs:
            print('[OK]   every .resources file: header and metadata hashes')
        bad += bool(errs)
        errs, holes = texture.check_images(root, progress=base.Progress('reading .resources files', rate=False))
        for e in errs:
            print(f'[FAIL] {e}')
        if not errs:
            print('[OK]   every .resources file and image header can be read')
        if holes:
            print(f'[NOTE] {len(holes)} images miss a streamed mip level below one that is present '
                  f'(the unmodified game has a few of these; mipdrop only removes levels from the top):')
            for name in holes[:10]:
                print(f'         {name}')
        bad += bool(errs)
    return 1 if bad else 0


def mipdrop(args) -> int:
    policy = base.policy_from(args)
    if bool(args.out) == bool(args.in_place):
        raise SystemExit('specify exactly one of --out DIR or --in-place')
    pl = _plan(args, policy, args.in_place)
    _report(pl)
    if pl.errors:
        print('[FAIL] the files above could not be read; nothing was written')
        return 1
    work = pl.targets()
    if args.dry_run or not work:
        if not work:
            print('nothing to change')
        return 0
    targets = [d.path for d in work]
    after = {d.path: d.after for d in work}
    run = Run(args, pl.root, targets, after, {'policy': vars(policy)}, root=pl.root)
    texture = _textures(args.game)
    try:
        results = texture.write(pl, run.outs, progress=base.Progress('writing .streamdb files'))
        errs = [e for r in results for e in r.errors]
        if len(results) != len(work) and not errs:
            errs.append(f'{len(work) - len(results)} .streamdb files were not written')
    except Exception as e:
        errs = [f'{type(e).__name__}: {e}']
    if errs:
        return run.fail(errs)
    before = sum(run.sizes[t] for t in targets)
    now = sum(r.size for r in results)
    print(f'{len(results)} .streamdb files: output verified ({base.fmt_size(before).strip()} -> '
          f'{base.fmt_size(now).strip()}, saves {base.fmt_size(before - now).strip()})')
    r = run.replace(targets)
    if not r and not run.out_dir:
        print(f'replaced {len(targets)} .streamdb files' + ('' if args.backup else ' (no backup)'))
    return r
