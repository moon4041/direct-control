' Запуск сервера AI Chat в скрытом окне (без чёрной консоли)
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
projDir = fso.GetParentFolderName(scriptDir)
shell.CurrentDirectory = projDir
shell.Run """" & scriptDir & "\start-server.bat""", 0, False