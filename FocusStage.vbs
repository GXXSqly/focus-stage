Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = dir & "\.venv\Scripts\pythonw.exe"
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = dir
shell.Run """" & pyw & """ -m focus_stage.gui", 0, False
