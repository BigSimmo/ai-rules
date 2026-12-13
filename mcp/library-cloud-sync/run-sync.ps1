# Runs the cloud library sync at low CPU priority, one run at a time, and keeps a short local log (counts only).
# Default is a dry run. Add -Apply to upload. -Limit N for a first small test.
# Run:  powershell -NoProfile -ExecutionPolicy Bypass -File run-sync.ps1 [-Apply] [-Limit 20] [-Source library]
param([switch]$Apply, [int]$Limit = 0, [string]$Source = '', [int]$MaxTokens = 0)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$logDir = Join-Path $env:LOCALAPPDATA 'library-cloud-sync'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command py).Source }
$pyArgs = @((Join-Path $here 'library_cloud_sync.py'))
if ($Apply) { $pyArgs += '--apply' }
if ($Limit -gt 0) { $pyArgs += @('--limit', $Limit) }
if ($Source) { $pyArgs += @('--source', $Source) }
if ($MaxTokens -gt 0) { $pyArgs += @('--max-tokens', $MaxTokens) }
$out = Join-Path $logDir 'last-run.json'
$p = Start-Process -FilePath $py -ArgumentList $pyArgs -NoNewWindow -PassThru -RedirectStandardOutput $out
try { $p.PriorityClass = 'BelowNormal' } catch {}
$p.WaitForExit()
Get-Content $out
Add-Content (Join-Path $logDir 'runs.log') ("{0} exit={1}" -f (Get-Date -Format s), $p.ExitCode)
exit $p.ExitCode
