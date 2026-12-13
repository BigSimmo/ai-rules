# Admin helper installer (Josh, 12 Dec 2026). Run ONCE in an elevated PowerShell (one UAC click):
#   powershell -ExecutionPolicy Bypass -File C:\Users\joshs\ai-rules\scripts\admin-broker\install-admin-broker.ps1
# Re-run after pulling changes to the helper (it re-copies the code). -Uninstall removes the task and the copied code.
# -NoChatApprovals: off switch; the broker then runs nothing (default: Josh approves in his Claude chat; the Telegram
#   /admin plugin was retired 13 Dec 2026).
# -AutoApprove: auto mode (Josh, 13 Dec 2026, "maximal and full control"): requests that pass the checks run without a
#   chat yes; commands that switch off Windows security, change accounts, touch disks/boot or open remote access stay
#   held for his yes. Re-running without -AutoApprove switches auto mode off. ESTOP still refuses everything.
#
# What it does:
#  1. Copies the helper code (admin-core.mjs, admin.mjs, run-broker.cmd, hardstops.mjs) and node.exe itself to
#     C:\ProgramData\AgentAdminBroker, writable only by Administrators and SYSTEM. The elevated task runs that copy, so an
#     agent editing the ai-rules repo or a user-writable node install cannot change what runs elevated.
#  2. Writes a fresh random key (never printed) on every run, twice: %LOCALAPPDATA%\hermes\secrets\admin-approval.key for
#     the Hermes /admin plugin (Josh's account and SYSTEM may read it; the hardstops refuse agent tool calls that name
#     it or reach it by wildcard), and the broker's own copy in C:\ProgramData\AgentAdminBroker, which only
#     Administrators and SYSTEM may read, so an unelevated process cannot plant or swap the key the broker checks.
#  3. Creates the state folders under C:\ProgramData\AgentAdminBroker\state, owned by Administrators. Josh's account may
#     only add files to requests\ and approvals\ (and add, never delete, files in denials\); used\ and results\ are
#     admin-only, so an agent cannot reset the single-use markers, undo a refusal or fake a result.
#  4. Registers the scheduled task "AgentAdminBroker" (highest privileges, runs only while Josh is logged on, every
#     minute) that runs `cmd.exe /d /c run-broker.cmd`. That wrapper clears NODE_OPTIONS and the other node/OpenSSL
#     loader variables an agent could set in Josh's user environment, then starts the copied node.exe by absolute path
#     (#313 review). Folder paths come from Windows' known-folder API, never from environment variables.
[CmdletBinding()]
param([switch]$Uninstall, [switch]$NoChatApprovals, [switch]$AutoApprove)
$ErrorActionPreference = 'Stop'

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Run this from an elevated PowerShell (Run as administrator).'
}

$taskName = 'AgentAdminBroker'
# Known folders and the account name come from Windows APIs, not from environment variables an agent could set.
$install = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'AgentAdminBroker'
$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$hermes = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'hermes'
$broker = Join-Path $install 'state'
$keyFile = Join-Path $hermes 'secrets\admin-approval.key'
$brokerKeyFile = Join-Path $install 'admin-approval.key'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
  if (Test-Path $install) { Remove-Item -LiteralPath $install -Recurse -Force }
  Write-Host "Removed task $taskName and $install (code, requests, results and log). The key file was left in place."
  return
}

function Set-AdminOnlyWrite([string]$path, [bool]$userRead) {
  $acl = New-Object Security.AccessControl.DirectorySecurity
  $acl.SetAccessRuleProtection($true, $false)
  $inherit = 'ContainerInherit,ObjectInherit'
  $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule('BUILTIN\Administrators', 'FullControl', $inherit, 'None', 'Allow')))
  $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule('NT AUTHORITY\SYSTEM', 'FullControl', $inherit, 'None', 'Allow')))
  if ($userRead) {
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($user, 'ReadAndExecute', $inherit, 'None', 'Allow')))
  }
  Set-Acl -LiteralPath $path -AclObject $acl
}

# Auto mode marker: admin-only, so an agent cannot switch it on; ESTOP or a re-run without -AutoApprove switches it off.
# Removed before anything else, so a re-run without -AutoApprove switches it off even if a later step fails.
$autoMarker = Join-Path $install 'auto-approve.on'
if (Test-Path -LiteralPath $autoMarker) { Remove-Item -LiteralPath $autoMarker -Force }

# 1. Code copy (and node.exe, so a user-writable node install or a DLL planted beside it never runs elevated), admin-only write.
$nodeSrc = (Get-Command node -CommandType Application -ErrorAction Stop | Where-Object { $_.Source -like '*.exe' } | Select-Object -First 1).Source
if (-not $nodeSrc) { throw 'node.exe was not found on PATH.' }
New-Item -ItemType Directory -Force -Path (Join-Path $install 'scripts\admin-broker') | Out-Null
Copy-Item -LiteralPath $nodeSrc -Destination (Join-Path $install 'node.exe') -Force
Copy-Item -LiteralPath (Join-Path $repo 'hardstops.mjs') -Destination $install -Force
Copy-Item -LiteralPath (Join-Path $repo 'scripts\admin-broker\run-broker.cmd') -Destination $install -Force
Copy-Item -LiteralPath (Join-Path $repo 'scripts\admin-broker\admin-core.mjs') -Destination (Join-Path $install 'scripts\admin-broker') -Force
Copy-Item -LiteralPath (Join-Path $repo 'scripts\admin-broker\admin.mjs') -Destination (Join-Path $install 'scripts\admin-broker') -Force
Set-AdminOnlyWrite $install $true

# Chat approvals (Josh, 12 Dec 2026: no Telegram confirmations for any agent). The marker is admin-only, so an agent
# cannot switch them on or off; -NoChatApprovals leaves it out and the broker approves nothing.
$chatMarker = Join-Path $install 'chat-approvals.on'
if ($NoChatApprovals) { Remove-Item -LiteralPath $chatMarker -Force -ErrorAction SilentlyContinue; Write-Host 'Chat approvals OFF: the broker approves nothing until you re-run without -NoChatApprovals.' }
else { Set-Content -LiteralPath $chatMarker -Value 'Josh, 12 Dec 2026: approvals from the chat Josh is using' -Encoding ascii; Write-Host 'Chat approvals ON: Josh approves in his Claude chat.' }

# Auto mode marker: admin-only, so an agent cannot switch it on; ESTOP or a re-run without -AutoApprove switches it off.
if ($AutoApprove) { Set-Content -LiteralPath $autoMarker -Value 'Josh, 13 Dec 2026: maximal and full control; vital set and hold list still apply' -Encoding ascii; Write-Host 'Auto mode ON: checked admin requests run without a chat yes; held ones (security off, accounts, disks, remote access, restart) still ask you.' }
else { Write-Host 'Auto mode OFF: every admin request waits for your yes.' }

# 2. Key files (never printed).
New-Item -ItemType Directory -Force -Path (Split-Path $keyFile) | Out-Null
# Always write a fresh key and reset its ACL, so a key file someone else created or could read is never trusted.
# (A waiting approval signed with the old key simply stops verifying; Josh can /admin yes it again.)
function Write-KeyFile([string]$path, [string]$value, [bool]$userRead) {
  [IO.File]::WriteAllText($path, $value)
  $kacl = New-Object Security.AccessControl.FileSecurity
  $kacl.SetAccessRuleProtection($true, $false)
  if ($userRead) { $kacl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($user, 'Read', 'Allow'))) }
  $kacl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule('NT AUTHORITY\SYSTEM', 'FullControl', 'Allow')))
  $kacl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule('BUILTIN\Administrators', 'FullControl', 'Allow')))
  Set-Acl -LiteralPath $path -AclObject $kacl
}
$bytes = New-Object byte[] 32
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$keyValue = ($bytes | ForEach-Object { $_.ToString('x2') }) -join ''
Write-KeyFile $keyFile $keyValue $true          # Hermes /admin plugin (Josh's account)
Write-KeyFile $brokerKeyFile $keyValue $false   # elevated broker only (Administrators, SYSTEM)
$keyValue = $null
Write-Host 'Wrote a fresh approval key (not shown) for the /admin plugin and the broker, and reset their permissions.'

# 3. State folders. The whole tree is admin-owned and admin-written (set by Set-AdminOnlyWrite on $install above and
#    re-applied here); Josh's account then gets narrow extra rights on three children only.
foreach ($d in 'requests', 'approvals', 'denials', 'used', 'results') { New-Item -ItemType Directory -Force -Path (Join-Path $broker $d) | Out-Null }
Set-AdminOnlyWrite $broker $true
foreach ($d in 'requests', 'approvals', 'denials', 'used', 'results') {
  $p = Join-Path $broker $d
  Set-AdminOnlyWrite $p $true
  $acl = Get-Acl -LiteralPath $p
  # OWNER RIGHTS limits the files Josh's account creates to the rights below, so it cannot later grant itself delete.
  $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier('S-1-3-4')), 'ReadAndExecute', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
  if ($d -in 'requests', 'approvals') {
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($user, 'Modify', 'ContainerInherit,ObjectInherit', 'InheritOnly', 'Allow')))
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($user, 'CreateFiles, AppendData, ReadAndExecute', 'None', 'None', 'Allow')))
  } elseif ($d -eq 'denials') {
    # Add-only: create a refusal marker, never delete or rewrite one.
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($user, 'CreateFiles, ReadAndExecute', 'None', 'None', 'Allow')))
  }
  Set-Acl -LiteralPath $p -AclObject $acl
}

# 4. Scheduled task: highest privileges, only while Josh is logged on (no stored password), every minute. It starts
#    cmd.exe by absolute path with /d (no AutoRun); run-broker.cmd clears the node loader variables, then runs the
#    copied node.exe. Never point the action at node directly: NODE_OPTIONS from Josh's user environment would load
#    an agent's file into the elevated process before admin.mjs runs (#313 review).
$cmdExe = Join-Path ([Environment]::SystemDirectory) 'cmd.exe'
$action = New-ScheduledTaskAction -Execute $cmdExe -Argument ('/d /s /c ""{0}""' -f (Join-Path $install 'run-broker.cmd')) -WorkingDirectory $install
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
# The PC is a laptop: without these, Windows skips or stops runs while unplugged (13 Dec 2026). (0x800710E0 in the task
# history is only a skipped start while the previous run is still going: MultipleInstances IgnoreNew, harmless.)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -StartWhenAvailable -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $taskPrincipal -Settings $settings -Force | Out-Null
Write-Host "Installed $taskName (runs approved admin requests every minute while you are logged on)."
Write-Host 'Agents now ask you in your Claude chat and record your yes (admin.mjs approve-in-chat).'
