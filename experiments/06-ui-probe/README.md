# Native UI call probe

This experiment checks whether the Lua mod can call existing KCD2 UI elements. It does not add a new tab or change any game UI assets.

## Build

From the project directory, run:

```powershell
python -X utf8 experiments\06-ui-probe\build.py
```

The script builds and reopens the PAK in the workspace. It does not copy anything into the game directory.

## In-game check

After installing this temporary mod and loading into the world, run this once in the game console:

```text
lj_ui_probe
```

Confirmed on 21 November 2026: the user saw the HUD message and `kcd.log` recorded `COMMAND_RECEIVED` and `UI_CALL_SENT`.

The first modal attempt called `ApseModalDialog.OpenInfoDialog` without showing the UI element; the user saw no window. The game log confirmed the command and GFX file-open attempt, but `CALL_SENT` only meant that Lua did not throw an error.

The user confirmed the modal is visible and closes by mouse click. The listener for `OnInfoDialogConfirmClicked` ran and called `CloseInfoDialog`/`HideElement`. The user clarified that Enter does not close it; Enter moves focus to the inventory. The hint string `ui_invhint_confirm` is displayed literally, and the glyph shown as `Ч` can trigger the horse control.

The user manually bound `Home` to `lj_dialog_probe` in the console, closed the console, and confirmed that Home opened the test window. The current build automatically binds Home to `lj_journal_toggle`, which toggles the window. The user then verified in game that one press opens the modal and the next closes it. `kcd.log` records the binding attempt and repeated `TOGGLE_COMMAND_RECEIVED` → `DIALOG_SHOW_ELEMENT RETURNED: true` → `DIALOG_HIDE_ELEMENT_RETURNED: true` cycles. Installed PAK SHA-256: `1113F4650943443E03846B9EA2FE58DB5AD8A629290D75CF0CC5D99D78B54A11`.

After installation and restart, use:

```text
lj_dialog_probe
```

The test offers an APSE confirm action. `lj_dialog_close` remains available as a manual fallback; `lj_ui_probe` remains available to repeat the HUD check.

The HUD result validates access to an existing built-in UI element. The modal test validates Home open/close behavior for a stock modal only; it does not implement the journal or add a custom tab after Codex. That still needs a separate UI implementation route.

## Rollback

After closing the game, remove only `Mods/lj_uiprobe` if this experiment has been installed. No original game PAK is modified.
