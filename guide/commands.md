# Command line: recommended steps by game

The commands below run the recommended steps of each game, the same ones the desktop app runs. What each step saves and how it was checked is in [games.md](games.md).

Back to the [README](../README.md).

## Before you start

- Run the commands from the repository folder in Command Prompt.
- Replace `<GameDir>` with the folder that contains the game's `.exe`, and keep the quotes. Given the game folder, each command finds the subfolder it works on (for example `exec\wad\pc_le`, `exec` or `SHf\Content\Paks`) by itself; you can still pass that subfolder, or single files, directly. The per-game executable names and subfolders are listed in `tool/games.json`.
- Without `--backup`, these commands replace game files directly, so run each one once and start the game after each step.
- Black Myth: Wukong, PRAGMATA and Resident Evil Requiem need keys that are not part of this repository, in `keys.json` in the repository root (or next to `gow-shrink.exe`; the file is in `.gitignore`): `{"bmw": {"aes_key": "<64 hex digits>"}, "pragmata": {"pak_key": "<256 hex digits>"}, "re9": {"pak_key": "<256 hex digits>"}}`. The desktop app asks for a missing key the first time you run a step of these games and saves it there. These games check signatures on their `.pak` files and refuse the files the tool rewrites, so they are listed as unsupported in the README.
- To keep the originals so a step can be undone with `restore`, add `--backup "<BackupDir>"` and use a separate folder for each step. Options and details are in the guide of each command: [mipdrop](mipdrop.md), [shvol](shvol.md), [lang](lang.md), [prune](prune.md), [lightmap](lightmap.md), [repack](repack.md).

## Atomic Heart

Verified in game with all four steps.

```bat
python -m tool mipdrop "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\mipdrop" --game ah
python -m tool lightmap "<GameDir>" --drop 1 --in-place --backup "<BackupDir>\lightmap" --game ah
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game ah
python -m tool repack "<GameDir>" --backup "<BackupDir>\repack" --game ah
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
