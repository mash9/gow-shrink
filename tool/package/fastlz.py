from __future__ import annotations

FAR = 31 << 8
FAR_BASE = 8192


class FastLzError(Exception):
    pass


def decompress(src: bytes, size: int | None = None) -> bytes:
    n = len(src)
    if not n:
        return b''
    level = (src[0] >> 5) + 1
    if level not in (1, 2):
        raise FastLzError(f'unknown FastLZ level {level}')
    out = bytearray()
    ip = 1
    ctrl = src[0] & 31
    try:
        while True:
            if ctrl >= 32:
                ln = (ctrl >> 5) - 1
                ofs = (ctrl & 31) << 8
                if ln == 6:
                    if level == 1:
                        ln += src[ip]
                        ip += 1
                    else:
                        while True:
                            c = src[ip]
                            ip += 1
                            ln += c
                            if c != 255:
                                break
                c = src[ip]
                ip += 1
                dist = ofs + c + 1
                if level == 2 and c == 255 and ofs == FAR:
                    dist = ((src[ip] << 8) | src[ip + 1]) + FAR_BASE
                    ip += 2
                ln += 3
                start = len(out) - dist
                if start < 0:
                    raise FastLzError('a match points before the start of the data')
                if dist >= ln:
                    out += out[start:start + ln]
                else:
                    seg = out[start:]
                    out += (seg * (ln // dist + 1))[:ln]
            else:
                ctrl += 1
                if ip + ctrl > n:
                    raise FastLzError('a literal run goes past the end of the data')
                out += src[ip:ip + ctrl]
                ip += ctrl
            if ip >= n:
                break
            ctrl = src[ip]
            ip += 1
    except IndexError:
        raise FastLzError('the data ends in the middle of a match')
    if size is not None and len(out) != size:
        raise FastLzError(f'decompressed to {len(out)} bytes, expected {size}')
    return bytes(out)
