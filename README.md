# Game Optimization Wizard (gow-shrink)

Game Optimization Wizard reduces the install size of PC games. It lowers texture resolution, removes voice languages you do not use and recompresses game files, and each game keeps running as before.

![Game Optimization Wizard desktop app](images/app.png)

## Supported games

| Game | Executable | Install size | After all steps | Last checked | Checked version |
|---|---|---|---|---|---|
| [Atomic Heart](guide/games.md#atomic-heart) | `AtomicHeart.exe` | about 158 GB | about 55 GB | 2026-11-28 | `v0.4.0` |
| [Baldur's Gate 3](guide/games.md#baldurs-gate-3) | `bg3.exe` | about 155 GB | about 90 GB | 2026-12-04 | - |
| [Batman: Arkham City](guide/games.md#batman-arkham-city) | `BatmanAC.exe` | about 18 GB | about 14 GB | 2026-12-03 | - |
| [God of War (2018)](guide/games.md#god-of-war-2018) | `GoW.exe` | about 65 GB | about 25 GB | 2026-11-15 | `v0.1.0` |
| [God of War Ragnarök](guide/games.md#god-of-war-ragnarök) | `GoWR.exe` | about 176 GB | about 70 GB | 2026-11-15 | `v0.1.0` |
| [Indiana Jones and the Great Circle](guide/games.md#indiana-jones-and-the-great-circle) | `TheGreatCircle.exe` | about 94 GB | about 54 GB | 2026-12-06 | - |
| [Lies of P](guide/games.md#lies-of-p) | `LOP.exe` | about 61 GB | about 28 GB | 2026-12-01 | `v0.5.10` |
| [NieR:Automata](guide/games.md#nierautomata) | `NieRAutomata.exe` | about 27 GB | about 14 GB | 2026-12-01 | `v0.5.10` |
| [Resident Evil 7 biohazard](guide/games.md#resident-evil-7-biohazard) | `re7.exe` | about 65 GB | about 16 GB | 2026-11-19 | `v0.2.0` |
| [Resident Evil Village](guide/games.md#resident-evil-village) | `re8.exe` | about 38 GB | about 15 GB | 2026-11-19 | `v0.2.0` |
| [SILENT HILL 2 Remake](guide/games.md#silent-hill-2-remake) | `SHProto.exe` | about 37 GB | about 13 GB | 2026-12-06 | - |
| [SILENT HILL f](guide/games.md#silent-hill-f) | `SHf.exe` | about 50 GB | about 27 GB | 2026-11-16 | `v0.2.0` |
| [Stellar Blade](guide/games.md#stellar-blade) | `SB.exe` | about 65 GB | about 36 GB | 2026-11-28 | `v0.4.0` |
| [SUCCUBUS](guide/games.md#succubus) | `Succubus.exe` | about 124 GB | about 20 GB | 2026-11-30 | `v0.4.5` |

The steps of each game, what they save and how they were checked are in [guide/games.md](guide/games.md).

### Unsupported games

| Game | Executable | Reason | Last checked |
|---|---|---|---|
| Black Myth: Wukong | `b1.exe` | The game checks the RSA signature in the `.sig` file next to each `.pak` and does not start when a signature is missing or does not match, so it rejects any pak the tool rewrites. | 2026-11-29 |
| PRAGMATA | `PRAGMATA.exe` | Same as Resident Evil Requiem: the game verifies a signature on its `.pak` files, so it rejects any pak the tool rewrites. | 2026-11-29 |
| Resident Evil Requiem | `re9.exe` | The game verifies a signature on its `.pak` files, so it rejects any pak the tool rewrites. (RE7 and RE8 have no such check and are supported.) | 2026-11-29 |

## Using the desktop app

1. Download `gow-shrink.exe` from the [Releases](https://github.com/mash9/gow-shrink/releases) page and double-click it. It needs no Python and already includes every extra package.
2. Pick the game in the list on the left; type in the search box above the list to filter it.
3. Press **Change folder** and select the folder that contains the game's executable (see the table above). The dot next to the game turns green when the folder is found.
4. Decide whether to keep the original files (see below).
5. Press **Run** on the first step and confirm. The progress bar shows how far the step is; the output at the bottom shows the details.
6. Start the game and check it before you run the next step. Run the steps from top to bottom.

Each step shows about how much it saves. Some steps have options under their description: on the Stellar Blade voice step, tick the languages you want to keep, and the saved amount updates as you tick. A language the step always keeps, such as the Korean voice of Stellar Blade, is shown ticked and cannot be unticked. Every step asks for confirmation before it starts; if it already ran since the app was opened, the question also says whether running it again would remove more.

### Keeping the original files

Turn on **Keep the original files** and choose a folder to move the originals there instead of replacing them. Each step gets its own subfolder, for example `<BackupDir>\sb-mipdrop`. Choose a folder on the same drive as the game: the originals are then moved instead of copied, which is much faster and needs no extra space for them.

To undo a step, close the game and press **Restore** under its **Run** button; the button shows up when that step's backup folder holds files to put back. Steps are undone from the last one, because a later step starts from the files the earlier step made: the app asks you to restore the later steps first, and **Restore all** undoes every step of the game in the right order. Running a step again while a later step still has a backup asks for confirmation, because restoring that later step afterwards would bring back old files. Once you are happy with the result, you can delete the backup folder to free the space.

With the switch off, the original files are replaced and cannot be restored except by reinstalling or verifying the game files in the store.

### Before you start

- Close the game before running a step.
- A step writes the new file next to the original and replaces the original only after the new file has been checked. Before writing anything, the step checks that the drives have enough free space for the whole step and stops with the amount it needs if they do not. With **Keep the original files** on a backup folder on the game's drive, the originals keep their space until you delete the backup folder, so the step needs room for all the new files at once; without a backup, it only needs room for one new file at a time.
- A game update, or verifying the game files in the store, can put original files back. Run the steps again afterwards.
- God of War Ragnarök: if the screen stays black after the steps, quit the game, end any `GoWR.exe` process that is still running (for example in Task Manager) and start it again (see [guide/games.md](guide/games.md#god-of-war-ragnarök)).

## Command line

Every step can also be run from Command Prompt with Python 3.11+, and the command line has more commands and options than the app (for example a different texture level, or keeping several voice languages in other games). The commands for each game, the extra packages they need, and how to keep a backup and restore it, are in [guide/commands.md](guide/commands.md).

| Command | What it does | Games |
|---|---|---|
| [`mipdrop`](guide/mipdrop.md) | Removes the top mip levels of streamed textures | All |
| [`lang`](guide/lang.md) | Removes voice languages you do not keep | All but SILENT HILL 2 Remake and SILENT HILL f (Batman: Arkham City: the voice tracks of the cutscene movies; Baldur's Gate 3: text languages) |
| [`lightmap`](guide/lightmap.md) | Removes the top mip levels of baked lightmaps and shadowmaps | Atomic Heart, Batman: Arkham City, SUCCUBUS |
| [`shvol`](guide/shvol.md) | Halves the resolution of the SH lighting volumes | God of War (2018) |
| [`prune`](guide/prune.md) | Removes pak entries replaced by later patches or copied in DLC paks, or copies of packages stored in several paks | Lies of P, Resident Evil 7, Resident Evil Village, SUCCUBUS |
| [`repack`](guide/repack.md) | Compresses uncompressed `.pak` or `.cpk` entries, or compresses packages and texture tiles again with a stronger setting | Atomic Heart, Baldur's Gate 3, Batman: Arkham City, Lies of P, NieR:Automata, Stellar Blade, SUCCUBUS |
| `restore` | Puts the originals back from a backup folder | All |

Extra Python packages for the command line: python-lzo (Batman: Arkham City), numpy (God of War 2018, NieR:Automata, SILENT HILL 2 Remake, SILENT HILL f), lz4 (Baldur's Gate 3, God of War Ragnarök), zstandard (Baldur's Gate 3), pyooz (SILENT HILL 2 Remake, SILENT HILL f, Stellar Blade), pycryptodome (Lies of P), cricodecs (NieR:Automata `repack`). The desktop app includes them all.

Lies of P encrypts the index of its `.pak` files. The tool needs the AES-256 key of that index and does not ship it; enter it with **Enter key** next to **Change folder** in the desktop app, or pass it with `--key` on the command line (see [guide/commands.md](guide/commands.md#before-you-start)).

## License

Copyright (C) 2026 Park Geun-young (박근영).

Game Optimization Wizard (gow-shrink) is free software: you can redistribute it
and/or modify it under the terms of the GNU General Public License version 3 as
published by the Free Software Foundation. See [LICENSE](LICENSE). It is
distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without
even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
