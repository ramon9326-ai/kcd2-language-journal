@echo off
chcp 65001 >nul
echo Stopping installed KCD2LanguageJournalDesktop.exe (if running)...
taskkill /F /IM KCD2LanguageJournalDesktop.exe >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -match 'desktop[\\/]app\.py|journal_supervisor\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
timeout /t 1 /nobreak >nul
cd /d "%~dp0.."
set "PYTHONPATH=%CD%;%CD%\desktop;%CD%\tools"
echo Starting dev overlay from source...
python -X utf8 desktop\app.py --overlay
pause
