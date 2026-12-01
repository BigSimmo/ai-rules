# sync-cloud-rules.ps1 -Check against temporary snapshots only. Never sends: the only runs without -Check are ones that must be refused
# before anything else happens (exit 4), or the plain preview, which sends nothing.
$ErrorActionPreference = 'Continue'
$script = Join-Path $PSScriptRoot 'sync-cloud-rules.ps1'
$d = Join-Path ([IO.Path]::GetTempPath()) ('scr-' + [guid]::NewGuid().ToString('N').Substring(0, 8)); New-Item -ItemType Directory -Force $d | Out-Null
$core = "$d\core.md"; $snap = "$d\snap.json"; $state = "$d\state.json"
[IO.File]::WriteAllText($core, "# Rules`r`nline`r`n")
$sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes("# Rules`nline`n"))).Replace('-', '').ToLowerInvariant()
$other = 'c' * 64; $job = 'PLAN-RULES-SYNC-T'; $fail = 0; $good = ",`"HERMES_SHA256`":`"$sha`""
function Snap([string]$extra, [string]$utc = '"2026-11-23T17:10:00.5+00:00"', [string]$tx = '{"status":"confirmed","task_id":"PLAN-X"}') { [IO.File]::WriteAllText($snap, "{`"time`":{`"utc`":$utc},`"transaction`":$tx$extra}") }
function Raw([string[]]$a) { $o = (& powershell -NoProfile -ExecutionPolicy Bypass -File $script @a 2>&1 | Out-String).Trim(); @($LASTEXITCODE, $o) }
function Run([string]$now = '2026-11-23T17:40:00+00:00') { Raw @('-Check', '-TestCore', $core, '-TestSnapshot', $snap, '-TestState', $state, '-TestNow', $now) }
function Check($n, $ok) { if ($ok) { "PASS $n" } else { $script:fail++; "FAIL $n : $($x -join ' | ')" } }
[IO.File]::WriteAllText($state, (@{ job = $job; expected_sha256 = $sha; confirmed_sha256 = $sha; openclaw_delivered = $true } | ConvertTo-Json))
$x = Run; Check 'no snapshot is unknown even though we recorded a delivery' ($x[0] -eq 3)
Snap ''; $x = Run; Check 'a snapshot without the fingerprint is unknown' ($x[0] -eq 3 -and $x[1] -like 'UNKNOWN*does not report*')
Snap '' -tx "{`"status`":`"reverted`",`"task_id`":`"$job`"}"; $x = Run; Check 'a rollback alone is unknown, and is mentioned' ($x[0] -eq 3 -and $x[1] -like "*rolled back $job*")
Snap '' -tx '{"status":"reverted","task_id":"PLAN-ELSE"}'; $x = Run; Check 'another job rolled back is not mentioned' ($x[0] -eq 3 -and $x[1] -notlike '*rolled back*')
Snap ",`"HERMES_SHA256`":`"$other`""; $x = Run; Check 'a different reported fingerprint differs, whatever we sent' ($x[0] -eq 1 -and $x[1] -like 'DIFFERS*cccccccc*')
Snap $good; $x = Run; Check 'a match proves Hermes Cloud only, never green' ($x[0] -eq 1 -and $x[1] -like 'PARTIAL*OpenClaw Cloud unknown*')
Snap ",`"HERMES_SHA256`":`"$($sha.ToUpperInvariant())`""; $x = Run; Check 'upper-case digits match' ($x[1] -like 'PARTIAL*')
Snap ",`"last_request`":{`"expected`":{`"HERMES_SHA256`":`"$sha`"}}"; $x = Run; Check 'a nested value proves nothing' ($x[0] -eq 3)
Snap ",`"hermes_sha256`":`"$sha`""; $x = Run; Check 'another spelling of the key proves nothing' ($x[0] -eq 3)
Snap "$good,`"MULTIPLE_BLOCKS`":true"; $x = Run; Check 'more than one rules block is unknown' ($x[0] -eq 3 -and $x[1] -like '*more than one*')
Snap ",`"HERMES_SHA256`":[`"$sha`"]"; $x = Run; Check 'a list is not a fingerprint' ($x[0] -eq 3)
Snap ",`"HERMES_SHA256`":`"$sha\n`""; $x = Run; Check 'a trailing line break is not a fingerprint' ($x[0] -eq 3)
Snap ',"HERMES_SHA256":null'; $x = Run; Check 'an empty fingerprint is unknown' ($x[0] -eq 3)
Snap $good -utc '"17:10"'; $x = Run; Check 'a time without a date is unknown' ($x[0] -eq 3)
Snap $good -utc '["2026-11-23T17:10:00+00:00"]'; $x = Run; Check 'a list is not a time' ($x[0] -eq 3)
Snap $good -utc '"2026-11-23T16:39:00+00:00"'; $x = Run; Check '61 minutes old is unknown' ($x[0] -eq 3 -and $x[1] -like '*min old*')
Snap $good -utc '"2026-11-23T16:41:00+00:00"'; $x = Run; Check '59 minutes old is read' ($x[1] -like 'PARTIAL*')
Snap $good -utc '"2026-11-24T00:41:00+08:00"'; $x = Run; Check 'another time zone is read correctly' ($x[1] -like 'PARTIAL*')
Snap $good -utc '"2026-11-23T17:50:00+00:00"'; $x = Run; Check 'a future snapshot is unknown' ($x[0] -eq 3 -and $x[1] -like '*future*')
[IO.File]::WriteAllText($snap, '{"time":'); $x = Run; Check 'a damaged snapshot is unknown' ($x[0] -eq 3)
[IO.File]::WriteAllText($snap, '[]'); $x = Run; Check 'a list snapshot is unknown' ($x[0] -eq 3)
Snap $good; $fs = [IO.File]::Open($snap, 'Open', 'ReadWrite', 'None'); $x = Run; $fs.Dispose(); Check 'a locked snapshot is unknown' ($x[0] -eq 3)
[IO.File]::WriteAllText($state, 'not json'); Snap ''; $x = Run; Check 'a damaged send record does not crash the check' ($x[0] -eq 3)
$oc = "$d\oc.json"
Snap $good
[IO.File]::WriteAllText($oc, "{`"ok`":true,`"sha256`":`"$sha`",`"multiple_blocks`":false}")
$x = Raw @('-Check', '-TestCore', $core, '-TestSnapshot', $snap, '-TestState', $state, '-TestNow', '2026-11-23T17:40:00+00:00', '-TestOpenClawJson', $oc)
Check 'matching Hermes and OpenClaw SHA-256 returns MATCH and exit 0' ($x[0] -eq 0 -and $x[1] -like 'MATCH*both report the current rules*')
[IO.File]::WriteAllText($oc, "{`"ok`":true,`"sha256`":`"$other`",`"multiple_blocks`":false}")
$x = Raw @('-Check', '-TestCore', $core, '-TestSnapshot', $snap, '-TestState', $state, '-TestNow', '2026-11-23T17:40:00+00:00', '-TestOpenClawJson', $oc)
Check 'differing OpenClaw SHA-256 returns DIFFERS and exit 1' ($x[0] -eq 1 -and $x[1] -like 'DIFFERS*OpenClaw Cloud reports cccccccc*')
[IO.File]::WriteAllText($oc, '{"ok":false,"sha256":null,"multiple_blocks":false}')
$x = Raw @('-Check', '-TestCore', $core, '-TestSnapshot', $snap, '-TestState', $state, '-TestNow', '2026-11-23T17:40:00+00:00', '-TestOpenClawJson', $oc)
Check 'unusable OpenClaw probe returns PARTIAL and exit 1' ($x[0] -eq 1 -and $x[1] -like 'PARTIAL*OpenClaw Cloud unknown*')
[IO.File]::Delete($core); Snap $good; $x = Run; Check 'a missing core.md never matches' ($x[0] -ne 0 -and $x[1] -notlike 'PARTIAL*')
$x = Raw @('-TestCore', "$d\x.md"); Check 'test options are refused without -Check' ($x[0] -eq 4)
$x = Raw @('-TestState', "$d\x.json", '-TimeoutMin', '1'); Check 'the send record cannot be moved' ($x[0] -eq 4)
$x = Raw @('-Check', '-Send'); Check 'check and send together are refused' ($x[0] -eq 4)
$x = Raw @('-Check', '30', 'x.md'); Check 'loose words are refused, not taken as a file' ($x[1] -match 'positional parameter')
[IO.Directory]::Delete($d, $true)
if ($fail) { "$fail FAILED"; exit 1 } else { 'ALL PASS' }
