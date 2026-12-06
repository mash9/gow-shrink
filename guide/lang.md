# lang: remove unused voice languages

`lang` lists the installed voice languages and removes all but the ones you keep. It works on Atomic Heart, God of War (2018), God of War Ragnarök, Indiana Jones and the Great Circle, NieR:Automata, Resident Evil 6, Resident Evil 7 biohazard, Resident Evil Village and Stellar Blade, and on the voice tracks of the cutscene movies of Batman: Arkham City.

Back to the [README](../README.md).

## Where the voices are

Per-language audio lives in these places (relative to `exec\` for the God of War games):

| Game | Voice audio | Voice languages | Saved by keeping one |
|---|---|---|---|
| Atomic Heart | Wwise files and lip-sync animations inside the `.pak` files (see below) | 10, 1.49-1.77 GiB each | about 15.1 GiB (English) |
| God of War (2018) | `sound\pc_le\<language>\`, `wad\pc_le\soundbanks\<language>\` | 12, 0.26-0.33 GiB each | about 3.2 GiB |
| God of War Ragnarök | `sound\pc_le\<language>.0.audiopack` + `.audiopack.toc`, `wad\pc_le\soundbanks\<language>\` | 13 (adds `arabic`), 1.28-1.47 GiB each | about 16.7 GiB |
| Indiana Jones and the Great Circle | `base\sound\externalsources\pc\<code>\` and the lip-sync data in the `.resources` files (see below) | 9, 0.65-0.75 GiB each | about 5.9 GiB (English) |
| NieR:Automata | `data\sound\<language>\`, `data\sound\stream\<language>\` | 2 (`English(US)`, `Japanese`), 0.35-0.36 GiB each | about 0.35 GiB |
| Resident Evil 6 | `nativePC\sound\ev\se\<code>\`, `sound\se\demo\source\<code>\`, `sound\se\radio\source\<code>\` and the `*_<code>.spc` files in `sound\se` (see below) | 5, 0.75-0.77 GiB each | about 3.07 GiB |
| Resident Evil 7 biohazard | Wwise packs and banks inside the `.pak` files (see below) | 6, 0.35-0.39 GiB each | about 1.8 GiB |
| Resident Evil Village | Wwise packs and banks inside the `.pak` files (see below) | 9, 0.40-0.42 GiB each | about 3.3 GiB |
| Stellar Blade | Localized packages inside the `.utoc`/`.ucas` containers (see below) | 9 besides Korean, 0.30-0.41 GiB each | about 2.4 GiB (English and Korean) |

The locations and the voice id -> language name mapping for each game are in `tool/games.json`. Other `.audiopack` files (`root`, `valhalla`, and the per-area ones such as `010_midgard1a`) are never touched.

## Text and voice languages

Text languages without their own voice use another voice language, as mapped in `exec\languages\LANGS_*.txt`. For example, Korean, Dutch, Turkish, Czech, Hungarian, Croatian and Chinese text all use `english(us)`. The text language codes differ between the games (for example Latin American Spanish is `es-LA` in God of War and `mx` in Ragnarök); run `lang` without `--keep` to see them.

## Commands

List installed voice languages and the text -> voice mapping:

```bat
python -m tool lang "<GameDir>"
```

Keep only the English voice:

```bat
python -m tool lang "<GameDir>" --keep english
```

Same result, chosen by text language code (Korean text uses the English voice):

```bat
python -m tool lang "<GameDir>" --keep-for ko
```

Keep several and move the others to a backup folder:

```bat
python -m tool lang "<GameDir>" --keep english --keep japanese --backup "<BackupDir>\lang"
```

## Atomic Heart

Keeping only the English voice (`--keep english`) has been verified in game, together with `mipdrop --drop 1` and `repack`.

The voice-over is stored inside the `.pak` files (`pakchunk0`, `pakchunk12`, `pakchunk13`) in `AtomicHeart/Content/WwiseAudio/Windows/<language>/`: `.wem` media, `.bnk` banks and their `.json`/`.xml` info files. The languages are `Chinese(CN)`, `English(US)`, `French(FR)`, `German(DE)`, `Italian(IT)`, `Japanese(JP)`, `Polish(PL)`, `Portuguese(BR)`, `Ru` (Russian) and `Spanish(ES)`. `Radio/` holds radio music, not a language, and is never touched.

```bat
python -m tool lang "<GameDir>" --game ah
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game ah
```

- Four languages also have face animations for lip-sync in `AtomicHeart/Content/L10N/<culture>/` (`pakchunk1`): `en-US` (0.94 GiB), `ru-RU` (0.20 GiB), `pt-BR` (0.13 GiB) and `de-DE` (0.13 GiB). When a voice language is removed, its lip-sync folder is removed too, and the game then uses the default animation stored outside `L10N`. `L10N/ja-JP` holds regional textures and materials, not lip-sync, and is never touched.
- The `de-DE` animations are byte-identical copies of the `en-US` ones.
- Removed files are taken out of the pak index, and folders that become empty are removed from it too; the rest of each pak is copied as is, with the compression it already has. With `--backup`, the original paks are moved to the backup folder and `restore` puts them back.
- `lang` always starts from the pak in the game folder, so it keeps what `mipdrop` and `repack` have changed, and running it again removes nothing more. To bring a removed language back, use `restore`.
- `--keep russian` selects `Ru`. `--keep-for` is not available.
- It has not been checked whether the game picks the `L10N` folder by text language or by voice language. Keep the game's voice language set to one you keep.

## NieR:Automata

```bat
python -m tool lang "<GameDir>" --game nier
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game nier
python -m tool lang "<GameDir>" --keep none --backup "<BackupDir>\lang" --game nier
```

- The voice banks (`data\sound\<language>\*.bnk`) and the streamed voice files (`data\sound\stream\<language>\*.wsp`) of the languages you do not keep are removed. `--keep` takes `english` or `japanese`; `--keep none` removes both (about 0.71 GiB) and the game has no voice-over afterwards. `--keep-for` is not available.
- Set the game's voice language to the one you keep before you remove the other. Verified in game keeping Japanese.
- In the desktop app, tick the languages to keep; with nothing ticked both are removed.

## Resident Evil 6

The voices of the cutscenes (`sound\ev\se\<code>`), the radio calls (`sound\se\radio\source\<code>`), the scripted scenes (`sound\se\demo\source\<code>`) and the characters and enemies (`*_v_<code>.spc` and similar files in `sound\se`) come in English, French, German, Italian and Spanish (`eng`, `fre`, `ger`, `ita`, `spa`). `lang` takes the language names:

```bat
python -m tool lang "<GameDir>" --game re6
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game re6
```

- `--keep english` removes 4 × 40 folders and files, 3.07 GiB. The desktop app always keeps English.
- Keep the voice language the game is set to. The text languages (11, about 0.37 GB together) are left as they are.

## Resident Evil 7 biohazard

Keeping only the English voice (`--keep english`) has been verified in game, together with `mipdrop` and `prune --dlc`.

It works the same way as in Resident Evil Village (below). There are 6 voice languages (`english(us)`, `japanese`, `french(france)`, `german`, `italian`, `spanish(spain)`), each with 220 packs and 173 banks in `re_chunk_000.pak` and the DLC packs.

```bat
python -m tool lang "<GameDir>" --game re7
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game re7
```

The same backup and order rules apply: a separate backup folder per step, `mipdrop` first, `prune` last.

## Resident Evil Village

Keeping only the English voice (`--keep english`) has been verified in game.

The voice-over is stored inside the `.pak` files (`re_chunk_000.pak` and the DLC packs) as Wwise stream packs (`AKPK`, 120 per language) and sound banks (`BKHD`, 87 per language). There are no per-language folders, so `lang` rewrites the paks instead of moving files:

```bat
python -m tool lang "<GameDir>" --game re8
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game re8
```

- The language of each pack comes from its language map and the language ids of its files, and the language of each bank from the language id in its header (the FNV-1 hash of the language name). Sound effects and music (`sfx`) are never touched, and banks with an unknown language id are left as they are.
- Removed packs and banks are not deleted from the pak. Each is replaced by an empty one of a few dozen bytes (a pack with its language map and no files, a bank with only its header), so the game still finds a valid file if it looks for one.
- `--keep-for` is not available, because the game has no text -> voice language table in its files.
- Only the paks that contain voice data are rewritten, and the rest of each pak is copied byte for byte. With `--backup`, the original paks are moved to the backup folder and `restore` puts them back.
- `mipdrop` and `lang` change the same paks. Use a separate backup folder for each step (for example `<BackupDir>\mipdrop` and `<BackupDir>\lang`), run `mipdrop` first, and restore in reverse order (`lang` first). `prune` ([guide/prune.md](prune.md)) rewrites the same paks too; run it after both and restore it first. Running `mipdrop` again with its backup rebuilds the paks from the originals and brings the voices back; run `lang` again afterwards.

## Stellar Blade

Keeping only the Korean voice (`--keep korean`) has been verified in game, together with `mipdrop --drop 1` and `repack`.

The voices are Unreal Engine `SoundWave` packages inside the IoStore containers. The Korean voice-over is the original audio at the normal package paths and is always kept. The other languages are localized copies in `SB/Content/L10N/<culture>/` (voice lines and lip-sync face animations), mostly in `pakchunk0` with a few in the DLC containers `pakchunk2` and `pakchunk3`:

| Voice language | Cultures | Size |
|---|---|---|
| `english` | `en`, `en-GB` (`en-GB` holds only lip-sync) | 0.41 GiB |
| `german` | `de` | 0.32 GiB |
| `chinese(simplified)` | `zh-Hans` | 0.31 GiB |
| `japanese`, `french`, `italian`, `spanish(spain)`, `spanish(mexico)`, `portuguese(brazil)` | `ja`, `fr`, `it`, `es`, `es-MX`, `pt-BR` | 0.30 GiB each |

```bat
python -m tool lang "<GameDir>" --game sb
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game sb
python -m tool lang "<GameDir>" --keep english --keep japanese --game sb
python -m tool lang "<GameDir>" --keep korean --game sb
```

- `--keep` takes the names above or culture codes (`en`, `ja`, `zh-Hans`, ...) and can be repeated. `--keep korean` removes every localized language. `--keep-for` is not available.
- In the desktop app, tick the languages to keep on the voice step. Korean is always kept and shows as a ticked box that cannot be unticked; with nothing else ticked only Korean is kept.
- The removed packages are taken out of the `.utoc`, the `.ucas` and the container header (package list and the culture map that points the game at localized packages); the rest of each container is copied as is. No other package imports them.
- `lang` always starts from the containers in the game folder, so it keeps what `mipdrop` has changed. To bring a removed language back, use `restore`.
- If the game is set to a removed voice language, it falls back to the Korean voice. Keep the game's voice language set to one you keep.

## Baldur's Gate 3

The voice-over is English only (`Data\Localization\Voice.pak`, 14 GiB), so `lang` removes text languages here: each language other than English has its own folder in `Data\Localization` with its `.pak` files (and, for Chinese, Japanese and Korean, a second pak with fonts). English is in `Localization\English.pak` and is always kept.

```bat
python -m tool lang "<GameDir>" --game bg3
python -m tool lang "<GameDir>" --keep english --keep korean --backup "<BackupDir>\lang" --game bg3
```

| Language | Size |
|---|---|
| Chinese (Traditional) | 31.4 MiB |
| Chinese (Simplified) | 23.4 MiB |
| Japanese | 20.2 MiB |
| Korean | 19.5 MiB |
| the 10 others | 13 to 16 MiB each |

- The language names are the folder names in lower case: `brazilianportuguese`, `chinese`, `chinesetraditional`, `french`, `german`, `italian`, `japanese`, `korean`, `latinspanish`, `polish`, `russian`, `spanish`, `turkish`, `ukrainian`. Removing all of them frees 0.22 GiB.
- Set the game's language to one you keep. Not checked in game yet.
- With `--backup`, the folders are moved there and `restore` puts them back.

## Batman: Arkham City

The game's own voice-over is English only (`BmGame\CookedPCConsole\English(US)`), but each cutscene movie (CRI `.usm` in `BmGame\Movies` and `BmGame\MoviesStereo`) carries six audio tracks: music and effects, English, French, Italian, German and Spanish. `lang` removes the voice tracks of the languages you do not keep; the music and effects track is always kept.

```bat
python -m tool lang "<GameDir>" --game bac
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game bac
```

| Language | Size in the movies |
|---|---|
| English | 0.41 GiB |
| French, Italian, German, Spanish | 0.07 GiB each |

- `--keep english` removes 0.29 GiB from 33 movies. Verified in game. The desktop app always keeps English.
- Nothing is encoded again: the data chunks of the removed tracks are taken out of the file, and the seek table of the video and the file size in the stream table get the new values. The removed tracks stay listed in the stream table, with no data.
- With `--backup`, a later run starts from the backed-up movies, so you can keep more languages again.

## Indiana Jones and the Great Circle

The dialogue comes in 9 voice languages, one folder each in `base\sound\externalsources\pc` (`en_us`, `fr_fr`, `it_it`, `de_de`, `es_es`, `pl_pl`, `ja_jp`, `es_mx`, `pt_br`). The `shared` folder (efforts and other sounds without words) and the sound banks in `base\sound\soundbanks` are never touched. `lang` takes the language names:

```bat
python -m tool lang "<GameDir>" --game indy
python -m tool lang "<GameDir>" --keep english --backup "<BackupDir>\lang" --game indy
```

- `--keep english` removes 8 folders (2.33 GiB) and the lip-sync data of those 8 languages (3.56 GiB). Verified in game. The desktop app always keeps English. Spanish has two voices, `spanish(spain)` and `spanish(mexico)`.
- The game's package list (`base\packagemapspec_pc.json`) tags these folders with their language, as it does for the optional language downloads; it is left as it is.
- Every voice line has one lip-sync animation per voice language in the `.resources` files of the levels: `rs_emb_sfile` entries named `...rts#<n>`, where `<n>` is `195` German, `197` English, `198` Spanish (Spain), `199` Spanish (Mexico), `19c` French, `1a0` Italian, `1a1` Japanese, `1a6` Polish and `1a7` Portuguese (Brazil), about 0.36 GiB per language. `lang` empties the entries of the removed languages: the entry stays in the file with no data, and the rest of the data moves up. The names stay as they were; the two header hashes the game checks (FarmHash64 over the header and over the tables) are computed again.
- Keep the voice language the game is set to; the lip sync of a removed language is gone. The text languages are left as they are.
- `lang` runs again on the backed-up `.resources` files when you run it with the same `--backup`, so keeping more languages later brings their lip sync back. With nothing left to remove from the voice folders it still checks the lip sync.

## Notes

- `--keep` accepts the folder name or any unambiguous start of it (`english` = `english(us)`; `spanish` is ambiguous). Prefer the short form: if `python` is a batch-file launcher (for example a pyenv-win shim), `cmd` breaks arguments that contain parentheses.
- `--dry-run` prints what would be removed without changing anything.
- After removing a language, do not switch the game to a text or voice language that needs it.
