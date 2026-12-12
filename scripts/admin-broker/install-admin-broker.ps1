# Admin helper installer (Josh, 12 Dec 2026). Run ONCE in an elevated PowerShell (one UAC click):
#   powershell -ExecutionPolicy Bypass -File C:\Users\joshs\ai-rules\scripts\admin-broker\install-admin-broker.ps1
# Re-run after pulling changes to the helper (it re-copies the code). -Uninstall removes the task and the copied code.
#
# What it does:
#  1. Copies the helper code (admin-core.mjs, admin.mjs, hardstops.mjs) to C:\ProgramData\AgentAdminBroker, writable only by
#     Administrators and SYSTEM. The elevated task runs that copy, so an agent editing the ai-rules repo cannot change
#     what runs elevated.
#  2. Writes a fresh %LOCALAPPDATA%\hermes\secrets\admin-approval.key (random, never printed) on every run. Only Josh's
#     account and SYSTEM can read it; the hardstops refuse agent tool calls that name it.
#  3. Creates the state folders under C:\ProgramData\AgentAdminBroker\state, owned by Administrators. Josh's account may
#     only add files to requests\ and approvals\ (and add, never delete, files in denials\); used\ and results\ are
#     admin-only, so an agent cannot reset the single-use markers, undo a refusal or fake a result.
#  4. Registers the scheduled task "AgentAdminBroker" (highest privileges, runs only while Josh is logged on, every
#     minute) that runs `admin.mjs run-approved`.
[CmdletBinding()]
param([switch]$Uninstall)
$ErrorActionPreference = 'Stop'

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Run this from an elevated PowerShell (Run as administrator).'
}

$taskName = 'AgentAdminBroker'
$install = Join-Path $env:ProgramData 'AgentAdminBroker'
$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$hermes = Join-Path $env:LOCALAPPDATA 'hermes'
$broker = Join-Path $install 'state'
$keyFile = Join-Path $hermes 'secrets\admin-approval.key'
$user = "$env:USERDOMAIN\$env:USERNAME"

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

# 1. Code copy, admin-only write.
New-Item -ItemType Directory -Force -Path (Join-Path $install 'scripts\admin-broker') | Out-Null
Copy-Item -LiteralPath (Join-Path $repo 'hardstops.mjs') -Destination $install -Force
Copy-Item -LiteralPath (Join-Path $repo 'scripts\admin-broker\admin-core.mjs') -Destination (Join-Path $install 'scripts\admin-broker') -Force
Copy-Item -LiteralPath (Join-Path $repo 'scripts\admin-broker\admin.mjs') -Destination (Join-Path $install 'scripts\admin-broker') -Force
Set-AdminOnlyWrite $install $true

# 2. Key file (never printed).
New-Item -ItemType Directory -Force -Path (Split-Path $keyFile) | Out-Null
# Always write a fresh key and reset its ACL, so a key file someone else created or could read is never trusted.
# (A waiting approval signed with the old key simply stops verifying; Josh can /admin yes it again.)
if ($true) {
  $bytes = New-Object byte[] 32
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  [IO.File]::WriteAllText($keyFile, (($bytes | ForEach-Object { $_.ToString('x2') }) -join ''))
  $kacl = New-Object Security.AccessControl.FileSecurity
  $kacl.SetAccessRuleProtection($true, $false)
  $kacl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($user, 'Read', 'Allow')))
  $kacl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule('NT AUTHORITY\SYSTEM', 'FullControl', 'Allow')))
  $kacl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule('BUILTIN\Administrators', 'FullControl', 'Allow')))
  Set-Acl -LiteralPath $keyFile -AclObject $kacl
  Write-Host 'Wrote a fresh approval key file (not shown) and reset its permissions.'
}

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

# 4. Scheduled task: highest privileges, only while Josh is logged on (no stored password), every minute.
$node = (Get-Command node -ErrorAction Stop).Source
$action = New-ScheduledTaskAction -Execute $node -Argument ('"{0}" run-approved' -f (Join-Path $install 'scripts\admin-broker\admin.mjs')) -WorkingDirectory $install
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -StartWhenAvailable -Hidden
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $taskPrincipal -Settings $settings -Force | Out-Null
Write-Host "Installed $taskName (runs approved admin requests every minute while you are logged on)."
Write-Host 'Next: copy plugins\hermes\admin-approve to %LOCALAPPDATA%\hermes\plugins, add admin-approve to plugins.enabled, and make sure JOSH_TELEGRAM_ID (your Telegram user id) is set for the Hermes gateway; /admin refuses everyone until it is.'
