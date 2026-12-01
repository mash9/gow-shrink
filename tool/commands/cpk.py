from __future__ import annotations

import collections
import importlib
import os

from .. import cli as base
from ..package import cpk
from ..texpack import DropPolicy

TEXTURE_MODULES = {'nier': 'tool.mipdrop.nier'}


def _textures(game: str):
    name = TEXTURE_MODULES.get(game)
    if name is None:
        raise SystemExit(f'{base.GAMES[game]}: no texture module for its .cpk files')
    return importlib.import_module(name)


def _plan(args, policy, sources: dict[str, str]):
    texture = _textures(args.game)
    targets = cpk.find_cpks(args.paths)
    if not targets:
        raise SystemExit('no .cpk files found in ' + ', '.join(args.paths))
    try:
        plan = texture.plan(targets, sources, policy, progress=base.Progress('reading textures', rate=False))
    except (cpk.CpkError, texture.FormatError, OSError) as e:
        raise SystemExit(f'[FAIL] {e}')
    return plan


def _report(plan) -> int:
    by_res: collections.Counter = collections.Counter()
    for t in plan.targets():
        n = sum(1 for pp in plan.pairs if pp.dtt[0] == t for _ in pp.textures)
        note = ' (source: backup)' if plan.sources.get(t, t) != t else ''
        print(f'{os.path.basename(t)}: {n} textures, saves {base.fmt_size(plan.removed(t))}{note}')
    for pp in plan.pairs:
        for tex in pp.textures:
            by_res[(tex.max_dim, max(1, tex.max_dim >> tex.drop))] += 1
    for reason, n in sorted(plan.skipped.items(), key=lambda x: -x[1]):
        print(f'  [SKIP] {n} {reason}')
    total = sum(plan.removed(t) for t in plan.targets())
    print(f'total: {sum(len(pp.textures) for pp in plan.pairs)} textures in {len(plan.pairs)} .dtt files, '
          f'saves {base.fmt_size(total)}')
    for (a, b), n in sorted(by_res.items(), reverse=True):
        print(f'  {a:5d} -> {b:5d}: {n} textures')
    for e in plan.errors[:20]:
        print(f'  [FAIL] {e}')
    if len(plan.errors) > 20:
        print(f'  ... {len(plan.errors) - 20} more')
    return total


def scan(args) -> int:
    plan = _plan(args, base.policy_from(args), {})
    _report(plan)
    return 1 if plan.errors else 0


def verify(args) -> int:
    bad = 0
    for path in cpk.find_cpks(args.paths):
        errs = cpk.verify(path, None, deep=set() if args.quick else None,
                          progress=None if args.quick else base.Progress(f'checking {os.path.basename(path)}'))
        if errs:
            bad += 1
            print(f'[FAIL] {os.path.basename(path)}')
            for e in errs[:10]:
                print(f'    {e}')
        else:
            print(f'[OK]   {os.path.basename(path)}')
    if not args.quick:
        plan = _plan(args, DropPolicy(0), {})
        if plan.errors:
            bad += 1
            print(f'[FAIL] {len(plan.errors)} .dtt/.dat pairs do not match')
            for e in plan.errors[:10]:
                print(f'    {e}')
        else:
            print('[OK]   every .wta matches the textures in its .wtp')
    return 1 if bad else 0


def mipdrop(args) -> int:
    policy = base.policy_from(args)
    if bool(args.out) == bool(args.in_place):
        raise SystemExit('specify exactly one of --out DIR or --in-place')
    targets = cpk.find_cpks(args.paths)
    sources = base._re8_sources(args.backup, targets) if args.in_place else {}
    plan = _plan(args, policy, sources)
    _report(plan)
    if plan.errors:
        print('[FAIL] the .dtt and .dat files above do not match; nothing was written')
        return 1
    work = [t for t in plan.cpks if plan.changes(t) or plan.sources.get(t, t) != t]
    if args.dry_run or not work:
        if not work:
            print('nothing to change')
        return 0
    sizes = {t: os.path.getsize(t) for t in work}
    after = {t: plan.cpks[t].file_size - plan.removed(t) for t in work}
    out_dir = args.out
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        base._check_free(out_dir, sum(after.values()))
    else:
        game_dir = os.path.dirname(work[0])
        base._check_free(game_dir, sum(after.values()))
        if args.backup:
            os.makedirs(args.backup, exist_ok=True)
            fresh = sum(sizes[t] for t in work if not os.path.exists(os.path.join(args.backup, os.path.basename(t))))
            if fresh and os.stat(base._volume_dir(args.backup)).st_dev != os.stat(game_dir).st_dev:
                base._check_free(args.backup, fresh)
    if not out_dir:
        base.check_not_in_use(work)
    manifest = base._backup_manifest(args, args.in_place)
    outs: dict[str, str] = {}

    def discard() -> None:
        if not out_dir:
            for o in outs.values():
                if os.path.exists(o):
                    os.remove(o)

    for t in work:
        name = os.path.basename(t)
        print(name)
        out = os.path.join(out_dir, name) if out_dir else t + '.gowshrink.tmp'
        if out_dir and os.path.abspath(out) in (os.path.abspath(t), os.path.abspath(plan.sources.get(t, t))):
            raise SystemExit('--out points at the source folder; refusing to overwrite the original')
        outs[t] = out
        try:
            expect = _textures(args.game).write(plan, t, out, progress=base.Progress('writing'))
            errs = _textures(args.game).verify(plan, t, out, expect, progress=base.Progress('checking', rate=False))
        except Exception as e:
            errs = [f'{type(e).__name__}: {e}']
        if errs:
            print('  [FAIL] output failed verification; nothing was replaced:')
            for e in errs[:10]:
                print(f'    {e}')
            discard()
            return 1
        print(f'  output verified ({base.fmt_size(os.path.getsize(out))})')
    if out_dir:
        return 0
    if base.in_use(list(outs)):
        discard()
        base.check_not_in_use(list(outs))
    replaced = []
    try:
        for t, out in outs.items():
            _replace(t, out, args, manifest, sizes, policy)
            replaced.append(t)
    except OSError as e:
        discard()
        print(f'[FAIL] {type(e).__name__}: {e}')
        if replaced:
            how = (f'restore them with: restore --backup "{args.backup}"' if args.backup
                   else 'there is no backup; verify the game files in the store')
            print(f'  {len(replaced)} of {len(outs)} .cpk files were already replaced and the others were not; {how}')
        else:
            print('  nothing was replaced')
        return 1
    return 0


def _replace(t: str, out: str, args, manifest: dict, sizes: dict, policy) -> None:
    name = os.path.basename(t)
    if args.backup:
        bpath = os.path.join(args.backup, name)
        if not os.path.exists(bpath):
            base._move(t, bpath)
            manifest['files'][name] = {'target_dir': os.path.dirname(t), 'size': sizes[t]}
            base._save_manifest(args.backup, manifest)
        os.replace(out, t)
        manifest['files'].setdefault(name, {'target_dir': os.path.dirname(t), 'size': sizes[t]})['policy'] = \
            vars(policy)
        base._save_manifest(args.backup, manifest)
    else:
        os.replace(out, t)
    print(f'{name}: replaced' + ('' if args.backup else ' (no backup)'))


def repack(args) -> int:
    paths = cpk.find_cpks(args.paths)
    if not paths:
        raise SystemExit('no .cpk files found in ' + ', '.join(args.paths))
    plans = []
    try:
        for path in paths:
            c = cpk.Cpk.open(path)
            idx = cpk.pack_targets(c)
            if idx:
                plans.append((c, idx))
            else:
                print(f'[SKIP] {os.path.basename(path)}: no uncompressed entries')
        ratio = cpk.estimate_packed([c for c, _ in plans], workers=args.workers,
                                    progress=base.Progress('estimating')) if plans else 1.0
    except (cpk.CpkError, OSError) as e:
        raise SystemExit(f'[FAIL] {e}')
    total_before = total_after = 0
    rows = []
    for c, idx in plans:
        raw = sum(c.entries[i].size for i in idx)
        after = c.file_size - int(raw * (1 - ratio))
        print(f'{os.path.basename(c.path)}: {len(idx)} uncompressed entries ({base.fmt_size(raw)}), '
              f'{base.fmt_size(c.file_size)} -> about {base.fmt_size(after)}')
        total_before += c.file_size
        total_after += after
        rows.append((c, idx, after))
    print(f'total {base.fmt_size(total_before)} -> about {base.fmt_size(total_after)} '
          f'(saves about {base.fmt_size(total_before - total_after)}, estimated from samples)')
    if args.dry_run or not rows:
        return 0
    base._check_space([(c.path, c.file_size, after) for c, _, after in rows], args)
    manifest = base._backup_manifest(args)
    for c, idx, after in rows:
        print(os.path.basename(c.path))

        def write(out, c=c, idx=idx):
            return cpk.write_packed(c, out, idx, workers=args.workers, progress=base.Progress('writing'),
                                   pack_progress=base.Progress('compressing'))

        def verify(out, expect, idx=idx):
            return cpk.verify(out, expect, deep=set(idx), progress=base.Progress('checking', rate=False))

        ok = base._re8_rewrite(c.path, c.path, c.file_size, after, args, manifest, write=write, verify=verify,
                          record={'repack': 'crilayla'})
        if not ok:
            return 1
    return 0
