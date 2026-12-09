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
param([switch]`$Check, [switch]`$Send)
Add-Content -LiteralPath '$callLog' -Value ("rules Check=`$Check Send=`$Send")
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

  # 6. Pre-delivery snapshot lag does not fail a successful -Apply
  $lagRulesStub = @"
param([switch]`$Check, [switch]`$Send)
Add-Content -LiteralPath '$callLog' -Value ("rules Check=`$Check Send=`$Send")
if (`$Check) { Write-Output 'DIFFERS  stale snapshot'; exit 1 }
exit 0
"@
  [IO.File]::WriteAllText((Join-Path $tempRoot 'sync-cloud-rules.ps1'), $lagRulesStub, $utf8)
  $outLag = (& $psExe -NoProfile -ExecutionPolicy Bypass -File $script -Apply -Json 2>&1 | Out-String)
  if ($LASTEXITCODE -ne 0) { throw "expected exit 0 when snapshot lags successful apply, got $LASTEXITCODE ($outLag)" }
  $lagJson = $outLag | ConvertFrom-Json
  if (-not $lagJson.ok -or -not $lagJson.snapshot_pending -or $lagJson.rules_check_rc -ne 1) {
    throw "snapshot_pending contract failed: $outLag"
  }
  $passed++
} finally {
  if (Test-Path -LiteralPath $tempRoot) { Remove-Item -LiteralPath $tempRoot -Recurse -Force }
}

"PASS: $passed post-merge-cloud-sync offline cases"
