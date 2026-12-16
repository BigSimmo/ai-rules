[CmdletBinding()]
param([switch]$Install)

$ErrorActionPreference = 'Stop'

$taskName = 'Josh AI weekly instruction refresh'
$perth = [TimeZoneInfo]::FindSystemTimeZoneById('W. Australia Standard Time')
if ((Get-TimeZone).Id -ne $perth.Id) {
    throw "Set the Windows time zone to $($perth.Id) before using this schedule."
}

# This launcher only starts Python. Prefer the stable Windows inbox path.
$powerShellPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
if (-not (Test-Path -LiteralPath $powerShellPath -PathType Leaf)) {
    $powerShellPath = (Get-Command pwsh.exe -CommandType Application).Source
}
$pythonPath = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$refreshPath = Join-Path $PSScriptRoot 'refresh.py'
$userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value

$now = [TimeZoneInfo]::ConvertTime([DateTimeOffset]::Now, $perth)
$today = [DateTimeOffset]::new($now.Date, $now.Offset)
$sunday = $today.AddDays((7 - [int]$now.DayOfWeek) % 7).AddHours(8)
if ($sunday -le $now) {
    $sunday = $sunday.AddDays(7)
}
$daily = $today.AddHours(8).AddMinutes(30)
if ($daily -le $now) {
    $daily = $daily.AddDays(1)
}
$hourly = $today.AddHours($now.Hour + 1)

$pythonArgument = $pythonPath.Replace("'", "''")
$refreshArgument = $refreshPath.Replace("'", "''")
$arguments = '-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "& ' +
    "'$pythonArgument' -B '$refreshArgument'; exit " + '$LASTEXITCODE"'
$networkQuery = '<QueryList><Query Id="0" Path="Microsoft-Windows-NetworkProfile/Operational"><Select Path="Microsoft-Windows-NetworkProfile/Operational">*[System[EventID=10000]]</Select></Query></QueryList>'
$commandXml = [Security.SecurityElement]::Escape($powerShellPath)
$argumentsXml = [Security.SecurityElement]::Escape($arguments)
$folderXml = [Security.SecurityElement]::Escape($PSScriptRoot)
$queryXml = [Security.SecurityElement]::Escape($networkQuery)

$definition = @"
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Weekly instruction refresh and catch-up. Refresh.py decides when work is due.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$($sunday.ToString('yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture))</StartBoundary>
      <ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><Sunday /></DaysOfWeek></ScheduleByWeek>
    </CalendarTrigger>
    <CalendarTrigger>
      <StartBoundary>$($daily.ToString('yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture))</StartBoundary>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
    <CalendarTrigger>
      <Repetition><Interval>PT1H</Interval><Duration>P1D</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <StartBoundary>$($hourly.ToString('yyyy-MM-ddTHH:mm:sszzz', [Globalization.CultureInfo]::InvariantCulture))</StartBoundary>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
    <LogonTrigger><UserId>$userSid</UserId></LogonTrigger>
    <EventTrigger><Subscription>$queryXml</Subscription></EventTrigger>
  </Triggers>
  <Principals>
    <Principal id="CurrentUser">
      <UserId>$userSid</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
  </Settings>
  <Actions Context="CurrentUser">
    <Exec>
      <Command>$commandXml</Command>
      <Arguments>$argumentsXml</Arguments>
      <WorkingDirectory>$folderXml</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

if (-not $Install) {
    return [pscustomobject]@{
        Mode = 'Preview'
        TaskName = $taskName
        TimeZone = $perth.Id
        Definition = $definition
    }
}

if (-not (Test-Path -LiteralPath $refreshPath -PathType Leaf)) {
    throw "Refresh script is missing: $refreshPath"
}
if (-not (Get-WinEvent -ListLog 'Microsoft-Windows-NetworkProfile/Operational').IsEnabled) {
    throw 'The Windows NetworkProfile event log must be enabled for the reconnect trigger.'
}

$scheduler = New-Object -ComObject 'Schedule.Service'
$scheduler.Connect()
$folder = $scheduler.GetFolder('\')
# TASK_CREATE (2) refuses a name collision. TASK_LOGON_INTERACTIVE_TOKEN (3) needs no password.
$null = $folder.RegisterTask($taskName, $definition, 2, $userSid, $null, 3, $null)
[pscustomobject]@{ Mode = 'Installed'; TaskName = $taskName; TimeZone = $perth.Id }
