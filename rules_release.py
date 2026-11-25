"""Verify the owner's signed Git decision, then open one exact-revision rules PR."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REPO = 'BigSimmo/ai-rules'
SIGNERS = 'rules-approval-signers'
SHA = re.compile(r'[0-9a-f]{40}')
PREVIEW = 'rules-proposal/'
RELEASE = 'rules-batch/verified-'
TAG = 'rules-decision/'
GUARD_TAG = 'rules-guard-acceptance/'
PROJECTION_FILES = ('global-rules.md', 'adapter-manifest.json',
                    'public/shared-working-rules.md', 'public/shared-context-and-memory.md')
PROJECTION_GENERATOR = 'generate-public-rules.py'
PROJECTION_PATHS = frozenset((*PROJECTION_FILES, PROJECTION_GENERATOR))


class Blocked(Exception):
    """A release cannot safely proceed."""


class NoDecision(Blocked):
    """The canonical approval channel responded without a decision for this revision."""


class InvalidDecision(Blocked):
    """A decision ref exists but fails authentication or scope checks."""


class StalePreview(Blocked):
    """The approved revision no longer matches the baseline for its files."""


def run(root, *args, env=None):
    try:
        return subprocess.run(args, cwd=root, check=True, capture_output=True, encoding='utf-8',
                              timeout=90, env=env).stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        raise Blocked(f'{args[0]} {args[1]} failed or could not be reached') from error


def git(root, *args):
    return run(root, 'git', *args)


def revision(value):
    if not SHA.fullmatch(value):
        raise Blocked('provide the full 40-character proposal commit')
    return value


def decision_text(head, action):
    return f'Rules decision v1: {action} {REPO} {head}'


def enrolled(signers):
    return any(line.strip() and not line.lstrip().startswith('#') for line in signers.splitlines())


def signers_at(root, base):
    # Older trusted bases predate owner signing. An unreadable Git tree still fails closed.
    if not git(root, 'ls-tree', base, '--', SIGNERS):
        return ''
    return git(root, 'show', f'{base}:{SIGNERS}')


def trusted_decision(root, head, signers, *, guard=False):
    """Fetch the exact tag anew. Returned text has been signed by the enrolled owner."""
    revision(head)
    if not enrolled(signers):
        raise Blocked('the owner signing key has not been enrolled')
    tag = f'{GUARD_TAG if guard else TAG}{head}'
    ref = f'refs/tags/{tag}'
    try:
        remote = git(root, 'ls-remote', '--refs', 'origin', ref)
    except Blocked as error:
        raise Blocked('the approval channel is unavailable') from error
    if not remote:
        raise NoDecision('no signed decision is available for this revision')
    try:
        # Use a private local ref rather than a possibly stale local tag or FETCH_HEAD.
        local = f'refs/rules-decisions/{tag}'
        git(root, 'fetch', '--no-tags', '--no-write-fetch-head', 'origin', f'+{ref}:{local}')
        obj = revision(git(root, 'rev-parse', '--verify', local))
    except Blocked as error:
        raise Blocked('the approval channel did not provide a readable signed tag') from error
    if remote != f'{obj}\t{ref}':
        raise Blocked('the decision ref changed during verification')
    if git(root, 'cat-file', '-t', obj) != 'tag':
        raise InvalidDecision('the decision ref does not name a signed tag')
    return verify_decision(root, head, signers, obj, guard=guard)


def verify_decision(root, head, signers, obj, *, guard=False):
    ssh_keygen = 'C:/Windows/System32/OpenSSH/ssh-keygen.exe' if os.name == 'nt' else '/usr/bin/ssh-keygen'
    if not os.access(ssh_keygen, os.X_OK):
        raise Blocked('the system SSH signature verifier is unavailable')
    with tempfile.TemporaryDirectory() as directory:
        allowed = Path(directory) / 'allowed_signers'
        allowed.write_text(signers, encoding='utf-8')
        try:
            git(root, '-c', 'gpg.format=ssh', '-c', f'gpg.ssh.program={ssh_keygen}',
                '-c', 'gpg.minTrustLevel=fully', '-c', f'gpg.ssh.allowedSignersFile={allowed}', 'verify-tag', obj)
        except Blocked as error:
            raise InvalidDecision('the decision is not signed by the enrolled owner') from error
    headers, _, body = git(root, 'cat-file', 'tag', obj).partition('\n\n')
    first = headers.splitlines()[:3]
    text, marker, _ = body.partition('\n-----BEGIN SSH SIGNATURE-----')
    if first != [f'object {head}', 'type commit', f'tag {GUARD_TAG if guard else TAG}{head}'] or not marker:
        raise InvalidDecision('the signed decision does not identify this exact proposal')
    for action in (('accept-guard',) if guard else ('approve-pr-now', 'reject')):
        if text == decision_text(head, action):
            return action, text
    raise InvalidDecision('the signed decision does not permit this repository and action')


def compatible_base(root, base, head):
    """Only accept a single prepared revision and an unchanged baseline for its paths."""
    family = git(root, 'rev-list', '--parents', '-n', '1', head).split()
    parent = git(root, 'merge-base', base, head)
    if family != [head, parent]:
        raise StalePreview('the proposal was rewritten or is behind changes to its own history')
    # Bytes and file modes for every changed path must still have the preview baseline.
    diff = ('diff', '--name-only', '--no-renames', '--ignore-submodules=none')
    changed = set(git(root, *diff, parent, head).splitlines())
    upstream = set(git(root, *diff, parent, base).splitlines())
    if not changed or changed & upstream:
        raise StalePreview('the proposal is empty or its affected files changed on main')
    return changed


def projection_policy(manifest):
    try:
        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError('duplicate manifest key')
            return obj

        policy = json.loads(manifest.read_bytes(), object_pairs_hook=unique)['public_projection']
        private = policy['reviewed_private_sections_sha256']
        references = policy['references']
        if (not isinstance(private, dict) or set(private) != {'core', 'detail'}
                or not isinstance(references, list) or len(references) != 1
                or references[0]['section'] != 'cloud'
                or references[0]['output'] != 'public/shared-context-and-memory.md'):
            raise ValueError('incomplete projection coverage')
        return policy
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Blocked('invalid or incomplete public projection policy') from error


def stable_projection_policy(policy):
    # Only the hashes for signed output bytes or their prior versions may change here.
    stable = {k: v for k, v in policy.items() if k not in
              ('approved_public_sha256', 'approved_previous_outputs_sha256', 'references')}
    stable['references'] = [{k: v for k, v in ref.items() if k != 'approved_sha256'}
                            for ref in policy['references']]
    return stable


def validate_projection(root, base, head, changed):
    paths = PROJECTION_PATHS
    if not changed & paths:
        return
    if PROJECTION_GENERATOR in changed:
        raise Blocked('review projection generator changes separately')
    parent = git(root, 'merge-base', base, head)
    if git(root, 'diff', '--name-only', '--no-renames', parent, base, '--', *sorted(paths)):
        raise StalePreview('projection inputs changed on main; prepare a new preview')

    def copy_blob(tree, path, target):
        if not git(root, 'ls-tree', tree, '--', path).startswith(('100644 blob ', '100755 blob ')):
            raise Blocked(f'expected a regular projection file: {path}')
        try:
            data = subprocess.check_output(['git', 'cat-file', 'blob', f'{tree}:{path}'], cwd=root, timeout=90)
        except (OSError, subprocess.SubprocessError) as error:
            raise Blocked(f'could not read projection file: {path}') from error
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    with tempfile.TemporaryDirectory() as directory:
        scratch = Path(directory)
        generator = scratch / PROJECTION_GENERATOR
        copy_blob(base, PROJECTION_GENERATOR, generator)
        baseline = None
        for label, tree in (('base', base), ('preview', head)):
            target = scratch / label
            for path in PROJECTION_FILES:
                copy_blob(tree, path, target / path)
            policy = stable_projection_policy(projection_policy(target / 'adapter-manifest.json'))
            if baseline is None:
                baseline = policy
            elif policy != baseline:
                raise Blocked('projection policy or private approvals changed; review separately')
            try:
                run(root, sys.executable, '-I', str(generator), '--check', '--root', str(target))
            except Blocked as error:
                raise Blocked(f'{label} public projection did not pass the trusted generator check') from error


@contextmanager
def release_lock(root):
    """Coordinate on the one release PC. The OS releases the lock when a process exits."""
    common = Path(git(root, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    with (common / 'rules-release.lock').open('a+b') as handle:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
        except OSError as error:
            raise Blocked('a release is in progress; retry after checking its result') from error
        yield


def official_main(root):
    urls = {f'https://github.com/{REPO}', f'https://github.com/{REPO}.git',
            f'git@github.com:{REPO}.git'}
    for options in ((), ('--push',)):
        if set(git(root, 'remote', 'get-url', '--all', *options, 'origin').splitlines()) - urls:
            raise Blocked(f'origin must be the private {REPO} repository')
    repo = json.loads(run(root, 'gh', 'repo', 'view', REPO, '--json', 'nameWithOwner,visibility'))
    if repo != {'nameWithOwner': REPO, 'visibility': 'PRIVATE'}:
        raise Blocked(f'expected the private {REPO} repository')
    git(root, 'fetch', '--no-tags', 'origin', 'refs/heads/main:refs/remotes/origin/main')
    return revision(git(root, 'rev-parse', 'refs/remotes/origin/main'))


def publish(root, head, branch, *, object_is_remote=False):
    """Create a deterministic branch and reconcile uncertain or simultaneous results."""
    ref = f'refs/heads/{branch}'
    existing = git(root, 'ls-remote', '--refs', 'origin', ref)
    if not existing:
        try:
            if object_is_remote:
                run(root, 'gh', 'api', f'repos/{REPO}/git/refs', '-X', 'POST', '-f', f'ref={ref}',
                    '-f', f'sha={head}')
            else:
                git(root, 'push', 'origin', f'{head}:{ref}')
        except Blocked:
            # A lost response or concurrent identical push may already have created it.
            if git(root, 'ls-remote', '--refs', 'origin', ref) != f'{head}\t{ref}':
                raise
    elif existing != f'{head}\t{ref}':
        raise Blocked(f'the existing {branch} branch points to a different revision')


def current_pr(root, head, branch):
    rows = json.loads(run(root, 'gh', 'pr', 'list', '--repo', REPO, '--state', 'all', '--head', branch,
                          '--limit', '2', '--json', 'url,state,headRefOid,isCrossRepository,baseRefName'))
    if not rows:
        return None
    if len(rows) != 1 or rows[0]['headRefOid'] != head or rows[0]['baseRefName'] != 'main' or rows[0]['isCrossRepository']:
        raise Blocked('an existing pull request needs reconciliation')
    return rows[0]


def release(root, head, open_batch_prs, file_proposals):
    """Reconcile before retrying. Only this command creates the verified batch PR."""
    revision(head)
    branch = RELEASE + head
    with release_lock(root):
        base = official_main(root)
        signers = signers_at(root, base)
        action, text = trusted_decision(root, head, signers)
        if action == 'reject':
            file_proposals(head, 'rejected')
            return 'rejected by owner; no pull request opened'
        existing = current_pr(root, head, branch)
        if existing:
            file_proposals(head, f'submitted/{head}')
            return f"{existing['url']} ({existing['state']}; existing release)"
        preview = f'refs/heads/{PREVIEW}{head}'
        if git(root, 'ls-remote', '--refs', 'origin', preview) != f'{head}\t{preview}':
            raise Blocked('the published preview no longer identifies the approved revision')
        changed = compatible_base(root, base, head)
        validate_projection(root, base, head, changed)
        pending = open_batch_prs(changed)
        if pending is None:
            raise Blocked('GitHub could not confirm whether a rules pull request is already open')
        if pending:
            raise Blocked(f'a rules pull request is already open ({pending[0]})')
        publish(root, head, branch, object_is_remote=True)
        creation_error = None
        try:
            run(root, 'gh', 'pr', 'create', '--repo', REPO, '--base', 'main', '--head', branch,
                '--title', f'Rules batch {head[:12]} (owner approved)',
                '--body', f'{text}\n\nSigned decision: `{TAG}{head}`.\n'
                'Required CI and independent approval of this exact commit precede any merge. '
                'Guard acceptance and deploying merges still require Josh directly.')
        except Blocked as error:
            creation_error = error
        existing = current_pr(root, head, branch)
        if not existing:
            raise Blocked('GitHub has not confirmed the exact PR; check again before retrying') from creation_error
        file_proposals(head, f'submitted/{head}')
        return existing['url']


def show(root, base, head, *, published=True):
    revision(head)
    validate_projection(root, base, head, compatible_base(root, base, head))
    patch = git(root, 'show', '--format=short', '--stat', '--patch', '--binary', '--no-ext-diff',
                '--no-textconv', '--ignore-submodules=none', head)
    return f'{patch}\n\n{card(head, published=published)}'


def owner_review(root, base, head, signers, *, guard=False):
    """Run from the owner's own interactive Git checkout and signing device."""
    if not sys.stdin.isatty():
        raise Blocked('owner review needs an interactive terminal on the owner device')
    if not enrolled(signers):
        raise Blocked('the owner signing key has not been enrolled')
    tag = (GUARD_TAG if guard else TAG) + head
    ref = f'refs/tags/{tag}'
    if guard and trusted_decision(root, head, signers)[0] != 'approve-pr-now':
        raise Blocked('guard acceptance requires a separate approval to open the PR first')
    if git(root, 'ls-remote', '--refs', 'origin', ref):
        return trusted_decision(root, head, signers, guard=guard)[1]
    preview = f'refs/heads/{PREVIEW}{head}'
    git(root, 'fetch', '--no-tags', '--no-write-fetch-head', 'origin', preview)
    if git(root, 'ls-remote', '--refs', 'origin', preview) != f'{head}\t{preview}':
        raise Blocked('the preview no longer matches the requested revision')
    # A successfully signed local tag survives a failed push. Retry the same decision.
    if not git(root, 'for-each-ref', '--format=%(objectname)', ref):
        print(show(root, base, head))
        choices = ('accept-guard',) if guard else ('approve-pr-now', 'reject')
        choice = input(f'Type {" or ".join(choices)}, or press Enter to leave it pending: ').strip()
        if choice not in choices:
            return 'no decision recorded'
        git(root, '-c', 'gpg.format=ssh', 'tag', '-s', tag, head, '-m', decision_text(head, choice))
    obj = revision(git(root, 'rev-parse', '--verify', f'{ref}^{{tag}}'))
    verify_decision(root, head, signers, obj, guard=guard)
    try:
        git(root, 'push', 'origin', ref)
    except Blocked:
        if git(root, 'ls-remote', '--refs', 'origin', ref) != f'{obj}\t{ref}':
            raise
    return trusted_decision(root, head, signers, guard=guard)[1]


def card(head, *, published=True):
    location = f'https://github.com/{REPO}/commit/{head}' if published else f'{head} (local preview)'
    return (f'Exact proposal and affected files: {location}\n'
            'Approval opens one rules-batch PR for this exact revision now. '
            'Required checks, independent review and separate hard-line decisions still apply.\n'
            f'Approve: {decision_text(head, "approve-pr-now")}\n'
            f'Reject: {decision_text(head, "reject")}')
