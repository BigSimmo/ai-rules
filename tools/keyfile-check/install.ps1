# Installs the weekly loose-key-file check for this Windows user (no admin needed).
# Copies keyfile_check.py to %USERPROFILE%\Tools\keyfile-check and registers the scheduled task "Josh keyfile check"
# (Mondays 13:10; runs with --paperclip; no window; low priority).
# Re-run to update. Remove: Unregister-ScheduledTask -TaskName 'Josh keyfile check' -Confirm:$false
$ErrorActionPreference = 'Stop'
$dest = Join-Path $env:USERPROFILE 'Tools\keyfile-check'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'keyfile_check.py') -Destination $dest -Force

$py = @(
  (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\pythonw.exe'),
  (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $py) { throw 'pythonw.exe not found' }

$action = New-ScheduledTaskAction -Execute $py -Argument ('-I "' + (Join-Path $dest 'keyfile_check.py') + '" --paperclip') -WorkingDirectory $dest
$weekly = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At '13:10'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
  -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Priority 7
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'Josh keyfile check' -Action $action -Trigger $weekly -Settings $settings `
  -Principal $principal -Description 'Weekly check for loose key files by name only (contents never read). Source: ai-rules tools/keyfile-check.' -Force | Out-Null
Write-Output "Installed: $dest\keyfile_check.py, task 'Josh keyfile check' (Mondays 13:10)."
