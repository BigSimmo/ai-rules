# Reconstruct scheduled action outcomes from local event metadata only.
# An action finishing with zero does not establish downstream delivery.
[CmdletBinding()]
param(
    [ValidateSet('Estate_Nightly_Route_Canary','Josh AI rules daily check',
        'Estate daily watch','Estate_Monthly_Stress_Drill','Estate_MCP_Auth_Watch')]
    [string]$TaskName = 'Estate_Nightly_Route_Canary',
    [ValidateRange(1,14)][int]$Days = 7
)
$ErrorActionPreference = 'Stop'

function ConvertTo-TaskOutcome {
    param([object[]]$Rows)
    foreach ($row in $Rows) {
        if ([string]::IsNullOrWhiteSpace($row.Instance)) {
            [pscustomobject]@{ Start = $null; Finish = $null; ActionResult = $null; Outcome = 'UNKNOWN' }
        }
    }
    foreach ($run in ($Rows | Where-Object { ![string]::IsNullOrWhiteSpace($_.Instance) } | Group-Object Instance)) {
        $starts = @($run.Group | Where-Object Event -eq 200)
        $ends = @($run.Group | Where-Object Event -eq 201)
        $status = 'UNKNOWN'
        $code = $null
        if ($run.Name -and $starts.Count -eq 1 -and $ends.Count -eq 1 -and
            ![string]::IsNullOrWhiteSpace($starts[0].Action) -and
            $starts[0].Action -ceq $ends[0].Action -and
            $ends[0].At -ge $starts[0].At -and
            ([string]$ends[0].Code) -match '^[0-9]+$') {
            [uint32]$value = 0
            if ([uint32]::TryParse([string]$ends[0].Code, [ref]$value)) {
                $code = $value
                $status = if ($value -eq 0) { 'ZERO' } else { 'NONZERO' }
            }
        }
        $startTime = $null
        $finishTime = $null
        if ($starts.Count -eq 1) { $startTime = $starts[0].At.ToString('o') }
        if ($ends.Count -eq 1) { $finishTime = $ends[0].At.ToString('o') }
        [pscustomobject]@{
            Start = $startTime
            Finish = $finishTime
            ActionResult = $code
            Outcome = $status
        }
    }
}

function Get-TaskOutcomeHistory {
    param([string]$Name, [int]$Window)
    $ms = [int64]$Window * 86400000
    $query = "*[System[(EventID=200 or EventID=201) and TimeCreated[timediff(@SystemTime) <= $ms]]] and *[EventData[Data[@Name='TaskName']='\$Name']]"
    $rows = foreach ($item in Get-WinEvent -LogName 'Microsoft-Windows-TaskScheduler/Operational' -FilterXPath $query -ErrorAction Stop) {
        $fields = ([xml]$item.ToXml()).Event.EventData.Data
        [pscustomobject]@{
            Instance = ($fields | Where-Object Name -eq 'TaskInstanceId').'#text'
            Action = ($fields | Where-Object Name -eq 'ActionName').'#text'
            Event = $item.Id
            At = $item.TimeCreated
            Code = ($fields | Where-Object Name -eq 'ResultCode').'#text'
        }
    }
    ConvertTo-TaskOutcome -Rows @($rows) | Sort-Object @{Expression={ if ($_.Start) { $_.Start } else { $_.Finish } }}
}

if ($MyInvocation.InvocationName -ne '.') {
    try {
        $result = @(Get-TaskOutcomeHistory -Name $TaskName -Window $Days)
        if (!$result.Count) { throw 'No data' }
        ConvertTo-Json -InputObject $result -Compress
        if ($result.Outcome -contains 'UNKNOWN') { exit 2 }
        # Exit 0 means the query succeeded, not that every action passed.
        exit 0
    } catch {
        Write-Output '[{"Outcome":"UNKNOWN","ActionResult":null}]'
        exit 2
    }
}
