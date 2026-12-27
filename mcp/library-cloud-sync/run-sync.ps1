# Runs the cloud library sync at low CPU priority, one run at a time, and keeps a short local log (counts only).
# Default is a dry run. Add -Apply to upload. -Limit N for a first small test.
# Run:  powershell -NoProfile -ExecutionPolicy Bypass -File run-sync.ps1 [-Apply] [-ReleaseWriteHold] [-Proven path\to\proven.json] [-Limit 20] [-Source library] [-Config path\to\sources.json] [-Workers 4]
param([switch]$Apply, [switch]$ReleaseWriteHold, [string]$Proven = '', [int]$Limit = 0, [string]$Source = '', [int]$MaxTokens = 0, [string]$Config = '', [int]$Workers = 0)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$logDir = Join-Path $env:LOCALAPPDATA 'library-cloud-sync'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

# 21 Dec 2026 write-mode hold: refuse -Apply unless -ReleaseWriteHold is explicitly passed.
if ($Apply -and -not $ReleaseWriteHold) {
  $holdMsg = 'Write-mode hold (21 Dec 2026) is active; pass -ReleaseWriteHold (and -Proven for clinical_library) to apply.'
  Write-Error $holdMsg -ErrorAction Continue
  try {
    Set-Content -LiteralPath (Join-Path $logDir 'last-failure.txt') -Value ("{0} exit=3 reason=write_mode_hold" -f (Get-Date -Format s))
    Add-Content (Join-Path $logDir 'runs.log') ("{0} exit=3" -f (Get-Date -Format s))
  } catch {}
  exit 3
}

# Pick a Python that can read PDFs (PyMuPDF or pypdf): newer Pythons on this PC may lack them. Never the Store stub.
$choices = @()
$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { foreach ($v in @('-3.12', '-3.13', '-3.11', '-3')) { $choices += ,@($py.Source, @($v)) } }
Get-Command python -All -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*WindowsApps*' } |
  ForEach-Object { $choices += ,@($_.Source, @()) }
if (-not $choices) { throw 'Python not found (only the Microsoft Store stub)' }
$exe = $null; $pre = @()
$probe = "import importlib.util as u,sys; sys.exit(0 if (u.find_spec('fitz') or u.find_spec('pypdf')) else 1)"
$fallback = $null
# A missing version makes py write to stderr; under 'Stop' PowerShell 5.1 would turn that into a fatal error.
$ErrorActionPreference = 'Continue'
foreach ($c in $choices) {
  & $c[0] @($c[1]) -c $probe 2>$null
  if ($LASTEXITCODE -eq 0) { $exe = $c[0]; $pre = $c[1]; break }
  if (-not $fallback) { & $c[0] @($c[1]) -c 'pass' 2>$null; if ($LASTEXITCODE -eq 0) { $fallback = $c } }
}
if (-not $exe) {
  if (-not $fallback) { throw 'No working Python found' }
  Write-Warning 'No Python with a PDF reader found; PDFs will be skipped (pip install pymupdf)'
  $exe = $fallback[0]; $pre = $fallback[1]
}
$ErrorActionPreference = 'Stop'
$q = { param($s) '"' + ($s -replace '"', '\"') + '"' }
$argList = $pre + @(& $q (Join-Path $here 'library_cloud_sync.py'))
if ($Apply) { $argList += '--apply' }
if ($ReleaseWriteHold) { $argList += '--release-write-hold' }
if ($Proven) { $argList += @('--proven', (& $q $Proven)) }
if ($Limit -lt 0 -or $MaxTokens -lt 0) { throw '-Limit and -MaxTokens must be zero or greater' }
if ($Limit -gt 0) { $argList += @('--limit', $Limit) }
if ($Source) { $argList += @('--source', $Source) }
if ($Config) { $argList += @('--config', (& $q $Config)) }
if ($Workers -lt 0 -or $Workers -gt 8) { throw '-Workers must be 1 to 8 (0 = default 4)' }
if ($Workers -gt 0) { $argList += @('--workers', $Workers) }
if ($MaxTokens -gt 0) { $argList += @('--max-tokens', $MaxTokens) }
# Each run writes its own file; last-run.json is replaced only once that run has finished.
$out = Join-Path $logDir ("run-{0}-{1}.json" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $PID)
$p = Start-Process -FilePath $exe -ArgumentList ($argList -join ' ') -NoNewWindow -PassThru -RedirectStandardOutput $out
# Read the handle now: without it .NET can lose the exit code and ExitCode comes back empty,
# which made a failed run (e.g. "catalogue not found", exit 3) look like success to Task Scheduler.
try { $null = $p.Handle } catch {}
try { $p.PriorityClass = 'BelowNormal' } catch {}
$p.WaitForExit()
$code = $p.ExitCode
# An unknown exit code is a failure, never a success.
if ($null -eq $code) { $code = 99 }
# Logging must never hide the real exit code.
try {
  if (Test-Path -LiteralPath $out) { Get-Content $out }
  if ($code -eq 0) {
    Copy-Item -LiteralPath $out -Destination (Join-Path $logDir 'last-run.json') -Force
  } else {
    # Keep last-run.json as the last good run; flag the failure where checks can see it.
    Set-Content -LiteralPath (Join-Path $logDir 'last-failure.txt') -Value ("{0} exit={1} run={2}" -f (Get-Date -Format s), $code, (Split-Path -Leaf $out))
  }
  Get-ChildItem -LiteralPath $logDir -Filter 'run-*.json' | Sort-Object LastWriteTime -Descending | Select-Object -Skip 10 | Remove-Item -Force -ErrorAction SilentlyContinue
  Add-Content (Join-Path $logDir 'runs.log') ("{0} exit={1}" -f (Get-Date -Format s), $code)
} catch {}
exit $code
