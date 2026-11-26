@echo off
chcp 65001 >nul
echo [DEV LAUNCHER] Starting KCD2 Language Journal in DEV mode...
cd /d "%~dp0"
if exist "experiments\08-core-dialogue-slice\lj_uiprobe_p1_journal.pak" (
    for /f "usebackq delims=" %%G in (`python -X utf8 -c "import sys; sys.path.insert(0,'tools'); from profile_db import locate_kcd2_game_dir; g=locate_kcd2_game_dir(); print(g if g else '')"`) do (
        if not "%%G"=="" (
            if exist "%%G\Mods\lj_uiprobe\Data" (
                copy /Y "experiments\08-core-dialogue-slice\lj_uiprobe_p1_journal.pak" "%%G\Mods\lj_uiprobe\Data\lj_uiprobe.pak" >nul 2>&1
            )
        )
    )
)
wscript.exe "%~dp0Start_KCD2_Language_Journal_Hidden.vbs"
start "" "steam://rungameid/1771300"
