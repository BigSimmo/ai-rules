# Offline regression tests. Run with the scheduler's Windows PowerShell 5.1 runtime.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'daily-rules-check.ps1') -FunctionsOnly
$script:passed = 0
function New-FreshFixture {
  @{
    status = 'equal-with-explicit-loading-gaps'
    files = @(@{path = 'C:/fixture/core.md'; matches_recorded_hash = $true})
    generation_checks = @(@{path = 'C:/fixture/core.md'; matches_source_section = $true})
    managed_blocks = @(@{path = 'C:/fixture/AGENTS.md'; matches_managed_source = $true; marker_matches = $true})
    native_imports = @(@{path = 'C:/fixture/import.md'; syntax_valid = $true; target_exists = $true})
    retired_paths = @(@{path = 'C:/fixture/old.md'; absent_from_old_path = $true})
    active_references_to_retired_paths = @()
    recorded_mirror = @{recorded_source_hash_matches_local_master = $true}
  }
}
function Assert-Health {
  param($Fixture, [int]$Code, [bool]$NeedsAttention, [string]$Name)
  $json = if ($Fixture -is [string]) { $Fixture } else { ConvertTo-Json -InputObject $Fixture -Depth 8 }
  $result = Get-RulesFreshnessHealth -Json $json -ExitCode $Code
  if (($result.Problems.Count -gt 0) -ne $NeedsAttention) { throw "$Name failed: $($result | ConvertTo-Json -Compress)" }
  $script:passed++
}
Assert-Health (New-FreshFixture) 0 $false 'clean'
$fixture = New-FreshFixture
$fixture.recorded_mirror.recorded_source_hash_matches_local_master = $false
$fixture.status = 'drift-owner-action-required'
Assert-Health $fixture 1 $false 'mirror-only drift'
Assert-Health $fixture 0 $true 'mirror drift with false green exit'
$fixture = New-FreshFixture
$fixture.recorded_mirror = @{retired = $true; recorded_source_hash_matches_local_master = $null}
Assert-Health $fixture 0 $false 'retired mirror clean'
$retired = Get-RulesFreshnessHealth -Json (ConvertTo-Json -InputObject $fixture -Depth 8) -ExitCode 0
if ($retired.MirrorStale -ne $false) { throw 'retired mirror must not be flagged stale' }
$script:passed++
Assert-Health $fixture 1 $true 'retired mirror with unexplained drift exit'
$fixture = New-FreshFixture
$fixture.files = @(@{path = 'C:/fixture/core.md'; blocked = 'PermissionError'})
$fixture.status = 'blocked'
Assert-Health $fixture 2 $true 'unreadable file'
Assert-Health @{status = 'blocked'; blocker = 'ValueError'} 2 $true 'blocked checker'
foreach ($case in @(
  @('files', 'matches_recorded_hash'), @('generation_checks', 'matches_source_section'),
  @('managed_blocks', 'matches_managed_source'), @('managed_blocks', 'marker_matches'),
  @('native_imports', 'syntax_valid'), @('native_imports', 'target_exists'),
  @('retired_paths', 'absent_from_old_path')
)) {
  $fixture = New-FreshFixture
  $fixture[$case[0]][0][$case[1]] = $false
  $fixture.status = 'drift-owner-action-required'
  Assert-Health $fixture 1 $true $case[1]
}
$fixture = New-FreshFixture
$fixture.active_references_to_retired_paths = @(@{file = 'C:/fixture/AGENTS.md'; retired_reference = 'old.md'})
$fixture.status = 'drift-owner-action-required'
Assert-Health $fixture 1 $true 'retired reference'
Assert-Health '{broken' 0 $true 'invalid JSON'
Assert-Health '{}' 0 $true 'missing payload'
Assert-Health 'null' 0 $true 'null payload'
Assert-Health '[]' 0 $true 'array payload'
Assert-Health (New-FreshFixture) 37 $true 'unexpected process exit'
$fixture = New-FreshFixture
$fixture.status = 'drift-owner-action-required'
Assert-Health $fixture 1 $true 'unexplained drift'
$fixture = New-FreshFixture
$fixture.native_imports[0].syntax_valid = 'true'
Assert-Health $fixture 0 $true 'wrong boolean type'
$fixture = New-FreshFixture
$fixture.files = @()
Assert-Health $fixture 0 $true 'empty file coverage'
$fixture = New-FreshFixture
$fixture.files[0].Remove('matches_recorded_hash')
Assert-Health $fixture 0 $true 'missing file result'

# Optional absence is a narrowly declared file result, never a validation bypass.
$fixture = New-FreshFixture
$fixture.optional_repositories_absent = @('C:/fixture/optional-repo')
$fixture.files = @(@{path='C:/fixture/optional-repo/docs/rules.md'; skipped='declared optional repository absent'})
Assert-Health $fixture 0 $false 'declared optional absence'
foreach ($case in @('wrong-reason','boolean-skip','blocked','false-result','true-result','other-collection','unlisted','sibling','dotdot','relative-root','malformed-roots')) {
  $fixture = New-FreshFixture
  $fixture.optional_repositories_absent = @('C:/fixture/optional-repo')
  $fixture.files = @(@{path='C:/fixture/optional-repo/docs/rules.md'; skipped='declared optional repository absent'})
  switch ($case) {
    'wrong-reason' { $fixture.files[0].skipped='unexpected' }
    'boolean-skip' { $fixture.files[0].skipped=$false }
    'blocked' { $fixture.files[0].blocked='PermissionError' }
    'false-result' { $fixture.files[0].matches_recorded_hash=$false }
    'true-result' { $fixture.files[0].matches_recorded_hash=$true }
    'other-collection' { $fixture=New-FreshFixture; $fixture.generation_checks[0].matches_source_section=$false; $fixture.generation_checks[0].skipped='declared optional repository absent' }
    'unlisted' { $fixture.files[0].path='C:/fixture/other/docs/rules.md' }
    'sibling' { $fixture.files[0].path='C:/fixture/optional-repo-evil/docs/rules.md' }
    'dotdot' { $fixture.files[0].path='C:/fixture/optional-repo/../other/rules.md' }
    'relative-root' { $fixture.optional_repositories_absent=@('optional-repo') }
    'malformed-roots' { $fixture.optional_repositories_absent=@('C:/fixture/optional-repo',42) }
  }
  Assert-Health $fixture 0 $true "skip refusal: $case"
}

# Exercise the complete process, including native exit capture and JSON parsing,
# with synthetic local scripts. CheckOnly must not write state/log or notify.
$tempParent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
$fixtureRoot = Join-Path $tempParent ('josh-rules-check-' + [guid]::NewGuid().ToString('N'))
$utf8 = New-Object Text.UTF8Encoding($false)
$prevApm = $env:RULES_CHECK_APM_SCRIPT
$prevCtl = $env:RULES_CHECK_CONTROL_SCRIPT
$prevTrip = $env:RULES_CHECK_TRIPWIRE_STATE
$prevDigest = $env:RULES_CHECK_REVIEW_DIGEST
try {
  New-Item -ItemType Directory -Path $fixtureRoot | Out-Null
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'daily-rules-check.ps1') -Destination $fixtureRoot
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'copy-manual-rules.ps1') -Destination $fixtureRoot
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'sync.sh'), "printf 'same fixture\n'`n", $utf8)
  # Keep every auxiliary checker inside the disposable fixture.
  New-Item -ItemType Directory -Path (Join-Path $fixtureRoot 'scripts') | Out-Null
  New-Item -ItemType Directory -Path (Join-Path $fixtureRoot 'mcp') | Out-Null
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'scripts/skill_ledger.py'), "print('fixture: 0 new, 0 changed, 0 held back')", $utf8)
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'mcp/check-mcp-drift.py'), "print('ok')", $utf8)
  $memoryProbe = Join-Path $fixtureRoot 'scripts/supermemory-patient-filter.mjs'
  [IO.File]::WriteAllText($memoryProbe, "process.exit(0)", $utf8)
  # Synthetic guard tripwire: reports no problems and touches nothing (the real one has test-guard-tripwire.ps1).
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'guard-tripwire.ps1'), "param([switch]`$ReportOnly)`n'{`"Problems`":[]}'`n", $utf8)
  # Synthetic doc-links, APM skills, control-routes, review-digest, and tripwire-state stubs keep offline tests independent of live agent-estate files.
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-doc-links.py'), "print('0 problems')`n", $utf8)
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'apm-check.ps1'), "Write-Output 'ok synthetic'`nexit 0`n", $utf8)
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-control-routes.ps1'), "param([switch]`$Watch)`nWrite-Output 'ok synthetic'`nexit 0`n", $utf8)
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'review-digest.md'), "# Documents past their review-by date`n`nNone.`n", $utf8)
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'tripwire-state.json'), (ConvertTo-Json @{ lastRun = (Get-Date).ToString('s') }), $utf8)
  $env:RULES_CHECK_APM_SCRIPT = Join-Path $fixtureRoot 'apm-check.ps1'
  $env:RULES_CHECK_CONTROL_SCRIPT = Join-Path $fixtureRoot 'check-control-routes.ps1'
  $env:RULES_CHECK_TRIPWIRE_STATE = Join-Path $fixtureRoot 'tripwire-state.json'
  $env:RULES_CHECK_REVIEW_DIGEST = Join-Path $fixtureRoot 'review-digest.md'
  $chatPath = Join-Path $fixtureRoot 'chat-preferences.md'
  [IO.File]::WriteAllText($chatPath, 'synthetic preferences', $utf8)
  # Known SHA256 checked independently with Python hashlib, including state-compatible casing.
  if ((Get-LocalRuleHash (Join-Path $fixtureRoot 'chat-preferences.md')) -cne '81C0E29942B6AE627CC84CAA4554D512B0F7ABDEFAB74480237E0B9363A9589B') { throw 'SHA256 state compatibility failed' }
  $fixtureMarkdown = @'
First heading
```text
  Synthetic preference
```
'@
  [IO.File]::WriteAllText($chatPath, $fixtureMarkdown, $utf8)
  $script:passed++
  $hostExe = Join-Path $PSHOME 'powershell.exe'
  foreach ($case in @('clean', 'ok-feature-sync', 'tripwire-hourly-ok', 'memory-error', 'tripwire-stale', 'blocked', 'invalid-json', 'native-import', 'unexpected-exit', 'empty-sync', 'blank-sync', 'missing-chat', 'chat-state')) {
    $fixture = New-FreshFixture
    $code = 0
    if ($case -eq 'blocked') { $fixture = @{status = 'blocked'; blocker = 'OSError'}; $code = 2 }
    if ($case -eq 'native-import') { $fixture.native_imports[0].target_exists = $false; $fixture.status = 'drift-owner-action-required'; $code = 1 }
    if ($case -eq 'unexpected-exit') { $code = 23 }
    $json = if ($case -eq 'invalid-json') { '{broken' } else { ConvertTo-Json -InputObject $fixture -Depth 8 }
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'payload.json'), $json, $utf8)
    $python = "from pathlib import Path`nimport sys`nprint(Path(__file__).with_name('payload.json').read_text(encoding='utf-8'))`nsys.exit($code)`n"
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-rules-freshness.py'), $python, $utf8)
    $memoryCode = if ($case -eq 'memory-error') { 1 } else { 0 }
    [IO.File]::WriteAllText($memoryProbe, "process.exit($memoryCode)", $utf8)
    if ($case -eq 'empty-sync') { [IO.File]::WriteAllText((Join-Path $fixtureRoot 'sync.sh'), "exit 0`n", $utf8) }
    elseif ($case -eq 'blank-sync') { [IO.File]::WriteAllText((Join-Path $fixtureRoot 'sync.sh'), "printf '\n'`n", $utf8) }
    elseif ($case -eq 'ok-feature-sync') { [IO.File]::WriteAllText((Join-Path $fixtureRoot 'sync.sh'), "printf 'same fixture\nOK   codex:prompt-perfector\nSKILL ABSENT grok:optional\n'`n", $utf8) }
    else { [IO.File]::WriteAllText((Join-Path $fixtureRoot 'sync.sh'), "printf 'same fixture\n'`n", $utf8) }
    if ($case -eq 'missing-chat') { Remove-Item -LiteralPath (Join-Path $fixtureRoot 'chat-preferences.md') }
    else { [IO.File]::WriteAllText($chatPath, $fixtureMarkdown, $utf8) }
    if ($case -eq 'chat-state') { [IO.File]::WriteAllText((Join-Path $fixtureRoot '.daily-check-chat-preferences.sha256'), 'broken', $utf8) }
    $tripRun = if ($case -eq 'tripwire-hourly-ok') { (Get-Date).AddMinutes(-120).ToString('s') } elseif ($case -eq 'tripwire-stale') { (Get-Date).AddMinutes(-190).ToString('s') } else { (Get-Date).ToString('s') }
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'tripwire-state.json'), (ConvertTo-Json @{ lastRun = $tripRun }), $utf8)
    $output = @(& $hostExe -NoProfile -File (Join-Path $fixtureRoot 'daily-rules-check.ps1') -CheckOnly)
    $exitCode = $LASTEXITCODE
    $result = ConvertFrom-Json -InputObject ($output -join "`n") -ErrorAction Stop
    $expectedExit = if ($case -in @('clean', 'ok-feature-sync', 'tripwire-hourly-ok')) { 0 } else { 1 }
    if ($exitCode -ne $expectedExit -or ($result.Status -eq 'ATTENTION') -ne ($expectedExit -eq 1)) { throw "process fixture $case failed" }
    if (Test-Path -LiteralPath (Join-Path $fixtureRoot 'daily-rules-check.log')) { throw 'CheckOnly wrote a log' }
    if ($case -ne 'chat-state' -and (Test-Path -LiteralPath (Join-Path $fixtureRoot '.daily-check-chat-preferences.sha256'))) { throw 'CheckOnly wrote state' }
    if ($case -eq 'chat-state' -and (Get-Content -LiteralPath (Join-Path $fixtureRoot '.daily-check-chat-preferences.sha256') -Raw) -ne 'broken') { throw 'CheckOnly altered existing state' }
    $script:passed++
  }
  # Normal scheduled runs must return a failure when bookkeeping cannot be saved.
  Remove-Item -LiteralPath (Join-Path $fixtureRoot '.daily-check-chat-preferences.sha256')
  foreach ($case in @('state-write', 'log-write')) {
    $fixture = New-FreshFixture
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'payload.json'), (ConvertTo-Json -InputObject $fixture -Depth 8), $utf8)
    $blockedPath = Join-Path $fixtureRoot $(if ($case -eq 'state-write') { '.daily-check-chat-preferences.sha256' } else { 'daily-rules-check.log' })
    if (Test-Path -LiteralPath $blockedPath) { Remove-Item -LiteralPath $blockedPath }
    New-Item -ItemType Directory -Path $blockedPath | Out-Null
    $output = @(& $hostExe -NoProfile -File (Join-Path $fixtureRoot 'daily-rules-check.ps1') -NoNotification)
    $exitCode = $LASTEXITCODE
    $result = ConvertFrom-Json -InputObject ($output -join "`n") -ErrorAction Stop
    if ($exitCode -ne 1 -or $result.Status -ne 'ATTENTION') { throw "bookkeeping fixture $case failed" }
    Remove-Item -LiteralPath $blockedPath
    $script:passed++
  }
  $state = Join-Path $fixtureRoot '.daily-check-chat-preferences.sha256'
  [IO.File]::WriteAllText($chatPath, $fixtureMarkdown, $utf8)
  $legacyDigest = Get-LocalRuleHash $chatPath
  [IO.File]::WriteAllText($state, $legacyDigest, $utf8)
  $expectedPaste = 'paste-sha256:9393AA2FB10E17DC8639791FD0B5F25051E992015741A7D5EEB03221022A4BD4'
  foreach ($case in @('legacy-check-only', 'legacy-exact', 'prose-only', 'paste-changed', 'unchanged-replay', 'legacy-unmatched', 'invalid-fence')) {
    switch ($case) {
      'prose-only' { [IO.File]::WriteAllText($chatPath, $fixtureMarkdown.Replace('First heading', 'New heading'), $utf8) }
      'paste-changed' { [IO.File]::WriteAllText($chatPath, $fixtureMarkdown.Replace('Synthetic preference', 'Different preference'), $utf8) }
      'legacy-unmatched' { [IO.File]::WriteAllText($state, ('0' * 64), $utf8) }
      'invalid-fence' { [IO.File]::WriteAllText($chatPath, $fixtureMarkdown + '```', $utf8) }
    }
    $mode = if ($case -eq 'legacy-check-only') { '-CheckOnly' } else { '-NoNotification' }
    $output = @(& $hostExe -NoProfile -File (Join-Path $fixtureRoot 'daily-rules-check.ps1') $mode)
    $exitCode = $LASTEXITCODE
    $result = ConvertFrom-Json -InputObject ($output -join "`n") -ErrorAction Stop
    $newState = [IO.File]::ReadAllText($state)
    $reminder = @($result.Housekeeping -match '^Paste-ready chat preferences changed').Count
    $expectedExit = if ($case -in 'legacy-unmatched', 'invalid-fence') { 1 } else { 0 }
    if ($exitCode -ne $expectedExit -or $reminder -ne [int]($case -eq 'paste-changed')) {
      throw "paste fingerprint fixture $case failed"
    }
    if ($case -eq 'paste-changed') {
      $logPath = Join-Path $fixtureRoot 'daily-rules-check.log'
      $latestLog = Get-Content -LiteralPath $logPath -Tail 1
      if ($result.Status -cne 'HOUSEKEEPING' -or $result.Critical.Count -ne 0 -or $result.Problems.Count -ne 0 -or
          $latestLog -notmatch ' HOUSEKEEPING .*Paste-ready chat preferences changed') {
        throw 'A mere re-paste reminder must be logged as housekeeping, not a failing problem'
      }
    }
    if ($case -eq 'legacy-check-only' -and $newState -cne $legacyDigest) {
      throw 'CheckOnly migrated the legacy baseline'
    }
    if ($case -in 'legacy-exact', 'prose-only' -and $newState -cne $expectedPaste) {
      throw "paste fingerprint fixture $case stored incorrect digest"
    }
    if ($case -in 'legacy-unmatched', 'invalid-fence' -and $newState -ne ('0' * 64)) {
      throw "paste fingerprint fixture $case replaced the unverified baseline"
    }
    $script:passed++
  }

  # CRITICAL vs HOUSEKEEPING split regression cases (offline).
  [IO.File]::WriteAllText($chatPath, $fixtureMarkdown, $utf8)
  [IO.File]::WriteAllText($state, $expectedPaste, $utf8)
  [IO.File]::WriteAllText((Join-Path $fixtureRoot 'tripwire-state.json'), (ConvertTo-Json @{ lastRun = (Get-Date).ToString('s') }), $utf8)
  foreach ($splitCase in @('recorded-hash-lag-sync-pass', 'recorded-hash-lag-sync-fail', 'dead-doc-links', 'overdue-review-by', 'control-route-reopened', 'housekeeping-log-no-critical')) {
    $fixture = New-FreshFixture
    $code = 0
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'sync.sh'), "printf 'same fixture\n'`n", $utf8)
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-doc-links.py'), "print('0 problems')`n", $utf8)
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-control-routes.ps1'), "param([switch]`$Watch)`nWrite-Output 'ok synthetic'`nexit 0`n", $utf8)
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'review-digest.md'), "# Documents past their review-by date`n`nNone.`n", $utf8)
    if ($splitCase -in 'recorded-hash-lag-sync-pass', 'recorded-hash-lag-sync-fail') {
      $fixture.files[0].matches_recorded_hash = $false
      $fixture.status = 'drift-owner-action-required'
      $code = 1
      if ($splitCase -eq 'recorded-hash-lag-sync-fail') {
        [IO.File]::WriteAllText((Join-Path $fixtureRoot 'sync.sh'), "printf 'diff fixture\n'; exit 1`n", $utf8)
      }
    } elseif ($splitCase -in 'dead-doc-links', 'housekeeping-log-no-critical') {
      [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-doc-links.py'), "import sys`nprint('doc.md:1: dead-link: missing.md')`nprint('1 problem(s)')`nsys.exit(1)`n", $utf8)
    } elseif ($splitCase -eq 'overdue-review-by') {
      [IO.File]::WriteAllText((Join-Path $fixtureRoot 'review-digest.md'), "# Documents past their review-by date`n`n- D:\\Repos\\Example.md  (due 2026-11-01; owner Test)`n", $utf8)
    } elseif ($splitCase -eq 'control-route-reopened') {
      [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-control-routes.ps1'), "param([switch]`$Watch)`nWrite-Output 'REOPENED S5 test'`nexit 1`n", $utf8)
    }
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'payload.json'), (ConvertTo-Json -InputObject $fixture -Depth 8), $utf8)
    $python = "from pathlib import Path`nimport sys`nprint(Path(__file__).with_name('payload.json').read_text(encoding='utf-8'))`nsys.exit($code)`n"
    [IO.File]::WriteAllText((Join-Path $fixtureRoot 'check-rules-freshness.py'), $python, $utf8)
    $flag = if ($splitCase -eq 'housekeeping-log-no-critical') { '-NoNotification' } else { '-CheckOnly' }
    $output = @(& $hostExe -NoProfile -File (Join-Path $fixtureRoot 'daily-rules-check.ps1') $flag)
    $exitCode = $LASTEXITCODE
    $result = ConvertFrom-Json -InputObject ($output -join "`n") -ErrorAction Stop
    switch ($splitCase) {
      'recorded-hash-lag-sync-pass' {
        if ($exitCode -ne 0 -or $result.Status -cne 'HOUSEKEEPING' -or $result.Critical.Count -ne 0 -or -not ($result.Housekeeping -match 'matches_recorded_hash failed')) {
          throw "$splitCase failed"
        }
      }
      'recorded-hash-lag-sync-fail' {
        if ($exitCode -ne 1 -or $result.Status -cne 'ATTENTION' -or -not ($result.Critical -match 'copy check failed') -or -not ($result.Critical -match 'matches_recorded_hash failed')) {
          throw "$splitCase failed"
        }
      }
      'dead-doc-links' {
        if ($exitCode -ne 0 -or $result.Status -cne 'HOUSEKEEPING' -or $result.Critical.Count -ne 0 -or -not ($result.Housekeeping -match '^documentation links:')) {
          throw "$splitCase failed"
        }
      }
      'overdue-review-by' {
        if ($exitCode -ne 0 -or $result.Status -cne 'HOUSEKEEPING' -or $result.Critical.Count -ne 0 -or -not ($result.Housekeeping -match '^overdue review-by dates:')) {
          throw "$splitCase failed"
        }
      }
      'control-route-reopened' {
        if ($exitCode -ne 1 -or $result.Status -cne 'ATTENTION' -or -not ($result.Critical -match '^control routes: REOPENED S5')) {
          throw "$splitCase failed"
        }
      }
      'housekeeping-log-no-critical' {
        $logText = Get-Content -LiteralPath (Join-Path $fixtureRoot 'daily-rules-check.log') -Raw
        if ($exitCode -ne 0 -or $result.Status -cne 'HOUSEKEEPING' -or $logText -notmatch 'HOUSEKEEPING' -or $logText -notmatch 'housekeeping: documentation links:') {
          throw "$splitCase failed"
        }
      }
    }
    $script:passed++
  }
} finally {
  if ([string]::IsNullOrEmpty($prevApm)) { Remove-Item Env:RULES_CHECK_APM_SCRIPT -ErrorAction SilentlyContinue } else { $env:RULES_CHECK_APM_SCRIPT = $prevApm }
  if ([string]::IsNullOrEmpty($prevCtl)) { Remove-Item Env:RULES_CHECK_CONTROL_SCRIPT -ErrorAction SilentlyContinue } else { $env:RULES_CHECK_CONTROL_SCRIPT = $prevCtl }
  if ([string]::IsNullOrEmpty($prevTrip)) { Remove-Item Env:RULES_CHECK_TRIPWIRE_STATE -ErrorAction SilentlyContinue } else { $env:RULES_CHECK_TRIPWIRE_STATE = $prevTrip }
  if ([string]::IsNullOrEmpty($prevDigest)) { Remove-Item Env:RULES_CHECK_REVIEW_DIGEST -ErrorAction SilentlyContinue } else { $env:RULES_CHECK_REVIEW_DIGEST = $prevDigest }
  $resolvedFixture = [IO.Path]::GetFullPath($fixtureRoot)
  if (-not $resolvedFixture.StartsWith($tempParent, [StringComparison]::OrdinalIgnoreCase) -or
      (Split-Path $resolvedFixture -Leaf) -notmatch '^josh-rules-check-[a-f0-9]{32}$') { throw 'unsafe fixture cleanup path' }
  if (Test-Path -LiteralPath $resolvedFixture) { Remove-Item -LiteralPath $resolvedFixture -Recurse -Force }
}
"PASS: $script:passed offline cases; PowerShell $($PSVersionTable.PSVersion); no provider calls"
