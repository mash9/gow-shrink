from __future__ import annotations

import os
import struct
import zlib

from .. import uepak

KEY_SIZE = 32
KEYS: tuple[bytes, ...] = ()
LAYOUT = uepak.Layout(footer_extra=2, head_extra=1)
SIG_MAGIC = 0x73832DAA
SIG_CHUNK = 0x10000
FILEHASH = 'filehash.dat'


def parse_key(text: str) -> bytes:
    raw = bytes.fromhex(''.join(text.split()).removeprefix('0x'))
    if len(raw) != KEY_SIZE:
        raise uepak.PakError(f'an AES key must be {KEY_SIZE} bytes of hex, got {len(raw)} bytes')
    return raw


def set_keys(keys) -> None:
    global KEYS
    KEYS = tuple(dict.fromkeys(keys))


def open_pak(path: str) -> uepak.Pak:
    try:
        return uepak.Pak.open(path, KEYS, LAYOUT)
    except uepak.PakError as e:
        if 'none of the given keys' not in str(e):
            raise
        raise uepak.PakError(f'{os.path.basename(path)}: {e}; set "aes_key" for bmw in keys.json') from None


def find_paks(paths) -> list[str]:
    return uepak.find_paks(paths)


def sig_path(pak_path: str) -> str:
    return pak_path[:-4] + '.sig'


def read_sig(path: str) -> tuple[bytes, list[int]]:
    with open(path, 'rb') as f:
        b = f.read()
    magic, version, n = struct.unpack_from('<IIi', b)
    if magic != SIG_MAGIC or version != 1 or not 0 <= n <= len(b):
        raise uepak.PakError(f'{os.path.basename(path)} is not a pak signature file')
    head = 12 + n
    count, = struct.unpack_from('<i', b, head)
    if len(b) != head + 4 + 4 * count:
        raise uepak.PakError(f'{os.path.basename(path)} has an unexpected size')
    return b[:head], list(struct.unpack_from(f'<{count}I', b, head + 4))


def chunk_crcs(pak_path: str) -> list[int]:
    out = []
    with open(pak_path, 'rb') as f:
        while True:
            b = f.read(SIG_CHUNK)
            if not b:
                break
            out.append(zlib.crc32(b))
    return out


def sig_bytes(head: bytes, crcs: list[int]) -> bytes:
    return head + struct.pack(f'<i{len(crcs)}I', len(crcs), *crcs)


def sig_matches(pak_path: str, sig: str) -> bool:
    _, crcs = read_sig(sig)
    return crcs == chunk_crcs(pak_path)


def read_filehash(path: str) -> list[tuple[str, int]]:
    with open(path, encoding='utf-8-sig') as f:
        out = []
        for line in f.read().splitlines():
            if not line.strip():
                continue
            name, _, size = line.rpartition(':')
            out.append((name, int(size)))
    return out


def filehash_text(rows: list[tuple[str, int]]) -> str:
    return '﻿' + ''.join(f'{n}:{s}\n' for n, s in rows)


def update_filehash(rows: list[tuple[str, int]], sizes: dict[str, int]) -> list[tuple[str, int]]:
    return [(n, sizes.get(n, s)) for n, s in rows]
