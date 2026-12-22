$Desktop = [Environment]::GetFolderPath('Desktop')
$ShortcutPath = Join-Path $Desktop 'Chaos Tracker.lnk'
$Target = Join-Path $PSScriptRoot 'start_tracker.bat'
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $Target
$Shortcut.WorkingDirectory = $PSScriptRoot
$Shortcut.Description = 'Open the Chaos Tracker social analytics dashboard'
$Shortcut.Save()
Write-Output "Created $ShortcutPath"
