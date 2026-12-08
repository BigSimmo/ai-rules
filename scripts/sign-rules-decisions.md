> **RETIRED (Josh, 9 Dec 2026: "I don't want a signature").** The `rules-approval` signed-tag gate is gone: its
> workflow is removed and it is no longer a required status check on `main`. No signed `rules-decision/*` tag is
> needed to merge an ai-rules pull request, and the signing scripts exit without doing anything. The text below is
> kept for history only.

# Signing rules-approval decisions in one sitting

`rules-approval` passes a pull request that changes rule text or a hard-line guard only when Josh's
SSH-signed tag `rules-decision/pr-<N>-<first 12 of head SHA>` points at its exact head. These
scripts do that for every waiting PR at once.

## Run it (Windows, Josh's PC)

```powershell
# 1. See what is waiting. Changes nothing.
powershell -NoProfile -File C:\Users\joshs\ai-rules\scripts\sign-rules-decisions.ps1 -DryRun
# 2. Sign, push and re-trigger. Asks once; 1Password asks you to approve the first signature.
powershell -NoProfile -File C:\Users\joshs\ai-rules\scripts\sign-rules-decisions.ps1
# Only some PRs:
powershell -NoProfile -File C:\Users\joshs\ai-rules\scripts\sign-rules-decisions.ps1 -Pr 205,208
```

Git Bash or WSL: `scripts/sign-rules-decisions.sh --dry-run`, then without `--dry-run`
(`--pr N` repeatable, `--yes` skips the prompt).

What it does per PR: fetches the head, signs the tag with your configured SSH signing key,
verifies the tag locally against `rules-approval-signers` on `origin/main` (a tag that fails is
deleted locally and never pushed, because `rules-decision/*` tags can't be replaced), pushes it
with a plain push, then closes and reopens the PR to start a fresh check (a re-run would reuse the
original event's base, which may predate the current signers file). A verified tag left behind by
a failed push is reused on the next run.

It never reads or prints key material, never merges, never enables auto-merge and never edits
signers, rulesets or branches. Merge each PR yourself afterwards (merge commit).

## One-time setup

1. In 1Password: Settings > Developer > turn on the SSH agent and "Configure Git commit signing"
   for your approval key. This sets `gpg.format=ssh`, `user.signingkey` (the public key) and
   `gpg.ssh.program` (1Password's signer). The private key stays in 1Password.
2. Your approval **public** key must be listed on `main` in `rules-approval-signers`:
   `josh-rules-approval namespaces="git" <your public key line>`. Until then the script refuses to
   sign, because no tag could verify.

### First key: the bootstrap

`rules-approval-signers` is itself a guarded file, and `main` requires `rules-approval` with no
bypass, so the PR adding the first key can't pass the gate. Break it once, yourself:

1. An agent opens a one-line PR adding your public key line (public keys only).
2. GitHub > ai-rules > Settings > Rules > Rulesets > `Protections`: add yourself (Repository admin)
   to the bypass list, set to pull requests only, and save.
3. Merge that one PR with a merge commit (you'll see the bypass option on the merge button).
4. Remove the bypass straight away and save.
5. Run this script with `-DryRun`, then for real.
