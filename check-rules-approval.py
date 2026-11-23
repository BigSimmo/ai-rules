"""CI gate for plan Amendment 12 (Josh, 23 Nov 2026): rule text and hard-line guards change only with Josh's yes.

Blocks (exit 1) only two things; everything else passes, so ordinary tooling work is never held up (Amendment 12 D4):
  * rule text (the shared rules, their generated copies in this repository, skills): allowed only on a
    rules-batch/<id> branch (his weekly batch) or a safety-fix/<name> branch, and only with a line
    "Josh approved: '<his exact words>'" in the pull request body;
  * hard-line guard files: allowed on any branch, but only with that same line.
Inputs (environment): BASE_SHA, HEAD_SHA, HEAD_REF, PR_BODY. Local use: python check-rules-approval.py --files a b ...
"""
import argparse, fnmatch, os, re, subprocess, sys, unicodedata

RULE_TEXT = ['global-rules.md', 'core.md', 'working-rules.md', 'curated-supermemory-saving.md', 'codex-subagent-rule.md',
             'claude-core-import.md', 'cursor-user-rules.txt', 'public/shared-working-rules.md',
             'public/shared-context-and-memory.md', 'skills/*/SKILL.md', 'skills/*/*/SKILL.md', 'HOOKS.md',
             # what decides which text reaches which agent is rule meaning too
             'sync-contract.json', 'skills-contract.json']
HARD_LINE_GUARDS = ['protect-ward-flow.mjs', 'mail-guard.mjs', 'gateway-guard.mjs', 'memory-guard.mjs',
                    'run-ward-shell-hook.mjs', 'ward-host-hooks.mjs', 'guard-tripwire.ps1', 'check-rules-approval.py',
                    'rules-approval.yml', 'sync.sh']
# Guard files are matched by file name wherever they sit, so a copy moved into a folder is still caught.
APPROVAL = re.compile(r"^Josh approved: ['\"‘“].+['\"’”]", re.M)


def matches(path, patterns):
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def is_guard(path):
    return path.rsplit('/', 1)[-1] in HARD_LINE_GUARDS


def verdict(files, head_ref, body):
    rules = [f for f in files if matches(f, RULE_TEXT)]
    guards = [f for f in files if is_guard(f)]
    approved = bool(APPROVAL.search(body or ''))
    problems = []
    if rules and not (head_ref.startswith(('rules-batch/', 'safety-fix/')) and approved):
        problems.append('rule text changed outside Josh\'s weekly batch (needs a rules-batch/ or safety-fix/ branch and a '
                        '"Josh approved: \'<his words>\'" line): ' + ', '.join(rules))
    if guards and not approved:
        problems.append('hard-line guard changed without a "Josh approved: \'<his words>\'" line: ' + ', '.join(guards))
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--files', nargs='*')
    a = ap.parse_args()
    files = a.files
    if files is None:
        base, head = os.environ['BASE_SHA'], os.environ['HEAD_SHA']
        # --no-renames: a renamed guard or rules file shows both its old and its new path.
        # -z and quotePath off: paths come back raw and NUL-separated, so odd characters cannot disguise a name.
        out = subprocess.run(['git', '-c', 'core.quotePath=false', 'diff', '-z', '--no-renames', '--name-only', f'{base}...{head}'],
                             capture_output=True, check=True)
        files = [unicodedata.normalize('NFC', p.decode('utf-8', 'replace')) for p in out.stdout.split(b'\0') if p]
    problems = verdict(files, os.environ.get('HEAD_REF', ''), os.environ.get('PR_BODY', ''))
    for p in problems:
        print('BLOCKED: ' + p)
    if not problems:
        print(f'ok: {len(files)} changed file(s); no unapproved rule text or hard-line guard change')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
