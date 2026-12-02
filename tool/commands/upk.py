from __future__ import annotations

import importlib
import os

from .. import cli as base
from ..package import tfc, upk, usm
from ..texpack import DropPolicy

TEXTURE_MODULES = {'bac': 'tool.mipdrop.bac'}
LANG_MODULES = {'bac': 'tool.lang.bac'}
TMP = '.gowshrink.tmp'


def _module(table: dict[str, str], game: str, what: str):
    name = table.get(game)
    if name is None:
        raise SystemExit(f'{base.GAMES[game]}: no {what} module')
    return importlib.import_module(name)


def _textures(game: str):
    return _module(TEXTURE_MODULES, game, 'texture')


def _folder(args) -> str:
    dirs = [p for p in args.paths if os.path.isdir(p)]
    if len(dirs) != 1 or len(args.paths) != 1:
        raise SystemExit('give the game folder or its folder of cooked packages; the texture file caches are '
                         'shared by every package, so single packages cannot be changed on their own')
    return os.path.abspath(dirs[0])


def _sources(backup: str | None, folder: str) -> dict[str, str]:
    out = {}
    if backup and os.path.isdir(backup):
        for name in os.listdir(backup):
            path = os.path.join(folder, name)
            if name.lower().endswith(upk.EXTS + (tfc.EXT,)) and os.path.isfile(path):
                out[path] = os.path.join(backup, name)
    return out


def _plan(args, policy, sources: dict[str, str], kind: str = 'mipdrop'):
    texture = _textures(args.game)
    folder = _folder(args)
    try:
        return texture.plan(folder, sources, policy, texture.KINDS[kind] if kind else frozenset(),
                            progress=base.Progress('reading packages', rate=False))
    except (upk.PackageError, texture.FormatError, OSError) as e:
        raise SystemExit(f'[FAIL] {e}')


def _notes(pl, prefix: str = '  ') -> None:
    for ps in pl.packages.values():
        if ps.note:
            print(f'{prefix}[SKIP] {os.path.basename(ps.path)}: {ps.note}')


def _report(pl) -> None:
    _notes(pl)
    for path in pl.tfc_targets():
        key, lay = next((k, l) for k, l in pl.layouts.items() if l.path == path)
        note = ' (source: backup)' if pl.sources.get(path, path) != path else ''
        unused = pl.unused.get(key, 0)
        extra = f', {base.fmt_size(unused).strip()} that no texture uses' if unused else ''
        print(f'{os.path.basename(path)}: {len(lay.removed)} chunks{extra}, {base.fmt_size(lay.file_size)} -> '
              f'{base.fmt_size(lay.new_size)}{note}')
    for reason, n in sorted(pl.skipped.items(), key=lambda x: -x[1]):
        print(f'  [SKIP] {n} {reason}')
    print(f'total: {pl.texture_count} textures in {len(pl.drops)} packages, saves {base.fmt_size(pl.removed)}; '
          f'{len(pl.package_targets())} packages are rewritten')
    for (a, b), n in sorted(pl.resolutions.items(), reverse=True):
        print(f'  {a:5d} -> {b:5d}: {n} textures')
    _errors(pl.errors)


def _errors(errs: list[str]) -> None:
    for e in errs[:20]:
        print(f'  [FAIL] {e}')
    if len(errs) > 20:
        print(f'  ... {len(errs) - 20} more')


def scan(args) -> int:
    pl = _plan(args, base.policy_from(args), {})
    _report(pl)
    return 1 if pl.errors else 0


def verify(args) -> int:
    pl = _plan(args, DropPolicy(0), {}, kind='')
    _notes(pl, '')
    if pl.errors:
        print(f'[FAIL] {len(pl.errors)} problems')
        for e in pl.errors[:20]:
            print(f'    {e}')
        return 1
    refs = sum(len(r) for r in pl.refs.values())
    notes = sum(1 for ps in pl.packages.values() if ps.note)
    print(f'[OK]   {len(pl.packages) - notes} packages decompress and their textures read; '
          f'{refs} texture file cache chunks match their headers in {len(pl.layouts)} .tfc files')
    return 0


def _check_room(targets: list[str], after: dict[str, int], args, out_dir: str | None) -> dict[str, int]:
    sizes = {t: os.path.getsize(t) for t in targets}
    if out_dir:
        base._check_free(out_dir, sum(after.values()))
        return sizes
    folder = os.path.dirname(targets[0])
    base._check_free(folder, sum(after.values()))
    if args.backup:
        fresh = sum(sizes[t] for t in targets if not os.path.exists(os.path.join(args.backup, os.path.basename(t))))
        if fresh and os.stat(base._volume_dir(args.backup)).st_dev != os.stat(folder).st_dev:
            base._check_free(args.backup, fresh)
    return sizes


class _Run:
    def __init__(self, args, folder: str, targets: list[str], after: dict[str, int], record: dict):
        self.args = args
        self.out_dir = getattr(args, 'out', None)
        if self.out_dir:
            os.makedirs(self.out_dir, exist_ok=True)
            if os.path.abspath(self.out_dir) == folder:
                raise SystemExit('--out points at the source folder; refusing to overwrite the original')
        if args.backup:
            os.makedirs(args.backup, exist_ok=True)
        self.targets = targets
        self.sizes = _check_room(targets, after, args, self.out_dir)
        if not self.out_dir:
            base.check_not_in_use(targets)
        self.manifest = base._backup_manifest(args, not self.out_dir)
        self.record = record
        self.outs = {t: os.path.join(self.out_dir, os.path.basename(t)) if self.out_dir else t + TMP
                     for t in targets}

    def discard(self, only: list[str] | None = None) -> None:
        if self.out_dir and only is None:
            return
        for t in only if only is not None else self.targets:
            o = self.outs[t]
            if os.path.exists(o):
                os.remove(o)

    def fail(self, errs: list[str]) -> int:
        print('[FAIL] output failed verification; nothing was replaced:')
        for e in errs[:10]:
            print(f'    {e}')
        self.discard()
        return 1

    def replace(self, targets: list[str]) -> int:
        if self.out_dir:
            return 0
        if base.in_use(targets):
            self.discard()
            base.check_not_in_use(targets)
        done = []
        try:
            for t in targets:
                self._replace_one(t)
                done.append(t)
        except OSError as e:
            self.discard()
            print(f'[FAIL] {type(e).__name__}: {e}')
            if done:
                how = (f'restore them with: restore --backup "{self.args.backup}"' if self.args.backup
                       else 'there is no backup; verify the game files in the store')
                print(f'  {len(done)} of {len(targets)} files were already replaced and the others were not, '
                      f'so the game will not run; {how}')
            else:
                print('  nothing was replaced')
            return 1
        return 0

    def _replace_one(self, t: str) -> None:
        name = os.path.basename(t)
        out = self.outs[t]
        if self.args.backup:
            bpath = os.path.join(self.args.backup, name)
            info = {'target_dir': os.path.dirname(t), 'size': self.sizes[t]}
            if not os.path.exists(bpath):
                base._move(t, bpath)
                self.manifest['files'][name] = info
            os.replace(out, t)
            self.manifest['files'].setdefault(name, info).update(self.record)
            base._save_manifest(self.args.backup, self.manifest)
        else:
            os.replace(out, t)


def _drop(args, kind: str) -> int:
    policy = base.policy_from(args)
    if bool(args.out) == bool(args.in_place):
        raise SystemExit('specify exactly one of --out DIR or --in-place')
    folder = _folder(args)
    sources = _sources(args.backup, folder) if args.in_place else {}
    pl = _plan(args, policy, sources, kind)
    _report(pl)
    if pl.errors:
        print('[FAIL] the packages above could not be read; nothing was written')
        return 1
    caches = pl.tfc_targets()
    packages = pl.package_targets()
    targets = caches + packages
    if args.dry_run or not targets:
        if not targets:
            print('nothing to change')
        return 0
    after = {t: pl.packages[t].size for t in packages}
    after.update({l.path: l.new_size for l in pl.layouts.values() if l.path in caches})
    run = _Run(args, folder, targets, after, {'policy': vars(policy)})
    texture = _textures(args.game)
    errs: list[str] = []
    try:
        for path in caches:
            key, lay = next((k, l) for k, l in pl.layouts.items() if l.path == path)
            name = os.path.basename(path)
            crc = tfc.write(lay, pl.sources.get(path, path), run.outs[path], progress=base.Progress(f'writing {name}'))
            errs += tfc.verify(run.outs[path], lay, crc, pl.refs[key], progress=base.Progress(f'checking {name}'))
            if errs:
                break
            print(f'{name}: output verified ({base.fmt_size(os.path.getsize(run.outs[path]))})')
        if not errs:
            written = texture.write_packages(pl, packages, run.outs,
                                             progress=base.Progress('writing packages', rate=False))
            errs += [e for w in written for e in w.errors]
            if not errs:
                print(f'{len(written)} packages: output verified ({base.fmt_size(sum(run.sizes[p] for p in packages))}'
                      f' -> {base.fmt_size(sum(w.size for w in written))})')
    except Exception as e:
        errs.append(f'{type(e).__name__}: {e}')
    if errs:
        return run.fail(errs)
    r = run.replace(targets)
    if not r and not run.out_dir:
        print(f'replaced {len(caches)} .tfc files and {len(packages)} packages' + ('' if args.backup else ' (no backup)'))
    return r


def mipdrop(args) -> int:
    return _drop(args, 'mipdrop')


def lightmap(args) -> int:
    return _drop(args, 'lightmap')


def repack(args) -> int:
    folder = _folder(args)
    sources = _sources(args.backup, folder)
    pl = _plan(args, DropPolicy(0), sources, kind='')
    _notes(pl)
    _errors(pl.errors)
    if pl.errors:
        print('[FAIL] the packages above could not be read; nothing was written')
        return 1
    caches = sorted(l.path for l in pl.layouts.values())
    packages = pl.repack_targets()
    total = sum(os.path.getsize(t) for t in caches + packages)
    print(f'{len(caches)} .tfc files and {len(packages)} packages ({base.fmt_size(total)}) are compressed again '
          f'with lzo1x_999; about 8 % smaller')
    if args.dry_run:
        return 0
    args.out = None
    targets = caches + packages
    run = _Run(args, folder, targets, {t: os.path.getsize(t) for t in targets}, {'repack': 'lzo1x_999'})
    texture = _textures(args.game)
    errs: list[str] = []
    maps: dict[str, dict[int, tuple[int, int]]] = {}
    changed: list[str] = []
    try:
        for path in caches:
            key = next(k for k, l in pl.layouts.items() if l.path == path)
            name = os.path.basename(path)
            r = tfc.repack(pl.sources.get(path, path), run.outs[path], pl.refs[key], upk.LEVEL_BEST,
                           workers=args.workers, progress=base.Progress(f'compressing {name}'))
            errs += tfc.verify_repacked(run.outs[path], r, progress=base.Progress(f'checking {name}'))
            if errs:
                break
            maps[key] = {o: v for o, v in r.map.items() if v != (o, pl.refs[key][o])}
            print(f'{name}: {base.fmt_size(run.sizes[path])} -> {base.fmt_size(r.size)}')
            if r.size != os.path.getsize(pl.sources.get(path, path)) or maps[key]:
                changed.append(path)
        if not errs:
            maps = {k: m for k, m in maps.items() if m}
            written = texture.write_packages(pl, packages, run.outs, workers=args.workers, maps=maps,
                                             progress=base.Progress('compressing packages', rate=False))
            errs += [e for w in written for e in w.errors]
            changed += [w.path for w in written if w.changed or pl.packages[w.path].source != w.path]
            if not errs:
                print(f'{len(written)} packages: {base.fmt_size(sum(run.sizes[p] for p in packages))} -> '
                      f'{base.fmt_size(sum(w.size for w in written))}')
    except Exception as e:
        errs.append(f'{type(e).__name__}: {e}')
    if errs:
        return run.fail(errs)
    same = [t for t in targets if t not in changed]
    run.discard(same)
    if not changed:
        print('nothing to change')
        return 0
    r = run.replace(sorted(changed))
    if not r:
        print(f'replaced {len(changed)} files' + ('' if args.backup else ' (no backup)'))
    return r


def lang(args) -> int:
    voices = _module(LANG_MODULES, args.game, 'voice language')
    game_dir = os.path.abspath(args.exec_dir)
    if args.keep_for:
        raise SystemExit(f'--keep-for is not available for {base.GAMES[args.game]}; use --keep')
    paths = voices.movies(game_dir)
    if not paths:
        raise SystemExit(f'no movies under {game_dir}')
    sources = {}
    if args.backup:
        for p in paths:
            b = os.path.join(args.backup, os.path.relpath(p, game_dir))
            if os.path.isfile(b):
                sources[p] = b
    try:
        found = [voices.read_movie(p, sources.get(p, p), game_dir) for p in paths]
    except (usm.UsmError, OSError) as e:
        raise SystemExit(f'[FAIL] {e}')
    langs = voices.installed(found)
    wants = [w.lower() for w in args.keep or []]
    if not wants:
        print(f'{"voice language in the movies":30} {"size":>12}')
        for k, n in langs.items():
            print(f'{k:30} {base.fmt_size(n)}')
        print()
        print('choose what to keep with --keep <language>; the music and effects tracks are always kept')
        return 0
    unknown = [w for w in wants if w not in voices.LANGUAGES]
    if unknown:
        raise SystemExit(f'unknown language: {", ".join(unknown)}; the movies have {", ".join(langs)}')
    keep = set(wants)
    work = voices.plan(found, keep)
    remove = [k for k in langs if k not in keep]
    freed = sum(m.removed for m in work)
    print(f'keep: {", ".join(sorted(keep))}')
    print(f'remove: {", ".join(remove) or "nothing"} from {len(work)} movies ({base.fmt_size(freed)})')
    redo = [m for m in found if m.path in sources and m not in work]
    if args.dry_run or not (work or redo):
        if not (work or redo):
            print('nothing to remove')
        return 0
    manifest = base._backup_manifest(args)
    for m in work + redo:
        source = sources.get(m.path, m.path)
        out = m.path + TMP
        base._check_free(os.path.dirname(m.path), m.size)
        base.check_not_in_use([m.path])
        try:
            w = usm.write_without(source, out, m.drop)
            errs = usm.verify(out, w, m.drop)
        except (usm.UsmError, OSError) as e:
            errs = [f'{type(e).__name__}: {e}']
        if errs:
            if os.path.exists(out):
                os.remove(out)
            print(f'[FAIL] {m.rel}: output failed verification; it was not replaced:')
            for e in errs[:5]:
                print(f'    {e}')
            return 1
        if args.backup:
            bpath = os.path.join(args.backup, m.rel)
            if not os.path.exists(bpath):
                os.makedirs(os.path.dirname(bpath), exist_ok=True)
                base._move(m.path, bpath)
                manifest['files'][m.rel] = {'target_dir': game_dir, 'size': m.size}
            os.replace(out, m.path)
            manifest['files'].setdefault(m.rel, {'target_dir': game_dir, 'size': m.size})['keep'] = sorted(keep)
            base._save_manifest(args.backup, manifest)
        else:
            os.replace(out, m.path)
        print(f'  {m.rel}: {base.fmt_size(m.size)} -> {base.fmt_size(w.size)}')
    print(f'freed {base.fmt_size(freed)}' + (' (after deleting the backup folder)' if args.backup else ''))
    return 0
