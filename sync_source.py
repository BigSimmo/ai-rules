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

REF = 'refs/remotes/origin/main'


def git(root, *args):
    command = ['git', '-C', str(root), *args]
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180,
                              env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'})
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(command, 1, '', str(error))


def out(root, *args):
    done = git(root, *args)
    return done.stdout.strip() if done.returncode == 0 else ''


def warn(text):
    print(f'WARNING          {text}', flush=True)


def update(root):
    """Return (tip, current): the newest origin/main known, and whether the folder is exactly that with no edits."""
    if git(root, 'fetch', '--quiet', 'origin', f'+refs/heads/main:{REF}').returncode:
        warn('could not fetch from GitHub, so these may not be the newest rules')
    tip = out(root, 'rev-parse', '--verify', REF)
    if tip and out(root, 'rev-parse', '--abbrev-ref', 'HEAD') == 'main' and out(root, 'rev-parse', 'HEAD') != tip:
        before = out(root, 'rev-parse', '--short', 'HEAD')
        # Both options override Git settings that could otherwise replace an ignored file or rewrite an unsaved edit.
        git(root, 'merge', '--ff-only', '--no-autostash', '--no-overwrite-ignore', '--quiet', tip)
        if out(root, 'rev-parse', 'HEAD') == tip:
            print(f'updated          rules folder {before} -> {tip[:8]}', flush=True)
    status = git(root, 'status', '--porcelain', '--untracked-files=no')  # the same test sync_delivery.py applies
    clean = status.returncode == 0 and not status.stdout.strip()
    return tip, bool(tip) and clean and out(root, 'rev-parse', 'HEAD') == tip


def deliver(source, scope, tip, root):
    # The exact commit checked above, so main moving or the network dropping meanwhile can't stop the delivery. The
    # record of delivered skills stays in the real folder, where sync_delivery.py updates it under its own lock.
    env = {**os.environ, 'RULES_SYNC_TIP': tip, 'RULES_DELIVERY_STATE': str(root / 'skills-delivery-state.json')}
    code = subprocess.run([sys.executable, str(source / 'sync_delivery.py'), '--scope', scope], env=env).returncode
    # The Antigravity/Gemini CLI and Grok CLI hook copies, only after the main sync succeeded, so a failed sync never
    # leaves a half-applied install.
    if scope == 'all' and code == 0:
        code = subprocess.run([sys.executable, str(source / 'shared-feature-deploy.py'), '--repo-root', str(source),
                               '--feature', 'supermemory-hook', '--apply'], env=env).returncode
    return code


def nothing_delivered():
    warn('could not make a clean copy of origin/main either, so nothing was delivered. '
         'Every agent keeps the rules it already has.')
    return 1  # sync.sh's code for "copies may differ": finished, but never reported as a delivery


def main(root, scope):
    tip, current = update(root)
    if current:
        return deliver(root, scope, tip, root)
    warn(f'{root} could not be brought up to date (another branch, extra commits or unsaved edits). It was left alone.')
    for line in out(root, 'status', '--short', '--untracked-files=no').splitlines()[:20]:
        warn(f'  unsaved edit: {line}')
    try:
        holder = Path(tempfile.mkdtemp(prefix='rules-sync-'))
    except OSError:
        return nothing_delivered()
    copy = holder / 'ai-rules'
    try:
        if git(root, 'worktree', 'add', '--detach', '--quiet', str(copy), tip or REF).returncode:
            return nothing_delivered()
        warn('syncing from a clean temporary copy of origin/main instead')
        os.environ.setdefault('RULES_WATCH_PROPOSALS', str(root / 'proposals'))
        return deliver(copy, scope, tip, root)
    finally:
        git(root, 'worktree', 'remove', '--force', str(copy))
        shutil.rmtree(holder, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main(Path(__file__).resolve().parent, sys.argv[1] if len(sys.argv) > 1 else 'all'))
