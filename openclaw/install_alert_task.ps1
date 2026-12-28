# One fixed task in the existing Windows Task Scheduler; no new daemon or model job.
param([switch]$Update)
$ErrorActionPreference = 'Stop'
$name = 'OpenClaw Integration Health Alerts'
$python = 'C:\Users\joshs\AppData\Local\Programs\Python\Python312\pythonw.exe'
$script = 'C:\Users\joshs\Tools\OpenClaw\Integrations\workflows\alerts.py'
if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $script)) { throw 'Install the fixed runtime files first.' }
$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
$wasDisabled = $false
if ($existing) {
    if (-not $Update) { throw 'Task already exists; inspect its ownership and action before changing it (or pass -Update to back up XML and replace).' }
    $wasDisabled = ($existing.State -eq 'Disabled') -or ($existing.Settings -and $existing.Settings.Enabled -eq $false)
    $backupDir = Join-Path $env:LOCALAPPDATA 'OpenClaw\task-backups'
    New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
    $backupPath = Join-Path $backupDir ("OpenClaw-Integration-Health-Alerts-$stamp.xml")
    $xml = Export-ScheduledTask -TaskName $name
    if ([string]::IsNullOrWhiteSpace($xml)) { throw 'Refusing to update task: XML backup export was empty.' }
    Set-Content -LiteralPath $backupPath -Value $xml -Encoding UTF8
    if (-not (Test-Path -LiteralPath $backupPath) -or (Get-Item -LiteralPath $backupPath).Length -eq 0) { throw 'Refusing to update task: XML backup could not be verified.' }
    Write-Output ("Backed up existing task XML to: " + $backupPath)
}
$action = New-ScheduledTaskAction -Execute $python -Argument ('-B "' + $script + '"') -WorkingDirectory (Split-Path -Parent $script)
$trigger = New-ScheduledTaskTrigger -Once -At '09:00' -RepetitionInterval (New-TimeSpan -Days 1)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
# Worst-case outage probes (395s with single gateway session + combined Task Scheduler query) plus all source delivery fallbacks (110s) allow 505 seconds; PT12M (720 seconds) leaves 215 seconds for startup/cleanup.
$extraSettings = @{}
if ($wasDisabled) { $extraSettings.Disable = $true }
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 12) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries @extraSettings
if ($existing) {
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force -Description 'Fixed local and hosted OpenClaw checks; deduplicated desktop alerts. No model calls, repair or memory saves.' | Out-Null
} else {
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Fixed local and hosted OpenClaw checks; deduplicated desktop alerts. No model calls, repair or memory saves.' | Out-Null
}
$actual = Get-ScheduledTask -TaskName $name
if ($actual.Actions.Execute -ine $python -or $actual.Actions.Arguments -cne $action.Arguments -or $actual.Principal.LogonType -ne 'Interactive' -or $actual.Settings.ExecutionTimeLimit -cne 'PT12M' -or $actual.Triggers.Repetition.Interval -cne 'P1D' -or ($actual.Settings.Enabled -ne (-not $wasDisabled))) { throw 'Task readback did not match the intended route, deadline, enabled state or daily cadence.' }
$actual | Get-ScheduledTaskInfo | Select-Object LastRunTime,LastTaskResult,NextRunTime
