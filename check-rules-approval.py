"""CI gate for shared rules and hard-line guards, run from the protected base.

Blocks (exit 1) only two things; everything else passes, so ordinary tooling work is never held up (Amendment 12 D4):
  * rule text (the shared rules, their generated copies in this repository, skills): allowed only on a
    rules-batch/<id> branch (his weekly batch) or a safety-fix/<name> branch, and only with a line
    "Josh approved: '<his exact words>'" in the pull request body;
  * hard-line guard files: allowed on any branch, but only with that same line.
The current Amendment 12 gate applies until the owner key is enrolled. After enrollment, a PR body is
only a receipt. The gate reads the owner's signed decision for the exact head from the canonical repo.
"""
import argparse, fnmatch, os, re, subprocess, sys, unicodedata
from pathlib import Path
import rules_release as verified

RULE_TEXT = ['global-rules.md', 'core.md', 'working-rules.md', 'curated-supermemory-saving.md', 'codex-subagent-rule.md',
             'claude-core-import.md', 'cursor-user-rules.txt', 'public/shared-working-rules.md',
             'public/shared-context-and-memory.md', 'skills/*/SKILL.md', 'skills/*/*/SKILL.md', 'HOOKS.md',
             # what decides which text reaches which agent is rule meaning too
             'sync-contract.json', 'skills-contract.json', 'proposals/README.md']
HARD_LINE_GUARDS = ['protect-ward-flow.mjs', 'mail-guard.mjs', 'gateway-guard.mjs', 'memory-guard.mjs',
                    'run-ward-shell-hook.mjs', 'ward-host-hooks.mjs', 'guard-tripwire.ps1', 'check-rules-approval.py',
                    'rules-approval.yml', 'rules-batch.py', 'rules_release.py', 'rules-approval-signers', 'sync.sh']
# Guard files are matched by file name wherever they sit, so a copy moved into a folder is still caught.
APPROVAL = re.compile(r"^Josh approved: ['\"‘“].+['\"’”]", re.M)


def matches(path, patterns):
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def is_guard(path):
    return path.rsplit('/', 1)[-1] in HARD_LINE_GUARDS


def is_rule(path):
    return path in verified.PROJECTION_PATHS or matches(path, RULE_TEXT)


def verdict(files, head_ref, body, *, require_signed=False, signed_approval=False, guard_accepted=False):
    rules = [f for f in files if is_rule(f)]
    guards = [f for f in files if is_guard(f)]
    if head_ref.startswith(verified.RELEASE) or (require_signed and (rules or guards)):
        if not signed_approval:
            return ['exact owner-signed approval required for this revision']
        return ['separate owner-signed guard acceptance required for this revision'] if guards and not guard_accepted else []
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
    signed_approval = False
    guard_accepted = False
    signers = Path(__file__).with_name(verified.SIGNERS).read_text(encoding='utf-8')
    require_signed = verified.enrolled(signers)
    head_ref = os.environ.get('HEAD_REF', '')
    if files is None:
        base, head = os.environ['BASE_SHA'], os.environ['HEAD_SHA']
        # --no-renames: a renamed guard or rules file shows both its old and its new path.
        # -z and quotePath off: paths come back raw and NUL-separated, so odd characters cannot disguise a name.
        out = subprocess.run(['git', '-c', 'core.quotePath=false', 'diff', '-z', '--no-renames', '--name-only', f'{base}...{head}'],
                             capture_output=True, check=True)
        files = [unicodedata.normalize('NFC', p.decode('utf-8', 'replace')) for p in out.stdout.split(b'\0') if p]
        protected = any(is_rule(p) or is_guard(p) for p in files)
        if head_ref.startswith(verified.RELEASE) or (require_signed and protected):
            try:
                if (os.environ.get('TARGET_REPO') != verified.REPO or os.environ.get('HEAD_REPO') != verified.REPO
                        or head_ref != verified.RELEASE + head):
                    raise verified.Blocked('expected the canonical verified batch branch for the exact revision')
                action, _ = verified.trusted_decision(Path.cwd(), head, signers)
                if action != 'approve-pr-now':
                    raise verified.Blocked('the owner rejected this exact revision')
                changed = verified.compatible_base(Path.cwd(), base, head)
                verified.validate_projection(Path.cwd(), base, head, changed)
                signed_approval = True
                if any(is_guard(p) for p in files):
                    verified.trusted_decision(Path.cwd(), head, signers, guard=True)
                    guard_accepted = True
            except verified.Blocked as error:
                print(f'BLOCKED: {error}')
                return 1
    problems = verdict(files, head_ref, os.environ.get('PR_BODY', ''),
                       require_signed=require_signed, signed_approval=signed_approval, guard_accepted=guard_accepted)
    for p in problems:
        print('BLOCKED: ' + p)
    if not problems:
        print(f'ok: {len(files)} changed file(s); no unapproved rule text or hard-line guard change')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
