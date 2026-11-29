# RE Engine pak format (KPKA)

Notes on the `.pak` container of Capcom's RE Engine and on the packed TEX layout, as far as the tool reads and writes them. They cover KPKA 4.0 (Resident Evil 7 biohazard, Resident Evil Village) and KPKA 4.2 (Resident Evil Requiem, PRAGMATA). The code is in `tool/package/kpka.py` and `tool/mipdrop/re8.py`.

Back to the [README](../README.md).

All numbers are little-endian.

## Files

| File | Contents |
|---|---|
| `re_chunk_000.pak` | Main pak |
| `re_chunk_000.pak.patch_NNN.pak` | Updates. A later pak overrides the same path in an earlier one. |
| `re_chunk_000.pak.sub_000.pak` (+ its own `.patch_NNN.pak`) | KPKA 4.2 only: the textures. The sub chain and the main chain hold different paths. |
| `dlc\re_dlc_stm_<id>.pak` (+ `.sub_000.pak`) | DLC |

## Header (16 bytes)

| Offset | Type | Field |
|---|---|---|
| 0x00 | char[4] | `KPKA` |
| 0x04 | u8 | major version, 4 |
| 0x05 | u8 | minor version, 0 or 2 |
| 0x06 | u16 | flags (4.2 only, 0 in 4.0) |
| 0x08 | u32 | entry count |
| 0x0C | u32 | tag (same within one game's main and sub chains) |

## Layout

```
header | entry table (48 x count) | [extra 9 bytes] | [key blob 128 bytes] | [chunk table] | data
```

The parts in brackets depend on the flags:

| Flag | Meaning |
|---|---|
| `0x4` | 9 bytes after the table, `00 00 00 00 01 02 00 57 57` in every pak seen so far |
| `0x8` | The entry table is encrypted; a 128-byte key blob follows the table (and the 9 bytes, if present) |
| `0x20` | A chunk table follows the key blob |

The data starts right after the last of these parts and runs to the end of the file with no gaps or overlaps.

## Entry (48 bytes)

| Offset | Type | Field |
|---|---|---|
| 0x00 | u32 | murmur3_32 of the path in lower case, UTF-16LE, seed `0xffffffff` |
| 0x04 | u32 | the same hash of the path in upper case |
| 0x08 | u64 | offset in the file, or the first block number for a chunked entry |
| 0x10 | u64 | stored size |
| 0x18 | u64 | unpacked size |
| 0x20 | u64 | attributes |
| 0x28 | u64 | checksum (not fully understood; the tool keeps it unchanged) |

Attributes: the low 4 bits are the compression (0 stored, 1 raw deflate, 2 zstd). `0x1000000` marks a chunked entry. The other bits are copied unchanged.

## Encrypted table (KPKA 4.2)

The key blob is a 128-byte number `c`. Raising it to the RSA public exponent 65537 modulo the game's 1024-bit public modulus `n` gives `k = c^65537 mod n`, written as 129 little-endian bytes. Each table byte `i` is XORed with `(i + k[i % 32] * k[i % 29]) & 0xff`; the same XOR encrypts and decrypts.

`k[0:32]` is also the SHA3-256 hash of the decrypted table, so the key blob is an RSA signature of the table. The games check this signature when they mount a pak and refuse a pak whose table was changed. That is why Resident Evil Requiem and PRAGMATA are listed as unsupported in the README: every command that shrinks a pak (`mipdrop`, `lang`, `prune`) rewrites the table, and a new signature can only be made with the developer's private key.

### Giving the tool the public modulus

The modulus is not part of this repository. To read KPKA 4.2 paks, create `keys.json` in the repository root (or next to `gow-shrink.exe`) and put it under the game's `"pak_key"`, as 256 hex digits of the 128 modulus bytes in little-endian order (spaces are allowed). The game keys are the ones in `tool/games.json`. `keys.json` is listed in `.gitignore`.

```json
{
  "pragmata": { "pak_key": "<256 hex digits>" },
  "re9": { "pak_key": "<256 hex digits>" }
}
```

With the key set, read-only commands such as `scan`, `lang` without `--keep`, `prune --dry-run` and `verify` work on these games. Without it they stop with `the entry table is encrypted and no pak key opens it`. The tool picks the key whose result matches the table signature, and falls back to a key that gives a valid-looking table for paks that were re-signed by someone else. A pak the tool rewrites keeps its original key blob, so its signature no longer matches.

Both games are hidden from the desktop app list (`"hide": true` in `tool/games.json`). Their app steps are kept, so removing that line shows them again.

## Chunk table (flag `0x20`)

```
block_size u32 (0x80000) | n u32 | u64 x n
```

Each u64 is one block: the low 40 bits are the file offset, bits 40-41 are 0, and bits 42 and up are the stored size. A block whose stored size equals `block_size` is stored as is; any other block is a zstd frame of `block_size` bytes. The last block of an entry is padded with zeros to the full block size before compression, and only the first `size` bytes are used.

A chunked entry stores the first block number in its offset field, the sum of its block sizes as the stored size, and needs `ceil(size / block_size)` blocks. The game uses chunked entries for Wwise sound packs (`AKPK`), so it can read parts of them.

## Textures

Paths are `natives/stm/<path>.tex.<version>`. A streamed texture has a small base copy at that path (flag bit 0 set) and the full copy under `natives/stm/streaming/` with the same name. The base copy holds the lower mips of the full one. `mipdrop` removes top mips from the full copy only, down to the size of the base copy at most.

| Game | TEX version | Layout |
|---|---|---|
| Resident Evil 7 biohazard | 35 | plain |
| Resident Evil Village | 30 | plain |
| Resident Evil Requiem | 250813143 | packed |
| PRAGMATA | 251111100 | packed |

### Header (0x28 bytes)

| Offset | Type | Field |
|---|---|---|
| 0x00 | char[4] | `TEX\0` |
| 0x04 | u32 | version |
| 0x08 | u16 | width |
| 0x0A | u16 | height |
| 0x0C | u16 | depth |
| 0x0E | u8 | image count |
| 0x0F | u8 | high 4 bits: mip count |
| 0x10 | u32 | DXGI format |
| 0x1C | u32 | flags (bit 0 set on base copies) |

The mip table follows: 16 bytes for each image and mip, images first: `offset u64, pitch u32, size u32`. The offsets count from the start of the file and run on one after another from the end of the table (in the packed layout, from the end of the mip table, as if the mips were not compressed). Pitches are aligned to 256 bytes.

### Packed layout

After the mip table comes a stream table, 8 bytes per mip in the same order: `stored size u32, offset u32`, the offset counting from the end of the stream table. Then the streams follow.

Each mip is its own GDeflate stream (DirectStorage): `04 FB`, tile count u16, then a u32 whose bits 2-19 hold the size of the last tile; the tiles are 64 KiB. A stream whose stored size equals the mip size is not compressed (common for small mips).

The pak entry of a packed texture is stored uncompressed: its unpacked size is `0x28 + 24 x n + sum of mip sizes`, and its stored size is `0x28 + 24 x n + sum of stream sizes`.

Removing the top mips does not need GDeflate: the tool drops their streams and table rows and recomputes the offsets of both tables.

Volume textures (depth > 1) do not follow these size rules and are left as they are.
