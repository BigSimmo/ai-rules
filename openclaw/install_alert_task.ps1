# One fixed task in the existing Windows Task Scheduler; no new daemon or model job.
$ErrorActionPreference = 'Stop'
$name = 'OpenClaw Integration Health Alerts'
$python = 'C:\Users\joshs\AppData\Local\Programs\Python\Python312\pythonw.exe'
$script = 'C:\Users\joshs\Tools\OpenClaw\Integrations\workflows\alerts.py'
if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $script)) { throw 'Install the fixed runtime files first.' }
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw 'Task already exists; inspect its ownership and action before changing it.' }
$action = New-ScheduledTaskAction -Execute $python -Argument ('-B "' + $script + '"') -WorkingDirectory (Split-Path -Parent $script)
$trigger = New-ScheduledTaskTrigger -Once -At '09:00' -RepetitionInterval (New-TimeSpan -Days 1)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
# Serial outage probes and all source delivery fallbacks allow 390 seconds; leave 90 seconds for startup/cleanup.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 12) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Fixed local and hosted OpenClaw checks; deduplicated desktop alerts. No model calls, repair or memory saves.' | Out-Null
$actual = Get-ScheduledTask -TaskName $name
if ($actual.Actions.Execute -ine $python -or $actual.Actions.Arguments -cne $action.Arguments -or $actual.Principal.LogonType -ne 'Interactive' -or $actual.Settings.ExecutionTimeLimit -cne 'PT12M' -or $actual.Triggers.Repetition.Interval -cne 'P1D') { throw 'Task readback did not match the intended route, deadline or daily cadence.' }
$actual | Get-ScheduledTaskInfo | Select-Object LastRunTime,LastTaskResult,NextRunTime
