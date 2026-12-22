$Desktop = [Environment]::GetFolderPath('Desktop')
$ShortcutPath = Join-Path $Desktop 'Chaos Tracker.lnk'
$Target = Join-Path $PSScriptRoot 'start_desktop.bat'
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $Target
$Shortcut.WorkingDirectory = $PSScriptRoot
$Shortcut.IconLocation = Join-Path $PSScriptRoot 'assets\icon.ico'
$Shortcut.Description = 'Open the Chaos Tracker desktop app'
$Shortcut.Save()
Write-Output "Created $ShortcutPath"
