# Offline test (Windows PowerShell 5.1) for the two daily-check additions: the documentation link check and the
# third-party skills (APM) check. Touches no live file and sends nothing (-CheckOnly -NoNotification).
#   powershell -NoProfile -ExecutionPolicy Bypass -File test-daily-check-additions.ps1
$ErrorActionPreference = 'Stop'
$check = Join-Path $PSScriptRoot 'daily-rules-check.ps1'
$t = Join-Path ([IO.Path]::GetTempPath()) ('daily-add-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Force $t | Out-Null
$fail = 0
function Check([string]$name, [bool]$ok) { if ($ok) { "PASS $name" } else { $script:fail++; "FAIL $name" } }
function Run-Check([string]$apmScript) {
  $env:RULES_CHECK_APM_SCRIPT = $apmScript
  try { (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $check -CheckOnly -NoNotification 2>&1 | Out-String) } finally { Remove-Item Env:RULES_CHECK_APM_SCRIPT -ErrorAction SilentlyContinue }
}
[IO.File]::WriteAllText("$t\apm-ok.ps1", "'ok       third-party skills match their pins'; exit 0")
[IO.File]::WriteAllText("$t\apm-bad.ps1", "'PROBLEM  frozen install refused: files differ from apm.lock.yaml'; exit 1")
$ok = Run-Check "$t\apm-ok.ps1"
Check 'clean skills check adds no problem' ($ok -notmatch 'third-party skills')
$bad = Run-Check "$t\apm-bad.ps1"
Check 'changed skill is reported' ($bad -match 'third-party skills: PROBLEM  frozen install refused')
$missing = Run-Check "$t\does-not-exist.ps1"
Check 'missing skills check is reported' ($missing -match 'third-party skills check missing')
Check 'link checker ran without crashing' ($ok -notmatch 'documentation link checker could not run')
# Control-routes watch: quiet when closed routes stay closed; names the route when one reopens.
[IO.File]::WriteAllText("$t\ctl-ok.ps1", "param([switch]`$Watch); exit 0")
[IO.File]::WriteAllText("$t\ctl-bad.ps1", "param([switch]`$Watch); 'REOPENED A1 Antigravity skip-permissions flag'; exit 1")
$env:RULES_CHECK_CONTROL_SCRIPT = "$t\ctl-ok.ps1"; $c1 = Run-Check "$t\apm-ok.ps1"
$env:RULES_CHECK_CONTROL_SCRIPT = "$t\ctl-bad.ps1"; $c2 = Run-Check "$t\apm-ok.ps1"
Remove-Item Env:RULES_CHECK_CONTROL_SCRIPT
Check 'closed control routes add no problem' ($c1 -notmatch 'control routes')
Check 'a reopened control route is reported' ($c2 -match 'control routes: REOPENED A1')
[IO.Directory]::Delete($t, $true)
if ($fail) { "$fail check(s) failed"; exit 1 } else { 'all daily-check addition tests passed'; exit 0 }
