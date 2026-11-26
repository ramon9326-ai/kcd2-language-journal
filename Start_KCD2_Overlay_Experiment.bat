@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "desktop\app.py" (
    echo ERROR: desktop\app.py not found.
    pause
    exit /b 1
)
where python >nul 2>&1
if %errorlevel%==0 (
    python -X utf8 "desktop\app.py" --overlay --start-hidden %*
) else (
    py -3 -X utf8 "desktop\app.py" --overlay --start-hidden %*
)
if errorlevel 1 (
    echo.
    echo Overlay failed to start.
    pause
)
