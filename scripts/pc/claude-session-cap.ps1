<#
Claude_Session_Cap: keep at most $Max live Claude Code desktop sessions by ending the oldest IDLE ones.
Idle = no CPU increase in the session root+children AND no transcript write for IdleMinutes (default 60).
Never ends: sessions started in the last IdleMinutes, sessions with any activity in that window, sessions whose
tree contains hermes / pc-worker / openclaw processes, paperclip -p task runs, or anything that is not a desktop
Claude Code session root (--input-format stream-json). Default mode is read from mode.txt (dry-run|enforce).
Undo: see UNDO.md in the log folder. No secrets are read or logged (command lines are not written to the log).
#>
param(
  [ValidateSet('','dry-run','enforce')][string]$Mode = '',
  [int]$Max = 3,
  [int]$IdleMinutes = 60,
  [string]$Dir = 'C:\Users\joshs\Backups\claude-work\session-cap-20261214',
  [switch]$Inventory
)
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force $Dir | Out-Null
$logFile = Join-Path $Dir 'decisions.log'
$stateFile = Join-Path $Dir 'state.json'
$modeFile = Join-Path $Dir 'mode.txt'
if (-not $Mode) { $Mode = if (Test-Path $modeFile) { (Get-Content $modeFile -Raw).Trim() } else { 'dry-run' } }
if ($Mode -notin 'dry-run','enforce') { $Mode = 'dry-run' }
function Log($m) { Add-Content -Path $logFile -Value ("{0:yyyy-MM-dd HH:mm:ss} [{1}] {2}" -f (Get-Date), $Mode, $m) }


$mtx = New-Object System.Threading.Mutex($false, 'Global\Claude_Session_Cap')
$got = $false
try { $got = $mtx.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $got = $true }
if (-not $got) { Log 'another run is active: exit'; return }
try {

$now = Get-Date
$runClock = [diagnostics.stopwatch]::StartNew()
# After a missing CPU sample, require a full new idle window.
function LastActivity($prev, $rootCpu, $total, $trTime, $now) {
  $last = $now
  if ($prev -and $prev.lastActive) {
    $last = [datetime]$prev.lastActive
    if (($rootCpu - [double]$prev.rootCpu) -gt 1.0 -or ($total - [double]$prev.totalCpu) -gt 5.0) { $last = $now }
  }
  if ($trTime -and $trTime -gt $last) { $last = $trTime }
  return $last
}
function CheckStage($stage, $started) {
  Log ('stage={0} elapsed_ms={1} total_ms={2}' -f $stage, ($runClock.ElapsedMilliseconds - $started), $runClock.ElapsedMilliseconds)
  if ($runClock.Elapsed.TotalSeconds -ge 240) { throw 'time budget expired before enforcement' }
}
function Snapshot {
  $started = $runClock.ElapsedMilliseconds
  $script:procs = @(Get-CimInstance Win32_Process -OperationTimeoutSec 15 -ErrorAction Stop)
  if (-not $script:procs.Count) { throw 'process inventory unavailable' }
  CheckStage 'process-inventory' $started
  $started = $runClock.ElapsedMilliseconds
  $script:byId = @{}; foreach ($p in $script:procs) { $script:byId[[int]$p.ProcessId] = $p }
  $script:byParent = $script:procs | Group-Object ParentProcessId -AsHashTable -AsString
  $script:cpu = @{}
  Get-Process -ErrorAction Stop | ForEach-Object {
    try { if ($null -ne $_.TotalProcessorTime) { $script:cpu[[int]$_.Id] = $_.TotalProcessorTime.TotalSeconds } } catch {}
  }
  CheckStage 'process-cpu' $started
  $started = $runClock.ElapsedMilliseconds
  # MCP hub: owner of the :8746 listener (command-line match in IsHub is the fallback)
  $script:hubPids = @(Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_NetTCPConnection -Filter 'LocalPort=8746 AND State=2' -OperationTimeoutSec 10 -ErrorAction Stop | ForEach-Object { [int]$_.OwningProcess } | Sort-Object -Unique)
  CheckStage 'hub-listener' $started
}
Snapshot

# Services/hub that must never be touched. '.*' (not \S*) so "hermes gateway" with a space matches; [\\/] for both separators.
$ProtRe = 'pc-worker|paperclip[\\/]adapters|run-claude\.mjs|hermes.*(gateway|agent)|openclaw.*gateway'
$RcRe = 'remote[-_ ]?control|--rc\b|\brc-session|--remote\b|bridge-session'
$Shells = 'bash.exe','powershell.exe','pwsh.exe','cmd.exe'

function Ancestors($id) {
  $o = New-Object System.Collections.Generic.List[object]; $seen = @{}
  $cur = [int]$id
  while ($byId.ContainsKey($cur) -and -not $seen[$cur]) { $seen[$cur] = $true; $o.Add($byId[$cur]); $cur = [int]$byId[$cur].ParentProcessId }
  $o
}
$selfAnc = @(Ancestors $PID | ForEach-Object { [int]$_.ProcessId })

function Tree($rootId) {
  $out = New-Object System.Collections.Generic.List[object]
  $rootId = [int]$rootId
  $seen = @{}
  $seen[$rootId] = $true
  $q = [collections.queue]::new()
  $q.Enqueue($rootId)
  while ($q.Count) {
    $parentId = $q.Dequeue()
    foreach ($c in @($byParent[[string]$parentId])) {
      if (-not $c) { continue }
      $childId = [int]$c.ProcessId
      if ($seen.ContainsKey($childId)) { continue }
      $seen[$childId] = $true
      $out.Add($c)
      $q.Enqueue($childId)
    }
  }
  $out
}
function IsHub($c) { $c.CommandLine -match '8746' -and $c.CommandLine -notmatch 'mcp-remote|proxy\.js' }
function ProtectedProc($c) { $c.Name -notin $Shells -and (($c.CommandLine -match $ProtRe) -or (IsHub $c)) }

function ProtectReasons($r) {
  $id = [int]$r.ProcessId
  $kids = Tree $id
  $anc = @(Ancestors $id)
  $out = @()
  if (@($anc + @($kids) | Where-Object { -not $_.CreationDate -or (-not $_.CommandLine -and $_.Name -notin @('System','System Idle Process')) }).Count) { $out += 'incomplete-process-metadata' }
  if (@(@($r) + @($kids) | Where-Object { -not $cpu.ContainsKey([int]$_.ProcessId) }).Count) { $out += 'incomplete-cpu-sample' }
  # taskkill /T walks its own tree. An ambiguous reused PID protects the whole candidate.
  if (@($kids | Where-Object { $_.CreationDate -and $byId[[int]$_.ParentProcessId].CreationDate -gt $_.CreationDate }).Count) { $out += 'stale-parent-link' }
  if ($r.CommandLine -match $RcRe -or ($kids | Where-Object { $_.Name -notin $Shells -and $_.CommandLine -match $RcRe })) { $out += 'remote-control' }
  if ($anc | Where-Object { [int]$_.ProcessId -ne $id -and $_.Name -notin $Shells -and $_.CommandLine -match $RcRe }) { $out += 'remote-control-ancestor' }
  if ($selfAnc -contains $id -or ($kids | Where-Object { $selfAnc -contains [int]$_.ProcessId })) { $out += 'owns-this-script' }
  if ($kids | Where-Object { ProtectedProc $_ }) { $out += 'protected-child' }
  if ($anc | Where-Object { [int]$_.ProcessId -ne $id -and $_.Name -notin $Shells -and (($_.CommandLine -match $ProtRe) -or (IsHub $_)) }) { $out += 'protected-ancestor' }
  if (($hubPids -contains $id) -or ($kids | Where-Object { $hubPids -contains [int]$_.ProcessId }) -or ($anc | Where-Object { $hubPids -contains [int]$_.ProcessId })) { $out += 'mcp-hub' }
  $out
}

$roots = @($procs | Where-Object { $_.Name -eq 'claude.exe' -and $_.CommandLine -match '--input-format stream-json' -and $_.CommandLine -match '--output-format stream-json' })
$resumeIds = @{}
foreach ($r in $roots) { if ($r.CommandLine -match '--resume=([0-9a-f-]{36})') { $resumeIds[$Matches[1]] = $true } }
$started = $runClock.ElapsedMilliseconds
$projFiles = if ($roots.Count) { @(Get-ChildItem "$env:USERPROFILE\.claude\projects" -Recurse -Filter '*.jsonl' -File -ErrorAction Stop) } else { @() }
CheckStage 'transcript-metadata' $started
$started = $runClock.ElapsedMilliseconds
function Transcript($r, $start) {
  if ($r.CommandLine -match '--resume=([0-9a-f-]{36})') { return ($projFiles | Where-Object { $_.BaseName -eq $Matches[1] } | Select-Object -First 1) }
  # fresh session: a transcript not claimed by any --resume root, created within -2..+10 min of the session start
  $m = @($projFiles | Where-Object { -not $resumeIds[$_.BaseName] -and $_.CreationTime -ge $start.AddMinutes(-2) -and $_.CreationTime -le $start.AddMinutes(10) } | Sort-Object CreationTime)
  if ($m.Count -eq 1) { return $m[0] }
  $null
}

$state = @{}
if (Test-Path $stateFile) { try { (Get-Content $stateFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $state[$_.Name] = $_.Value } } catch {} }
$rows = @(); $newState = @{}
foreach ($r in $roots) {
  $id = [int]$r.ProcessId
  $kids = Tree $id
  $start = [datetime]$r.CreationDate
  $key = "$id|$($r.CreationDate)"
  $rootCpu = [double]($cpu[$id]); $total = $rootCpu
  foreach ($k in $kids) { $total += [double]($cpu[[int]$k.ProcessId]) }
  $tr = Transcript $r $start
  $trTime = if ($tr) { $tr.LastWriteTime } else { $null }
  $prev = $state[$key]
  $last = LastActivity $prev $rootCpu $total $trTime $now
  $protect = @()
  if (-not $prev) { $protect += 'no-baseline' }
  if (-not $tr) { $protect += 'no-transcript' }
  if (($now - $start).TotalMinutes -lt $IdleMinutes) { $protect += 'started<idle-window' }
  if (($now - $last).TotalMinutes -lt $IdleMinutes) { $protect += 'active<idle-window' }
  $protect += @(ProtectReasons $r)
  if ('incomplete-cpu-sample' -notin $protect) {
    $newState[$key] = @{ lastActive = $last.ToString('o'); rootCpu = $rootCpu; totalCpu = $total }
  }
  $proj = if ($tr) { $tr.Directory.Name } else { '' }
  $rows += [pscustomobject]@{ Pid=$id; Start=$start.ToString('s'); CreationRaw=[string]$r.CreationDate; CpuSecRoot=[math]::Round($rootCpu,1); CpuSecTree=[math]::Round($total,1); TotalCpu=$total; LastActive=$last; Transcript=$(if($tr){$tr.FullName}else{''}); IdleMin=[math]::Round(($now-$last).TotalMinutes); Children=$kids.Count; Project=$proj; Protected=($protect -join ';') }
}
CheckStage 'candidate-assessment' $started
if ($Inventory) { $rows | Select-Object Pid,Start,CpuSecRoot,CpuSecTree,LastActive,IdleMin,Children,Project,Protected | Export-Csv -NoTypeInformation -Path (Join-Path $Dir 'before.csv'); $newState | ConvertTo-Json -Depth 4 | Set-Content $stateFile -ErrorAction Stop; return }
$newState | ConvertTo-Json -Depth 4 | Set-Content $stateFile -ErrorAction Stop

$live = @($rows).Count
Log "live session roots=$live max=$Max"
if ($live -le $Max) { Log 'at or under cap: no action'; return }
$excess = $live - $Max
$cands = @($rows | Where-Object { -not $_.Protected } | Sort-Object LastActive)
foreach ($row in $rows) { if ($row.Protected) { Log "keep pid=$($row.Pid) start=$($row.Start) reason=$($row.Protected)" } }
foreach ($c in $cands) {
  if ($excess -le 0) { Log "keep pid=$($c.Pid) (cap reached)"; continue }
  $started = $runClock.ElapsedMilliseconds
  # last-moment recheck on a fresh snapshot: PID reuse, whole-tree CPU, and all protections again
  Snapshot
  $chk = $byId[[int]$c.Pid]
  if (-not $chk -or [string]$chk.CreationDate -ne $c.CreationRaw) { Log "skip pid=$($c.Pid): process gone or PID reused"; continue }
  $tot2 = [double]($cpu[[int]$c.Pid]); foreach ($k in (Tree $c.Pid)) { $tot2 += [double]($cpu[[int]$k.ProcessId]) }
  if ([math]::Abs($tot2 - $c.TotalCpu) -gt 2.0) { Log "skip pid=$($c.Pid): whole-tree CPU changed before kill ($([math]::Round($tot2 - $c.TotalCpu,1))s)"; continue }
  $trNow = if ($c.Transcript) { (Get-Item -LiteralPath $c.Transcript -ErrorAction SilentlyContinue).LastWriteTime } else { $null }
  if (-not $trNow) { Log "skip pid=$($c.Pid): transcript metadata unavailable"; continue }
  if ($trNow -and $trNow -gt $c.LastActive) { Log "skip pid=$($c.Pid): transcript written before kill"; continue }
  $again = @(ProtectReasons $chk)
  if ($again.Count) { Log "skip pid=$($c.Pid): protected on recheck ($($again -join ';'))"; continue }
  CheckStage 'enforcement-recheck' $started
  Log "END pid=$($c.Pid) start=$($c.Start) idleMin=$($c.IdleMin) children=$($c.Children) project=$($c.Project)"
  if ($Mode -eq 'enforce') { & taskkill.exe /PID $c.Pid /T /F 2>&1 | ForEach-Object { Log "  taskkill: $_" } }
  $excess--
}
if ($excess -gt 0) { Log "still over cap by ${excess}: remaining sessions all protected or skipped" }
} catch {
  Log ('session cap stopped without further enforcement ({0})' -f $_.Exception.GetType().Name)
  exit 1
} finally { try { $mtx.ReleaseMutex() } catch {} }
