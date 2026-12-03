from __future__ import annotations

import importlib
import os
import shutil

from .. import cli as base
from ..package import lspk
from ..texpack import DropPolicy
from .replace import Run

TEXTURE_MODULES = {'bg3': 'tool.mipdrop.bg3'}
LANG_MODULES = {'bg3': 'tool.lang.bg3'}
METHODS = {'lz4': lspk.METHOD_LZ4, 'zstd': lspk.METHOD_ZSTD}


def _module(table: dict[str, str], game: str, what: str):
    name = table.get(game)
    if name is None:
        raise SystemExit(f'{base.GAMES[game]}: no {what} module')
    return importlib.import_module(name)


def _textures(game: str):
    return _module(TEXTURE_MODULES, game, 'texture')


def _workers(args) -> int:
    n = getattr(args, 'workers', None)
    return max(1, n if n else (os.cpu_count() or 2) - 1)


def _targets(args, names: tuple[str, ...]) -> list[str]:
    want = {n.lower() for n in names}
    paks = [p for p in lspk.find_paks(args.paths, names) if os.path.basename(p).lower() in want]
    if not paks:
        raise SystemExit(f'no {" or ".join(names)} found in ' + ', '.join(args.paths))
    return paks


def _source(backup: str | None, target: str) -> str:
    if backup:
        b = os.path.join(backup, os.path.basename(target))
        if os.path.isfile(b):
            return b
    return target


def _plans(args, policy, use_backup: bool):
    texture = _textures(args.game)
    out = []
    for t in _targets(args, texture.PAKS):
        src = _source(args.backup, t) if use_backup else t
        try:
            out.append(texture.plan(t, src, policy, progress=base.Progress(f'reading {os.path.basename(t)}',
                                                                             rate=False)))
        except texture.PAK_ERRORS + (OSError,) as e:
            raise SystemExit(f'[FAIL] {e}')
    return out


def _report(pl) -> None:
    note = ' (source: backup)' if pl.source != pl.target else ''
    print(f'{os.path.basename(pl.target)}{note}')
    for row in pl.rows(base.fmt_size):
        print(f'  {row}')
    for reason, n in sorted(pl.skipped.items(), key=lambda x: -x[1]):
        print(f'  [SKIP] {n} {reason}')
    before = pl.pak.file_size
    after = pl.estimate()
    print(f'  {pl.texture_count} {pl.what}, {base.fmt_size(before)} -> about {base.fmt_size(after)} '
          f'(saves about {base.fmt_size(before - after)})')
    if pl.resolutions:
        print('  textures by top resolution (max(width, height), rounded up to a power of two)')
    for (a, b), n in sorted(pl.resolutions.items(), reverse=True):
        print(f'    {a:5d} -> {b:5d}: {n} textures')
    for e in pl.errors[:20]:
        print(f'  [FAIL] {e}')
    if len(pl.errors) > 20:
        print(f'  ... {len(pl.errors) - 20} more')


def _total(plans) -> None:
    if len(plans) > 1:
        before = sum(pl.pak.file_size for pl in plans)
        after = sum(pl.estimate() for pl in plans)
        print(f'total: {base.fmt_size(before)} -> about {base.fmt_size(after)} '
              f'(saves about {base.fmt_size(before - after)})')


def scan(args) -> int:
    plans = _plans(args, base.policy_from(args), False)
    for pl in plans:
        _report(pl)
    _total(plans)
    return 1 if any(pl.errors for pl in plans) else 0


def verify(args) -> int:
    texture = _textures(args.game)
    names = tuple(dict.fromkeys(texture.PAKS + tuple(texture.REPACK)))
    bad = 0
    for t in _targets(args, names):
        name = os.path.basename(t)
        try:
            pak = lspk.Pak.open(t)
            if args.quick:
                print(f'[OK]   {name}: {pak.parts} parts, {len(pak.entries)} entries')
                continue
            c = texture.check(pak, progress=base.Progress(f'checking {name}', rate=False))
        except texture.PAK_ERRORS + (OSError,) as e:
            print(f'[FAIL] {name}: {e}')
            bad += 1
            continue
        if c.errors:
            bad += 1
            print(f'[FAIL] {name}: {len(c.errors)} problems')
            for e in c.errors[:20]:
                print(f'    {e}')
            continue
        print(f'[OK]   {name}: {pak.parts} parts, {len(pak.entries)} entries; {c.summary()}')
    return 1 if bad else 0


def _run_plans(args, plans, record: dict) -> int:
    texture = _textures(args.game)
    for pl in plans:
        _report(pl)
    _total(plans)
    if any(pl.errors for pl in plans):
        print('[FAIL] the packages above could not be read; nothing was written')
        return 1
    work = [pl for pl in plans if pl.changes() or pl.source != pl.target]
    if args.dry_run or not work:
        if not work:
            print('nothing to change')
        return 0
    for pl in work:
        r = _rewrite(args, texture, pl, record)
        if r:
            return r
    return 0


def mipdrop(args) -> int:
    policy = base.policy_from(args)
    if bool(args.out) == bool(args.in_place):
        raise SystemExit('specify exactly one of --out DIR or --in-place')
    plans = _plans(args, policy, args.in_place)
    return _run_plans(args, plans, {'policy': vars(policy)})


def repack(args) -> int:
    texture = _textures(args.game)
    method = args.method or 'zstd'
    if method not in METHODS:
        raise SystemExit(f'--method {method} is not available for {base.GAMES[args.game]}; use lz4 or zstd')
    kinds = tuple(k.lower().lstrip('.') for k in (args.only or texture.REPACK_KINDS))
    unknown = [k for k in kinds if k not in texture.REPACK_KINDS]
    if unknown:
        raise SystemExit(f'--only {unknown[0]}: choose from {", ".join(texture.REPACK_KINDS)}')
    plans = []
    for t in _targets(args, tuple(texture.REPACK)):
        if not any(x[1:] in kinds for x in texture.REPACK[os.path.basename(t)]):
            continue
        try:
            plans.append(texture.plan_repack(t, _source(args.backup, t), METHODS[method], kinds,
                                             progress=base.Progress(f'estimating {os.path.basename(t)}', rate=False)))
        except texture.PAK_ERRORS + (OSError,) as e:
            raise SystemExit(f'[FAIL] {e}')
    args.out = None
    return _run_plans(args, plans, {'repack': method, 'kinds': list(kinds)})


def _rewrite(args, texture, pl, record: dict) -> int:
    name = os.path.basename(pl.target)
    folder = os.path.dirname(pl.target)
    targets = [lspk.part_path(pl.target, i) for i in range(pl.pak.parts)]
    after = {targets[0]: pl.estimate()}
    run = Run(args, folder, targets, after, record)
    if run.out_dir and os.path.abspath(run.outs[targets[0]]) == os.path.abspath(pl.source):
        raise SystemExit('--out points at the source folder; refusing to overwrite the original')
    handles: dict = {}
    errs: list[str] = []
    made = 0
    written = None
    pl.workers = _workers(args)
    try:
        def out_of(i: int) -> str:
            if i >= len(targets):
                raise lspk.PakError(f'{name}: the rewritten package needs more parts than the original')
            return run.outs[targets[i]]

        try:
            written = lspk.write(pl.pak, out_of, pl.replacements(handles), handles,
                                 progress=base.Progress(f'writing {name}'), workers=_workers(args))
        finally:
            pl.close()
        made = len(written.part_sizes)
        lspk.close_all(handles)
        outs = [run.outs[t] for t in targets[:made]]
        errs += lspk.verify(outs, written, progress=base.Progress(f'checking {name}'))
        if not errs:
            c = texture.check(lspk.Pak.open(outs[0], outs), progress=base.Progress(f'checking the contents of {name}',
                                                                                     rate=False))
            errs += c.errors
    except Exception as e:
        errs.append(f'{type(e).__name__}: {e}')
    finally:
        lspk.close_all(handles)
    if errs:
        return run.fail(errs)
    total = sum(written.part_sizes)
    print(f'{name}: output verified, {made} parts ({base.fmt_size(pl.pak.file_size)} -> {base.fmt_size(total)})')
    stale = targets[made:]
    r = run.replace(targets[:made], [] if run.out_dir else stale)
    if not r and not run.out_dir:
        extra = f'; removed {len(stale)} parts that are no longer used' if stale else ''
        print(f'{name}: replaced {made} parts{extra}' + ('' if args.backup else ' (no backup)'))
    return r


def lang(args) -> int:
    langs = _module(LANG_MODULES, args.game, 'language')
    data = os.path.abspath(args.exec_dir)
    if args.keep_for:
        raise SystemExit(f'--keep-for is not available for {base.GAMES[args.game]}; use --keep')
    if not os.path.isfile(langs.base_pack(data)):
        raise SystemExit(f'{langs.base_pack(data)} is missing (expected the game folder or its Data folder)')
    found = langs.installed(data)
    wants = [w.lower() for w in args.keep or []]
    if not wants:
        print(f'{"text language":24} {"size":>12}')
        print(f'{langs.ALWAYS:24} {"(always kept)":>12}')
        for k, v in found.items():
            print(f'{k:24} {base.fmt_size(v.size)}')
        print()
        print('choose the text languages to keep with --keep <language>; English is always kept. '
              'The game has English voice-over only.')
        return 0
    known = set(langs.LANGUAGES) | {langs.ALWAYS}
    unknown = [w for w in wants if w not in known]
    if unknown:
        raise SystemExit(f'unknown language: {", ".join(unknown)}; the game has {", ".join(sorted(known))}')
    keep = set(wants) | {langs.ALWAYS}
    remove = [v for k, v in found.items() if k not in keep]
    print(f'keep: {", ".join(sorted(keep))}')
    if not remove:
        print('nothing to remove')
        return 0
    freed = sum(v.size for v in remove)
    print(f'remove: {", ".join(v.key for v in remove)} ({base.fmt_size(freed)})')
    print("set the game's language to one you keep")
    if args.dry_run:
        return 0
    base.check_not_in_use([os.path.join(v.path, n) for v in remove for n in os.listdir(v.path)])
    manifest = base._backup_manifest(args)
    for v in remove:
        rel = os.path.relpath(v.path, data)
        if args.backup:
            dst = os.path.join(args.backup, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(v.path, dst)
            manifest['files'][rel] = {'kind': 'dir', 'target': v.path, 'size': v.size}
            base._save_manifest(args.backup, manifest)
            print(f'  moved   {rel} ({base.fmt_size(v.size)})')
        else:
            shutil.rmtree(v.path)
            print(f'  deleted {rel} ({base.fmt_size(v.size)})')
    print(f'freed {base.fmt_size(freed)}' + (' (after deleting the backup folder)' if args.backup else ''))
    return 0
