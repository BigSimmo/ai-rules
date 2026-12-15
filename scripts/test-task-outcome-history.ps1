# Offline fixture. No scheduler or service access.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'task-outcome-history.ps1')

function New-SyntheticEvent([string]$Instance,[int]$Event,[int]$Second,[string]$Code,[string]$Action='sample') {
    $entry = [pscustomobject]@{
        TimeCreated = ([datetime]'2026-12-15T04:30:00').AddSeconds($Second)
        Id = $Event
        Xml = "<Event><EventData><Data Name='TaskInstanceId'>$Instance</Data><Data Name='ActionName'>$Action</Data><Data Name='ResultCode'>$Code</Data></EventData></Event>"
    }
    $entry | Add-Member -MemberType ScriptMethod -Name ToXml -Value { $this.Xml }
    $entry
}

function Get-WinEvent {
    param($LogName,$FilterXPath,$ErrorAction)
    if ($FilterXPath.Contains("'\Hermes Weekly E2E'")) {
        if (!$FilterXPath.Contains('<= 604800000]')) { throw 'Wrong weekly lookback' }
        New-SyntheticEvent terminated 200 0 ''
        New-SyntheticEvent terminated 201 4 '1073807364'
        return
    }
    if ($FilterXPath.Contains("'\PC_Monitor'")) {
        New-SyntheticEvent old 200 0 ''
        New-SyntheticEvent old 201 1 '2147942401'
        New-SyntheticEvent current 200 2 ''
        return
    }
    if ($FilterXPath.Contains('\Hermes_MCP_Watchdog')) {
        if (!$FilterXPath.Contains('<= 14400000]')) { throw 'Wrong hourly lookback' }
        New-SyntheticEvent boundary 201 2 0
        New-SyntheticEvent current 200 60 ''
        New-SyntheticEvent current 201 65 0
        return
    }
    if ($FilterXPath.Contains('\Paperclip_PC_Worker')) {
        foreach ($eventId in (200,201,322,329)) {
            if (!$FilterXPath.Contains("EventID=$eventId")) { throw 'Event type omitted' }
        }
        New-SyntheticEvent timed 329 7201 ''
        New-SyntheticEvent timed 201 7201 2147943691
        New-SyntheticEvent timed 322 601 ''
        New-SyntheticEvent timed 322 1201 ''
        New-SyntheticEvent timed 200 1 ''
        New-SyntheticEvent recovered 200 7202 ''
        New-SyntheticEvent recovered 201 7204 0
        New-SyntheticEvent active 200 7210 ''
        New-SyntheticEvent active 322 7810 ''
        New-SyntheticEvent partial 329 0 ''
        return
    }
    if ($LogName -ne 'Microsoft-Windows-TaskScheduler/Operational' -or
        !$FilterXPath.Contains('\Estate_Nightly_Route_Canary') -or
        !$FilterXPath.Contains('86400000')) { throw 'Unexpected filter' }
    New-SyntheticEvent a 201 4 2147942401
    New-SyntheticEvent b 201 3 0
    New-SyntheticEvent b 200 2 ''
    New-SyntheticEvent a 200 1 ''
    New-SyntheticEvent c 200 5 ''
    New-SyntheticEvent d 200 6 ''
    New-SyntheticEvent d 201 7 ''
    New-SyntheticEvent e 200 8 ''
    New-SyntheticEvent e 201 7 0
    New-SyntheticEvent f 200 9 ''
    New-SyntheticEvent f 201 10 0
    New-SyntheticEvent f 201 11 0
    New-SyntheticEvent g 201 12 0
    New-SyntheticEvent h 200 13 ''
    New-SyntheticEvent h 201 14 4294967296
    New-SyntheticEvent i 200 15 ''
    New-SyntheticEvent i 201 16 invalid
    New-SyntheticEvent j 200 17 '' 'first'
    New-SyntheticEvent j 201 18 0 'second'
    New-SyntheticEvent '' 200 19 ''
    New-SyntheticEvent '' 201 20 0
}

$r = @(Get-TaskOutcomeHistory -Name 'Estate_Nightly_Route_Canary' -Window 1)
if ($r.Count -ne 12 -or @($r | Where-Object Outcome -eq 'NONZERO').Count -ne 1 -or
    @($r | Where-Object Outcome -eq 'ZERO').Count -ne 1 -or
    ($r | Where-Object Outcome -eq 'NONZERO').ActionResult -ne 2147942401 -or
    ($r | Where-Object Outcome -eq 'ZERO').ActionResult -ne 0) { throw 'Paired run mismatch' }
foreach ($row in ($r | Where-Object Outcome -eq 'UNKNOWN')) {
    if ($row.Outcome -ne 'UNKNOWN' -or $null -ne $row.ActionResult) { throw 'Uncertain run misclassified' }
}
if (($r | ConvertTo-Json) -match '"(sample|first|second)"') { throw 'Unexpected metadata' }
Write-Output '12 synthetic outcomes passed'

$worker = @(Get-TaskOutcomeHistory -Name 'Paperclip_PC_Worker' -Window 1)
if ($worker.Count -ne 4) { throw 'Scheduler events double counted' }
$timed = @($worker | Where-Object Outcome -eq 'NONZERO')
if ($timed.Count -ne 1 -or !$timed[0].TimeLimitObserved -or
    $timed[0].ElapsedSeconds -ne 7200 -or $timed[0].SuppressedTriggers -ne 2) {
    throw 'Time-limit correlation failed'
}
$later = @($worker | Where-Object Outcome -eq 'ZERO')
if ($later.Count -ne 1 -or $later[0].TimeLimitObserved -or
    $later[0].SuppressedTriggers -ne 0 -or $later[0].ElapsedSeconds -ne 2) {
    throw 'A later completion inherited the previous run outcome'
}
$partial = @($worker | Where-Object Outcome -eq 'UNKNOWN')
if ($partial.Count -ne 2 -or @($partial | Where-Object TimeLimitObserved).Count -ne 1 -or
    @($partial | Where-Object SuppressedTriggers -eq 1).Count -ne 1 -or
    @($partial | Where-Object { $null -ne $_.ElapsedSeconds }).Count) {
    throw 'Partial or active instances were misclassified'
}
Write-Output '4 synthetic worker instances passed'

$watchdog = @(Get-TaskOutcomeHistory -Name 'Hermes_MCP_Watchdog' -WindowHours 4)
if ($watchdog.Count -ne 2 -or $watchdog[0].Outcome -ne 'UNKNOWN' -or
    $null -ne $watchdog[0].ActionResult -or $watchdog[1].Outcome -ne 'ZERO' -or
    $watchdog[1].ElapsedSeconds -ne 5) { throw 'Hourly window misclassified a boundary' }
Write-Output '2 hourly watchdog instances passed'

$scriptPath = Join-Path $PSScriptRoot 'task-outcome-history.ps1'
$weekly = @(& $scriptPath -TaskName 'Hermes Weekly E2E' -Days 7 | ConvertFrom-Json | ForEach-Object { $_ })
if ($LASTEXITCODE -ne 0 -or $weekly.Count -ne 1 -or $weekly[0].Outcome -ne 'NONZERO' -or
    $weekly[0].ActionResult -ne 1073807364) { throw 'Weekly result missing' }
$monitor = @(& $scriptPath -TaskName 'PC_Monitor' -Days 1 | ConvertFrom-Json | ForEach-Object { $_ })
if ($LASTEXITCODE -ne 2 -or $monitor.Count -ne 2 -or $monitor[0].ActionResult -ne 2147942401 -or
    $monitor[1].Outcome -ne 'UNKNOWN' -or $null -ne $monitor[1].ActionResult) { throw 'Open task confused with a failed action' }
Write-Output '3 end-to-end scheduler observations passed'
