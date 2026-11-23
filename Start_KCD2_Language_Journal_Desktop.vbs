Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir
pyw = "C:\Python314\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"
shell.Run """" & pyw & """ -X utf8 """ & baseDir & "\desktop\app.py""", 1, False
