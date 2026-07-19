Set oWS = WScript.CreateObject("WScript.Shell")
Set shortcut = oWS.CreateShortcut(oWS.SpecialFolders("Desktop") & "\START_VERTEX.lnk")
shortcut.TargetPath = oWS.ExpandEnvironmentStrings("%USERPROFILE%\vertex-ai-trader\START_VERTEX.bat")
shortcut.WorkingDirectory = oWS.ExpandEnvironmentStrings("%USERPROFILE%\vertex-ai-trader")
shortcut.WindowStyle = 1
shortcut.Save
Set shortcut = oWS.CreateShortcut(oWS.SpecialFolders("Desktop") & "\STOP_VERTEX.lnk")
shortcut.TargetPath = oWS.ExpandEnvironmentStrings("%USERPROFILE%\vertex-ai-trader\STOP_VERTEX.bat")
shortcut.WorkingDirectory = oWS.ExpandEnvironmentStrings("%USERPROFILE%\vertex-ai-trader")
shortcut.WindowStyle = 1
shortcut.Save
Set shortcut = oWS.CreateShortcut(oWS.SpecialFolders("Desktop") & "\VERTEX Dashboard.lnk")
shortcut.TargetPath = "http://127.0.0.1:18080"
shortcut.WorkingDirectory = oWS.ExpandEnvironmentStrings("%USERPROFILE%\vertex-ai-trader")
shortcut.WindowStyle = 1
shortcut.Save
WScript.Echo "Shortcuts created on Desktop successfully!"
