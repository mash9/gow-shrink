from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass

from . import cpk

EXT = '.usm'
ALIGN = 0x20
KIND_DATA, KIND_HEADER, KIND_END, KIND_META = 0, 1, 2, 3
SIG_CRID = b'CRID'
SIG_VIDEO = b'@SFV'
SIG_AUDIO = b'@SFA'
OFFSET_COLUMN = 'ofs_byte'
KNOWN_META = frozenset({'VIDEO_SEEKINFO', 'CUEPOINT_INFO'})
COPY = 8 << 20


class UsmError(Exception):
    pass


@dataclass
class Chunk:
    pos: int
    sig: bytes
    size: int
    channel: int
    kind: int
    payload: int
    padding: int


@dataclass
class Stream:
    filename: str
    sig: bytes
    channel: int


def read_chunks(path: str) -> list[Chunk]:
    size = os.path.getsize(path)
    out = []
    name = os.path.basename(path)
    with open(path, 'rb') as f:
        pos = 0
        while pos < size:
            f.seek(pos)
            h = f.read(16)
            if len(h) < 16:
                raise UsmError(f'{name}: chunk at {pos:#x} is cut short')
            sig = h[:4]
            n, = struct.unpack_from('>I', h, 4)
            payload = h[9]
            padding, = struct.unpack_from('>H', h, 10)
            total = 8 + n
            if not sig.isascii() or total < 16 or pos + total > size or payload + padding + 8 > total:
                raise UsmError(f'{name}: bad chunk at {pos:#x}')
            out.append(Chunk(pos, sig, total, h[12], h[15] & 3, payload, padding))
            pos += total
    if not out or out[0].sig != SIG_CRID:
        raise UsmError(f'{name}: not a USM file')
    return out


def _table(data: bytes, c: Chunk) -> tuple[cpk.Table, int] | None:
    start = 8 + c.payload
    i = data.find(b'@UTF', start, c.size - c.padding)
    if i < 0:
        return None
    return cpk.parse_table(data, i), i


def _read(f, c: Chunk) -> bytes:
    f.seek(c.pos)
    return f.read(c.size)


def streams(path: str) -> list[Stream]:
    chunks = read_chunks(path)
    with open(path, 'rb') as f:
        data = _read(f, chunks[0])
    t = _table(data, chunks[0])
    if t is None:
        raise UsmError(f'{os.path.basename(path)}: no stream table')
    out = []
    for r in t[0].rows:
        if r.get('chno') == 0xffff:
            continue
        out.append(Stream(r.get('filename') or '', struct.pack('>I', r.get('stmid', 0)), r.get('chno', 0)))
    return out


def removed_bytes(chunks: list[Chunk], drop: set[tuple[bytes, int]]) -> int:
    return sum(c.size for c in chunks if c.kind == KIND_DATA and (c.sig, c.channel) in drop)


@dataclass
class Written:
    size: int
    sha1: str
    removed: int
    seek_points: int


def write_without(path: str, out: str, drop: set[tuple[bytes, int]]) -> Written:
    chunks = read_chunks(path)
    name = os.path.basename(path)
    if any(c.pos % ALIGN or c.size % ALIGN for c in chunks):
        raise UsmError(f'{name}: chunks are not {ALIGN}-byte aligned')
    keep = [c for c in chunks if not (c.kind == KIND_DATA and (c.sig, c.channel) in drop)]
    moved = {}
    pos = 0
    for c in keep:
        moved[c.pos] = pos
        pos += c.size
    new_size = pos
    sha = hashlib.sha1()
    points = 0
    with open(path, 'rb') as f, open(out, 'wb') as g:
        for c in keep:
            if c.kind in (KIND_HEADER, KIND_META) or c.sig == SIG_CRID:
                data = bytearray(_read(f, c))
                t = _table(data, c)
                if t is not None:
                    table, at = t
                    if c.kind == KIND_META and table.name not in KNOWN_META:
                        raise UsmError(f'{name}: unknown metadata table {table.name}')
                    changed = False
                    for i, r in enumerate(table.rows):
                        if OFFSET_COLUMN in r:
                            old = r[OFFSET_COLUMN]
                            if old not in moved:
                                raise UsmError(f'{name}: seek point {old:#x} is not at a kept chunk')
                            table.set(i, OFFSET_COLUMN, moved[old])
                            points += 1
                            changed = True
                        if c.sig == SIG_CRID and r.get('chno') == 0xffff and 'filesize' in r:
                            table.set(i, 'filesize', new_size)
                            changed = True
                    if changed:
                        data[at:at + len(table.raw)] = table.raw
                data = bytes(data)
                g.write(data)
                sha.update(data)
                continue
            f.seek(c.pos)
            left = c.size
            while left:
                b = f.read(min(COPY, left))
                g.write(b)
                sha.update(b)
                left -= len(b)
    return Written(new_size, sha.hexdigest(), os.path.getsize(path) - new_size, points)


def verify(path: str, expect: Written, drop: set[tuple[bytes, int]]) -> list[str]:
    name = os.path.basename(path)
    try:
        chunks = read_chunks(path)
    except UsmError as e:
        return [str(e)]
    if os.path.getsize(path) != expect.size:
        return [f'{name}: {os.path.getsize(path)} bytes, expected {expect.size}']
    sha = hashlib.sha1()
    with open(path, 'rb') as f:
        while True:
            b = f.read(COPY)
            if not b:
                break
            sha.update(b)
    if sha.hexdigest() != expect.sha1:
        return [f'{name}: contents differ from what was written']
    errs = []
    if removed_bytes(chunks, drop):
        errs.append(f'{name}: data of a removed track is still there')
    starts = {c.pos: c for c in chunks}
    with open(path, 'rb') as f:
        for c in chunks:
            if c.kind not in (KIND_HEADER, KIND_META) and c.sig != SIG_CRID:
                continue
            t = _table(_read(f, c), c)
            if t is None:
                continue
            for r in t[0].rows:
                if OFFSET_COLUMN in r and getattr(starts.get(r[OFFSET_COLUMN]), 'sig', None) != c.sig:
                    errs.append(f'{name}: seek point {r[OFFSET_COLUMN]:#x} is not at a {c.sig.decode()} chunk')
                    break
                if c.sig == SIG_CRID and r.get('chno') == 0xffff and r.get('filesize') != expect.size:
                    errs.append(f'{name}: the stream table gives a different file size')
    return errs
