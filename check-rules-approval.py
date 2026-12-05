"""CI gate for plan Amendment 12 (Josh, 23 Nov 2026): rule text and hard-line guards change only with Josh's yes.

Approval route (5 Dec 2026, red-team finding C2). Agents push, write PR text and post reviews as BigSimmo, so
neither a "Josh approved: ..." line in the PR body nor a BigSimmo review can tell Josh from an agent; neither
counts any more. (A protected environment with a required reviewer was the first choice, but GitHub refuses that
rule on this private repo's plan, and the reviewer would still be the shared BigSimmo account.)

What counts now: an annotated tag `rules-decision/pr-<PR number>-<first 12 of head SHA>` that points at the exact
head commit and carries an SSH signature from a key listed in `rules-approval-signers` (principal
`josh-rules-approval`, namespace `git`) on the base branch. The private key stays with Josh (1Password SSH agent, so
each signature needs his own unlock); agents never hold it. The `Shared rules signed decisions` ruleset already
stops anyone updating or deleting `rules-decision/*` tags. Every new head commit needs a new tag. After tagging,
re-run the failed `rules-approval` check (re-running is harmless: it only re-verifies).

Josh, on his PC:  git tag -s -m "approve PR <N>" rules-decision/pr-<N>-<sha12> <full head sha>
                  git push origin rules-decision/pr-<N>-<sha12>
(with gpg.format=ssh and user.signingkey set to his approval key's public key).

Modes:
  (CI, default)  diff BASE_SHA...HEAD_SHA; if rule text or a guard changed, require the signed tag for PR_NUMBER.
  --files a b    (local) list which of the given paths would need Josh's approval.
"""
import argparse, fnmatch, os, subprocess, sys, unicodedata

RULE_TEXT = ['global-rules.md', 'core.md', 'working-rules.md', 'curated-supermemory-saving.md', 'codex-subagent-rule.md',
             'hermes-profile.md', 'chat-preferences.md',
             'claude-core-import.md', 'cursor-user-rules.txt', 'public/shared-working-rules.md',
             'public/shared-context-and-memory.md', 'skills/*/SKILL.md', 'skills/*/*/SKILL.md',
             # what decides which text reaches which agent is rule meaning too
             'sync-contract.json', 'skills-contract.json']
HARD_LINE_GUARDS = ['protect-ward-flow.mjs', 'mail-guard.mjs', 'gateway-guard.mjs', 'memory-guard.mjs',
                    'browser-secret-guard.mjs', 'agentvault-mcp.mjs', 'sensitive-patterns.json', 'precompact-capsule.mjs',
                    'supermemory_hook.py', 'supermemory.json', 'guard-gmail-send.py',
                    'run-ward-shell-hook.mjs', 'ward-host-hooks.mjs', 'shared-guard-adapter.mjs',
                    'hermes-mail-guard-adapter.mjs', 'guard-tripwire.ps1', 'check-rules-approval.py',
                    'audit-permissions.py', 'rule_ledger.py', 'rules-rollout.py', 'release-rules.ps1',
                    'sync_delivery.py', 'daily-rules-check.ps1', 'pre-commit', 'pre-push',
                    'rules-approval.yml', 'rules-approval-review-notify.yml', 'sync.sh',
                    'rules-approval-signers']
# Host-local configs also tracked in tripwire guards.json: .grok/hooks/supermemory.json, .grok/hooks/supermemory_hook.py, .gemini/settings.json, .codex/browser/config.toml
# Guard files are matched by file name wherever they sit, so a copy moved into a folder is still caught.
HARD_LINE_GUARD_PATHS = frozenset({'.gemini/settings.json', '.codex/browser/config.toml'})


def matches(path, patterns):
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def is_guard(path):
    return path in HARD_LINE_GUARD_PATHS or path.rsplit('/', 1)[-1] in HARD_LINE_GUARDS


def diff_files_between(base, head):
    # --no-renames: a renamed guard or rules file shows both its old and its new path.
    # -z and quotePath off: paths come back raw and NUL-separated, so odd characters cannot disguise a name.
    out = subprocess.run(['git', '-c', 'core.quotePath=false', 'diff', '-z', '--no-renames', '--name-only', f'{base}...{head}'],
                         capture_output=True, check=True)
    return [unicodedata.normalize('NFC', p.decode('utf-8', 'replace')) for p in out.stdout.split(b'\0') if p]


def changes_needing_approval(files):
    """Return (rule_text_files, guard_files) from a list of changed paths."""
    rules = [f for f in files if matches(f, RULE_TEXT)]
    guards = [f for f in files if is_guard(f)]
    return rules, guards


SIGNERS_FILE = 'rules-approval-signers'
SIGNER_PRINCIPAL = 'josh-rules-approval'
TAG_PREFIX = 'rules-decision/'


def approval_tag_name(pr_number, head_sha):
    return f'{TAG_PREFIX}pr-{pr_number}-{head_sha[:12]}'


def _git(args, **kw):
    return subprocess.run(['git', *args], capture_output=True, text=True, **kw)


def signed_approval(pr_number, head_sha, signers_path=SIGNERS_FILE, git=_git):
    """Return (ok, reason). ok only when the annotated, SSH-signed approval tag for this PR points at head_sha and
    its signature verifies against a non-empty signers file. Every failure refuses (fail closed)."""
    if not (str(pr_number).isdigit() and len(head_sha or '') == 40 and all(c in '0123456789abcdef' for c in head_sha)):
        return False, 'missing or malformed PR_NUMBER / HEAD_SHA'
    try:
        with open(signers_path, encoding='utf-8') as fh:
            keys = [l for l in fh if l.strip() and not l.lstrip().startswith('#')]
    except OSError:
        return False, f'{signers_path} is missing on the base branch'
    if not keys or not all(l.split()[0] == SIGNER_PRINCIPAL for l in keys):
        return False, f'{signers_path} on the base branch lists no {SIGNER_PRINCIPAL} key yet'
    tag = approval_tag_name(pr_number, head_sha)
    fetched = git(['fetch', '-q', '--no-tags', 'origin', f'+refs/tags/{tag}:refs/tags/{tag}'])
    if fetched.returncode != 0:
        return False, f'no approval tag {tag} on origin'
    if git(['cat-file', '-t', f'refs/tags/{tag}']).stdout.strip() != 'tag':
        return False, f'{tag} is not an annotated tag'
    # The signature covers the tag object's own header, so bind that header to this PR: a tag signed for one PR
    # cannot be re-published under another PR's ref name (same head commit) to approve it.
    header = git(['cat-file', 'tag', f'refs/tags/{tag}']).stdout.split('\n\n', 1)[0].splitlines()
    if f'tag {tag}' not in header:
        return False, f'{tag} was signed under a different tag name'
    target = git(['rev-parse', f'refs/tags/{tag}^{{commit}}']).stdout.strip()
    if target != head_sha:
        return False, f'{tag} points at {target[:12] or "nothing"}, not the head commit {head_sha[:12]}'
    verified = git(['-c', 'gpg.format=ssh', '-c', f'gpg.ssh.allowedSignersFile={os.path.abspath(signers_path)}',
                    'verify-tag', '--raw', f'refs/tags/{tag}'])
    if verified.returncode != 0:
        return False, f'{tag} signature did not verify against {signers_path}'
    out = (verified.stdout or '') + (verified.stderr or '')
    if f'"{SIGNER_PRINCIPAL}"' not in out and SIGNER_PRINCIPAL not in out:
        return False, f'{tag} was not signed by {SIGNER_PRINCIPAL}'
    return True, f'{tag} verified'


def verdict(files, head_ref='', body='', signed_ok=False):
    """Problems that remain unless Josh's signed approval tag verified. head_ref and body are ignored:
    a branch name or PR text written as BigSimmo is not evidence of Josh's approval."""
    rules, guards = changes_needing_approval(files)
    if signed_ok:
        return []
    problems = []
    how = ("(needs Josh's SSH-signed tag rules-decision/pr-<N>-<sha12> on this exact commit, then re-run this "
           'check; PR-body lines and BigSimmo reviews no longer count): ')
    if rules:
        problems.append("rule text changed without Josh's approval " + how + ', '.join(rules))
    if guards:
        problems.append("hard-line guard changed without Josh's approval " + how + ', '.join(guards))
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--files', nargs='*')
    a = ap.parse_args()
    if a.files is not None:
        problems = verdict(a.files)
        for p in problems:
            print('NEEDS APPROVAL: ' + p)
        if not problems:
            print(f'ok: {len(a.files)} file(s); no rule text or hard-line guard change')
        return 1 if problems else 0

    base, head = os.environ.get('BASE_SHA', ''), os.environ.get('HEAD_SHA', '')
    if not (base and head):
        print('BLOCKED: BASE_SHA and HEAD_SHA are required')
        return 1
    files = diff_files_between(base, head)
    rules, guards = changes_needing_approval(files)
    signed_ok = False
    if rules or guards:
        signed_ok, reason = signed_approval(os.environ.get('PR_NUMBER', ''), head)
        print(('approval: ' if signed_ok else 'no approval yet: ') + reason)
    problems = verdict(files, signed_ok=signed_ok)
    for p in problems:
        print('BLOCKED: ' + p)
    if not problems:
        print(f'ok: {len(files)} changed file(s); rule/guard changes ' + ('approved by signed tag' if (rules or guards) else 'none'))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
