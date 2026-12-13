#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
WINE_WORK="$SCRIPT_DIR/build_wine"
export WINEPREFIX="$WINE_WORK/prefix"
export WINEARCH=win64
export WINEDEBUG=-all
export WINEPATH='C:\Windows\System32;C:\Windows'

WIN_PY_DIR="$WINE_WORK/winpython/cpython-3.12.16-windows-x86_64-none"
WIN_PY="$WIN_PY_DIR/python.exe"

mkdir -p "$WINE_WORK"

if [ ! -f "$WIN_PY" ]; then
  echo "[1/5] Installing Windows CPython 3.12 via uv ..."
  UV_PYTHON_INSTALL_DIR="$WINE_WORK/winpython" uv python install cpython-3.12-windows-x86_64-none
fi

if [ ! -d "$WINEPREFIX/drive_c" ]; then
  wineboot --init || true
  wineserver -w || true
fi
wine reg add 'HKCU\Environment' /v PATH /t REG_EXPAND_SZ /d 'C:\Windows\System32;C:\Windows' /f >/dev/null 2>&1 || true

echo "[2/5] Installing Windows Python build dependencies via uv ..."
if ! wine "$WIN_PY" -m PyInstaller --version >/dev/null 2>&1; then
  uv pip install \
    --python-platform x86_64-pc-windows-msvc \
    --python-version 3.12 \
    --target "$WIN_PY_DIR/Lib/site-packages" \
    PySide6 soundfile "numpy==2.1.3" pillow pyinstaller
fi

echo "[3/5] Staging tools and game components ..."
STAGE_TOOLS="$WINE_WORK/stage_tools"
STAGE_COMP="$WINE_WORK/stage_game_components"
DIST_DIR="$SCRIPT_DIR/dist_win"
PYI_WORK="$WINE_WORK/pyi_work"

rm -rf "$STAGE_TOOLS" "$STAGE_COMP" "$PYI_WORK" "$DIST_DIR"
mkdir -p "$STAGE_TOOLS" "$STAGE_COMP" "$PYI_WORK" "$DIST_DIR"

cp "$PROJECT_ROOT"/tools/*.py "$STAGE_TOOLS/"
for comp in \
  "$PROJECT_ROOT/native_sfw_flush/lj_sfw_flush.asi" \
  "$PROJECT_ROOT/tools/native_bridge/KCD2_JournalBridge.asi" \
  "$PROJECT_ROOT/experiments/08-core-dialogue-slice/mod.manifest"
do
  if [ -f "$comp" ]; then
    cp "$comp" "$STAGE_COMP/"
  fi
done
if [ -f "$PROJECT_ROOT/experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak" ]; then
  cp "$PROJECT_ROOT/experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak" "$STAGE_COMP/lj_uiprobe.pak"
fi

echo "[4/5] Building Windows onedir EXE via Wine PyInstaller ..."
W_SCRIPT="$(winepath -w "$SCRIPT_DIR")"
W_ROOT="$(winepath -w "$PROJECT_ROOT")"
W_DIST="$(winepath -w "$DIST_DIR")"
W_WORK="$(winepath -w "$PYI_WORK")"
W_TOOLS="$(winepath -w "$STAGE_TOOLS")"
W_COMP="$(winepath -w "$STAGE_COMP")"
W_ASSETS="$(winepath -w "$SCRIPT_DIR/assets")"
W_LOCALES="$(winepath -w "$PROJECT_ROOT/locales")"
W_ICON="$(winepath -w "$SCRIPT_DIR/assets/kcd2_journal.ico")"
W_APP="$(winepath -w "$SCRIPT_DIR/app.py")"

W_PY="$(winepath -w "$WIN_PY")"
BAT_FILE="$WINE_WORK/run_pyi.bat"
cat > "$BAT_FILE" <<EOF
@echo off
set "PATH=C:\Windows\System32;C:\Windows"
"$W_PY" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --windowed ^
  --onedir ^
  --name KCD2LanguageJournalDesktop ^
  --icon "$W_ICON" ^
  --distpath "$W_DIST" ^
  --workpath "$W_WORK" ^
  --specpath "$W_WORK" ^
  --paths "$W_SCRIPT" ^
  --paths "$W_ROOT\\tools" ^
  --add-data "$W_TOOLS;tools" ^
  --add-data "$W_COMP;game_components" ^
  --add-data "$W_ASSETS;desktop/assets" ^
  --add-data "$W_LOCALES;locales" ^
  --exclude-module PySide6.QtWebEngineCore ^
  --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.QtWebEngineQuick ^
  --exclude-module PySide6.QtPdf ^
  --exclude-module PySide6.QtPdfWidgets ^
  --exclude-module PySide6.Qt3DCore ^
  --exclude-module PySide6.Qt3DRender ^
  --exclude-module PySide6.QtQuick ^
  --exclude-module PySide6.QtQml ^
  --hidden-import audio_worker ^
  --hidden-import audio_probe ^
  --hidden-import i18n ^
  --hidden-import installer_gui ^
  --hidden-import overlay_controller ^
  --hidden-import log_bridge ^
  --hidden-import journal_store ^
  --hidden-import journal_supervisor ^
  --hidden-import conversation_grouping ^
  --hidden-import voice_packs ^
  --hidden-import profile_db ^
  --hidden-import steam_launch ^
  --hidden-import install_diagnostics ^
  --hidden-import export_diagnostics ^
  --hidden-import game_library ^
  --hidden-import soundfile ^
  --hidden-import numpy ^
  "$W_APP"
EOF
W_BAT="$(winepath -w "$BAT_FILE")"
wine cmd /c "$W_BAT"

echo "[5/5] Verifying custom libsndfile_x64.dll, Qt plugins, and copying Windows installer scripts ..."
PYSIDE_PLUGINS_SRC="$WIN_PY_DIR/Lib/site-packages/PySide6/plugins"
PYSIDE_PLUGINS_DST="$DIST_DIR/KCD2LanguageJournalDesktop/_internal/PySide6/plugins"
mkdir -p "$PYSIDE_PLUGINS_DST/platforms" "$PYSIDE_PLUGINS_DST/styles"
for qplug in qwindows.dll qoffscreen.dll qminimal.dll; do
  if [ -f "$PYSIDE_PLUGINS_SRC/platforms/$qplug" ]; then
    cp -f "$PYSIDE_PLUGINS_SRC/platforms/$qplug" "$PYSIDE_PLUGINS_DST/platforms/"
  fi
done
if [ -f "$PYSIDE_PLUGINS_SRC/styles/qmodernwindowsstyle.dll" ]; then
  cp -f "$PYSIDE_PLUGINS_SRC/styles/qmodernwindowsstyle.dll" "$PYSIDE_PLUGINS_DST/styles/"
fi

CUSTOM_SNDFILE="$PROJECT_ROOT/third_party/libsndfile/bin/libsndfile_x64.dll"
TARGET_SNDFILE="$DIST_DIR/KCD2LanguageJournalDesktop/_internal/_soundfile_data/libsndfile_x64.dll"
if [ -f "$CUSTOM_SNDFILE" ] && [ -f "$TARGET_SNDFILE" ]; then
  cp -f "$CUSTOM_SNDFILE" "$TARGET_SNDFILE"
  echo "Replaced bundled libsndfile_x64.dll with custom LGPL build."
fi

cp -a "$SCRIPT_DIR/installer/." "$DIST_DIR/KCD2LanguageJournalDesktop/"
echo "[DONE] Built Windows EXE bundle in: $DIST_DIR/KCD2LanguageJournalDesktop"
