# prune: remove replaced patch data

`prune` removes the entries that a later patch pak replaces from `re_chunk_000.pak` and its `re_chunk_000.pak.patch_*.pak` updates. With `--dlc`, it also removes the entries of the DLC paks that are byte-identical copies of entries in the main paks. It works on Resident Evil 7 biohazard and Resident Evil Village. On SUCCUBUS and Lies of P it removes the copies of packages that several `.pak` files hold ([SUCCUBUS](#succubus-copies-in-several-paks), [Lies of P](#lies-of-p-copies-in-several-paks)). On Indiana Jones and the Great Circle it empties the `.resources` entries that a later `_patchN` file replaces ([Indiana Jones](#indiana-jones-and-the-great-circle-replaced-resources)).

Back to the [README](../README.md).

Verified in game, with `mipdrop` and `lang` applied first: `--dlc` on Resident Evil 7 biohazard, the patch chain on Resident Evil Village. On SUCCUBUS, verified in game as the first step, followed by `mipdrop`, `lightmap` and `repack`.

## What it removes

The game reads `re_chunk_000.pak` and then `patch_001`, `patch_002`, ... in number order. When several of them contain the same path, the game uses the one in the highest-numbered pak. The older copies stay in the earlier paks but are never read:

| Pak | Replaced entries | Size |
|---|---|---|
| `re_chunk_000.pak` | 2,376 | 10.75 GiB -> 9.94 GiB |
| `re_chunk_000.pak.patch_001.pak` | 328 | 0.76 GiB -> 1.8 MiB |
| `re_chunk_000.pak.patch_004.pak` | 5 (all) | 12.0 MiB -> empty |
| `re_chunk_000.pak.patch_005.pak` | 16 | 23.1 MiB -> 1.8 MiB |
| `patch_006`, `patch_007`, `patch_008` | 432 | less than 1 MiB |
| **Total** | | **1.60 GiB** |

Most of the replaced data is scene, prefab and material files and the SDF volumes, which `re_chunk_000.pak`, `patch_001` and `patch_006` each store in full. The sizes above were measured after `mipdrop` and `lang`.

## Commands

Show what would be removed (does not touch any file):

```bat
python -m tool prune "<GameDir>" --dry-run
```

Apply, keeping the originals so the change can be undone:

```bat
python -m tool prune "<GameDir>" --backup "<BackupDir>\prune"
python -m tool restore --backup "<BackupDir>\prune"
```

| Option | Meaning |
|---|---|
| `--backup DIR` | Move the original paks here so `restore` can put them back; without it the originals are replaced |
| `--dlc` | Also remove DLC entries that are byte-identical to the main paks (see below) |
| `--dry-run` | Print the plan without writing anything |
| `--game re7` / `--game re8` | Refuse other games (default: detect from `re7.exe` / `re8.exe`) |

## How it works

- For every path, the copy in the last pak of the chain is kept and all earlier copies are removed from their paks. The last pak (`patch_009`) is never changed.
- Only the entry is removed from the pak's table. Data that a kept entry still shares is kept, and the rest of each pak is copied byte for byte in the original order, without recompression.
- A pak with no entries left is not deleted. It is written as an empty 16-byte pak, the same as the `patch_002` and `patch_003` files the game ships, so the patch numbers stay continuous.
- Before anything is written, every removed entry's replacement is decompressed and must have the same resource type. Each new pak is checked (layout and the CRC of every kept entry) before it replaces the original.
- Without `--dlc`, the DLC paks in `dlc\` are not read or changed.
- Some installs ship the patch paks as empty 0-byte files (Resident Evil 7 biohazard). These are skipped; the chain is then `re_chunk_000.pak` alone and there is nothing to remove.
- Running `prune` again changes nothing.

## DLC copies (`--dlc`)

The DLC paks of Resident Evil 7 biohazard store full copies of many resources of `re_chunk_000.pak`. `--dlc` removes the copies from the DLC paks and keeps the one in the main paks:

| Pak | Copies | Size (original) |
|---|---|---|
| `re_dlc_stm_529930.pak` | 12,117 | 9.65 GiB -> 1.18 GiB |
| `re_dlc_stm_530610.pak` | 15,574 | 12.63 GiB -> 1.91 GiB |
| `re_dlc_stm_530611.pak` | 5,957 | 11.68 GiB -> 6.55 GiB |
| `re_dlc_stm_564190.pak` | 3,105 | 5.99 GiB -> 4.01 GiB |
| 11 small DLC paks | 8-9 each | about 2 MiB each |
| **Total** | | **26.33 GiB** (about 6.0 GiB after `mipdrop`) |

```bat
python -m tool prune "<GameDir>" --dlc --dry-run --game re7
python -m tool prune "<GameDir>" --dlc --backup "<BackupDir>\prune" --game re7
```

- An entry is removed only when the same path is in the main chain and the contents are the same byte for byte: the raw data is compared when both use the same compression, otherwise both are decompressed and compared. The entry checksums are not used.
- The main paks are always read from the game folder. With `--backup`, the DLC paks are rebuilt from the originals in the backup folder.
- Entries whose contents differ from the main paks are kept. Entries that only the DLC paks share with each other (about 0.57 GiB) are kept too: unlike the patch paks, a DLC pak may be read without the others.
- It relies on the main pak copy being available whenever a DLC is played. This was verified in game on Resident Evil 7 biohazard; it has not been tried on Resident Evil Village.

## SUCCUBUS: copies in several paks

SUCCUBUS stores the assets each chunk needs inside that chunk's `.pak` file, so many packages are in several paks at once: 26,982 files, 62.6 GiB of extra copies, all byte-identical to each other. `prune` keeps one copy of each package and removes the others:

| Pak | Files removed | Size |
|---|---|---|
| `pakchunk21-WindowsNoEditor.pak` | 7,098 | 26.33 GiB -> 24.60 GiB |
| `pakchunk22`, `23`, `24` | 22,233-23,304 each | about 12.4 GiB -> about 4.5 GiB each |
| `pakchunk1004` | 20,161 | 9.21 GiB -> 1.71 GiB |
| `pakchunk1010` | 21,899 | 14.06 GiB -> 6.95 GiB |
| `pakchunk1013` | 20,784 | 11.75 GiB -> 5.19 GiB |
| `pakchunk1005`, `1008`, `1009`, `1012` | 16,638-16,708 each | about 4.1 GiB -> less than 0.25 GiB each |
| `pakchunk1001`, `1007` | 293, 112 | less than 0.25 GiB each |
| **Total** | | **62.63 GiB** |

```bat
python -m tool prune "<GameDir>" --dry-run --game succubus
python -m tool prune "<GameDir>" --backup "<BackupDir>\prune" --game succubus
```

- The remaining entries are copied as they are; entries stored without compression stay uncompressed.
- The `.uasset`, `.uexp` and `.ubulk` of a package are kept or removed together, so each package stays whole in one pak and `mipdrop` and `lightmap` can still read it.
- A package is removed only when every copy has the same files, and each file has the same size, compression and SHA-1 in its pak entry header. Copies that differ in any of these are kept.
- The copy in the pak with the lowest chunk number is kept. The base game chunks (0, 10, 21-24) come before the DLC chunks (1001 and up), so the base game's assets stay in the base game paks. Assets that only DLC paks share are kept in the lowest-numbered DLC pak, so removing that DLC pak later would also take them away from the other DLC.
- Only the entries are removed from each pak's index; the rest is copied as it is. Each new pak is checked before it replaces the original. Running `prune` again changes nothing.
- Run it first: the later steps then work on each package once.


## Lies of P: copies in several paks

The chunk 2 paks of Lies of P hold copies of 6,396 packages that the chunk 0 and 1 paks also hold, all byte-identical. `prune` keeps the copy in the pak with the lowest chunk number, so the copies are removed from the chunk 2 paks (5.05 GiB of entries in the dry run):

| Pak | Size |
|---|---|
| `pakchunk2-WindowsNoEditor.pak` | 2.75 GiB -> 2.11 GiB |
| `pakchunk2_s1-WindowsNoEditor.pak` | 2.77 GiB -> 1.91 GiB |
| `pakchunk2_s2-WindowsNoEditor.pak` | 3.10 GiB -> 1.30 GiB |
| `pakchunk2_s3`, `_s4`, `_s5` | 0.3 to 0.9 GiB less each |
| `pakchunk2_s6`, `_s9` | less than 0.1 GiB each |
| **Total** | **5.05 GiB** |

```bat
python -m tool prune "<GameDir>" --dry-run --game lop
python -m tool prune "<GameDir>" --backup "<BackupDir>\prune" --game lop
```

The `.pak` index is encrypted; `prune` needs the AES-256 key of the index (see [commands.md](commands.md#before-you-start)) and writes the new index with the same key. The original chunk 2 paks also hold about 2.5 GiB of space that no entry uses, which the rewrite drops, so the paks went from 57.1 GiB to 49.6 GiB (7.6 GiB). Verified in game as the first step, followed by `mipdrop --drop 1`.
## Indiana Jones and the Great Circle: replaced resources

Each level has a `.resources` file (`base\game\relic\...\<level>_pc.resources`, and `base\gameresources_pc.resources` and others for the whole game) and may have `<level>_patch1_pc.resources`, `_patch2` and so on. A resource with the same type, name and variation in a later patch file replaces the one in the earlier files. One file can hold several resources with the same name and a different variation (for example a shader built for several GPU features); those are all used and are never touched. `prune` empties the replaced entries: each stays in the table with no data, and the data after it moves up, keeping the 16-byte and 4096-byte alignment of the original. The names stay as they were, and the patch files are not changed. The game checks two FarmHash64 values in the header (one over the header, one over the tables) and refuses a file whose tables changed without them, so both are computed again.

```bat
python -m tool prune "<GameDir>" --game indy --dry-run
python -m tool prune "<GameDir>" --backup "<BackupDir>\prune" --game indy
```

- 10,374 entries in 25 `.resources` files, 0.68 GiB. Verified in game, after `mipdrop` and `lang`. An earlier version compared only the type and name, also emptied the other variations in the same file, and the game stopped when it loaded a shader (`Get entry of renderprogresource:... from gamerenderprogs_pc.resources failed`); if you ran that version, run `prune` again with the same `--backup`.
- Each new file is written next to the original as `*.gowshrink.tmp` and checked (the tables outside the changed entries, every entry's size and position, and a CRC of all copied data) before any original is replaced. It needs room for all the new files at once (about 11 GiB).
- `lang` changes the same files (it empties the lip sync of removed voice languages). Run `lang` first and `prune` after it, and restore `prune` first. With the same `--backup`, `prune` starts again from its backed-up files.

## Order with the other steps

`mipdrop`, `lang` and `prune` all rewrite the same paks. Use a separate backup folder for each step, run `prune` last, and restore in reverse order (`prune`, then `lang`, then `mipdrop`). Running `mipdrop` or `lang` again with their own backup rebuilds the paks from the originals and brings the replaced entries back; run `prune` again afterwards.
