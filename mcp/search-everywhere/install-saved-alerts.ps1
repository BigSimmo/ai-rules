# Registers the daily 7:30 AM run of Josh's saved-search alerts (Josh, 14 Dec 2026). The script reads the LOCAL
# search door on the Codex hub and writes one Paperclip task in Agent Ops only when something is new.
# It runs from the ai-rules main checkout, so a merged change takes effect on the next run.
# Remove with:  Unregister-ScheduledTask -TaskName 'SearchEverywhere_SavedAlerts' -Confirm:$false
$ErrorActionPreference = 'Stop'
$script = Join-Path $env:USERPROFILE 'ai-rules\mcp\search-everywhere\saved-search-alerts.mjs'
$node = (Get-Command node.exe -ErrorAction Stop).Source
$action = New-ScheduledTaskAction -Execute $node -Argument ('"{0}"' -f $script) -WorkingDirectory (Split-Path -Parent $script)
$trigger = New-ScheduledTaskTrigger -Daily -At 7:30am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'SearchEverywhere_SavedAlerts' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName 'SearchEverywhere_SavedAlerts' | Select-Object TaskName, State
