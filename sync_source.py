#!/usr/bin/env python3
"""Bring this rules folder up to date, then run the sync. Called by sync.sh; never refuses to run.

Josh, 24 Dec 2026 20:57 AWST (audit item 27): before syncing, the rules folder updates itself; if it can't, it warns
and carries on.

1. Fetch origin/main and fast-forward the folder. Git never overwrites an unsaved edit in a fast-forward: when one is in
   the way it stops, and the edit stays.
2. If the folder still isn't exactly origin/main (another branch, extra commits, unsaved edits), warn, leave it alone and
   sync from a temporary clean copy of origin/main instead.
3. If GitHub can't be reached, warn and use the newest origin/main this folder already has.
4. If even a clean copy can't be made (a full disk, say), warn and leave every agent on the rules it already has.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

STATE = 'skills-delivery-state.json'  # untracked record of delivered skills; lives in the real folder
REF = 'refs/remotes/origin/main'


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                          errors='replace', timeout=180,
                          env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'})


def out(root, *args):
    done = git(root, *args)
    return done.stdout.strip() if done.returncode == 0 else ''


def warn(text):
    print(f'WARNING          {text}', flush=True)


def update(root):
    """Return (online, current): origin/main was fetched, and the folder is exactly origin/main with no edits."""
    try:
        online = git(root, 'fetch', '--quiet', 'origin', f'+refs/heads/main:{REF}').returncode == 0
    except (OSError, subprocess.SubprocessError):
        online = False
    if not online:
        warn('could not reach GitHub, so these may not be the newest rules')
    tip = out(root, 'rev-parse', '--verify', REF)
    if tip and out(root, 'rev-parse', '--abbrev-ref', 'HEAD') == 'main' and out(root, 'rev-parse', 'HEAD') != tip:
        before = out(root, 'rev-parse', '--short', 'HEAD')
        if git(root, 'merge', '--ff-only', '--quiet', tip).returncode == 0 and out(root, 'rev-parse', 'HEAD') == tip:
            print(f'updated          rules folder {before} -> {tip[:8]}', flush=True)
    current = bool(tip) and out(root, 'rev-parse', 'HEAD') == tip \
        and git(root, 'diff', '--quiet', 'HEAD', '--').returncode == 0
    return online, current


def deliver(source, scope, online):
    env = dict(os.environ)
    if not online:
        env['RULES_SYNC_OFFLINE'] = '1'
    code = subprocess.run([sys.executable, str(source / 'sync_delivery.py'), '--scope', scope], env=env).returncode
    # The Antigravity/Gemini CLI and Grok CLI hook copies, only after the main sync succeeded, so a failed sync never
    # leaves a half-applied install.
    if scope == 'all' and code == 0:
        code = subprocess.run([sys.executable, str(source / 'shared-feature-deploy.py'), '--repo-root', str(source),
                               '--feature', 'supermemory-hook', '--apply'], env=env).returncode
    return code


def main(root, scope):
    online, current = update(root)
    if current:
        return deliver(root, scope, online)
    warn(f'{root} could not be brought up to date (another branch, extra commits or unsaved edits). It was left alone.')
    for line in out(root, 'status', '--short', '--untracked-files=no').splitlines()[:20]:
        warn(f'  unsaved edit: {line}')
    holder = Path(tempfile.mkdtemp(prefix='rules-sync-'))
    copy = holder / 'ai-rules'
    try:
        if git(root, 'worktree', 'add', '--detach', '--quiet', str(copy), REF).returncode:
            warn('could not make a clean copy of origin/main either, so nothing was delivered. '
                 'Every agent keeps the rules it already has.')
            return 1  # sync.sh's code for "copies may differ": finished, but never reported as a delivery
        warn('syncing from a clean temporary copy of origin/main instead')
        if (root / STATE).exists():
            shutil.copy2(root / STATE, copy / STATE)
        os.environ.setdefault('RULES_WATCH_PROPOSALS', str(root / 'proposals'))
        code = deliver(copy, scope, online)
        if (copy / STATE).exists():
            pending = root / (STATE + '.tmp')
            shutil.copy2(copy / STATE, pending)
            os.replace(pending, root / STATE)
        return code
    finally:
        git(root, 'worktree', 'remove', '--force', str(copy))
        shutil.rmtree(holder, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main(Path(__file__).resolve().parent, sys.argv[1] if len(sys.argv) > 1 else 'all'))
