#!/usr/bin/env node
// G4 (Josh, 19 Dec 2026): before a work folder, branch or uncommitted change is removed, save a copy first,
// then carry on. This file is both the one-line save command and the library the deletion guard
// (protect-ward-flow.mjs) uses to decide whether a fresh save exists.
//
//   node save-before-delete.mjs <repo-or-worktree-folder>      # saves, prints the bundle path, exit 0
//
// What a save is: a `git bundle` holding every local branch, every remote-tracking ref, HEAD and a snapshot
// commit of the whole working tree (tracked changes plus untracked, non-ignored files) in
// <Backups>/claude-work/autosave/<repo-key>/, with a small .json marker beside it. The guard never writes
// a save itself and never pushes: it only READS markers, so a hook can not publish anything by accident.
// The guard allows a branch delete, discard or worktree removal only when a fresh marker matches what would
// be lost; otherwise it keeps today's block and names this command.
//
// Off switch: HARDSTOPS_NO_AUTOSAVE=1 (or HARDSTOPS_STRICT=1) makes the guard ignore saves and block as before.
// Limits: WARD_AUTOSAVE_DIR overrides the save folder; WARD_AUTOSAVE_MAX_AGE_MIN (default 1440) is how long a save counts.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const SAVE_SCRIPT = fileURLToPath(import.meta.url);

export const autosaveEnabled = () => process.env.HARDSTOPS_NO_AUTOSAVE !== '1' && process.env.HARDSTOPS_STRICT !== '1';
const maxAgeMs = () => (Number(process.env.WARD_AUTOSAVE_MAX_AGE_MIN) > 0 ? Number(process.env.WARD_AUTOSAVE_MAX_AGE_MIN) : 1440) * 60_000;
const saveRoot = () => process.env.WARD_AUTOSAVE_DIR || path.join(homedir(), 'Backups', 'claude-work', 'autosave');

const GIT_ENV = { ...process.env, GIT_OPTIONAL_LOCKS: '0', GIT_TERMINAL_PROMPT: '0', LC_ALL: 'C' };
function git(dir, args, { env = {}, timeout = 60_000 } = {}) {
  try {
    return execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout, maxBuffer: 64_000_000, env: { ...GIT_ENV, ...env } }).trim();
  } catch { return null; }
}

function repoInfo(dir) {
  if (!dir) return null;
  const top = git(dir, ['rev-parse', '--show-toplevel']);
  const common = git(dir, ['rev-parse', '--path-format=absolute', '--git-common-dir']);
  if (!top || !common) return null;
  let realCommon = common;
  try { realCommon = realpathSync(common); } catch {}
  const key = createHash('sha256').update(realCommon.replaceAll('\\', '/').toLowerCase()).digest('hex').slice(0, 12);
  const name = path.basename(path.dirname(realCommon)) || 'repo';
  return { top, common: realCommon, folder: path.join(saveRoot(), `${name.replace(/[^\w.-]/g, '_')}-${key}`) };
}

// Tree id of the whole working copy (tracked changes + untracked, non-ignored files) via a throwaway index.
// Writes tree objects only; never touches the real index, HEAD or the working files.
export function workingTree(dir) {
  const info = repoInfo(dir);
  if (!info) return null;
  const tmp = mkdtempSync(path.join(tmpdir(), 'autosave-idx-'));
  try {
    const env = { GIT_INDEX_FILE: path.join(tmp, 'index') };
    const hasHead = git(info.top, ['rev-parse', '--verify', '--quiet', 'HEAD']) !== null;
    if (hasHead && git(info.top, ['read-tree', 'HEAD'], { env }) === null) return null;
    if (git(info.top, ['add', '-A'], { env }) === null) return null;
    return git(info.top, ['write-tree'], { env });
  } finally { rmSync(tmp, { recursive: true, force: true }); }
}

// Tree id of the staged changes (the real index), read from a copy so the real index is never rewritten.
// null when the index cannot be written as a tree (for example an unfinished merge), so no save counts.
export function indexTree(dir) {
  const info = repoInfo(dir);
  if (!info) return null;
  const real = git(info.top, ['rev-parse', '--path-format=absolute', '--git-path', 'index']);
  if (!real) return null;
  const tmp = mkdtempSync(path.join(tmpdir(), 'autosave-idx-'));
  try {
    const copy = path.join(tmp, 'index');
    if (existsSync(real)) writeFileSync(copy, readFileSync(real));
    return git(info.top, ['write-tree'], { env: { GIT_INDEX_FILE: copy } });
  } finally { rmSync(tmp, { recursive: true, force: true }); }
}

function listHeads(bundle, dir) {
  const out = git(dir, ['bundle', 'list-heads', bundle]);
  if (out === null) return null;
  return out.split(/\r?\n/).filter(Boolean).map(l => l.split(/\s+/)[0]);
}

function freshMarkers(dir) {
  const info = repoInfo(dir);
  if (!info || !existsSync(info.folder)) return [];
  const found = [];
  for (const f of readdirSync(info.folder)) {
    if (!f.endsWith('.json')) continue;
    try {
      const m = JSON.parse(readFileSync(path.join(info.folder, f), 'utf8'));
      if (m?.v !== 1 || !m.bundle || Date.now() - m.savedAt > maxAgeMs() || m.savedAt - Date.now() > 60_000) continue;
      const heads = listHeads(m.bundle, info.top); // proves the bundle still exists and is a real bundle
      if (!heads || !heads.includes(m.snapshotCommit)) continue;
      found.push({ ...m, heads });
    } catch {}
  }
  return found;
}

/** True when a fresh save already holds every one of these commit ids. */
export function commitsSaved(dir, shas) {
  if (!autosaveEnabled() || !shas?.length) return false;
  const markers = freshMarkers(dir);
  return shas.every(sha => /^[0-9a-f]{40}$/.test(sha) && markers.some(m => m.heads.includes(sha)));
}

/** True when a fresh save holds exactly the current working copy and its HEAD. */
export function workingCopySaved(dir) {
  if (!autosaveEnabled()) return false;
  const tree = workingTree(dir);
  if (!tree) return false;
  const staged = indexTree(dir);
  if (!staged) return false;
  const head = git(dir, ['rev-parse', '--verify', '--quiet', 'HEAD']);
  return freshMarkers(dir).some(m => m.tree === tree && m.indexTree === staged && (m.head ?? null) === (head ?? null));
}

// Ignored folders that a build or install recreates; anything else ignored (.env, local notes, data) is not in a
// save, so removing the whole folder stays blocked while it exists.
const REGENERABLE_IGNORED = /(?:^|\/)(?:node_modules|\.next|\.turbo|\.cache|dist|build|out|coverage|target|__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|\.venv|venv|\.tox|\.gradle)(?:\/|$)/;

/** Ignored files a save does not hold and a rebuild would not bring back. null when git cannot list them. */
export function unsavedIgnoredFiles(dir) {
  const out = git(dir, ['ls-files', '--others', '--ignored', '--exclude-standard', '--directory', '-z']);
  if (out === null) return null;
  return out.split('\0').filter(Boolean).map(f => f.replace(/\/+$/, '')).filter(f => !REGENERABLE_IGNORED.test(f));
}

/** Nested git repositories (populated submodules or embedded repos) inside the checkout. A save records only their
 *  gitlink, not their commits or files, so their presence keeps whole-folder removal blocked (Codex, PR 721).
 *  null when git cannot list them. */
export function nestedRepositories(dir) {
  const staged = git(dir, ['ls-files', '-s', '-z']);
  const others = git(dir, ['ls-files', '--others', '--exclude-standard', '-z']); // an embedded repo is listed as 'path/'
  if (staged === null || others === null) return null;
  const top = git(dir, ['rev-parse', '--show-toplevel']) ?? dir;
  const links = staged.split('\0').filter(l => l.startsWith('160000 ')).map(l => l.split('\t')[1]).filter(Boolean);
  const dirs = others.split('\0').filter(f => f.endsWith('/')).map(f => f.replace(/\/+$/, ''));
  return [...links, ...dirs].filter(rel => existsSync(path.join(top, rel, '.git')));
}

/** True when a whole worktree folder can go: its working copy is saved, nothing ignored would be lost, and it
 *  holds no nested repository a save cannot hold. */
export function worktreeRemovalSaved(dir) {
  if (!workingCopySaved(dir)) return false;
  const ignored = unsavedIgnoredFiles(dir);
  if (ignored === null || ignored.length !== 0) return false;
  const nested = nestedRepositories(dir);
  return nested !== null && nested.length === 0;
}

/** True when the whole checkout (every local branch and the working copy) is saved or already on a remote,
 *  and no ignored file a save cannot hold would be lost. */
export function checkoutSaved(dir) {
  if (!worktreeRemovalSaved(dir)) return false;
  const heads = git(dir, ['for-each-ref', '--format=%(objectname) %(refname)', 'refs/heads']);
  if (heads === null) return false;
  const tips = heads.split(/\r?\n/).filter(Boolean).map(l => l.split(' ')[0]);
  const head = git(dir, ['rev-parse', '--verify', '--quiet', 'HEAD']);
  if (head) tips.push(head);
  return tips.every(sha => commitsSaved(dir, [sha]) ||
    git(dir, ['rev-list', '--count', sha, '--not', '--remotes']) === '0');
}

export function saveCommand(dir) {
  return `node "${SAVE_SCRIPT}" "${String(dir ?? '.').replaceAll('"', '')}"`;
}

/** Make the save. Returns { ok, bundle, marker } or { ok:false, error }. */
export function saveCheckout(dir) {
  const info = repoInfo(dir);
  if (!info) return { ok: false, error: 'not a git repository' };
  const tree = workingTree(info.top);
  if (!tree) return { ok: false, error: 'could not snapshot the working copy' };
  const staged = indexTree(info.top);
  if (!staged) return { ok: false, error: 'could not snapshot the staged changes (finish or abort any merge first)' };
  const head = git(info.top, ['rev-parse', '--verify', '--quiet', 'HEAD']);
  const ident = { GIT_AUTHOR_NAME: 'autosave', GIT_AUTHOR_EMAIL: 'autosave@invalid', GIT_COMMITTER_NAME: 'autosave', GIT_COMMITTER_EMAIL: 'autosave@invalid' };
  // The staged version is kept as its own commit (second parent of the snapshot), so a file staged at one
  // version and edited again on disk can be restored at both versions.
  const indexCommit = git(info.top, ['commit-tree', staged, ...(head ? ['-p', head] : []), '-m', 'autosave staged changes'], { env: ident });
  if (!indexCommit) return { ok: false, error: 'could not record the staged changes' };
  const commit = git(info.top, ['commit-tree', tree, ...(head ? ['-p', head] : []), '-p', indexCommit, '-m', 'autosave snapshot'], { env: ident });
  if (!commit) return { ok: false, error: 'could not create the snapshot commit' };
  const ref = `refs/autosave/snap-${tree.slice(0, 12)}`;
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  mkdirSync(info.folder, { recursive: true });
  const bundle = path.join(info.folder, `${stamp}-${tree.slice(0, 8)}.bundle`);
  if (git(info.top, ['update-ref', ref, commit]) === null) return { ok: false, error: 'could not record the snapshot ref' };
  try {
    const refs = ['--branches', '--remotes', ref];
    if (head) refs.push('HEAD');
    if (git(info.top, ['bundle', 'create', bundle, ...refs], { timeout: 300_000 }) === null) return { ok: false, error: 'git bundle failed' };
  } finally { git(info.top, ['update-ref', '-d', ref]); }
  const marker = bundle.replace(/\.bundle$/, '.json');
  writeFileSync(marker, JSON.stringify({ v: 1, savedAt: Date.now(), top: info.top, head: head ?? null, tree, indexTree: staged, indexCommit, snapshotCommit: commit, bundle }, null, 2));
  if (!listHeads(bundle, info.top)?.includes(commit)) return { ok: false, error: 'the saved bundle did not verify' };
  return { ok: true, bundle, marker };
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(SAVE_SCRIPT)) {
  const dir = path.resolve(process.argv[2] || '.');
  if (!existsSync(dir) || !statSync(dir).isDirectory()) { console.error(`save-before-delete: not a folder: ${dir}`); process.exit(2); }
  const r = saveCheckout(dir);
  if (!r.ok) { console.error(`save-before-delete FAILED: ${r.error}. Ask the user before removing anything.`); process.exit(1); }
  console.log(`saved: ${r.bundle}\nRe-run the removal now; the guard accepts this save for ${Math.round(maxAgeMs() / 60000)} minutes while nothing new is added.`);
}
