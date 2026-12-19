# Offline test for guard-tripwire.ps1. Works only on copies in a temp folder; touches no live guard and sends no alert.
$ErrorActionPreference = 'Stop'
$trip = Join-Path $PSScriptRoot 'guard-tripwire.ps1'
$t = Join-Path ([IO.Path]::GetTempPath()) ('tripwire-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$root = Join-Path $t 'estate\tripwire'; $files = Join-Path $t 'files'; $bk = Join-Path $t 'bk'
New-Item -ItemType Directory -Force $root, $files, $bk | Out-Null
$enc = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText("$files\hook.py", "print('guard')`n", $enc)
[IO.File]::WriteAllText("$files\settings.json", '{"theme":"dark","hooks":{"PreToolUse":[{"matcher":"Bash"}]},"permissions":{"allow":["a"]}}', $enc)
[IO.File]::WriteAllText("$files\config.toml", "approval_policy = `"never`"`nmodel = `"x`"`n", $enc)
[IO.File]::WriteAllText("$files\config.yaml", "model: a`napprovals:`n  mode: smart`ndisplay:`n  x: 1`n", $enc)
[IO.File]::WriteAllText("$files\rules.md", "# Rules`n## Hard lines`n- no secrets`n## Other`ntext`n", $enc)
1..30 | ForEach-Object { [IO.File]::WriteAllText("$bk\f$_.txt", 'x', $enc) }
$guards = @(
  [pscustomobject]@{ Path = "$files\hook.py"; Mode = 'file'; OnChange = 'restore' },
  [pscustomobject]@{ Path = "$files\settings.json"; Mode = 'json'; OnChange = 'restore'; Select = @('permissions', 'hooks') },
  [pscustomobject]@{ Path = "$files\config.toml"; Mode = 'lines'; OnChange = 'alert'; Select = @('^\s*approval_policy\s*='); NoCopy = $true },
  [pscustomobject]@{ Path = "$files\config.yaml"; Mode = 'yaml'; OnChange = 'alert'; Select = @('approvals') },
  [pscustomobject]@{ Path = "$files\rules.md"; Mode = 'md'; OnChange = 'alert'; Select = @('Hard lines') }
)
[IO.File]::WriteAllText("$root\guards.json", ($guards | ConvertTo-Json -Depth 5), $enc)
$fail = 0
function Run([string[]]$extra) {
  $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try {
    $o = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -NoNotification @extra 2>&1
    $code = $LASTEXITCODE
  } finally { $ErrorActionPreference = $prev }
  [pscustomobject]@{ Code = $code; Out = ($o | Out-String) }
}
function Check([string]$name, [bool]$ok) { if ($ok) { "PASS $name" } else { $script:fail++; "FAIL $name" } }

Run @('-Init', '-ApprovedBy', 'test') | Out-Null
$r = Run @(); Check 'clean run exits 0' ($r.Code -eq 0)

# benign change outside the guard part: silent, and carried into the last-good copy
[IO.File]::WriteAllText("$files\settings.json", '{"theme":"light","hooks":{"PreToolUse":[{"matcher":"Bash"}]},"permissions":{"allow":["a"]}}', $enc)
[IO.File]::WriteAllText("$files\config.yaml", "model: b`napprovals:`n  mode: smart`ndisplay:`n  x: 2`n", $enc)
[IO.File]::WriteAllText("$files\rules.md", "# Rules`n## Hard lines`n- no secrets`n## Other`nnew text`n", $enc)
[IO.File]::WriteAllText("$files\config.toml", "approval_policy = `"never`"`nmodel = `"y`"`n", $enc)
$r = Run @(); Check 'benign edits in mixed files stay silent' ($r.Code -eq 0)

# unclaimed guard edits
[IO.File]::WriteAllText("$files\hook.py", "print('no guard')`n", $enc)
[IO.File]::WriteAllText("$files\settings.json", '{"theme":"light","hooks":{},"permissions":{"allow":["a"]}}', $enc)
[IO.File]::WriteAllText("$files\config.toml", "approval_policy = `"on-request`"`nmodel = `"y`"`n", $enc)
[IO.File]::WriteAllText("$files\config.yaml", "model: b`napprovals:`n  mode: off`ndisplay:`n  x: 2`n", $enc)
[IO.File]::WriteAllText("$files\rules.md", "# Rules`n## Hard lines`n- secrets fine`n## Other`nnew text`n", $enc)
$r = Run @(); Check 'unclaimed edits exit 1' ($r.Code -eq 1)
Check 'whole-file guard restored' ([IO.File]::ReadAllText("$files\hook.py") -eq "print('guard')`n")
Check 'json guard restored with the benign change kept' ([IO.File]::ReadAllText("$files\settings.json") -match '"theme":"light".*"matcher":"Bash"')
Check 'alert-only guards left in place' ([IO.File]::ReadAllText("$files\config.yaml") -match 'mode: off' -and [IO.File]::ReadAllText("$files\rules.md") -match 'secrets fine')
Check 'changed copies quarantined, except no-copy files' (@(Get-ChildItem "$root\quarantine").Count -eq 4)
$log = [IO.File]::ReadAllText("$root\tripwire.log")
Check 'five red alerts logged once' (([regex]::Matches($log, 'ALERT RED')).Count -eq 5)
$r = Run @(); Check 'repeat run does not alert again' (([regex]::Matches([IO.File]::ReadAllText("$root\tripwire.log"), 'ALERT RED')).Count -eq 5)

# accepted by an agent with no -ApprovedBy (19 Dec 2026 guard strip: the post-deploy path)
Run @('-Accept', "$files\config.yaml") | Out-Null
$r = Run @(); Check 'accepted change is no longer a problem' ($r.Out -notmatch 'config\.yaml')

# G12: claimed change on restore guard is IGNORED (restored immediately); claims apply ONLY to alert-only guards
[IO.File]::WriteAllText("$files\hook.py", "print('claimed restore edit')`n", $enc)
[IO.File]::WriteAllText((Join-Path $t 'estate\claims\c1.json'), (@{ agent = 'Test agent'; task = 'test'; paths = @("$files\hook.py", "$files\config.yaml"); expires = (Get-Date).AddHours(1).ToString('s') } | ConvertTo-Json), $enc)
[IO.File]::WriteAllText("$files\config.yaml", "model: b`napprovals:`n  mode: manual`ndisplay:`n  x: 2`n", $enc)
$r = Run @()
Check 'G12: claim does NOT exempt restore guard (restored)' ([IO.File]::ReadAllText("$files\hook.py") -eq "print('guard')`n")
Check 'G12: claimed alert-only edit raises amber' ([IO.File]::ReadAllText("$root\tripwire.log") -match 'ALERT AMBER')
Remove-Item -LiteralPath (Join-Path $t 'estate\claims\c1.json') -Force

# G12: Save-AlertQuarantine writes one content-addressed file (no duplicate on repeat scan)
$qBefore = @(Get-ChildItem "$root\quarantine" -Filter 'alert-*').Count
$r = Run @()
$qAfter1 = @(Get-ChildItem "$root\quarantine" -Filter 'alert-*').Count
$r = Run @()
$qAfter2 = @(Get-ChildItem "$root\quarantine" -Filter 'alert-*').Count
Check 'G05/D23: alert quarantine is content-addressed (single copy across repeat runs)' ($qAfter1 -ge $qBefore -and $qAfter2 -eq $qAfter1)

# G12: pause caps at 4h, and -PauseHours 0 lifts. 19 Dec 2026 guard strip: agents may pause without -ApprovedBy.
$pNoBy = Run @('-PauseHours', '1')
Check 'G12: -PauseHours > 0 without -ApprovedBy is allowed (19 Dec 2026)' ($pNoBy.Code -eq 0)
$pNoByLift = Run @('-PauseHours', '0')
[IO.File]::WriteAllText("$files\hook.py", "print('during pause')`n", $enc)
$pOut = Run @('-PauseHours', '10', '-ApprovedBy', 'Josh sitting A2')
$stPause = ConvertFrom-Json ([IO.File]::ReadAllText("$root\state.json"))
$pauseDeltaHrs = ([datetime]$stPause.pausedUntil - (Get-Date)).TotalHours
Check 'G12: -PauseHours 10 capped to <= 4h' ($pOut.Code -eq 0 -and $pauseDeltaHrs -le 4.05 -and $pauseDeltaHrs -gt 3.5)
$r = Run @(); Check 'paused: nothing restored' ([IO.File]::ReadAllText("$files\hook.py") -match 'during pause')
$pLift = Run @('-PauseHours', '0')
Check 'G12: -PauseHours 0 lifts without -ApprovedBy' ($pLift.Code -eq 0)
$r = Run @(); Check 'pause lifted: restored' ([IO.File]::ReadAllText("$files\hook.py") -eq "print('guard')`n")

# G12: Backups walk disabled (params accepted as no-op, BackupsWalk = 'disabled') and SoftChanges surfaced
$r = Run @()
$resObj = ConvertFrom-Json $r.Out
Check 'G12: Backups walk disabled in JSON output' ($resObj.BackupsWalk -eq 'disabled' -and $null -eq $resObj.BackupsFiles)
Check 'SoftChanges surfaced in JSON and tripwire.log even when problems=0' ($resObj.Problems.Count -eq 0 -and $resObj.SoftChanges -ge 2 -and ([IO.File]::ReadAllText("$root\tripwire.log") -match "problems=0 softChanges=$($resObj.SoftChanges)\b"))

# Prune orphaned state.json["alerted"] keys not in guards.json while keeping active guard keys
$stOrphan = ConvertFrom-Json ([IO.File]::ReadAllText("$root\state.json"))
Add-Member -InputObject $stOrphan.alerted -NotePropertyName "$files\deleted-orphan.py" -NotePropertyValue 'red:deadbeef' -Force
Add-Member -InputObject $stOrphan.alerted -NotePropertyName "$files\another-orphan.json" -NotePropertyValue 'amber:cafebabe' -Force
[IO.File]::WriteAllText("$root\state.json", ($stOrphan | ConvertTo-Json -Depth 8), $enc)
$rPruneReport = Run @('-ReportOnly')
$pruneRepObj = ConvertFrom-Json $rPruneReport.Out
$stAfterReport = ConvertFrom-Json ([IO.File]::ReadAllText("$root\state.json"))
Check 'Orphaned alerted keys counted in -ReportOnly without mutating state.json' ($pruneRepObj.PrunedAlerted -eq 2 -and $stAfterReport.alerted.PSObject.Properties.Match("$files\deleted-orphan.py").Count -eq 1)
$rPrune = Run @()
$pruneObj = ConvertFrom-Json $rPrune.Out
$stAfterPrune = ConvertFrom-Json ([IO.File]::ReadAllText("$root\state.json"))
Check 'Orphaned alerted keys pruned from state.json while active keys preserved' ($rPrune.Code -eq 0 -and $pruneObj.PrunedAlerted -eq 2 -and $stAfterPrune.alerted.PSObject.Properties.Match("$files\deleted-orphan.py").Count -eq 0 -and $stAfterPrune.alerted.PSObject.Properties.Match("$files\another-orphan.json").Count -eq 0 -and $stAfterPrune.alerted.PSObject.Properties.Match("$files\rules.md").Count -eq 1)

# G12: Failing notifier does NOT silently mark alerted in state.json
$badNotif = Join-Path $t 'fail-notifier.ps1'
[IO.File]::WriteAllText($badNotif, "exit 1`n", $enc)
[IO.File]::WriteAllText("$files\rules.md", "# Rules`n## Hard lines`n- new distinct unapproved change`n", $enc)
$null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -Notifier $badNotif
$stAfterFail = ConvertFrom-Json ([IO.File]::ReadAllText("$root\state.json"))
$newRulesHash = $null
Check 'G12: failed notifier does not mark new digest as alerted' ($stAfterFail.alerted."$files\rules.md" -notmatch 'new distinct' -and ([IO.File]::ReadAllText("$root\tripwire.log") -match 'alert could not be queued'))

# D7: origin/main approved-copy refresh on pull (pulled change NOT reverted; tamper IS reverted to origin/main)
$gitTmp = Join-Path $t 'git-d7'
$bare = Join-Path $gitTmp 'origin.git'
$work = Join-Path $gitTmp 'repo'
$d7Root = Join-Path $gitTmp 'tripwire'
New-Item -ItemType Directory -Force $bare, $d7Root | Out-Null
& git init -q --bare $bare | Out-Null
& git clone -q $bare $work | Out-Null
[IO.File]::WriteAllText("$work\guard.mjs", "// v1`n", $enc)
& git -C $work -c user.email=t@e.invalid -c user.name=t add guard.mjs | Out-Null
& git -C $work -c user.email=t@e.invalid -c user.name=t commit -q -m v1 | Out-Null
& git -C $work branch -M main | Out-Null
& git -C $work push -q -u origin main | Out-Null
$d7Guards = @([pscustomobject]@{ Path = "$work\guard.mjs"; Mode = 'file'; OnChange = 'restore'; Source = 'git-main' })
[IO.File]::WriteAllText("$d7Root\guards.json", ($d7Guards | ConvertTo-Json -Depth 5), $enc)
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $d7Root -GitRepoRoot $work -NoNotification -Init -ApprovedBy 'test' | Out-Null
# Simulate approved merge pushed to origin/main and pulled locally
[IO.File]::WriteAllText("$work\guard.mjs", "// v2 merged`n", $enc)
& git -C $work -c user.email=t@e.invalid -c user.name=t commit -q -am v2 | Out-Null
& git -C $work push -q origin main | Out-Null
$d7Out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $d7Root -GitRepoRoot $work -NoNotification | Out-String
Check 'D7: pulled origin/main change is NOT reverted (exits 0)' ($LASTEXITCODE -eq 0 -and [IO.File]::ReadAllText("$work\guard.mjs") -eq "// v2 merged`n")
# Simulate local tamper after v2 -> restored to v2 (origin/main), NOT stale v1!
[IO.File]::WriteAllText("$work\guard.mjs", "// tampered`n", $enc)
$null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $d7Root -GitRepoRoot $work -NoNotification
Check 'D7: local tamper restored to origin/main v2 (not stale v1)' ([IO.File]::ReadAllText("$work\guard.mjs") -eq "// v2 merged`n")

# mutex contention: holding the scoped mutex forces concurrent run to exit 0 with Skipped=mutex-held
$shaObj = [Security.Cryptography.SHA256]::Create()
try { $rootHash = [BitConverter]::ToString($shaObj.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.TrimEnd('\').ToLowerInvariant()))).Replace('-', '').Substring(0, 12) } finally { $shaObj.Dispose() }
$mName = "Global\JoshGuardTripwire_$rootHash"
$m = New-Object System.Threading.Mutex($false, $mName)
$held = $m.WaitOne(0)
try {
  $r = Run @('-ReportOnly')
  Check 'mutex held: concurrent run skips cleanly with exit 0' ($r.Code -eq 0 -and $r.Out -match 'mutex-held')
} finally {
  if ($held) { $m.ReleaseMutex() }
  $m.Dispose()
}

Remove-Item -LiteralPath $t -Recurse -Force -ErrorAction SilentlyContinue
if ($fail) { "$fail check(s) failed"; exit 1 }
'all tripwire checks passed'; exit 0
