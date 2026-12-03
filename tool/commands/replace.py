from __future__ import annotations

import os

from .. import cli as base

TMP = '.gowshrink.tmp'


def check_room(targets: list[str], after: dict[str, int], args, out_dir: str | None) -> dict[str, int]:
    sizes = {t: os.path.getsize(t) for t in targets if os.path.exists(t)}
    if out_dir:
        base._check_free(out_dir, sum(after.values()))
        return sizes
    folder = os.path.dirname(targets[0])
    base._check_free(folder, sum(after.values()))
    if args.backup:
        fresh = sum(sizes.get(t, 0) for t in targets
                    if not os.path.exists(os.path.join(args.backup, os.path.basename(t))))
        if fresh and os.stat(base._volume_dir(args.backup)).st_dev != os.stat(folder).st_dev:
            base._check_free(args.backup, fresh)
    return sizes


class Run:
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
        self.sizes = check_room(targets, after, args, self.out_dir)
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

    def replace(self, targets: list[str], stale: list[str] = ()) -> int:
        if self.out_dir:
            return 0
        if base.in_use(targets + list(stale)):
            self.discard()
            base.check_not_in_use(targets + list(stale))
        done = []
        try:
            for t in targets:
                self._replace_one(t)
                done.append(t)
            for t in stale:
                self._remove_one(t)
                done.append(t)
        except OSError as e:
            self.discard()
            print(f'[FAIL] {type(e).__name__}: {e}')
            if done:
                how = (f'restore them with: restore --backup "{self.args.backup}"' if self.args.backup
                       else 'there is no backup; verify the game files in the store')
                print(f'  {len(done)} of {len(targets) + len(stale)} files were already replaced and the others were not, '
                      f'so the game will not run; {how}')
            else:
                print('  nothing was replaced')
            return 1
        return 0

    def _keep_original(self, t: str) -> dict | None:
        name = os.path.basename(t)
        bpath = os.path.join(self.args.backup, name)
        info = {'target_dir': os.path.dirname(t), 'size': self.sizes.get(t, 0)}
        if not os.path.exists(bpath) and os.path.exists(t):
            base._move(t, bpath)
            self.manifest['files'][name] = info
            return info
        return info if os.path.exists(bpath) else None

    def _replace_one(self, t: str) -> None:
        out = self.outs[t]
        if not self.args.backup:
            os.replace(out, t)
            return
        info = self._keep_original(t)
        os.replace(out, t)
        if info is not None:
            self.manifest['files'].setdefault(os.path.basename(t), info).update(self.record)
        base._save_manifest(self.args.backup, self.manifest)

    def _remove_one(self, t: str) -> None:
        if not os.path.exists(t):
            return
        name = os.path.basename(t)
        if self.args.backup and not os.path.exists(os.path.join(self.args.backup, name)):
            info = self._keep_original(t)
            self.manifest['files'].setdefault(name, info).update(self.record)
            base._save_manifest(self.args.backup, self.manifest)
        else:
            os.remove(t)
