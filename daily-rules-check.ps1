# Local rules health check. Reads local rules only; normal runs write local state/log.
# Approved scheduled check: Josh, 3 October 2026. Failure handling repaired 4 October.
[CmdletBinding()]
param([switch]$CheckOnly, [switch]$NoNotification, [switch]$FunctionsOnly, [switch]$Tripwire)

function Get-LocalRuleHash {
  param([string]$Path)
  # Avoid Get-FileHash module auto-loading differences in PowerShell 5.1 child processes.
  $hash = [Security.Cryptography.SHA256]::Create()
  $stream = $null
  try {
    $stream = [IO.File]::OpenRead($Path)
    [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '')
  } finally {
    if ($null -ne $stream) { $stream.Dispose() }
    $hash.Dispose()
  }
}

# Pure evaluator, also used by offline regression fixtures. No files or providers touched.
function Get-RulesFreshnessHealth {
  param([string]$Json, [int]$ExitCode)
  $problems = @()
  $critical = @()
  $recordedHashLag = @()
  $mirrorStale = $null
  function Add-Critical([string]$Msg) {
    $script:freshProblems += $Msg
    $script:freshCritical += $Msg
  }
  $script:freshProblems = @()
  $script:freshCritical = @()
  try {
    $fresh = ConvertFrom-Json -InputObject $Json -ErrorAction Stop
    if ($null -eq $fresh -or $fresh -is [System.Array] -or $fresh -isnot [pscustomobject]) {
      throw 'expected a JSON object'
    }
  } catch {
    $msg = 'freshness checker returned invalid JSON'
    return [pscustomobject]@{ Problems = @($msg); Critical = @($msg); RecordedHashLag = @(); MirrorStale = $null }
  }
  if ($ExitCode -notin @(0, 1, 2)) { Add-Critical "freshness checker exited $ExitCode" }
  $expectedStatus = @('equal-with-explicit-loading-gaps', 'drift-owner-action-required', 'blocked')
  if ($ExitCode -in @(0, 1, 2) -and $fresh.status -cne $expectedStatus[$ExitCode]) {
    Add-Critical 'freshness status and exit code disagree'
  }
  if ($fresh.status -eq 'blocked' -or $fresh.PSObject.Properties.Name -contains 'blocker') {
    Add-Critical 'freshness checker is blocked'
  }
  $fields = [ordered]@{
    files = @('matches_recorded_hash')
    generation_checks = @('matches_source_section')
    managed_blocks = @('matches_managed_source', 'marker_matches')
    native_imports = @('syntax_valid', 'target_exists')
    retired_paths = @('absent_from_old_path')
  }
  foreach ($collection in $fields.Keys) {
    if ($fresh.PSObject.Properties.Name -notcontains $collection -or $fresh.$collection -isnot [System.Array]) {
      Add-Critical "missing/invalid freshness collection: $collection"
      continue
    }
    if ($collection -ne 'retired_paths' -and $fresh.$collection.Count -eq 0) {
      Add-Critical "empty freshness collection: $collection"
    }
    foreach ($row in $fresh.$collection) {
      if ($null -eq $row -or $row -isnot [pscustomobject] -or [string]::IsNullOrWhiteSpace($row.path)) {
        Add-Critical "invalid freshness entry: $collection"
        continue
      }
      $label = Split-Path -Path $row.path -Leaf
      if ($row.PSObject.Properties.Name -contains 'blocked') {
        Add-Critical "unreadable rule file: $label"
        continue
      }
      if ($row.PSObject.Properties.Name -contains 'skipped') {
        $roots = $fresh.optional_repositories_absent
        $validRoots = $roots -is [System.Array]
        $underDeclaredRoot = $false
        $resultFields = @('matches_recorded_hash','matches_source_section','matches_managed_source','marker_matches','syntax_valid','target_exists','absent_from_old_path')
        $hasResult = @($resultFields | Where-Object { $row.PSObject.Properties.Name -contains $_ }).Count -gt 0
        if ($validRoots) {
          foreach ($optionalRoot in $roots) {
            if ($optionalRoot -isnot [string] -or [string]::IsNullOrWhiteSpace($optionalRoot) -or
                -not [IO.Path]::IsPathRooted($optionalRoot)) { $validRoots = $false; break }
            try {
              $fullRoot = [IO.Path]::GetFullPath($optionalRoot).TrimEnd([IO.Path]::DirectorySeparatorChar,[IO.Path]::AltDirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
              if ([IO.Path]::IsPathRooted($row.path) -and
                  [IO.Path]::GetFullPath($row.path).StartsWith($fullRoot,[StringComparison]::OrdinalIgnoreCase)) { $underDeclaredRoot = $true }
            } catch { $validRoots = $false; break }
          }
        }
        if ($collection -eq 'files' -and $row.skipped -is [string] -and
            $row.skipped -ceq 'declared optional repository absent' -and
            $validRoots -and $underDeclaredRoot -and -not $hasResult) { continue }
        Add-Critical "invalid optional-absence result: $label"
        continue
      }
      foreach ($field in $fields[$collection]) {
        if ($row.$field -isnot [bool]) {
          Add-Critical "missing/invalid $field for $label"
        } elseif (-not $row.$field) {
          $msg = "$field failed for $label"
          $script:freshProblems += $msg
          if ($collection -eq 'files' -and $field -eq 'matches_recorded_hash') {
            $recordedHashLag += $msg
          } else {
            $script:freshCritical += $msg
          }
        }
      }
    }
  }
  if ($fresh.active_references_to_retired_paths -isnot [System.Array]) {
    Add-Critical 'missing/invalid retired-reference results'
  } elseif ($fresh.active_references_to_retired_paths.Count) {
    Add-Critical 'active instructions reference retired rule paths'
  }
  if ($fresh.recorded_mirror.retired -eq $true) {
    # Retired by the owner (4 October 2026): no mirror comparison and no stale flag.
    $mirrorStale = $false
  } elseif ($fresh.recorded_mirror.recorded_source_hash_matches_local_master -isnot [bool]) {
    Add-Critical 'missing/invalid recorded mirror result'
  } else {
    $mirrorStale = -not $fresh.recorded_mirror.recorded_source_hash_matches_local_master
  }
  $problems = @($script:freshProblems)
  $critical = @($script:freshCritical)
  # Mirror-only drift remains informational, as previously agreed; it is never queried here.
  if ($ExitCode -eq 0 -and ($problems.Count -or $mirrorStale -eq $true)) {
    $msg = 'freshness exit 0 contradicts its results'
    $problems += $msg
    $critical += $msg
  }
  if ($ExitCode -eq 1 -and -not $problems.Count -and $mirrorStale -ne $true) {
    $msg = 'freshness checker reported unexplained drift'
    $problems += $msg
    $critical += $msg
  }
  if ($ExitCode -eq 2 -and -not $problems.Count) {
    $msg = 'freshness checker failed'
    $problems += $msg
    $critical += $msg
  }
  [pscustomobject]@{
    Problems = @($problems)
    Critical = @($critical)
    RecordedHashLag = @($recordedHashLag)
    MirrorStale = $mirrorStale
  }
}

if ($FunctionsOnly) { return }
# The PC daily mirror and hourly tripwire share one installed Claude filter.
# Other checkouts (including isolated fixtures) keep their own filter.
$captureFilter = Join-Path $PSScriptRoot 'scripts/supermemory-capture-filter.mjs'
if ($PSScriptRoot -eq (Join-Path $HOME 'ai-rules-sync')) {
  $captureFilter = Join-Path $HOME 'ai-rules/scripts/supermemory-capture-filter.mjs'
}
# Guard tripwire (agent estate plan v6, stage 1.4): the hourly trigger runs only this part.
if ($Tripwire) {
  # Supermemory automatic saves (12 Dec 2026, PR 326 review): a plugin update drops the patient-filter patch; put it back
  # every run. Quiet; repairs and failures go to supermemory-patient-filter.log, and the daily run below alerts.
  try { & node (Join-Path $PSScriptRoot 'scripts/supermemory-patient-filter.mjs') --filter $captureFilter --ensure --quiet *> $null } catch { }
  # The same for the Codex plugin (JOSA-1755), from the checkout the Codex hooks use. Its output names files, never text.
  try {
    $codexGuard = @(& node (Join-Path (Split-Path $captureFilter) 'codex-supermemory-guard.mjs') --ensure --quiet 2>&1)
    if ($LASTEXITCODE -ne 0) {
      Add-Content -LiteralPath (Join-Path $PSScriptRoot 'supermemory-patient-filter.log') -Value "$(Get-Date -Format o) CODEX GUARD FAILED: $($codexGuard -join ' | ')"
    }
  } catch { }
  & (Join-Path $PSScriptRoot 'guard-tripwire.ps1') -NoNotification:$NoNotification; exit $LASTEXITCODE
}
$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot
$log = Join-Path $dir 'daily-rules-check.log'
$state = Join-Path $dir '.daily-check-chat-preferences.sha256'
$bash = 'C:\Program Files\Git\bin\bash.exe'
$critical = @()
$housekeeping = @()
# BEGIN daily rules phase timing
if (-not $CheckOnly) {
  $dailyRulesPhasePath = $null
  try { $dailyRulesPhasePath = Join-Path $env:LOCALAPPDATA 'hermes/logs/daily-rules-check-phases.log' } catch { }
  $dailyRulesPhaseRun = [guid]::NewGuid().ToString('N')
}

function Write-DailyRulesPhase([string]$Phase, [string]$Outcome, [long]$ElapsedMs) {
  if ($CheckOnly -or -not $dailyRulesPhasePath) { return }
  try {
    $utc = [datetime]::UtcNow.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
    $ms = $ElapsedMs.ToString([Globalization.CultureInfo]::InvariantCulture)
    $line = "$utc $dailyRulesPhaseRun $Phase $Outcome $ms" + [Environment]::NewLine
    [IO.File]::AppendAllText($dailyRulesPhasePath, $line)
  } catch { }
}

function Start-DailyRulesPhase([string]$Phase) {
  if ($CheckOnly) { return }
  Write-DailyRulesPhase $Phase 'start' 0
  [pscustomobject]@{
    Phase = $Phase
    Started = [Diagnostics.Stopwatch]::GetTimestamp()
    Critical = $critical.Count
    Housekeeping = $housekeeping.Count
  }
}

function Complete-DailyRulesPhase($Phase, [string]$Override = "") {
  if ($CheckOnly) { return }
  $ticks = [Diagnostics.Stopwatch]::GetTimestamp() - $Phase.Started
  $ms = [long][math]::Floor(1000.0 * $ticks / [Diagnostics.Stopwatch]::Frequency)
  $outcome = if ($Override) { $Override }
    elseif ($critical.Count -gt $Phase.Critical) { 'attention' }
    elseif ($housekeeping.Count -gt $Phase.Housekeeping) { 'housekeeping' }
    else { 'ok' }
  Write-DailyRulesPhase $Phase.Phase $outcome $ms
}
# END daily rules phase timing

# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'copy-alignment'
# END daily rules phase timing
$syncOk = $false
try {
  $sync = @(& $bash "$dir/sync.sh" --check 2>&1)
  $syncExit = $LASTEXITCODE
  $notSame = @($sync | Where-Object { $_ -and ($_ -notmatch '^(same|OK|SKILL ABSENT|OPTIONAL ABSENT)\s') })
  $sameLines = @($sync | Where-Object { $_ -match '^(same|OK)\s' })
  if ($syncExit -ne 0 -or $notSame.Count -or -not $sameLines.Count) {
    $critical += "copy check failed (exit $syncExit): $($notSame -join '; ')"
  } else {
    $syncOk = $true
  }
} catch { $critical += 'copy checker could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing

# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'freshness'
# END daily rules phase timing
$mirrorStale = $null
try {
  $freshOutput = @(& python "$dir/check-rules-freshness.py" 2>&1)
  $freshExit = $LASTEXITCODE
  $health = Get-RulesFreshnessHealth -Json ($freshOutput -join "`n") -ExitCode $freshExit
  $critical += @($health.Critical)
  if ($syncOk) {
    $housekeeping += @($health.RecordedHashLag)
  } else {
    $critical += @($health.RecordedHashLag)
  }
  $mirrorStale = $health.MirrorStale
} catch { $critical += 'freshness checker could not run or be evaluated' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing

# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'chat-hash'
# END daily rules phase timing
try {
  $lastChat = if (Test-Path -LiteralPath $state) { (Get-Content -LiteralPath $state -Raw).Trim() }
  $legacy = $lastChat -match '^[A-Fa-f0-9]{64}$'
  $chatPath = Join-Path $dir 'chat-preferences.md'
  if ($legacy) { $before = Get-LocalRuleHash -Path $chatPath }
  # Hashes only the fenced paste box in chat-preferences.md so infra-only global-rules.md edits never flag re-paste.
  $chatHash = & (Join-Path $dir 'copy-manual-rules.ps1') -Target chat -PasteHash
  if ($chatHash -isnot [string] -or $chatHash -notmatch '^[A-Fa-f0-9]{64}$') {
    throw 'Chat preferences extractor did not return one SHA-256.'
  }
  $observedChat = "paste-sha256:$chatHash"
  if ($legacy -and ($before -ne $lastChat -or (Get-LocalRuleHash -Path $chatPath) -ne $before)) {
    $critical += 'chat-preferences legacy baseline cannot verify the prior paste text; preserve it for owner review'
  } elseif ($null -ne $lastChat -and -not $legacy -and $lastChat -notmatch '^paste-sha256:[A-Fa-f0-9]{64}$') {
    $critical += 'chat-preferences state is invalid'
  } else {
    if ($lastChat -and -not $legacy -and $lastChat -ne $observedChat) {
      $housekeeping += 'Paste-ready chat preferences changed: re-paste them into claude.ai, ChatGPT and Gemini'
    }
    # This is a local observation cache. Delivery and host loading have separate evidence.
    if (-not $CheckOnly) { Set-Content -LiteralPath $state -Value $observedChat -NoNewline }
  }
} catch { $critical += "chat-preferences hash/state could not be read or saved ($($_.Exception.GetType().Name))" }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing

# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'guard-report'
# END daily rules phase timing
try {
  $trip = (& (Join-Path $dir 'guard-tripwire.ps1') -ReportOnly | Out-String | ConvertFrom-Json)
  foreach ($p in @($trip.Problems)) { $critical += "guard tripwire: $p" }
} catch { $critical += 'guard tripwire could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# Documentation link check (lane H, plan v8 stage 6.3): dead paths/commands and OneDrive save instructions (housekeeping).
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'doc-links'
# END daily rules phase timing
try {
  $docOut = @(& python "$dir/check-doc-links.py" --list "$dir/doc-link-targets.txt" --allow "$dir/doc-link-allow.txt" --onedrive 2>&1)
  if ($LASTEXITCODE -ne 0) {
    $bad = @($docOut | Where-Object { $_ -and ($_ -notmatch '^\d+ problem') })
    $housekeeping += "documentation links: $($bad.Count) dead or OneDrive reference(s); first: $($bad | Select-Object -First 1)"
  }
} catch { $critical += 'documentation link checker could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# Shared skill ledger (14 Dec 2026, docs/SKILL-LEDGER.md): housekeeping only. Read-only: lists skills agents wrote or
# changed in their own folders in the last 7 days, so they can be harvested and reviewed into ai-rules/skills.
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'skill-ledger'
# END daily rules phase timing
try {
  $skillOut = @(& python -B "$dir/scripts/skill_ledger.py" scan --days 7 2>&1)
  if ($LASTEXITCODE -ne 0) { $housekeeping += 'skill ledger scan could not run' }
  else {
    $skillLine = [string]($skillOut | Select-Object -Last 1)
    if ($skillLine -notmatch ': 0 new, 0 changed, 0 held back') { $housekeeping += "$skillLine; review: python -B scripts/skill_ledger.py harvest" }
  }
} catch { $housekeeping += 'skill ledger scan could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# MCP configuration drift (read-only, names only; L1.1): housekeeping, never urgent. Account connectors are labelled, not missing.
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'mcp-drift'
# END daily rules phase timing
try {
  $mcpOut = @(& python "$dir/mcp/check-mcp-drift.py" 2>&1)
  if ($LASTEXITCODE -ne 0) {
    $driftLines = @($mcpOut | Where-Object { $_ -match ':\s+(DRIFT|ERROR|MISSING)\b' })
    $housekeeping += "MCP config drift: $($driftLines.Count) client(s); first: $((@($driftLines) | Select-Object -First 1))"
  }
} catch { $housekeeping += 'MCP drift check could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# Armed auto-merge PRs across the estate repos (read-only, uses gh, about 11 remote queries): housekeeping only.
# Opt-in (set RULES_CHECK_ARMED_PRS=1) with one overall 60-second timeout, so a GitHub outage cannot stall the daily check.
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'armed-prs'
$armedPhaseOutcome = 'skipped'
# END daily rules phase timing
if ($env:RULES_CHECK_ARMED_PRS -eq '1') {
  # BEGIN daily rules phase timing
  $armedPhaseOutcome = $null
  # END daily rules phase timing
  try {
    $armedJob = Start-Job -ScriptBlock { param($d) & python "$d/scripts/audit-armed-prs.py" --digest 2>&1 } -ArgumentList $dir
    if (Wait-Job $armedJob -Timeout 60) {
      $armedOut = @(Receive-Job $armedJob)
      # The audit exits 1 for any per-repo error but still prints the header, so read the header whatever the exit code.
      $armedHeader = @($armedOut | Where-Object { "$_" -match '^armed PRs:' } | Select-Object -First 1)
      if ($armedHeader.Count -eq 0) {
        $housekeeping += "armed-PR audit produced no result: $((@($armedOut) | Select-Object -First 1))"
      } elseif ("$($armedHeader[0])" -match '^armed PRs:\s*([1-9]\d*)') {
        $housekeeping += "armed auto-merge PRs: $($Matches[1]); run scripts/audit-armed-prs.py --digest for the list"
      }
    } else {
      # BEGIN daily rules phase timing
      $armedPhaseOutcome = 'timeout'
      # END daily rules phase timing
      Stop-Job $armedJob
      $housekeeping += 'armed-PR audit timed out after 60 seconds'
    }
    Remove-Job $armedJob -Force -ErrorAction SilentlyContinue
  } catch { $housekeeping += 'armed-PR audit could not run' }
}
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase $armedPhaseOutcome
# END daily rules phase timing
# Overdue review-by dates (lane H review digest): housekeeping only, never urgent alert.
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'review-digest'
# END daily rules phase timing
$reviewDigest = 'C:\Users\joshs\Backups\claude-work\agent-estate\docs\review-digest.md'
if ($env:RULES_CHECK_REVIEW_DIGEST) { $reviewDigest = $env:RULES_CHECK_REVIEW_DIGEST }  # tests only
try {
  if (Test-Path -LiteralPath $reviewDigest -PathType Leaf) {
    $overdueLines = @(Get-Content -LiteralPath $reviewDigest -Encoding UTF8 | Where-Object { $_ -match '^- ' })
    if ($overdueLines.Count -gt 0) {
      $housekeeping += "overdue review-by dates: $($overdueLines.Count) document(s); first: $($overdueLines[0].Substring(2))"
    }
  }
} catch { $housekeeping += 'overdue review-by digest could not be read' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# Third-party skills check (lane G, APM adopted by Josh 22 Nov): pinned skills unchanged, no unapproved executables.
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'third-party-skills'
# END daily rules phase timing
$apmCheck = 'C:\Users\joshs\Backups\claude-work\agent-estate\rules-tooling\apm-adoption\apm-check.ps1'
if ($env:RULES_CHECK_APM_SCRIPT) { $apmCheck = $env:RULES_CHECK_APM_SCRIPT }  # tests only
try {
  if (Test-Path -LiteralPath $apmCheck) {
    $apmOut = (& "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File $apmCheck 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { $critical += "third-party skills: $apmOut" }
  } else { $critical += 'third-party skills check missing (apm-check.ps1)' }
} catch { $critical += 'third-party skills check could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# Control routes (lane M): silent today; reports "REOPENED ..." if a desktop or browser control route closed on
# 22 Nov opens again (for example a skip-permissions flag coming back).
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'control-routes'
# END daily rules phase timing
$controlCheck = 'C:\Users\joshs\Backups\claude-work\agent-estate\control\check-control-routes.ps1'
if ($env:RULES_CHECK_CONTROL_SCRIPT) { $controlCheck = $env:RULES_CHECK_CONTROL_SCRIPT }  # tests only
try {
  if (Test-Path -LiteralPath $controlCheck) {
    $ctlOut = (& "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File $controlCheck -Watch 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { $critical += "control routes: $(($ctlOut -split "`r?`n" | Where-Object { $_ -match 'REOPENED' } | Select-Object -First 2) -join '; ')" }
  } else { $critical += 'control-routes check missing (check-control-routes.ps1)' }
} catch { $critical += 'control-routes check could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# Supermemory automatic saves (12 Dec 2026, PR 326 review): the Claude Code plugin's patient-filter patch is lost when the
# plugin updates. Normal runs put it back (--ensure); -CheckOnly only reports. Critical when a copy stays unpatched.
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'patient-filter'
# END daily rules phase timing
try {
  $smMode = if ($CheckOnly) { '--check' } else { '--ensure' }
  $smOut = @(& node "$dir/scripts/supermemory-patient-filter.mjs" --filter $captureFilter $smMode --quiet 2>&1)
  if ($LASTEXITCODE -ne 0) { $critical += "Supermemory patient filter not in place, automatic saves may not be masked: $((@($smOut) | Select-Object -First 1))" }
} catch { $critical += 'Supermemory patient filter check could not run' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing
# Lane B review (21 Nov 2026): a tripwire that has stopped cannot report itself, so this daily run checks
# that its hourly run is still happening (last run within 180 minutes, matching PT1H + slack).
# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'tripwire-liveness'
# END daily rules phase timing
$tripStatePath = 'C:\Users\joshs\Backups\claude-work\agent-estate\tripwire\state.json'
if ($env:RULES_CHECK_TRIPWIRE_STATE) { $tripStatePath = $env:RULES_CHECK_TRIPWIRE_STATE }  # tests only
try {
  $tripState = Get-Content -LiteralPath $tripStatePath -Raw | ConvertFrom-Json
  $tripLast = [datetime]$tripState.lastRun
  if ($tripLast -lt (Get-Date).AddMinutes(-180)) { $critical += "guard tripwire has not run since $($tripLast.ToString('d MMM HH:mm')); check the 'Josh AI rules guard tripwire' scheduled task" }
} catch { $critical += 'guard tripwire last-run time could not be read' }
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
# END daily rules phase timing

# Refresh RULES-LEDGER.md rollout summary (R13-rules, non-fatal housekeeping).
if (-not $CheckOnly) {
  try {
    $rolloutTmp = Join-Path $env:TEMP "rules-rollout-$PID.json"
    & python -B "$dir/rules-rollout.py" --root "$dir" > $rolloutTmp 2>$null
    if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $rolloutTmp)) {
      & python -B "$dir/rule_ledger.py" render --rollout-json $rolloutTmp 2>&1 | Out-Null
      if ($LASTEXITCODE -ne 0) { $housekeeping += 'RULES-LEDGER.md rollout refresh failed' }
    }
    Remove-Item -LiteralPath $rolloutTmp -Force -ErrorAction SilentlyContinue
  } catch { }
}

# BEGIN daily rules phase timing
$dailyRulesPhase = Start-DailyRulesPhase 'report'
# END daily rules phase timing
$status = if ($critical.Count) { 'ATTENTION' } elseif ($housekeeping.Count) { 'HOUSEKEEPING' } else { 'ok' }
if (-not $CheckOnly) {
  try {
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
    $logParts = @()
    if ($critical.Count) { $logParts += "critical: $($critical -join ' | ')" }
    if ($housekeeping.Count) { $logParts += "housekeeping: $($housekeeping -join ' | ')" }
    Add-Content -LiteralPath $log -Value "$stamp $status mirror_stale=$mirrorStale $($logParts -join ' || ')"
  } catch {
    $critical += 'daily health log could not be written'
    $status = 'ATTENTION'
  }
}

if ($critical.Count -and -not $CheckOnly -and -not $NoNotification) {
  $n = $null
  $message = $critical -join "`n"
  try {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $n = New-Object System.Windows.Forms.NotifyIcon
    $n.Icon = [System.Drawing.SystemIcons]::Warning
    $n.Visible = $true
    $balloonMessage = if ($message.Length -gt 250) { $message.Substring(0, 247) + '...' } else { $message }
    $n.ShowBalloonTip(15000, 'AI rules need attention', $balloonMessage + "`nLog: $log", 'Warning')
    Start-Sleep -Seconds 16
  } catch {
    $critical += 'Windows notification could not be shown; inspect the check result/log'
    $status = 'ATTENTION'
  }
  finally { if ($null -ne $n) { $n.Dispose() } }

  $notify = 'C:\Users\joshs\AppData\Local\hermes\pc-control\notify-josh.ps1'
  if (Test-Path -LiteralPath $notify) {
    try {
      # Lane J format (22 Nov 2026): one message under 400 characters, four parts.
      $first = ($critical -join '; '); if ($first.Length -gt 200) { $first = $first.Substring(0, 197) + '...' }
      & $notify ("AMBER: AI rules check found $($critical.Count) critical problem(s): $first. Where: daily rules check on the PC. Since: $(Get-Date -Format 'HH:mm'). What to do: read the log at $log.") | Out-Null
    } catch { }
  }
}
[pscustomobject]@{
  Status = $status
  MirrorStale = $mirrorStale
  CheckOnly = [bool]$CheckOnly
  Problems = @($critical)
  Critical = @($critical)
  Housekeeping = @($housekeeping)
} | ConvertTo-Json -Depth 5
# BEGIN daily rules phase timing
Complete-DailyRulesPhase $dailyRulesPhase
$dailyRulesExit = if ($critical.Count) { 'exit-1' } else { 'exit-0' }
Write-DailyRulesPhase 'run' $dailyRulesExit 0
# END daily rules phase timing
if ($critical.Count) { exit 1 }
exit 0
