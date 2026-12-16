$ErrorActionPreference = 'Stop'
$path = Join-Path $PSScriptRoot 'claude-session-cap.ps1'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
if ($errors) { throw ($errors | Out-String) }

# Load individual helper definitions only. The launcher and its I/O never run.
$helpers = 'LastActivity','CheckStage','Snapshot','Tree','Ancestors','ProtectReasons','ProtectedProc','IsHub'
foreach ($fn in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in $helpers }, $true)) {
  . ([scriptblock]::Create($fn.Extent.Text))
}
function Assert($ok, $message) { if (-not $ok) { throw $message } }

$now = Get-Date
$old = $now.AddHours(-3)
$rebuilt = LastActivity $null 1 2 $old $now
Assert ($rebuilt -eq $now) 'An old transcript cannot backdate a rebuilt CPU baseline'
$prev = @{lastActive=$rebuilt.ToString('o');rootCpu=1;totalCpu=2}
$later = $now.AddMinutes(20)
Assert ((LastActivity $prev 1 2 $old $later) -eq $now) 'The next complete sample retains the rebuilding time'
Assert ((LastActivity $prev 3 4 $old $later) -eq $later) 'Root activity resets the idle window'
Assert ((LastActivity $prev 1 10 $old $later) -eq $later) 'Child activity resets the idle window'
Assert ((LastActivity $prev 1 2 $later $later) -eq $later) 'Transcript activity resets the idle window'
$root = [pscustomobject]@{ProcessId=1; ParentProcessId=2; CreationDate=$now; Name='claude.exe'; CommandLine='claude'}
$child = [pscustomobject]@{ProcessId=2; ParentProcessId=1; CreationDate=$now; Name='worker.exe'; CommandLine='worker'}
$stale = [pscustomobject]@{ProcessId=3; ParentProcessId=1; CreationDate=$now.AddMinutes(-1); Name='worker.exe'; CommandLine='stale'}
$byId = @{1=$root;2=$child;3=$stale}
$byParent = @{'1'=@($child,$child,$stale);'2'=@($root)}
$tree = @(Tree 1)
Assert ($tree.Count -eq 2 -and $tree[0].ProcessId -eq 2 -and $tree[1].ProcessId -eq 3) 'Tree must visit descendants once without looping'

$cpu = @{1=10}
$ProtRe = 'hermes'
$RcRe = '--rc'
$Shells = @()
$selfAnc = @()
$hubPids = @()
Assert ('stale-parent-link' -in @(ProtectReasons $root)) 'An ambiguous parent link must protect the whole candidate'
$cpu[3] = 5
Assert ('incomplete-cpu-sample' -in @(ProtectReasons $root)) 'Missing child CPU must protect the root'
$cpu[2] = 5
Assert ('incomplete-cpu-sample' -notin @(ProtectReasons $root)) 'Complete CPU should clear the missing-evidence flag'
$child.CommandLine = $null
Assert ('incomplete-process-metadata' -in @(ProtectReasons $root)) 'Missing child metadata must protect the root'

function Log($message) {}
function Get-Process { @() }
function Get-CimInstance {
  param($ClassName, $Namespace, $Filter, $OperationTimeoutSec)
  if ($ClassName -eq 'Win32_Process') { return $root }
  throw 'synthetic listener lookup failure'
}
$runClock = [diagnostics.stopwatch]::StartNew()
$failed = $false
try { Snapshot } catch { $failed = $_.Exception.Message -eq 'synthetic listener lookup failure' }
Assert $failed 'Unavailable listener inventory must terminate the snapshot'
$runClock = [pscustomobject]@{Elapsed=[timespan]::FromSeconds(240);ElapsedMilliseconds=240000}
$failed = $false
try { CheckStage 'synthetic-budget' 0 } catch { $failed = $_.Exception.Message -eq 'time budget expired before enforcement' }
Assert $failed 'Expired budget must stop before enforcement'
'Claude session cap synthetic checks passed.'
