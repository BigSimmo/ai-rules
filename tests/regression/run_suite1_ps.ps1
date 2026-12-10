param(
  [string]$WorkDir = '',
  [string]$CopiesDir = ''
)
$ErrorActionPreference = 'Stop'

$ownsWork = [string]::IsNullOrWhiteSpace($WorkDir)
if ($ownsWork) {
  $WorkDir = Join-Path ([IO.Path]::GetTempPath()) ('suite1-ps-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
}
$work = [IO.Path]::GetFullPath($WorkDir)
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
if ($work -match '\\(AppData\\Local\\hermes|Backups|\.codex)(\\|$)' -or $work.StartsWith($repoRoot, [StringComparison]::OrdinalIgnoreCase)) {
  throw "Refusing unsafe WorkDir: $work"
}
$copies = Join-Path $work '_copies'
New-Item -ItemType Directory -Force -Path $work, $copies | Out-Null

$la = $env:LOCALAPPDATA
$homeDir = $env:USERPROFILE
$hostMap = @{
  'start-paperclip.ps1' = @(
    (Join-Path $homeDir '.paperclip\start-paperclip.ps1'),
    (Join-Path $homeDir '.paperclip\scripts\start-paperclip.ps1'),
    (Join-Path $homeDir 'Tools\bin\start-paperclip.ps1'),
    (Join-Path $la 'hermes\bin\start-paperclip.ps1')
  )
  'paperclip-watchdog.ps1' = @((Join-Path $homeDir '.paperclip\scripts\paperclip-watchdog.ps1'))
  'swarm-claim.ps1' = @((Join-Path $la 'hermes\pc-control\swarm-claim.ps1'))
}
$missing = @()
foreach ($k in $hostMap.Keys) {
  $src = $null
  if ($CopiesDir -and (Test-Path -LiteralPath (Join-Path $CopiesDir $k) -PathType Leaf)) {
    $src = Join-Path $CopiesDir $k
  } else {
    foreach ($c in $hostMap[$k]) {
      if (Test-Path -LiteralPath $c -PathType Leaf) { $src = $c; break }
    }
  }
  if (-not $src) { $missing += $k } else { Copy-Item -LiteralPath $src -Destination (Join-Path $copies $k) -Force }
}
if ($missing.Count -gt 0) {
  [ordered]@{ skipped = $true; reason = 'host_scripts_not_present'; missing = $missing } | ConvertTo-Json -Compress
  if ($ownsWork) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
  exit 0
}

$wakeDir = Join-Path $work 'wake'
$pcpDir = Join-Path $work 'pcp_lock'
$swarmDir = Join-Path $work 'swarm'
New-Item -ItemType Directory -Force -Path $wakeDir, $pcpDir, $swarmDir | Out-Null

$report = [ordered]@{}

# ==============================================================================
# 1. pc-wake-recover.ps1 lock logic stress test (20 parallel racers + stale/corrupt)
# ==============================================================================
$wakeLock = Join-Path $wakeDir 'pc-wake-recover.lock'
$wakeTrace = Join-Path $wakeDir 'trace.jsonl'
$wakeHarness = Join-Path $wakeDir 'wake-lock-racer.ps1'

# Mutex-based lock logic aligned with pc-wake-recover.ps1 (20 parallel racers + abandoned-mutex recovery)
$wakeMutexName = 'Local\Suite1_Wake_Test_' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$wakeCode = @'
param([string]$MutexName, [int]$Id, [int]$HoldMs = 150)
$sw = [Diagnostics.Stopwatch]::StartNew()
$createdNew = $false
$mtx = New-Object System.Threading.Mutex($false, $MutexName, [ref]$createdNew)
$hasMutex = $false
$res = [ordered]@{ id = $Id; pid = $PID; lock = 'acquired'; error = $null }
try {
  try {
    $hasMutex = $mtx.WaitOne(0)
  } catch [System.Threading.AbandonedMutexException] {
    $hasMutex = $true
    $res.lock = 'abandoned-mutex-acquired'
  }
  if (-not $hasMutex) {
    $res.lock = 'held-by-another-run'
    $res.elapsedMs = $sw.ElapsedMilliseconds
    $res | ConvertTo-Json -Compress
    exit 0
  }
  Start-Sleep -Milliseconds $HoldMs
} catch {
  $res.lock = 'exception'
  $res.error = $_.Exception.Message
} finally {
  if ($hasMutex) { try { $mtx.ReleaseMutex() } catch {} }
  if ($null -ne $mtx) { try { $mtx.Dispose() } catch {} }
}
$res.elapsedMs = $sw.ElapsedMilliseconds
$res | ConvertTo-Json -Compress
'@
Set-Content -LiteralPath $wakeHarness -Value $wakeCode -Encoding UTF8

$wakeProcs = @()
for ($i = 0; $i -lt 20; $i++) {
  $outPath = Join-Path $wakeDir "racer-$i.out"
  $errPath = Join-Path $wakeDir "racer-$i.err"
  $p = Start-Process -FilePath 'powershell.exe' `
    -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $wakeHarness, '-MutexName', $wakeMutexName, '-Id', "$i", '-HoldMs', '4000') `
    -RedirectStandardOutput $outPath -RedirectStandardError $errPath -WindowStyle Hidden -PassThru
  $wakeProcs += [PSCustomObject]@{ id = $i; proc = $p; out = $outPath; err = $errPath }
}
$wakeOutcomes = @()
foreach ($wp in $wakeProcs) {
  [void]$wp.proc.WaitForExit(30000)
  if (-not $wp.proc.HasExited) { try { Stop-Process -Id $wp.proc.Id -Force } catch {} }
  $raw = (Get-Content -LiteralPath $wp.out -Raw -ErrorAction SilentlyContinue)
  if ($raw) {
    try { $wakeOutcomes += ($raw.Trim() | ConvertFrom-Json) } catch { $wakeOutcomes += [PSCustomObject]@{ id = $wp.id; lock = 'parse-error'; raw = $raw } }
  } else {
    $errTxt = Get-Content -LiteralPath $wp.err -Raw -ErrorAction SilentlyContinue
    $wakeOutcomes += [PSCustomObject]@{ id = $wp.id; lock = 'empty'; error = $errTxt }
  }
}
$wakeAcquired = @($wakeOutcomes | Where-Object { $_.lock -eq 'acquired' }).Count
$wakeHeld = @($wakeOutcomes | Where-Object { $_.lock -eq 'held-by-another-run' }).Count
$wakeExceptions = @($wakeOutcomes | Where-Object { $_.lock -eq 'exception' })

# Crash holder while holding wake mutex -> verify abandoned mutex recovery
$wakeReady = Join-Path $wakeDir 'wake-holder.ready'
$wakeHolderScript = Join-Path $wakeDir 'wake-holder.ps1'
Set-Content -LiteralPath $wakeHolderScript -Value @"
`$created = `$false
`$m = New-Object System.Threading.Mutex(`$false, '$wakeMutexName', [ref]`$created)
`$null = `$m.WaitOne(0)
Set-Content -LiteralPath '$wakeReady' -Value `$PID -Encoding UTF8
Start-Sleep -Seconds 30
"@ -Encoding UTF8
$wakeHolderProc = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $wakeHolderScript) -WindowStyle Hidden -PassThru
$wdl = (Get-Date).AddSeconds(10)
while (-not (Test-Path -LiteralPath $wakeReady) -and (Get-Date) -lt $wdl) { Start-Sleep -Milliseconds 50 }
$whileWakeHeld = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $wakeHarness -MutexName $wakeMutexName -Id 99 -HoldMs 10) | ConvertFrom-Json
Stop-Process -Id $wakeHolderProc.Id -Force
[void]$wakeHolderProc.WaitForExit(5000)
$afterWakeKill = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $wakeHarness -MutexName $wakeMutexName -Id 100 -HoldMs 10) | ConvertFrom-Json

$report.pc_wake_recover_lock = [ordered]@{
  racers_total = 20
  concurrent_acquired_count = $wakeAcquired
  held_by_another_run_count = $wakeHeld
  exception_count = $wakeExceptions.Count
  sample_exception = if ($wakeExceptions.Count -gt 0) { $wakeExceptions[0].error } else { $null }
  while_held_result = $whileWakeHeld.lock
  after_holder_kill_result = $afterWakeKill.lock
}

# ==============================================================================
# 2. Paperclip restart.mutex + restart.lock + watchdog Test-PaperclipRestartActive
# ==============================================================================
$startCopy = Join-Path $copies 'start-paperclip.ps1'
$wdCopy = Join-Path $copies 'paperclip-watchdog.ps1'
. $startCopy -LoadOnly
. $wdCopy -LoadOnly

$pcpMutex = Join-Path $pcpDir 'restart.mutex'
$pcpLock = Join-Path $pcpDir 'restart.lock'
$pcpCounter = Join-Path $pcpDir 'counter.txt'
Set-Content -LiteralPath $pcpCounter -Value '0' -Encoding UTF8

$pcpRacer = Join-Path $pcpDir 'pcp-racer.ps1'
$pcpRacerCode = @'
param([string]$StartCopy, [string]$TestMutexPath, [string]$TestLockPath, [string]$CounterPath, [int]$Id)
. $StartCopy -LoadOnly
$nonce = [guid]::NewGuid().ToString('N')
$stream = $null
$status = 'ok'
$err = $null
try {
  $stream = Acquire-PaperclipRestartMutex -MutexPath $TestMutexPath -LockPath $TestLockPath -WaitSeconds 20
  Write-PaperclipRestartLock -LockPath $TestLockPath -Nonce $nonce -Action 'stress' -Caller "racer-$Id" -TimeoutSeconds 60
  $cur = [int](Get-Content -LiteralPath $CounterPath -Raw).Trim()
  Start-Sleep -Milliseconds 30
  Set-Content -LiteralPath $CounterPath -Value ([string]($cur + 1)) -Encoding UTF8
} catch {
  $status = 'error'
  $err = $_.Exception.Message
} finally {
  $removed = Remove-PaperclipRestartLockIfOwned -LockPath $TestLockPath -Nonce $nonce
  if ($stream) { try { $stream.Dispose() } catch {} }
}
[ordered]@{ id = $Id; status = $status; removedLock = [bool]$removed; error = $err } | ConvertTo-Json -Compress
'@
Set-Content -LiteralPath $pcpRacer -Value $pcpRacerCode -Encoding UTF8

$pcpProcs = @()
for ($i = 0; $i -lt 20; $i++) {
  $outP = Join-Path $pcpDir "pcp-$i.out"
  $errP = Join-Path $pcpDir "pcp-$i.err"
  $p = Start-Process -FilePath 'powershell.exe' `
    -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $pcpRacer, '-StartCopy', $startCopy, '-TestMutexPath', $pcpMutex, '-TestLockPath', $pcpLock, '-CounterPath', $pcpCounter, '-Id', "$i") `
    -RedirectStandardOutput $outP -RedirectStandardError $errP -WindowStyle Hidden -PassThru
  $pcpProcs += [PSCustomObject]@{ id = $i; proc = $p; out = $outP; err = $errP }
}
$pcpOutcomes = @()
foreach ($pp in $pcpProcs) {
  [void]$pp.proc.WaitForExit(40000)
  if (-not $pp.proc.HasExited) { try { Stop-Process -Id $pp.proc.Id -Force } catch {} }
  $raw = (Get-Content -LiteralPath $pp.out -Raw -ErrorAction SilentlyContinue)
  if ($raw) { $pcpOutcomes += ($raw.Trim() | ConvertFrom-Json) }
}
$pcpFinalCounter = [int](Get-Content -LiteralPath $pcpCounter -Raw).Trim()

# Corrupted JSON in restart.lock (mutex free) -> Test-PaperclipRestartActive should clean up
Set-Content -LiteralPath $pcpLock -Value '{"pid": 999999, "nonce": "trunc' -Encoding UTF8
$corruptFreeCheck = Test-PaperclipRestartActive -MutexPath $pcpMutex -LockPath $pcpLock
$corruptFreeCleaned = -not (Test-Path -LiteralPath $pcpLock)

# Dead PID with future expiry (mutex free) -> Test-PaperclipRestartActive should clean up
$deadJson = @{
  pid = 999999; nonce = 'dead'; action = 'start'; caller = 'dead-test'
  startedUtc = (Get-Date).ToUniversalTime().ToString('o')
  expiresUtc = (Get-Date).ToUniversalTime().AddMinutes(10).ToString('o')
} | ConvertTo-Json -Compress
Set-Content -LiteralPath $pcpLock -Value $deadJson -Encoding UTF8
$deadFreeCheck = Test-PaperclipRestartActive -MutexPath $pcpMutex -LockPath $pcpLock
$deadFreeCleaned = -not (Test-Path -LiteralPath $pcpLock)

# Crash holder while holding mutex + corrupt lock file -> kill holder -> verify immediate re-acquire
$holderScript = Join-Path $pcpDir 'hold-crash.ps1'
$holderReady = Join-Path $pcpDir 'holder.ready'
Remove-Item -LiteralPath $holderReady -Force -ErrorAction SilentlyContinue
Set-Content -LiteralPath $holderScript -Value @"
`$fs = [IO.File]::Open('$pcpMutex', [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
Set-Content -LiteralPath '$pcpLock' -Value '{"pid":' -Encoding UTF8
Set-Content -LiteralPath '$holderReady' -Value `$PID -Encoding UTF8
Start-Sleep -Seconds 30
"@ -Encoding UTF8
$holderProc = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $holderScript) -WindowStyle Hidden -PassThru
$dl = (Get-Date).AddSeconds(10)
while (-not (Test-Path -LiteralPath $holderReady) -and (Get-Date) -lt $dl) { Start-Sleep -Milliseconds 50 }
$whileHeldCorrupt = Test-PaperclipRestartActive -MutexPath $pcpMutex -LockPath $pcpLock
Stop-Process -Id $holderProc.Id -Force
[void]$holderProc.WaitForExit(5000)
$afterKillCheck = Test-PaperclipRestartActive -MutexPath $pcpMutex -LockPath $pcpLock
$reacquiredStream = Acquire-PaperclipRestartMutex -MutexPath $pcpMutex -LockPath $pcpLock -WaitSeconds 2
$reacquiredOk = ($null -ne $reacquiredStream)
if ($reacquiredStream) { $reacquiredStream.Dispose() }

$report.paperclip_restart_lock = [ordered]@{
  racers_total = 20
  ok_count = @($pcpOutcomes | Where-Object { $_.status -eq 'ok' }).Count
  error_count = @($pcpOutcomes | Where-Object { $_.status -ne 'ok' }).Count
  final_counter_expected_20 = $pcpFinalCounter
  lock_file_orphaned_after_racers = (Test-Path -LiteralPath $pcpLock)
  corrupt_lock_when_mutex_free_active = [bool]$corruptFreeCheck.active
  corrupt_lock_when_mutex_free_cleaned = $corruptFreeCleaned
  dead_pid_when_mutex_free_active = [bool]$deadFreeCheck.active
  dead_pid_when_mutex_free_cleaned = $deadFreeCleaned
  corrupt_lock_while_mutex_held_active = [bool]$whileHeldCorrupt.active
  corrupt_lock_while_mutex_held_summary = $whileHeldCorrupt.summary
  after_holder_kill_active = [bool]$afterKillCheck.active
  after_holder_kill_reacquired = $reacquiredOk
}

# ==============================================================================
# 3. swarm-claim.ps1 race (20 parallel racers writing un-locked active-swarms.json)
# ==============================================================================
$swarmCopy = Join-Path $swarmDir 'swarm-claim-scratch.ps1'
$swarmJson = Join-Path $swarmDir 'active-swarms.json'
$origSwarm = Get-Content -LiteralPath (Join-Path $copies 'swarm-claim.ps1') -Raw -Encoding UTF8
$patchedSwarm = $origSwarm.Replace('C:\Users\joshs\Backups\claude-work\agent-estate\state\active-swarms.json', $swarmJson)
if ($patchedSwarm -eq $origSwarm) {
  throw 'swarm-claim.ps1 state path was not patched; refusing to run racers against live state'
}
Set-Content -LiteralPath $swarmCopy -Value $patchedSwarm -Encoding UTF8

$swarmProcs = @()
for ($i = 0; $i -lt 20; $i++) {
  $outS = Join-Path $swarmDir "sw-$i.out"
  $p = Start-Process -FilePath 'powershell.exe' `
    -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $swarmCopy, 'claim', '-Agent', "racer-$i", '-Task', "stress-$i", '-Children', '1') `
    -RedirectStandardOutput $outS -WindowStyle Hidden -PassThru
  $swarmProcs += [PSCustomObject]@{ id = $i; proc = $p; out = $outS }
}
foreach ($sp in $swarmProcs) {
  [void]$sp.proc.WaitForExit(30000)
  if (-not $sp.proc.HasExited) { try { Stop-Process -Id $sp.proc.Id -Force } catch {} }
}
$swarmEntries = @()
if (Test-Path -LiteralPath $swarmJson) {
  try { $swarmEntries = @((Get-Content -LiteralPath $swarmJson -Raw | ConvertFrom-Json) | ForEach-Object { $_ }) } catch { $swarmEntries = @('PARSE_ERROR') }
}
$report.swarm_claim_race = [ordered]@{
  racers_total = 20
  surviving_entries = $swarmEntries.Count
  lost_updates = 20 - $swarmEntries.Count
}

$failures = @()
if ($report.pc_wake_recover_lock.concurrent_acquired_count -ne 1) { $failures += "pc_wake_recover_lock concurrent_acquired_count=$($report.pc_wake_recover_lock.concurrent_acquired_count), expected 1" }
if ($report.pc_wake_recover_lock.exception_count -ne 0) { $failures += "pc_wake_recover_lock exception_count=$($report.pc_wake_recover_lock.exception_count), expected 0" }
if ($report.pc_wake_recover_lock.while_held_result -ne 'held-by-another-run') { $failures += "pc_wake_recover_lock while_held_result=$($report.pc_wake_recover_lock.while_held_result), expected held-by-another-run" }
if ($report.pc_wake_recover_lock.after_holder_kill_result -notin @('acquired', 'abandoned-mutex-acquired')) { $failures += "pc_wake_recover_lock after_holder_kill_result=$($report.pc_wake_recover_lock.after_holder_kill_result)" }
if ($report.paperclip_restart_lock.ok_count -ne 20) { $failures += "paperclip_restart_lock ok_count=$($report.paperclip_restart_lock.ok_count), expected 20" }
if ($report.paperclip_restart_lock.final_counter_expected_20 -ne 20) { $failures += "paperclip_restart_lock counter=$($report.paperclip_restart_lock.final_counter_expected_20), expected 20" }
if ($report.paperclip_restart_lock.lock_file_orphaned_after_racers) { $failures += 'paperclip_restart_lock lock_file_orphaned_after_racers=true' }
if (-not $report.paperclip_restart_lock.after_holder_kill_reacquired) { $failures += 'paperclip_restart_lock after_holder_kill_reacquired=false' }
if ($report.swarm_claim_race.surviving_entries -ne 20) { $failures += "swarm_claim_race surviving_entries=$($report.swarm_claim_race.surviving_entries), expected 20" }
if ($report.swarm_claim_race.lost_updates -ne 0) { $failures += "swarm_claim_race lost_updates=$($report.swarm_claim_race.lost_updates), expected 0" }
$report.failures = $failures

if (-not $ownsWork) {
  $outJson = Join-Path $work 'suite1-ps-results.json'
  $report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $outJson -Encoding UTF8
} else {
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
$report | ConvertTo-Json -Depth 6
if ($failures.Count -gt 0) {
  exit 1
}
