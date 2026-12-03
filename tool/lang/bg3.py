from __future__ import annotations

import os
from dataclasses import dataclass

LOCALIZATION = 'Localization'
ALWAYS = 'english'
LANGUAGES = {
    'brazilianportuguese': 'Portuguese (Brazil)',
    'chinese': 'Chinese (Simplified)',
    'chinesetraditional': 'Chinese (Traditional)',
    'french': 'French',
    'german': 'German',
    'italian': 'Italian',
    'japanese': 'Japanese',
    'korean': 'Korean',
    'latinspanish': 'Spanish (Latin America)',
    'polish': 'Polish',
    'russian': 'Russian',
    'spanish': 'Spanish (Spain)',
    'turkish': 'Turkish',
    'ukrainian': 'Ukrainian',
}


@dataclass(frozen=True)
class Language:
    key: str
    folder: str
    path: str
    size: int


def _size(path: str) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for n in files:
            total += os.path.getsize(os.path.join(root, n))
    return total


def base_pack(data_dir: str) -> str:
    return os.path.join(data_dir, LOCALIZATION, 'English.pak')


def installed(data_dir: str) -> dict[str, Language]:
    root = os.path.join(data_dir, LOCALIZATION)
    out = {}
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if not os.path.isdir(path) or not any(n.lower().endswith('.pak') for n in os.listdir(path)):
            continue
        out[name.lower()] = Language(name.lower(), name, path, _size(path))
    return out
