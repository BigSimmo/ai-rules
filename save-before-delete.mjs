#!/usr/bin/env node
// G4 (Josh, 19 Dec 2026): before a work folder, branch or uncommitted change is removed, save a copy first,
// then carry on. This file is both the one-line save command and the library the deletion guard
// (protect-ward-flow.mjs) uses to decide whether a fresh save exists.
//
//   node save-before-delete.mjs <repo-or-worktree-folder>      # saves, prints the bundle path, exit 0
//
// What a save is: a `git bundle` holding every ref (branches, tags, remote-tracking, notes, custom), HEAD, every stash
// entry, the HEAD of every linked worktree, the commits an unfinished rebase or merge keeps aside, and a snapshot commit of
// the whole working tree (tracked changes plus untracked, non-ignored files) in <Backups>/claude-work/autosave/<repo-key>/,
// with a small .json marker beside it. Git LFS files are copied to lfs/ in the same folder. Every bundle is restored into
// a throwaway repository before it counts. The guard never writes a save itself and never pushes: it only READS markers,
// so a hook can not publish anything by accident. The guard allows a branch delete, discard or worktree removal only when
// a fresh marker matches what would be lost; otherwise it keeps today's block and names this command.
// What a save can not hold (nested repositories, submodule stores, ignored files, another worktree's staged changes) keeps
// a whole-folder delete refused; unsavedWork() says what it is and the one command that clears it.
// Never saved and never reported: commits only the reflog or ORIG_HEAD knows, .git/config, .git/hooks, and the original
// text of a file that a clean filter (other than LFS) rewrites.
//
// Off switch: HARDSTOPS_NO_AUTOSAVE=1 (or HARDSTOPS_STRICT=1) makes the guard ignore saves and block as before.
// Limits: WARD_AUTOSAVE_DIR overrides the save folder; WARD_AUTOSAVE_MAX_AGE_MIN (default 1440) is how long a save counts.
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const SAVE_SCRIPT = fileURLToPath(import.meta.url);

export const autosaveEnabled = () => process.env.HARDSTOPS_NO_AUTOSAVE !== '1' && process.env.HARDSTOPS_STRICT !== '1';
const maxAgeMs = () => (Number(process.env.WARD_AUTOSAVE_MAX_AGE_MIN) > 0 ? Number(process.env.WARD_AUTOSAVE_MAX_AGE_MIN) : 1440) * 60_000;
const saveRoot = () => process.env.WARD_AUTOSAVE_DIR || path.join(homedir(), 'Backups', 'claude-work', 'autosave');

// Variables that would make `git -C <dir>` answer about some other repository are dropped, and replaced or grafted history
// is ignored, so a walk sees the real commits.
const GIT_ENV = { ...process.env, GIT_OPTIONAL_LOCKS: '0', GIT_TERMINAL_PROMPT: '0', GIT_NO_REPLACE_OBJECTS: '1', LC_ALL: 'C' };
for (const name of ['GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE', 'GIT_SHALLOW_FILE', 'GIT_GRAFT_FILE']) delete GIT_ENV[name];
// One check gets this long in total. After that every git call answers null, which refuses.
const CHECK_BUDGET_MS = 20_000;
let deadline = Infinity;
function withinBudget(check) {
  if (deadline !== Infinity) return check();
  deadline = Date.now() + CHECK_BUDGET_MS;
  try { return check(); } finally { deadline = Infinity; }
}
/** Output of one git command, or null when it failed, ran out of time or reported a ref it could not read. */
function git(dir, args, { env = {}, timeout = 60_000, input } = {}) {
  const left = Math.min(timeout, deadline - Date.now());
  if (left <= 0) return null;
  const r = spawnSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: [input === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'], input, timeout: left, maxBuffer: 64_000_000, windowsHide: true, env: { ...GIT_ENV, ...env } });
  if (r.error || r.status !== 0 || /^warning: ignoring (?:broken|ref with)/m.test(r.stderr)) return null;
  return r.stdout.trimEnd();
}
const real = p => { try { return realpathSync(p); } catch { return path.resolve(p); } };
const inside = (child, parent) => {
  const rel = path.relative(real(parent), real(child));
  return rel === '' || (!path.isAbsolute(rel) && rel.split(path.sep)[0] !== '..');
};

function repoInfo(dir) {
  if (!dir) return null;
  const top = git(dir, ['rev-parse', '--show-toplevel']);
  const common = git(dir, ['rev-parse', '--path-format=absolute', '--git-common-dir']);
  const gitDir = git(dir, ['rev-parse', '--absolute-git-dir']);
  if (!top || !common || !gitDir) return null;
  const realCommon = real(common);
  const key = createHash('sha256').update(realCommon.replaceAll('\\', '/').toLowerCase()).digest('hex').slice(0, 12);
  const name = path.basename(path.dirname(realCommon)) || 'repo';
  return { top, gitDir: real(gitDir), common: realCommon, folder: path.join(saveRoot(), `${name.replace(/[^\w.-]/g, '_')}-${key}`) };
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
    // Sparse checkout is off here, so an edited file outside the sparse folders is not skipped.
    const full = ['-c', 'core.sparseCheckout=false'];
    if (hasHead && git(info.top, [...full, 'read-tree', 'HEAD'], { env }) === null) return null;
    if (git(info.top, [...full, 'add', '-A'], { env }) === null) return null;
    // `add -A` skips an ignored file that was force-added but never committed, so those are added by name.
    const forced = git(info.top, ['ls-files', '--cached', '--ignored', '--exclude-standard', '-z']);
    if (forced === null) return null;
    if (forced && git(info.top, [...full, 'update-index', '--add', '--remove', '-z', '--stdin'], { env, input: forced }) === null) return null;
    return git(info.top, ['write-tree'], { env });
  } finally { rmSync(tmp, { recursive: true, force: true }); }
}

// Tree id of the staged changes (the real index), read from a copy so the real index is never rewritten.
// null when the index cannot be written as a tree (for example an unfinished merge), so no save counts.
export function indexTree(dir) {
  const info = repoInfo(dir);
  return info && stagedTree(info.top, info.gitDir);
}
/** The same for any worktree of the repository, named by its git folder (its own folder may be gone). */
function stagedTree(dir, gitDir) {
  const index = path.join(gitDir, 'index');
  const tmp = mkdtempSync(path.join(tmpdir(), 'autosave-idx-'));
  try {
    const copy = path.join(tmp, 'index');
    if (existsSync(index)) writeFileSync(copy, readFileSync(index));
    return git(dir, ['write-tree'], { env: { GIT_DIR: gitDir, GIT_INDEX_FILE: copy } });
  } catch { return null; } finally { rmSync(tmp, { recursive: true, force: true }); }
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
  // Newest first (names start with the time); a cap keeps the number of git calls bounded.
  for (const f of readdirSync(info.folder).filter(f => f.endsWith('.json')).sort().reverse().slice(0, 100)) {
    try {
      const m = JSON.parse(readFileSync(path.join(info.folder, f), 'utf8'));
      // v 2: restored once when it was made. Older saves were never proven and do not count.
      if (m?.v !== 2 || !m.bundle || Date.now() - m.savedAt > maxAgeMs() || m.savedAt - Date.now() > 60_000) continue;
      if (statSync(m.bundle).size !== m.bundleSize || inside(m.bundle, info.top)) continue; // cut short, or deleted with the folder
      const heads = listHeads(m.bundle, info.top); // proves the bundle still exists and is a real bundle
      if (!heads || !heads.includes(m.snapshotCommit)) continue;
      found.push({ ...m, heads });
    } catch {}
  }
  return found;
}

const SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
// Files in a git folder where an unfinished rebase, merge, cherry-pick or revert keeps commits that no ref names.
const ASIDE = ['rebase-merge/autostash', 'rebase-apply/autostash', 'MERGE_AUTOSTASH', 'rebase-merge/orig-head', 'rebase-apply/orig-head', 'MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD'];
const listDir = p => { try { return readdirSync(p); } catch (e) { if (e.code === 'ENOENT') return []; throw e; } };
/** The main git folder and the one of every linked worktree, also when the worktree's own folder is gone. */
const gitDirs = common => [common, ...listDir(path.join(common, 'worktrees')).map(name => path.join(common, 'worktrees', name))];

/** What deleting a repository destroys. `named` is what a ref or HEAD in `dir` names; `loose` is what needs a temporary ref
 *  to be saved: stash entries, linked-worktree HEADs, commits set aside by an unfinished rebase or merge, and the private
 *  refs of each worktree. `whole` lists the objects that must be in a save by themselves because a commit walk can not
 *  vouch for them (annotated tags, tags on a file or tree). `own` is the part of `loose` that belongs to this worktree
 *  only and goes when its folder does. null when anything can not be read. */
export function refTips(dir) {
  try {
    const info = repoInfo(dir);
    if (!info) return null;
    const list = (args, env) => {
      const out = git(dir, ['for-each-ref', '--format=%(objectname) %(objecttype) %(refname)', ...args], { env });
      return out === null ? null : out.split(/\r?\n/).filter(Boolean).map(l => l.split(' '));
    };
    const refs = list([]);
    const worktrees = git(dir, ['worktree', 'list', '--porcelain']);
    const stashes = refs?.some(r => r[2] === 'refs/stash') ? git(dir, ['stash', 'list', '--format=%H']) : '';
    const head = git(dir, ['rev-parse', '--verify', '--quiet', 'HEAD']);
    if (refs === null || worktrees === null || stashes === null) return null;
    const loose = [...stashes.split(/\r?\n/).filter(Boolean),
      ...worktrees.split(/\r?\n/).filter(l => l.startsWith('HEAD ')).map(l => l.slice(5)).filter(sha => !/^0+$/.test(sha))];
    const all = [...refs], own = [];
    for (const gitDir of gitDirs(info.common)) {
      const before = loose.length;
      for (const file of ASIDE) {
        const p = path.join(gitDir, file);
        if (existsSync(p)) loose.push(...readFileSync(p, 'utf8').split(/\s+/).filter(Boolean));
      }
      // A worktree's private refs are only listed from its own git folder.
      const kinds = ['bisect', 'worktree', 'rewritten'];
      if (existsSync(path.join(gitDir, 'reftable')) || kinds.some(k => listDir(path.join(gitDir, 'refs', k)).length)) {
        const priv = list(kinds.map(k => `refs/${k}`), { GIT_DIR: gitDir });
        if (priv === null) return null;
        all.push(...priv); loose.push(...priv.map(r => r[0]));
      }
      if (gitDir === info.gitDir) own.push(...loose.slice(before));
    }
    const named = [...refs.map(r => r[0]), ...(head ? [head] : [])];
    if (![...named, ...loose].every(sha => SHA.test(sha))) return null;
    return { named: [...new Set(named)], loose: [...new Set(loose)], own, whole: [...new Set(all.filter(r => r[1] !== 'commit').map(r => r[0]))] };
  } catch { return null; }
}

/** True when a fresh save already holds every one of these commit ids. */
export function commitsSaved(dir, shas) {
  if (!autosaveEnabled() || !shas?.length) return false;
  const saved = new Set(freshMarkers(dir).flatMap(m => m.heads));
  return shas.every(sha => SHA.test(sha) && saved.has(sha));
}

/** True when a fresh save holds exactly the current working copy and its HEAD. */
export function workingCopySaved(dir, markers = null) {
  if (!autosaveEnabled()) return false;
  const tree = workingTree(dir);
  if (!tree) return false;
  const staged = indexTree(dir);
  if (!staged) return false;
  const head = git(dir, ['rev-parse', '--verify', '--quiet', 'HEAD']);
  return (markers ?? freshMarkers(dir)).some(m => m.tree === tree && m.indexTree === staged && (m.head ?? null) === (head ?? null));
}

// Ignored folders. Installs and caches are rebuildable by name. out, build, dist, target and coverage are common names for
// hand-made folders too, so they are rebuildable only when proven: the build tool's config sits beside the folder and
// every file in it looks like build output. Anything else ignored (.env, local notes, data) is not in a save, so removing
// the whole folder stays blocked while it exists.
const ALWAYS_REBUILT = new Set(['node_modules', '.next', '.turbo', '.cache', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.venv', 'venv', '.tox', '.gradle']);
// Single ignored files that a build rewrites by name.
const REBUILT_FILE = /^[^/]+\.tsbuildinfo$/;
// Plain `git worktree remove` only: leftovers a build, lint or test run writes again. A forced or whole-folder removal
// still needs these cleared, because the save it relies on does not hold them.
const PLAIN_LEFTOVER_FILE = /^(?:next-env\.d\.ts|\.(?:eslint|stylelint|prettier)cache|\.DS_Store|Thumbs\.db|desktop\.ini|\.coverage|\.rules-sync-lock|\.rule-ledger\.jsonl\.lock|.+\.(?:log|py[co]))$/;
const PLAIN_LEFTOVER_FOLDERS = new Set(['test-results', 'playwright-report', 'blob-report', '.playwright-mcp', 'coverage', '.nyc_output', '.parcel-cache', '.vite', '.swc', '.hypothesis', '.nox', '.eggs']);
const PLAIN_LEFTOVER_PATH = /(?:^|\/)supabase\/\.temp$/;
// Written again by every verify:ci run. Anything else in .local is hand-made or unknown.
const CI_STAMP = '.local/verify-ci-stamp.json';
const ENV_FILE = /^\.env/i;
const BUILD_CONFIG = {
  out: /^(?:package\.json|tsconfig[\w.-]*\.json|next\.config\.[cm]?[jt]s)$/,
  dist: /^(?:package\.json|tsconfig[\w.-]*\.json|(?:vite|webpack|rollup)\.config\.[cm]?[jt]s|pyproject\.toml|setup\.py)$/,
  build: /^(?:package\.json|tsconfig[\w.-]*\.json|(?:vite|webpack|rollup)\.config\.[cm]?[jt]s|pyproject\.toml|setup\.py|CMakeLists\.txt|build\.gradle(?:\.kts)?)$/,
  target: /^(?:Cargo\.toml|pom\.xml|build\.sbt)$/,
  coverage: /^(?:package\.json|(?:jest|vitest)\.config\.[cm]?[jt]s|pyproject\.toml|\.coveragerc|\.nycrc(?:\.json)?)$/,
};
// Only listed kinds of file pass; an unknown one (.md, .docx, .pdf, .csv, .xlsx, .txt, .ipynb, ...) is taken to be hand-made.
// "Code" output shows a tool made the folder; "asset" output may sit beside it but proves nothing alone.
const CODE_OUTPUT = /(?:\.(?:[cm]?js|css|html?|map|wasm|class|jar|war|o|obj|a|lib|so|dll|dylib|exe|pdb|rlib|rmeta|d|pyc|pyo|whl|tar|tgz|info|tsbuildinfo)|\.d\.[cm]?ts|^coverage-final\.json|^clover\.xml|^CACHEDIR\.TAG)$/;
const ASSET_OUTPUT = /(?:\.(?:json|xml|svg|png|jpe?g|gif|webp|avif|ico|woff2?|ttf|eot|lock|timestamp|cmake|lst|properties|mf)|\.LICENSE\.txt|^(?:\.gitignore|\.buildinfo|\.nojekyll|\.DS_Store|robots\.txt|CMakeCache\.txt|CMakeLists\.txt|TargetDirectories\.txt|install_manifest\.txt|PKG-INFO)|^(?:licen[cs]e|notice|readme|copying|third[-_]?party[-_]?(?:notices|licen[cs]es))(?:\.(?:md|txt))?)$/i;
/** 'code', 'asset' or null (not build output) for the file `rel` of a `kind` folder. */
function outputKind(kind, rel) {
  const name = path.posix.basename(rel).replace(/\.(?:gz|br)$/, ''); // data.csv.gz is judged as data.csv
  if (CODE_OUTPUT.test(name)) return 'code';
  if (ASSET_OUTPUT.test(name)) return 'asset';
  if (/\.egg-info\/(?:SOURCES|dependency_links|requires|top_level|entry_points)\.txt$/.test(rel)) return 'asset';
  if (kind === 'build' && /(?:^|\/)build\/lib[^/]*\/.*\.py$/.test(rel)) return 'code';
  // Cargo leaves binaries and fingerprints without an extension.
  if (kind === 'target' && (!name.includes('.') || name.endsWith('.rs') || name === '.cargo-lock')) return 'asset';
  return null;
}

/** Everything git ignores in the checkout, as files or whole folders. null when git cannot list them. */
function ignoredFiles(dir) {
  const out = git(dir, ['ls-files', '--others', '--ignored', '--exclude-standard', '--directory', '-z']);
  if (out === null) return null;
  return out.split('\0').filter(Boolean).map(f => f.replace(/\/+$/, ''));
}

// A search of ignored folders stops here (files and folders looked at) and the folder counts as not saved.
const walkLimit = () => (Number(process.env.WARD_AUTOSAVE_WALK_LIMIT) > 0 ? Number(process.env.WARD_AUTOSAVE_WALK_LIMIT) : 300_000);
// Installed packages are searched for repositories only this many levels down (enough for node_modules/.pnpm/x/node_modules/@s/p).
const PACKAGE_FOLDERS = new Set(['node_modules', '.venv', 'venv', '.tox']);
const PACKAGE_DEPTH = 5;
const TOO_MANY = 'The ignored folders here hold too many files to search them all, so nothing can be proven saved. Move or delete the large rebuildable ones first.';

/** What the ignored files would lose beyond the save: `lost` are ignored files or folders a rebuild would not bring back,
 *  `repos` are git repositories inside the rebuildable ones. null when git cannot list them; throws TOO_MANY.
 *  `plain`: judge for a plain `git worktree remove`, which also lets test, lint and log leftovers go. */
function inspectIgnored(dir, { plain = false } = {}) {
  const ignored = ignoredFiles(dir);
  if (ignored === null) return null;
  const top = git(dir, ['rev-parse', '--show-toplevel']) ?? dir;
  const lost = [], repos = [];
  let steps = 0;
  for (const entry of ignored) {
    const parts = entry.split('/');
    if (plain) {
      const name = parts[parts.length - 1], stat = lstatSync(path.join(top, entry));
      if (stat.isFile() && ENV_FILE.test(name)) { lost.push(entry); continue; }
      if (stat.isFile() && (PLAIN_LEFTOVER_FILE.test(name) || entry === CI_STAMP)) continue;
      if (entry === '.local' && stat.isDirectory()) {
        const others = readdirSync(path.join(top, entry), { withFileTypes: true }).filter(e => !(e.isFile() && `.local/${e.name}` === CI_STAMP));
        lost.push(...others.map(e => `.local/${e.name}`));
        continue;
      }
      // Only a folder git ignores as a whole. An env file or a repository inside it is still reported.
      if (stat.isDirectory() && (PLAIN_LEFTOVER_FOLDERS.has(name) || PLAIN_LEFTOVER_PATH.test(entry))) {
        const todo = [entry];
        while (todo.length) {
          const rel = todo.pop(), full = path.join(top, rel);
          if (existsSync(path.join(full, '.git'))) { repos.push(rel); continue; }
          const entries = readdirSync(full, { withFileTypes: true });
          steps += entries.length + 1;
          if (steps > walkLimit() || Date.now() > deadline) throw new Error(TOO_MANY);
          for (const e of entries) {
            if (e.isDirectory()) todo.push(`${rel}/${e.name}`);
            else if (ENV_FILE.test(e.name)) lost.push(`${rel}/${e.name}`);
          }
        }
        continue;
      }
    }
    const at = parts.findIndex(p => ALWAYS_REBUILT.has(p) || Object.hasOwn(BUILD_CONFIG, p));
    // TypeScript's incremental-build cache (tsconfig.tsbuildinfo) is rebuilt by the next tsc run, like .next or .turbo.
    if (at < 0 && REBUILT_FILE.test(parts[parts.length - 1]) && lstatSync(path.join(top, entry)).isFile()) continue;
    if (at < 0) { lost.push(entry); continue; }
    const kind = ALWAYS_REBUILT.has(parts[at]) ? null : parts[at];
    let bad = false, code = false, files = 0;
    const look = rel => {
      const found = outputKind(kind, rel);
      files++; code ||= found === 'code'; bad ||= found === null;
    };
    const stat = lstatSync(path.join(top, entry));
    const todo = stat.isDirectory() ? [{ rel: entry, depth: 0, check: !!kind, max: parts.some(p => PACKAGE_FOLDERS.has(p)) ? PACKAGE_DEPTH : Infinity }] : [];
    if (kind && stat.isFile()) look(entry);
    while (todo.length) {
      const { rel, depth, check, max } = todo.pop();
      const full = path.join(top, rel);
      if (existsSync(path.join(full, '.git'))) { repos.push(rel); continue; } // reported on its own
      if (depth >= max) continue;
      const entries = readdirSync(full, { withFileTypes: true });
      steps += entries.length + 1;
      if (steps > walkLimit() || Date.now() > deadline) throw new Error(TOO_MANY);
      for (const e of entries) {
        const child = `${rel}/${e.name}`;
        if (e.isDirectory()) todo.push({ rel: child, depth: depth + 1, check: check && !ALWAYS_REBUILT.has(e.name), max: max === Infinity && PACKAGE_FOLDERS.has(e.name) ? depth + 1 + PACKAGE_DEPTH : max });
        else if (check && e.isFile()) look(child);
      }
    }
    const config = () => readdirSync(path.join(top, ...parts.slice(0, at))).some(name => BUILD_CONFIG[kind].test(name));
    // A folder with no files of its own loses nothing.
    if (kind && files && (bad || !code || !config())) lost.push(entry);
  }
  return { lost, repos };
}

/** What a plain `git worktree remove` would lose without git saying so, as a sentence naming the paths; null when nothing. */
export function worktreeIgnoredContentAtRisk(dir) {
  try {
    const scan = withinBudget(() => inspectIgnored(dir, { plain: true }));
    if (!scan) return UNREADABLE;
    const names = [...new Set([...scan.lost, ...scan.repos.map(rel => `${rel} (a git repository)`)])];
    // eslint-disable-next-line no-control-regex
    return names.length ? `Move these out first: ${few(names.map(n => n.replace(/[\x00-\x1f\x7f]/g, '?')))}.` : null;
  } catch (e) {
    return e.message === TOO_MANY ? TOO_MANY : UNREADABLE;
  }
}

/** Nested git repositories (populated submodules or embedded repos) inside the checkout, with those found in rebuildable
 *  ignored folders. A save records only their gitlink, not their commits or files, so their presence keeps whole-folder
 *  removal blocked (Codex, PR 721). null when git cannot list them. */
function nestedRepositories(dir, inIgnored) {
  const staged = git(dir, ['ls-files', '-s', '-z']);
  const others = git(dir, ['ls-files', '--others', '--exclude-standard', '-z']); // an embedded repo is listed as 'path/'
  if (staged === null || others === null) return null;
  const top = git(dir, ['rev-parse', '--show-toplevel']) ?? dir;
  const links = staged.split('\0').filter(l => l.startsWith('160000 ')).map(l => l.split('\t')[1]).filter(Boolean);
  const dirs = others.split('\0').filter(f => f.endsWith('/')).map(f => f.replace(/\/+$/, ''));
  return [...new Set([...links, ...dirs, ...inIgnored])].filter(rel => existsSync(path.join(top, rel, '.git')));
}

// Submodule stores (<git folder>/modules/<name>): they stay after `git submodule deinit` and can hold unpushed commits.
function submoduleStores(gitDir) {
  const found = [];
  const walk = (dir, depth) => {
    for (const name of listDir(dir)) {
      const p = path.join(dir, name);
      if (existsSync(path.join(p, 'HEAD'))) found.push(p);
      else if (depth < 8 && statSync(p).isDirectory()) walk(p, depth + 1);
    }
  };
  walk(path.join(gitDir, 'modules'), 0);
  return found;
}

// Where Git LFS keeps file contents, as [path under the store, size]; null when it can not be read.
function lfsStore(info) {
  const set = git(info.top, ['config', '--default', '', '--get', 'lfs.storage']);
  if (set === null) return null;
  const store = path.join(set ? path.resolve(info.common, set) : path.join(info.common, 'lfs'), 'objects');
  try {
    if (!existsSync(store)) return { store, files: [] };
    return { store, files: readdirSync(store, { recursive: true, withFileTypes: true }).filter(e => e.isFile()).map(e => {
      const p = path.join(e.parentPath ?? e.path, e.name);
      return [path.relative(store, p), statSync(p).size];
    }) };
  } catch { return null; }
}
const lfsSaved = (info, lfs) => lfs.files.every(([rel, size]) => { try { return statSync(path.join(info.folder, 'lfs', rel)).size === size; } catch { return false; } });

// Printed commands may be pasted, so names are single-quoted: nothing inside can run.
const slashed = p => (process.platform === 'win32' ? String(p).replaceAll('\\', '/') : String(p));
const quote = p => `'${slashed(p).replaceAll("'", `'\\''`)}'`;
// PowerShell doubles a quote instead, and also ends a string at the curly ones.
const PS_QUOTES = /['\u2018\u2019\u201a\u201b]/g;
const psQuote = p => `'${slashed(p).replace(PS_QUOTES, '$&$&')}'`;
const few = names => names.slice(0, 5).join(', ') + (names.length > 5 ? ` and ${names.length - 5} more` : '');
// Moving something into its own new folder beside the saves both keeps it and takes it out of the way.
let moves = 0;
function moveOut(info, paths) {
  const to = quote(path.join(info.folder, `moved-${Date.now()}-${++moves}`));
  return `mkdir -p ${to} && mv ${paths.slice(0, 20).map(quote).join(' ')} ${to}`;
}
const UNREADABLE = 'Git could not list everything in this folder, so nothing can be proven saved. Run: git fsck';

/** What deleting the folder `dir` would still lose, one plain sentence each with the command that clears it; empty when a
 *  fresh save holds everything. When the folder is only a linked worktree, its repository stays, so only the worktree's
 *  own work counts. `full` false: just what `git worktree remove` takes, whichever kind of worktree it is. */
export function unsavedWork(dir, { full = true } = {}) {
  try { return withinBudget(() => findUnsaved(dir, full)); } catch (e) { return [e.message === TOO_MANY ? TOO_MANY : UNREADABLE]; }
}
function findUnsaved(dir, full) {
  const info = repoInfo(dir);
  if (!info || !autosaveEnabled()) return [UNREADABLE];
  const markers = freshMarkers(dir);
  const again = `Run: ${saveCommand(info.top)}`;
  if (!workingCopySaved(dir, markers)) return [`The files here (or what is staged) are not in a fresh save. ${again}`];
  const reasons = [];
  const scan = inspectIgnored(dir), tips = refTips(dir);
  const ignored = scan?.lost ?? null, nested = scan && nestedRepositories(dir, scan.repos);
  const worktrees = git(dir, ['worktree', 'list', '--porcelain']);
  if (ignored === null || nested === null || tips === null || worktrees === null) return [UNREADABLE];
  const at = rel => path.join(info.top, rel);
  if (ignored.length) reasons.push(`Git ignores these, so they are not in the save: ${few(ignored)}. Run: ${moveOut(info, ignored.map(at))}`);
  const linked = [];
  for (const line of worktrees.split(/\r?\n/).filter(l => l.startsWith('worktree '))) {
    const other = line.slice(9);
    if (existsSync(other) && real(other) !== real(info.top) && inside(other, info.top)) {
      linked.push(real(other));
      reasons.push(`The linked worktree ${other} is inside this folder and its files are not in the save. Run: git -C ${quote(info.top)} worktree remove ${quote(other)}`);
    }
  }
  for (const rel of nested.filter(rel => !linked.includes(real(at(rel))))) reasons.push(`${rel} is a git repository of its own and is not in the save. Push its work or run the save on it, then run: ${moveOut(info, [at(rel)])}`);
  const whole = full && inside(info.common, info.top);
  const dirs = whole ? gitDirs(info.common) : [info.gitDir];
  for (const store of dirs.flatMap(submoduleStores)) reasons.push(`The submodule store ${store} can hold commits that are nowhere else and is not in the save. Run: ${moveOut(info, [store])}`);

  // Everything the repository names must be in a save, or be part of the history of something that is. A remote-tracking
  // ref is no proof: the branch may have been rewritten on the server since the last fetch.
  const saved = new Set(markers.flatMap(m => m.heads));
  const need = whole ? [...tips.whole, ...tips.named, ...tips.loose] : tips.own;
  if (!commitsHeld(dir, need, new Set(tips.whole), saved)) reasons.push(`Commits, tags, notes or stashes here are newer than the save. ${again}`);
  if (!whole) return reasons;

  // Another worktree's folder survives, but its staged version lives in this repository. One call reads every HEAD tree.
  const others = dirs.filter(d => d !== info.gitDir);
  const headTrees = others.length ? git(dir, ['cat-file', '--batch-check'], { input: others.map(d => `worktrees/${path.basename(d)}/HEAD^{tree}\n`).join('') })?.split(/\r?\n/) : [];
  if (headTrees?.length !== others.length) return [...reasons, UNREADABLE];
  others.forEach((gitDir, i) => {
    const staged = stagedTree(dir, gitDir);
    if (staged && (headTrees[i].startsWith(`${staged} tree `) || markers.some(m => m.indexTree === staged))) return;
    const folder = worktreeFolder(gitDir);
    reasons.push(`The linked worktree ${folder ?? gitDir} has staged changes that are not in the save. Run: ${folder ? saveCommand(folder) : `git --git-dir=${quote(gitDir)} commit -m "staged work"`}`);
  });
  const lfs = lfsStore(info);
  if (!lfs) reasons.push(UNREADABLE);
  else if (inside(lfs.store, info.top) && !lfsSaved(info, lfs)) reasons.push(`Git LFS file contents here are not in the save. ${again}`);
  return reasons;
}

// The folder of a linked worktree from its git folder; null when it is gone.
function worktreeFolder(gitDir) {
  try {
    const link = path.resolve(gitDir, readFileSync(path.join(gitDir, 'gitdir'), 'utf8').trim());
    return existsSync(link) ? path.dirname(link) : null;
  } catch { return null; }
}

function commitsHeld(dir, need, exact, saved) {
  const rest = [...new Set(need)].filter(sha => !saved.has(sha));
  if (!rest.length) return true;
  if (rest.some(sha => exact.has(sha))) return false;
  // One walk for the rest: 0 commits means each is in the history of something saved. The ids go in on stdin, so hundreds
  // of tags do not meet the command-line length limit. Saved snapshots git has since tidied away are left out.
  const known = git(dir, ['cat-file', '--batch-check'], { input: [...saved].join('\n') + '\n' });
  if (known === null) return false;
  const have = known.split(/\r?\n/).filter(l => / (?:commit|tag) \d+$/.test(l)).map(l => `^${l.split(' ')[0]}`);
  return git(dir, ['rev-list', '--count', '--stdin'], { input: [...rest, ...have].join('\n') + '\n' }) === '0';
}

/** True when a whole worktree folder can go: its working copy is saved, nothing ignored would be lost, and it
 *  holds no nested repository a save cannot hold. */
export function worktreeRemovalSaved(dir) {
  return unsavedWork(dir, { full: false }).length === 0;
}

/** True when the whole checkout (every ref and the working copy) is saved, and nothing a save cannot hold would be lost. */
export function checkoutSaved(dir) {
  return unsavedWork(dir).length === 0;
}

export function saveCommand(dir) {
  const paths = [SAVE_SCRIPT, String(dir ?? '.')];
  const command = `node ${paths.map(quote).join(' ')}`;
  return paths.some(p => p.match(PS_QUOTES)) ? `${command} (in PowerShell instead: node ${paths.map(psQuote).join(' ')})` : command;
}

// Restores the bundle into a throwaway repository and looks up every id in it: the proof that the work can come back. git
// itself refuses a bundle that leans on history it does not hold.
function restores(bundle, info, ids) {
  const format = git(info.top, ['rev-parse', '--show-object-format']);
  if (!format) return false;
  const tmp = mkdtempSync(path.join(info.folder, 'restore-check-'));
  try {
    if (git(tmp, ['init', '-q', '--bare', `--object-format=${format}`]) === null) return false;
    if (git(tmp, ['-c', 'gc.auto=0', '-c', 'maintenance.auto=false', 'fetch', '-q', '--no-tags', bundle, '+refs/*:refs/r/*'], { timeout: 300_000 }) === null) return false;
    const found = git(tmp, ['cat-file', '--batch-check'], { input: ids.join('\n') + '\n' });
    const lines = found?.split(/\r?\n/) ?? [];
    return lines.length === ids.length && lines.every(l => / (?:commit|tag|tree|blob) \d+$/.test(l));
  } finally { rmSync(tmp, { recursive: true, force: true }); }
}

/** Make the save. Returns { ok, bundle, marker } or { ok:false, error }. */
export function saveCheckout(dir) {
  const info = repoInfo(dir);
  if (!info) return { ok: false, error: 'not a git repository' };
  if (inside(info.folder, info.top)) return { ok: false, error: `the save folder ${info.folder} is inside the folder being saved` };
  // A bundle of a shallow clone leaves out the older history it needs, so it can not be restored by itself.
  if (git(info.top, ['rev-parse', '--is-shallow-repository']) !== 'false') return { ok: false, error: `this is a shallow clone (part of the history is missing), so a save of it could not be restored. Get the rest, then save again: git -C ${quote(info.top)} fetch --unshallow` };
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
  const tips = refTips(info.top);
  if (!tips) return { ok: false, error: 'could not list every branch, tag, stash and worktree (run git fsck)' };
  // Refs travel by name (--all); everything no ref names gets a temporary ref, removed afterwards.
  const temporary = [[ref, commit], ...tips.loose.map((sha, i) => [`refs/autosave/kept-${i}-${sha.slice(0, 12)}`, sha])];
  try {
    if (git(info.top, ['update-ref', '--stdin'], { input: temporary.map(([name, sha]) => `update ${name} ${sha}\n`).join('') }) === null) return { ok: false, error: 'could not record the snapshot refs' };
    const refs = ['--all', ...temporary.map(([name]) => name)];
    if (head) refs.push('HEAD');
    if (git(info.top, ['bundle', 'create', bundle, ...refs], { timeout: 300_000 }) === null) return { ok: false, error: 'git bundle failed' };
  } finally { git(info.top, ['update-ref', '--stdin'], { input: temporary.map(([name]) => `delete ${name}\n`).join('') }); }
  const saved = new Set(listHeads(bundle, info.top) ?? []);
  if (![commit, ...tips.loose, ...tips.named].every(sha => saved.has(sha))) return { ok: false, error: 'the saved bundle did not verify' };
  if (!restores(bundle, info, [commit, indexCommit, ...tips.loose, ...tips.named])) return { ok: false, error: `the saved bundle could not be restored in a test, so it does not count: ${bundle}` };
  // A bundle holds only the pointers of Git LFS files. Their contents are named by checksum, so one copy serves every save.
  const lfs = lfsStore(info);
  if (!lfs) return { ok: false, error: 'could not read the Git LFS files' };
  try { if (lfs.files.length) cpSync(lfs.store, path.join(info.folder, 'lfs'), { recursive: true }); } catch {}
  if (!lfsSaved(info, lfs)) return { ok: false, error: 'could not copy the Git LFS files' };
  // The marker comes last: without one the bundle does not count.
  const marker = bundle.replace(/\.bundle$/, '.json');
  writeFileSync(marker, JSON.stringify({ v: 2, savedAt: Date.now(), top: info.top, head: head ?? null, tree, indexTree: staged, indexCommit, snapshotCommit: commit, bundle, bundleSize: statSync(bundle).size }, null, 2));
  return { ok: true, bundle, marker };
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(SAVE_SCRIPT)) {
  const dir = path.resolve(process.argv[2] || '.');
  if (!existsSync(dir) || !statSync(dir).isDirectory()) { console.error(`save-before-delete: not a folder: ${dir}`); process.exit(2); }
  const r = saveCheckout(dir);
  if (!r.ok) { console.error(`save-before-delete FAILED: ${r.error}. Ask the user before removing anything.`); process.exit(1); }
  console.log(`saved: ${r.bundle}\nTo get it back: git fetch ${quote(r.bundle)} '+refs/*:refs/restored/*'`);
  const top = repoInfo(dir)?.top ?? dir;
  const ignored = ignoredFiles(top);
  if (ignored?.length) console.log(`Not in the save (git ignores them): ${ignored.slice(0, 40).join(', ')}${ignored.length > 40 ? ` and ${ignored.length - 40} more` : ''}`);
  const left = unsavedWork(top);
  if (left.length) console.log(`Removing this whole folder stays refused until these are cleared:\n${left.map(l => `- ${l}`).join('\n')}`);
  console.log(`Re-run the ${left.length ? 'branch delete or discard' : 'removal'} now; the guard accepts this save for ${Math.round(maxAgeMs() / 60000)} minutes while nothing new is added.`);
}
