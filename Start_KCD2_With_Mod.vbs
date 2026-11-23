Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir
srcPak = baseDir & "\experiments\08-core-dialogue-slice\lj_uiprobe_p1_journal.pak"
dstPak = "D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Mods\lj_uiprobe\Data\lj_uiprobe.pak"
On Error Resume Next
If fso.FileExists(srcPak) Then fso.CopyFile srcPak, dstPak, True
On Error GoTo 0
pyw = "C:\Python314\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"
shell.Run """" & pyw & """ -X utf8 """ & baseDir & "\tools\journal_supervisor.py""", 0, False
shell.Run "steam://rungameid/1771300", 0, False
