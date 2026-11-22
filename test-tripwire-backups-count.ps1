# Lane B: lane I's proof for the Backups count fix (22 Nov 2026). Temp copies only; no live guard, no alert.
# A 1,300-file folder under ward-flow-offsite\staging comes and goes: no alert. 50 files deleted elsewhere: exactly one RED.
# A report-only run after a drop sends no alert.
$ErrorActionPreference = 'Stop'
$trip = 'C:\Users\joshs\ai-rules\guard-tripwire.ps1'
$t = Join-Path 'D:\Temp\claude' ('tripwire-bk-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$root = Join-Path $t 'estate\tripwire'; $files = Join-Path $t 'files'; $bk = Join-Path $t 'bk'
New-Item -ItemType Directory -Force $root, $files, "$bk\other", "$bk\ward-flow-offsite" | Out-Null
$enc = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText("$files\hook.py", "print('guard')`n", $enc)
1..200 | ForEach-Object { [IO.File]::WriteAllText("$bk\other\f$_.txt", 'x', $enc) }
[IO.File]::WriteAllText("$root\guards.json", ('[' + ([pscustomobject]@{ Path = "$files\hook.py"; Mode = 'file'; OnChange = 'restore' } | ConvertTo-Json) + ']'), $enc)
$fail = 0
function Run([string[]]$extra) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -NoNotification @extra | Out-Null }
function Reds { @([regex]::Matches([IO.File]::ReadAllText("$root\tripwire.log"), 'ALERT RED[^\n]*Backups')).Count }
function Check([string]$name, [bool]$ok) { if ($ok) { "PASS $name" } else { $script:fail++; "FAIL $name" } }

Run @('-Init', '-ApprovedBy', 'test'); Run @()
New-Item -ItemType Directory -Force "$bk\ward-flow-offsite\staging\run.abc", "$bk\other\x.lock" | Out-Null
1..1300 | ForEach-Object { [IO.File]::WriteAllText("$bk\ward-flow-offsite\staging\run.abc\s$_.txt", 'x', $enc) }
1..40 | ForEach-Object { [IO.File]::WriteAllText("$bk\other\x.lock\l$_.txt", 'x', $enc) }
Run @()
[IO.Directory]::Delete("$bk\ward-flow-offsite\staging\run.abc", $true); [IO.Directory]::Delete("$bk\other\x.lock", $true)
Run @()
Check 'staging and lock folders come and go: no RED' ((Reds) -eq 0)
1..50 | ForEach-Object { [IO.File]::Delete("$bk\other\f$_.txt") }
Run @('-ReportOnly')
Check 'report-only run after a real drop: no alert' ((Reds) -eq 0)
Run @(); Run @()
Check '50 files deleted elsewhere: exactly one RED' ((Reds) -eq 1)
[IO.Directory]::Delete($t, $true)
if ($fail) { "$fail FAILED"; exit 1 } else { 'ALL PASS' }
