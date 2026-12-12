from __future__ import annotations

import importlib
import os

from .. import cli as base
from ..package import psarc
from .replace import Run

TEXTURE_MODULES = {'got': 'tool.mipdrop.got'}


def _textures(game: str):
    name = TEXTURE_MODULES.get(game)
    if name is None:
        raise SystemExit(f'{base.GAMES[game]}: no texture module for its .psarc files')
    return importlib.import_module(name)


def _targets(args) -> tuple[str, list[str]]:
    texture = _textures(args.game)
    root = texture.find_root(args.paths[0], base.GAME_EXE[args.game])
    if root is None:
        raise SystemExit(f'give the {base.GAMES[args.game]} folder (the one with {base.GAME_EXE[args.game]}) '
                         f'or .psarc files inside it')
    dirs = [p for p in args.paths if os.path.isdir(p)]
    if os.path.abspath(root) in map(os.path.abspath, dirs):
        paths = texture.texture_packs(psarc.find_psarcs(texture.psarc_dirs(root)))
    else:
        paths = texture.texture_packs(psarc.find_psarcs(args.paths))
    paths = [p for p in paths if not os.path.relpath(p, root).startswith('..')]
    if not paths:
        raise SystemExit('no texture .psarc files found in ' + ', '.join(args.paths))
    return root, paths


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
    root, paths = _targets(args)
    sources = _sources(args.backup, root, paths) if use_backup else {}
    try:
        return texture.plan(root, paths, sources, policy, workers=getattr(args, 'workers', None),
                            progress=base.Progress('reading .psarc files', rate=False))
    except (psarc.PsarcError, OSError) as e:
        raise SystemExit(f'[FAIL] {e}')


def _report(pl) -> None:
    for reason, n in sorted(pl.skipped.items(), key=lambda x: -x[1]):
        print(f'  [SKIP] {n} {reason}')
    backed = sum(1 for a in pl.packs if a.source != a.path)
    note = f'; {backed} of them start from the backup' if backed else ''
    print(f'total: {pl.textures} textures in {sum(1 for a in pl.packs if a.drops)} of {len(pl.packs)} .psarc files, '
          f'saves about {base.fmt_size(pl.estimate).strip()}{note}')
    for (a, b), n in sorted(pl.resolutions.items(), reverse=True):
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
    root, paths = _targets(args)
    bad = 0
    for p in paths:
        progress = None if args.quick else base.Progress(f'checking {os.path.basename(p)}')
        errs = psarc.check(p, progress)
        if progress:
            progress(1, 1)
        for e in errs[:10]:
            print(f'[FAIL] {e}')
        bad += bool(errs)
    if bad:
        return 1
    print(f'[OK]   {len(paths)} .psarc files: every block decompresses to the size in its table')
    return 0


def mipdrop(args) -> int:
    policy = base.policy_from(args)
    if bool(args.out) == bool(args.in_place):
        raise SystemExit('specify exactly one of --out DIR or --in-place')
    pl = _plan(args, policy, args.in_place)
    _report(pl)
    if pl.errors:
        print('[FAIL] the .psarc files above could not be read; nothing was written')
        return 1
    work = pl.targets()
    if args.dry_run or not work:
        if not work:
            print('nothing to change')
        return 0
    targets = [a.path for a in work]
    after = {a.path: a.size - a.estimate for a in work}
    run = Run(args, pl.root, targets, after, {'policy': vars(policy)}, root=pl.root)
    texture = _textures(args.game)
    try:
        results = texture.write(pl, run.outs, workers=getattr(args, 'workers', None),
                                progress=base.Progress('writing .psarc files'))
        errs = [e for r in results for e in r.errors]
        if len(results) != len(work) and not errs:
            errs.append(f'{len(work) - len(results)} .psarc files were not written')
    except Exception as e:
        errs = [f'{type(e).__name__}: {e}']
    if errs:
        return run.fail(errs)
    before = sum(run.sizes[t] for t in targets)
    now = sum(r.size for r in results)
    print(f'{len(results)} .psarc files: output verified ({base.fmt_size(before).strip()} -> '
          f'{base.fmt_size(now).strip()}, saves {base.fmt_size(before - now).strip()})')
    r = run.replace(targets)
    if not r and not run.out_dir:
        print(f'replaced {len(targets)} .psarc files' + ('' if args.backup else ' (no backup)'))
    return r
