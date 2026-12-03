"""CI gate for plan Amendment 12 (Josh, 23 Nov 2026): rule text and hard-line guards change only with Josh's yes.

Blocks (exit 1) only rule text and hard-line guards that lack Josh's recorded approval; everything else passes.
Approval is satisfied by either:
  * a line "Josh approved: '<his exact words>'" in the PR body, or
  * a GitHub pull request review with state APPROVED by BigSimmo on the exact HEAD commit.
Inputs (environment): BASE_SHA, HEAD_SHA, HEAD_REF, PR_BODY (plus optional PR_NUMBER, GITHUB_REPOSITORY, GITHUB_TOKEN).
Local use: python check-rules-approval.py --files a b ...
"""
import argparse, fnmatch, json, os, re, subprocess, sys, unicodedata, urllib.request

RULE_TEXT = ['global-rules.md', 'core.md', 'working-rules.md', 'curated-supermemory-saving.md', 'codex-subagent-rule.md',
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
                    'rules-approval.yml', 'rules-approval-review-notify.yml', 'sync.sh']
# Host-local configs also tracked in tripwire guards.json: .grok/hooks/supermemory.json, .grok/hooks/supermemory_hook.py, .gemini/settings.json, .codex/browser/config.toml
# Guard files are matched by file name wherever they sit, so a copy moved into a folder is still caught.
HARD_LINE_GUARD_PATHS = frozenset({'.gemini/settings.json', '.codex/browser/config.toml'})
APPROVAL = re.compile(r"^Josh approved: ['\"‘“].+['\"’”]", re.M)
NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
OWNER_LOGIN = 'bigsimmo'


def matches(path, patterns):
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def is_guard(path):
    return path in HARD_LINE_GUARD_PATHS or path.rsplit('/', 1)[-1] in HARD_LINE_GUARDS


def latest_bigsimmo_review_approves(reviews, head_sha):
    """Return True if BigSimmo's latest decisive review on this PR approves exact head_sha."""
    if not head_sha or not isinstance(reviews, list):
        return False
    decisive = [
        r for r in reviews
        if isinstance(r, dict)
        and str((r.get('user') or {}).get('login') or '').lower() == OWNER_LOGIN
        and str(r.get('state') or '').upper() in ('APPROVED', 'CHANGES_REQUESTED', 'DISMISSED')
    ]
    if not decisive:
        return False
    latest = decisive[-1]
    return str(latest.get('state') or '').upper() == 'APPROVED' and latest.get('commit_id') == head_sha


def fetch_paginated_github_json(url, token, max_pages=50):
    """Fetch all GitHub JSON list pages following Link rel='next', failing closed on untrusted links or page caps."""
    items = []
    next_url = url
    for _ in range(max_pages):
        if not next_url:
            return items
        if not next_url.startswith('https://api.github.com/'):
            raise ValueError(f'Untrusted GitHub pagination URL: {next_url}')
        req = urllib.request.Request(
            next_url,
            headers={
                'Authorization': f'Bearer {token}',
                'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2022-11-28',
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            page = json.loads(resp.read().decode('utf-8'))
            if not isinstance(page, list):
                raise ValueError('Expected JSON array page from GitHub API')
            items.extend(page)
            link_header = resp.headers.get('Link', '') if resp.headers else ''
        m = NEXT_LINK_RE.search(link_header or '')
        next_url = m.group(1) if m else ''
    if next_url:
        raise RuntimeError('GitHub pagination exceeded max_pages')
    return items


def has_bigsimmo_review_approval(repo, pr_number, head_sha, token):
    if not (repo and pr_number and head_sha and token):
        return False
    url = f'https://api.github.com/repos/{repo}/pulls/{pr_number}/reviews?per_page=100'
    try:
        reviews = fetch_paginated_github_json(url, token)
        return latest_bigsimmo_review_approves(reviews, head_sha)
    except Exception:
        return False


def diff_files_between(base, head):
    # --no-renames: a renamed guard or rules file shows both its old and its new path.
    # -z and quotePath off: paths come back raw and NUL-separated, so odd characters cannot disguise a name.
    out = subprocess.run(['git', '-c', 'core.quotePath=false', 'diff', '-z', '--no-renames', '--name-only', f'{base}...{head}'],
                         capture_output=True, check=True)
    return [unicodedata.normalize('NFC', p.decode('utf-8', 'replace')) for p in out.stdout.split(b'\0') if p]


def resolve_open_prs_for_head(repo, head_sha, token):
    """Return open pull requests matching head_sha, or None on lookup failure."""
    if not (repo and head_sha and token):
        return None
    url = f'https://api.github.com/repos/{repo}/pulls?state=open&per_page=100'
    try:
        prs = fetch_paginated_github_json(url, token)
        return [pr for pr in prs if isinstance(pr, dict) and ((pr.get('head') or {}).get('sha') == head_sha)]
    except Exception:
        return None


def evaluate_workflow_run_prs(prs, repo, head_sha, token, diff_fn=diff_files_between):
    """Evaluate all open pull requests matching workflow_run head_sha, failing closed if none match."""
    if not prs:
        return ([f'could not resolve an open pull request for workflow_run head {head_sha}'], 0)
    problems = []
    total_files = 0
    for pr in prs:
        base_sha = (pr.get('base') or {}).get('sha') or ''
        pr_number = str(pr.get('number') or '')
        head_ref = (pr.get('head') or {}).get('ref') or ''
        body = pr.get('body') or ''
        if not base_sha:
            problems.append(f'missing base sha for pull request #{pr_number or "unknown"}')
            continue
        files = diff_fn(base_sha, head_sha)
        total_files += len(files)
        bigsimmo_approved = bool(APPROVAL.search(body)) or has_bigsimmo_review_approval(repo, pr_number, head_sha, token)
        problems.extend(verdict(files, head_ref, body, bigsimmo_approved=bigsimmo_approved))
    return (problems, total_files)


def verdict(files, head_ref='', body='', bigsimmo_approved=False):
    rules = [f for f in files if matches(f, RULE_TEXT)]
    guards = [f for f in files if is_guard(f)]
    approved = bool(APPROVAL.search(body or '')) or bool(bigsimmo_approved)
    problems = []
    if rules and not approved:
        problems.append('rule text changed without Josh\'s recorded approval ("Josh approved: \'<his words>\'" in PR body '
                        'or a BigSimmo GitHub approval on this commit): ' + ', '.join(rules))
    if guards and not approved:
        problems.append('hard-line guard changed without Josh\'s recorded approval ("Josh approved: \'<his words>\'" in PR body '
                        'or a BigSimmo GitHub approval on this commit): ' + ', '.join(guards))
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--files', nargs='*')
    a = ap.parse_args()
    files = a.files
    head_sha = os.environ.get('HEAD_SHA', '')
    if files is None and os.environ.get('GITHUB_EVENT_NAME') == 'workflow_run':
        repo = os.environ.get('GITHUB_REPOSITORY', '')
        token = os.environ.get('GITHUB_TOKEN', '')
        prs = resolve_open_prs_for_head(repo, head_sha, token)
        problems, file_count = evaluate_workflow_run_prs(prs, repo, head_sha, token)
        for p in problems:
            print('BLOCKED: ' + p)
        if not problems:
            print(f'ok: {file_count} changed file(s); no unapproved rule text or hard-line guard change')
        return 1 if problems else 0

    if files is None:
        base, head = os.environ['BASE_SHA'], head_sha
        files = diff_files_between(base, head)
    body = os.environ.get('PR_BODY', '')
    bigsimmo_approved = False
    if not APPROVAL.search(body):
        bigsimmo_approved = has_bigsimmo_review_approval(
            os.environ.get('GITHUB_REPOSITORY', ''),
            os.environ.get('PR_NUMBER', ''),
            head_sha,
            os.environ.get('GITHUB_TOKEN', ''),
        )
    problems = verdict(files, os.environ.get('HEAD_REF', ''), body, bigsimmo_approved=bigsimmo_approved)
    for p in problems:
        print('BLOCKED: ' + p)
    if not problems:
        print(f'ok: {len(files)} changed file(s); no unapproved rule text or hard-line guard change')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
