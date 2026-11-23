@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\backup_kcd2_mod.ps1"
set "backup_result=%errorlevel%"
if /I not "%~1"=="--no-pause" pause
exit /b %backup_result%
