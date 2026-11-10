# One fixed task in the existing Windows Task Scheduler; no new daemon or model job.
$ErrorActionPreference = 'Stop'
$name = 'OpenClaw Integration Health Alerts'
$python = 'C:\Users\joshs\AppData\Local\Programs\Python\Python312\pythonw.exe'
$script = 'C:\Users\joshs\Tools\OpenClaw\Integrations\workflows\alerts.py'
if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $script)) { throw 'Install the fixed runtime files first.' }
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw 'Task already exists; inspect its ownership and action before changing it.' }
$action = New-ScheduledTaskAction -Execute $python -Argument ('-B "' + $script + '"') -WorkingDirectory (Split-Path -Parent $script)
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(30) -RepetitionInterval (New-TimeSpan -Minutes 10)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 4) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Fixed local and hosted OpenClaw checks; deduplicated desktop alerts. No model calls, repair or memory saves.' | Out-Null
$actual = Get-ScheduledTask -TaskName $name
if ($actual.Actions.Execute -ine $python -or $actual.Actions.Arguments -cne $action.Arguments -or $actual.Principal.LogonType -ne 'Interactive') { throw 'Task readback did not match the intended route.' }
$actual | Get-ScheduledTaskInfo | Select-Object LastRunTime,LastTaskResult,NextRunTime
