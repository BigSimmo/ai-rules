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
  # Sentinel refresh-manifest.py: fail loudly if post-merge-cloud-sync ever invokes it.
  [IO.File]::WriteAllText((Join-Path $tempRoot 'refresh-manifest.py'), "import sys; sys.exit(99)`n", $utf8)

  $fastStub = @"
param([switch]`$Check, [switch]`$Rules, [switch]`$Apply, [switch]`$Fallback, [string]`$From, [string]`$Session, [int]`$TimeoutSec, [switch]`$Json)
Add-Content -LiteralPath '$callLog' -Value ("fast Check=`$Check Rules=`$Rules Apply=`$Apply Fallback=`$Fallback From=`$From Session=`$Session")
if (`$Json) { '{"ok":true,"status":"match"}' } else { 'fast-stub ok' }
exit 0
"@
  $rulesStub = @"
param([switch]`$Check, [switch]`$Send, [string]`$RequireSnapshotAfter)
Add-Content -LiteralPath '$callLog' -Value ("rules Check=`$Check Send=`$Send After=`$RequireSnapshotAfter")
if (`$Check -and `$RequireSnapshotAfter -and (Test-Path -LiteralPath '$tempRoot/stale.flag')) {
  'PENDING  No post-delivery snapshot available yet'
  exit 5
}
if (`$Check -and `$RequireSnapshotAfter -and (Test-Path -LiteralPath '$tempRoot/drift.flag')) {
  'DIFFERS  A fresh snapshot contains different rules'
  exit 1
}
if (`$Send -and (Test-Path -LiteralPath '$tempRoot/fail.flag')) { 'HELD'; exit 2 }
if (`$Check) { 'MATCH    Hermes Cloud and OpenClaw Cloud both report the current rules' } else { 'cloud reported the expected fingerprint' }
exit 0
"@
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

  # 10-13. Exercise the actual snapshot verifier using only local test fixtures.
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
} finally {
  if (Test-Path -LiteralPath $tempRoot) { Remove-Item -LiteralPath $tempRoot -Recurse -Force }
}

"PASS: $passed post-merge-cloud-sync offline cases"
