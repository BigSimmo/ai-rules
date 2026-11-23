# Weekly batch review of captured rules proposals (Josh, lane B chat, 23 Nov 2026: "Capture and promote").
# rules-watch.py saves an agent's edit to a shared rules block as proposals\<stamp>-<target>.md. Once a week this:
#   1. puts every waiting proposal on a fresh branch from origin/main and opens ONE pull request for review
#      (a reviewer promotes good ones into global-rules.md in that PR, or closes it as not adopted);
#   2. moves the submitted proposals to proposals\submitted\<date>\ (ignored by git);
#   3. sends Josh one digest line through the alert route.
#   powershell -NoProfile -ExecutionPolicy Bypass -File rules-proposals-weekly.ps1 [-DryRun]
param([switch]$DryRun)
$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
$notify = 'C:\Users\joshs\AppData\Local\hermes\pc-control\notify-josh.ps1'
$day = Get-Date -Format 'yyyy-MM-dd'
$props = @(Get-ChildItem -LiteralPath (Join-Path $root 'proposals') -Filter '*.md' -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'README.md' })
function Send-Digest([string]$text) { if ($DryRun) { "DRY RUN digest: $text" } else { & powershell -NoProfile -File $notify "OK: $text" | Out-Null; $text } }
if (-not $props) { Send-Digest "Weekly rules review: no agent edited the shared rules this week."; exit 0 }
$agents = ($props | ForEach-Object { ($_.BaseName -replace '^\d{8}-\d{6}-', '') } | Sort-Object -Unique) -join ', '
if ($DryRun) { "DRY RUN: $($props.Count) proposal(s) from $agents would go to one PR"; exit 0 }
$wt = "D:\Worktrees\ai-rules-proposals-$day"
$branch = "rules-proposals/$day"
git -C $root fetch -q origin
git -C $root worktree add -q -b $branch $wt origin/main
if ($LASTEXITCODE -ne 0) { Send-Digest "Weekly rules review FAILED: could not make a worktree; $($props.Count) proposal(s) still waiting in ai-rules\proposals."; exit 1 }
New-Item -ItemType Directory -Force (Join-Path $wt "proposals\$day") | Out-Null
foreach ($p in $props) { Copy-Item -LiteralPath $p.FullName -Destination (Join-Path $wt "proposals\$day\$($p.Name)") }
git -C $wt add -f "proposals/$day"
git -C $wt -c user.name='rules weekly review' -c user.email='noreply@anthropic.com' commit -q -m "Rules proposals for review, week to $day ($($props.Count) from $agents)"
git -C $wt push -q -u origin $branch
$body = "Agent edits to the shared rules captured by rules-watch.py this week ($($props.Count), from $agents). Each file has the diff against its source. Promote good ones by editing global-rules.md in this PR and running the sync; close the PR if none should be adopted. Needs a second-agent review before merge.`n`n🤖 Generated with [Claude Code](https://claude.com/claude-code)"
Push-Location $wt; $url = gh pr create --title "Rules proposals for review, week to $day" --body $body 2>$null; Pop-Location
if (-not $url) { Send-Digest "Weekly rules review FAILED: could not open the pull request; branch $branch is pushed."; exit 1 }
$done = Join-Path $root "proposals\submitted\$day"; New-Item -ItemType Directory -Force $done | Out-Null
foreach ($p in $props) { Move-Item -LiteralPath $p.FullName -Destination $done }
git -C $root worktree remove $wt 2>$null | Out-Null
Send-Digest "Weekly rules review: $($props.Count) agent edit(s) to the shared rules ($agents) are in one PR for review: $url"
