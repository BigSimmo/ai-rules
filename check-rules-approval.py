"""Retired signed-tag gate for plan Amendment 12 (retired by Josh, 9 Dec 2026: "I don't want a signature").

The `rules-approval` workflow was removed and the `rules-approval` required status check was taken out of the
`Protections` ruleset on `main`. Nothing here blocks a merge any more: this script only reports which changed files
are rule text or hard-line guards, and it always exits 0 in CI mode. The signed `rules-decision/pr-<N>-<sha12>` tag
check below is kept only so old tags can still be verified by hand; it is no longer required.

Amendment 12 as relaxed by Josh on 9 Dec 2026 (see `global-rules.md`): agents may merge their own `ai-rules` rule-text PRs
after checks, a second-agent review and resolved threads. Hard-line guards (hooks, hardstops, the hard-line list) still
change only with Josh's own words in the acting chat.
"""
import argparse, fnmatch, os, subprocess, sys, unicodedata

# D8 (8 Dec 2026, R39): the (now retired) signed tag applied ONLY to the core rules block, guard/hook code & configs,
# guards.json, patient-data patterns, healthwa/PERMISSIONS.md, ESTOP/YOLO code, signer file,
# the gate itself + workflows, and CODEOWNERS. Everything else merges on green.
RULE_TEXT = [
    'core.md',
    'global-rules.md',  # carries the canonical core block source
]
HARD_LINE_GUARDS = [
    # Guard & hook code
    'protect-ward-flow.mjs', 'run-ward-shell-hook.mjs', 'ward-host-hooks.mjs',
    'shared-guard-adapter.mjs', 'safety-limits.mjs', 'safety-limits.json', 'mail-guard.mjs', 'hermes-mail-guard-adapter.mjs',
    'memory-guard.mjs', 'browser-secret-guard.mjs', 'agentvault-mcp.mjs', 'guard-gmail-send.py', 'supermemory_hook.py',
    'supermemory.json', 'precompact-capsule.mjs', 'paperclip-router.mjs',
    'hardstops.mjs', 'hardstops.py', 'patient-filter.mjs', 'patient_filter.py',
    'light-filter.mjs', 'light-finder.mjs', 'light-guard.mjs', 'light_filter.py', 'light_guard.py',
    'onepassword-redact.mjs', 'onepassword-redact-hook.mjs',
    # Tripwire & patterns & WA Health boundary & split hard-lines list
    'hard-lines.md', 'guard-tripwire.ps1', 'guards.json', 'sensitive-patterns.json', 'PERMISSIONS.md',
    # ESTOP & YOLO code
    'estop.mjs', 'emergency_stop_holds.py', 'stop-all-agents.ps1',
    'Set-YoloMode.ps1', 'yolo-mode.json',
    # Git hooks, gate itself, signer allowlist, workflows, CODEOWNERS
    'pre-commit', 'pre-push', 'check-rules-approval.py', 'rules-approval-signers',
    'rules-approval.yml', 'rules-approval-review-notify.yml', 'CODEOWNERS',
]
# Guard files are matched by file name wherever they sit, so a copy moved into a folder is still caught.
HARD_LINE_GUARD_PATHS = frozenset({
    '.gemini/settings.json',
    '.gemini/config/hooks.json',
    '.codex/browser/config.toml',
    '.codex/hooks.json',
    '.claude/settings.json',
    '.github/CODEOWNERS',
})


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
    """Always returns [] (no problems). The signed-tag requirement was retired by Josh on 9 Dec 2026. The arguments
    are kept so existing callers and tests still work; use changes_needing_approval() to list rule/guard files."""
    return []


def report(files):
    rules, guards = changes_needing_approval(files)
    changed = rules + guards
    if changed:
        print('info: rule text or hard-line guard changed (no signed tag needed; Josh retired it on 9 Dec 2026): '
              + ', '.join(changed))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--files', nargs='*')
    a = ap.parse_args()
    if a.files is not None:
        report(a.files)
        print(f'ok: {len(a.files)} file(s); the signed rules-approval tag is retired and nothing is blocked')
        return 0

    base, head = os.environ.get('BASE_SHA', ''), os.environ.get('HEAD_SHA', '')
    if not (base and head):
        print('ok: no BASE_SHA/HEAD_SHA given; the signed rules-approval tag is retired and nothing is blocked')
        return 0
    files = diff_files_between(base, head)
    report(files)
    print(f'ok: {len(files)} changed file(s); the signed rules-approval tag is retired and nothing is blocked')
    return 0


if __name__ == '__main__':
    sys.exit(main())
