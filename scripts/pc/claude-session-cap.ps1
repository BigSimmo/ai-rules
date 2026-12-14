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

$now = Get-Date
$procs = Get-CimInstance Win32_Process
$byParent = $procs | Group-Object ParentProcessId -AsHashTable -AsString
$cpu = @{}
Get-Process | ForEach-Object { try { $cpu[[int]$_.Id] = $_.TotalProcessorTime.TotalSeconds } catch {} }

function Tree($rootId) {
  $out = New-Object System.Collections.Generic.List[object]
  $q = New-Object System.Collections.Queue; $q.Enqueue([int]$rootId)
  while ($q.Count) { $p = $q.Dequeue(); foreach ($c in @($byParent["$p"])) { if ($c) { $out.Add($c); $q.Enqueue([int]$c.ProcessId) } } }
  $out
}
function Transcript($cmd) {
  if ($cmd -match '--resume=([0-9a-f-]{36})') {
    $f = Get-ChildItem "$env:USERPROFILE\.claude\projects" -Recurse -Filter "$($Matches[1]).jsonl" -ErrorAction SilentlyContinue | Select-Object -First 1
    return $f
  }
  $null
}

$roots = $procs | Where-Object { $_.Name -eq 'claude.exe' -and $_.CommandLine -match '--input-format stream-json' -and $_.CommandLine -match '--output-format stream-json' }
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
  $tr = Transcript $r.CommandLine
  $trTime = if ($tr) { $tr.LastWriteTime } else { $null }
  $prev = $state[$key]
  if ($prev) { $last = [datetime]$prev.lastActive; $dRoot = $rootCpu - [double]$prev.rootCpu; $dTot = $total - [double]$prev.totalCpu }
  else { $last = if ($trTime) { $trTime } else { $now }; $dRoot = 0; $dTot = 0 }
  if ($dRoot -gt 1.0 -or $dTot -gt 5.0) { $last = $now }
  if ($trTime -and $trTime -gt $last) { $last = $trTime }
  $newState[$key] = @{ lastActive = $last.ToString('o'); rootCpu = $rootCpu; totalCpu = $total }
  $protect = @()
  if (($now - $start).TotalMinutes -lt $IdleMinutes) { $protect += 'started<idle-window' }
  if (($now - $last).TotalMinutes -lt $IdleMinutes) { $protect += 'active<idle-window' }
  if ($kids | Where-Object { $_.Name -notin 'bash.exe','powershell.exe','pwsh.exe','cmd.exe' -and $_.CommandLine -match 'pc-worker|paperclip\\adapters|run-claude\.mjs|hermes\S*gateway|openclaw\S*gateway|hermes\S*agent' }) { $protect += 'protected-child' }
  $proj = if ($tr) { $tr.Directory.Name } else { '' }
  $rows += [pscustomobject]@{ Pid=$id; Start=$start.ToString('s'); CpuSecRoot=[math]::Round($rootCpu,1); CpuSecTree=[math]::Round($total,1); LastActive=$last.ToString('s'); IdleMin=[math]::Round(($now-$last).TotalMinutes); Children=$kids.Count; Project=$proj; Protected=($protect -join ';') }
}
if ($Inventory) { $rows | Export-Csv -NoTypeInformation -Path (Join-Path $Dir 'before.csv'); $rows | Format-Table -AutoSize | Out-String -Width 250; $newState | ConvertTo-Json -Depth 4 | Set-Content $stateFile; return }
$newState | ConvertTo-Json -Depth 4 | Set-Content $stateFile

$live = @($rows).Count
Log "live session roots=$live max=$Max"
if ($live -le $Max) { Log 'at or under cap: no action'; return }
$excess = $live - $Max
$cands = @($rows | Where-Object { -not $_.Protected } | Sort-Object Start)
foreach ($row in $rows) { if ($row.Protected) { Log "keep pid=$($row.Pid) start=$($row.Start) reason=$($row.Protected)" } }
foreach ($c in $cands) {
  if ($excess -le 0) { Log "keep pid=$($c.Pid) (cap reached)"; continue }
  Log "END pid=$($c.Pid) start=$($c.Start) idleMin=$($c.IdleMin) children=$($c.Children) project=$($c.Project)"
  if ($Mode -eq 'enforce') { & taskkill.exe /PID $c.Pid /T /F 2>&1 | ForEach-Object { Log "  taskkill: $_" } }
  $excess--
}
if ($excess -gt 0) { Log "still over cap by ${excess}: remaining sessions all protected (active or recent)" }
