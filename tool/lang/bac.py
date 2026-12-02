from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from ..package import usm

MOVIE_DIRS = ('Movies', 'MoviesStereo')
LANGUAGES = {'english': 'Eng', 'french': 'Fra', 'italian': 'Ita', 'german': 'Ger', 'spanish': 'Spa'}
_TAG = re.compile(r'_([A-Za-z]+)\.[A-Za-z]+\.wav$')


def track_language(filename: str) -> str | None:
    m = _TAG.search(filename)
    if not m:
        return None
    tag = m.group(1).lower()
    return next((k for k, v in LANGUAGES.items() if v.lower() == tag), None)


@dataclass
class Movie:
    path: str
    rel: str
    size: int
    tracks: dict[str, set[tuple[bytes, int]]]
    sizes: dict[str, int]
    drop: set[tuple[bytes, int]] = field(default_factory=set)

    @property
    def removed(self) -> int:
        return sum(self.sizes[k] for k in self.tracks if self.tracks[k] & self.drop)


def movies(game_dir: str) -> list[str]:
    out = []
    for d in MOVIE_DIRS:
        folder = os.path.join(game_dir, d)
        if os.path.isdir(folder):
            out += sorted(os.path.join(folder, n) for n in os.listdir(folder) if n.lower().endswith(usm.EXT))
    return out


def read_movie(path: str, source: str, game_dir: str) -> Movie:
    chunks = usm.read_chunks(source)
    tracks: dict[str, set[tuple[bytes, int]]] = {}
    for s in usm.streams(source):
        lang = track_language(s.filename) if s.sig == usm.SIG_AUDIO else None
        if lang:
            tracks.setdefault(lang, set()).add((s.sig, s.channel))
    sizes = {k: usm.removed_bytes(chunks, v) for k, v in tracks.items()}
    return Movie(path, os.path.relpath(path, game_dir), os.path.getsize(source), tracks, sizes)


def installed(found: list[Movie]) -> dict[str, int]:
    out: dict[str, int] = {}
    for m in found:
        for k, n in m.sizes.items():
            if n:
                out[k] = out.get(k, 0) + n
    return {k: out[k] for k in LANGUAGES if k in out}


def plan(found: list[Movie], keep: set[str]) -> list[Movie]:
    for m in found:
        m.drop = set().union(*(v for k, v in m.tracks.items() if k not in keep)) if m.tracks else set()
    return [m for m in found if m.removed]
