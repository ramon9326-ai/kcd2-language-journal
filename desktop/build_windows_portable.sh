#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
WINE_WORK="$SCRIPT_DIR/build_wine"
WIN_PY_DIR="$WINE_WORK/winpython/cpython-3.12.16-windows-x86_64-none"
ZIG_PY="$WINE_WORK/zig_venv/bin/python"

if [ ! -d "$WIN_PY_DIR" ]; then
  echo "Installing Windows CPython 3.12 via uv ..."
  UV_PYTHON_INSTALL_DIR="$WINE_WORK/winpython" uv python install cpython-3.12-windows-x86_64-none
fi

if [ ! -x "$ZIG_PY" ]; then
  echo "Installing ziglang into $WINE_WORK/zig_venv ..."
  uv venv "$WINE_WORK/zig_venv"
  uv pip install --python "$ZIG_PY" ziglang
fi

DIST_DIR="$SCRIPT_DIR/dist_win_portable"
APP_DIR="$DIST_DIR/KCD2LanguageJournalDesktop"
INTERNAL_DIR="$APP_DIR/_internal"

rm -rf "$DIST_DIR"
mkdir -p "$APP_DIR" "$INTERNAL_DIR"

echo "[1/5] Compiling open-source Windows launcher (KCD2LanguageJournalDesktop.exe) ..."
"$ZIG_PY" -m ziglang cc \
  -target x86_64-windows-gnu \
  -O2 \
  -municode \
  -Wl,--subsystem,windows \
  -Wall -Wextra \
  "$SCRIPT_DIR/launcher_win.c" \
  -lshell32 \
  -o "$APP_DIR/KCD2LanguageJournalDesktop.exe"
rm -f "$APP_DIR/KCD2LanguageJournalDesktop.pdb"

echo "[2/5] Copying CPython 3.12 runtime (no base_library.zip) ..."
for f in python312.dll python3.dll vcruntime140.dll vcruntime140_1.dll; do
  if [ -f "$WIN_PY_DIR/$f" ]; then
    cp -f "$WIN_PY_DIR/$f" "$INTERNAL_DIR/"
  fi
done

mkdir -p "$INTERNAL_DIR/DLLs"
cp -a "$WIN_PY_DIR/DLLs/." "$INTERNAL_DIR/DLLs/"

mkdir -p "$INTERNAL_DIR/Lib"
rsync -a \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='test' \
  --exclude='tkinter' \
  --exclude='idlelib' \
  --exclude='ensurepip' \
  --exclude='venv' \
  --exclude='pydoc_data' \
  --exclude='turtledemo' \
  --exclude='site-packages' \
  "$WIN_PY_DIR/Lib/" "$INTERNAL_DIR/Lib/"

echo "[3/5] Copying pruned site-packages ..."
SP_SRC="$WIN_PY_DIR/Lib/site-packages"
SP_DST="$INTERNAL_DIR/Lib/site-packages"
mkdir -p "$SP_DST"

for pkg in shiboken6 numpy numpy.libs _soundfile_data cffi pycparser PIL packaging; do
  if [ -e "$SP_SRC/$pkg" ]; then
    rsync -a --exclude='__pycache__' --exclude='*.pyc' "$SP_SRC/$pkg" "$SP_DST/"
  fi
done

for mod in _cffi_backend.cp312-win_amd64.pyd soundfile.py _soundfile.py typing_extensions.py; do
  if [ -f "$SP_SRC/$mod" ]; then
    cp -f "$SP_SRC/$mod" "$SP_DST/"
  fi
done

# Copy only needed PySide6 modules and plugins (keeps archive compact)
PYSIDE_SRC="$SP_SRC/PySide6"
PYSIDE_DST="$SP_DST/PySide6"
mkdir -p "$PYSIDE_DST/plugins/platforms" "$PYSIDE_DST/plugins/styles"
for f in __init__.py _config.py _git_pyside_version.py py.typed \
         pyside6.abi3.dll Qt6Core.dll Qt6Gui.dll Qt6Widgets.dll Qt6Network.dll \
         QtCore.pyd QtGui.pyd QtWidgets.pyd QtNetwork.pyd \
         vcruntime140.dll vcruntime140_1.dll msvcp140.dll msvcp140_1.dll msvcp140_2.dll \
         concrt140.dll vccorlib140.dll opengl32sw.dll; do
  if [ -f "$PYSIDE_SRC/$f" ]; then
    cp -f "$PYSIDE_SRC/$f" "$PYSIDE_DST/"
  fi
done
for qplug in qwindows.dll qoffscreen.dll qminimal.dll; do
  if [ -f "$PYSIDE_SRC/plugins/platforms/$qplug" ]; then
    cp -f "$PYSIDE_SRC/plugins/platforms/$qplug" "$PYSIDE_DST/plugins/platforms/"
  fi
done
if [ -f "$PYSIDE_SRC/plugins/styles/qmodernwindowsstyle.dll" ]; then
  cp -f "$PYSIDE_SRC/plugins/styles/qmodernwindowsstyle.dll" "$PYSIDE_DST/plugins/styles/"
fi

# Replace bundled libsndfile with our custom LGPL build
CUSTOM_SNDFILE="$PROJECT_ROOT/third_party/libsndfile/bin/libsndfile_x64.dll"
TARGET_SNDFILE="$SP_DST/_soundfile_data/libsndfile_x64.dll"
if [ -f "$CUSTOM_SNDFILE" ] && [ -f "$TARGET_SNDFILE" ]; then
  cp -f "$CUSTOM_SNDFILE" "$TARGET_SNDFILE"
  echo "Replaced bundled libsndfile_x64.dll with custom LGPL build."
fi

echo "[4/5] Staging desktop app, tools, locales, and game components ..."
mkdir -p "$INTERNAL_DIR/desktop/mixins" "$INTERNAL_DIR/desktop/assets" "$INTERNAL_DIR/tools" "$INTERNAL_DIR/locales" "$INTERNAL_DIR/game_components"

cp -f "$SCRIPT_DIR"/*.py "$INTERNAL_DIR/desktop/"
rsync -a --exclude='__pycache__' --exclude='*.pyc' "$SCRIPT_DIR/mixins/" "$INTERNAL_DIR/desktop/mixins/"
rsync -a "$SCRIPT_DIR/assets/" "$INTERNAL_DIR/desktop/assets/"
cp -f "$PROJECT_ROOT"/tools/*.py "$INTERNAL_DIR/tools/"
rsync -a "$PROJECT_ROOT/locales/" "$INTERNAL_DIR/locales/"

for comp in \
  "$PROJECT_ROOT/native_sfw_flush/lj_sfw_flush.asi" \
  "$PROJECT_ROOT/tools/native_bridge/KCD2_JournalBridge.asi" \
  "$PROJECT_ROOT/experiments/08-core-dialogue-slice/mod.manifest"
do
  if [ -f "$comp" ]; then
    cp -f "$comp" "$INTERNAL_DIR/game_components/"
  fi
done
if [ -f "$PROJECT_ROOT/experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak" ]; then
  cp -f "$PROJECT_ROOT/experiments/08-core-dialogue-slice/lj_uiprobe_p1_journal.pak" "$INTERNAL_DIR/game_components/lj_uiprobe.pak"
fi

# Configure Python path and frozen compatibility shim
cat > "$INTERNAL_DIR/python312._pth" <<'EOF'
.
Lib
Lib\site-packages
DLLs
desktop
tools
import site
EOF

cat > "$INTERNAL_DIR/sitecustomize.py" <<'EOF'
import os
import sys

_internal_dir = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.frozen = True
sys._MEIPASS = _internal_dir
for _p in (_internal_dir, os.path.join(_internal_dir, "desktop"), os.path.join(_internal_dir, "tools")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)
EOF

echo "[5/5] Copying Windows installer scripts, BAT wrappers, and docs ..."
for f in install_desktop.ps1 maintenance.ps1 uninstall_desktop.ps1; do
  if [ -f "$SCRIPT_DIR/installer/$f" ]; then
    cp -f "$SCRIPT_DIR/installer/$f" "$APP_DIR/"
  fi
done

printf '@echo off\r\nchcp 65001 >nul\r\ntaskkill /F /IM KCD2LanguageJournalDesktop.exe >nul 2>&1\r\nstart "" "%%~dp0KCD2LanguageJournalDesktop.exe" --installer-gui\r\n' > "$APP_DIR/Install_KCD2_Language_Journal.bat"
printf '@echo off\r\nchcp 65001 >nul\r\npowershell -NoProfile -ExecutionPolicy Bypass -File "%%~dp0uninstall_desktop.ps1"\r\npause\r\n' > "$APP_DIR/Uninstall_KCD2_Language_Journal.bat"

for doc in README_BETA.md THIRD_PARTY_LICENSES.md; do
  if [ -f "$SCRIPT_DIR/release_docs/$doc" ]; then
    cp -f "$SCRIPT_DIR/release_docs/$doc" "$APP_DIR/"
  fi
done
if [ -f "$PROJECT_ROOT/docs/INDEPENDENT_TESTERS_RU_EN.md" ]; then
  cp -f "$PROJECT_ROOT/docs/INDEPENDENT_TESTERS_RU_EN.md" "$APP_DIR/"
fi
if [ -d "$SCRIPT_DIR/release_docs/licenses" ]; then
  rsync -a "$SCRIPT_DIR/release_docs/licenses/" "$APP_DIR/licenses/"
fi

# Sanity check: ensure zero nested zip archives exist
NESTED_ZIPS="$(find "$APP_DIR" -iname '*.zip')"
if [ -n "$NESTED_ZIPS" ]; then
  echo "ERROR: Nested zip files found:"
  echo "$NESTED_ZIPS"
  exit 1
fi

echo "[DONE] Built PyInstaller-free Windows bundle in: $APP_DIR"
