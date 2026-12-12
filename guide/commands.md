# Command line: recommended steps by game

The commands below run the recommended steps of each game, the same ones the desktop app runs. What each step saves and how it was checked is in [games.md](games.md).

Back to the [README](../README.md).

## Before you start

- Run the commands from the repository folder in Command Prompt.
- Replace `<GameDir>` with the folder that contains the game's `.exe`, and keep the quotes. Given the game folder, each command finds the subfolder it works on (for example `exec\wad\pc_le`, `exec` or `SHf\Content\Paks`) by itself; you can still pass that subfolder, or single files, directly. The per-game executable names and subfolders are listed in `tool/games.json`.
- Without `--backup`, these commands replace game files directly, so run each one once and start the game after each step.
- Lies of P, Black Myth: Wukong, PRAGMATA and Resident Evil Requiem need keys that are not part of this repository. On the command line, pass the key with `--key <hex digits>`; in the desktop app, press **Enter key** next to **Change folder**, paste the key and press **Check key**; the steps stay disabled until the key opens the game's `.pak` files. Lies of P and Black Myth: Wukong need the AES-256 key of their `.pak` index (for Lies of P, the same key that tools such as FModel use to open the game); PRAGMATA and Resident Evil Requiem need the RSA public key of their `.pak` table. Black Myth: Wukong, PRAGMATA and Resident Evil Requiem check signatures on their `.pak` files and refuse the files the tool rewrites, so they are listed as unsupported in the README.
- To keep the originals so a step can be undone with `restore`, add `--backup "<BackupDir>"` and use a separate folder for each step. Options and details are in the guide of each command: [mipdrop](mipdrop.md), [shvol](shvol.md), [lang](lang.md), [prune](prune.md), [lightmap](lightmap.md), [repack](repack.md).

## Atomic Heart

Verified in game with all four steps.

```bat
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game ah
python -m tool lightmap "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\lightmap" --game ah
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game ah
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game ah
```

## Baldur's Gate 3

`mipdrop` and `repack` have been verified in game; `lang` has not been checked in game yet. `<GameDir>` is the folder above `bin\bg3.exe`. `mipdrop` needs free space for the whole new `VirtualTextures.pak` (about 29 GiB), even with a backup folder on the same drive. Replace `korean` with the text languages you keep.

```bat
python -m pip install lz4 zstandard
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game bg3
python -m tool lang "<GameDir>" --keep english --keep korean --backup "<BackupDir>\lang" --game bg3
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game bg3
```

## Batman: Arkham City

Verified in game with all four steps. `<GameDir>` is the folder above `Binaries\Win32\BatmanAC.exe`.

```bat
python -m pip install python-lzo
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game bac
python -m tool lightmap "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\lightmap" --game bac
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game bac
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game bac
```

## Ghost of Tsushima DIRECTOR'S CUT

Checked in game with both steps. Replace `japanese` with the voice languages you keep, or leave out `--keep japanese` to keep only English.

```bat
python -m pip install lz4
python -m tool mipdrop "<GameDir>" --drop 1 --min-res 1024 --in-place --backup "<BackupDir>\mipdrop" --game got
python -m tool lang "<GameDir>" --keep english --keep japanese --backup "<BackupDir>\lang" --game got
```

## God of War (2018)

```bat
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --game gow
python -m tool shvol "<GameDir>" --game gow
python -m tool lang "<GameDir>" --keep english --game gow
```

## God of War Ragnarök

```bat
python -m pip install lz4
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --game gowr
python -m tool lang "<GameDir>" --keep english --game gowr
```

## Indiana Jones and the Great Circle

Verified in game with all three steps (the texture step with `--drop 1` and with `--drop 2`, both with `--min-res 256`); the install went from about 94 GB to 54 GB with `--drop 1`. `mipdrop` needs free space for all the new `.streamdb` files at once (about 20 GiB), and `lang` and `prune` for the rewritten `.resources` files (about 11 GiB).

```bat
python -m pip install pyooz numpy
python -m tool mipdrop "<GameDir>" --drop 1 --min-res 256 --in-place --backup "<BackupDir>\mipdrop" --game indy
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game indy
python -m tool prune "<GameDir>" --backup "<BackupDir>\prune" --game indy
```

## Lies of P

Verified in game with both steps.

```bat
python -m pip install pycryptodome
python -m tool prune "<GameDir>" --backup "<BackupDir>\prune" --game lop --key <AESKey>
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game lop --key <AESKey>
```

## NieR:Automata

Verified in game with all three steps.

```bat
python -m pip install numpy
python -m tool mipdrop "<GameDir>" --drop 1 --min-res 256 --in-place --backup "<BackupDir>\mipdrop" --game nier
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game nier
python -m pip install cricodecs
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game nier
```

## Resident Evil 6

```bat
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game re6
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game re6
```

## Resident Evil 7 biohazard

```bat
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --game re7
python -m tool lang "<GameDir>" --keep english --game re7
python -m tool prune "<GameDir>" --dlc --game re7
```

## Resident Evil Village

```bat
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --game re8
python -m tool lang "<GameDir>" --keep english --game re8
python -m tool prune "<GameDir>" --game re8
```

## SILENT HILL 2 Remake

```bat
python -m pip install pyooz numpy
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --game sh2
```

## SILENT HILL f

```bat
python -m pip install pyooz numpy
python -m tool mipdrop "<GameDir>" --drop 2 --in-place --game shf
```

## Stellar Blade

```bat
python -m pip install pyooz
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --game sb
python -m tool lang "<GameDir>" --keep english --game sb
python -m tool repack "<GameDir>" --game sb
```

## SUCCUBUS

Verified in game with all four steps.

```bat
python -m tool prune "<GameDir>" --backup "<BackupDir>\prune" --game succubus
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game succubus
python -m tool lightmap "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\lightmap" --game succubus
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game succubus
```
