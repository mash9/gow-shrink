from __future__ import annotations

import collections
import glob
import os
import struct
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable

import numpy as np

Progress = Callable[[int, int], None]

HEADER_MAGIC = b'CPK '
TOC_MAGIC = b'TOC '
ETOC_MAGIC = b'ETOC'
UTF_MAGIC = b'@UTF'
LAYLA_MAGIC = b'CRILAYLA'
LAYLA_RAW = 0x100
TOC_CRC_INIT = 0xdeadbeef
COPY_CHUNK = 8 << 20
MASK = 0xffffffff
MIN_MARGIN = 0


class CpkError(Exception):
    pass


_TYPES = {0: 'B', 1: 'b', 2: 'H', 3: 'h', 4: 'I', 5: 'i', 6: 'Q', 7: 'q', 8: 'f', 9: 'd'}
_PER_ROW = 0x50
_CONSTANT = (0x30, 0x70)


@dataclass
class Table:
    name: str
    columns: list[str]
    rows: list[dict]
    where: list[dict[str, tuple[int, str]]]
    raw: bytearray

    def set(self, row: int, column: str, value) -> None:
        if column not in self.where[row]:
            raise CpkError(f'{self.name}: column {column} is not stored per row')
        pos, fmt = self.where[row][column]
        struct.pack_into('>' + fmt, self.raw, pos, value)
        self.rows[row][column] = value


def parse_table(buf: bytes, start: int = 0) -> Table:
    if buf[start:start + 4] != UTF_MAGIC:
        raise CpkError('@UTF table expected')
    size, = struct.unpack_from('>I', buf, start + 4)
    raw = bytearray(buf[start:start + 8 + size])
    if len(raw) != 8 + size:
        raise CpkError('@UTF table is cut short')
    b = 8
    _, rows_off, str_off, data_off, name_off, ncol, row_len, nrows = struct.unpack_from('>HHIIIHHI', raw, b)

    def text(o: int) -> str:
        p = b + str_off + o
        return raw[p:raw.index(0, p)].decode('utf-8', 'replace')

    def value(kind: int, p: int):
        if kind in _TYPES:
            fmt = _TYPES[kind]
            return struct.unpack_from('>' + fmt, raw, p)[0], p + struct.calcsize(fmt)
        if kind == 0xA:
            o, = struct.unpack_from('>I', raw, p)
            return text(o), p + 4
        if kind == 0xB:
            o, n = struct.unpack_from('>II', raw, p)
            return bytes(raw[b + data_off + o:b + data_off + o + n]), p + 8
        raise CpkError(f'unknown @UTF column type {kind}')

    p = b + 24
    cols = []
    for _ in range(ncol):
        flags = raw[p]
        no, = struct.unpack_from('>I', raw, p + 1)
        p += 5
        storage, kind = flags & 0xF0, flags & 0x0F
        const = None
        if storage in _CONSTANT:
            const, p = value(kind, p)
        cols.append((text(no), storage, kind, const))
    rows, where = [], []
    for r in range(nrows):
        p = b + rows_off + r * row_len
        row, pos = {}, {}
        for name, storage, kind, const in cols:
            if storage == _PER_ROW:
                if kind in _TYPES:
                    pos[name] = (p, _TYPES[kind])
                row[name], p = value(kind, p)
            else:
                row[name] = const
        rows.append(row)
        where.append(pos)
    return Table(text(name_off), [c[0] for c in cols], rows, where, raw)


_POW_CHUNK = 1 << 20
_POWERS = np.cumprod(np.concatenate([np.ones(1, np.uint32), np.full(_POW_CHUNK - 1, 0x301, np.uint32)]),
                     dtype=np.uint32)[::-1].copy()


def _hash_update(h: int, data) -> int:
    a = np.frombuffer(data, np.uint8)
    for i in range(0, len(a), _POW_CHUNK):
        c = a[i:i + _POW_CHUNK]
        n = len(c)
        s = int((c.astype(np.uint32) * _POWERS[_POW_CHUNK - n:]).sum(dtype=np.uint32))
        h = (h * pow(0x301, n, 1 << 32) + s) & MASK
    return h


def _hash_final(h: int) -> int:
    return ~(h or 1) & MASK


def crc(data, init: int | None = None) -> int:
    return _hash_final(_hash_update(len(data) if init is None else init, data))


class Hasher:
    def __init__(self, total: int):
        self.h = total

    def update(self, data) -> None:
        self.h = _hash_update(self.h, data)

    def digest(self) -> int:
        return _hash_final(self.h)


@dataclass
class Entry:
    index: int
    dir: str
    name: str
    size: int
    extract: int
    offset: int
    crc: int
    id: int

    @property
    def path(self) -> str:
        return f'{self.dir}/{self.name}' if self.dir else self.name

    @property
    def compressed(self) -> bool:
        return self.size != self.extract


@dataclass
class Cpk:
    path: str
    file_size: int
    head: bytes
    header: Table
    toc: Table
    toc_head: bytes
    etoc: bytes
    entries: list[Entry]
    align: int

    @classmethod
    def open(cls, path: str) -> 'Cpk':
        size = os.path.getsize(path)
        with open(path, 'rb') as f:
            first = f.read(0x800)
            if first[:4] != HEADER_MAGIC:
                raise CpkError(f'{os.path.basename(path)}: not a CPK file')
            header = parse_table(first, 0x10)
            h = header.rows[0]
            for k in ('Itoc', 'Gtoc', 'Htoc', 'Hgtoc'):
                if h.get(k + 'Offset'):
                    raise CpkError(f'{os.path.basename(path)}: {k} tables are not supported')
            if h.get('Codec') or h.get('CrcMode'):
                raise CpkError(f'{os.path.basename(path)}: codec {h.get("Codec")} / crc mode '
                               f'{h.get("CrcMode")} not supported')
            toc_off, toc_size = h.get('TocOffset'), h.get('TocSize')
            content_off, content_size = h.get('ContentOffset'), h.get('ContentSize')
            etoc_off, etoc_size = h.get('EtocOffset'), h.get('EtocSize')
            if None in (toc_off, toc_size, content_off, content_size, etoc_off, etoc_size):
                raise CpkError(f'{os.path.basename(path)}: unsupported header layout')
            if not (toc_off == 0x800 and toc_off + toc_size <= content_off
                    and content_off + content_size == etoc_off and etoc_off + etoc_size == size):
                raise CpkError(f'{os.path.basename(path)}: unsupported layout '
                               f'(toc {toc_off:#x}+{toc_size:#x}, content {content_off:#x}+{content_size:#x}, '
                               f'etoc {etoc_off:#x}+{etoc_size:#x}, file {size:#x})')
            f.seek(0)
            head = f.read(content_off)
            f.seek(etoc_off)
            etoc = f.read(etoc_size)
        toc_head = head[toc_off:toc_off + 0x10]
        if toc_head[:4] != TOC_MAGIC or etoc[:4] != ETOC_MAGIC:
            raise CpkError(f'{os.path.basename(path)}: TOC or ETOC missing')
        toc = parse_table(head, toc_off + 0x10)
        need = ('FileSize', 'ExtractSize', 'FileOffset', 'CRC')
        if any(c not in toc.where[0] for c in need) if toc.rows else False:
            raise CpkError(f'{os.path.basename(path)}: TOC columns {need} must be stored per row')
        entries = []
        for i, r in enumerate(toc.rows):
            entries.append(Entry(i, r.get('DirName') or '', r.get('FileName') or '', r['FileSize'],
                                 r['ExtractSize'], toc_off + r['FileOffset'], r['CRC'], r.get('ID') or 0))
        for e in entries:
            if e.offset < content_off or e.offset + e.size > etoc_off:
                raise CpkError(f'{os.path.basename(path)}: {e.path} lies outside the content area')
        return cls(path, size, head, header, toc, toc_head, etoc, entries, h.get('Align') or 2048)

    @property
    def toc_offset(self) -> int:
        return self.header.rows[0]['TocOffset']

    @property
    def content_offset(self) -> int:
        return self.header.rows[0]['ContentOffset']

    def read(self, e: Entry, f=None) -> bytes:
        if f is None:
            with open(self.path, 'rb') as fh:
                return self.read(e, fh)
        f.seek(e.offset)
        data = f.read(e.size)
        if len(data) != e.size:
            raise CpkError(f'{self.path}: {e.path} is cut short')
        return data

    def extract(self, e: Entry, f=None) -> bytes:
        data = self.read(e, f)
        if e.compressed:
            data = decompress(data)
        if len(data) != e.extract:
            raise CpkError(f'{e.path}: extracted {len(data)} bytes, expected {e.extract}')
        return data


def find_cpks(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += sorted(glob.glob(os.path.join(p, '*.cpk')))
        elif p.lower().endswith('.cpk') and os.path.isfile(p):
            out.append(p)
    return list(dict.fromkeys(os.path.abspath(p) for p in out))


class _Bits:
    def __init__(self, data: bytes, pos: int):
        self.data = data
        self.pos = pos
        self.pool = 0
        self.left = 0

    def get(self, n: int) -> int:
        v = 0
        while n:
            if not self.left:
                self.pool = self.data[self.pos]
                self.pos -= 1
                self.left = 8
            t = self.left if self.left < n else n
            v = (v << t) | ((self.pool >> (self.left - t)) & ((1 << t) - 1))
            self.left -= t
            n -= t
        return v


def _layla_head(data: bytes) -> tuple[int, int]:
    if data[:8] != LAYLA_MAGIC or len(data) < 0x10:
        raise CpkError('CRILAYLA header expected')
    usize, hoff = struct.unpack_from('<II', data, 8)
    if 0x10 + hoff + LAYLA_RAW != len(data):
        raise CpkError('CRILAYLA sizes do not match the data')
    return usize, hoff


def _decode(data: bytes, stop: int | None = None):
    usize, hoff = _layla_head(data)
    out = bytearray(usize + LAYLA_RAW)
    out[:LAYLA_RAW] = data[0x10 + hoff:]
    bits = _Bits(data, 0x10 + hoff - 1)
    end = LAYLA_RAW + usize - 1
    done = 0
    while done < usize:
        if stop is not None:
            if end - done < stop:
                break
            saved = (bits.pos, bits.pool, bits.left, done)
        if bits.get(1):
            ref = end - done + bits.get(13) + 3
            n = 3
            for width in (2, 3, 5, 8):
                v = bits.get(width)
                n += v
                if v != (1 << width) - 1:
                    break
            else:
                while True:
                    v = bits.get(8)
                    n += v
                    if v != 255:
                        break
            if n > usize - done:
                raise CpkError('CRILAYLA back reference runs past the start')
            for _ in range(n):
                out[end - done] = out[ref]
                ref -= 1
                done += 1
        else:
            out[end - done] = bits.get(8)
            done += 1
        if stop is not None and end - done + 1 < stop:
            bits.pos, bits.pool, bits.left, done = saved
            break
    return out, bits, end - done


def decompress(data: bytes) -> bytes:
    out, _, _ = _decode(data)
    return bytes(out)


class _Writer:
    def __init__(self, head: list[int], used_bits: int):
        self.out = head
        self.used = used_bits

    def put(self, n: int, v: int) -> None:
        while n:
            if self.used == 8 or not self.out:
                self.out.append(0)
                self.used = 0
            t = min(8 - self.used, n)
            part = (v >> (n - t)) & ((1 << t) - 1)
            self.out[-1] |= part << (8 - self.used - t)
            self.used += t
            n -= t


def _pack(stream: list[int], usize: int, raw: bytes) -> bytes:
    pad = 4 + (-(len(stream) + 4)) % 4
    area = bytes(pad) + bytes(reversed(stream))
    return LAYLA_MAGIC + struct.pack('<II', usize, len(area)) + area + raw


def recompress_head(data: bytes, plain: bytes, limit: int) -> bytes:
    usize, hoff = _layla_head(data)
    if len(plain) != usize + LAYLA_RAW:
        raise CpkError('new data must keep the extracted size')
    if limit <= LAYLA_RAW:
        return data[:0x10 + hoff] + plain[:LAYLA_RAW]
    out, bits, nxt = _decode(data, stop=limit)
    if bytes(out[nxt + 1:]) != plain[nxt + 1:]:
        raise CpkError('bytes after the changed range differ')
    top = 0x10 + hoff - 1
    stream = list(reversed(data[bits.pos + 1:top + 1])) if bits.pos < top else []
    used = 8 - bits.left if stream else 8
    if stream and bits.left:
        stream[-1] &= (0xFF << bits.left) & 0xFF
    w = _Writer(stream, used)
    _encode_down(w, plain, nxt, LAYLA_RAW + usize - 1)
    return _pack(w.out, usize, plain[:LAYLA_RAW])


MAX_DIST = 8194
_CANDIDATES = 16


def _put_length(w: _Writer, n: int) -> None:
    m = n - 3
    for width in (2, 3, 5, 8):
        top = (1 << width) - 1
        if m < top:
            w.put(width, m)
            return
        w.put(width, top)
        m -= top
    while True:
        w.put(8, min(m, 255))
        if m < 255:
            return
        m -= 255


def _encode_down(w: _Writer, plain: bytes, start: int, end: int) -> None:
    table: dict[bytes, list[int]] = {}
    added = min(end, start + MAX_DIST) + 1
    i = start
    while i >= LAYLA_RAW:
        while added - 1 >= i + 3:
            added -= 1
            q = added
            if q - 2 >= 0:
                table.setdefault(plain[q - 2:q + 1], []).append(q)
        best, dist = 0, 0
        if i - 2 >= LAYLA_RAW:
            cands = table.get(plain[i - 2:i + 1], ())
            limit = i - LAYLA_RAW + 1
            for q in reversed(cands[-_CANDIDATES:]):
                d = q - i
                if d > MAX_DIST:
                    break
                n = 0
                while n < limit and plain[i - n] == plain[q - n]:
                    n += 1
                if n > best:
                    best, dist = n, d
                    if n == limit:
                        break
        if best >= 3:
            w.put(1, 1)
            w.put(13, dist - 3)
            _put_length(w, best)
            i -= best
        else:
            w.put(9, plain[i])
            i -= 1


def _layla_margin_seq(data: bytes) -> int:
    usize, hoff = _layla_head(data)
    bits = _Bits(data, 0x10 + hoff - 1)
    end = LAYLA_RAW + usize - 1
    done = 0
    worst = 1 << 62
    while done < usize:
        if bits.get(1):
            bits.get(13)
            n = 3
            for width in (2, 3, 5, 8):
                v = bits.get(width)
                n += v
                if v != (1 << width) - 1:
                    break
            else:
                while True:
                    v = bits.get(8)
                    n += v
                    if v != 255:
                        break
        else:
            bits.get(8)
            n = 1
        done += n
        unread = bits.pos + 1 if bits.left else bits.pos
        m = end - done - unread
        if m < worst:
            worst = m
    return worst


SYNC_MIN_BITS = 1 << 20
_SYNC_SPAN = 16384
_SYNC_OVERLAP = 12288
_SYNC_GROUP = 2048


def _length_table() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    k = np.arange(1024)
    v2, v3, v5 = k >> 8, (k >> 5) & 7, k & 31
    a, b = v2 == 3, (v2 == 3) & (v3 == 7)
    c = b & (v5 == 31)
    n = 3 + v2 + a * v3 + b * v5
    bits = 16 + 3 * a + 5 * b
    return n.astype(np.int64), bits.astype(np.int64), c


_LEN_N, _LEN_BITS, _LEN_MORE = _length_table()


def _read_bits(rev: np.ndarray, p: np.ndarray, nbytes: int) -> np.ndarray:
    i = p >> 3
    w = rev[i].astype(np.int64)
    for j in range(1, nbytes):
        w = (w << 8) | rev[i + j]
    return w << (p & 7)


def _tokens(rev: np.ndarray, p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    x = _read_bits(rev, p, 6) & ((1 << 48) - 1)
    ref = (x >> 47) != 0
    k = (x >> 24) & 1023
    n = np.where(ref, _LEN_N[k], 1)
    bits = np.where(ref, _LEN_BITS[k], 9)
    more = np.flatnonzero(ref & _LEN_MORE[k])
    while more.size:
        q = p[more] + bits[more]
        v = (_read_bits(rev, q, 2) >> 8) & 255
        n[more] += v
        bits[more] += 8
        more = more[v == 255]
    return n, bits


def _walk(rev: np.ndarray, starts: np.ndarray, steps: int) -> tuple[np.ndarray, np.ndarray]:
    pos = np.empty((steps + 1, len(starts)), np.int64)
    cnt = np.empty((steps, len(starts)), np.int64)
    limit = (len(rev) - 16) * 8
    p = np.minimum(starts, limit)
    for t in range(steps):
        pos[t] = p
        cnt[t], b = _tokens(rev, p)
        p = np.minimum(p + b, limit)
    pos[steps] = p
    return pos, cnt


def layla_margin(data: bytes) -> int:
    usize, hoff = _layla_head(data)
    nbits = hoff * 8
    if nbits < SYNC_MIN_BITS:
        return _layla_margin_seq(data)
    S, M = _SYNC_SPAN, _SYNC_OVERLAP
    steps = (S + M) // 9 + 2
    rev = np.concatenate((np.frombuffer(data, np.uint8, hoff, 0x10)[::-1],
                          np.zeros((S + M) // 8 + 4096, np.uint8)))
    top = 0x10 + hoff - 1
    end = LAYLA_RAW + usize - 1
    walkers = -(-nbits // S)
    carry = done = 0
    worst = 1 << 62
    for g in range(0, walkers, _SYNC_GROUP):
        k = min(_SYNC_GROUP, walkers - g)
        base = g * S
        starts = base + np.arange(k, dtype=np.int64) * S
        starts[0] = carry
        pos, cnt = _walk(rev, starts, steps)
        rel = pos[:steps] - base
        span = k * S + S + M + 64
        own = rel < (np.arange(k, dtype=np.int64) * S + S + M)[None, :]
        cut = np.where(own, np.minimum(rel, span), span)
        seen = np.zeros((2, span + 1), bool)
        seen[0, cut[:, 0::2].ravel()] = True
        seen[1, cut[:, 1::2].ravel()] = True
        seen[:, span] = False
        lo = np.empty(k, np.int64)
        hi = np.empty(k, np.int64)
        lo[0] = carry
        if k > 1:
            cols = np.arange(1, k)
            hit = seen[((cols - 1) % 2)[None, :], cut[:, 1:]] & (pos[:steps, 1:] < starts[1:] + M)
            first = pos[hit.argmax(axis=0), cols]
            bad = set((np.flatnonzero(~hit.any(axis=0)) + 1).tolist())
            while bad:
                fix = np.array(sorted(j for j in bad if j - 1 not in bad), np.int64)
                prev = pos[:steps, fix - 1]
                r = prev[(prev >= starts[fix]).argmax(axis=0), np.arange(len(fix))]
                pos[:, fix], cnt[:, fix] = _walk(rev, r, steps)
                first[fix - 1] = r
                for j in fix.tolist():
                    bad.discard(j)
                    if j + 1 < k:
                        m = np.isin(pos[:steps, j + 1], pos[:steps, j]) & (pos[:steps, j + 1] < starts[j + 1] + M)
                        if m.any():
                            first[j] = pos[m.argmax(), j + 1]
                            bad.discard(j + 1)
                        else:
                            bad.add(j + 1)
            lo[1:] = first
            hi[:-1] = first
        tail = pos[:steps, k - 1] >= base + k * S
        if not tail.any():
            return _layla_margin_seq(data)
        hi[k - 1] = pos[tail.argmax(), k - 1]
        sel = ((pos[:steps] >= lo) & (pos[:steps] < hi)).T
        n = cnt.T[sel]
        after = pos[1:].T[sel]
        total = done + np.cumsum(n)
        stop = np.searchsorted(total, usize)
        if stop < len(total):
            total, after = total[:stop + 1], after[:stop + 1]
        worst = min(worst, int((end - total - top + (after >> 3)).min()))
        done = int(total[-1])
        carry = int(hi[k - 1])
        if done >= usize:
            return worst
    return _layla_margin_seq(data)


def inplace_safe(data: bytes) -> bool:
    return data[:8] != LAYLA_MAGIC or layla_margin(data) >= MIN_MARGIN


def compress_literal(plain: bytes) -> bytes:
    if len(plain) < LAYLA_RAW:
        raise CpkError('data too small for CRILAYLA')
    w = _Writer([], 8)
    for i in range(len(plain) - 1, LAYLA_RAW - 1, -1):
        w.put(9, plain[i])
    return _pack(w.out, len(plain) - LAYLA_RAW, plain[:LAYLA_RAW])


@dataclass
class Replacement:
    data: bytes
    extract: int
    crc: int


def replacement(stored: bytes, extract: int) -> Replacement:
    return Replacement(stored, extract, crc(stored))


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a


def write(cpk: Cpk, source: str, out: str, changes: dict[int, Replacement | Callable[[], Replacement]],
          progress: Progress | None = None) -> dict[int, tuple[int, int, int]]:
    order = sorted(cpk.entries, key=lambda e: (e.offset, e.index))
    shared: dict[tuple[int, int], list[Entry]] = {}
    for e in order:
        shared.setdefault((e.offset, e.size), []).append(e)
    for e in order:
        group = shared[(e.offset, e.size)]
        if e.index in changes and len(group) > 1 and e.size:
            raise CpkError(f'{e.path} shares its data with another entry')
    toc = Table(cpk.toc.name, cpk.toc.columns, [dict(r) for r in cpk.toc.rows], cpk.toc.where,
                bytearray(cpk.toc.raw))
    header = Table(cpk.header.name, cpk.header.columns, [dict(r) for r in cpk.header.rows], cpk.header.where,
                   bytearray(cpk.header.raw))
    total = sum(e.size for e in order)
    done = 0
    placed: dict[tuple[int, int], int] = {}
    expect: dict[int, tuple[int, int, int]] = {}
    toc_off = cpk.toc_offset
    with open(source, 'rb') as src, open(out, 'wb') as dst:
        dst.write(cpk.head)
        pos = cpk.content_offset
        for e in order:
            key = (e.offset, e.size)
            if e.index not in changes and key in placed:
                off = placed[key]
                size, extract, c = e.size, e.extract, e.crc
            else:
                pos = _align(pos, cpk.align)
                dst.seek(pos)
                off = pos
                ch = changes.get(e.index)
                if ch is not None:
                    r = ch() if callable(ch) else ch
                    packed = r.data[:8] == LAYLA_MAGIC
                    if packed != (len(r.data) != r.extract) or len(r.data) > r.extract:
                        raise CpkError(f'{e.path}: {len(r.data)} stored bytes do not fit extracted size {r.extract}')
                    dst.write(r.data)
                    size, extract, c = len(r.data), r.extract, r.crc
                else:
                    src.seek(e.offset)
                    left = e.size
                    while left:
                        buf = src.read(min(COPY_CHUNK, left))
                        if not buf:
                            raise CpkError(f'{source}: {e.path} is cut short')
                        dst.write(buf)
                        left -= len(buf)
                    size, extract, c = e.size, e.extract, e.crc
                pos += size
                if e.index not in changes:
                    placed[key] = off
            toc.set(e.index, 'FileOffset', off - toc_off)
            if size != e.size:
                toc.set(e.index, 'FileSize', size)
            if extract != e.extract:
                toc.set(e.index, 'ExtractSize', extract)
            if c != e.crc:
                toc.set(e.index, 'CRC', c)
            expect[e.index] = (off, size, c)
            done += e.size
            if progress:
                progress(done, total)
        etoc_off = _align(pos, cpk.align)
        dst.seek(etoc_off)
        dst.write(cpk.etoc)
        dst.truncate()
        h = header.rows[0]
        header.set(0, 'ContentSize', etoc_off - cpk.content_offset)
        header.set(0, 'EtocOffset', etoc_off)
        sizes = [r['FileSize'] for r in toc.rows]
        extracts = [r['ExtractSize'] for r in toc.rows]
        if 'EnabledPackedSize' in header.where[0]:
            header.set(0, 'EnabledPackedSize', 2 * sum(extracts))
        if 'EnabledDataSize' in header.where[0]:
            header.set(0, 'EnabledDataSize', sum(sizes) + sum(extracts))
        header.set(0, 'TocCrc', crc(bytes(toc.raw), TOC_CRC_INIT))
        if h['TocSize'] != len(toc.raw) + 0x10:
            raise CpkError('TOC size changed')
        dst.seek(0x10)
        dst.write(header.raw)
        dst.seek(toc_off + 0x10)
        dst.write(toc.raw)
    if progress and not total:
        progress(0, 0)
    return expect


def _read_magic(f, e: Entry) -> bytes:
    f.seek(e.offset)
    return f.read(8)


def verify(path: str, expect: dict[int, tuple[int, int, int]] | None, deep: set[int] | None = None,
           progress: Progress | None = None) -> list[str]:
    errs = []
    try:
        c = Cpk.open(path)
    except (CpkError, OSError) as e:
        return [str(e)]
    h = c.header.rows[0]
    toc_crc = crc(bytes(c.toc.raw), TOC_CRC_INIT)
    if h.get('TocCrc') != toc_crc:
        errs.append(f'TOC CRC {h.get("TocCrc"):#x} != {toc_crc:#x}')
    if expect is not None and len(c.entries) != len(expect):
        errs.append(f'{len(c.entries)} entries, expected {len(expect)}')
    for e in c.entries:
        want = expect.get(e.index) if expect is not None else None
        if want and (e.offset, e.size, e.crc) != want:
            errs.append(f'{e.path}: offset/size/crc {(e.offset, e.size, e.crc)} != {want}')
    with open(path, 'rb') as f:
        for e in c.entries:
            if e.size and (_read_magic(f, e) == LAYLA_MAGIC) != e.compressed:
                errs.append(f'{e.path}: stored as {"CRILAYLA" if e.compressed else "raw"} data, '
                            f'but size {e.size} / extracted {e.extract} say otherwise')
    check = [e for e in c.entries if deep is None or e.index in deep]
    total = sum(e.size for e in check)
    done = 0
    with open(path, 'rb') as f:
        for e in check:
            hs = Hasher(e.size)
            f.seek(e.offset)
            left = e.size
            while left:
                buf = f.read(min(COPY_CHUNK, left))
                if not buf:
                    errs.append(f'{e.path}: cut short')
                    break
                hs.update(buf)
                left -= len(buf)
            if hs.digest() != e.crc:
                errs.append(f'{e.path}: data CRC {hs.digest():#x} != {e.crc:#x}')
            done += e.size
            if progress:
                progress(done, total)
            if len(errs) > 20:
                break
    if progress and not total:
        progress(0, 0)
    return errs


MIN_PACK = 4096


def layla_compress(data: bytes) -> bytes:
    try:
        import cricodecs
    except ImportError:
        raise CpkError('the cricodecs package is needed to compress CPK entries (python -m pip install cricodecs)')
    k = cricodecs.cpk.Cpk.create()
    k.add_bytes(bytes(data), 'a/b', compress=True)
    blob = k.save_bytes()
    back = cricodecs.cpk.Cpk.load_bytes(blob)
    info = back.file_info(0)
    if not info.is_compressed:
        return bytes(data)
    for base in (0, 0x800):
        packed = blob[base + info.file_offset:base + info.file_offset + info.file_size]
        if packed[:8] == LAYLA_MAGIC:
            break
    else:
        raise CpkError('cricodecs output has no CRILAYLA data')
    usize, hoff = _layla_head(packed)
    if usize + LAYLA_RAW != len(data) or back.file_bytes(0) != data:
        raise CpkError('cricodecs output does not decode to the input')
    return packed


def pack_targets(c: Cpk, min_size: int = MIN_PACK) -> list[int]:
    shared = collections.Counter((e.offset, e.size) for e in c.entries)
    return [e.index for e in c.entries
            if not e.compressed and e.size >= min_size and shared[(e.offset, e.size)] == 1]


def _pack_job(job: tuple) -> Replacement:
    path, offset, size = job
    with open(path, 'rb') as f:
        f.seek(offset)
        raw = f.read(size)
    if len(raw) != size:
        raise CpkError(f'{path}: entry at {offset:#x} is cut short')
    packed = layla_compress(raw)
    if len(packed) >= size or not inplace_safe(packed):
        packed = raw
    return Replacement(packed, size, crc(packed))


def _pack_all(jobs: list[tuple], workers: int | None, progress: Progress | None) -> list[Replacement]:
    total = sum(j[2] for j in jobs)
    out: list[Replacement | None] = [None] * len(jobs)
    done = 0
    if progress:
        progress(0, total)
    with ProcessPoolExecutor(max_workers=workers or max(1, (os.cpu_count() or 2) - 1)) as ex:
        futures = {ex.submit(_pack_job, j): k for k, j in enumerate(jobs)}
        for f in as_completed(futures):
            k = futures[f]
            out[k] = f.result()
            done += jobs[k][2]
            if progress and done < total:
                progress(done, total)
    if progress and total:
        progress(total, total)
    return out


def estimate_packed(cpks: list[Cpk], budget: int = 256 << 20, workers: int | None = None,
                    progress: Progress | None = None) -> float:
    items = [(c.path, c.entries[i]) for c in cpks for i in pack_targets(c)]
    total = sum(e.size for _, e in items)
    if not total:
        return 1.0
    step = max(1, int(total // budget))
    sample = items[::step]
    before = sum(e.size for _, e in sample)
    packed = _pack_all([(p, e.offset, e.size) for p, e in sample], workers, progress)
    after = sum(len(r.data) for r in packed)
    return after / before if before else 1.0


def write_packed(c: Cpk, out: str, indices: list[int], workers: int | None = None,
                 progress: Progress | None = None,
                 pack_progress: Progress | None = None) -> dict[int, tuple[int, int, int]]:
    order = sorted((c.entries[i] for i in indices), key=lambda e: e.offset)
    packed = _pack_all([(c.path, e.offset, e.size) for e in order], workers, pack_progress)
    changes = {e.index: r for e, r in zip(order, packed)}
    return write(c, c.path, out, changes, progress)
