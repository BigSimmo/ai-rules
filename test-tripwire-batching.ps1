# Lane B: lane J's alert batching (22 Nov 2026). Temp copies only; no live guard, no alert sent.
# Three claimed changes in one run -> ONE amber line; a second run -> none; -Accept of three files -> ONE control line.
$ErrorActionPreference = 'Stop'
$trip = Join-Path $PSScriptRoot 'guard-tripwire.ps1'
$t = Join-Path ([IO.Path]::GetTempPath()) ('tripwire-batch-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$root = Join-Path $t 'estate\tripwire'; $files = Join-Path $t 'files'; $bk = Join-Path $t 'bk'; $claims = Join-Path $t 'estate\claims'
New-Item -ItemType Directory -Force $root, $files, $bk, $claims | Out-Null
$enc = New-Object Text.UTF8Encoding($false)
$names = 'a.py', 'b.py', 'c.py', 'd.py'
foreach ($n in $names) { [IO.File]::WriteAllText("$files\$n", "print('$n')`n", $enc) }
# G12: self-declared claims apply to alert-only entries (a,b,c); d.py tests restore-guard behavior.
$guards = @(
  [pscustomobject]@{ Path = "$files\a.py"; Mode = 'file'; OnChange = 'alert' },
  [pscustomobject]@{ Path = "$files\b.py"; Mode = 'file'; OnChange = 'alert' },
  [pscustomobject]@{ Path = "$files\c.py"; Mode = 'file'; OnChange = 'alert' },
  [pscustomobject]@{ Path = "$files\d.py"; Mode = 'file'; OnChange = 'restore' }
)
[IO.File]::WriteAllText("$root\guards.json", ($guards | ConvertTo-Json -Depth 5), $enc)
$fail = 0
function Run([string[]]$extra) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -NoNotification @extra | Out-Null }
function RunCapture([string[]]$extra) {
  $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -NoNotification @extra 2>&1 | Out-String) }
  finally { $ErrorActionPreference = $prev }
}
function Count([string]$re) { @([regex]::Matches([IO.File]::ReadAllText("$root\tripwire.log"), $re)).Count }
function Check([string]$name, [bool]$ok) { if ($ok) { "PASS $name" } else { $script:fail++; "FAIL $name" } }
Run @('-Init', '-ApprovedBy', 'test')
$claim = [ordered]@{ agent = 'test agent'; task = 'batch test'; paths = @("$files\a.py", "$files\b.py", "$files\c.py"); expires = (Get-Date).AddHours(2).ToString('s') }
[IO.File]::WriteAllText("$claims\t.json", ($claim | ConvertTo-Json), $enc)
foreach ($n in 'a.py', 'b.py', 'c.py') { [IO.File]::WriteAllText("$files\$n", "print('changed')`n", $enc) }
Run @()
Check 'three claimed changes: one amber line' ((Count 'ALERT AMBER') -eq 1)
Check 'the line names the count' ((Count 'ALERT AMBER: Guard files changed under a claim: 3 \(a.py, b.py, c.py\)') -eq 1)
Run @()
Check 'second run: no repeat' ((Count 'ALERT AMBER') -eq 1)
Run @('-Accept', "$files\a.py;$files\b.py;$files\c.py", '-ApprovedBy', 'test batch')
Check 'accept of three files: one control line' ((Count 'ALERT CONTROL Guards accepted: 3 \(a.py, b.py, c.py\)') -eq 1)
$o = RunCapture @('-Accept', "$files\a.py;$files\nope.py", '-ApprovedBy', 'x')
Check 'unknown path: refused, nothing accepted' ($o -match 'nothing accepted' -and (Count 'Guards accepted') -eq 2)
Run @()
Check 'clean after accept: no new alerts' ((Count 'ALERT AMBER') -eq 1 -and (Count 'ALERT RED') -eq 0)
# Lane Q review of f71b393, cases 1-3.
Remove-Item -LiteralPath "$claims\t.json" -Force
[IO.File]::WriteAllText("$files\d.py", "print('tampered')`n", $enc)
$o = RunCapture @('-Accept', "$files\d.py;$files\nope.py", '-ApprovedBy', 'x')
Run @()
Check 'case 1: refused mixed accept does not bless the tampered file (restored)' ([IO.File]::ReadAllText("$files\d.py") -eq "print('d.py')`n")
[IO.File]::WriteAllText("$files\d.py", "print('tampered again')`n", $enc)
$o = RunCapture @('-Accept', ' ; ', '-ApprovedBy', 'x')
Check 'case 2: blank -Accept is refused' ($o -match 'nothing accepted')
Run @()
Check 'case 2: and the tampered file is still restored' ([IO.File]::ReadAllText("$files\d.py") -eq "print('d.py')`n")
# Codex review of PR 100: a listed guard whose file is missing refuses the whole batch.
[IO.File]::WriteAllText("$files\d.py", "print('tampered 3')`n", $enc)
Move-Item -LiteralPath "$files\c.py" -Destination "$files\c.py.away"
$o = RunCapture @('-Accept', "$files\d.py;$files\c.py", '-ApprovedBy', 'x')
Move-Item -LiteralPath "$files\c.py.away" -Destination "$files\c.py"
Check 'missing listed file: whole batch refused' ($o -match 'file missing \(nothing accepted\)')
Run @()
Check 'missing listed file: tampered d.py not blessed (restored)' ([IO.File]::ReadAllText("$files\d.py") -eq "print('d.py')`n")
$amberBefore = Count 'ALERT AMBER'
Run @('-PauseHours', '1', '-ApprovedBy', 'test pause')
[IO.File]::WriteAllText("$claims\t2.json", ([ordered]@{ agent = 'pause agent'; task = 'pause test'; paths = @("$files\a.py"); expires = (Get-Date).AddHours(2).ToString('s') } | ConvertTo-Json), $enc)
[IO.File]::WriteAllText("$files\a.py", "print('changed in pause')`n", $enc)
Run @()
Check 'case 3: amber raised during a pause is sent' ((Count 'ALERT AMBER') -eq $amberBefore + 1)
Run @('-PauseHours', '0'); Run @()
Check 'case 3: and not repeated after the pause' ((Count 'ALERT AMBER') -eq $amberBefore + 1)
[IO.Directory]::Delete($t, $true)
if ($fail) { "$fail FAILED"; exit 1 } else { 'ALL PASS' }
