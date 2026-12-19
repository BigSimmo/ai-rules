# Admin helper installer (Josh, 12 Dec 2026). Run ONCE in an elevated PowerShell (one UAC click):
#   powershell -ExecutionPolicy Bypass -File C:\Users\joshs\ai-rules\scripts\admin-broker\install-admin-broker.ps1
# Re-run after pulling changes to the helper (it re-copies the code). -Uninstall removes the task and the copied code.
# -NoChatApprovals: off switch; the broker then runs nothing (default: Josh approves in his Claude chat; the Telegram
#   /admin plugin was retired 13 Dec 2026).
# Auto mode is the default since 19 Dec 2026 (josh: "remove all the friction such as having to click yes on ... my PC"):
#   requests that pass the checks run without a chat yes; core commands (Defender, firewall, remote access, Tailscale,
#   Windows accounts, disks/boot/BitLocker/shadow copies) stay held for his yes. -NoAutoApprove writes the admin-only
#   off marker (auto-approve.off). -AutoApprove is still accepted and changes nothing. ESTOP still refuses everything.
#
# What it does:
#  1. Copies the helper code (admin-core.mjs, admin.mjs, run-broker.cmd, hardstops.mjs) and node.exe itself to
#     C:\ProgramData\AgentAdminBroker, writable only by Administrators and SYSTEM. The elevated task runs that copy, so an
#     agent editing the ai-rules repo or a user-writable node install cannot change what runs elevated.
#  2. Writes a fresh random key (never printed) on every run, only as the broker's own copy in
#     C:\ProgramData\AgentAdminBroker, which only Administrators and SYSTEM may read, so an unelevated process cannot
#     read, plant or swap the key the broker checks. The copy Josh's account could read
#     (%LOCALAPPDATA%\hermes\secrets\admin-approval.key, for the retired Telegram /admin plugin) is deleted: any agent
#     runs as Josh's account, and a script that builds the name some other way (node -e, python -c) gets past a
#     command-line pattern (#313 post-merge review, Josh 14 Dec 2026).
#  3. Creates the state folders under C:\ProgramData\AgentAdminBroker\state, owned by Administrators. Josh's account may
#     only add files to requests\ (a request filed in place cannot be rewritten, renamed or deleted), add and update
#     files in approvals\, and add, never delete, files in denials\; used\ and results\ are admin-only, so an agent
#     cannot reset the single-use markers, undo a refusal or fake a result. The rights are in admin-broker-acl.ps1
#     (tested by test-admin-broker-acl.ps1). The requests\ rights only raise the bar: a file moved or hard-linked in
#     keeps Josh's full control (#381 review). What makes the approved request the one that runs is the hash binding:
#     every approval records the request file's sha256 as shown and the broker refuses if the file no longer matches.
#  4. Registers the scheduled task "AgentAdminBroker" (highest privileges, runs only while Josh is logged on, every
#     minute) that runs `cmd.exe /d /c run-broker.cmd`. That wrapper clears NODE_OPTIONS and the other node/OpenSSL
#     loader variables an agent could set in Josh's user environment, then starts the copied node.exe by absolute path
#     (#313 review). Folder paths come from Windows' known-folder API, never from environment variables.
#  5. -PaperclipTokenFile <path> (F230, Josh 19 Dec 2026): stores a Paperclip read token as paperclip-read.token next to
#     the code, admin-only like the key, so the broker can fetch Josh's [JOSH-APPROVAL v1] comment itself before it runs
#     a held command. Without it, held commands never run (fail closed); everything else is unchanged. Delete the source
#     file afterwards; the token's home is 1Password. A re-run without the switch keeps the stored token.
[CmdletBinding()]
param([switch]$Uninstall, [switch]$NoChatApprovals, [switch]$AutoApprove, [switch]$NoAutoApprove, [string]$PaperclipTokenFile)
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
$legacyUserKeyFile = Join-Path $hermes 'secrets\admin-approval.key'   # retired /admin plugin's copy; deleted below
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

# Auto mode off marker: admin-only, so an agent cannot remove it. Written before anything else, so a re-run with
# -NoAutoApprove switches auto mode off even if a later step fails. The old on-marker is no longer read.
$autoMarker = Join-Path $install 'auto-approve.on'
$autoOffMarker = Join-Path $install 'auto-approve.off'
if (Test-Path -LiteralPath $autoMarker) { Remove-Item -LiteralPath $autoMarker -Force }
if ($NoAutoApprove) { New-Item -ItemType Directory -Force -Path $install | Out-Null; Set-Content -LiteralPath $autoOffMarker -Value 'auto mode off (install-admin-broker.ps1 -NoAutoApprove)' -Encoding ascii }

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

# Auto mode (default ON since 19 Dec 2026). -NoAutoApprove keeps the off marker written above.
if ($NoAutoApprove) { Write-Host 'Auto mode OFF: every admin request waits for your yes.' }
else { Remove-Item -LiteralPath $autoOffMarker -Force -ErrorAction SilentlyContinue; Write-Host 'Auto mode ON: checked admin requests run without a chat yes; held core ones (Defender, firewall, remote access, Tailscale, accounts, disks) still ask you.' }

# 2. Key file (never printed). Always write a fresh key and reset its ACL, so a key file someone else created or could read
#    is never trusted. The key is written into a new file inside an admin-only staging folder and then moved into place,
#    so it is never readable under the install folder's inherited (Josh-readable) permissions, not even for a moment, and
#    a handle someone opened on the old file never sees the new key.
function Write-KeyFile([string]$path, [string]$value) {
  $adminOnly = { param($sec, $inherit)
    $sec.SetAccessRuleProtection($true, $false)
    foreach ($who in 'NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators') {
      $sec.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($who, 'FullControl', $inherit, 'None', 'Allow')))
    }
    $sec }
  $stage = Join-Path (Split-Path $path) ('.key-stage-' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $stage | Out-Null
  Set-Acl -LiteralPath $stage -AclObject (& $adminOnly (New-Object Security.AccessControl.DirectorySecurity) 'ContainerInherit,ObjectInherit')
  $staged = Join-Path $stage 'key'
  [IO.File]::WriteAllText($staged, $value)   # inherits the staging folder's admin-only permissions
  if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
  Move-Item -LiteralPath $staged -Destination $path
  Set-Acl -LiteralPath $path -AclObject (& $adminOnly (New-Object Security.AccessControl.FileSecurity) 'None')
  Remove-Item -LiteralPath $stage -Force
}
$bytes = New-Object byte[] 32
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$keyValue = ($bytes | ForEach-Object { $_.ToString('x2') }) -join ''
Write-KeyFile $brokerKeyFile $keyValue   # elevated broker only (Administrators, SYSTEM)
$keyValue = $null
# No copy for Josh's account any more (the /admin plugin that used it was retired 13 Dec 2026); remove an old one.
if (Test-Path -LiteralPath $legacyUserKeyFile) { Remove-Item -LiteralPath $legacyUserKeyFile -Force; Write-Host 'Removed the old user-readable admin key copy.' }
Write-Host 'Wrote a fresh approval key (not shown) for the broker only (Administrators and SYSTEM), and reset its permissions.'
# 5. Paperclip read token for held-command approvals (F230). Same admin-only staging as the key; never printed.
if ($PaperclipTokenFile) {
  $tok = ([IO.File]::ReadAllText((Resolve-Path -LiteralPath $PaperclipTokenFile).Path)).Trim()
  if (-not $tok) { throw "PaperclipTokenFile $PaperclipTokenFile is empty." }
  Write-KeyFile (Join-Path $install 'paperclip-read.token') $tok
  $tok = $null
  Write-Host 'Stored the Paperclip read token (not shown) for the broker only. Delete the source file now; 1Password keeps the original.'
} elseif (-not (Test-Path -LiteralPath (Join-Path $install 'paperclip-read.token'))) {
  Write-Host 'No Paperclip read token: held commands (Defender, firewall, accounts, remote access, Tailscale, disks) cannot run until you re-run with -PaperclipTokenFile.'
}

# 3. State folders. The whole tree is admin-owned and admin-written (set by Set-AdminOnlyWrite on $install above and
#    re-applied here); Josh's account then gets narrow extra rights on three children only.
foreach ($d in 'requests', 'approvals', 'denials', 'used', 'results') { New-Item -ItemType Directory -Force -Path (Join-Path $broker $d) | Out-Null }
Set-AdminOnlyWrite $broker $true
. (Join-Path $PSScriptRoot 'admin-broker-acl.ps1')
foreach ($d in 'requests', 'approvals', 'denials', 'used', 'results') {
  $p = Join-Path $broker $d
  Set-AdminOnlyWrite $p $true
  $acl = Get-Acl -LiteralPath $p
  # OWNER RIGHTS limits the files Josh's account creates to the rights below, so it cannot later grant itself delete.
  $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier('S-1-3-4')), 'ReadAndExecute', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
  Add-RequesterRules -Acl $acl -Identity $user -Name $d   # requests\ create-only, approvals\ add/update, denials\ add-only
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
Write-Host 'Ordinary admin requests run automatically. Held ones run only after your yes is recorded on the Paperclip task by your chat (admin.mjs approve-paperclip); the broker checks it itself.'
