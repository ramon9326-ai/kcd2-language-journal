@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================================
echo   KCD2 Language Journal - In-Game UI Debug Adapter (Home Window)
echo ========================================================================
python -X utf8 "tools\preview_ingame_ui.py" --real-audio
if errorlevel 1 pause
