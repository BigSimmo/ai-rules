$ErrorActionPreference = 'Stop'

function Assert-That($Condition, [string]$Description) {
    if (-not $Condition) {
        throw $Description
    }
}

$preview = & (Join-Path $PSScriptRoot 'schedule.ps1')
Assert-That ($preview.Mode -eq 'Preview') 'The default call must only preview.'
Assert-That ($preview.TaskName -eq 'Josh AI weekly instruction refresh') 'Unexpected registration name.'
Assert-That ($preview.TimeZone -eq 'W. Australia Standard Time') 'Expected Perth time.'

[xml]$xml = $preview.Definition
$task = $xml.Task
$triggers = $task.Triggers
$weekly = $triggers.CalendarTrigger[0]
$daily = $triggers.CalendarTrigger[1]
$hourly = $triggers.CalendarTrigger[2]
$weeklyStart = [DateTimeOffset]::ParseExact($weekly.StartBoundary, 'yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture)
$dailyStart = [DateTimeOffset]::ParseExact($daily.StartBoundary, 'yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture)
$hourlyStart = [DateTimeOffset]::ParseExact($hourly.StartBoundary, 'yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture)
Assert-That ($weeklyStart.DayOfWeek -eq 'Sunday' -and $weeklyStart.TimeOfDay -eq '08:00:00' -and $weeklyStart.Offset.TotalHours -eq 8) 'Weekly schedule must be Sunday 08:00 AWST.'
Assert-That ($null -ne $weekly.ScheduleByWeek.DaysOfWeek.SelectSingleNode('*[local-name()="Sunday"]') -and $weekly.ScheduleByWeek.WeeksInterval -eq '1') 'Expected a weekly Sunday trigger.'
Assert-That ($daily.ScheduleByDay.DaysInterval -eq '1' -and $dailyStart.TimeOfDay -eq '08:30:00' -and $dailyStart.Offset.TotalHours -eq 8) 'Expected a daily 08:30 AWST catch-up.'
Assert-That ($hourly.ScheduleByDay.DaysInterval -eq '1' -and $hourly.Repetition.Interval -eq 'PT1H' -and $hourly.Repetition.Duration -eq 'P1D') 'Expected a separate daily trigger repeating hourly.'
Assert-That ($hourlyStart.Minute -eq 0 -and $hourlyStart.Offset.TotalHours -eq 8 -and $hourly.Repetition.StopAtDurationEnd -eq 'false') 'Expected hourly AWST ticks without interrupting an active run.'

$principal = $task.Principals.Principal
Assert-That ($principal.LogonType -eq 'InteractiveToken' -and $principal.RunLevel -eq 'LeastPrivilege') 'Expected an unprivileged current-user task.'
Assert-That ($principal.UserId -eq [Security.Principal.WindowsIdentity]::GetCurrent().User.Value -and $triggers.LogonTrigger.UserId -eq $principal.UserId) 'The logon trigger and task must use the same current user.'
Assert-That ($triggers.EventTrigger.Subscription -match 'NetworkProfile/Operational' -and $triggers.EventTrigger.Subscription -match 'EventID=10000') 'Expected the network connection event.'
Assert-That ($task.Settings.StartWhenAvailable -eq 'true' -and $task.Settings.MultipleInstancesPolicy -eq 'IgnoreNew') 'Expected catch-up and overlap protection.'

$action = $task.Actions.Exec
$expectedPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not (Test-Path -LiteralPath $expectedPowerShell -PathType Leaf)) {
    $expectedPowerShell = (Get-Command pwsh.exe -CommandType Application).Source
}
$expectedPython = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source.Replace("'", "''")
$expectedRefresh = (Join-Path $PSScriptRoot 'refresh.py').Replace("'", "''")
$expectedArguments = '-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "& ' +
    "'$expectedPython' -B '$expectedRefresh'; exit " + '$LASTEXITCODE"'
Assert-That ($action.Command -eq $expectedPowerShell) 'Expected the stable Windows PowerShell launcher when available.'
Assert-That ($action.Arguments -ceq $expectedArguments -and $action.WorkingDirectory -eq $PSScriptRoot) 'Expected hidden non-interactive Python invocation with no refresh arguments.'

# Construct and parse an in-memory definition without registering or running a task.
$scheduler = New-Object -ComObject 'Schedule.Service'
$scheduler.Connect()
$definition = $scheduler.NewTask(0)
$definition.XmlText = $preview.Definition
Assert-That ($definition.Triggers.Count -eq 5 -and $definition.Actions.Count -eq 1) 'The native Task Scheduler parser rejected the expected trigger/action shape.'

'Schedule preview passed without registration.'
