' Create Desktop Shortcuts for VERTEX AI Trader
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

desktop = WshShell.SpecialFolders("Desktop")
userHome = WshShell.ExpandEnvironmentStrings("%USERPROFILE%")

' START shortcut
Set startShortcut = WshShell.CreateShortcut(fso.BuildPath(desktop, "START_VERTEX.lnk"))
startShortcut.TargetPath = fso.BuildPath(userHome, "vertex-ai-trader\START_VERTEX.bat")
startShortcut.WorkingDirectory = fso.BuildPath(userHome, "vertex-ai-trader")
startShortcut.Description = "Launch VERTEX AI Trader (Agent + Dashboard)"
startShortcut.Save

' STOP shortcut
Set stopShortcut = WshShell.CreateShortcut(fso.BuildPath(desktop, "STOP_VERTEX.lnk"))
stopShortcut.TargetPath = fso.BuildPath(userHome, "vertex-ai-trader\STOP_VERTEX.bat")
stopShortcut.WorkingDirectory = fso.BuildPath(userHome, "vertex-ai-trader")
stopShortcut.Description = "Stop VERTEX AI Trader"
stopShortcut.Save

Set dashShortcut = WshShell.CreateShortcut(fso.BuildPath(desktop, "VERTEX Dashboard.lnk"))
dashShortcut.TargetPath = "http://127.0.0.1:18080"
dashShortcut.IconLocation = "C:\Windows\System32\url.dll,0"
dashShortcut.Description = "VERTEX AI Trader Dashboard"
dashShortcut.Save

WScript.Echo "Desktop shortcuts created successfully!"
