# Steps and results by game

The steps the desktop app runs for each game, in order, what each one saves and how the results were checked. Saved sizes are in GiB (1 GiB = 1024³ bytes). The commands that run the same steps from Command Prompt are in [commands.md](commands.md).

Back to the [README](../README.md).

## Atomic Heart

| Step | Saved | Status |
|---|---|---|
| Textures | 20.6 GiB (paks 151.7 → 131.1 GiB) | Verified in game |
| Lightmaps | 30.7 GiB of texture data (12.3 GiB in compressed paks) | Verified in game |
| Voice languages | about 15.1 GiB | Verified in game |
| Compress .pak files | about 66.8 GiB on unmodified paks | Verified in game |

All four steps were applied to one install and the game was played without problems; the 19 paks went from 151.7 GiB to 45.4 GiB (Textures 151.7 → 131.1 GiB, then Voice languages and Compress .pak files → 57.7 GiB, then Lightmaps → 45.4 GiB) and the whole game folder to about 55 GB. Lightmaps ran last here, on the compressed paks. The Voice languages and Compress .pak files values are estimates; after the texture and voice steps, compression saves less on its own. Textures used by the UI are left as they are. The voice step keeps English. Run the steps in the order shown (see [repack.md](repack.md#order-with-the-other-steps)).

## Baldur's Gate 3

| Step | Saved | Status |
|---|---|---|
| Textures | 57.4 GiB (`VirtualTextures.pak` 78.48 → 29.11 GiB, `Textures.pak` 12.01 → 4.03 GiB) | Verified in game |
| Text languages | up to 0.22 GiB (13 to 31 MiB per language) | Not checked in game yet |
| Compress .pak files | 3.4 GiB after Textures (`VirtualTextures.pak` 29.11 → 26.03 GiB, `Textures.pak` 4.03 → 3.71 GiB) | Verified in game |

Textures and then Compress .pak files were applied to one install and the game runs normally with correct textures; the two packages went from 90.5 GiB to 29.7 GiB.

Its executable is `bin\bg3.exe`; select the game folder above `bin`. Almost all world textures are Granite virtual textures in `Data\VirtualTextures.pak` and its 19 parts (78.48 GiB of the 144.7 GiB in `Data`); the textures of characters, items and effects are `.dds` files in `Data\Textures.pak` and its 3 parts (12.01 GiB).

- **Textures** removes the top mip level of 15,573 of the 15,595 virtual textures (most of them 2048 → 1024 and 1024 → 512): the tile sets fall back to the next level for those tiles, as they already do for textures and layers with fewer levels, and the page files are packed again without them. It also removes the top mip level of 7,651 of the 8,413 `.dds` textures in `Textures.pak`; the 301 that the game's texture resources mark as not streamed, the 275 that no texture resource lists, and cube maps and volume textures are left as they are (see [mipdrop.md](mipdrop.md#baldurs-gate-3)). Nothing is encoded again. The step needs free space for the whole new `VirtualTextures.pak`, about 29 GiB, even with a backup folder on the same drive.
- **Text languages**: the voice-over is English only (`Localization\Voice.pak`, 14 GiB), so this step only removes the text of the languages you do not keep, one folder per language in `Data\Localization`. English is always kept (see [lang.md](lang.md#baldurs-gate-3)).
- **Compress .pak files** compresses the tiles inside the virtual texture page files again with LZ4 instead of the weaker FastLZ, a codec the game's texture streaming already includes, and compresses the `.dds` textures of `Textures.pak` again with zstd instead of LZ4. The texture data is the same after decompression. The virtual texture files themselves stay uncompressed in the package: the game reads them directly from the package and breaks when they are compressed (see [repack.md](repack.md#baldurs-gate-3)). Run it last.

The texture resources of the game (`TextureBank` in `Shared.pak` and others) also list a width and height for each texture, but 1,449 of them already differ from the `.dds` file in the original install, in both directions, so they are left as they are.

## Batman: Arkham City

| Step | Saved | Status |
|---|---|---|
| Textures | 2.82 GiB (`Textures`, `CharTextures` and `Normals` caches 3.77 → 0.95 GiB) | Verified in game |
| Lightmaps | 0.48 GiB (`Lighting.tfc` 0.61 → 0.13 GiB) | Verified in game |
| Movie voice languages | 0.29 GiB (French, Italian, German and Spanish tracks) | Verified in game |
| Recompress .upk and .tfc files | 0.32 GiB after the steps above (about 0.6 GiB on unmodified files) | Verified in game |

The Game of the Year Edition runs on Unreal Engine 3. Its executable is `Binaries\Win32\BatmanAC.exe`; select the game folder above `Binaries`. The game keeps the top mip levels of its textures in four texture file caches (`.tfc`) in `BmGame\CookedPCConsole`, and its 2,648 `.upk` packages, compressed with LZO, describe the textures and hold their small mips. All steps need the python-lzo package, which the desktop app includes.

- **Textures** removes the top mip level of every texture with at least two levels in the `Textures`, `CharTextures` and `Normals` caches (about 8,000 textures, most of them 1024 → 512), removes that data and the 20 MiB of cache data that no texture uses, and updates the 1,331 packages that use the caches (see [mipdrop.md](mipdrop.md#batman-arkham-city)). UI textures are left as they are.
- **Lightmaps** does the same for the 3,386 baked lightmaps and shadowmaps in `Lighting.tfc` (most of them 1024 → 512) and removes the 152 MiB of that file that no lightmap uses (see [lightmap.md](lightmap.md#batman-arkham-city)).
- **Movie voice languages**: the game's own voice-over is English only, but each cutscene movie also carries French, Italian, German and Spanish voice tracks. The step removes the tracks of the languages you do not keep from the `.usm` files without encoding anything again; English and the music and effects tracks are always kept (see [lang.md](lang.md#batman-arkham-city)).
- **Recompress .upk and .tfc files** compresses every block of the packages and every chunk of the caches again with `lzo1x_999`, the strongest setting of the LZO compression the game already uses, and updates the offsets in the packages (see [repack.md](repack.md#batman-arkham-city)). Run it last.

An earlier version of the texture step missed the textures of `Engine.upk`, the package that defines the texture classes, and the game closed at start-up; if you ran it before this was fixed, restore it and run it again.

The story cutscenes are only in `BmGame\MoviesStereo` (7.9 GiB), so that folder cannot be removed, and the video and sound are not encoded again. All four steps were applied to one install in this order and the game runs normally; `BmGame\CookedPCConsole` went from 8.60 GiB to 4.96 GiB and the whole install from about 18.2 GB to about 13.9 GB.

## Lies of P

| Step | Saved | Status |
|---|---|---|
| Duplicate data | 7.6 GiB (paks 57.1 → 49.6 GiB) | Verified in game |
| Textures | 25.4 GiB (paks 49.6 → 24.2 GiB) | Verified in game |

The 22 `.pak` files (57.1 GiB) are compressed with zlib, and their index is encrypted with AES: the steps need the AES-256 key of the index (see [commands.md](commands.md#before-you-start)). 6,396 packages are stored as byte-identical copies in the chunk 2 paks as well as in the chunk 0 or 1 paks; the first step keeps the copy with the lowest chunk number (see [prune.md](prune.md#lies-of-p-copies-in-several-paks)); it also drops about 2.5 GiB of space in those paks that no entry uses. The texture step removes 34.6 GiB of texture data before compression and also compresses the entries that were stored without compression. The Medium texture setting looks as before; High and Epic lose one level of detail. The game has no voice languages to remove, and its lightmaps are virtual textures that `lightmap` does not handle. Run the steps in the order shown.

Both steps were applied to one install in this order and the game runs normally, checked with a save that has every Stargazer unlocked, at St. Frangelico Cathedral and the Grand Exhibition among other places: the 22 paks went from 57.1 GiB to 24.2 GiB and the whole game folder from about 61 GB to 28.3 GB.

## Ghost of Tsushima DIRECTOR'S CUT

| Step | Saved | Status |
|---|---|---|
| Textures | 18.66 GiB (27 `gapack_bitmaps_*.psarc` files 32.68 → 14.02 GiB) | Checked in game |
| Voice languages | 14.42 GiB (10 languages besides English, about 1.4 GiB each) | Checked in game |

The game is the Nixxes PC version; its executable is `GhostOfTsushima.exe` and its data is in `cache_pc\psarc`. Each `.psarc` file is a Sony PSARC archive wrapped in Nixxes block compression (LZ4).

- **Textures** removes the top mip level of 11,341 textures in the `gapack_bitmaps_*.psarc` files (most of them 2048 → 1024) and compresses the blocks again with LZ4 at the level the game uses. None goes below 1024 pixels, so textures of 1024 pixels or less are left as they are. UI textures (icons, menus, maps, loading screens and screen masks), the katana textures, cube maps and lookup textures are also left as they are; the katanas are kept because the title screen shows the sword up close. Nothing is encoded again.
- **Voice languages** keeps English and the languages you tick and removes the `lang_<language>_audio.psarc` files of the others. The game opens only the file of the voice language it is set to; set it to one you keep.

The music is Wwise (`music_*.psarc`) and the movies are WebM, so they are not encoded again. The other archives are already compressed with LZ4 at the game's level, and the game reads only LZ4, so there is no recompression step. The `Bonus Content` folder (soundtrack and art book, about 0.67 GB) is not used by the game.

## God of War (2018)

| Step | Saved | Status |
|---|---|---|
| Textures | 34.6 GiB | Verified in game |
| Lighting volumes | 2.1 GiB | Verified in game |
| Voice languages | 3.2 GiB | Verified in game |

All three steps were applied to one install and the game was played through without problems. The texture step there was at a stronger level (2.92 GiB of textures), and `exec\` went from about 65 GB to 24 GB. The voice step keeps English.

## God of War Ragnarök

| Step | Saved | Status |
|---|---|---|
| Textures | 89.0 GiB | Verified in game |
| Voice languages | 16.7 GiB | Verified in game |

If the screen stays black after these steps, quit the game completely, end any `GoWR.exe` process that is still running (for example in Task Manager), and start the game again; it then shows normally. This appears to be a problem of the game itself rather than of the changed files. The voice step keeps English.

## Indiana Jones and the Great Circle

| Step | Saved | Status |
|---|---|---|
| Textures | 30.6 GiB with one level, 38.5 GiB with two (23 `.streamdb` files 50.69 → 20.12 or 12.17 GiB) | Verified in game (one and two levels) |
| Voice languages | 5.9 GiB (8 languages besides English: voice 2.33 GiB, lip sync 3.56 GiB) | Verified in game |
| Replaced patch data | 0.68 GiB (10,374 entries in 25 `.resources` files) | Verified in game |

The game runs on id Tech; its executable is `TheGreatCircle.exe` and its data is in `base`. The mip levels of the streamed textures are stored as separate chunks in the `base\*.streamdb` files; the texture headers in the `.resources` files only list each level with the id of its chunk.

- **Textures** removes the chunks of the top one or two mip levels of 33,664 streamed textures; the app lets you choose. One level (the default) takes most of them 2048 → 1024 and 1024 → 512; two levels take them 2048 → 512 and 1024 → 256 and look noticeably softer. None goes below 256 pixels, and textures of 256 pixels or less are left as they are. The chunks are removed from the `.streamdb` files and leaves the `.resources` files as they are. The game already handles missing top levels this way: the high-quality texture pack is an optional download whose `*_hq.streamdb` files hold the top levels of many textures, and without it the game uses the next level that is present. UI textures (`textures/guis`, `generated/swf`), cube maps and textures with only one streamed level are left as they are (every texture keeps at least one streamed level) (see [mipdrop.md](mipdrop.md#indiana-jones-and-the-great-circle)). Nothing is encoded again. The step needs free space for all the new `.streamdb` files at once, about 20 GiB.
- **Voice languages** keeps English and the languages you tick and removes the dialogue packs of the others, one folder per language in `base\sound\externalsources\pc`, and empties their lip-sync animations in the `.resources` files of the levels (see [lang.md](lang.md#indiana-jones-and-the-great-circle)). The game's own package list marks the voice folders by language, as it does for the optional language downloads.
- **Replaced patch data** empties the entries of a level's `.resources` file that one of its `_patchN` files holds again under the same type, name and variation; the game uses the copy in the newest patch file. The entries stay in the file with no data and the rest of the data moves up; the two header hashes the game checks are computed again (see [prune.md](prune.md#indiana-jones-and-the-great-circle-replaced-resources)). Run it after **Voice languages**.

The sound is Wwise (`.pack`, `.bnk`) and the movies are Bink 2, so they are not encoded again.

## NieR:Automata

| Step | Saved | Status |
|---|---|---|
| Textures | 7.55 GiB (`.cpk` files 20.0 → 12.5 GiB) | Verified in game |
| Voice languages | about 0.35 GiB per language removed (0.71 GiB for both) | Verified in game (keeping Japanese) |
| Compress .cpk files | 5.06 GiB after Textures (11.68 → 6.62 GiB) | Verified in game |

The game keeps its models and world in 24 CRI `.cpk` archives. The texture step removes the top mip level of 14,138 model and world textures and leaves the textures of the UI, fonts and map icons as they are; no texture goes below 256 pixels (see [mipdrop.md](mipdrop.md#nierautomata)). The voice step keeps the voice languages you tick, English by default; set the game's voice language to one you keep. With nothing ticked, it removes both and the game has no voice-over. The last step compresses the `.dtt` files with the models and textures, which the game stores uncompressed, with the CRILAYLA compression it already uses for its `.dat` files (see [repack.md](repack.md#nierautomata)); run it after Textures. The cutscene videos (5.3 GiB) and the sound are not encoded again. With all three steps the `.cpk` files went from 20.0 GiB to 6.8 GiB and the whole install to 13.4 GiB.

## Resident Evil 6

| Step | Saved | Status |
|---|---|---|
| Textures | 4.29 GiB (2,043 `.arc` files 9.23 → 4.94 GiB) | Not checked in game yet |
| Voice languages | 3.07 GiB (French, German, Italian and Spanish) | Not checked in game yet |

The game runs on MT Framework; its executable is `BH6.exe`. Its textures are inside the `.arc` archives of `nativePC\arc\DX9` and `nativePC_dlc\arc\DX9`.

- **Textures** removes the top mip level of the character, stage, cutscene, figure and effect textures and compresses them again with zlib, as the game does; UI textures are left as they are (see [mipdrop.md](mipdrop.md#resident-evil-6)).
- **Voice languages** keeps English and the languages you tick and removes the voices of the others: cutscenes, radio calls, scripted scenes and character voices (see [lang.md](lang.md#resident-evil-6)).

The sound is Ogg Vorbis and ADPCM and the movies are WMV, so they are not encoded again. The resources are already compressed with zlib, and compressing them again at the strongest zlib level saves less than 1 %, so there is no recompression step.

## Resident Evil 7 biohazard

| Step | Saved | Status |
|---|---|---|
| Textures | about 41.7 GiB | Verified in game |
| Voice languages | about 1.8 GiB | Verified in game |
| Duplicate DLC data | about 6.0 GiB after Textures (26.3 GiB on its own) | Verified in game |

All three steps were applied to one install and the game ran normally. The `.pak` files went from 63.79 GiB to 14.81 GiB, and the whole game folder from about 65 GB to 16 GB. The DLC packs store byte-identical copies of many resources of `re_chunk_000.pak`; the last step removes those copies from the DLC packs and keeps the ones in `re_chunk_000.pak` (see [prune.md](prune.md#dlc-copies---dlc)). The voice step keeps English.

## Resident Evil Village

| Step | Saved | Status |
|---|---|---|
| Textures | 17.9 GiB | Verified in game |
| Voice languages | 3.3 GiB | Verified in game |
| Replaced patch data | 1.6 GiB | Verified in game |

The texture step took the whole game folder from about 38 GB to 20 GB. The voice step keeps English and empties the voice packs and banks of the other eight languages inside the `.pak` files (see [lang.md](lang.md#resident-evil-village)). The last step removes the old copies of resources that a later patch pak replaces.

## SILENT HILL 2 Remake

| Step | Saved | Status |
|---|---|---|
| Textures | 22.0 GiB (`SHProto-Windows.ucas` 28.59 → 6.58 GiB) | Verified in game |

Its executable is `SHProto.exe`. The step was applied with the desktop app and the game runs normally; the whole game folder went from about 37 GB to 13 GB. Textures used by the UI are left as they are. The voice-over is small (about 134 MB English, 130 MB Japanese), so there is no voice step for this game.

## SILENT HILL f

| Step | Saved | Status |
|---|---|---|
| Textures | 21.9 GiB | Verified in game |

The voice-over is small (about 66 MB English, 90 MB Japanese), so there is no voice step for this game.

## Stellar Blade

| Step | Saved | Status |
|---|---|---|
| Textures | 23.3 GiB | Verified in game |
| Voice languages | about 0.3 GiB per language removed (2.4 GiB keeping English) | Verified in game |
| Compress .pak files | 0.5 GiB | Verified in game |

All three steps were applied to one install (voice step keeping only Korean) and the game runs normally; the whole game folder went from about 65 GB to 36 GB.

The texture step removes one mip level and lowers the game's texture quality settings by the same amount, so Low, Medium and High texture settings look as before and Very High loses one level (see [mipdrop.md](mipdrop.md#stellar-blade)). Without that settings change, removing levels made every setting look blurrier. The Korean voice-over is the game's original audio and is always kept. On the voice step, tick the other languages you want to keep; English is ticked by default. The last step compresses the shader archive, the only large file outside the `.ucas` containers.

## SUCCUBUS

| Step | Saved | Status |
|---|---|---|
| Duplicate data | 62.6 GiB | Verified in game |
| Textures | 7.0 GiB of texture data | Verified in game |
| Lightmaps | 18.1 GiB of texture data | Verified in game |
| Compress .pak files | 17.8 GiB | Verified in game |

The 19 `.pak` files (121.7 GiB) are stored without compression, and about half of their contents are byte-identical copies of packages that other `.pak` files also hold. The first step keeps one copy of each, in the pak with the lowest chunk number, so the base game's assets stay in the base game paks (see [prune.md](prune.md#succubus-copies-in-several-paks)). The saved sizes of the texture and lightmap steps count each package once and are measured before compression. The game has no voice languages to remove. Run the steps in the order shown.

All four steps were applied to one install in this order and the game runs normally: the 19 paks went from 121.7 GiB to 59.1 GiB (Duplicate data), 33.8 GiB (Textures and Lightmaps) and 16.0 GiB (Compress .pak files), and the whole game folder from about 124 GB to 19.5 GB.
