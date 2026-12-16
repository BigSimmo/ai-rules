# Offline regression tests for post-merge-cloud-sync.ps1 (Windows PowerShell 5.1; zero live Cloud calls).
$ErrorActionPreference = 'Stop'
$srcScript = Join-Path $PSScriptRoot 'post-merge-cloud-sync.ps1'
$tempRoot = Join-Path ([IO.Path]::GetTempPath()) ('pmcs-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$utf8 = New-Object Text.UTF8Encoding($false)
$passed = 0

try {
  New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
  Copy-Item -LiteralPath $srcScript -Destination $tempRoot
  $script = Join-Path $tempRoot 'post-merge-cloud-sync.ps1'
  $callLog = Join-Path $tempRoot 'calls.log'
  [IO.File]::WriteAllText((Join-Path $tempRoot 'core.md'), "# Core`n", $utf8)
  # The sentinel leaves a marker even if the caller ignores its nonzero exit.
  $refreshMarker = Join-Path $tempRoot 'refresh-manifest.called'
  [IO.File]::WriteAllText((Join-Path $tempRoot 'refresh-manifest.py'), "from pathlib import Path; Path(__file__).with_suffix('.called').touch(); raise SystemExit(99)`n", $utf8)

  $fastStub = @'
param([switch]$Check, [switch]$Rules, [switch]$Apply, [switch]$Fallback, [string]$From, [string]$Session, [int]$TimeoutSec, [switch]$Json)
Add-Content -LiteralPath (Join-Path $PSScriptRoot 'calls.log') -Value ("fast Check=$Check Rules=$Rules Apply=$Apply Fallback=$Fallback From=$From Session=$Session")
if ($Apply -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'fast-drift.flag'))) {
  if ($Json) { '{"ok":false,"mode":"rules-apply-fallback","fallback_rc":0,"verify":{"ok":false}}' } else { 'delivery reported, verification failed' }
  exit 1
}
if ($Apply -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'fast-block.flag'))) {
  if ($Json) { '{"ok":false,"blocked":true,"dispatch":{"ok":true},"pending_actions":[{"id":"fixture"}]}' }
  exit 2
}
if ($Apply -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'fast-approval.flag'))) {
  if ($Json) { '{"ok":true,"mode":"rules-apply","dispatch":{"ok":true},"pending_actions":[{"id":"fixture"}]}' }
  exit 0
}
if ($Apply -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'fast-unknown.flag'))) {
  if ($Json) { '{"ok":true,"mode":"rules-apply-fallback","fallback_rc":"0"}' }
  exit 0
}
if ($Apply -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'fast-fail.flag'))) {
  if ($Json) { '{"ok":false,"mode":"rules-apply-fallback","fallback_rc":1}' }
  exit 1
}
if ($Apply -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'fast-staged.flag'))) {
  if ($Json) { '{"ok":true,"mode":"rules-apply-fallback","fallback_rc":0,"staged_apply":{"plan":"PLAN-Rules-Sync-1","sha256":"' + ('ab' * 32) + '","status":"awaiting-apply-approval"},"verify":{"ok":false}}' }
  exit 0
}
if ($Apply -and $Json) { '{"ok":true,"mode":"rules-apply","dispatch":{"ok":true},"pending_actions":[]}' }
elseif ($Json) { '{"ok":true,"status":"match"}' } else { 'fast-stub ok' }
exit 0
'@
  $rulesStub = @'
param([switch]$Check, [switch]$Send, [string]$RequireSnapshotAfter)
Add-Content -LiteralPath (Join-Path $PSScriptRoot 'calls.log') -Value ("rules Check=$Check Send=$Send After=$RequireSnapshotAfter")
if ($Check -and $RequireSnapshotAfter -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'stale.flag'))) {
  'PENDING  No post-delivery snapshot available yet'
  exit 5
}
if ($Check -and $RequireSnapshotAfter -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'drift.flag'))) {
  'DIFFERS  A fresh snapshot contains different rules'
  exit 1
}
if ($Send -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'fail.flag'))) { 'HELD'; exit 2 }
if ($Send -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'child-five.flag'))) { 'fixture child exit 5'; exit 5 }
if ($Send -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'staged.flag'))) {
  'STAGED_PLAN=<full plan id>'
  'STAGED PLAN-Rules-Sync-1 ' + ('ab' * 32) + ' (not live yet): show the plan ID and full SHA in the original chat for one scoped decision. Verify signed activation with -Check.'
  exit 0
}
if ($Check) { 'MATCH    Hermes Cloud and OpenClaw Cloud both report the current rules' } else { 'cloud reported the expected fingerprint' }
exit 0
'@
  [IO.File]::WriteAllText((Join-Path $tempRoot 'sync-cloud-fast.ps1'), $fastStub, $utf8)
  [IO.File]::WriteAllText((Join-Path $tempRoot 'sync-cloud-rules.ps1'), $rulesStub, $utf8)

  $psExe = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"

  # 1. Default dry-run never passes -Apply and never invokes refresh-manifest
  $outDry = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Json 2>&1 | Out-String)
  if ($LASTEXITCODE -ne 0) { throw "dry-run failed: $outDry" }
  $dryJson = $outDry | ConvertFrom-Json
  if ($dryJson.mode -ne 'dry-run' -or $dryJson.mutated -ne $false -or $dryJson.refresh_manifest_called -ne $false) {
    throw "dry-run JSON contract failed: $outDry"
  }
  $callsDry = @(Get-Content -LiteralPath $callLog)
  if ($callsDry.Count -ne 1 -or $callsDry[0] -notmatch '^fast Check=False Rules=True Apply=False Fallback=False ') {
    throw "dry-run unexpectedly invoked a mutating or extra child: $callsDry"
  }
  $passed++

  # 2. -Check runs read-only checks
  [IO.File]::WriteAllText($callLog, '', $utf8)
  $outChk = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Check -Json 2>&1 | Out-String)
  if ($LASTEXITCODE -ne 0) { throw "-Check failed: $outChk" }
  $chkJson = $outChk | ConvertFrom-Json
  if (-not $chkJson.ok -or $chkJson.mode -ne 'check' -or $chkJson.refresh_manifest_called -ne $false) {
    throw "-Check JSON contract failed: $outChk"
  }
  $calls = Get-Content -LiteralPath $callLog -Raw
  if ($calls -notmatch 'fast Check=True' -or $calls -notmatch 'rules Check=True' -or $calls -match 'Apply=True|Send=True') {
    throw "-Check call log unexpected: $calls"
  }
  $passed++

  # 3. -Apply invokes sync-cloud-fast.ps1 -Rules -Apply -Fallback + sync-cloud-rules.ps1 -Check
  [IO.File]::WriteAllText($callLog, '', $utf8)
  $outApp = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -Json 2>&1 | Out-String)
  if ($LASTEXITCODE -ne 0) { throw "-Apply failed: $outApp" }
  $appJson = $outApp | ConvertFrom-Json
  if (-not $appJson.ok -or $appJson.mode -ne 'apply-fast' -or $appJson.refresh_manifest_called -ne $false) {
    throw "-Apply JSON contract failed: $outApp"
  }
  $callsApp = Get-Content -LiteralPath $callLog -Raw
  if ($callsApp -notmatch 'fast Check=False Rules=True Apply=True Fallback=True' -or $callsApp -notmatch 'rules Check=True Send=False') {
    throw "-Apply call log unexpected: $callsApp"
  }
  $passed++

  # 4. -Apply -UseInbox invokes sync-cloud-rules.ps1 -Send + -Check
  [IO.File]::WriteAllText($callLog, '', $utf8)
  $outInb = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -UseInbox -Json 2>&1 | Out-String)
  if ($LASTEXITCODE -ne 0) { throw "-Apply -UseInbox failed: $outInb" }
  $callsInb = Get-Content -LiteralPath $callLog -Raw
  if ($callsInb -notmatch 'rules Check=False Send=True' -or $callsInb -notmatch 'rules Check=True Send=False') {
    throw "-Apply -UseInbox call log unexpected: $callsInb"
  }
  $passed++

  # 5. Rejects -Apply + -Check together
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $outBad = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -Check 2>&1 | Out-String)
    $badRc = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $prevEap
  }
  if ($badRc -ne 2 -or $outBad -notmatch 'Use -Check or -Apply, not both') { throw "expected exit 2 for -Apply -Check, got $badRc ($outBad)" }
  $passed++
  # 6/7. A stale snapshot cannot mark either delivery route failed or verified.
  $staleFlag = Join-Path $tempRoot 'stale.flag'
  [IO.File]::WriteAllText($staleFlag, '', $utf8)
  foreach ($routeArgs in @('fast', 'inbox')) {
    [IO.File]::WriteAllText($callLog, '', $utf8)
    $argsForRoute = @('-Apply', '-Json')
    if ($routeArgs -eq 'inbox') { $argsForRoute += '-UseInbox' }
    $outPending = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script @argsForRoute 2>&1 | Out-String)
    $pendingRc = $LASTEXITCODE
    $pending = $outPending | ConvertFrom-Json
    $pendingCalls = Get-Content -LiteralPath $callLog -Raw
    if ($pendingRc -ne 5 -or $pending.ok -or $pending.status -ne 'pending-snapshot' -or $pending.apply_rc -ne 0 -or
        $pendingCalls -notmatch 'rules Check=True Send=False After=\d{4}-') {
      throw "pending snapshot misclassified for ${routeArgs}: $outPending / $pendingCalls"
    }
    $passed++
  }
  Remove-Item -LiteralPath $staleFlag -Force

  # 8. A real mismatch remains a verification failure.
  $driftFlag = Join-Path $tempRoot 'drift.flag'
  [IO.File]::WriteAllText($driftFlag, '', $utf8)
  $outDrift = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -Json 2>&1 | Out-String)
  $driftRc = $LASTEXITCODE
  $drift = $outDrift | ConvertFrom-Json
  if ($driftRc -ne 1 -or $drift.ok -or $drift.status -ne 'verification-failed') { throw "fresh mismatch misclassified: $outDrift" }
  $passed++
  Remove-Item -LiteralPath $driftFlag -Force

  # 9. Actual delivery failure preserves its exit and never checks a snapshot.
  [IO.File]::WriteAllText((Join-Path $tempRoot 'fail.flag'), '', $utf8)
  [IO.File]::WriteAllText($callLog, '', $utf8)
  $outFail = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -UseInbox -Json 2>&1 | Out-String)
  $failRc = $LASTEXITCODE
  $fail = $outFail | ConvertFrom-Json
  if ($failRc -ne 2 -or $fail.ok -or $fail.status -ne 'delivery-failed' -or
      (Get-Content -LiteralPath $callLog -Raw) -match 'Check=True') { throw "delivery failure misclassified: $outFail" }
  $passed++
  Remove-Item -LiteralPath (Join-Path $tempRoot 'fail.flag') -Force

  # 10-14. Exercise the actual snapshot verifier using only local test fixtures.
  $coreFixture = Join-Path $tempRoot 'core.md'
  $snapshotFixture = Join-Path $tempRoot 'snapshot.json'
  $stateFixture = Join-Path $tempRoot 'state.json'
  $openClawFixture = Join-Path $tempRoot 'openclaw.json'
  $verifier = Join-Path $PSScriptRoot 'sync-cloud-rules.ps1'
  $coreHash = (Get-FileHash -LiteralPath $coreFixture -Algorithm SHA256).Hash.ToLowerInvariant()
  [IO.File]::WriteAllText($openClawFixture, ('{"ok":true,"sha256":"' + $coreHash + '"}'), $utf8)
  $verifyArgs = @('-Check', '-TestCore', $coreFixture, '-TestSnapshot', $snapshotFixture,
    '-TestState', $stateFixture, '-TestOpenClawJson', $openClawFixture, '-TestNow', '2026-12-09T12:02:00Z',
    '-RequireSnapshotAfter', '2026-12-09T12:01:00Z')
  foreach ($scenario in @(
      @{ taken = ''; expected = 5; fingerprint = $coreHash },
      @{ taken = '2026-12-09T12:00:59Z'; expected = 5; fingerprint = $coreHash },
      @{ taken = '2026-12-09T12:01:00Z'; expected = 5; fingerprint = $coreHash },
      @{ taken = '2026-12-09T12:01:01Z'; expected = 0; fingerprint = $coreHash },
      @{ taken = '2026-12-09T12:01:01Z'; expected = 1; fingerprint = ('0' * 64) }
    )) {
    if ($scenario.taken) {
      $fixture = @{ time = @{ utc = $scenario.taken }; HERMES_SHA256 = $scenario.fingerprint } | ConvertTo-Json
      [IO.File]::WriteAllText($snapshotFixture, $fixture, $utf8)
    }
    $verifyOutput = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $verifier @verifyArgs 2>&1 | Out-String)
    $verifyRc = $LASTEXITCODE
    if ($verifyRc -ne $scenario.expected) { throw "snapshot verifier expected $($scenario.expected), got $verifyRc : $verifyOutput" }
    $passed++
  }
  # 15-20. The default fast child's exit can describe broad verification, not delivery.
  foreach ($case in @(
      @{ flag = 'fast-drift.flag'; snapshot = ''; rc = 1; status = 'verification-failed'; delivery = 'reported'; checked = $true },
      @{ flag = 'fast-drift.flag'; snapshot = 'stale.flag'; rc = 5; status = 'pending-snapshot'; delivery = 'reported'; checked = $true },
      @{ flag = 'fast-fail.flag'; snapshot = ''; rc = 1; status = 'delivery-failed'; delivery = 'failed'; checked = $false },
      @{ flag = 'fast-block.flag'; snapshot = ''; rc = 2; status = 'approval-blocked'; delivery = 'unverified'; checked = $false },
      @{ flag = 'fast-approval.flag'; snapshot = ''; rc = 1; status = 'approval-pending'; delivery = 'unverified'; checked = $false },
      @{ flag = 'fast-unknown.flag'; snapshot = ''; rc = 1; status = 'delivery-unverified'; delivery = 'unverified'; checked = $false }
    )) {
    $flag = Join-Path $tempRoot $case.flag
    [IO.File]::WriteAllText($flag, '', $utf8)
    if ($case.snapshot) { [IO.File]::WriteAllText((Join-Path $tempRoot $case.snapshot), '', $utf8) }
    [IO.File]::WriteAllText($callLog, '', $utf8)
    $out = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -Json 2>&1 | Out-String)
    $rc = $LASTEXITCODE
    $result = $out | ConvertFrom-Json
    $checked = (Get-Content -LiteralPath $callLog -Raw) -match 'rules Check=True Send=False'
    if ($rc -ne $case.rc -or $result.ok -or $result.status -ne $case.status -or
        $result.delivery_status -ne $case.delivery -or $checked -ne $case.checked -or
        $result.fast_child_verification_failed -ne ($case.flag -eq 'fast-drift.flag')) {
      throw "fast child result misclassified for $($case.flag)/$($case.snapshot): $out"
    }
    Remove-Item -LiteralPath $flag -Force
    if ($case.snapshot) { Remove-Item -LiteralPath (Join-Path $tempRoot $case.snapshot) -Force }
    $passed++
  }
  # Staged SOUL.md (sync-cloud-rules.ps1 -Send, PR 458) waits on Josh's Apply card: approval-pending with the
  # plan id and sha, never a delivery, and no snapshot check is run against it.
  foreach ($route in @(@{ name = 'inbox'; flag = 'staged.flag' }, @{ name = 'fast'; flag = 'fast-staged.flag' })) {
    $flag = Join-Path $tempRoot $route.flag
    [IO.File]::WriteAllText($flag, '', $utf8)
    [IO.File]::WriteAllText($callLog, '', $utf8)
    $stagedArgs = @('-Apply', '-Json')
    if ($route.name -eq 'inbox') { $stagedArgs += '-UseInbox' }
    $outStaged = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script @stagedArgs 2>&1 | Out-String)
    $stagedRc = $LASTEXITCODE
    $staged = $outStaged | ConvertFrom-Json
    $stagedCalls = Get-Content -LiteralPath $callLog -Raw
    if ($stagedRc -ne 1 -or $staged.ok -or $staged.status -ne 'approval-pending' -or $staged.delivery_status -ne 'staged' -or
        $staged.staged_plan -cne 'PLAN-Rules-Sync-1' -or $staged.staged_sha256 -cne ('ab' * 32) -or
        $null -ne $staged.rules_check_rc -or $stagedCalls -match 'rules Check=True') {
      throw "staged SOUL.md misclassified for $($route.name): $outStaged / $stagedCalls"
    }
    Remove-Item -LiteralPath $flag -Force
    $passed++
  }
  # 21-22. Pending apply yields the original cutoff; passing it to a recheck
  # stays pending on the same stale snapshot, and never sends again.
  $oldSnapshot = Join-Path $tempRoot 'stale.flag'
  [IO.File]::WriteAllText($oldSnapshot, '', $utf8)
  $applyPending = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -Json 2>&1 | Out-String)
  $pendingRc = $LASTEXITCODE
  $applyPendingResult = $applyPending | ConvertFrom-Json
  # Some PowerShell 7 releases coerce ISO strings in JSON to DateTime. Assert
  # the machine-readable wire value, then pass that exact string back.
  $cutoffPattern = '"required_snapshot_after"\s*:\s*"([^"]+)"'
  $cutoff = [regex]::Match($applyPending, $cutoffPattern).Groups[1].Value
  if ($pendingRc -ne 5 -or -not $cutoff -or $applyPendingResult.recheck_command -notlike "*-Check -RequireSnapshotAfter '$cutoff'") {
    throw "pending apply omitted its original recheck command/cutoff: $applyPending"
  }
  $passed++
  [IO.File]::WriteAllText($callLog, '', $utf8)
  $rechecked = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Check -RequireSnapshotAfter $cutoff -Json 2>&1 | Out-String)
  $checkRc = $LASTEXITCODE
  $recheckResult = $rechecked | ConvertFrom-Json
  $recheckCalls = Get-Content -LiteralPath $callLog -Raw
  if ($checkRc -ne 5 -or $recheckResult.mode -ne 'check-post-delivery' -or $recheckResult.status -ne 'pending-snapshot' -or
      [regex]::Match($rechecked, $cutoffPattern).Groups[1].Value -cne $cutoff -or $recheckCalls -notlike "*After=$cutoff*" -or
      $recheckCalls -match 'Apply=True|Send=True') { throw "cutoff was lost or recheck wrote: $rechecked / $recheckCalls" }
  $passed++
  Remove-Item -LiteralPath $oldSnapshot -Force

  # 23-24. A malformed cutoff is refused before either probe and cannot be
  # silently replaced with a plain health check.
  foreach ($bad in @('not-a-time', '2026-02-31T12:01:00Z')) {
    [IO.File]::WriteAllText($callLog, '', $utf8)
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
      $badResult = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Check -RequireSnapshotAfter $bad -Json 2>&1 | Out-String)
      $badRc = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prevEap }
    if ($badRc -ne 2 -or $badResult -notmatch 'valid ISO-8601' -or [IO.File]::ReadAllText($callLog)) {
      throw "invalid cutoff not refused before probes: $badResult"
    }
    $passed++
  }

  # 25. Exit 5 is reserved for pending post-delivery snapshots.
  [IO.File]::WriteAllText((Join-Path $tempRoot 'child-five.flag'), '', $utf8)
  $childFive = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -UseInbox -Json 2>&1 | Out-String)
  $childFiveRc = $LASTEXITCODE
  $childFiveResult = $childFive | ConvertFrom-Json
  if ($childFiveRc -eq 5 -or $childFiveResult.apply_rc -ne 5 -or $childFiveResult.status -ne 'delivery-failed') {
    throw "delivery child accidentally emitted wrapper pending exit: $childFive"
  }
  $passed++

  if (Test-Path -LiteralPath $refreshMarker) { throw 'wrapper invoked refresh-manifest.py' }
} finally {
  if (Test-Path -LiteralPath $tempRoot) { Remove-Item -LiteralPath $tempRoot -Recurse -Force }
}

"PASS: $passed post-merge-cloud-sync offline cases"
