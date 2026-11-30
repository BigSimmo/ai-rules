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
function Run([string[]]$extra) { $o = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $trip -Root $root -BackupsRoot $bk -NoNotification @extra; [pscustomobject]@{ Code = $LASTEXITCODE; Out = ($o | Out-String) } }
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

# accepted by Josh
Run @('-Accept', "$files\config.yaml", '-ApprovedBy', 'test Josh') | Out-Null
$r = Run @(); Check 'accepted change is no longer a problem' ($r.Out -notmatch 'config\.yaml')

# claimed change: amber, not restored
[IO.File]::WriteAllText("$files\hook.py", "print('claimed edit')`n", $enc)
[IO.File]::WriteAllText((Join-Path $t 'estate\claims\c1.json'), (@{ agent = 'Test agent'; task = 'test'; paths = @("$files\hook.py"); expires = (Get-Date).AddHours(1).ToString('s') } | ConvertTo-Json), $enc)
$r = Run @(); Check 'claimed edit is not restored' ([IO.File]::ReadAllText("$files\hook.py") -match 'claimed edit')
Check 'claimed edit raises amber' ([IO.File]::ReadAllText("$root\tripwire.log") -match 'ALERT AMBER')
[IO.File]::WriteAllText((Join-Path $t 'estate\claims\c1.json'), (@{ agent = 'Test agent'; task = 'test'; paths = @("$files\hook.py"); expires = (Get-Date).AddHours(-1).ToString('s') } | ConvertTo-Json), $enc)
$r = Run @(); Check 'expired claim: edit restored' ([IO.File]::ReadAllText("$files\hook.py") -eq "print('guard')`n")

# pause holds restores and lifts
[IO.File]::WriteAllText("$files\hook.py", "print('during pause')`n", $enc)
Run @('-PauseHours', '1') | Out-Null
$r = Run @(); Check 'paused: nothing restored' ([IO.File]::ReadAllText("$files\hook.py") -match 'during pause')
Run @('-PauseHours', '0') | Out-Null
$r = Run @(); Check 'pause lifted: restored' ([IO.File]::ReadAllText("$files\hook.py") -eq "print('guard')`n")

# backups count drop
1..25 | ForEach-Object { [IO.File]::Delete("$bk\f$_.txt") }
$r = Run @(); Check 'backups drop alerted' ($r.Out -match 'Backups file count fell from 30 to 5')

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

[IO.Directory]::Delete($t, $true)
if ($fail) { "$fail check(s) failed"; exit 1 }
'all tripwire checks passed'; exit 0
