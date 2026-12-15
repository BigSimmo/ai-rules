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
if (($r | ConvertTo-Json) -match 'sample|first|second') { throw 'Unexpected metadata' }
Write-Output '12 synthetic outcomes passed'
