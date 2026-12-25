#!/usr/bin/env python3
"""Bring this rules folder up to date, then run the sync. Called by sync.sh; never refuses to run.

Josh, 24 Dec 2026 20:57 AWST (audit item 27): before syncing, the rules folder updates itself; if it can't, it warns
and carries on.

1. Fetch origin/main and fast-forward the folder. Git never overwrites an unsaved edit in a fast-forward: when one is in
   the way it stops, and the edit stays.
2. If the folder still isn't exactly origin/main (another branch, extra commits, unsaved edits), warn, leave it alone and
   sync from a temporary clean copy of origin/main instead.
3. If GitHub can't be reached, warn and use the origin/main this script last fetched itself.
4. If even a clean copy can't be made (a full disk, say), `origin` isn't BigSimmo/ai-rules, or GitHub can't be reached and
   origin/main didn't come from this script, warn and leave every agent on the rules it already has.
5. To freeze rules delivery (during a trial, say), put a file called RULES-HOLD.txt in the main rules folder with the reason
   on its first line. Every sync, from any worktree, then says so and changes nothing. Delete the file to carry on.
   sync_delivery.py looks for it too (on_hold), so running that directly, the alignment check or release-rules.ps1 is no
   way past it. It does not cover `sync.sh --repos` (the pointer block in each repository) or the Cloud routes
   (post-merge-cloud-sync.ps1, sync-cloud-rules.ps1): those have no hold check.
"""
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from sync_delivery import on_hold

REF = 'refs/remotes/origin/main'
CHECKED = 'refs/rules-sync/main'  # the origin/main this script last fetched, after checking the address
LIMIT = 180  # seconds for one Git command
# The one place shared rules may come from. Tests replace this line in their own copy; there is no setting to change it.
ORIGIN = r'(https://([^/@?#\\\s]+@)?|ssh://git@|git@)github\.com[:/]BigSimmo/ai-rules(\.git)?/?'


GRACE = 5  # seconds a timed-out command gets to clean up before it is forced


def stop(child, windows, force):
    """End a command and everything it started. Never raises: the caller is already handling a failure.
    Windows has no gentle way for a command without a window, so there it is always forced."""
    try:
        if windows:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(child.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        else:
            os.killpg(child.pid, signal.SIGKILL if force else signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        pass


def limited(command, env=None, limit=None):
    """Run a command within a time limit, ending everything it started when the limit is reached."""
    windows = os.name == 'nt'
    # Files, not pipes: on Windows a program Git started can keep a pipe open, and the time limit would then never end.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, env=env,
                                 start_new_session=not windows)
        try:
            code = child.wait(limit or LIMIT)
        except BaseException:
            # Ask first, so Git can remove its lock files, then force whatever is still running.
            # Not on Windows: a command without a window ignores the request and would carry on for the whole wait.
            if not windows:
                stop(child, windows, force=False)
                try:
                    child.wait(GRACE)
                except subprocess.TimeoutExpired:
                    pass
            stop(child, windows, force=True)
            child.kill()
            child.wait(30)
            raise
        stdout.seek(0)
        stderr.seek(0)
        return subprocess.CompletedProcess(command, code, *(
            stream.read().decode('utf-8', 'replace').replace('\r\n', '\n') for stream in (stdout, stderr)))


def git(root, *args):
    command = ['git', '-C', str(root), *args]
    try:
        return limited(command, {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'})
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(command, 1, '', str(error))


def held(root):
    return on_hold(root, Path(os.environ.get('HOME', Path.home())))


def out(root, *args):
    done = git(root, *args)
    return done.stdout.strip() if done.returncode == 0 else ''


def warn(text):
    print(f'WARNING          {text}', flush=True)


def fetch(root):
    """Fetch origin/main. False when what this folder has isn't known to come from BigSimmo/ai-rules."""
    for attempt in range(4):
        done = git(root, 'fetch', '--quiet', 'origin', f'+refs/heads/main:{REF}')
        if done.returncode == 0:
            return git(root, 'update-ref', CHECKED, REF).returncode == 0
        if 'lock' not in done.stderr:
            break
        time.sleep(1 + attempt)  # another sync is updating the same record
    warn('could not fetch from GitHub, so these may not be the newest rules')
    return bool(out(root, 'rev-parse', '--verify', REF)) and out(root, 'rev-parse', REF) == out(root, 'rev-parse', CHECKED)


def unsaved(root):
    """Unsaved edits, including files Git was told to stop checking. None when Git can't say."""
    status = git(root, 'status', '--porcelain', '--untracked-files=no')  # the same test sync_delivery.py applies
    flags = git(root, 'ls-files', '-v')
    if status.returncode or flags.returncode:
        return None
    hidden = [f'?? {line[2:]} (hidden from Git)' for line in flags.stdout.splitlines()
              if line[:1] == 'S' or line[:1].islower()]
    return status.stdout.splitlines() + hidden


def update(root):
    """Return (tip, current): the newest origin/main known, and whether the folder is exactly that with no edits."""
    if not fetch(root):
        return '', False
    tip = out(root, 'rev-parse', '--verify', REF)
    if tip and out(root, 'rev-parse', '--abbrev-ref', 'HEAD') == 'main' and out(root, 'rev-parse', 'HEAD') != tip and not held(root):
        before = out(root, 'rev-parse', '--short', 'HEAD')
        # Both options override Git settings that could otherwise replace an ignored file or rewrite an unsaved edit.
        git(root, 'merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', '--quiet', tip)
        if out(root, 'rev-parse', 'HEAD') == tip:
            print(f'updated          rules folder {before} -> {tip[:8]}', flush=True)
    return tip, bool(tip) and unsaved(root) == [] and out(root, 'rev-parse', 'HEAD') == tip


def deliver(source, scope, tip, root):
    # The exact commit checked above, so main moving or the network dropping meanwhile can't stop the delivery. The
    # record of delivered skills stays in the real folder, where sync_delivery.py updates it under its own lock.
    env = {**os.environ, 'RULES_SYNC_TIP': tip, 'RULES_DELIVERY_STATE': str(root / 'skills-delivery-state.json')}
    code = subprocess.run([sys.executable, str(source / 'sync_delivery.py'), '--scope', scope], env=env).returncode
    # The Antigravity/Gemini CLI and Grok CLI hook copies, only after the main sync succeeded, so a failed sync never
    # leaves a half-applied install.
    if scope == 'all' and code == 0:
        reason = held(root)
        if reason:
            warn(f'rules updates are {reason}. The rules were delivered before the hold; the hook copies were not.')
            return 1
        code = subprocess.run([sys.executable, str(source / 'shared-feature-deploy.py'), '--repo-root', str(source),
                               '--feature', 'supermemory-hook', '--apply'], env=env).returncode
    return code


LEFTOVER_AGE = 3600  # seconds; a temporary copy this old belongs to a run that was killed, not one still going


def clear_leftovers(root):
    """Remove temporary copies left behind by a run that was killed. Never touches anything else.
    Not `git worktree prune`: that also forgets any worktree on a drive that isn't attached at the moment."""
    temp = Path(tempfile.gettempdir()).resolve()
    listed = out(root, 'worktree', 'list', '--porcelain')
    for line in listed.splitlines():
        if not line.startswith('worktree '):
            continue
        copy = Path(line[len('worktree '):]).resolve()
        holder = copy.parent
        if copy.name != 'ai-rules' or holder.parent != temp or not holder.name.startswith('rules-sync-'):
            continue
        try:
            if time.time() - holder.stat().st_mtime < LEFTOVER_AGE:
                continue
        except FileNotFoundError:
            pass  # the folder is gone and only Git's record is left, which the removal below clears
        except OSError:
            continue
        git(root, 'worktree', 'remove', '--force', str(copy))
        shutil.rmtree(holder, ignore_errors=True)


def nothing_delivered(why='could not make a clean copy of origin/main either'):
    warn(f'{why}, so nothing was delivered. Every agent keeps the rules it already has.')
    return 1  # sync.sh's code for "copies may differ": finished, but never reported as a delivery


def main(root, scope):
    reason = held(root)
    if reason:
        return nothing_delivered(f'rules updates are {reason}')
    if not re.fullmatch(ORIGIN, out(root, 'remote', 'get-url', 'origin'), re.IGNORECASE):
        return nothing_delivered('this folder is not linked to BigSimmo/ai-rules on GitHub')
    tip, current = update(root)
    reason = held(root)  # again: the fetch can take minutes
    if reason:
        return nothing_delivered(f'rules updates are {reason}')
    if current:
        return deliver(root, scope, tip, root)
    if not tip:
        return nothing_delivered('the rules this folder holds could not be confirmed as BigSimmo/ai-rules')
    if out(root, 'rev-parse', 'HEAD') == tip:
        warn(f'{root} is up to date but has unsaved edits, which were left alone.')
    else:
        warn(f'{root} could not be brought up to date (another branch, extra commits or unsaved edits). It was left alone.')
    for line in (unsaved(root) or [])[:20]:
        warn(f'  unsaved edit: {line}')
    try:
        holder = Path(tempfile.mkdtemp(prefix='rules-sync-'))
    except OSError:
        return nothing_delivered()
    copy = holder / 'ai-rules'
    clear_leftovers(root)
    try:
        if git(root, 'worktree', 'add', '--detach', '--quiet', str(copy), tip).returncode:
            return nothing_delivered()
        warn('syncing from a clean temporary copy of origin/main instead')
        os.environ.setdefault('RULES_WATCH_PROPOSALS', str(root / 'proposals'))
        return deliver(copy, scope, tip, root)
    finally:
        git(root, 'worktree', 'remove', '--force', str(copy))
        shutil.rmtree(holder, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main(Path(__file__).resolve().parent, sys.argv[1] if len(sys.argv) > 1 else 'all'))
