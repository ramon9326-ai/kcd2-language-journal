# Language Journal ImGui overlay probe

This is a source-only feasibility probe for the custom UI exposed by KCD2ModLoader. It is not included in a KCD2 PAK and has not been installed or run in the game.

## What it probes

- `rom.gui.add_always_draw_imgui` draws a mod-owned window independently of the loader's own GUI open state.
- `System.AddCCommand` adds `lj_overlay_probe_toggle`; run that command from the in-game console to show or hide the test window.
- The window contains RU, CS and EN sample strings, a separator and a Close button so a future live test can check rendering, Cyrillic/diacritics and mouse interaction.

The official KCD2ModLoader repository documents `rom.gui.add_always_draw_imgui`, `rom.gui.add_imgui` and `rom.gui.toggle`; its TestMod demonstrates a custom ImGui window. Those APIs provide a separate overlay window. They do not establish that a button can be inserted into the native pause-menu APSE row after Codex.

## Installation status

The probe is not copied to the game. KCD2ModLoader's README instructs users to place its `d3d12.dll` beside `KingdomCome.exe`; this installation currently has `dinput8.dll` and `KCD2_SoundFramework.asi` in `Bin/Win64MasterMasterSteamPGO`. Coexistence and game-build compatibility have not been tested, so no loader files were added or replaced.

References: [KCD2ModLoader README](https://github.com/xiaoxiao921/KCD2ModLoader), [ImGui API](https://github.com/xiaoxiao921/KCD2ModLoader/blob/master/docs/lua/tables/ImGui.md), [`rom.gui` API](https://github.com/xiaoxiao921/KCD2ModLoader/blob/master/docs/lua/tables/rom.gui.md), [official TestMod](https://github.com/xiaoxiao921/KCD2ModLoader/blob/master/examples/plugins/KCD2ModLoader-TestMod/main.lua).
