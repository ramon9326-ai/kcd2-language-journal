# Core dialogue journal vertical slice

This experiment builds an in-game dialogue view based on a real captured line (`sequence_in_log=1`, `text_key=cert_suchy_cert_jsem_nast_JrzF`). Version 0.4 proved the selected translation and both original voices from the main menu without loading a save. Text and voice selection were still coupled. Version 0.6 starts with Russian text and separates the controls: **TEXT** cycles RU → CS → EN → RU without playback; **VOICE** plays the selected Czech/English original and toggles only the next voice. There is intentionally no Russian audio. `Home` opens/closes the view.

The probe reads no extracted audio and does not package voice files. It emits only the same fixed `PLAY_CZECH` / `PLAY_ENGLISH` markers used by the already-confirmed diagnostic bridge. The bridge resolves sequence 1 from `logs/capture_first_enriched.jsonl` and plays the corresponding original OGG from the installed game language PAK. The `FLUSH` marker follows the playback request because this was required to make the game log deliver the command immediately.

## Scope

This is a one-line vertical slice. It demonstrates translated text, voice selection and click-to-play through the game's built-in modal. It does not yet discover new conversations, identify NPCs, preserve conversation boundaries, navigate all lines, or provide an embedded seek bar. The audio bridge remains a separate experimental process. No KCD2ModLoader component is needed for this built-in modal experiment.

## Build

```powershell
python -X utf8 experiments\08-core-dialogue-slice\build.py
```

The generated version 0.2 PAK is retained in this experiment folder and as the tested current installation.

Build the two-button version 0.3 with:

```powershell
python -X utf8 experiments\08-core-dialogue-slice\build_v03.py
```

Build the single-line text-selection version 0.4 with:

```powershell
python -X utf8 experiments\08-core-dialogue-slice\build_v04.py
```

## Installation status

On 21 November 2026, version 0.2 was installed into `D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe`. Its installed PAK SHA-256 is `b886ad98691da9e93359b4c047a6b7e1aabdfa10e3467375a6f13fe25bc5de82`. The user loaded it in KCD2, clicked the in-game button repeatedly and confirmed hearing both Czech and English originals. The live bridge log matched each request to the correct language archive and key. The previous PAK and manifest are preserved in `backups/pre_core_slice/`.

On 22 November 2026, version 0.3 was installed while KCD2 was closed. PAK SHA-256 in the project and game: `8f7e12ca9f7024638de8278ce3257f045fed345790cf6c17fc9629c1105e7473`. Manifest SHA-256 in the project and game: `c058a76d6523d15078be3ae94e5874edeadbcb83a52bad1d051a963d7e9e10bc`. The user confirmed both audio buttons played the intended Czech and English originals. UI limitation observed in the screenshot: only the final `KEY` line appeared, and the left hint was absent. Version 0.4 was then installed while KCD2 was closed; PAK SHA-256 in the project and game: `84b79c2547470cd48e6259b2dc34423c542738e9ce916d3f5f50bbfc117e9fd5`. Manifest SHA-256 in the project and game: `61a001692b4d540259813517f9be9b91fcfd8c116d8537e4a48c8913af5cbab5`. User tested it from the main menu without loading a save and confirmed the selected translation was fully visible and both matching voices played. Text-language and voice-language selection were coupled, and the button hints looked wrong. Version 0.5 was built but superseded before installation. Version 0.6 was installed while KCD2 was closed; PAK SHA-256 in the project and game: `8f6a69d6f745d0c7435852f8d18c4d9072d1b8207327762401892bedc3e5df73`. Manifest SHA-256 in the project and game: `e9177204a438c615cedaf663cc67c83e9a40580fb81cb33f1eba6864d4433f57`. In the live main-menu test, the user reported that cycling RU/CS/EN replaces the phrase and is not the desired layout. After BRIDGE_READY, the helper logged 23 playback requests resolved to the matching Czech or English original archive; the user then reported audible playback. Version 0.6 therefore confirms the audio path but not the requested UI.

Version 0.7 was installed in `Mods/lj_uiprobe` with KCD2 closed (`SHA-256: d3656849339085e2c131c8910cc11195d86587810db5ac962a532f38033a3b0c`). Live verification by the owner confirmed that the 2-button `ApseModalDialog.OpenQuestionDialog` clipped strings and was unacceptable for a multi-lane journal. Version 0.7 is backed up in `backups/pre_v10_p1/`.

On 22 November 2026, **Version 1.0-p1 (Phase P1 Native Scaleform Journal Screen)** was built via `build_p1_journal.py`, verified by `tests/test_p1_journal_ui.py` (Regression Tests 1–6 and 10), and installed into `Mods/lj_uiprobe` while KCD2 was closed:
- Built & installed PAK (`lj_uiprobe_p1_journal.pak` / `Mods/lj_uiprobe/Data/lj_uiprobe.pak`): `92,881` bytes, SHA-256 `d7b84989af60d7f0e8611ba2efb67e25d3a0ee19b350f9f346bd57be8d96be4f`
- Manifest (`mod_p1.manifest` / `Mods/lj_uiprobe/mod.manifest`): `462` bytes, SHA-256 `322b846b2961476d3c760ccdf56e1d64dbba0fe4511d4f050da7b1c8d79b8b2a`
- Replaces `ApseModalDialog` with a full-screen native `<UIElement name="LanguageJournal" layer="46" events_exclusive="1">` (`Libs/UI/LanguageJournal.gfx` + `Libs/UI/UIElements/LanguageJournal.xml`) displaying 3 simultaneous independent language cards (`Primary`, `Study Lane 1`, `Study Lane 2`), embedded `DefineFont3` vector glyphs for `RU/CS/EN/PL/FR/DE/JA`, independent audio controls (`CS`/`EN`), and multi-line scrolling. See `docs/reports/12_phase_p1_scaleform_journal_ui.md`.

## Live check

Start the local bridge only after KCD2 has loaded into the world:

```powershell
python -X utf8 experiments\05-game-bridge\log_bridge.py
```

For version 0.7, test from the main menu without loading a save. Start KCD2, wait for the main menu, then start the bridge and wait for `BRIDGE_READY`. `Home` should open the panel with RU text and separate Czech and English text/actions. Click the Czech action and the English action once each. Each must play the matching voice and leave the displayed texts unchanged. Do not load a save for this check.

## Rollback

Close KCD2 before replacing the installed PAK. To roll back from version 0.6 to the tested text/audio version, restore `lj_uiprobe_core_slice_v04.pak` and `mod_v04.manifest`; older packages are also preserved in the experiment folder and `backups/`. Do not remove the mod folder or any other mod.
