@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "desktop\app.py" (
    echo ERROR: desktop\app.py not found.
    echo Place this BAT file in the root of the KCD2 mod project.
    pause
    exit /b 1
)
where python >nul 2>&1
if %errorlevel%==0 (
    python -X utf8 "desktop\app.py"
) else (
    py -3 -X utf8 "desktop\app.py"
)
if errorlevel 1 (
    echo.
    echo Desktop failed to start. Check the error message above.
    pause
)
