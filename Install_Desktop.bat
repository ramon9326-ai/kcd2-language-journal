@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0desktop\installer\install_desktop.ps1"
pause
