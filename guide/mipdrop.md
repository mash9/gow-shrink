# mipdrop: remove top texture mip levels

`mipdrop` removes the top mip levels of every streamed texture and rewrites the `.texpack` files together with their `.toc` (God of War games), the `.pak` files (Resident Evil games, Atomic Heart, SUCCUBUS and Lies of P) the `.utoc`/`.ucas` containers (SILENT HILL 2 Remake, SILENT HILL f, Stellar Blade), the `.cpk` archives (NieR:Automata), the `.tfc` texture file caches together with the `.upk` packages (Batman: Arkham City), the `.pak` files of Baldur's Gate 3, the `.arc` archives of Resident Evil 6 or the `.streamdb` files of Indiana Jones and the Great Circle. It was called `shrink` before, and `shrink` still works as an alias.

Back to the [README](../README.md).

## Commands

Estimate savings (does not touch any file):

```bat
python -m tool scan "<GameDir>" --drop 2
```

Apply to the game folder:

```bat
python -m tool mipdrop "<GameDir>" --drop 2 --in-place
```

Try a single file, writing the result to another folder (originals untouched):

```bat
python -m tool mipdrop "<GameDir>\exec\wad\pc_le\090_caldera_010.texpack" --drop 2 --out "<OutputDir>"
```

Integrity check:

```bat
python -m tool verify "<GameDir>"
```

| Option | Meaning |
|---|---|
| `--drop N` | Remove the top N mip records of every texture (default 1 when no option is given) |
| `--max-res R` | Remove records until `max(width, height)` is at most R |
| `--min-res R` | Never let the remaining top resolution fall below R |
| `--in-place` | Replace the files in the game folder |
| `--out DIR` | Write the results to another folder instead (originals untouched) |
| `--backup DIR` | With `--in-place`, move the originals here so `restore` can put them back |
| `--game ah` / `--game bac` / `--game bg3` / `--game gow` / `--game gowr` / `--game indy` / `--game re6` / `--game re7` / `--game re8` / `--game sh2` / `--game shf` / `--game sb` / `--game succubus` / `--game lop` / `--game nier` | Refuse files that belong to another game (default: detect from the files) |
| `--dry-run` | Print the plan without writing anything |

The desktop app adds `--min-res 256` to the texture step of every game, so no texture ends up smaller than 256 pixels and textures of 256 pixels or less are left as they are. The tables below show `--drop N` alone unless the setting says otherwise; with `--min-res 256` a little less is saved (about 0.25 GiB less of 38.8 GiB on Indiana Jones and the Great Circle with `--drop 2`).

## Atomic Heart

All resources are in 19 Unreal Engine 4 `.pak` files in `AtomicHeart\Content\Paks\` (151.7 GiB). No extra packages are needed. `scan` and `verify` are not available for this game; use `--dry-run`.

```bat
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --dry-run --game ah
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game ah
```

| Setting | Textures | Texture data removed (before pak compression) | Notes |
|---|---|---|---|
| **`--drop 1`** | **12,615** | **20.6 GiB** (paks 151.7 → 131.1 GiB) | **Recommended.** 4096 → 2048, 2048 → 1024, 1024 → 512 |
| `--drop 2` | 12,615 | about 25.3 GiB | 4096 → 1024, 2048 → 512, 1024 → 256. Clearly blurrier in game |

`--drop 1` has been verified in game, together with `lang` and `repack`. Most of the game's texture data is in 2048 and 4096 textures, and normal maps are shrunk too, so `--drop 2` loses a lot of detail; the second level saves only about 5 GiB more. Running `--drop 1` again without a backup would remove 5.05 GiB more from 11,370 textures.

How it works:

- Only packages that hold a single `Texture2D` are changed (14,926 of the 14,930 with streamed mips; 4 use optional `.uptnl` payloads and are skipped). Lightmaps and shadowmaps in the `*_BuiltData` packages are not touched.
- Each texture's top mip records are removed from its `.uexp`, `FirstMipToSerialize` is raised by the same number and the stored size is kept, which is how the game's own textures that were cooked with a LOD bias look. The removed mips are cut from the front of the `.ubulk`. The remaining mip offsets, the skip offset, the export size and the bulk data start in the `.uasset` are updated.
- At least one streamed mip always remains, so a texture with one streamed mip is left as it is.
- Textures used by the UI are left as they are: those under a `/UI/` folder and those that widget blueprints, Slate assets or UI materials (including material instances whose parent is a UI material) reference. The tool reads the package headers of all paks to find them (about 15 seconds). A texture that the game loads only by a path in code or in an ini file cannot be found this way.
- The paks are rewritten with the compression they already have, so `mipdrop` can run before or after `repack` ([guide/repack.md](repack.md)). Each new pak is checked (every entry decompressed and compared) before it replaces the original.
- With `--backup`, every run rebuilds from the backed-up original, so a second run does not remove more levels. Files that `lang` has removed from the game pak since then stay removed.

## God of War (2018)

The game has 19 `.texpack` files (38.39 GiB in total).

| Setting | Result | Saved | Typical top resolution | Notes |
|---|---|---|---|---|
| `--max-res 1024` | 17.76 GiB | 20.63 GiB | 1024 (1024 and below untouched) | Conservative |
| `--drop 1` | 10.09 GiB | 28.30 GiB | 2048 → 1024 | Verified in game. Sharpest option |
| **`--drop 2`** | **3.80 GiB** | **34.59 GiB** | 2048 → 512 | **Recommended.** Blurrier up close |
| `--drop 3` | 2.92 GiB | 35.47 GiB | 2048 → 256 | Verified in game; little gain over `--drop 2` |

## God of War Ragnarök

The game has 25 `.texpack` files (99.81 GiB). Use the same commands, with `<GameDir>` set to the Ragnarök install folder (for example `C:\Games\God of War - Ragnarok`). The `lz4` package is required (`python -m pip install lz4`). Savings estimated with `scan`:

| Setting | Result | Saved |
|---|---|---|
| `--max-res 1024` | 39.72 GiB | 60.09 GiB |
| `--drop 1` | 27.05 GiB | 72.77 GiB |
| **`--drop 2`** | **10.78 GiB** | **89.03 GiB** |
| `--drop 3` | 8.83 GiB | 90.98 GiB |

`--drop 2` on all 25 texpacks has been verified in game (the game starts and renders). Use `--backup` and check the game before you delete the backup:

```bat
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --backup "<BackupDir>" --game gowr
python -m tool restore --backup "<BackupDir>"
```

Keep `<BackupDir>` on the same drive as the game, so the originals (99.81 GiB of texpacks and about 20 GiB of wads) are moved instead of copied. The new files need about 31 GiB of free space.

If the screen stays black even on unmodified files, check the display mode first. On the tested laptop, `DisplayMode=Fullscreen` in `<GameDir>\settings.ini` gave a black screen, and `DisplayMode=Windowed` fixed it. Back up `settings.ini` before you edit it.

If the game runs but its window never appears (the taskbar preview shows it, clicking it does not bring it up), check `WindowPosition` in `settings.ini`. Closing the game while it is minimized can save a position around `-32000, -32000`, which places the window off screen. Set it to a visible position such as `20, 40`.

Differences from God of War (2018), handled automatically:

- Pack version 6 instead of 5.
- Each `.texpack.toc` and `.wad` is an LZ4 frame. The tool uses the `lz4` package with the same settings as the game files, so unchanged content is written back byte for byte.
- The texture header is a PS5 (AGC) descriptor. The tool updates its width, height, last mip level, max mip and data size fields, and the stream size in the GNF chunk.
- Every `.wad` that uses a streamed texture stores that texture's resolution, mip count and stream size. `mipdrop --in-place` rewrites the affected wads so these values match the shrunk texpacks, keeping the originals in `--backup`. With `--out`, only texpacks are written, and they do not work in the game on their own.
- A texture can be stored in several texpacks. When you run `mipdrop` on only some texpacks, shared textures keep the chain they have in the other texpacks. For the same reason, `restore` refuses to restore one texpack alone while another texpack that shares textures with it is still shrunk, and names the texpacks to restore together.
- `verify` on a Ragnarök folder also checks that every wad matches the texpacks. It needs no backup.
- The game shows a black screen when the modification time of one of its files changes, even if the content is the same. Every file the tool rewrites keeps the modification time of the original. If you copy or edit game files by other means, keep their original times as well.

To check or repair the wads by hand (for example after restoring files yourself):

```bat
python -m tool wadsync "<GameDir>" --dry-run
python -m tool wadsync "<GameDir>" --backup "<BackupDir>"
```

## Resident Evil 7 biohazard

The same RE Engine `.pak` format as Resident Evil Village, with TEX version 35 (`natives/stm/<path>.tex.35`). The version is set per game in `tool/games.json` (`tex_version`). No extra packages are needed.

```bat
python -m tool scan "<GameDir>" --drop 2 --game re7
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --backup "<BackupDir>\mipdrop" --game re7
```

| Setting | `.pak` files (63.79 GiB before) | Saved |
|---|---|---|
| `--drop 1` | about 29.47 GiB | about 34.32 GiB |
| **`--drop 2`** | **about 22.09 GiB** | **about 41.70 GiB** |
| `--drop 3`, `--drop 4` | same as `--drop 2` | |

`--drop 2` has been verified in game, together with `lang` and `prune --dlc`.

- It works as described for Resident Evil Village below. A streaming copy never goes below the resolution of its base copy, and in this game most base copies are two levels down, so `--drop 3` and higher change nothing more than `--drop 2`.
- The tool finds 8,134 streaming textures from 8,774 material paths and shrinks all but 12 (those share their data with another resource).
- Some installs ship the `re_chunk_000.pak.patch_*.pak` files as empty 0-byte files. These are skipped and never changed.
- `mipdrop` gives the same bytes for the same texture in every pak, so the copies in the DLC packs stay identical to the ones in `re_chunk_000.pak`, and `prune --dlc` ([guide/prune.md](prune.md#dlc-copies---dlc)) can run before or after it. Use the same `--drop` for all paks.

## Resident Evil Village

All resources are in RE Engine `.pak` files: `re_chunk_000.pak` (27.50 GiB), its `re_chunk_000.pak.patch_*.pak` updates and the DLC packs in `dlc\`. No extra packages are needed.

```bat
python -m tool scan "<GameDir>" --drop 2 --game re8
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --backup "<BackupDir>" --game re8
```

| Setting | Rewritten `.pak` files (35.35 GiB before) | Saved |
|---|---|---|
| **`--drop 2`** | **17.45 GiB** | **17.90 GiB** |

`--drop 2` has been verified in game. It takes about 1 minute (plus about 5 seconds to read the materials) on a 16-core PC.

How it works:

- The game stores each streamed texture twice: a base copy at `natives/stm/<path>.tex.30`, usually a quarter of the full resolution, and the full-resolution copy at `natives/stm/streaming/<path>.tex.30`. The base copy holds the lower mips of the streaming copy byte for byte. Only the streaming copies are shrunk; base copies and textures without a streaming copy (such as the UI) are left as they are.
- The pak index stores only a hash of each path, so the tool reads the texture paths from the material (`.mdf2`) files and hashes them to find the streaming copies (17,842 of 17,846 are shrunk).
- A streaming copy never goes below the resolution of its base copy. With `--drop 2` most textures end up at their base resolution (1024-2048 becomes 256-512), and running `mipdrop` again changes nothing.
- Each changed texture gets new width, height, mip count and mip offsets; the remaining mips are copied unchanged and recompressed with deflate. The rest of the pak is copied byte for byte in the original order. The entry checksums are kept: the game does not check them.
- Only the paks that contain streaming textures are rewritten (`re_chunk_000.pak`, `patch_006` and four DLC packs). With `--backup`, the originals are moved to the backup folder and `restore` puts them back. Keep `<BackupDir>` on the same drive as the game so the 27.5 GiB `re_chunk_000.pak` is moved instead of copied; the new files need about 17 GiB of free space.
- `verify "<GameDir>" --game re8` decompresses every entry and checks every texture layout; `--quick` checks only the pak layout.

## SILENT HILL 2 Remake

The textures are in `SHProto\Content\Paks\SHProto-Windows.ucas` (28.59 GiB), an Unreal Engine 5 IoStore container indexed by `SHProto-Windows.utoc`. Given the game folder, the commands work on `SHProto\Content\Paks`. Install the two extra packages first:

```bat
python -m pip install pyooz numpy
python -m tool scan "<GameDir>" --drop 2 --game sh2
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --backup "<BackupDir>" --game sh2
```

| Setting | `.ucas` after | Saved |
|---|---|---|
| `--drop 1` | 11.13 GiB | 17.46 GiB |
| **`--drop 2`** | **6.58 GiB** | **22.01 GiB** |

`--drop 2` has been verified in game. It takes about 2 minutes on a 16-core PC.

How it works:

- 9,438 of the 9,539 streamed textures are shrunk. The top mips are cut from each texture's `.ubulk` chunk in whole 64 KiB compression blocks, so the remaining texture data is copied without recompression. Textures whose cut would not end on a block boundary keep more levels, and at least one streamed mip always remains. Textures used by the UI, and 110 textures whose top levels were already cut when the game was built, are left as they are.
- The game uses an older package layout than SILENT HILL f: each mip carries its own bulk data header inside the texture package instead of a shared bulk data map. Each shrunk texture's package gets its mip list, size and mip offsets updated and is stored uncompressed, because `pyooz` can only decompress Oodle.
- The `.utoc` keeps a BLAKE3 hash of every chunk, as in SILENT HILL f; the tool recomputes it for every changed chunk.
- With `--backup`, `SHProto-Windows.utoc` and `SHProto-Windows.ucas` are moved to the backup folder and `restore` puts both back. Keep `<BackupDir>` on the same drive as the game so the 28.6 GiB `.ucas` is moved instead of copied; the new files need about 7 GiB of free space with `--drop 2`.
- `verify "<GameDir>" --game sh2` decompresses every chunk and checks its hash; `--quick` checks only the layout.

## SILENT HILL f

The textures are in `SHf\Content\Paks\SHf-Windows.ucas` (31.41 GiB), an Unreal Engine 5 IoStore container indexed by `SHf-Windows.utoc`. Given the game folder, the commands work on `SHf\Content\Paks` only; the Bonus Content app is not touched. Install the two extra packages first:

```bat
python -m pip install pyooz numpy
python -m tool scan "<GameDir>" --drop 2 --game shf
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --backup "<BackupDir>" --game shf
```

| Setting | `.ucas` after | Saved |
|---|---|---|
| `--drop 1` | 13.23 GiB | 18.18 GiB |
| **`--drop 2`** | **9.52 GiB** | **21.89 GiB** |

`--drop 2` has been verified in game. It takes about 1.5 minutes on a 16-core PC.

How it works:

- 8,212 of the 8,829 streamed textures are shrunk. The top mips are cut from each texture's `.ubulk` chunk in whole 256 KiB compression blocks, so the remaining texture data is copied without recompression. Textures whose cut would not end on a block boundary keep more levels, and at least one streamed mip always remains. 96 textures with an unusual layout are left as they are.
- Each shrunk texture's package (`.uasset`) gets its mip list, size and bulk data map updated. These packages are stored uncompressed (about 10 MB more), because `pyooz` can only decompress Oodle.
- The original `.ucas` pads chunks so they do not cross 1 MiB boundaries (4.49 GiB of padding, used for patching). The new container is written without this padding, which is part of the savings above.
- The `.utoc` keeps a BLAKE3 hash of every chunk; the tool recomputes it for every changed chunk. If the `blake3` package is installed it is used, otherwise a NumPy implementation is used.
- With `--backup`, `SHf-Windows.utoc` and `SHf-Windows.ucas` are moved to the backup folder and `restore` puts both back. Keep `<BackupDir>` on the same drive as the game so the 31 GiB `.ucas` is moved instead of copied; the new files need about 10 GiB of free space.
- `verify "<GameDir>" --game shf` decompresses every chunk and checks its hash (about 4.5 minutes); `--quick` checks only the layout.

## Stellar Blade

The textures are in `SB\Content\Paks\pakchunk0-WindowsNoEditor.ucas` (52.38 GiB) and two smaller containers (`pakchunk1`, `pakchunk2`), Unreal Engine 4.26 IoStore containers indexed by their `.utoc` files. Given the game folder, the commands work on `SB\Content\Paks`. Install `pyooz` first:

```bat
python -m pip install pyooz
python -m tool scan "<GameDir>" --drop 1 --game sb
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>" --game sb
```

| Setting | `pakchunk0` `.ucas` after | Saved (all containers) |
|---|---|---|
| **`--drop 1`** | **29.40 GiB** | **23.3 GiB** |
| `--drop 2` | 23.94 GiB | 28.9 GiB |

The game's own texture settings (**Environment Textures** and **Character Textures**) skip a number of top mips that is counted from the top of what is left: Low skips 3, Medium 2, High 1, Very High 0 (Environment also has a higher setting that skips −1). Removing mips from the files therefore also lowers what every setting shows, and `--drop 2` without anything else looked too blurry in game. So `mipdrop --game sb` also lowers these values by the number of removed levels, in `SB/Config/Windows/WindowsGameUserSettings.ini` inside `pakchunk0-WindowsNoEditor.pak`:

| Setting | Skipped mips, original | after `--drop 1` | after `--drop 2` |
|---|---|---|---|
| Low | 3 | 2 (as before) | 1 (as before) |
| Medium | 2 | 1 (as before) | 0 (as before) |
| High | 1 | 0 (as before) | −1 (one level below High) |
| Very High | 0 | −1 (one level below Very High) | −2 (two levels below Very High) |

The desktop app uses `--drop 1`, which keeps Low, Medium and High as they were. `--drop 1` with the adjusted settings has been verified in game; `--drop 2` with the adjusted settings has not. Use `--keep-texture-settings` to leave the settings as they are. Writing `pakchunk0` takes a few minutes on a 16-core PC.

How it works:

- 16,076 of the 16,193 single-texture packages in `pakchunk0` are shrunk. UI textures (110), textures whose top mip lives in a `pakchunk*optional` container (25) and textures with a single streamed mip are left as they are. Baked lightmaps (`*_BuiltData`) are not textures of this kind and are not touched.
- The top mips are cut from the front of each texture's `.ubulk` chunk. The containers use 1 MiB compression blocks; whole blocks inside the cut are dropped, and when the cut ends inside a block, that block is kept as it is and the chunk starts in the middle of it. Nothing is recompressed, so the part of that one block that is cut away stays on disk (about 0.25 GiB over all textures with `--drop 1`, 1.3 GiB with `--drop 2`).
- Each shrunk texture's package gets its mip list, first mip and offsets updated and is stored uncompressed, because `pyooz` can only decompress Oodle. The package size in the container header is updated too.
- The `.utoc` keeps a SHA1 hash of every chunk; the tool recomputes it for every changed chunk.
- With `--backup`, the `.utoc` and `.ucas` of each changed container are moved to the backup folder and `restore` puts them back. Keep `<BackupDir>` on the same drive as the game so the 52 GiB `.ucas` is moved instead of copied; the new files need about 30 GiB of free space with `--drop 1` (24 GiB with `--drop 2`).
- With `--backup`, `mipdrop` starts from the backed-up originals, which still hold every voice language. Run `lang` after `mipdrop`, and again if you run `mipdrop` once more.
- The settings change is computed from the original values: the `.ini` gets a first line `; gow-shrink: texture mip bias lowered by N`, and a later run with another `--drop` resets the values from it. Only that one `.pak` entry changes; the rest of `pakchunk0-WindowsNoEditor.pak` is copied as it is, and with `--backup` the original `.pak` goes to the backup folder too.
- `verify "<GameDir>" --game sb` decompresses every chunk and checks its hash; `--quick` checks only the layout and the container headers.

## SUCCUBUS

The paks have the same layout as Atomic Heart's, and the textures are handled the same way (see [Atomic Heart](#atomic-heart)). `--drop 1` has been verified in game, after `prune` and together with `lightmap` and `repack`.

```bat
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --dry-run --game succubus
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game succubus
```

- `--drop 1` removes 7.0 GiB of texture data from 3,063 textures (2048 -> 1024: 2,294), counting each package once. Run [`prune`](prune.md#succubus-copies-in-several-paks) first; on the original paks the dry run counts every copy of a package and shows a larger number.
- The game has no texture quality bias of its own (all texture groups use `LODBias=0`), so the removed level is missing at every texture setting.

## Lies of P

The paks have the same layout as Atomic Heart's, but they are compressed with zlib, their index is encrypted with AES, and the packages are cooked with unversioned properties. The textures are handled the same way (see [Atomic Heart](#atomic-heart)); the steps need the AES-256 key of the index (see [commands.md](commands.md#before-you-start)). `--drop 1` has been verified in game, after `prune`.

```bat
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --dry-run --game lop
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game lop
```

- `--drop 1` removes 34.6 GiB of texture data before compression from 16,962 textures (2048 -> 1024: 7,201, 4096 -> 2048: 842). 940 packages used by the UI are left as they are. Run [`prune`](prune.md#lies-of-p-copies-in-several-paks) first. After `prune`, the paks went from 49.6 GiB to 24.2 GiB.
- The rewritten paks are compressed with zlib like the originals, and the entries that were stored without compression are compressed too, so a separate `repack` is not needed. Changed entries are written without encryption; the index is encrypted again with the same key.
- The texture quality settings use a mip bias of 1 at Medium and 0 at High and Epic, so after `--drop 1` Medium looks as before and High and Epic lose one level of detail.

## NieR:Automata

The textures are in 24 CRI `.cpk` archives in `data\` (20.0 GiB). Each model or map has a `.dat` file and a `.dtt` file with the same name, sometimes in different `.cpk` files: the `.dtt` holds the texture data (`.wtp`, complete DDS files) and the meshes, and the `.dat` holds the texture table (`.wta`) with the offset and size of each DDS file. numpy is needed.

```bat
python -m tool scan "<GameDir>" --drop 1 --min-res 256 --game nier
python -m tool mipdrop "<GameDir>" --drop 1 --min-res 256 --in-place --backup "<BackupDir>\mipdrop" --game nier
python -m tool verify "<GameDir>" --game nier
```

| Setting | Textures | Saved | Notes |
|---|---|---|---|
| **`--drop 1 --min-res 256`** | **14,138** | **7.55 GiB** (`.cpk` files 20.0 → 12.5 GiB) | **Used by the desktop app.** 4096 → 2048: 14, 2048 → 1024: 1,552, 1024 → 512: 6,521, 512 → 256: 6,051 |
| `--drop 1` | 17,966 | 7.63 GiB | Also halves the 3,800 or so textures of 256 pixels and below |

`--drop 1 --min-res 256` has been verified in game. An earlier version re-encoded the start of the `.dat` files in a way that did not unpack in place, and the game stopped at "Loading Booting System..."; if you ran the texture step before this was fixed, restore it and run it again.

- Textures in the `ui`, `font`, `misctex` (map and icon textures), `credit` and `core` folders are left as they are, as are cube maps.
- For each texture, the DDS header gets the new resolution, pitch and mip count, and the top levels are cut from its data; the `.wta` table gets the new offsets and sizes. The meshes after the texture data in the `.dtt` move up and keep their alignment. In the `.dat` only the `.wta` bytes change. Most `.dat` files are compressed with CRILAYLA; the tool keeps the compressed data of the rest of the file and encodes only the start of the file again, so their size hardly changes. The game unpacks compressed files in place, inside the buffer that holds them, so every compressed file the tool writes is checked to unpack in place without overwriting data it has not read yet; a file that would fail the check, or would not get smaller, is stored without compression.
- The `.cpk` table, its checksum and the checksum of each changed file are written again. A `.cpk` with nothing to change is left as it is.
- A `.dat` and its `.dtt` can sit in different `.cpk` files, so `--in-place` writes every new `.cpk` file first, checks them all, and replaces the originals only after all checks passed. It needs room for all the new files at once (about 12.5 GiB).
- `verify` checks the checksums of every `.cpk` and that every `.wta` matches the DDS files in its `.wtp`; add `--quick` to skip the data checksums.
- Run it before [`repack`](repack.md#nierautomata): `.dtt` files that `repack` has compressed are left as they are.

## Baldur's Gate 3

`mipdrop` works on two packages in `Data`: the Granite virtual textures in `VirtualTextures.pak` and its 19 parts (78.48 GiB, almost all world textures) and the `.dds` textures in `Textures.pak` and its 3 parts (12.01 GiB, characters, items, effects and others).

```bat
python -m tool scan "<GameDir>" --drop 1 --game bg3
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game bg3
python -m tool verify "<GameDir>" --game bg3
```

| Setting | `VirtualTextures.pak` | `Textures.pak` | Notes |
|---|---|---|---|
| **`--drop 1`** | **15,573 of 15,595 textures, 78.48 → about 29.1 GiB** | **7,651 of 8,413 textures, 12.01 → 4.03 GiB** | **Used by the desktop app.** Saves about 57.5 GiB. Most textures 2048 → 1024 and 1024 → 512 |
| `--drop 2` | 78.48 → 8.87 GiB | | 2048 → 512 and 1024 → 256 for most textures |
| `--drop 1 --min-res 1024` | 4,177 textures, 78.48 → about 43.4 GiB | | Only textures of 2048 and more lose a level |

The sizes are rounded up to a power of two; many virtual textures have other sizes. `--drop 1` has been verified in game, on both packages and together with `repack`; the other settings have not been checked in game.

Virtual textures:

- Each tile set (`.gts`) lists, for every tile position of every mip level, either a tile or a fall-back to the tile of the level below; the game already uses these fall-backs for textures and layers that have fewer levels. `mipdrop` turns the top levels of each texture into such fall-backs and removes their tiles from the page files (`.gtp`).
- The levels to remove are counted for each texture from its size in the tile set, so `--min-res` and `--max-res` work per texture. A tile is removed only when every texture it covers loses that level. The lowest level of each tile set is always kept, and the 22 textures of 1×1 pixel are left as they are.
- The tiles left in a page file are packed into its pages again by the same rule the original files use; a page file whose tiles are all removed is taken out of the package and of the tile set (2,969 of them with `--drop 1`). The tile sets keep their size, and every remaining tile keeps its compressed bytes.
- Running it again with the same backup starts from the original package. Without a backup, running `--drop 1` again changes nothing in `VirtualTextures.pak`, because the levels to remove are counted from the sizes in the tile set.

`.dds` textures:

- Only the textures that the game's texture resources (`TextureBank` in `Shared.pak`, `Gustav.pak`, `GustavX.pak` and `Engine.pak`) list as streamed are changed; the 301 marked as not streamed, the 275 no resource lists, cube maps, volume textures and textures with one level are left as they are. DX10 headers (BC6H, BC7 and uncompressed formats) are read too.
- The top levels are cut from the file, and the header gets the new size, mip count and pitch; the rest of the file is kept byte for byte and compressed with LZ4 again, as the original entries are. The width and height in the texture resources are left as they are: 1,449 resources already list a different size than their `.dds` file in the original install, in both directions.
- Without a backup, running it again removes one more level of these textures.

Both packages:

- Each package is written again as a whole, in parts of at most 4 GiB, so it may have fewer parts afterwards; the parts that are no longer used are moved to the backup folder (or deleted without `--backup`), and `restore` puts all the original parts back. The lookup table at the end of the package keeps its original keys.
- The new parts are written as `*.gowshrink.tmp` next to the originals first, so the step needs free space for the whole new package (about 29 GiB for `VirtualTextures.pak` with `--drop 1`, 9 GiB with `--drop 2`), even with a backup folder on the same drive. The two packages are written one after the other.
- `verify` checks every tile set (each fall-back points to the tile of the level below, every tile is used and its chunk exists in its page file), every page file's page table, and that every compressed entry of `Textures.pak` decompresses; add `--quick` to check only the packages' file lists.

## Batman: Arkham City

The packages in `BmGame\CookedPCConsole` (Unreal Engine 3, compressed with LZO) describe each texture and hold its small mips; the large mips are chunks in the texture file caches `Textures.tfc`, `CharTextures.tfc` and `Normals.tfc` (3.77 GiB) next to them. The python-lzo package is needed.

```bat
python -m pip install python-lzo
python -m tool scan "<GameDir>" --drop 1 --game bac
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game bac
python -m tool verify "<GameDir>" --game bac
```

| Setting | Textures | Saved | Notes |
|---|---|---|---|
| **`--drop 1`** | **68,914 copies in 1,326 packages** | **2.82 GiB** (`.tfc` files 3.77 → 0.95 GiB) | **Used by the desktop app.** 4096 → 2048: 4, 2048 → 1024: 5,447, 1024 → 512: 38,970, 512 → 256: 14,877, 256 → 128: 9,614 |
| `--drop 2` | the same | 3.54 GiB | 1024 → 256 for most textures |

`--drop 1` has been verified in game (menus and play). An earlier version missed the textures of `Engine.upk`, which defines the texture classes itself, and the game closed at start-up; if you ran it before this was fixed, restore it and run it again. The counts are texture copies: the same texture is stored in many level packages, and all copies point to the same chunks in the cache (about 8,000 distinct textures).

- Only levels stored in a `.tfc` file are removed, and every texture keeps at least one of them, so textures that keep only their small mips inside the package (all UI textures among them) are left as they are, as are the lightmaps in `Lighting.tfc`.
- For each texture, the removed mips are cut from the package together with the top levels the game's cooker had already marked as unused, and the texture gets its new size and mip counts. The rest of the texture keeps its place in the package, so the offsets of the small mips stored there stay valid.
- A chunk is removed from the cache only when no remaining mip in any package points to it. The cache data that no texture points to at all (4.6 MiB in `Textures.tfc`, 15.2 MiB in `CharTextures.tfc`) is removed as well; the only thing that refers to it is the cooker's own record in `GlobalPersistentCookerData.upk`, which the game does not load. Every package that points into a cache that changed gets the new offsets, also when none of its own textures lose a level (1,331 packages in all).
- Only the compressed blocks that contain changed bytes are compressed again (with `lzo1x_999`); the other blocks are copied as they are, so a package without changes is written back byte for byte.
- The caches are shared by all packages, so the command works on the whole folder only, writes every new file as `*.gowshrink.tmp` first, checks them all and replaces the originals only after every check passed. It needs room for all the new files at once (about 3.7 GiB).
- The lightmaps in `Lighting.tfc` are handled by [`lightmap`](lightmap.md#batman-arkham-city).
- `verify` checks that every package decompresses, that its textures can be read, and that every chunk they point to is where they say.

## Resident Evil 6

The game keeps its textures inside the MT Framework `.arc` archives in `nativePC\arc\DX9` and `nativePC_dlc\arc\DX9`, each resource compressed with zlib. The textures are not streamed: every texture holds its full mip chain.

```bat
python -m tool scan "<GameDir>" --drop 1 --game re6
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game re6
python -m tool verify "<GameDir>" --game re6
```

| Setting | Textures | Saved | Notes |
|---|---|---|---|
| **`--drop 1`** | **48,343 in 2,043 `.arc` files** | **4.29 GiB** (those files 9.23 → 4.94 GiB) | **Used by the desktop app.** 2048 → 1024: 212, 1024 → 512: 6,419, 512 → 256: 15,856, 256 → 128: 13,058 |

- Textures of characters, stages, cutscenes, figures and effects lose their top level. The UI textures (`data\id`, `soft`, `system`, `etc`), textures marked `NOMIP`, textures with a single level and the 563 cube maps are left as they are.
- Each changed texture gets its new size and mip count and is compressed again with zlib at the level the game uses; the other resources in the archive are copied as they are. The entries are laid out again without gaps, as in the original archives.
- Some archives in `nativePC_dlc\arc\DX9` have the same name as archives in `nativePC\arc\DX9`, so the backup folder keeps the folders below the game folder (`<BackupDir>\mipdrop\nativePC\arc\DX9\...`).
- Every new archive is written as `*.gowshrink.tmp` and checked first; the originals are replaced only after every check passed. It needs room for all the new archives at once (about 5 GiB).
- `Patch to v1.10.bat` and `Patch to v1.06.bat` of some installs copy an original `Core.arc` over the game's; run `mipdrop` again afterwards if you use them.
- `verify` decompresses every resource of every archive and checks its size against the archive table.

## Indiana Jones and the Great Circle

The game runs on id Tech. Each texture is an `image` resource (BIM header) in the `.resources` files of `base` and `base\game\...`; the header lists every mip level with a 64-bit id, and the streamed levels are chunks with that id in the `base\*.streamdb` files. The small levels stay inside the resource.

```bat
python -m pip install pyooz numpy
python -m tool scan "<GameDir>" --drop 1 --min-res 256 --game indy
python -m tool mipdrop "<GameDir>" --drop 1 --min-res 256 --in-place --backup "<BackupDir>\mipdrop" --game indy
python -m tool verify "<GameDir>" --game indy
```

| Setting | Textures | Saved | Notes |
|---|---|---|---|
| **`--drop 1 --min-res 256`** | **33,664 in 22 `.streamdb` files** | **30.57 GiB** (23 `.streamdb` files 50.69 → 20.12 GiB) | **Desktop app default.** Verified in game. 4096 → 2048: 892, 2048 → 1024: 15,222, 1024 → 512: 9,691, 512 → 256: 7,847 |
| **`--drop 2 --min-res 256`** | **33,664** | **38.51 GiB** (→ 12.17 GiB) | **Desktop app option.** Verified in game; textures look noticeably softer. 4096 → 1024: 892, 2048 → 512: 15,180, 1024 → 256: 9,680, 512 → 256: 7,847 |
| `--drop 1` | 37,108 | 30.63 GiB (→ 20.06 GiB) | Also takes 256 → 128 (2,517) and 128 → 64 (918) |
| `--drop 2` | 37,108 | 38.76 GiB (→ 11.93 GiB) | |

- Only chunks are removed; the `.resources` files are not changed. The texture headers still list the removed level, and the game skips it the way it skips the levels that live in the optional high-quality pack (`*_hq.streamdb`, not part of a normal install): in an unmodified install, 20,840 of the 41,100 streamed textures already miss one or more top levels for this reason.
- The levels are counted from the largest one that is present, so `--drop 1` takes 2048 → 1024 for a texture whose 4096 level is in the high-quality pack.
- Every texture keeps at least one streamed level, so the 2,314 textures that have only one streamed level left are not changed.
- UI textures (`textures/guis`, `generated/swf`), the 2,643 cube maps, texture arrays and the 417 images with an older BIM version (light probes and terrain height tiles) are left as they are. A chunk that another image uses as one of its lower levels is kept.
- A `.streamdb` file is a header, an index sorted by id (id, offset / 16, size, kind) followed by a zero u32, and the chunks, each aligned to 16 bytes. The header carries two BLAKE3 hashes that the game checks: at 0x28 the hash of the index (with the zero u32), and at 0x68 the hash of the header's first 0x68 bytes. A file whose index hash is wrong is not used at all, and the game then draws nothing but lights. The new file keeps the order of the chunks and the header, with the new count and both hashes computed again. Written without removing anything, it is byte for byte the original.
- Every new file is written as `*.gowshrink.tmp` and checked (index, header and index hashes, and a CRC of every copied chunk run against the original); the originals are replaced only after every check passed. It needs room for all the new files at once (about 20 GiB).
- `verify` checks the header and index hashes, the index order and the chunk bounds of every `.streamdb` file and reads every image header. It also lists the images whose present levels have a gap; the unmodified game has 3 of these.
- Steam's file verification restores the original `.streamdb` files.

## Notes

- When both `--drop` and `--max-res` are given, whichever removes more wins.
- At least one record always remains in each chain. The tail record that bundles the small mips is never split.
- The GNF header lives only on the top mip block, so the tool moves it to the new top block and updates its resolution, `last_level`, pitch and size fields.
- Each output is checked with `verify` right after it is written. `--in-place` writes `*.gowshrink.tmp` next to the original and swaps it in only after the check passes.
- Run `mipdrop --in-place` only once without `--backup`: a second run removes more levels from the already reduced files. With `--backup`, every run rebuilds from the backed-up originals, so `--drop 1` followed by `--drop 2` does not stack.
