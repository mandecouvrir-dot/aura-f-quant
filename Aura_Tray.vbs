Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.Run """" & dir & "\.venv\Scripts\pythonw.exe"" """ & dir & "\scripts\aura_tray.py""", 0, False
