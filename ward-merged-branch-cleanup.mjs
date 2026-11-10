// Narrow exception (10 Nov 2026, Josh's request): let Claude sessions delete remote branches on
// BigSimmo/Ward-Flow that are ALREADY MERGED into origin/main, plus the fetch/ls-remote reads that
// clean-up needs. Called by run-ward-shell-hook.mjs before both guards. Returns true only when
// EVERY command in the request is one of the three forms below and every check passes; otherwise
// false, and both guards run exactly as before. It never denies on its own.
//
// Allowed, in a checkout whose every origin fetch AND push URL is BigSimmo/Ward-Flow:
//   git [-C <absolute path>] fetch [--prune|-p|--quiet|-q] origin [<branch>...]
//   git [-C <absolute path>] ls-remote origin refs/heads/<branch> [refs/heads/<branch>...]
//   git [-C <absolute path>] push origin --delete <branch> [<branch>...]
// Each delete needs: branch not main/master/live/HEAD; its CURRENT remote tip (read here with one
// ls-remote) present locally and an ancestor of refs/remotes/origin/main. A branch already gone
// from the remote has nothing to lose and passes. No variables, substitutions, redirects, env
// prefixes, other options, other remotes, ':' or '+' refspecs, or any other command.
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { commandSegments, wardIdentity } from './ward-host-hooks.mjs';

const BRANCH = /^(?!-)(?!.*\.\.)(?!.*\/\/)(?!.*@\{)[A-Za-z0-9._\/-]{1,200}(?<![./])$/;
const NEVER = /^(?:main|master|live|HEAD)$/i;
const FETCH_OPTIONS = new Set(['--prune', '-p', '--quiet', '-q']);
const SELECTORS = /^(?:GIT_(?:DIR|WORK_TREE|COMMON_DIR|NAMESPACE|CONFIG(?:_[A-Z0-9_]+)?|SSH|SSH_COMMAND|EXEC_PATH)|GH_(?:HOST|REPO))$/i;

function gitRun(dir, args, timeout) {
  return execFileSync('git', ['-C', dir, ...args], {
    encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout, maxBuffer: 256_000,
    env: { ...process.env, GIT_OPTIONAL_LOCKS: '0', GIT_TERMINAL_PROMPT: '0' },
  });
}

function parseSegment(tokens, cwd) {
  if (!/^git(?:\.exe)?$/i.test(tokens[0] ?? '')) return null;
  let i = 1, dir = cwd;
  if (tokens[i] === '-C') {
    const value = tokens[i + 1] ?? '';
    if (!(path.win32.isAbsolute(value) || path.posix.isAbsolute(value))) return null;
    dir = value; i += 2;
  }
  if (typeof dir !== 'string' || !dir) return null;
  const verb = tokens[i++];
  const rest = tokens.slice(i);
  if (verb === 'fetch') {
    let j = 0;
    while (FETCH_OPTIONS.has(rest[j])) j++;
    if (rest[j] !== 'origin') return null;
    return rest.slice(j + 1).every(b => BRANCH.test(b)) ? { kind: 'fetch', dir } : null;
  }
  if (verb === 'ls-remote') {
    if (rest[0] !== 'origin' || rest.length < 2) return null;
    return rest.slice(1).every(r => r.startsWith('refs/heads/') && BRANCH.test(r.slice(11))) ? { kind: 'ls-remote', dir } : null;
  }
  if (verb === 'push') {
    if (rest[0] !== 'origin' || rest[1] !== '--delete' || rest.length < 3) return null;
    const branches = rest.slice(2).map(b => b.replace(/^refs\/heads\//, ''));
    return branches.every(b => BRANCH.test(b) && !NEVER.test(b)) ? { kind: 'delete', dir, branches } : null;
  }
  return null;
}

/** True only when the whole request is an allowed merged-branch clean-up. */
export function mergedBranchCleanupAllowed(payload, { environment = process.env, identity = wardIdentity, run = gitRun } = {}) {
  try {
    const tool = payload?.tool_name;
    if (tool !== 'Bash' && tool !== 'PowerShell') return false;
    const input = payload.tool_input;
    if (!input || typeof input !== 'object') return false;
    const command = input.command;
    if (typeof command !== 'string' || !command.trim() || command.length > 8000) return false;
    // Allow backslashes only inside a quoted/unquoted Windows -C path; nothing else that expands or redirects.
    const masked = command.replace(/(-C\s+"?)[A-Za-z]:\\[^"\s;&|]*/g, '$1X');
    if (/[$`<>%\\#!*?\[\]{}~]/.test(masked)) return false;
    if (Object.entries(environment).some(([k, v]) => v && SELECTORS.test(k))) return false;
    const cwd = input.cwd ?? payload.cwd;
    const segments = commandSegments(command);
    if (!segments.length || segments.length > 40) return false;
    const ops = segments.map(tokens => parseSegment(tokens, cwd));
    if (ops.some(op => !op)) return false;
    const dirs = [...new Set(ops.map(op => op.dir))];
    if (!dirs.every(dir => identity(dir)?.dedicated === true)) return false;
    for (const dir of dirs) {
      const branches = [...new Set(ops.filter(op => op.dir === dir && op.kind === 'delete').flatMap(op => op.branches))];
      if (!branches.length) continue;
      const main = run(dir, ['rev-parse', '--verify', '--quiet', 'refs/remotes/origin/main^{commit}'], 5000).trim();
      if (!/^[0-9a-f]{40}$/.test(main)) return false;
      const listing = run(dir, ['ls-remote', 'origin', ...branches.map(b => `refs/heads/${b}`)], 20000);
      const tips = new Map();
      for (const line of listing.split(/\r?\n/).filter(Boolean)) {
        const [sha, ref] = line.split('\t');
        if (/^[0-9a-f]{40}$/.test(sha) && ref?.startsWith('refs/heads/')) tips.set(ref.slice(11), sha);
      }
      for (const b of branches) {
        const sha = tips.get(b);
        if (!sha) continue; // Already gone from the remote.
        run(dir, ['merge-base', '--is-ancestor', sha, main], 5000); // Throws -> not allowed.
      }
    }
    return true;
  } catch {
    return false;
  }
}
