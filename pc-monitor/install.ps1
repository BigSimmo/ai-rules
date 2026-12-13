<#
  Installs pc-monitor for Josh's Windows user (spec: docs/pc-monitor-connector-spec.md, Rollout step 2).
  - Copies the server and the two shared modules it uses (hardstops.mjs, patient-filter.mjs + sensitive-patterns.json)
    to %USERPROFILE%\.pc-monitor\app (not AppData: packaged apps see a private copy of AppData), so the running copy does not depend on a git checkout or branch.
  - Writes a hidden launcher (same pattern as the Codex hub) and registers the logon task PC_Monitor.
  - Starts it. The server makes its own DPAPI token on first start; this script never reads or prints it.
  Run again to update the app copy. -Uninstall removes the task (the state folder is kept).
#>
[CmdletBinding()]
param([switch]$Uninstall, [switch]$NoStart)
$ErrorActionPreference = 'Stop'
$TaskName = 'PC_Monitor'
$Repo = Split-Path -Parent $PSScriptRoot
$Base = Join-Path $env:USERPROFILE '.pc-monitor'
$App = Join-Path $Base 'app'
$Node = 'C:\Program Files\nodejs\node.exe'

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like "*$App*server.mjs*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  Write-Output "Removed task $TaskName."
  return
}

New-Item -ItemType Directory -Force -Path (Join-Path $App 'pc-monitor') | Out-Null
foreach ($f in 'hardstops.mjs', 'patient-filter.mjs', 'sensitive-patterns.json', 'cloud-intake.mjs') { Copy-Item (Join-Path $Repo $f) (Join-Path $App $f) -Force }
foreach ($f in 'approvals.mjs', 'phone-code.mjs', 'core.mjs', 'system.mjs', 'server.mjs', 'approve.mjs', 'programs.json', 'protected.json', 'connectors.json') {
  Copy-Item (Join-Path $PSScriptRoot $f) (Join-Path $App "pc-monitor\$f") -Force
}

$vbs = Join-Path $Base 'pc-monitor-launcher.vbs'
@"
Option Explicit
Dim sh, code
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "$App\pc-monitor"
code = sh.Run("cmd.exe /c """"$Node"" --max-old-space-size=96 ""$App\pc-monitor\server.mjs"" >> ""$Base\server.log"" 2>&1""", 0, True)
WScript.Quit code
"@ | Set-Content -Path $vbs -Encoding ASCII

$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "//B //Nologo `"$vbs`"" -WorkingDirectory (Join-Path $App 'pc-monitor')
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
# Priority 4 = normal. The default (7, below normal) starves pc-monitor and its PowerShell readings when the PC is busy.
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -Priority 4
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'pc-monitor MCP server (127.0.0.1:8752). See ai-rules docs/pc-monitor-connector-spec.md.' -Force | Out-Null

if (-not $NoStart) {
  Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like "*$App*server.mjs*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  # The task ignores a new start while the old instance is still winding down.
  foreach ($i in 1..20) { if ((Get-ScheduledTask -TaskName $TaskName).State -ne 'Running') { break }; Start-Sleep -Milliseconds 500 }
  Start-ScheduledTask -TaskName $TaskName
  $ok = $false
  foreach ($i in 1..120) { Start-Sleep -Milliseconds 500; try { $h = Invoke-RestMethod -Uri 'http://127.0.0.1:8752/health' -TimeoutSec 2; if ($h.ok -eq $true -and $h.name -eq 'pc-monitor') { $ok = $true; break } } catch {} }
  Write-Output ("Task $TaskName registered; server " + ($(if ($ok) { 'answering on 127.0.0.1:8752' } else { 'NOT answering yet' })))
} else {
  Write-Output "Task $TaskName registered (not started)."
}
# Closing a program needs the phone code (Josh, 12 Dec 2026). Only Josh can set it up, in a terminal he is using himself.
if (-not (Test-Path (Join-Path $Base 'phone-code.dpapi'))) {
  Write-Output "Closing programs stays refused until Josh sets up the phone code, once, in his own terminal: node `"$App\pc-monitor\phone-code.mjs`" --setup"
}
