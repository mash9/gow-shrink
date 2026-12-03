# repack: compress uncompressed .pak files

`repack` compresses the uncompressed entries of Unreal Engine 4 `.pak` files (Atomic Heart, Lies of P, Stellar Blade and SUCCUBUS) and of the CRI `.cpk` archives of NieR:Automata. On Batman: Arkham City it compresses the LZO-compressed packages and texture file caches again with a stronger LZO setting. On Baldur's Gate 3 it compresses the tiles inside the virtual texture page files again with LZ4 instead of FastLZ, and the `.dds` textures with zstd. On Lies of P, `mipdrop` already compresses these entries when it rewrites the paks, so `repack` is only needed if you skip `mipdrop`.

Back to the [README](../README.md).

Verified in game (zlib), after `mipdrop --drop 1` and `lang --keep english`: the 19 paks went from 131.1 GiB to 57.7 GiB. `lightmap` was run after it on the compressed paks and also works. LZ4 (`--method lz4`) has not been tried.

On SUCCUBUS, whose 19 paks are all uncompressed too, zlib was verified in game after `prune`, `mipdrop --drop 1` and `lightmap --drop 1`: the paks went from 33.79 GiB to 15.98 GiB.

## Why

All 19 `.pak` files of Atomic Heart (`AtomicHeart\Content\Paks\`, 151.7 GiB) are stored without any compression: the compression method slots in their footers are empty and every entry is stored as is. The game's executable can read zlib-compressed pak entries, so the same files can be stored much smaller.

Estimated from samples with `--dry-run`:

| Paks | Before | After (estimate) | Saved |
|---|---|---|---|
| All 19 | 151.67 GiB | about 84.84 GiB | about 66.8 GiB |

These numbers are for unmodified paks. After `mipdrop` and `lang`, less data is left to compress, so `repack` saves less on its own.

## Commands

Show the estimate (does not touch any file):

```bat
python -m tool repack "<GameDir>" --dry-run
```

Apply, keeping the originals so the change can be undone:

```bat
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack"
python -m tool restore --backup "<BackupDir>\repack"
```

| Option | Meaning |
|---|---|
| `--method zlib` / `--method lz4` | Compression method (default `zlib`). Whether the game reads LZ4 paks has not been checked |
| `--level N` | Compression level (zlib 1-9, lz4 1-12; default 6) |
| `--workers N` | Worker processes (default: CPU count - 1) |
| `--backup DIR` | Move the original paks here so `restore` can put them back; without it the originals are replaced |
| `--dry-run` | Print the estimate without writing anything |
| `--game ah` / `--game sb` | Refuse other games (default: detect from `AtomicHeart.exe` or `SB.exe`) |

## How it works

- Every entry is cut into 64 KiB blocks and each block is compressed on its own, as the engine expects. An entry stays uncompressed if compression does not make it smaller.
- Wwise audio (`.wem`, `.bnk`) and video (`.mp4`, `.bk2`) are already compressed and are stored as they are.
- The pak index (directory index, path hash index, encoded entries) is rebuilt with the new offsets and sizes, and its SHA-1 hashes are recomputed. The file list, the mount point and the path hashes stay the same.
- The original paks pad entries to 2048-byte boundaries for patching. The new paks are written without this padding.
- Each new pak is written as `*.gowshrink.tmp` next to the original and checked before it replaces the original: every entry is decompressed block by block and compared with the SHA-1 stored in the original pak.
- Entries that are already compressed are copied as they are and keep their compression method (a pak can hold several, such as `Zlib` and `Oodle`). A pak with nothing left worth compressing (estimated gain under 1% or 1 MiB) is skipped, so running `repack` again changes nothing. A pak whose first supported method is not the `--method` you give is skipped too.
- It takes about 300 MB/s on a 16-core PC. The new file of the largest pak (33 GiB) needs about 14 GiB of free space.

## Stellar Blade

Verified in game (zlib), after `mipdrop --drop 1` and `lang --keep korean`: `pakchunk0-WindowsNoEditor.pak` went from 1.90 GiB to 1.37 GiB.

Almost everything in Stellar Blade is in the IoStore containers (`.utoc`/`.ucas`), which `repack` does not touch. The only large `.pak` is `SB\Content\Paks\pakchunk0-WindowsNoEditor.pak` (1.90 GiB). Its compression method slots are `Zlib` and `Oodle`, and most of its size is the shader archive `ShaderArchive-SB-PCD3D_SM5.ushaderbytecode`, stored uncompressed. `pyooz` is needed to check the copied Oodle entries.

```bat
python -m pip install pyooz
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game sb
```

| Entry | Before | After |
|---|---|---|
| `ShaderArchive-SB-PCD3D_SM5.ushaderbytecode` | 1,827.8 MiB | 1,298.3 MiB |
| `ShaderArchive-Global-PCD3D_SM5.ushaderbytecode` | 19.6 MiB | 12.8 MiB |
| whole `pakchunk0-WindowsNoEditor.pak` | 1.90 GiB | 1.37 GiB |

- Each shader inside the archive is already compressed with LZ4 at its highest level, so recompressing the shaders one by one gains nothing. Neighbouring shaders share a lot of data, which zlib over 64 KiB blocks finds.
- The other five `.pak` files are empty (339 bytes) and are skipped.
- The game reads the shader archive in pieces. With a compressed entry each piece decompresses its 64 KiB blocks, so loading may take a little longer.

## NieR:Automata

The `.dtt` files in the `.cpk` archives, which hold the models and the texture data, are all stored uncompressed, while most `.dat` files are compressed with CRILAYLA. `repack --game nier` compresses every uncompressed entry of 4 KiB or more with CRILAYLA, the same format, so the game's CRI file loader reads it as it reads the `.dat` files. It needs the `cricodecs` package (`python -m pip install cricodecs`), which provides the compressor.

```bat
python -m tool repack "<GameDir>" --dry-run --game nier
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game nier
```

- After `mipdrop --drop 1 --min-res 256`, the rewritten `.cpk` files went from 11.68 GiB to 6.62 GiB (5.06 GiB saved, 1,912 entries compressed). The `--dry-run` estimate comes from a sample and can be off by about 1 GiB.
- Each entry is compressed in a worker process, decoded again and compared with the original, and checked to unpack in place (the game unpacks compressed files inside the buffer that holds them); entries that would not get smaller, or that fail that check, stay uncompressed. The checksum of every changed entry and of the `.cpk` table is written again.
- Run it after `mipdrop`: `mipdrop` leaves compressed `.dtt` files as they are. Running `mipdrop` again from its backup writes uncompressed `.dtt` files, so run `repack` again afterwards.
- `--method` and `--level` do not apply.
- Verified in game after Textures and Voice languages.

## Batman: Arkham City

The packages and the `.tfc` caches are already compressed with LZO, in 128 KiB blocks, but not with its strongest setting. `repack` compresses every block again with `lzo1x_999` and keeps the new block only when it is smaller; the game unpacks any LZO1X data. The python-lzo package is needed; `--method` and `--level` do not apply.

```bat
python -m tool repack "<GameDir>" --dry-run --game bac
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game bac
```

- On unmodified files it saves about 0.6 GiB: packages 3.28 → 3.02 GiB (7.9 %), `Textures.tfc` 7.6 %, `CharTextures.tfc` 8.9 %, `Normals.tfc` 8.2 %, `Lighting.tfc` 11.2 %. After `mipdrop` and `lightmap` the caches are smaller, and it saves 0.32 GiB. It takes about two minutes on 8 cores. Verified in game, after the other three steps.
- The chunks of the caches change size, so every package gets the new offset and size of each chunk it uses. Each new block is unpacked again and compared before it is kept, and every new file is checked before the originals are replaced; files that do not get smaller are left as they are.
- Run it last: `mipdrop` and `lightmap` only compress the blocks they change.

## Baldur's Gate 3

Verified in game after `mipdrop --drop 1`.

- **Virtual textures** (`VirtualTextures.pak`): the game's texture streaming (Granite) reads the page files (`.gtp`) and tile sets (`.gts`) directly from the package, so they must stay uncompressed there. Compressing the tile sets left the world textures broken, and compressing the page files made the game hang while loading. Instead, `repack` recompresses each tile inside the page files: the tiles are compressed with FastLZ, and `repack` unpacks them and compresses them again with LZ4 HC, the other tile codec Granite includes (`lz4`/`lz40.1.0`). It then packs the pages again and writes the new codec, the new tile positions and the largest tile size into each tile set. Each new tile is unpacked again and compared with the original before it is kept. The pure Python FastLZ decoder uses one process per core.
- **`.dds` textures** (`Textures.pak`): they are compressed with LZ4; `repack` stores them with zstd (level 9), which the game reads, and keeps the original bytes of an entry when zstd saves less than 1 %.

```bat
python -m tool repack "<GameDir>" --dry-run --game bg3
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game bg3
```

| Files | After `mipdrop --drop 1` (measured) |
|---|---|
| `VirtualTextures.pak` | 29.11 → 26.03 GiB (1,353,802 tiles) |
| `Textures.pak` | 4.03 → 3.71 GiB |

- It took 18 minutes on 16 logical cores, almost all of it for the tiles. On unmodified files the tiles shrink by about the same share, 11 %.
- `--only gtp` and `--only dds` choose what to compress. `--method lz4` keeps the `.dds` entries at LZ4, which saves nothing; it does not change the tile codec. `--level` does not apply.
- Running it again skips the tile sets that already use LZ4 tiles. `verify` reports a `VirtualTextures.pak` whose tile sets or page files are compressed in the package; restore it from the backup.
- The other packages are left as they are: the `.dds` files of `Gustav_Textures.pak` and the UI textures of `Game.pak` would save only 20 and 56 MiB, and the voice, sound and model files are already compressed.
- Run it last. `mipdrop` keeps the tiles as they are, so it also works on tile sets that already use LZ4 tiles.

## Order with the other steps

`repack` always starts from the pak in the game folder, so it keeps what `mipdrop`, `lightmap` and `lang` have already changed. `mipdrop`, `lightmap` and `lang` write their results with the compression the game pak already has. Running `repack` last compresses the least data; the desktop app runs the steps in the order `mipdrop`, `lightmap`, `lang`, `repack`.
