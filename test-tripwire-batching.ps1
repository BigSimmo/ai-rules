# Lane B: lane J's alert batching (22 Nov 2026). Temp copies only; no live guard, no alert sent.
# Three claimed changes in one run -> ONE amber line; a second run -> none; -Accept of three files -> ONE control line.
$ErrorActionPreference = 'Stop'
$trip = 'C:\Users\joshs\ai-rules\guard-tripwire.ps1'
$t = Join-Path 'D:\Temp\claude' ('tripwire-batch-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$root = Join-Path $t 'estate\tripwire'; $files = Join-Path $t 'files'; $bk = Join-Path $t 'bk'; $claims = Join-Path $t 'estate\claims'
New-Item -ItemType Directory -Force $root, $files, $bk, $claims | Out-Null
$enc = New-Object Text.UTF8Encoding($false)
$names = 'a.py', 'b.py', 'c.py', 'd.py'
foreach ($n in $names) { [IO.File]::WriteAllText("$files\$n", "print('$n')`n", $enc) }
$guards = @($names | ForEach-Object { [pscustomobject]@{ Path = "$files\$_"; Mode = 'file'; OnChange = 'restore' } })
[IO.File]::WriteAllText("$root\guards.json", ($guards | ConvertTo-Json -Depth 5), $enc)
$fail = 0
function Run([string[]]$extra) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -NoNotification @extra | Out-Null }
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
$o = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -NoNotification -Accept "$files\a.py;$files\nope.py" -ApprovedBy x 2>&1 | Out-String
Check 'unknown path: refused, nothing accepted' ($o -match 'nothing accepted' -and (Count 'Guards accepted') -eq 2)
Run @()
Check 'clean after accept: no new alerts' ((Count 'ALERT AMBER') -eq 1 -and (Count 'ALERT RED') -eq 0)
[IO.Directory]::Delete($t, $true)
if ($fail) { "$fail FAILED"; exit 1 } else { 'ALL PASS' }
