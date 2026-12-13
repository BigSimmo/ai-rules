# Registers a daily 03:30 run of the cloud library sync (low priority, only when the PC is idle, skipped on battery).
# Install ONLY after a first -Apply run has passed. Remove with:  Unregister-ScheduledTask -TaskName 'Library cloud sync' -Confirm:$false
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"{0}`" -Apply" -f (Join-Path $here 'run-sync.ps1'))
$trigger = New-ScheduledTaskTrigger -Daily -At 3:30am
$settings = New-ScheduledTaskSettingsSet -RunOnlyIfIdle -IdleDuration (New-TimeSpan -Minutes 10) -IdleWaitTimeout (New-TimeSpan -Hours 3) `
  -DontStopOnIdleEnd -ExecutionTimeLimit (New-TimeSpan -Hours 3) -Priority 7 -StartWhenAvailable
Register-ScheduledTask -TaskName 'Library cloud sync' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName 'Library cloud sync' | Select-Object TaskName, State
