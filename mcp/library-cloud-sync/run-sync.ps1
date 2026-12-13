# Runs the cloud library sync at low CPU priority, one run at a time, and keeps a short local log (counts only).
# Default is a dry run. Add -Apply to upload. -Limit N for a first small test.
# Run:  powershell -NoProfile -ExecutionPolicy Bypass -File run-sync.ps1 [-Apply] [-Limit 20] [-Source library] [-Config path\to\sources.json]
param([switch]$Apply, [int]$Limit = 0, [string]$Source = '', [int]$MaxTokens = 0, [string]$Config = '')
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$logDir = Join-Path $env:LOCALAPPDATA 'library-cloud-sync'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

# Prefer the py launcher (never the Microsoft Store stub); fall back to a real python.exe.
$exe = $null; $pre = @()
$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { $exe = $py.Source; $pre = @('-3') }
else {
  $cand = Get-Command python -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*WindowsApps*' } | Select-Object -First 1
  if (-not $cand) { throw 'Python not found (only the Microsoft Store stub)' }
  $exe = $cand.Source
}
$q = { param($s) '"' + ($s -replace '"', '\"') + '"' }
$argList = $pre + @(& $q (Join-Path $here 'library_cloud_sync.py'))
if ($Apply) { $argList += '--apply' }
if ($Limit -lt 0 -or $MaxTokens -lt 0) { throw '-Limit and -MaxTokens must be zero or greater' }
if ($Limit -gt 0) { $argList += @('--limit', $Limit) }
if ($Source) { $argList += @('--source', $Source) }
if ($Config) { $argList += @('--config', (& $q $Config)) }
if ($MaxTokens -gt 0) { $argList += @('--max-tokens', $MaxTokens) }
# Each run writes its own file; last-run.json is replaced only once that run has finished.
$out = Join-Path $logDir ("run-{0}-{1}.json" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $PID)
$p = Start-Process -FilePath $exe -ArgumentList ($argList -join ' ') -NoNewWindow -PassThru -RedirectStandardOutput $out
try { $p.PriorityClass = 'BelowNormal' } catch {}
$p.WaitForExit()
Get-Content $out
Copy-Item -LiteralPath $out -Destination (Join-Path $logDir 'last-run.json') -Force
Get-ChildItem -LiteralPath $logDir -Filter 'run-*.json' | Sort-Object LastWriteTime -Descending | Select-Object -Skip 10 | Remove-Item -Force -ErrorAction SilentlyContinue
Add-Content (Join-Path $logDir 'runs.log') ("{0} exit={1}" -f (Get-Date -Format s), $p.ExitCode)
exit $p.ExitCode
