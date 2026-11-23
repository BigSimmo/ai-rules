# sync-cloud-rules.ps1 -Check against temporary snapshots only. Never uses -Send, the inbox or the network.
$ErrorActionPreference = 'Continue'
$script = Join-Path $PSScriptRoot 'sync-cloud-rules.ps1'
$d = Join-Path ([IO.Path]::GetTempPath()) ('scr-' + [guid]::NewGuid().ToString('N').Substring(0, 8)); New-Item -ItemType Directory -Force $d | Out-Null
$core = "$d\core.md"; $snap = "$d\snap.json"; $state = "$d\state.json"
[IO.File]::WriteAllText($core, "# Rules`r`nline`r`n")
$sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes("# Rules`nline`n"))).Replace('-', '').ToLowerInvariant()
$other = 'c' * 64; $job = 'PLAN-RULES-SYNC-T'; $fail = 0
function Snap([string]$extra, [string]$utc = '2026-11-23T17:10:00+00:00', [string]$tx = '{"status":"none","task_id":""}') { [IO.File]::WriteAllText($snap, "{`"time`":{`"utc`":`"$utc`"},`"transaction`":$tx$extra}") }
function Sent([string]$expected = $sha) { [IO.File]::WriteAllText($state, (@{ job = $job; expected_sha256 = $expected; confirmed_sha256 = $expected; confirmed_at = '2026-11-23T22:44:36'; openclaw_delivered = $true } | ConvertTo-Json)) }
function Run { $o = (& powershell -NoProfile -ExecutionPolicy Bypass -File $script -Check -CorePath $core -SnapshotPath $snap -StatePath $state -Now '2026-11-23T17:40:00+00:00' 2>&1 | Out-String).Trim(); @($LASTEXITCODE, $o) }
function Check($n, $ok) { if ($ok) { "PASS $n" } else { $script:fail++; "FAIL $n : $($x -join ' | ')" } }
Sent
$x = Run; Check 'no snapshot is unknown even though we recorded a delivery' ($x[0] -eq 3 -and $x[1] -like 'UNKNOWN*')
Snap ''; $x = Run; Check 'a snapshot without the fingerprint is unknown' ($x[0] -eq 3 -and $x[1] -like 'UNKNOWN*does not report*')
Snap '' -tx "{`"status`":`"reverted`",`"task_id`":`"$job`"}"; $x = Run; Check 'a rolled-back delivery is reported as differing' ($x[0] -eq 1 -and $x[1] -like 'DIFFERS*rolled back*')
Snap '' -tx '{"status":"reverted","task_id":"PLAN-SOMETHING-ELSE"}'; $x = Run; Check 'another job rolled back says nothing about the rules' ($x[0] -eq 3)
Snap ",`"HERMES_SHA256`":`"$other`""; $x = Run; Check 'a different reported fingerprint differs, whatever we sent' ($x[0] -eq 1 -and $x[1] -like 'DIFFERS*cccccccc*')
Snap ",`"rules`":{`"deep`":[{`"HERMES_SHA256`":`"$($sha.ToUpperInvariant())`"}]}"; $x = Run; Check 'a nested matching fingerprint matches, OpenClaw stays unknown, never green' ($x[0] -eq 1 -and $x[1] -like 'PARTIAL*OpenClaw Cloud unknown*')
Snap ",`"HERMES_SHA256`":`"$sha`"" -tx "{`"status`":`"reverted`",`"task_id`":`"$job`"}"; $x = Run; Check 'the reported fingerprint outranks an old rollback mark' ($x[1] -like 'PARTIAL*')
Snap ",`"HERMES_SHA256`":`"$sha`"" -utc '2026-11-23T14:00:00+00:00'; $x = Run; Check 'an old snapshot is unknown' ($x[0] -eq 3 -and $x[1] -like '*h old*')
Snap ",`"HERMES_SHA256`":`"$sha`"" -utc '2026-11-23T19:00:00+00:00'; $x = Run; Check 'a future snapshot is unknown' ($x[0] -eq 3 -and $x[1] -like '*future*')
Snap ",`"HERMES_SHA256`":`"$sha`"" -utc 'soon'; $x = Run; Check 'an unreadable time is unknown' ($x[0] -eq 3)
Snap ",`"a`":{`"HERMES_SHA256`":`"$sha`"},`"b`":{`"HERMES_SHA256`":`"$other`"}"; $x = Run; Check 'two different fingerprints are unknown' ($x[0] -eq 3 -and $x[1] -like '*more than one*')
Snap ',"HERMES_SHA256":"MULTIPLE_BLOCKS"'; $x = Run; Check 'a value that is not a fingerprint is unknown' ($x[0] -eq 3)
Snap ',"HERMES_SHA256":null'; $x = Run; Check 'an empty fingerprint is unknown' ($x[0] -eq 3)
[IO.File]::WriteAllText($snap, '{"time":'); $x = Run; Check 'a damaged snapshot is unknown' ($x[0] -eq 3)
[IO.File]::WriteAllText($state, 'not json'); Snap ''; $x = Run; Check 'a damaged send record does not crash the check' ($x[0] -eq 3)
[IO.Directory]::Delete($d, $true)
if ($fail) { "$fail FAILED"; exit 1 } else { 'ALL PASS' }
