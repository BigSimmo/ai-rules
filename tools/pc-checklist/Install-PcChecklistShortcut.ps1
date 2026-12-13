# Puts a "PC checklists" shortcut on Josh's desktop and makes his checklist folder. Safe to run again.
# Changes nothing else: no install, no settings, no admin rights.
$ErrorActionPreference = 'Stop'
$folder = if ($env:PC_CHECKLIST_DIR) { $env:PC_CHECKLIST_DIR } else { Join-Path $env:USERPROFILE 'pc-checklists' }
New-Item -ItemType Directory -Path $folder -Force | Out-Null
$target = Join-Path $PSScriptRoot 'Show-PcChecklist.ps1'
$desktop = [Environment]::GetFolderPath('Desktop')
$link = Join-Path $desktop 'PC checklists.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File `"$target`""
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.IconLocation = (Join-Path $env:SystemRoot 'System32\shell32.dll') + ',144'
$shortcut.Description = 'Steps your agents need you to do at this PC'
$shortcut.Save()
Write-Output "Shortcut ready: $link"
Write-Output "Checklist folder: $folder"
