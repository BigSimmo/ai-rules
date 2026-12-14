# Installs the daily key-leak alarm for this Windows user (no admin needed).
# Copies leak_alarm.py to %USERPROFILE%\Tools\leak-alarm and registers the scheduled task "Josh leak alarm"
# (daily 13:00, plus 15 minutes after sign-in; no window; low priority).
# Re-run to update. Remove: Unregister-ScheduledTask -TaskName 'Josh leak alarm' -Confirm:$false
$ErrorActionPreference = 'Stop'
$dest = Join-Path $env:USERPROFILE 'Tools\leak-alarm'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'leak_alarm.py') -Destination $dest -Force

$py = @(
  (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\pythonw.exe'),
  (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $py) { throw 'pythonw.exe not found' }

$action = New-ScheduledTaskAction -Execute $py -Argument ('-I "' + (Join-Path $dest 'leak_alarm.py') + '"') -WorkingDirectory $dest
$daily = New-ScheduledTaskTrigger -Daily -At '13:00'
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$logon.Delay = 'PT15M'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
  -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Priority 7
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'Josh leak alarm' -Action $action -Trigger @($daily, $logon) -Settings $settings `
  -Principal $principal -Description 'Daily check that no API key value appears in agent logs or transcripts (values never shown). Source: ai-rules tools/leak-alarm.' -Force | Out-Null
Write-Output "Installed: $dest\leak_alarm.py, task 'Josh leak alarm' (daily 13:00 and 15 min after sign-in)."
