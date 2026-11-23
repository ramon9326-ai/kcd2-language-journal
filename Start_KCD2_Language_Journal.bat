@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================================
echo   KCD2 Language Journal - Mod Sync and Resilient Helper Launcher
echo ========================================================================
python -X utf8 "experiments\08-core-dialogue-slice\build_p1_journal.py"
echo.
echo Starting KCD2 Language Journal Supervisor...
echo You may start or restart Kingdom Come: Deliverance II at any time.
echo Keep this window open while playing; press Ctrl+C to stop cleanly.
echo.
python -X utf8 "tools\journal_supervisor.py"
if errorlevel 1 pause
