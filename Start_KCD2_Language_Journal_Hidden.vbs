Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = baseDir
pyw = "pythonw.exe"
On Error Resume Next
Set exec = shell.Exec("cmd.exe /c where pythonw.exe 2>nul")
If Err.Number = 0 Then
    firstLine = Trim(exec.StdOut.ReadLine())
    If firstLine <> "" And fso.FileExists(firstLine) Then pyw = firstLine
End If
On Error GoTo 0
shell.Run """" & pyw & """ -X utf8 """ & baseDir & "\desktop\app.py"" --steam-launch", 0, False
