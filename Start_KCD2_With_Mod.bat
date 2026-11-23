@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "experiments\08-core-dialogue-slice\lj_uiprobe_p1_journal.pak" (
    copy /Y "experiments\08-core-dialogue-slice\lj_uiprobe_p1_journal.pak" "D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\Data\lj_uiprobe.pak" >nul 2>&1
)
wscript.exe "%~dp0Start_KCD2_Language_Journal_Hidden.vbs"
start "" "steam://rungameid/1771300"
