<#
.SYNOPSIS
  Installs, checks or removes the pc-local OWNER instance: the one shared, guarded PC door that
  Codex, Claude Code, Hermes and OpenClaw on this PC use (design: PC-LOCAL-DESIGN.md, build step 2).

.DESCRIPTION
  Runs as the CURRENT user (Josh). No administrator rights needed; do not run it elevated.

    .\dot-pc-door\setup-pc-local.ps1 -Mode Install -PythonZipSha256 <64-hex> [-PythonZip C:\path\python-3.12.x-embed-amd64.zip]
    .\dot-pc-door\setup-pc-local.ps1 -Mode Verify  [-TokenFromFile <one agent's handoff file>]
    .\dot-pc-door\setup-pc-local.ps1 -Mode Uninstall [-Purge]
    .\dot-pc-door\setup-pc-local.ps1 -Mode SelfCheck      # offline unit checks, touches nothing

  What Install does (safe to run again):
    * Folder %LOCALAPPDATA%\pc-local: app\ (server.py + shared guards), python\ (embeddable
      CPython, SHA-256 checked against -PythonZipSha256, refuses on mismatch), state\ (tokens.json,
      audit log), handoff\ (one-time token files), backups\, install.log.
    * Task "PC_Local_Owner": runs at logon as you, restarts on failure, binds 127.0.0.1 only.
    * Task "PC_Local_Owner_Watchdog": every 5 minutes, starts the door if the port is not listening
      (does nothing while a DISABLED file exists).
    * Tokens: one per agent (-Agents), 90-day expiry. Only SHA-256 digests go to state\tokens.json.
      Each raw token is handed to the agent's own vault through -HandoffCommand (default: a
      current-user-only file in handoff\, plus the 1Password CLI command to file it). Raw tokens are
      never printed or logged.
    * run_command stays OFF: PC_LOCAL_OWNER_RUN_COMMAND is cleared at user level and never set.
    * Never touches the firewall, a tunnel or the gateway.

  Off switches: create DISABLED in app\ or state\, or Disable-ScheduledTask PC_Local_Owner, or ESTOP.

.NOTES
  Contract with server.py (build step 1, edited by another agent): this script starts it as
      pythonw.exe -B app\server.py --mode owner --port 8751
                     --state-dir state --owner-profile <profile> --estop-path <Hermes ESTOP>
                     --edge-hub-url <hub> --edge-hub-token-file <file>
  and writes tokens.json as {"version":1,"tokens":[{"name","profile":"Full","instance":"owner",
  "sha256":"<hex of SHA-256 over the UTF-8 token text>","created":ISO,"expires":ISO}]}.
  If server.py uses other flag or field names, change Get-ServerArguments / New-TokenEntry only.
#>
[CmdletBinding()]
param(
    [ValidateSet('Install', 'Verify', 'Uninstall', 'SelfCheck')]
    [string]$Mode = 'Install',
    [string[]]$Agents = @('Codex', 'ClaudeCode', 'Hermes', 'OpenClaw'),
    [string[]]$Rotate = @(),
    [int]$TokenDays = 90,
    [int]$Port = 8751,
    [string]$InstallRoot = '',
    [string]$PythonVersion = '3.12.8',
    [string]$PythonUrl = '',
    [string]$PythonZip = '',
    [string]$PythonZipSha256 = '',
    [scriptblock]$HandoffCommand = $null,
    [string]$TokenFromFile = '',
    [string]$EdgeHubUrl = '',
    [string]$EdgeHubTokenFile = '',
    [switch]$Purge
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if (-not $InstallRoot) { $InstallRoot = Join-Path $env:LOCALAPPDATA 'pc-local' }
$Root       = $InstallRoot
$App        = Join-Path $Root 'app'
$PyDir      = Join-Path $Root 'python'
$State      = Join-Path $Root 'state'
$Handoff    = Join-Path $Root 'handoff'
$Backups    = Join-Path $Root 'backups'
$Downloads  = Join-Path $Root 'downloads'
$TokensFile = Join-Path $State 'tokens.json'
$RecordFile = Join-Path $Root 'install-record.json'
$LogFile    = Join-Path $Root 'install.log'
$WatchdogPs1 = Join-Path $Root 'watchdog.ps1'
$OwnerTask  = 'PC_Local_Owner'
$WatchTask  = 'PC_Local_Owner_Watchdog'
$RepoRoot   = Split-Path -Parent $PSScriptRoot
$RunCommandVar = 'PC_LOCAL_OWNER_RUN_COMMAND'
if ($env:HERMES_ESTOP_PATH) { $JoshEstop = $env:HERMES_ESTOP_PATH } else { $JoshEstop = Join-Path $env:LOCALAPPDATA 'hermes\ESTOP' }
$RequiredGuards = @('hardstops.py', 'patient_filter.py', 'sensitive-patterns.json')
$OptionalGuards = @('pc-shell-gate.py', 'pc-shell-gate.json', 'rules.json')
$TokenPattern = 'pcl_[A-Za-z0-9_-]{20,}'
$script:Failures = 0
$script:Warnings = 0

# ---------------------------------------------------------------- output and log (never tokens)
function Remove-TokenText([string]$Text) { return [regex]::Replace($Text, $TokenPattern, 'pcl_[redacted]') }
function Write-Log([string]$Text) {
    $line = '{0} {1}' -f (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'), (Remove-TokenText $Text)
    if (Test-Path -LiteralPath $Root) { Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8 }
}
function Say([string]$Text) { Write-Host (Remove-TokenText $Text); Write-Log $Text }
function Pass([string]$Text) { Write-Host "PASS  $Text" -ForegroundColor Green; Write-Log "PASS $Text" }
function Fail([string]$Text) { Write-Host "FAIL  $Text" -ForegroundColor Red; Write-Log "FAIL $Text"; $script:Failures++ }
function Warn([string]$Text) { Write-Host "WARN  $Text" -ForegroundColor Yellow; Write-Log "WARN $Text"; $script:Warnings++ }

# ---------------------------------------------------------------- pure helpers (SelfCheck covers these)
function Get-Sha256Hex([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Get-FileSha256Hex([string]$Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $fs = [IO.File]::OpenRead($Path)
    try { return ([BitConverter]::ToString($sha.ComputeHash($fs))).Replace('-', '').ToLowerInvariant() }
    finally { $fs.Dispose(); $sha.Dispose() }
}

function Assert-FileSha256([string]$Path, [string]$Expected) {
    if ($Expected -notmatch '^[0-9a-fA-F]{64}$') { throw 'PythonZipSha256 must be a 64-character hex SHA-256. Refusing to use an unverified Python.' }
    $actual = Get-FileSha256Hex $Path
    if ($actual -ne $Expected.ToLowerInvariant()) { throw "SHA-256 of $Path does not match the pinned hash (expected $($Expected.ToLowerInvariant()), got $actual). Not using it." }
}

function New-RandomSecret([int]$Bytes) {
    $buf = New-Object byte[] $Bytes
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buf) } finally { $rng.Dispose() }
    return ([Convert]::ToBase64String($buf)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function New-AgentToken { return ('pcl_' + (New-RandomSecret 32)) }

function New-TokenEntry([string]$Name, [string]$Token, [int]$Days) {
    $now = (Get-Date).ToUniversalTime()
    return [ordered]@{
        name     = $Name
        profile  = 'Full'
        instance = 'owner'
        sha256   = (Get-Sha256Hex $Token)
        created  = $now.ToString('yyyy-MM-ddTHH:mm:ssZ')
        expires  = $now.AddDays($Days).ToString('yyyy-MM-ddTHH:mm:ssZ')
    }
}

function Read-TokenList([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    $doc = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
    if ($doc.PSObject.Properties['tokens']) { return @($doc.tokens) }
    return @()
}

function Write-TokenList([string]$Path, $Entries) {
    # @($list) on a Generic.List[object] throws "Argument types do not match" in Windows PowerShell 5.1; copy element by element.
    $arr = New-Object 'System.Collections.ArrayList'
    foreach ($e in $Entries) { [void]$arr.Add($e) }
    $doc = [ordered]@{ version = 1; tokens = [object[]]$arr.ToArray() }
    $tmp = "$Path.tmp"
    Set-Content -LiteralPath $tmp -Value ($doc | ConvertTo-Json -Depth 6) -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Test-EntryCurrent($Entry, [int]$MinDaysLeft) {
    $exp = [DateTime]::Parse([string]$Entry.expires, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AdjustToUniversal)
    return ($exp -gt (Get-Date).ToUniversalTime().AddDays($MinDaysLeft))
}

# Returns a list of problems; empty means clean. Digest-only, owner-instance Full entries.
function Get-TokenFileProblems([string]$Path, [string[]]$ExtraSecrets) {
    $problems = New-Object System.Collections.Generic.List[string]
    $text = Get-Content -LiteralPath $Path -Raw
    if ($text -match $TokenPattern) { $problems.Add('file contains text shaped like a raw token (pcl_...)') }
    foreach ($s in $ExtraSecrets) { if ($s -and $text.Contains($s)) { $problems.Add('file contains a raw token from a handoff file') } }
    try { $entries = Read-TokenList $Path } catch { $problems.Add("not valid JSON: $($_.Exception.Message)"); return $problems }
    foreach ($e in $entries) {
        $props = @($e.PSObject.Properties.Name)
        foreach ($bad in @('token', 'secret', 'value', 'raw', 'password')) { if ($props -contains $bad) { $problems.Add("entry has a '$bad' field") } }
        foreach ($need in @('name', 'profile', 'sha256', 'expires')) { if ($props -notcontains $need) { $problems.Add("entry missing '$need'") } }
        if ($props -contains 'sha256' -and [string]$e.sha256 -notmatch '^[0-9a-f]{64}$') { $problems.Add("entry '$($e.name)' sha256 is not a 64-hex digest") }
        if ($props -contains 'profile' -and [string]$e.profile -ne 'Full') { $problems.Add("entry '$($e.name)' profile is not Full (owner instance mints Full only)") }
    }
    return $problems
}

# ---------------------------------------------------------------- Windows helpers
function Get-CurrentUserName { return ([Security.Principal.WindowsIdentity]::GetCurrent()).Name }
function Get-CurrentUserSid { return ([Security.Principal.WindowsIdentity]::GetCurrent()).User.Value }

function Assert-NotAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this from a normal (not elevated) PowerShell as yourself. pc-local owner runs as you and needs no administrator rights.'
    }
}

function Invoke-Icacls([string[]]$IcaclsArgs) {
    $out = & icacls.exe @IcaclsArgs 2>&1
    if ($LASTEXITCODE -ne 0) { throw "icacls failed for $($IcaclsArgs[0]): $out" }
}

function Set-UserOnlyAcl([string]$Path, [switch]$Container) {
    $sid = Get-CurrentUserSid
    if ($Container) { Invoke-Icacls @($Path, '/inheritance:r', '/grant:r', "*${sid}:(OI)(CI)F") }
    else { Invoke-Icacls @($Path, '/inheritance:r', '/grant:r', "*${sid}:F") }
}

function Initialize-Folders {
    foreach ($d in @($Root, $App, $PyDir, $State, $Handoff, $Backups, $Downloads)) { if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Path $d | Out-Null } }
    Set-UserOnlyAcl $State -Container
    Set-UserOnlyAcl $Handoff -Container
}

function Backup-Existing {
    $stamp = (Get-Date).ToString('yyyyMMdd-HHmmss')
    $dest = Join-Path $Backups $stamp
    $items = @($TokensFile, $RecordFile, (Join-Path $App 'server.py'), (Join-Path $PyDir 'python312._pth')) | Where-Object { Test-Path -LiteralPath $_ }
    foreach ($t in @($OwnerTask, $WatchTask)) {
        if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) {
            if (-not (Test-Path $dest)) { New-Item -ItemType Directory -Path $dest | Out-Null }
            Export-ScheduledTask -TaskName $t | Set-Content -LiteralPath (Join-Path $dest "$t.xml") -Encoding Unicode
        }
    }
    if ($items) {
        if (-not (Test-Path $dest)) { New-Item -ItemType Directory -Path $dest | Out-Null }
        foreach ($i in $items) { Copy-Item -LiteralPath $i -Destination (Join-Path $dest ((Split-Path -Leaf $i))) -Force }
    }
    if (Test-Path $dest) {
        Set-UserOnlyAcl $dest -Container
        Say "Backed up the current setup to $dest"
        Get-ChildItem -LiteralPath $Backups -Directory | Sort-Object Name -Descending | Select-Object -Skip 5 | ForEach-Object { Remove-Item -Recurse -Force -LiteralPath $_.FullName }
    }
}

function Read-Record {
    if (Test-Path -LiteralPath $RecordFile) { return (Get-Content -LiteralPath $RecordFile -Raw | ConvertFrom-Json) }
    return $null
}

# ---------------------------------------------------------------- bundled Python
function Install-BundledPython {
    $pyExe = Join-Path $PyDir 'pythonw.exe'
    $record = Read-Record
    if ($PythonZipSha256 -notmatch '^[0-9a-fA-F]{64}$') {
        if ((Test-Path -LiteralPath $pyExe) -and $record -and $record.PSObject.Properties['python_zip_sha256']) {
            Say 'Bundled Python already installed and verified earlier; keeping it (no -PythonZipSha256 given).'
            return
        }
        throw 'Pass -PythonZipSha256 <64-hex> (the SHA-256 of the python-<version>-embed-amd64.zip you trust). Install does not run an unverified Python.'
    }
    $want = $PythonZipSha256.ToLowerInvariant()
    if ((Test-Path -LiteralPath $pyExe) -and $record -and $record.PSObject.Properties['python_zip_sha256'] -and $record.python_zip_sha256 -eq $want) {
        Say 'Bundled Python already installed with the pinned hash; keeping it.'
        return
    }
    if ($PythonZip) {
        if (-not (Test-Path -LiteralPath $PythonZip)) { throw "-PythonZip not found: $PythonZip" }
        $zip = (Resolve-Path -LiteralPath $PythonZip).Path
        Say "Using offline Python zip $zip"
    } else {
        $url = $PythonUrl
        if (-not $url) { $url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" }
        if ($url -notmatch '^https://') { throw 'Python download must be https.' }
        $zip = Join-Path $Downloads ("python-$PythonVersion-embed-amd64.zip")
        Say "Downloading $url"
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    }
    Assert-FileSha256 $zip $want
    Say 'Python zip SHA-256 matches the pinned hash.'
    $stage = Join-Path $Downloads ('py-' + [guid]::NewGuid().ToString('N'))
    try {
        Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
        if (-not (Test-Path -LiteralPath (Join-Path $stage 'pythonw.exe'))) { throw 'The zip does not look like an embeddable CPython (no pythonw.exe).' }
        Get-ChildItem -LiteralPath $PyDir -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
        Copy-Item -Path (Join-Path $stage '*') -Destination $PyDir -Recurse -Force
    } finally { Remove-Item -Recurse -Force -LiteralPath $stage -ErrorAction SilentlyContinue }
    if (-not $PythonZip) { Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue }
    # The embeddable build ignores the script folder; add app\ to its search path (idempotent).
    $pth = Get-ChildItem -LiteralPath $PyDir -Filter 'python*._pth' | Select-Object -First 1
    if ($pth) {
        $lines = @(Get-Content -LiteralPath $pth.FullName)
        if ($lines -notcontains '..\app') { Set-Content -LiteralPath $pth.FullName -Value (@($lines) + '..\app') -Encoding ASCII }
    }
    $ver = (& (Join-Path $PyDir 'python.exe') -I -c 'import sys;print(sys.version.split()[0])').Trim()
    if ($ver -notmatch '^3\.12\.') { throw "Bundled Python reports version $ver, expected 3.12.x." }
    Say "Bundled Python $ver installed in $PyDir"
    $script:PythonZipHashUsed = $want
}

# ---------------------------------------------------------------- app files
function Copy-AppFiles {
    $src = Join-Path $PSScriptRoot 'server.py'
    if (-not (Test-Path -LiteralPath $src)) { throw "server.py not found next to this script ($src)" }
    Copy-Item -Force $src $App
    Copy-Item -Force (Join-Path $PSScriptRoot 'protected_names.py') $App
    foreach ($f in $RequiredGuards) {
        $p = Join-Path $RepoRoot $f
        if (-not (Test-Path -LiteralPath $p)) { throw "Shared guard missing: $p. The door must not start without the shared fence." }
        Copy-Item -Force $p $App
    }
    foreach ($f in $OptionalGuards) {
        $p = Join-Path $RepoRoot $f
        if (Test-Path -LiteralPath $p) { Copy-Item -Force $p $App } else { Say "Optional guard file not in the repo, not copied: $f" }
    }
}

# ---------------------------------------------------------------- tokens and handoff
function Write-HandoffFile([string]$Agent, [string]$Token, [string]$Dir) {
    $file = Join-Path $Dir ("$Agent.token")
    [IO.File]::WriteAllText($file, $Token, [Text.Encoding]::ASCII)
    Set-UserOnlyAcl $file
    Say "Token for $Agent is in $file (readable by you only)."
    Say ("To file it in the agent's own vault, then delete the file:" )
    Say ("  op item create --category=password --title=`"pc-local $Agent`" --vault `"<$Agent vault>`" `"password=`$(Get-Content -Raw '$file')`"")
    Say ("  Remove-Item '$file'")
}

function New-OrKeepTokens {
    $existing = @(Read-TokenList $TokensFile)
    $kept = New-Object System.Collections.Generic.List[object]
    foreach ($e in $existing) { $kept.Add($e) }
    foreach ($agent in $Agents) {
        if ($agent -notmatch '^[A-Za-z0-9_-]{1,32}$') { throw "Bad agent name '$agent' (letters, digits, - and _ only)." }
        $current = @($kept | Where-Object { $_.name -eq $agent })
        $forced = ($Rotate -contains $agent)
        $ok = ($current.Count -gt 0) -and (Test-EntryCurrent $current[0] 7) -and -not $forced
        if ($ok) { Say "Token for $agent is still valid (more than 7 days left); keeping it. Use -Rotate $agent to replace it."; continue }
        $token = New-AgentToken
        try {
            $entry = New-TokenEntry $agent $token $TokenDays
            # Hand the raw token over FIRST; only a handed-over token gets a digest on file (fail closed).
            if ($HandoffCommand) { & $HandoffCommand $agent $token $Handoff } else { Write-HandoffFile $agent $token $Handoff }
        } finally { $token = $null }
        for ($i = $kept.Count - 1; $i -ge 0; $i--) { if ($kept[$i].name -eq $agent) { $kept.RemoveAt($i) } }
        $kept.Add([pscustomobject]$entry)
        Write-TokenList $TokensFile $kept
        Say "Minted token for $agent (expires $($entry.expires)); digest only is stored."
    }
    Set-UserOnlyAcl $TokensFile
}

# ---------------------------------------------------------------- scheduled tasks
function Get-ServerArguments {
    $a = ('-B "{0}" --mode owner --port {1} --state-dir "{2}" --owner-profile "{3}" --estop-path "{4}"' -f
        (Join-Path $App 'server.py'), $Port, $State, $env:USERPROFILE, $JoshEstop)
    # Cloud ESTOP (Edge Hub GET /api/estop). The bearer stays in a user-only file, never on the command line.
    # The cloud ESTOP is mandatory on the owner instance: server.py refuses to start without --edge-hub-url.
    if (-not $EdgeHubUrl -or -not $EdgeHubTokenFile) { throw 'The cloud ESTOP is mandatory: give -EdgeHubUrl and -EdgeHubTokenFile.' }
    if (-not (Test-Path -LiteralPath $EdgeHubTokenFile)) { throw "EdgeHubTokenFile not readable: $EdgeHubTokenFile" }
    # The task runs with $State as working directory, so persist an absolute path.
    $tokenPath = (Resolve-Path -LiteralPath $EdgeHubTokenFile).ProviderPath
    $a += (' --edge-hub-url "{0}" --edge-hub-token-file "{1}"' -f $EdgeHubUrl, $tokenPath)
    return $a
}

function Register-OwnerTasks {
    $me = Get-CurrentUserName
    $principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $action = New-ScheduledTaskAction -Execute (Join-Path $PyDir 'pythonw.exe') -Argument (Get-ServerArguments) -WorkingDirectory $State
    Register-ScheduledTask -TaskName $OwnerTask -Action $action -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $me) -Settings $settings -Principal $principal -Force | Out-Null

    $watch = @'
param([int]$Port, [string]$Task, [string]$Root)
if ((Test-Path -LiteralPath (Join-Path $Root 'app\DISABLED')) -or (Test-Path -LiteralPath (Join-Path $Root 'state\DISABLED'))) { exit 0 }
$up = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $up) {
    Start-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
    Add-Content -LiteralPath (Join-Path $Root 'install.log') -Value ('{0} watchdog: port {1} not listening, started {2}' -f (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'), $Port, $Task)
}
'@
    Set-Content -LiteralPath $WatchdogPs1 -Value $watch -Encoding UTF8
    $wAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$WatchdogPs1`" -Port $Port -Task $OwnerTask -Root `"$Root`""
    $wTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $wSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $WatchTask -Action $wAction -Trigger $wTrigger -Settings $wSettings -Principal $principal -Force | Out-Null
}

function Get-OwnerProcesses {
    $py = (Join-Path $PyDir 'pythonw.exe')
    return @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -and ($_.ExecutablePath -ieq $py) })
}

function Stop-OwnerDoor {
    foreach ($t in @($WatchTask, $OwnerTask)) { if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue } }
    foreach ($p in (Get-OwnerProcesses)) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
}

# ---------------------------------------------------------------- Install
function Install-Owner {
    Assert-NotAdmin
    if (-not $EdgeHubUrl -or -not $EdgeHubTokenFile) { throw 'The cloud ESTOP is mandatory on the owner instance: give -EdgeHubUrl and -EdgeHubTokenFile (there is no opt-out).' }
    if (-not (Test-Path -LiteralPath $EdgeHubTokenFile)) { throw "EdgeHubTokenFile not readable: $EdgeHubTokenFile" }
    if ($TokenDays -lt 1 -or $TokenDays -gt 90) { throw '-TokenDays must be 1 to 90.' }
    if ($Port -ne 8751) { Say "Note: -Port $Port is not the designed 8751; agents must be pointed at it." }
    Initialize-Folders
    Say "pc-local owner install started (user $(Get-CurrentUserName), root $Root)."
    Backup-Existing
    Stop-OwnerDoor
    $script:PythonZipHashUsed = $null
    Install-BundledPython
    Copy-AppFiles
    # Keep run_command off: nothing sets the variable; clear it if an earlier session left it.
    if ([Environment]::GetEnvironmentVariable($RunCommandVar, 'User')) {
        [Environment]::SetEnvironmentVariable($RunCommandVar, $null, 'User'); Say "Cleared user-level $RunCommandVar (run_command stays off)."
    }
    if ([Environment]::GetEnvironmentVariable($RunCommandVar, 'Machine')) { Warn "Machine-level $RunCommandVar is set; this script needs admin to clear it, so remove it yourself." }
    New-OrKeepTokens
    Register-OwnerTasks
    $hash = $script:PythonZipHashUsed
    $old = Read-Record
    if (-not $hash -and $old -and $old.PSObject.Properties['python_zip_sha256']) { $hash = $old.python_zip_sha256 }
    [ordered]@{ installed = (Get-Date).ToUniversalTime().ToString('o'); port = $Port; agents = @($Agents); python_zip_sha256 = $hash; root = $Root } |
        ConvertTo-Json | Set-Content -LiteralPath $RecordFile -Encoding UTF8
    Start-ScheduledTask -TaskName $OwnerTask
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline -and -not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) { Start-Sleep -Milliseconds 500 }
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { Say "Door is listening on 127.0.0.1:$Port." }
    else { Warn "Task started but port $Port is not listening yet. Check state\ for a start-up log, then run -Mode Verify." }
    Say 'Install finished. Next: file each handoff token in the agent vault, then run -Mode Verify.'
}

# ---------------------------------------------------------------- Verify
function Send-Probe([hashtable]$Headers, [string]$HostHeader, [string]$Method, [string]$Body) {
    Add-Type -AssemblyName System.Net.Http
    $client = New-Object System.Net.Http.HttpClient
    $client.Timeout = [TimeSpan]::FromSeconds(15)
    try {
        $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::new($Method)), "http://127.0.0.1:$Port/mcp"
        if ($HostHeader) { $req.Headers.Host = $HostHeader }
        foreach ($k in $Headers.Keys) { [void]$req.Headers.TryAddWithoutValidation($k, [string]$Headers[$k]) }
        if ($Body) { $req.Content = New-Object System.Net.Http.StringContent ($Body, [Text.Encoding]::UTF8, 'application/json') }
        try { return [int]$client.SendAsync($req).GetAwaiter().GetResult().StatusCode } catch { return 0 }
    } finally { $client.Dispose() }
}

# Like Send-Probe but returns the response body ('' on failure), for checks that read a JSON-RPC result.
function Send-ProbeBody([hashtable]$Headers, [string]$Body) {
    Add-Type -AssemblyName System.Net.Http
    $client = New-Object System.Net.Http.HttpClient
    $client.Timeout = [TimeSpan]::FromSeconds(15)
    try {
        $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::Post), "http://127.0.0.1:$Port/mcp"
        foreach ($k in $Headers.Keys) { [void]$req.Headers.TryAddWithoutValidation($k, [string]$Headers[$k]) }
        $req.Content = New-Object System.Net.Http.StringContent ($Body, [Text.Encoding]::UTF8, 'application/json')
        try { return [string]$client.SendAsync($req).GetAwaiter().GetResult().Content.ReadAsStringAsync().GetAwaiter().GetResult() } catch { return '' }
    } finally { $client.Dispose() }
}

function Test-Owner {
    Assert-NotAdmin
    if (-not (Test-Path -LiteralPath $Root)) { Fail "Not installed ($Root missing)."; exit 1 }
    # 1. Tasks
    foreach ($t in @($OwnerTask, $WatchTask)) {
        $task = Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
        if (-not $task) { Fail "Task $t is missing"; continue }
        if ($task.State -eq 'Disabled') { Fail "Task $t is disabled" } else { Pass "Task $t exists ($($task.State))" }
        if ($t -eq $OwnerTask) {
            $s = $task.Settings
            if ($s.RestartCount -ge 1) { Pass "$t restarts on failure ($($s.RestartCount) times)" } else { Fail "$t has no restart-on-failure" }
            if ($task.Principal.RunLevel -eq 'Highest') { Fail "$t runs elevated; it must run as you, limited" } else { Pass "$t runs limited, not elevated" }
        }
    }
    # 2. Port bound to loopback only
    $listen = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    if ($listen.Count -eq 0) { Fail "Nothing is listening on port $Port" }
    else {
        $nonLoop = @($listen | Where-Object { $_.LocalAddress -ne '127.0.0.1' })
        if ($nonLoop.Count -gt 0) { Fail "Port $Port is listening on $(($nonLoop | ForEach-Object { $_.LocalAddress }) -join ', '), not only 127.0.0.1" }
        else { Pass "Port $Port listens on 127.0.0.1 only" }
    }
    # 3. No tunnel or firewall rule for the port
    $fw = @(Get-NetFirewallRule -Direction Inbound -Enabled True -Action Allow -ErrorAction SilentlyContinue |
        Where-Object { ($_ | Get-NetFirewallPortFilter -ErrorAction SilentlyContinue).LocalPort -contains "$Port" })
    if ($fw.Count -gt 0) { Fail "An inbound firewall allow rule covers port ${Port}: $(($fw | ForEach-Object { $_.DisplayName }) -join ', ')" } else { Pass "No inbound firewall allow rule for port $Port" }
    # 4. run_command off
    $rc = [Environment]::GetEnvironmentVariable($RunCommandVar, 'User')
    if (-not $rc -and -not [Environment]::GetEnvironmentVariable($RunCommandVar, 'Machine')) { Pass "$RunCommandVar is unset (run_command off)" } else { Fail "$RunCommandVar is set" }
    # 5. tokens.json has digests only
    if (-not (Test-Path -LiteralPath $TokensFile)) { Fail 'state\tokens.json is missing' }
    else {
        $secrets = @(Get-ChildItem -LiteralPath $Handoff -Filter '*.token' -ErrorAction SilentlyContinue | ForEach-Object { (Get-Content -LiteralPath $_.FullName -Raw).Trim() })
        $problems = @(Get-TokenFileProblems $TokensFile $secrets)
        if ($problems.Count -eq 0) { Pass 'tokens.json holds SHA-256 digests only, Full profile only' } else { foreach ($p in $problems) { Fail "tokens.json: $p" } }
        foreach ($e in @(Read-TokenList $TokensFile)) {
            if (-not (Test-EntryCurrent $e 0)) { Fail "Token for $($e.name) has expired; run Install with -Rotate $($e.name)" }
            elseif (-not (Test-EntryCurrent $e 14)) { Warn "Token for $($e.name) expires within 14 days ($($e.expires))" }
        }
        if (Test-Path -LiteralPath $LogFile) { if ((Get-Content -LiteralPath $LogFile -Raw) -match $TokenPattern) { Fail 'install.log contains token-shaped text' } else { Pass 'install.log has no token-shaped text' } }
        if (@($secrets).Count -gt 0) { Warn "$(@($secrets).Count) handoff token file(s) still in $Handoff; file them in the vaults and delete them" }
    }
    # 6. Host / Origin refusal, DISABLED honoured
    $rpc = '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
    $good = $null
    if ($TokenFromFile) {
        if (-not (Test-Path -LiteralPath $TokenFromFile)) { Fail "-TokenFromFile not found: $TokenFromFile" } else { $good = (Get-Content -LiteralPath $TokenFromFile -Raw).Trim() }
    }
    $auth = @{}
    if ($good) { $auth = @{ Authorization = "Bearer $good" } }
    if ($listen.Count -gt 0) {
        $bad = Send-Probe $auth 'evil.example:8751' 'POST' $rpc
        if ($bad -ge 400 -or $bad -eq 0) { Pass "Wrong Host header refused (status $bad)" } else { Fail "Wrong Host header was accepted (status $bad)" }
        $org = Send-Probe ($auth + @{ Origin = 'http://evil.example' }) '' 'POST' $rpc
        if ($org -ge 400 -or $org -eq 0) { Pass "Request with an Origin header refused (status $org)" } else { Fail "Request with an Origin header was accepted (status $org)" }
        if ($good) {
            $ok = Send-Probe $auth '' 'POST' $rpc
            if ($ok -eq 200) { Pass 'Valid token, correct Host, no Origin: accepted (so the refusals above are real, not just 401)' } else { Fail "Valid request got status $ok" }
            $flag = Join-Path $State 'DISABLED'
            $had = Test-Path -LiteralPath $flag
            try {
                if (-not $had) { Set-Content -LiteralPath $flag -Value 'verify' -Encoding ASCII }
                Start-Sleep -Milliseconds 500
                # tools/list is not gated; probe a harmless tool call and read its JSON result (refusals are HTTP 200 + isError).
                $call = '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"pc_status","arguments":{}}}'
                $txt = Send-ProbeBody $auth $call
                # Pass only on a real reply that names the DISABLED switch (not a connection failure or another refusal).
                $refused = $false
                if ($txt) {
                    try {
                        $j = $txt | ConvertFrom-Json
                        $res = $j.PSObject.Properties['result']
                        $isErr = $res -and $res.Value -and $res.Value.PSObject.Properties['isError'] -and $res.Value.isError
                        $refused = [bool]($isErr -and ($txt -match 'switched off on this PC'))
                    } catch { $refused = $false }
                }
                if ($refused) { Pass 'DISABLED file honoured (pc_status refused)' } else { Fail 'Door still runs tools with a DISABLED file present' }
            } finally { if (-not $had) { Remove-Item -LiteralPath $flag -Force -ErrorAction SilentlyContinue } }
        } else {
            Warn 'Without -TokenFromFile the Host/Origin checks cannot be told apart from a plain 401, and the DISABLED check is skipped.'
        }
    }
    if ($script:Failures -eq 0) { Say "All checks passed ($script:Warnings warning(s))." } else { Say "$script:Failures check(s) failed."; exit 1 }
}

# ---------------------------------------------------------------- Uninstall
function Uninstall-Owner {
    Assert-NotAdmin
    Say 'pc-local owner uninstall started.'
    Stop-OwnerDoor
    foreach ($t in @($WatchTask, $OwnerTask)) {
        if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $t -Confirm:$false; Say "Removed task $t." }
    }
    if (Test-Path -LiteralPath $Handoff) { Remove-Item -Recurse -Force -LiteralPath $Handoff; Say 'Deleted leftover handoff token files.' }
    if ($Purge) {
        if (Test-Path -LiteralPath $Root) { Remove-Item -Recurse -Force -LiteralPath $Root }
        Write-Host "Purged $Root (state, tokens, logs, backups). Tokens in agent vaults are now dead; delete those items."
    } else {
        Say "Kept $State (tokens.json, audit log) and the install folder. Use -Purge to delete them. Tokens in the agent vaults still match tokens.json until you purge."
    }
}

# ---------------------------------------------------------------- SelfCheck (offline, touches nothing)
function Test-SelfCheck {
    function Check([string]$Name, [bool]$Cond) { if ($Cond) { Pass $Name } else { Fail $Name } }
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('pclocal-selfcheck-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        Check 'SHA-256 of "abc" is the known value' ((Get-Sha256Hex 'abc') -eq 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
        $t1 = New-AgentToken; $t2 = New-AgentToken
        Check 'tokens look like pcl_ plus 43 chars and differ' (($t1 -match '^pcl_[A-Za-z0-9_-]{43}$') -and ($t1 -ne $t2))
        $f = Join-Path $tmp 'file.bin'; [IO.File]::WriteAllText($f, 'abc', [Text.Encoding]::ASCII)
        $threw = $false; try { Assert-FileSha256 $f 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad' } catch { $threw = $true }
        Check 'file hash check accepts the right hash' (-not $threw)
        $threw = $false; try { Assert-FileSha256 $f ('0' * 64) } catch { $threw = $true }
        Check 'file hash check refuses a wrong hash' $threw
        $threw = $false; try { Assert-FileSha256 $f '' } catch { $threw = $true }
        Check 'file hash check refuses an empty hash' $threw
        $tf = Join-Path $tmp 'tokens.json'
        $e = New-TokenEntry 'Codex' $t1 90
        Write-TokenList $tf @([pscustomobject]$e)
        Check 'tokens.json written by the script is clean' (@(Get-TokenFileProblems $tf @($t1)).Count -eq 0)
        Check 'tokens.json does not contain the raw token' (-not (Get-Content -LiteralPath $tf -Raw).Contains($t1))
        Check 'round trip keeps the digest' ((Read-TokenList $tf)[0].sha256 -eq (Get-Sha256Hex $t1))
        Check 'a fresh 90-day token counts as current with 7 days margin' (Test-EntryCurrent (Read-TokenList $tf)[0] 7)
        $old = [pscustomobject]@{ name = 'X'; profile = 'Full'; sha256 = ('a' * 64); expires = '2020-01-01T00:00:00Z' }
        Check 'an expired token is not current' (-not (Test-EntryCurrent $old 0))
        $badf = Join-Path $tmp 'bad.json'
        Set-Content -LiteralPath $badf -Value (@{ version = 1; tokens = @(@{ name = 'Codex'; profile = 'Full'; sha256 = ('a' * 64); expires = '2030-01-01T00:00:00Z'; token = $t1 }) } | ConvertTo-Json -Depth 5)
        Check 'a tokens.json with a raw token is flagged' (@(Get-TokenFileProblems $badf @()).Count -ge 2)
        $nonfull = Join-Path $tmp 'nf.json'
        Set-Content -LiteralPath $nonfull -Value (@{ version = 1; tokens = @(@{ name = 'D'; profile = 'Everyday'; sha256 = ('a' * 64); expires = '2030-01-01T00:00:00Z' }) } | ConvertTo-Json -Depth 5)
        Check 'a non-Full profile on the owner instance is flagged' (@(Get-TokenFileProblems $nonfull @()).Count -eq 1)
        Check 'log redaction removes token text' ((Remove-TokenText "x $t1 y") -eq 'x pcl_[redacted] y')
        $savedUrl = $script:EdgeHubUrl; $savedFile = $script:EdgeHubTokenFile
        $script:EdgeHubUrl = 'https://hub.invalid'; $script:EdgeHubTokenFile = $nonfull
        try { $args1 = Get-ServerArguments } finally { $script:EdgeHubUrl = $savedUrl; $script:EdgeHubTokenFile = $savedFile }
        $script:EdgeHubUrl = ''; $script:EdgeHubTokenFile = ''
        $threw = $false; try { $null = Get-ServerArguments } catch { $threw = $true }
        $script:EdgeHubUrl = $savedUrl; $script:EdgeHubTokenFile = $savedFile
        Check 'server arguments throw without the cloud ESTOP settings' $threw
        Check 'server arguments bind the owner port and name no 0.0.0.0' (($args1 -match "--port $Port") -and ($args1 -notmatch '0\.0\.0\.0'))
        $errs = $null; $null = [System.Management.Automation.Language.Parser]::ParseFile($PSCommandPath, [ref]$null, [ref]$errs)
        Check 'this script parses without errors' (-not $errs -or $errs.Count -eq 0)
    } finally { Remove-Item -Recurse -Force -LiteralPath $tmp -ErrorAction SilentlyContinue }
    if ($script:Failures -eq 0) { Say 'SelfCheck passed.' } else { Say "$script:Failures self-check(s) failed."; exit 1 }
}

switch ($Mode) {
    'Install'   { Install-Owner }
    'Verify'    { Test-Owner }
    'Uninstall' { Uninstall-Owner }
    'SelfCheck' { Test-SelfCheck }
}
