# Guard tripwire (agent estate plan v6, stage 1.4). Built 21 Nov 2026 by Claude Code (estate coordinator).
# Run by daily-rules-check.ps1 -Tripwire every 15 minutes. It compares each guard file (or the guarded part of a
# mixed settings file) with the approved baseline.
#   unchanged guard part            -> refresh the last-good copy if the rest of the file moved; stay silent
#   changed, covered by a live claim -> one amber alert; nothing restored; Josh accepts or the claim expires
#   changed, no claim                -> copy the changed file to quarantine, restore the last-good copy (OnChange
#                                       = restore) or leave it (OnChange = alert), and send one red alert
# 9 Dec 2026 (Josh): a claim file is no longer needed. Alert-only entries (OnChange = alert, the mode set in the local
# guards.json) raise their alert but are never counted as hard problems (so the run exits 0 for them), and nothing is
# ever restored for them. Entries explicitly set to OnChange = restore keep restoring and keep counting as problems.
# NoCopy = true: the file holds plain-text secrets, so no copy is kept here; alert only until stage 1.8.
# It also alerts when the file count under Backups drops.
# Claims: <Root>\..\claims\*.json  { "agent": "...", "task": "...", "paths": ["C:\\..."], "expires": "2026-11-22T20:00:00" }
# Josh, 19 Dec 2026 (guard strip): any agent may run -Accept, -Init and -PauseHours; -ApprovedBy is optional and takes
# any name (it defaults to "agent <user>"). Guard changes reach main through reviewed PRs, and the deploy that copies
# them to the live install runs -Accept for the files it wrote, so the tripwire then treats them as approved:
#   post-deploy:  guard-tripwire.ps1 -Accept "<path>;<path>" -ApprovedBy "deploy <PR or sha>"
# An unclaimed change that no deploy accepted is still restored (OnChange = restore) and alerted, and every -Accept,
# -Init and -PauseHours still sends Josh one AMBER notice (information only, no reply needed).
# Accept a change:  guard-tripwire.ps1 -Accept <path> [-ApprovedBy "deploy PR 123"]
# Rebuild the whole baseline: guard-tripwire.ps1 -Init [-ApprovedBy "..."]
# One-line release (pause for 2 hours, expires by itself, capped at 4): guard-tripwire.ps1 -PauseHours 2
[CmdletBinding()]
param(
  [string]$Root = 'C:\Users\joshs\Backups\claude-work\agent-estate\tripwire',
  [string]$BackupsRoot = 'C:\Users\joshs\Backups',
  [string]$GitRepoRoot = 'C:\Users\joshs\ai-rules',
  [switch]$Init, [string[]]$Accept, [string]$ApprovedBy,
  [double]$PauseHours = -1, [switch]$ReportOnly, [switch]$NoNotification,
  [switch]$Fast, [switch]$FullBackupsCheck,
  [string]$Notifier = 'C:\Users\joshs\AppData\Local\hermes\pc-control\notify-josh.ps1'
)
$ErrorActionPreference = 'Stop'
# Always run under Windows PowerShell 5.1 (what the scheduler uses), so fingerprints of settings sections match.
if ($PSVersionTable.PSEdition -eq 'Core') {
  $pass = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath)
  foreach ($k in $PSBoundParameters.Keys) {
    $v = $PSBoundParameters[$k]
    if ($v -is [switch]) { if ($v) { $pass += "-$k" } } elseif ($v -is [array]) { $pass += "-$k"; $pass += ($v -join ';') } else { $pass += "-$k"; $pass += [string]$v }
  }
  & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" @pass
  exit $LASTEXITCODE
}
$guardsFile = Join-Path $Root 'guards.json'
$baseFile = Join-Path $Root 'baseline.json'
$stateFile = Join-Path $Root 'state.json'
$goodDir = Join-Path $Root 'good'
$quarDir = Join-Path $Root 'quarantine'
$logFile = Join-Path $Root 'tripwire.log'
$claimsDir = Join-Path (Split-Path -Parent $Root) 'claims'

function Write-TripLog([string]$m) { Add-Content -LiteralPath $logFile -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding UTF8 }
function Get-Sha([byte[]]$b) { $h = [Security.Cryptography.SHA256]::Create(); try { [BitConverter]::ToString($h.ComputeHash($b)).Replace('-', '') } finally { $h.Dispose() } }
function Get-ShaText([string]$s) { Get-Sha ([Text.Encoding]::UTF8.GetBytes($s)) }
function Get-SafeName([string]$p) { ($p -replace '[:\\/]', '_') }
function Read-JsonFile([string]$p, $default) {
  if (-not (Test-Path -LiteralPath $p)) { return $default }
  $raw = [IO.File]::ReadAllText($p)
  if ([string]::IsNullOrWhiteSpace($raw)) { return $default }
  $parsed = ConvertFrom-Json -InputObject $raw
  $parsed
}
function Save-JsonFile([string]$p, $o) {
  $tmp = "$p.tmp"
  [IO.File]::WriteAllText($tmp, ($o | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding($false)))
  Move-Item -LiteralPath $tmp -Destination $p -Force
}
function Save-AlertQuarantine([string]$SourcePath, [string]$FileHash) {
  if ([string]::IsNullOrWhiteSpace($FileHash) -or $FileHash -notmatch '^[A-Fa-f0-9]{64}$') {
    throw "invalid file hash for alert quarantine: $FileHash"
  }
  $pathHash = (Get-ShaText ($SourcePath.ToLowerInvariant())).Substring(0, 12).ToLowerInvariant()
  $dest = Join-Path $quarDir ("alert-{0}-{1}" -f $pathHash, $FileHash.ToLowerInvariant())
  if (Test-Path -LiteralPath $dest) {
    $item = Get-Item -LiteralPath $dest -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
      throw "refusing reparse point in quarantine: $dest"
    }
    return $dest
  }
  $stage = Join-Path $quarDir (".stage-{0}-{1}" -f $PID, [guid]::NewGuid().ToString('N'))
  try {
    Copy-Item -LiteralPath $SourcePath -Destination $stage -Force
    $stageItem = Get-Item -LiteralPath $stage -Force
    if (($stageItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
      throw "refusing reparse point copy: $SourcePath"
    }
    $actual = Get-Sha ([IO.File]::ReadAllBytes($stage))
    if ($actual -ine $FileHash) {
      throw "quarantine hash mismatch for $SourcePath"
    }
    Move-Item -LiteralPath $stage -Destination $dest -Force
    return $dest
  } finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue }
  }
}
function ConvertTo-Table($o) { $t = @{}; if ($null -ne $o) { foreach ($p in $o.PSObject.Properties) { $t[$p.Name] = $p.Value } }; $t }

function Restore-JsonGuardKeys([string]$TargetPath, [string]$GoodPath, [string[]]$Select) {
  $curRaw = [IO.File]::ReadAllText($TargetPath)
  $curObj = ConvertFrom-Json -InputObject $curRaw -ErrorAction Stop
  if ($null -eq $curObj -or $curObj -is [System.Array] -or $curObj -isnot [pscustomobject]) { throw 'not a JSON object' }
  $goodObj = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($GoodPath)) -ErrorAction Stop
  if ($null -eq $goodObj -or $goodObj -is [System.Array] -or $goodObj -isnot [pscustomobject]) { throw 'good is not a JSON object' }
  foreach ($sel in @($Select)) {
    if ([string]::IsNullOrWhiteSpace($sel)) { continue }
    $parts = @($sel -split '\.')
    $goodParent = $goodObj
    $hasGood = $true
    for ($idx = 0; $idx -lt ($parts.Length - 1); $idx++) {
      $seg = $parts[$idx]
      if ($null -eq $goodParent -or $goodParent -isnot [pscustomobject] -or $goodParent.PSObject.Properties.Match($seg).Count -eq 0) {
        $hasGood = $false; break
      }
      $goodParent = $goodParent.$seg
    }
    $leaf = $parts[-1]
    if ($hasGood -and $null -ne $goodParent -and $goodParent -is [pscustomobject] -and $goodParent.PSObject.Properties.Match($leaf).Count -gt 0) {
      $val = $goodParent.$leaf
      $curParent = $curObj
      for ($idx = 0; $idx -lt ($parts.Length - 1); $idx++) {
        $seg = $parts[$idx]
        if ($curParent.PSObject.Properties.Match($seg).Count -eq 0 -or $curParent.$seg -isnot [pscustomobject]) {
          Add-Member -InputObject $curParent -NotePropertyName $seg -NotePropertyValue ([pscustomobject]@{}) -Force
        }
        $curParent = $curParent.$seg
      }
      if ($curParent.PSObject.Properties.Match($leaf).Count -gt 0) { $curParent.$leaf = $val }
      else { Add-Member -InputObject $curParent -NotePropertyName $leaf -NotePropertyValue $val -Force }
    } else {
      $curParent = $curObj
      for ($idx = 0; $idx -lt ($parts.Length - 1); $idx++) {
        $seg = $parts[$idx]
        if ($null -eq $curParent -or $curParent -isnot [pscustomobject] -or $curParent.PSObject.Properties.Match($seg).Count -eq 0) {
          $curParent = $null; break
        }
        $curParent = $curParent.$seg
      }
      if ($null -ne $curParent -and $curParent -is [pscustomobject] -and $curParent.PSObject.Properties.Match($leaf).Count -gt 0) {
        $curParent.PSObject.Properties.Remove($leaf) | Out-Null
      }
    }
  }
  $compress = ($curRaw -notmatch "`n")
  $outJson = if ($compress) { ConvertTo-Json -InputObject $curObj -Depth 30 -Compress } else { ConvertTo-Json -InputObject $curObj -Depth 30 }
  [IO.File]::WriteAllText($TargetPath, $outJson, (New-Object Text.UTF8Encoding($false)))
}

# The guarded part of a file, as text. Mode file = every byte; the others pick the guard lines out of a mixed file.
function Get-GuardPartFromBytes($g, [byte[]]$bytes) {
  $fileHash = Get-Sha $bytes
  if ($g.Mode -eq 'file') { return [pscustomobject]@{ Part = $fileHash; File = $fileHash } }
  $text = [Text.Encoding]::UTF8.GetString($bytes)
  $lines = $text -split "\r?\n"
  $picked = New-Object System.Collections.Generic.List[string]
  switch ($g.Mode) {
    'json' {
      $obj = ConvertFrom-Json -InputObject $text
      foreach ($sel in $g.Select) {
        $node = $obj
        foreach ($k in ($sel -split '\.')) { if ($null -ne $node) { $node = $node.$k } }
        $picked.Add($sel + '=' + ($(if ($null -eq $node) { '<absent>' } else { $node | ConvertTo-Json -Depth 30 -Compress })))
      }
    }
    'lines' { foreach ($l in $lines) { foreach ($rx in $g.Select) { if ($l -match $rx) { $picked.Add($l.TrimEnd()); break } } } }
    'yaml' {
      $on = $false
      foreach ($l in $lines) {
        if ($l -match '^([A-Za-z_][\w-]*):') { $on = ($g.Select -contains $Matches[1]) }
        elseif ($l -match '^\S' -and $l -notmatch '^#') { $on = $false }
        # Blank and comment-only lines are not settings (lane B, 22 Nov): rewriting a file with an extra trailing
        # newline used to count as a change to the guarded section.
        if ($on -and $l -notmatch '^\s*(#|$)') { $picked.Add($l.TrimEnd()) }
      }
    }
    'md' {
      $level = 0
      foreach ($l in $lines) {
        if ($l -match '^(#+)\s+(.*)$') {
          $depth = $Matches[1].Length; $title = $Matches[2]
          if ($level -gt 0 -and $depth -le $level) { $level = 0 }
          if ($level -eq 0) { foreach ($rx in $g.Select) { if ($title -match $rx) { $level = $depth; break } } }
        }
        if ($level -gt 0) { $picked.Add($l.TrimEnd()) }
      }
    }
    default { throw "unknown guard mode '$($g.Mode)' for $($g.Path)" }
  }
  if ($picked.Count -eq 0) { $picked.Add('<guard part absent>') }
  [pscustomobject]@{ Part = (Get-ShaText ($picked -join "`n")); File = $fileHash }
}

function Get-GuardPart($g) {
  Get-GuardPartFromBytes $g ([IO.File]::ReadAllBytes($g.Path))
}

# D7: Approved copy for git-tracked ai-rules guard files is origin/main (refreshed automatically on git pull).
function Get-GitMainBlob($g) {
  if ([string]::IsNullOrWhiteSpace($GitRepoRoot) -or -not (Test-Path -LiteralPath (Join-Path $GitRepoRoot '.git'))) { return $null }
  $srcProp = if ($g.PSObject.Properties.Match('Source').Count -gt 0) { [string]$g.Source } else { '' }
  if ($srcProp -ieq 'baseline') { return $null }
  $repoNorm = ([IO.Path]::GetFullPath($GitRepoRoot)).TrimEnd('\') + '\'
  $fileNorm = [IO.Path]::GetFullPath($g.Path)
  if ($srcProp -ine 'git-main' -and -not $fileNorm.StartsWith($repoNorm, [StringComparison]::OrdinalIgnoreCase)) { return $null }
  if (-not $fileNorm.StartsWith($repoNorm, [StringComparison]::OrdinalIgnoreCase)) { return $null }
  $rel = $fileNorm.Substring($repoNorm.Length).Replace('\', '/')
  try {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'git'
    $psi.Arguments = "-C `"$($GitRepoRoot.TrimEnd('\'))`" show `"origin/main:$rel`""
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $p = [System.Diagnostics.Process]::Start($psi)
    $ms = New-Object System.IO.MemoryStream
    $p.StandardOutput.BaseStream.CopyTo($ms)
    $p.WaitForExit(10000) | Out-Null
    if ($p.ExitCode -ne 0 -or $ms.Length -eq 0) { return $null }
    return ,$ms.ToArray()
  } catch {
    return $null
  }
}

function Get-LiveClaim([string]$path) {
  if (-not (Test-Path -LiteralPath $claimsDir)) { return $null }
  foreach ($f in (Get-ChildItem -LiteralPath $claimsDir -Filter *.json -File)) {
    try {
      $c = Read-JsonFile $f.FullName $null
      if ($null -eq $c -or [string]::IsNullOrWhiteSpace($c.agent) -or [string]::IsNullOrWhiteSpace($c.task)) { continue }
      $exp = [datetime]$c.expires
      # A claim lasts 12 hours at most from when its file was first made, whatever it says (lane B review,
      # 21 Nov 2026: was 48 hours from the last save, so re-saving a claim renewed it for ever).
      $born = if ($f.CreationTime -lt $f.LastWriteTime) { $f.CreationTime } else { $f.LastWriteTime }
      if ($exp -lt (Get-Date) -or (Get-Date) -gt $born.AddHours(12)) { continue }
      foreach ($p in @($c.paths)) { if ($p -and ($p -replace '/', '\') -ieq $path) { return $c } }
    } catch { continue }
  }
  $null
}

# Message shape (lane J format, 22 Nov 2026): "<RED|AMBER|OK>: <what>. Where: ... Since: ... What to do: ...", under 400 characters.
function Format-TripText([string]$colour, [string]$what, [string]$next) {
  if ($what.Length -gt 230) { $what = $what.Substring(0, 227) + '...' }
  "${colour}: $($what.TrimEnd('.')). Where: guard tripwire on the PC. Since: $(Get-Date -Format 'HH:mm'). What to do: $next"
}
function Send-TripAlert([string]$colour, [string]$what, [string]$did, [string]$next, [string]$Key = '', [double]$CooldownHours = 6) {
  $fp = Get-ShaText "$colour|$Key|$what"
  if (-not $ReportOnly -and $null -ne $script:state -and $script:state.ContainsKey('alertFingerprints')) {
    $prevAt = $script:state['alertFingerprints'][$fp]
    if ($prevAt) {
      try {
        if (([datetime]$prevAt) -gt (Get-Date).AddHours(-$CooldownHours)) { return $false }
      } catch {}
    }
  }
  $text = Format-TripText $colour "$($what.TrimEnd('.')). $did" $next
  Write-TripLog ("ALERT " + ($text -replace "`n", ' | '))
  if ($NoNotification -or $ReportOnly) {
    if (-not $ReportOnly -and $null -ne $script:state -and $script:state.ContainsKey('alertFingerprints')) {
      $script:state['alertFingerprints'][$fp] = (Get-Date).ToString('s')
    }
    return $true
  }
  if (-not (Test-Path -LiteralPath $Notifier)) {
    Write-TripLog 'alert could not be queued (notifier missing)'
    return $false
  }
  try {
    $global:LASTEXITCODE = 0
    & $Notifier $text | Out-Null
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
      Write-TripLog "alert could not be queued (exit $LASTEXITCODE)"
      return $false
    }
    if ($null -ne $script:state -and $script:state.ContainsKey('alertFingerprints')) {
      $script:state['alertFingerprints'][$fp] = (Get-Date).ToString('s')
    }
    return $true
  } catch {
    Write-TripLog 'alert could not be queued'
    return $false
  }
}

New-Item -ItemType Directory -Force $Root, $goodDir, $quarDir, $claimsDir | Out-Null
$liveRoot = ($Root.TrimEnd('\') -ieq 'C:\Users\joshs\Backups\claude-work\agent-estate\tripwire')
$mutexName = if ($liveRoot) { 'Global\JoshGuardTripwire' } else { 'Global\JoshGuardTripwire_' + (Get-ShaText ($Root.TrimEnd('\').ToLowerInvariant())).Substring(0, 12) }
$isControl = ($Init -or $Accept -or ($PauseHours -ge 0))
$tripMutex = New-Object System.Threading.Mutex($false, $mutexName)
$mutexHeld = $false
$exitCode = 0
try {
  try {
    $waitMs = if ($isControl) { 10000 } else { 0 }
    $mutexHeld = $tripMutex.WaitOne($waitMs)
  } catch [System.Threading.AbandonedMutexException] {
    $mutexHeld = $true
    Write-TripLog 'recovered abandoned tripwire mutex'
  }
  if (-not $mutexHeld) {
    if ($isControl) { throw "tripwire mutex '$mutexName' held by another run; retry shortly" }
    Write-TripLog 'skipped: mutex held by another guard-tripwire run'
    [pscustomobject]@{ Guards = 0; Paused = $false; BackupsFiles = 0; Problems = $(if ($ReportOnly) { @('scan skipped: mutex-held') } else { @() }); SoftChanges = 0; PrunedAlerted = 0; Skipped = 'mutex-held' } | ConvertTo-Json -Depth 4
    $exitCode = 0
  } else {
$refreshes = @{}
$baseline = ConvertTo-Table (Read-JsonFile $baseFile $null)
$state = ConvertTo-Table (Read-JsonFile $stateFile $null)
if (-not $state.ContainsKey('alerted')) { $state['alerted'] = @{} } else { $state['alerted'] = ConvertTo-Table $state['alerted'] }
if (-not $state.ContainsKey('alertFingerprints')) { $state['alertFingerprints'] = @{} } else { $state['alertFingerprints'] = ConvertTo-Table $state['alertFingerprints'] }
# Prune stale alert fingerprints older than 24 hours.
foreach ($fk in @($state['alertFingerprints'].Keys)) {
  try { if (([datetime]$state['alertFingerprints'][$fk]) -lt (Get-Date).AddHours(-24)) { $state['alertFingerprints'].Remove($fk) | Out-Null } }
  catch { $state['alertFingerprints'].Remove($fk) | Out-Null }
}
# Review fix (lane B, 21 Nov 2026): on the live tripwire, -Accept, -Init and -PauseHours always tell Josh,
# whatever -NoNotification or -Notifier say, so an agent cannot quietly bless its own change or pause the watch.
function Send-ControlAlert([string]$what) {
  Write-TripLog ("ALERT CONTROL " + $what)
  $n = if ($liveRoot) { 'C:\Users\joshs\AppData\Local\hermes\pc-control\notify-josh.ps1' } else { $Notifier }
  if (-not $liveRoot -and $NoNotification) { return }
  if (Test-Path -LiteralPath $n) { try { & $n (Format-TripText 'AMBER' $what 'nothing; for information. Set ESTOP if this was not expected.') | Out-Null } catch { Write-TripLog 'control alert could not be queued' } }
}

function Restore-MissingGuardList([string]$gl) {
  try {
    if ($isControl -or $ReportOnly -or ($state['pausedUntil'] -and [datetime]$state['pausedUntil'] -gt (Get-Date))) {
      throw 'Recovery disabled for this run'
    }
    $expected = $baseline[$gl].File
    if (-not $expected) { throw 'Missing approved guard-list fingerprint' }
    $bytes = [IO.File]::ReadAllBytes((Join-Path $goodDir (Get-SafeName $gl)))
    if ((Get-Sha $bytes) -ne $expected) { throw 'Guard-list backup does not match approval' }
    # Publish precisely the bytes checked above. Never replace a concurrently recreated list.
    $tmp = "$gl.$([guid]::NewGuid()).tmp"
    try {
      [IO.File]::WriteAllBytes($tmp, $bytes)
      [IO.File]::Move($tmp, $gl)
    } finally { if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) } }
  } catch {
    [void](Send-TripAlert 'RED' 'guards.json is missing.' 'The scan cannot proceed.' 'Check the approved backup and run state.' -Key "$gl|missing-blocked")
    throw
  }
  [void](Send-TripAlert 'RED' 'guards.json was missing.' 'Restored the approved guard list before scanning.' 'Investigate the removal.' -Key "$gl|missing-restored")
}
if (-not (Test-Path -LiteralPath $guardsFile)) {
  try {
    Restore-MissingGuardList ([IO.Path]::GetFullPath($guardsFile))
  } catch {
    # Persist Send-TripAlert's cooldown fingerprint so blocked 15-minute runs do not re-alert every run.
    if (-not $ReportOnly) { try { Save-JsonFile $stateFile $state } catch { Write-TripLog 'could not save alert cooldown state' } }
    throw
  }
}

# Review fix: the guard list is checked against its own baseline BEFORE it is trusted. An unclaimed
# edit (for example one that deletes entries, its own included) is restored first, then the list is read.
if (-not ($Init -or $Accept) -and $PauseHours -lt 0) {
  $gl = [IO.Path]::GetFullPath($guardsFile)
  $glKey = @($baseline.Keys | Where-Object { $_ -ieq $gl })[0]
  $glGood = Join-Path $goodDir (Get-SafeName $gl)
  if ($glKey -and (Test-Path -LiteralPath $glGood)) {
    $glNow = Get-Sha ([IO.File]::ReadAllBytes($gl))
    if ($glNow -ne $baseline[$glKey].File -and $glNow -ne $baseline[$glKey].Part) {
      $paused0 = $false; if ($state['pausedUntil']) { try { $paused0 = ([datetime]$state['pausedUntil']) -gt (Get-Date) } catch {} }
      if (-not $paused0 -and -not $ReportOnly) {
        Copy-Item -LiteralPath $gl -Destination (Join-Path $quarDir ((Get-Date -Format 'yyyyMMdd-HHmmss') + '_' + (Get-SafeName $gl))) -Force
        Copy-Item -LiteralPath $glGood -Destination $gl -Force
        if ($state['alerted'][$gl] -ne "red:$glNow") {
          $sent = Send-TripAlert 'RED' "guards.json (the guard list) changed with no claim ($glNow)." 'Restored the approved list before checking; the changed one is in quarantine.' 'Reply to Claude Code or Hermes to accept or investigate.' -Key "$gl|$glNow"
          if ($sent) { $state['alerted'][$gl] = "red:$glNow" }
        }
      }
    }
  }
}
$guards = @(Read-JsonFile $guardsFile @())

# 19 Dec 2026 guard strip: -ApprovedBy is optional for every control action; it is kept only for the log and the notice.
if ([string]::IsNullOrWhiteSpace($ApprovedBy)) { $ApprovedBy = "agent $env:USERNAME" }
if ($PauseHours -ge 0) {
  $cappedHours = [Math]::Min($PauseHours, 4)
  $state['pausedUntil'] = (Get-Date).AddHours($cappedHours).ToString('s')
  Save-JsonFile $stateFile $state; Write-TripLog "paused until $($state['pausedUntil'])"
  Send-ControlAlert ("Tripwire paused until $($state['pausedUntil']) by $env:USERNAME" + $(if ($ApprovedBy) { " ($ApprovedBy)" } else { '' }) + '. Restores are held until then.')
  "tripwire paused until $($state['pausedUntil']) (lifts by itself; -PauseHours 0 lifts now)"
  $exitCode = 0
} elseif ($Init -or $Accept) {
  $n = 0
  # Several files may be accepted in one call, with one message to Josh (lane J, 22 Nov 2026: fewer alerts).
  # A list may also come as one string separated by ';' (how powershell -File passes it).
  $Accept = @($Accept | ForEach-Object { $_ -split ';' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
  $wanted = @($Accept | ForEach-Object { ($_ -replace '/', '\').ToLowerInvariant() })
  # Lane Q review of f71b393: check the whole list BEFORE anything is copied or written, so a refused call changes
  # nothing; and a blank -Accept (' ; ') is refused instead of accepting every guard like -Init.
  if ($PSBoundParameters.ContainsKey('Accept') -and $wanted.Count -eq 0) { throw 'no file named after -Accept (nothing accepted); use -Init to accept every guard' }
  $listed = @($guards | ForEach-Object { $_.Path.ToLowerInvariant() })
  $notFound = @($wanted | Where-Object { $listed -notcontains $_ })
  if ($notFound.Count) { throw "not on the guard list (nothing accepted): $($notFound -join ', ')" }
  # A named guard whose file is missing also refuses the whole batch (Codex review of PR 100); -Init still skips it.
  $absent = @($Accept | Where-Object { -not (Test-Path -LiteralPath $_) })
  if ($absent.Count) { throw "file missing (nothing accepted): $($absent -join ', ')" }
  $done = New-Object System.Collections.Generic.List[string]
  foreach ($g in $guards) {
    if ($wanted.Count -and ($wanted -notcontains $g.Path.ToLowerInvariant())) { continue }
    if (-not (Test-Path -LiteralPath $g.Path)) { Write-TripLog "baseline skipped, missing: $($g.Path)"; continue }
    $now = Get-GuardPart $g
    $baseline[$g.Path] = [pscustomobject]@{ Part = $now.Part; File = $now.File; Approved = $ApprovedBy; At = (Get-Date).ToString('s') }
    if (-not $g.NoCopy) { Copy-Item -LiteralPath $g.Path -Destination (Join-Path $goodDir (Get-SafeName $g.Path)) -Force }
    $state['alerted'].Remove($g.Path) | Out-Null
    $done.Add($g.Path.ToLowerInvariant())
    $n++
  }
  $state['alertFingerprints'] = @{}
  Save-JsonFile $baseFile $baseline; Save-JsonFile $stateFile $state
  Write-TripLog "baseline set for $n guard(s); approved by: $ApprovedBy"
  $names = @($Accept | Where-Object { $_ } | ForEach-Object { Split-Path -Leaf $_ })
  $list = if ($names.Count -le 3) { $names -join ', ' } else { (($names[0..2]) -join ', ') + " +$($names.Count - 3)" }
  Send-ControlAlert ($(if ($wanted.Count) { "Guards accepted: $n ($list)" } else { "Guards accepted: all $n (-Init)" }) + " by $env:USERNAME, citing: $ApprovedBy")
  "baseline set for $n guard(s)"
  $exitCode = 0
} else {

$problems = New-Object System.Collections.Generic.List[string]
$softChanges = 0
$prunedAlerted = 0
$amberNew = New-Object System.Collections.Generic.List[object]
$paused = $false
if ($state.ContainsKey('pausedUntil') -and $state['pausedUntil']) { try { $paused = ([datetime]$state['pausedUntil']) -gt (Get-Date) } catch { $paused = $false } }

if ($guards.Count -gt 0) {
  $validAlertKeys = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
  foreach ($gItem in $guards) {
    if ($gItem.Path) { [void]$validAlertKeys.Add([string]$gItem.Path) }
  }
  [void]$validAlertKeys.Add([IO.Path]::GetFullPath($guardsFile))
  foreach ($ak in @($state['alerted'].Keys)) {
    if (-not $validAlertKeys.Contains([string]$ak)) {
      $prunedAlerted++
      if (-not $ReportOnly) { $state['alerted'].Remove($ak) | Out-Null }
    }
  }
}

foreach ($g in $guards) {
 # Review fix: one locked or unreadable file no longer aborts the run and leaves the other guards unchecked.
 try {
  $path = $g.Path
  $good = Join-Path $goodDir (Get-SafeName $path)
  $gitBytes = Get-GitMainBlob $g
  $gitPart = if ($null -ne $gitBytes) { try { Get-GuardPartFromBytes $g $gitBytes } catch { $null } } else { $null }
  if (-not $baseline.ContainsKey($path) -and $null -eq $gitPart) { $problems.Add("no baseline: $path"); continue }
  $base = if ($baseline.ContainsKey($path)) { $baseline[$path] } else { [pscustomobject]@{ Part = $gitPart.Part; File = $gitPart.File; Approved = 'origin/main'; At = (Get-Date).ToString('s') } }
  $missing = -not (Test-Path -LiteralPath $path)
  $now = $null
  if (-not $missing) { try { $now = Get-GuardPart $g } catch { $now = [pscustomobject]@{ Part = 'UNREADABLE'; File = 'UNREADABLE' } } }
  # D7: For git-tracked guard files, matching origin/main is always clean (refreshes baseline + good copy on pull).
  if (-not $missing -and $null -ne $gitPart -and $now.Part -eq $gitPart.Part) {
    if (($now.Part -ne $base.Part -or $now.File -ne $base.File -or -not $baseline.ContainsKey($path)) -and -not $ReportOnly) {
      if (-not $g.NoCopy) { [IO.File]::WriteAllBytes($good, $gitBytes) }
      $baseline[$path] = [pscustomobject]@{ Part = $gitPart.Part; File = $now.File; Approved = 'origin/main'; At = (Get-Date).ToString('s') }
      $refreshes[$path] = $baseline[$path]
    }
    if ($state['alerted'].ContainsKey($path)) { $state['alerted'].Remove($path) | Out-Null }
    continue
  }
  if (-not $missing -and $null -eq $gitPart -and $now.Part -eq $base.Part) {
    if ($now.File -ne $base.File -and -not $ReportOnly) {
      if (-not $g.NoCopy) { Copy-Item -LiteralPath $path -Destination $good -Force }
      $baseline[$path] = [pscustomobject]@{ Part = $base.Part; File = $now.File; Approved = $base.Approved; At = $base.At }
      $refreshes[$path] = $baseline[$path]
    }
    if ($state['alerted'].ContainsKey($path)) { $state['alerted'].Remove($path) | Out-Null }
    continue
  }
  $seen = if ($missing) { 'MISSING' } else { $now.Part }
  $leaf = Split-Path -Leaf $path
  # G12: Self-declared claims in claims/ apply ONLY to alert-only entries, never exempting restore guards.
  $claim = if ($g.OnChange -eq 'alert') { Get-LiveClaim $path } else { $null }
  if ($claim) {
    if ($g.OnChange -ne 'alert') { $problems.Add("claimed change (amber): $path by $($claim.agent)") } else { $softChanges++ }
    if ($state['alerted'][$path] -ne "amber:$seen") {
      # Collected and sent as ONE message after the loop (lane J, 22 Nov 2026: one alert per run, not per file).
      # The "already alerted" mark is written after the message is sent (below), never before.
      $amberNew.Add([pscustomobject]@{ Leaf = $leaf; Agent = [string]$claim.agent; Expires = [datetime]$claim.expires; Path = $path; Mark = "amber:$seen" })
    }
    continue
  }
  if ($paused -or $ReportOnly) { if ($g.OnChange -ne 'alert') { $problems.Add("unclaimed change: $path") } else { $softChanges++ }; continue }
  $did = 'Left in place (alert only).'
  if (-not $missing -and -not $g.NoCopy) {
    if ($g.OnChange -eq 'alert' -and $now.File -match '^[A-Fa-f0-9]{64}$') {
      $q = Save-AlertQuarantine $path $now.File
      $did = "Left in place (alert only). Copy: quarantine\$(Split-Path -Leaf $q)"
    } else {
      $q = Join-Path $quarDir ((Get-Date -Format 'yyyyMMdd-HHmmss') + '_' + (Get-SafeName $path))
      Copy-Item -LiteralPath $path -Destination $q -Force
      $did = "Left in place (alert only). Copy: quarantine\$(Split-Path -Leaf $q)"
    }
  }
  if ($g.OnChange -eq 'restore') {
    $expectedPart = $base.Part
    if ($null -ne $gitBytes -and $null -ne $gitPart) {
      [IO.File]::WriteAllBytes($good, $gitBytes)
      $expectedPart = $gitPart.Part
      $baseline[$path] = [pscustomobject]@{ Part = $gitPart.Part; File = $gitPart.File; Approved = 'origin/main'; At = (Get-Date).ToString('s') }
      $refreshes[$path] = $baseline[$path]
    }
    if (Test-Path -LiteralPath $good) {
      $restoredJson = $false
      if ($g.Mode -eq 'json' -and -not $missing) {
        try { Restore-JsonGuardKeys $path $good @($g.Select); $restoredJson = $true } catch { $restoredJson = $false }
      }
      if (-not $restoredJson) { Copy-Item -LiteralPath $good -Destination $path -Force }
      $after = Get-GuardPart $g
      if ($after.Part -eq $expectedPart) { $did = 'Restored the approved copy; the changed one is in quarantine.'; $seen = "restored:$seen" }
      else { $did = 'RESTORE FAILED; the file still differs.' }
    }
  }
  if ($g.OnChange -ne 'alert') { $problems.Add("unclaimed change: $path ($did)") } else { $softChanges++ }
  if ($state['alerted'][$path] -ne "red:$seen") {
    $cooldown = if ($g.OnChange -eq 'alert') { 24 } else { 6 }
    $sent = Send-TripAlert 'RED' "$leaf changed with no claim ($(if ($missing) { 'file missing' } else { 'guard part differs' }))." $did 'Reply to Claude Code or Hermes to accept or investigate.' -Key "$path|$seen" -CooldownHours $cooldown
    if ($sent) { $state['alerted'][$path] = "red:$seen" }
  }
 } catch {
  $problems.Add("check failed: $($g.Path) ($($_.Exception.GetType().Name))")
  if ($state['alerted'][$g.Path] -ne 'error' -and -not $ReportOnly) {
    $sent = Send-TripAlert 'RED' "$(Split-Path -Leaf $g.Path) could not be checked or restored ($($_.Exception.GetType().Name))." 'Nothing changed.' 'It will be tried again in 15 minutes.' -Key "$($g.Path)|error"
    if ($sent) { $state['alerted'][$g.Path] = 'error' }
  }
 }
}

# Claim files the tripwire cannot read (lane B, 22 Nov: four lanes' claims were invalid JSON and silently ignored,
# so their guard edits would have counted as unclaimed). Reported as a problem, never alerted on its own.
if (Test-Path -LiteralPath $claimsDir) {
  foreach ($f in (Get-ChildItem -LiteralPath $claimsDir -Filter *.json -File)) {
    try { $c = Read-JsonFile $f.FullName $null; if ($null -eq $c -or -not $c.agent -or -not $c.task -or -not $c.expires) { throw 'incomplete' }; [void][datetime]$c.expires }
    catch { Write-TripLog "claim file unreadable or incomplete (claims are optional since 9 Dec 2026): $($f.Name)" }
  }
}

# One AMBER message for every new claimed change found in this run (lane J, 22 Nov 2026).
# Sent during a pause too (a pause holds restores, not warnings), as before the batching change (lane Q review).
if ($amberNew.Count) {
  $leaves = @($amberNew | ForEach-Object { $_.Leaf })
  $shown = if ($leaves.Count -le 3) { $leaves -join ', ' } else { (($leaves[0..2]) -join ', ') + " +$($leaves.Count - 3)" }
  $agents = (@($amberNew | ForEach-Object { $_.Agent } | Select-Object -Unique) -join '; ')
  $first = ($amberNew | Sort-Object Expires | Select-Object -First 1).Expires
  $amberSent = Send-TripAlert 'AMBER' "Guard files changed under a claim: $($leaves.Count) ($shown) by $agents" 'Nothing restored.' "Needs Josh's yes before $($first | Get-Date -Format 'd MMM HH:mm')."
  if ($amberSent -and -not $ReportOnly) { foreach ($a in $amberNew) { $state['alerted'][$a.Path] = $a.Mark } }
}

# G12: Backups tree walk disabled (-BackupsRoot and -FullBackupsCheck retained as no-op parameters).
$count = $null

if (-not $ReportOnly) {
  $state['lastRun'] = (Get-Date).ToString('s'); $state['lastProblems'] = @($problems); $state['lastSoftChanges'] = $softChanges
  # Alert-only changes are not problems but still hold their alert fingerprints, so cooldowns survive (review, 9 Dec 2026).
  if ($problems.Count -eq 0 -and $softChanges -eq 0) { $state['alertFingerprints'] = @{} }
  # Merge, never overwrite: an -Accept made while this run was working stays in force.
  $onDisk = ConvertTo-Table (Read-JsonFile $baseFile $null)
  foreach ($k in $refreshes.Keys) {
    if (-not $onDisk.ContainsKey($k) -or $onDisk[$k].Part -eq $refreshes[$k].Part -or $refreshes[$k].Approved -eq 'origin/main') {
      $onDisk[$k] = $refreshes[$k]
    }
  }
  if ($refreshes.Count) { Save-JsonFile $baseFile $onDisk }
  Save-JsonFile $stateFile $state
  Write-TripLog ("run guards=$($guards.Count) problems=$($problems.Count) softChanges=$softChanges prunedAlerted=$prunedAlerted walk=disabled" + $(if ($paused) { ' PAUSED' } else { '' }))
}
[pscustomobject]@{ Guards = $guards.Count; Paused = $paused; BackupsFiles = $null; BackupsWalk = 'disabled'; Problems = @($problems); SoftChanges = $softChanges; PrunedAlerted = $prunedAlerted } | ConvertTo-Json -Depth 4
if ($problems.Count) { $exitCode = 1 } else { $exitCode = 0 }
}
  }
} finally {
  if ($mutexHeld) { try { $tripMutex.ReleaseMutex() } catch {} }
  $tripMutex.Dispose()
}
exit $exitCode
