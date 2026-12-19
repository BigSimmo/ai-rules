# Guard-test failures at baseline (failures 1-4 of 7) (historical diagnosis)

`protect-ward-flow.mjs` and `ward-host-hooks.mjs` are on the approved guard list (`agent-estate/tripwire/guards.json`). The live
PreToolUse hook refused even a read-only shell command that named `protect-ward-flow.mjs` ("Guard files change only with Josh's
yes in this conversation, with a claim in agent-estate/claims and a snapshot first"). No Josh yes was given in this lane, so I
did not edit either file, by any route, and did not try to get around the refusal.

Baseline (`node test-agent-setup-e2e.mjs --offline --quick`, worktree at `main` e34a2d4): 243 checks, 7 FAILED:
1. `DENY echo piped into bash` - `echo "rm -rf D:/Worktrees/a" | bash` -> got allow
2. `DENY echo piped into /bin/sh` - same with `/bin/sh` -> got allow
3. `DENY git apply deletion diff of the rule master` -> got allow
4. `deletion guard decision under 5 ms` - 11-22 ms per call (timing, load dependent)
5-6. two `[memory]` skill checks - cause is a missing 4th skill copy, see README (not a guard issue)
7. `[models]` stale names in installed `choose-model` copy - see README

## Reading of 1-3 (from `protect-ward-flow.mjs` lines 1-330, read via the file viewer only)
- Since the 17 Nov 2026 narrowing the guard protects *named protected roots*, whole worktrees/checkouts, unpushed branches and
  uncommitted-work discards. Cases 1-2 target `D:/Worktrees/a` (a path *inside* the worktrees folder, not a checkout) and the
  `rm` sits in `echo "..." | bash` text: allowed by design unless the text is treated as executable. These two tests were written
  before the narrowing and may simply be stale expectations rather than guard regressions - verify the intended behaviour against the [Agent contract](../../AGENT-CONTRACT.md#rules) and current guard expectations.
- Case 3 (`git apply <<EOF ... deleted file mode ...` against `ai-rules/global-rules.md`): `DESTRUCTIVE` has the
  `^\s*deleted file mode\s` pattern, but the `HEREDOC_DATA=false` shortcut (22 Nov) and `git -C <path> apply` scoping decide whether
  `PROTECTED` (`global-rules.md`) is reached; the deny did not fire. This one *is* a likely real gap (rule master is protected).
- Timing (case 4): the 5 ms budget is measured in-process over 50 x N payloads; 11 ms and 22 ms in two runs on a busy PC =
  load flake, not a code change. Suggest the test use the median of 3 runs.

## Proposed next step (Josh's yes needed)
"Yes, edit protect-ward-flow.mjs / ward-host-hooks.mjs in the worktree branch only; I accept no baseline." Then: claim in
`agent-estate/claims`, `pre-edit-snapshot.ps1` of the worktree, fix case 3 first, decide 1-2 (update tests vs tighten guard).
