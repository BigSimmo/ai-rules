# Installs the PC copy of the hub emergency stop for this Windows user (no admin needed).
# Registers the scheduled task "Josh ESTOP hub mirror": once a minute, plus at sign-in, no window. It runs
# estop_hub_mirror.py from this folder, so a rules update also updates the task.
# Usage: install-estop-hub-mirror.ps1 -StatusUrl <https address of the hub's public stop status>
# Undo: Unregister-ScheduledTask -TaskName 'Josh ESTOP hub mirror' -Confirm:$false
#   If a hub stop was on at that moment, its last copy stays until a newer answer replaces it. Resume at the hub and let the task run once before undoing.
param([Parameter(Mandatory)][ValidatePattern('^https://[A-Za-z0-9./-]+\z')][string]$StatusUrl)
$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'estop_hub_mirror.py'
if (-not (Test-Path -LiteralPath $script)) { throw "Not found: $script" }

$py = @(
  (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\pythonw.exe'),
  (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $py) { throw 'pythonw.exe not found' }

$action = New-ScheduledTaskAction -Execute $py -Argument ('-B "' + $script + '" ' + $StatusUrl) -WorkingDirectory $PSScriptRoot
$minute = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 1)
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
# The worker's isolated network budget is 120 s; a clear is refused after 30 s, a stop never is.
# 3 min and Normal priority (-Priority 4, #923) prevent starvation/0x41306 kills under load;
# IgnoreNew and the single-writer lock prevent overlapping runs.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 3) `
  -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Priority 4
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'Josh ESTOP hub mirror' -Action $action -Trigger @($minute, $logon) -Settings $settings `
  -Principal $principal -Description 'Copies the hub emergency-stop status to this PC every minute. Never clears a stop set here. Source: ai-rules scripts/estop_hub_mirror.py.' -Force | Out-Null
Start-ScheduledTask -TaskName 'Josh ESTOP hub mirror'
Write-Output "Installed: task 'Josh ESTOP hub mirror' (every minute and at sign-in)."
