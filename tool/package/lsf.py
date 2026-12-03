from __future__ import annotations

import struct
from dataclasses import dataclass, field

import lz4.block
import lz4.frame

MAGIC = b'LSOF'
META = struct.Struct('<10IBBHI')
HEAD = 16 + META.size
ADJACENCY = 1
T_BYTE, T_SHORT, T_USHORT, T_INT, T_UINT = 1, 2, 3, 4, 5
T_BOOL = 19
STRINGS = (20, 21, 22, 23, 29, 30)


class LsfError(Exception):
    pass


@dataclass
class Node:
    name: str
    parent: int
    attrs: dict[str, tuple[int, bytes]] = field(default_factory=dict)

    def int(self, key: str) -> int | None:
        v = self.attrs.get(key)
        if v is None:
            return None
        t, raw = v
        fmt = {T_BYTE: '<B', T_SHORT: '<h', T_USHORT: '<H', T_INT: '<i', T_UINT: '<I', T_BOOL: '<B'}.get(t)
        if fmt is None or len(raw) != struct.calcsize(fmt):
            raise LsfError(f'{self.name}.{key}: type {t} is not an integer')
        return struct.unpack(fmt, raw)[0]

    def str(self, key: str) -> str | None:
        v = self.attrs.get(key)
        if v is None:
            return None
        t, raw = v
        if t not in STRINGS:
            raise LsfError(f'{self.name}.{key}: type {t} is not a string')
        return raw.split(b'\0', 1)[0].decode('utf-8', 'replace')


def version(data: bytes) -> int | None:
    if len(data) < 8 or data[:4] != MAGIC:
        return None
    return struct.unpack_from('<I', data, 4)[0]


def _section(data: bytes, o: int, usize: int, csize: int) -> tuple[bytes, int]:
    if not csize:
        if o + usize > len(data):
            raise LsfError('section runs past the end of the file')
        return data[o:o + usize], o + usize
    blob = data[o:o + csize]
    if len(blob) != csize:
        raise LsfError('section runs past the end of the file')
    try:
        out = lz4.frame.decompress(blob)
    except RuntimeError:
        try:
            out = lz4.block.decompress(blob, uncompressed_size=usize)
        except lz4.block.LZ4BlockError as e:
            raise LsfError(f'section does not decompress: {e}')
    if len(out) != usize:
        raise LsfError('section has the wrong size')
    return out, o + csize


def read(data: bytes) -> list[Node]:
    ver = version(data)
    if ver is None:
        raise LsfError('not an LSF file')
    if ver < 6:
        raise LsfError(f'LSF version {ver} is not supported')
    if len(data) < HEAD:
        raise LsfError('LSF header is cut short')
    m = META.unpack_from(data, 16)
    o = HEAD
    secs = []
    for k in range(5):
        b, o = _section(data, o, m[2 * k], m[2 * k + 1])
        secs.append(b)
    names_raw, _, nodes_raw, attrs_raw, values = secs
    names = []
    p = 4
    try:
        for _ in range(struct.unpack_from('<I', names_raw, 0)[0]):
            n, = struct.unpack_from('<H', names_raw, p)
            p += 2
            row = []
            for _ in range(n):
                size, = struct.unpack_from('<H', names_raw, p)
                p += 2
                row.append(names_raw[p:p + size].decode('utf-8', 'replace'))
                p += size
            names.append(row)
    except struct.error:
        raise LsfError('name table is cut short')

    def name(h: int) -> str:
        try:
            return names[h >> 16][h & 0xffff]
        except IndexError:
            raise LsfError(f'name {h:#x} is not in the name table')

    adj = m[13] == ADJACENCY
    size = 16 if adj else 12
    nodes = []
    first = []
    for i in range(len(nodes_raw) // size):
        if adj:
            h, parent, _, fa = struct.unpack_from('<Iiii', nodes_raw, i * size)
        else:
            h, fa, parent = struct.unpack_from('<Iii', nodes_raw, i * size)
        nodes.append(Node(name(h), parent))
        first.append(fa)
    attrs = []
    off = 0
    for i in range(len(attrs_raw) // size):
        if adj:
            h, tl, nxt, voff = struct.unpack_from('<IIiI', attrs_raw, i * size)
            owner = None
        else:
            h, tl, owner = struct.unpack_from('<IIi', attrs_raw, i * size)
            voff, nxt = off, None
        t, n = tl & 0x3f, tl >> 6
        if voff + n > len(values):
            raise LsfError('attribute value runs past the value table')
        attrs.append((name(h), t, values[voff:voff + n], nxt, owner))
        off = voff + n
    if adj:
        for node, j in zip(nodes, first):
            seen = 0
            while 0 <= j < len(attrs) and seen <= len(attrs):
                k, t, raw, nxt, _ = attrs[j]
                node.attrs[k] = (t, raw)
                j = nxt
                seen += 1
    else:
        for k, t, raw, _, owner in attrs:
            if not 0 <= owner < len(nodes):
                raise LsfError(f'attribute {k} belongs to node {owner} of {len(nodes)}')
            nodes[owner].attrs[k] = (t, raw)
    return nodes
