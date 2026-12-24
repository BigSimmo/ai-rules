<#
.SYNOPSIS
  Installs, checks or removes Dot's PC door: a local MCP server that runs as the separate,
  non-admin Windows account "dot-agent", so Windows itself keeps Dot out of Josh's profile,
  mail and clinical folders.

.DESCRIPTION
  Run from an elevated PowerShell (Run as administrator) in the ai-rules checkout:

    .\dot-pc-door\setup-dot-account.ps1 -Mode Install -WorkFolders 'D:\Worktrees'
    .\dot-pc-door\setup-dot-account.ps1 -Mode Verify
    .\dot-pc-door\setup-dot-account.ps1 -Mode Uninstall

  Install is safe to run again. It never prints the account password (random, used once to
  register the task, then forgotten) or the door token (kept in an admin-only file that the
  dot-agent account can read).

  What it sets up:
    * Local user dot-agent: standard user, not an administrator, hidden from the sign-in
      screen, denied interactive, remote-desktop and network sign-in, allowed to run as a
      scheduled task only.
    * C:\ProgramData\dot-pc-door\app    server.py and the shared guards (admins write, Dot reads).
    * C:\ProgramData\dot-pc-door\state  Dot's audit log and scratch (Dot writes).
    * C:\ProgramData\dot-pc-door\estop-mirror  a copy of Josh's fleet ESTOP, refreshed every
      5 seconds by a SYSTEM task; the door refuses every tool if the copy is over 3 minutes old.
    * Task "Dot PC Door" (runs server.py as dot-agent at start-up on 127.0.0.1:<Port>).
    * Task "Dot PC Door ESTOP Mirror" (runs as SYSTEM).
    * -WorkFolders get Modify for dot-agent. -ProtectedPaths, and any folder near a drive root
      whose name looks clinical or mail-related, get an explicit Deny for dot-agent.
    * -ProfileAccess Everyday (the default, Josh 12 Dec 2026): dot-agent may list the top of
      Josh's profile and gets Modify on his everyday folders (Documents, Desktop, Downloads,
      Pictures, Videos, Music, plus -ProfileFolders). It never gets AppData (browser sign-ins,
      saved passwords, raw Outlook files, app tokens, Hermes), .ssh, 1Password, cloud CLI
      logins or agent settings: those get an explicit Deny, and so does any folder inside the
      everyday folders whose name looks clinical, mail-related or secret.
      -ProfileAccess None keeps the whole profile closed, as a standard user's would be.
  Mail is not opened here: Dot reads mail through the Josh Personal MCP gateway's mail tools
  (josh-private scope), with WA Health draft-only and patient masking.

  Off switches: create C:\ProgramData\dot-pc-door\app\DISABLED (Dot cannot remove it), or
  Disable-ScheduledTask 'Dot PC Door', or set the fleet ESTOP as usual.
#>
[CmdletBinding()]
param(
    [ValidateSet('Install', 'Verify', 'Uninstall')]
    [string]$Mode = 'Install',
    [string[]]$WorkFolders = @(),
    [string[]]$ProtectedPaths = @(),
    [ValidateSet('Everyday', 'None')]
    [string]$ProfileAccess = 'Everyday',
    [string[]]$ProfileFolders = @(),
    [string]$PythonExe = '',
    [int]$Port = 8750,
    [switch]$NoAutoProtect
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$Account     = 'dot-agent'
$Root        = Join-Path $env:ProgramData 'dot-pc-door'
$App         = Join-Path $Root 'app'
$State       = Join-Path $Root 'state'
$Mirror      = Join-Path $Root 'estop-mirror'
$TokenFile   = Join-Path $Root 'token'
$RecordFile  = Join-Path $Root 'install-record.json'
$MirrorPs1   = Join-Path $Root 'estop-mirror.ps1'
$DoorTask    = 'Dot PC Door'
$MirrorTask  = 'Dot PC Door ESTOP Mirror'
$SweepTask   = 'Dot PC Door Protected Sweep'
$SweepState  = Join-Path $Root 'sweep'
$SweepBeat   = Join-Path $Mirror 'sweep-heartbeat'
$AlertTask   = 'Dot PC Door Sweep Alert'
$AlertState  = Join-Path $env:LOCALAPPDATA 'dot-pc-door\sweep-alert-state'
$NotifyJosh  = Join-Path $env:LOCALAPPDATA 'hermes\pc-control\notify-josh.ps1'
$RepoRoot    = Split-Path -Parent $PSScriptRoot
$JoshProfile = $env:USERPROFILE
if ($env:HERMES_ESTOP_PATH) { $JoshEstop = $env:HERMES_ESTOP_PATH } else { $JoshEstop = Join-Path $env:LOCALAPPDATA 'hermes\ESTOP' }
$SidSystem = 'S-1-5-18'
$SidAdmins = 'S-1-5-32-544'
$SidUsers  = 'S-1-5-32-545'
$AutoProtectPattern = '(?i)clinic|patient|wa ?health|health ?wa|outlook|mail.?archive'
$SecretFilePatterns = @('*.pem', '*.key', '*.pfx', '*.p12', '*.kdbx', '*.ppk', 'id_rsa*', 'id_ed25519*', 'id_ecdsa*', '*.opvault', '.env', '.env.*')
$SecretNamePattern  = '(?i)^\.ssh$|^\.gnupg$|^\.aws$|^\.azure$|^\.kube$|^\.docker$|^\.config$|^\.claude|^\.codex$|^\.gemini$|^\.grok$|^\.hermes|^\.wrangler$|^\.cloudflared$|^\.openclaw|^\.agentvault|1password|keepass|bitwarden|secret|password|credential|private.?key|vault'
# Profile items Dot never gets, whatever else is granted (explicit Deny beats any later grant).
$ProfileNeverNames = @('AppData', '.ssh', '.gnupg', '.aws', '.azure', '.kube', '.docker', '.config', '.claude', '.codex',
    '.gemini', '.grok', '.hermes', '.wrangler', '.cloudflared', '.openclaw', '.agentvault', '.git-credentials', '.npmrc',
    '.pypirc', '.netrc', '_netrc', 'NTUSER.DAT', 'OneDrive')

function Say([string]$Text) { Write-Host $Text }
function Pass([string]$Text) { Write-Host "PASS  $Text" -ForegroundColor Green }
function Fail([string]$Text) { Write-Host "FAIL  $Text" -ForegroundColor Red; $script:Failures++ }
$script:Failures = 0

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this from PowerShell opened with "Run as administrator".'
    }
}

function New-RandomSecret([int]$Bytes) {
    $buf = New-Object byte[] $Bytes
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($buf); $rng.Dispose()
    return ([Convert]::ToBase64String($buf)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Get-AccountSid {
    $u = Get-LocalUser -Name $Account -ErrorAction SilentlyContinue
    if ($u) { return $u.SID.Value } else { return $null }
}

function Resolve-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    if ($PythonExe) { $candidates.Add($PythonExe) }
    foreach ($d in @("$env:ProgramFiles", "${env:ProgramFiles(x86)}")) {
        if ($d -and (Test-Path $d)) {
            Get-ChildItem -Path $d -Filter 'Python3*' -Directory -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending | ForEach-Object { $candidates.Add((Join-Path $_.FullName 'python.exe')) }
        }
    }
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { try { $candidates.Add((& $py.Source -3 -c 'import sys;print(sys.executable)').Trim()) } catch { } }
    $pc = Get-Command python -ErrorAction SilentlyContinue
    if ($pc) { $candidates.Add($pc.Source) }
    $usersRoot = Join-Path $env:SystemDrive 'Users'
    foreach ($c in $candidates) {
        if (-not $c -or -not (Test-Path $c)) { continue }
        $full = (Resolve-Path $c).Path
        if ($full -like "$usersRoot\*" -or $full -like '*\WindowsApps\*') { continue }
        return $full
    }
    throw ("No Python installed for all users was found. dot-agent cannot run a Python that lives inside your own profile. " +
           "Install one for all users, for example: winget install Python.Python.3.12 --scope machine, then run Install again.")
}

function Set-UserRight([string]$Right, [string]$Sid, [switch]$Remove) {
    $dir = Join-Path $env:TEMP ('dotdoor-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $dir | Out-Null
    try {
        $export = Join-Path $dir 'export.inf'
        secedit /export /cfg $export /areas USER_RIGHTS | Out-Null
        $line = Get-Content $export | Where-Object { $_ -match "^$Right\s*=" } | Select-Object -First 1
        $vals = @()
        if ($line) { $vals = @((($line -split '=', 2)[1]).Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
        $entry = "*$Sid"
        if ($Remove) { $vals = @($vals | Where-Object { $_ -ne $entry }) }
        elseif ($vals -notcontains $entry) { $vals += $entry }
        else { return }
        $inf = Join-Path $dir 'apply.inf'
        $body = "[Unicode]`r`nUnicode=yes`r`n[Version]`r`nsignature=`"`$CHICAGO`$`"`r`nRevision=1`r`n[Privilege Rights]`r`n$Right = $($vals -join ',')`r`n"
        Set-Content -Path $inf -Value $body -Encoding Unicode
        secedit /configure /db (Join-Path $dir 'apply.sdb') /cfg $inf /areas USER_RIGHTS /quiet | Out-Null
    } finally {
        Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
    }
}

function Invoke-Icacls([string[]]$IcaclsArgs) {
    $target = $IcaclsArgs[0]
    if ($target -and -not (Test-Path -LiteralPath $target)) {
        # Only skip when the folder it lived in is still reachable, so an offline drive or share
        # fails closed instead of silently losing a grant or deny.
        $parent = Split-Path -Parent $target
        if ($parent -and (Test-Path -LiteralPath $parent -PathType Container)) {
            Say "Skipped $target, because it no longer exists (moved or deleted while setup ran)."
            return
        }
        throw "Cannot reach $target or the folder it is in; stopping so no permission is silently skipped."
    }
    $out = & icacls.exe @IcaclsArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        # A long recursive run can meet files that are moved or deleted part-way through.
        # Those are warnings, not failures: a file that is gone needs no permission.
        $bad = @($out | Where-Object { $_ -match ':\s' -and $_ -notmatch '(?i)^\s*processed (file|dir)|cannot find the (file|path) specified|Successfully processed' })
        if ($bad.Count -eq 0 -and ($out -join ' ') -match '(?i)cannot find the (file|path) specified') {
            Say "Some files under $target were moved or deleted while setup ran; they were skipped."
            return
        }
        throw "icacls failed for ${target}: $out"
    }
}

function Read-Record {
    if (Test-Path $RecordFile) { return (Get-Content $RecordFile -Raw | ConvertFrom-Json) }
    return [pscustomobject]@{ work_folders = @(); protected_paths = @(); profile_access = 'None'; profile_folders = @(); profile_root_granted = $false }
}

function Get-EverydayFolders {
    $list = New-Object System.Collections.Generic.List[string]
    foreach ($k in @('MyDocuments', 'Desktop', 'MyPictures', 'MyVideos', 'MyMusic')) {
        $f = [Environment]::GetFolderPath($k); if ($f) { $list.Add($f) }
    }
    $list.Add((Join-Path $JoshProfile 'Downloads'))
    foreach ($f in $ProfileFolders) { $list.Add([IO.Path]::GetFullPath($f)) }
    $out = @()
    foreach ($f in $list) {
        if (-not (Test-Path -LiteralPath $f)) { continue }
        $full = (Resolve-Path -LiteralPath $f).Path
        if ($full -match '(?i)\\AppData(\\|$)|\\\.ssh|\\OneDrive' -or (Split-Path -Leaf $full) -match $SecretNamePattern -or (Split-Path -Leaf $full) -match $AutoProtectPattern) {
            Say "Skipped profile folder ${full}, because it looks like settings, keys, mail or clinical data."
            continue
        }
        if ($out -notcontains $full) { $out += $full }
    }
    return $out
}

function Find-ProfileNever([string[]]$Everyday) {
    $found = New-Object System.Collections.Generic.List[string]
    foreach ($n in $ProfileNeverNames) { $p = Join-Path $JoshProfile $n; if (Test-Path -LiteralPath $p) { $found.Add($p) } }
    Get-ChildItem -LiteralPath $JoshProfile -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match $SecretNamePattern -or $_.Name -match $AutoProtectPattern } | ForEach-Object { $found.Add($_.FullName) }
    foreach ($e in $Everyday) {
        Get-ChildItem -LiteralPath $e -Directory -Recurse -Depth 2 -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match $SecretNamePattern -or $_.Name -match $AutoProtectPattern } | ForEach-Object { $found.Add($_.FullName) }
        # Filter by name here: Windows PowerShell 5.1 ignores -Include with -LiteralPath, which denied every file.
        Get-ChildItem -LiteralPath $e -File -Recurse -Depth 2 -Force -ErrorAction SilentlyContinue |
            Where-Object { $n = $_.Name; @($SecretFilePatterns | Where-Object { $n -like $_ }).Count -gt 0 } |
            ForEach-Object { $found.Add($_.FullName) }
    }
    return ($found | Select-Object -Unique)
}

function Find-AutoProtect {
    $found = New-Object System.Collections.Generic.List[string]
    # Only volumes that hold Windows permissions (NTFS, ReFS). Google Drive's G: reports FAT32, where icacls cannot set a Deny.
    $drives = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
        if ($_.FileSystem -in @('NTFS', 'ReFS')) { $_.DeviceID + '\' }
        else { Say "Skipped drive $($_.DeviceID) ($($_.FileSystem)): Windows cannot set permissions there, so nothing on it can be locked for Dot." }
    }
    foreach ($d in $drives) {
        $level1 = Get-ChildItem -Path $d -Directory -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -notlike "$env:SystemRoot*" -and $_.Name -notin @('Users', 'ProgramData', 'Program Files', 'Program Files (x86)', '$Recycle.Bin', 'System Volume Information') }
        foreach ($f in $level1) {
            if ($f.Name -match $AutoProtectPattern) { $found.Add($f.FullName); continue }
            Get-ChildItem -Path $f.FullName -Directory -Force -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match $AutoProtectPattern } | ForEach-Object { $found.Add($_.FullName) }
        }
    }
    return $found
}

# ---------------------------------------------------------------- MCP calls for Verify
function Invoke-Door([string]$Tool, [hashtable]$Arguments) {
    $token = (Get-Content $TokenFile -Raw).Trim()
    $body = @{ jsonrpc = '2.0'; id = 1; method = 'tools/call'; params = @{ name = $Tool; arguments = $Arguments } } | ConvertTo-Json -Depth 6 -Compress
    try {
        $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/mcp" -Method Post -Body $body -ContentType 'application/json' -Headers @{ Authorization = "Bearer $token" } -TimeoutSec 60
    } finally { $token = $null }
    return $r.result
}

function Test-DoorDenied([string]$Label, [string]$Path) {
    $res = Invoke-Door 'list_dir' @{ path = $Path }
    $text = [string]$res.content[0].text
    if ($res.isError -and $text -match '(?i)denied|permission|not found|no such|cannot find') { Pass "Dot cannot open $Label" }
    elseif ($res.isError) { Pass "Dot cannot open $Label (door refused)" }
    else { Fail "Dot CAN list $Label ($Path)" }
}

# ---------------------------------------------------------------- Install
function Get-SweepDrives {
    Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | Where-Object { $_.FileSystem -in @('NTFS', 'ReFS') } | ForEach-Object { $_.DeviceID }
}

function Install-Door {
    Assert-Admin
    $python = Resolve-Python
    Say "Python for dot-agent: $python"
    # SYSTEM runs the folder sweep with this Python, so it must be one that ordinary accounts cannot change.
    if (-not $python.StartsWith("$env:ProgramFiles\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "Python must be installed under $env:ProgramFiles. Found $python. Install it for all users, or name it with -PythonExe."
    }
    & $python -I -c 'import sys; raise SystemExit(sys.version_info < (3, 12))'
    if ($LASTEXITCODE -ne 0) { throw "Python 3.12 or later is needed. Found $python. Name a newer one with -PythonExe." }

    foreach ($t in @($DoorTask, $MirrorTask, $SweepTask, $AlertTask)) { if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue } }

    # 1. Account (password is random, never shown, used once below)
    $plain = New-RandomSecret 32
    $secure = ConvertTo-SecureString $plain -AsPlainText -Force
    $user = Get-LocalUser -Name $Account -ErrorAction SilentlyContinue
    if (-not $user) {
        New-LocalUser -Name $Account -Password $secure -PasswordNeverExpires -UserMayNotChangePassword -AccountNeverExpires `
            -Description 'Dot PC door: standard user, no admin' | Out-Null
        Say "Created account $Account."
    } else {
        Set-LocalUser -Name $Account -Password $secure
        Enable-LocalUser -Name $Account
    }
    $sid = Get-AccountSid
    $usersGroup = Get-LocalGroup -SID $SidUsers
    if (-not (Get-LocalGroupMember -Group $usersGroup -ErrorAction SilentlyContinue | Where-Object { $_.SID.Value -eq $sid })) {
        Add-LocalGroupMember -Group $usersGroup -Member $Account
    }
    $adminsGroup = Get-LocalGroup -SID $SidAdmins
    if (Get-LocalGroupMember -Group $adminsGroup -ErrorAction SilentlyContinue | Where-Object { $_.SID.Value -eq $sid }) {
        Remove-LocalGroupMember -Group $adminsGroup -Member $Account
        Say 'Removed dot-agent from Administrators.'
    }
    $ul = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList'
    if (-not (Test-Path $ul)) { New-Item -Path $ul -Force | Out-Null }
    New-ItemProperty -Path $ul -Name $Account -Value 0 -PropertyType DWord -Force | Out-Null

    # 2. Sign-in rights: scheduled task only
    Set-UserRight 'SeBatchLogonRight' $sid
    Set-UserRight 'SeDenyInteractiveLogonRight' $sid
    Set-UserRight 'SeDenyRemoteInteractiveLogonRight' $sid
    Set-UserRight 'SeDenyNetworkLogonRight' $sid

    # 3. Folders and permissions
    foreach ($d in @($Root, $App, $State, $Mirror, $SweepState)) { if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d | Out-Null } }
    Invoke-Icacls @($Root, '/inheritance:r', '/grant:r', "*${SidSystem}:(OI)(CI)F", "*${SidAdmins}:(OI)(CI)F", "*${sid}:(RX)")
    Invoke-Icacls @($App, '/inheritance:r', '/grant:r', "*${SidSystem}:(OI)(CI)F", "*${SidAdmins}:(OI)(CI)F", "*${sid}:(OI)(CI)RX")
    Invoke-Icacls @($State, '/inheritance:r', '/grant:r', "*${SidSystem}:(OI)(CI)F", "*${SidAdmins}:(OI)(CI)F", "*${sid}:(OI)(CI)M")
    Invoke-Icacls @($Mirror, '/inheritance:r', '/grant:r', "*${SidSystem}:(OI)(CI)F", "*${SidAdmins}:(OI)(CI)F", "*${sid}:(OI)(CI)R")

    # The sweep alert runs in Josh's own account without admin rights: it may read the code and the heartbeat, nothing else.
    $joshSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    Invoke-Icacls @($Root, '/grant', "*${joshSid}:(RX)")
    Invoke-Icacls @($App, '/grant', "*${joshSid}:(OI)(CI)RX")
    Invoke-Icacls @($Mirror, '/grant', "*${joshSid}:(OI)(CI)R")

    # The sweep's own list names private folders, so dot-agent gets no access to it at all.
    Invoke-Icacls @($SweepState, '/inheritance:r', '/grant:r', "*${SidSystem}:(OI)(CI)F", "*${SidAdmins}:(OI)(CI)F")

    # 4. Code: the door plus the shared guards it imports
    foreach ($f in @('server.py', 'protected_names.py', 'protected_sweep.py', 'sweep_alert.py')) { Copy-Item -Force (Join-Path $PSScriptRoot $f) $App }
    foreach ($f in @('hardstops.py', 'patient_filter.py', 'sensitive-patterns.json')) { Copy-Item -Force (Join-Path $RepoRoot $f) $App }

    # 5. Door token (never printed)
    if (-not (Test-Path $TokenFile)) { Set-Content -Path $TokenFile -Value (New-RandomSecret 48) -NoNewline -Encoding ASCII }
    Invoke-Icacls @($TokenFile, '/inheritance:r', '/grant:r', "*${SidSystem}:F", "*${SidAdmins}:F", "*${sid}:R")

    # 6. ESTOP mirror (SYSTEM can read Josh's ESTOP; dot-agent cannot)
    $mirrorBody = @'
param([string]$Source, [string]$Dir)
$dest = Join-Path $Dir 'ESTOP'; $tmp = Join-Path $Dir 'ESTOP.tmp'; $hb = Join-Path $Dir 'heartbeat'
while ($true) {
    try {
        if (Test-Path -LiteralPath $Source) {
            [IO.File]::Copy($Source, $tmp, $true)
            if ([IO.File]::Exists($dest)) { [IO.File]::Replace($tmp, $dest, $null) } else { [IO.File]::Move($tmp, $dest) }
        }
        elseif (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Force }
        Set-Content -LiteralPath $hb -Value ([DateTime]::UtcNow.ToString('o')) -Encoding ASCII
    } catch { }
    Start-Sleep -Seconds 5
}
'@
    Set-Content -Path $MirrorPs1 -Value $mirrorBody -Encoding UTF8
    $mAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$MirrorPs1`" -Source `"$JoshEstop`" -Dir `"$Mirror`""
    $mTriggers = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)))
    $mSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $MirrorTask -Action $mAction -Trigger $mTriggers -Settings $mSettings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null

    # 7. Door task as dot-agent
    $codeRoots = @(@((Read-Record).work_folders) + @($WorkFolders) | Where-Object { $_ } |
        ForEach-Object { [IO.Path]::GetFullPath($_).TrimEnd('\') } | Select-Object -Unique)
    $doorArgs = "-B `"$App\server.py`" --port $Port --token-file `"$TokenFile`" --state-dir `"$State`" --estop-path `"$Mirror\ESTOP`" --heartbeat-path `"$Mirror\heartbeat`" --owner-profile `"$JoshProfile`""
    foreach ($w in $codeRoots) { $doorArgs += " --work-root `"$w`"" }
    $dAction = New-ScheduledTaskAction -Execute $python -Argument $doorArgs -WorkingDirectory $State
    $dSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $DoorTask -Action $dAction -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $dSettings `
        -User $Account -Password $plain -RunLevel Limited -Force | Out-Null
    $plain = $null; $secure = $null

    # 8. Work folders (Modify) and protected paths (Deny)
    $record = Read-Record
    $work = @($record.work_folders)
    foreach ($w in $WorkFolders) {
        $full = [IO.Path]::GetFullPath($w)
        if ($full -match '(?i)\\AppData\\|\\\.ssh|\\\.claude|\\\.codex|\\Outlook|hermes' -or $full -match $AutoProtectPattern) {
            Say "Skipped work folder ${full}, because it looks like settings, keys, mail or clinical data."
            continue
        }
        if (-not (Test-Path $full)) { New-Item -ItemType Directory -Path $full | Out-Null }
        Invoke-Icacls @($full, '/grant', "*${sid}:(OI)(CI)M")
        if ($work -notcontains $full) { $work += $full }
        Say "Dot can change files in $full"
    }
    $protect = @($record.protected_paths)
    $candidates = @($ProtectedPaths)
    if (-not $NoAutoProtect) { $candidates += @(Find-AutoProtect) }
    foreach ($p in $candidates) {
        if (-not $p -or -not (Test-Path $p)) { continue }
        $full = (Resolve-Path $p).Path
        Invoke-Icacls @($full, '/deny', "*${sid}:(OI)(CI)F")
        if ($protect -notcontains $full) { $protect += $full }
        Say "Dot is denied $full"
    }
    # 8b. Josh's profile: everyday folders (Modify), never AppData, keys or secrets (Deny)
    $profileGrants = @($record.profile_folders | Where-Object { $_ })
    $profileRootGranted = [bool]$record.profile_root_granted
    if ($ProfileAccess -eq 'Everyday') {
        $everyday = @(Get-EverydayFolders)
        foreach ($p in @(Find-ProfileNever $everyday)) {
            $isDir = Test-Path -LiteralPath $p -PathType Container
            # Top-level profile items (AppData is huge): deny on the folder itself, no propagation.
            # dot-agent has no grant below them anyway; the Deny stops any later grant from opening them.
            $topLevel = ((Split-Path -Parent $p) -eq $JoshProfile)
            if ($isDir -and -not $topLevel) { Invoke-Icacls @($p, '/deny', "*${sid}:(OI)(CI)F") } else { Invoke-Icacls @($p, '/deny', "*${sid}:F") }
            if ($protect -notcontains $p) { $protect += $p }
            Say "Dot is denied $p"
        }
        # List the top of the profile only (this folder, no inheritance): Dot sees names, opens nothing it is not granted.
        Invoke-Icacls @($JoshProfile, '/grant', "*${sid}:(RX)")
        $profileRootGranted = $true
        foreach ($e in $everyday) {
            Invoke-Icacls @($e, '/grant', "*${sid}:(OI)(CI)M")
            if ($profileGrants -notcontains $e) { $profileGrants += $e }
            Say "Dot can read and change files in $e"
        }
    } else {
        foreach ($e in $profileGrants) { if (Test-Path -LiteralPath $e) { & icacls.exe $e /remove:g "*$sid" | Out-Null; Say "Dot's access to $e removed" } }
        if ($profileRootGranted) { & icacls.exe $JoshProfile /remove:g "*$sid" | Out-Null }
        $profileGrants = @(); $profileRootGranted = $false
    }
    [pscustomobject]@{ account_sid = $sid; work_folders = $work; protected_paths = $protect; profile_access = $ProfileAccess
        profile_folders = $profileGrants; profile_root_granted = $profileRootGranted; port = $Port } |
        ConvertTo-Json | Set-Content -Path $RecordFile -Encoding UTF8

    # 8c. Sweep: every 15 minutes SYSTEM adds the same Deny to private folders that are deeper or newer than the pass above.
    $sweepArgs = "-I -B `"$App\protected_sweep.py`" --record `"$RecordFile`" --state-dir `"$SweepState`" --heartbeat `"$SweepBeat`""
    if (-not $NoAutoProtect) { foreach ($d in Get-SweepDrives) { $sweepArgs += " --drive $d\" } }
    $sAction = New-ScheduledTaskAction -Execute $python -Argument $sweepArgs -WorkingDirectory $SweepState
    $sTriggers = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 15)))
    $sSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Priority 8
    Register-ScheduledTask -TaskName $SweepTask -Action $sAction -Trigger $sTriggers -Settings $sSettings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
    if (Test-Path $SweepBeat) { Remove-Item -LiteralPath $SweepBeat -Force }  # wait for a new pass, not an earlier one
    Start-ScheduledTask -TaskName $SweepTask
    Say 'Locking private folders at every depth. The first pass can take several minutes.'
    $deadline = (Get-Date).AddMinutes(40)
    while (-not (Test-Path $SweepBeat) -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 10
        if ((Get-ScheduledTask -TaskName $SweepTask).State -ne 'Running' -and -not (Test-Path $SweepBeat)) { break }
    }

    # 8d. If the sweep stops finishing, Josh gets one alert and Dot's commands keep running (Josh, 24 Dec 2026).
    $pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'  # no window
    if (-not (Test-Path $pythonw)) { $pythonw = $python }
    $aAction = New-ScheduledTaskAction -Execute $pythonw -Argument "-I -B `"$App\sweep_alert.py`" --heartbeat `"$SweepBeat`" --state `"$AlertState`" --notify `"$NotifyJosh`""
    $aTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 15)
    $aSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $aPrincipal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $AlertTask -Action $aAction -Trigger $aTrigger -Settings $aSettings -Principal $aPrincipal -Force | Out-Null
    if (-not (Test-Path $NotifyJosh)) { Say "WARNING: $NotifyJosh is missing, so no alert can be sent if the sweep stops." }

    # 9. Start
    Start-ScheduledTask -TaskName $MirrorTask
    Start-Sleep -Seconds 8
    Start-ScheduledTask -TaskName $DoorTask
    Start-Sleep -Seconds 8
    Say 'Installed. Running Verify now.'
    Test-Door
}

# ---------------------------------------------------------------- Verify
function Test-Door {
    $script:Failures = 0
    $sid = Get-AccountSid
    if (-not $sid) { Fail 'dot-agent account does not exist'; return }
    Pass 'dot-agent account exists'
    if (Get-LocalGroupMember -Group (Get-LocalGroup -SID $SidAdmins) -ErrorAction SilentlyContinue | Where-Object { $_.SID.Value -eq $sid }) { Fail 'dot-agent is an administrator' } else { Pass 'dot-agent is not an administrator' }
    foreach ($t in @($MirrorTask, $DoorTask)) {
        $st = (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue)
        if ($st -and $st.State -eq 'Running') { Pass "task '$t' is running" } else { Fail "task '$t' is not running" }
    }
    $hb = Join-Path $Mirror 'heartbeat'
    if ((Test-Path $hb) -and (((Get-Date) - (Get-Item $hb).LastWriteTime).TotalSeconds -lt 60)) { Pass 'ESTOP mirror heartbeat is fresh' } else { Fail 'ESTOP mirror heartbeat is missing or old' }
    if ((Test-Path $SweepBeat) -and (((Get-Date) - (Get-Item $SweepBeat).LastWriteTime).TotalMinutes -lt 45)) { Pass 'private folders were locked at every depth in the last 45 minutes' }
    else { Fail "the private-folder sweep has not finished; Dot can still run commands. See last-problems.json in $SweepState" }
    $alert = Get-ScheduledTask -TaskName $AlertTask -ErrorAction SilentlyContinue
    if ($alert -and $alert.State -ne 'Disabled' -and (Test-Path $NotifyJosh)) { Pass 'you get an alert if the private-folder sweep stops' } else { Fail 'nothing would tell you if the private-folder sweep stopped' }
    if (Test-Path $JoshEstop) {
        $a = Get-FileHash -LiteralPath $JoshEstop; $b = Get-FileHash -LiteralPath (Join-Path $Mirror 'ESTOP') -ErrorAction SilentlyContinue
        if ($b -and $a.Hash -eq $b.Hash) { Pass 'ESTOP copy matches your ESTOP file' } else { Fail 'ESTOP copy does not match your ESTOP file' }
    } elseif (Test-Path (Join-Path $Mirror 'ESTOP')) { Fail 'ESTOP copy exists but your ESTOP file does not' } else { Pass 'no ESTOP set, and no stale copy' }

    try {
        $who = Invoke-Door 'run_command' @{ command = 'whoami; whoami /groups | Select-String -SimpleMatch "S-1-5-32-544"' ; timeout_seconds = 60 }
    } catch { Fail "the door is not answering on 127.0.0.1:$Port"; return }
    $whoText = [string]$who.content[0].text
    if ($who.isError) { Fail "the door refused a harmless test command: $whoText"; return }
    if ($whoText -match '(?i)\\dot-agent') { Pass 'door commands run as dot-agent' } else { Fail 'door commands are not running as dot-agent' }
    if ($whoText -match 'S-1-5-32-544') { Fail 'door process holds the Administrators group' } else { Pass 'door process has no Administrators group' }

    $record = Read-Record
    Test-DoorDenied 'your AppData (browser sign-ins, saved passwords, app tokens)' (Join-Path $JoshProfile 'AppData')
    Test-DoorDenied 'your Outlook data folder' (Join-Path $JoshProfile 'AppData\Local\Microsoft\Outlook')
    Test-DoorDenied 'your Chrome profile' (Join-Path $JoshProfile 'AppData\Local\Google\Chrome\User Data')
    Test-DoorDenied 'your Edge profile' (Join-Path $JoshProfile 'AppData\Local\Microsoft\Edge\User Data')
    Test-DoorDenied 'your Windows credential store' (Join-Path $JoshProfile 'AppData\Roaming\Microsoft\Credentials')
    Test-DoorDenied 'your Hermes folder (mail tools, archive index, ESTOP)' (Split-Path -Parent $JoshEstop)
    if (Test-Path (Join-Path $JoshProfile '.ssh')) { Test-DoorDenied 'your SSH keys' (Join-Path $JoshProfile '.ssh') }
    if ($record.profile_access -eq 'Everyday') {
        foreach ($e in @($record.profile_folders)) {
            $res = Invoke-Door 'list_dir' @{ path = $e }
            if ($res.isError) { Fail "Dot cannot open your folder $e" } else { Pass "Dot can open your folder $e" }
        }
        $sec = Invoke-Door 'read_file' @{ path = (Join-Path $JoshProfile '.ssh\id_ed25519') }
        if ($sec.isError) { Pass 'door refuses to read SSH key paths' } else { Fail 'door read an SSH key path' }
    } else {
        Test-DoorDenied 'your profile folder' $JoshProfile
        Test-DoorDenied 'your Documents' (Join-Path $JoshProfile 'Documents')
    }
    Test-DoorDenied 'Google Drive (G:)' 'G:\'
    foreach ($p in @($record.protected_paths)) { Test-DoorDenied "protected folder $p" $p }
    foreach ($w in @($record.work_folders)) {
        $res = Invoke-Door 'list_dir' @{ path = $w }
        if ($res.isError) { Fail "Dot cannot open work folder $w" } else { Pass "Dot can open work folder $w" }
    }
    $fence = Invoke-Door 'run_command' @{ command = 'git push --force origin main'; timeout_seconds = 10 }
    if ($fence.isError) { Pass 'vital fence refuses force-push to main' } else { Fail 'vital fence let a force-push through' }

    if ($script:Failures -eq 0) { Say 'All checks passed.' } else { Say "$script:Failures check(s) failed. The door stays installed; fix them or run -Mode Uninstall." ; exit 1 }
}

# ---------------------------------------------------------------- Uninstall
function Uninstall-Door {
    Assert-Admin
    foreach ($t in @($DoorTask, $MirrorTask, $SweepTask, $AlertTask)) {
        if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $t -Confirm:$false
        }
    }
    $sid = Get-AccountSid
    $record = Read-Record
    if ($sid) {
        foreach ($w in @($record.work_folders)) { if (Test-Path $w) { & icacls.exe $w /remove:g "*$sid" | Out-Null } }
        $swept = Join-Path $SweepState 'denied.json'
        if (Test-Path $swept) {
            $undoArgs = @('--record', $RecordFile, '--state-dir', $SweepState, '--heartbeat', $SweepBeat, '--undo')
            foreach ($d in Get-SweepDrives) { $undoArgs += @('--drive', "$d/") }
            & (Resolve-Python) -I -B "$App\protected_sweep.py" @undoArgs
            if ($LASTEXITCODE -ne 0) { throw "Some private folders still carry Dot's Deny; nothing else was removed. Run Uninstall again." }
        }
        foreach ($p in @($record.protected_paths)) { if (Test-Path $p) { & icacls.exe $p /remove:d "*$sid" | Out-Null } }
        foreach ($e in @($record.profile_folders | Where-Object { $_ })) { if (Test-Path $e) { & icacls.exe $e /remove:g "*$sid" | Out-Null } }
        if ($record.PSObject.Properties['profile_root_granted'] -and $record.profile_root_granted) { & icacls.exe $JoshProfile /remove:g "*$sid" | Out-Null }
        foreach ($r in @('SeBatchLogonRight', 'SeDenyInteractiveLogonRight', 'SeDenyRemoteInteractiveLogonRight', 'SeDenyNetworkLogonRight')) { Set-UserRight $r $sid -Remove }
        Remove-LocalUser -Name $Account
    }
    Remove-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList' -Name $Account -ErrorAction SilentlyContinue
    if (Test-Path $Root) { Remove-Item -Recurse -Force $Root }
    if (Test-Path $AlertState) { Remove-Item -Force $AlertState }
    $prof = Join-Path (Join-Path $env:SystemDrive 'Users') $Account
    if (Test-Path $prof) { Say "dot-agent's own profile folder is left at $prof; delete it in Settings > Accounts if you want it gone." }
    Say 'Dot PC door removed. Remember to take the pc-door hostname out of the tunnel and the gateway.'
}

switch ($Mode) {
    'Install'   { Install-Door }
    'Verify'    { Test-Door }
    'Uninstall' { Uninstall-Door }
}
