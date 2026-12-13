#!/usr/bin/env bash
set -euo pipefail

REMOVE_USER_DATA=0
for arg in "$@"; do
  if [ "$arg" = "--remove-user-data" ]; then
    REMOVE_USER_DATA=1
  fi
done

DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/KCD2LanguageJournal"
APP_DIR="$DATA_DIR/app"

echo "Uninstalling KCD2 Language Journal (Linux)..."

rm -f "$HOME/.local/share/applications/kcd2-language-journal.desktop"
rm -f "$HOME/Desktop/KCD2 Language Journal.desktop"
rm -f "$HOME/Рабочий стол/KCD2 Language Journal.desktop"
rm -f "$HOME/.local/share/icons/hicolor/256x256/apps/kcd2-language-journal.png"

if [ -d "$APP_DIR" ]; then
  rm -rf "$APP_DIR"
  echo "Removed application directory: $APP_DIR"
fi

if [ "$REMOVE_USER_DATA" -eq 1 ]; then
  rm -rf "$DATA_DIR"
  echo "Removed user data directory: $DATA_DIR"
else
  echo "Preserved user database & settings in: $DATA_DIR"
fi

echo "Done. If you configured Steam LaunchOptions, clear them in Steam -> KCD2 -> Properties if needed."
