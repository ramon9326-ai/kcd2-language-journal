#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$PROJECT_ROOT/.venv/bin/python}"

if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3)"
fi

echo "[1/5] Checking PyInstaller with $PYTHON_BIN ..."
"$PYTHON_BIN" -m PyInstaller --version

WORK_DIR="$SCRIPT_DIR/build_linux"
DIST_DIR="$SCRIPT_DIR/dist_linux"
STAGE_TOOLS="$WORK_DIR/stage_tools"
STAGE_COMP="$WORK_DIR/stage_game_components"
APP_DIR="$WORK_DIR/KCD2LanguageJournal.AppDir"

rm -rf "$WORK_DIR" "$DIST_DIR"
mkdir -p "$STAGE_TOOLS" "$STAGE_COMP" "$DIST_DIR"

echo "[2/5] Staging tools and game components ..."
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

echo "[3/5] Building Linux onedir bundle with PyInstaller ..."
"$PYTHON_BIN" -m PyInstaller \
  --noconfirm \
  --clean \
  --onedir \
  --name KCD2LanguageJournalDesktop \
  --distpath "$WORK_DIR/pyi_dist" \
  --workpath "$WORK_DIR/pyi_work" \
  --specpath "$WORK_DIR/pyi_work" \
  --paths "$SCRIPT_DIR" \
  --paths "$PROJECT_ROOT/tools" \
  --add-data "$STAGE_TOOLS:tools" \
  --add-data "$STAGE_COMP:game_components" \
  --add-data "$SCRIPT_DIR/assets:desktop/assets" \
  --add-data "$PROJECT_ROOT/locales:locales" \
  --exclude-module PySide6.QtWebEngineCore \
  --exclude-module PySide6.QtWebEngineWidgets \
  --exclude-module PySide6.QtWebEngineQuick \
  --exclude-module PySide6.QtPdf \
  --exclude-module PySide6.QtPdfWidgets \
  --exclude-module PySide6.Qt3DCore \
  --exclude-module PySide6.Qt3DRender \
  --exclude-module PySide6.QtQuick \
  --exclude-module PySide6.QtQml \
  --hidden-import audio_worker \
  --hidden-import audio_probe \
  --hidden-import i18n \
  --hidden-import installer_gui \
  --hidden-import overlay_controller \
  --hidden-import log_bridge \
  --hidden-import journal_store \
  --hidden-import journal_supervisor \
  --hidden-import conversation_grouping \
  --hidden-import voice_packs \
  --hidden-import profile_db \
  --hidden-import steam_launch \
  --hidden-import install_diagnostics \
  --hidden-import export_diagnostics \
  --hidden-import game_library \
  --hidden-import PySide6.QtMultimedia \
  --hidden-import soundfile \
  --hidden-import numpy \
  "$SCRIPT_DIR/app.py"

echo "[4/5] Assembling AppDir ..."
mkdir -p "$APP_DIR/usr/bin"
cp -a "$WORK_DIR/pyi_dist/KCD2LanguageJournalDesktop/." "$APP_DIR/usr/bin/"

cp "$SCRIPT_DIR/assets/kcd2_journal_icon.png" "$APP_DIR/kcd2-language-journal.png"
cat > "$APP_DIR/kcd2-language-journal.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=KCD2 Language Journal
Comment=Language learning journal and voice player for Kingdom Come: Deliverance II
Exec=KCD2LanguageJournalDesktop
Icon=kcd2-language-journal
Categories=Education;
Terminal=false
EOF

cat > "$APP_DIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
export PATH="$HERE/usr/bin:$PATH"
exec "$HERE/usr/bin/KCD2LanguageJournalDesktop" "$@"
EOF
chmod +x "$APP_DIR/AppRun" "$APP_DIR/usr/bin/KCD2LanguageJournalDesktop"

echo "[5/5] Packaging AppImage ..."
APPIMAGETOOL="${APPIMAGETOOL:-}"
if [ -z "$APPIMAGETOOL" ]; then
  if command -v appimagetool >/dev/null 2>&1; then
    APPIMAGETOOL="$(command -v appimagetool)"
  else
    CACHED_TOOL="$PROJECT_ROOT/tools/cache_appimagetool-x86_64.AppImage"
    if [ ! -x "$CACHED_TOOL" ]; then
      echo "Downloading appimagetool-x86_64.AppImage ..."
      curl -fsSL -L \
        "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage" \
        -o "$CACHED_TOOL"
      chmod +x "$CACHED_TOOL"
    fi
    APPIMAGETOOL="$CACHED_TOOL"
  fi
fi

RUNTIME_FILE="$PROJECT_ROOT/tools/cache_runtime-x86_64"
if [ ! -f "$RUNTIME_FILE" ]; then
  echo "Downloading AppImage runtime-x86_64 ..."
  curl -fsSL -L \
    "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64" \
    -o "$RUNTIME_FILE"
  chmod +x "$RUNTIME_FILE"
fi

OUT_APPIMAGE="$DIST_DIR/KCD2_Language_Journal-x86_64.AppImage"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL" --runtime-file "$RUNTIME_FILE" "$APP_DIR" "$OUT_APPIMAGE"
chmod +x "$OUT_APPIMAGE"

cat > "$DIST_DIR/Install_KCD2_Language_Journal_Linux.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPIMAGE="$DIR/KCD2_Language_Journal-x86_64.AppImage"
chmod +x "$APPIMAGE"
exec "$APPIMAGE" --installer-gui "$@"
EOF
chmod +x "$DIST_DIR/Install_KCD2_Language_Journal_Linux.sh"

(cd "$DIST_DIR" && sha256sum KCD2_Language_Journal-x86_64.AppImage Install_KCD2_Language_Journal_Linux.sh > SHA256SUMS_LINUX.txt)
echo "[DONE] Built: $OUT_APPIMAGE"
