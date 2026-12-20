#!/usr/bin/env node
// F100 dry-run on a copy. Copies a directory to a temp folder, runs a command THERE, and prints what changed.
//   node scripts/dry_run_copy.mjs --target <dir> [--keep] [--json] [--max-list N] [--with-node-modules] -- <command> [args...]
// The original is never written to: the command runs with its working directory set to the copy. (A command that uses
// absolute paths back into the original is outside what a copy can protect; read the command first.) After the run the
// script re-hashes the original and reports if it differs from before. Exit: 0 ran, 1 the command failed or the original
// changed, 2 usage error. Use it before any change over the blast-radius caps in safety-limits.json.
import { cpSync, mkdtempSync, readdirSync, readFileSync, rmSync, lstatSync, existsSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';

const SKIP = new Set(['.git']);

export function snapshot(root, { skipNodeModules = true } = {}) {
  const out = new Map();
  const walk = dir => {
    for (const name of readdirSync(dir)) {
      if (SKIP.has(name) || (skipNodeModules && name === 'node_modules')) continue;
      const full = path.join(dir, name);
      const st = lstatSync(full);
      if (st.isDirectory()) walk(full);
      else if (st.isSymbolicLink()) out.set(path.relative(root, full).split(path.sep).join('/'), 'symlink');
      else out.set(path.relative(root, full).split(path.sep).join('/'), createHash('sha256').update(readFileSync(full)).digest('hex'));
    }
  };
  walk(root);
  return out;
}

export function diffSnapshots(before, after) {
  const added = [], modified = [], deleted = [];
  for (const [k, v] of after) { if (!before.has(k)) added.push(k); else if (before.get(k) !== v) modified.push(k); }
  for (const k of before.keys()) if (!after.has(k)) deleted.push(k);
  return { added: added.sort(), modified: modified.sort(), deleted: deleted.sort() };
}

export function dryRun({ target, argv, keep = false, skipNodeModules = true }) {
  const root = path.resolve(target);
  if (!existsSync(root) || !lstatSync(root).isDirectory()) throw new Error('target is not a directory');
  if (!argv?.length) throw new Error('no command given after --');
  const originalBefore = snapshot(root, { skipNodeModules });
  const parent = mkdtempSync(path.join(tmpdir(), 'dry-run-copy-'));
  const copy = path.join(parent, path.basename(root) || 'target');
  try {
    cpSync(root, copy, { recursive: true, verbatimSymlinks: true, filter: src => !(skipNodeModules && path.basename(src) === 'node_modules') });
    const copyBefore = snapshot(copy, { skipNodeModules });
    const run = spawnSync(argv[0], argv.slice(1), { cwd: copy, encoding: 'utf8', timeout: 600_000, maxBuffer: 16 * 1024 * 1024 });
    const copyAfter = snapshot(copy, { skipNodeModules });
    const changes = diffSnapshots(copyBefore, copyAfter);
    const originalAfter = snapshot(root, { skipNodeModules });
    const originalChanged = diffSnapshots(originalBefore, originalAfter);
    const originalUntouched = !originalChanged.added.length && !originalChanged.modified.length && !originalChanged.deleted.length;
    return { exitCode: run.status ?? (run.error ? 127 : 1), spawnError: run.error ? String(run.error.code ?? 'error') : null, changes, originalUntouched, copyPath: keep ? copy : null, stdoutTail: String(run.stdout ?? '').split('\n').slice(-5).join('\n'), stderrTail: String(run.stderr ?? '').split('\n').slice(-5).join('\n') };
  } finally {
    if (!keep) rmSync(parent, { recursive: true, force: true });
  }
}

export function render(result, maxList = 20) {
  const { changes: c } = result;
  const part = (label, list) => `${label}: ${list.length}${list.length ? '\n' + list.slice(0, maxList).map(f => `  ${f}`).join('\n') + (list.length > maxList ? `\n  ...and ${list.length - maxList} more` : '') : ''}`;
  return [
    `DRY RUN on a copy (original not modified: ${result.originalUntouched ? 'verified' : 'NOT VERIFIED - original differs'})`,
    `command exit code: ${result.exitCode}${result.spawnError ? ` (${result.spawnError})` : ''}`,
    part('added', c.added), part('modified', c.modified), part('deleted', c.deleted),
    `total touched: ${c.added.length + c.modified.length + c.deleted.length}`,
    result.copyPath ? `copy kept at: ${result.copyPath}` : 'copy removed',
    'Review this summary, then apply the real change in a second step.',
  ].join('\n');
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) {
  const args = process.argv.slice(2);
  const sep = args.indexOf('--');
  const opts = sep >= 0 ? args.slice(0, sep) : args;
  const argv = sep >= 0 ? args.slice(sep + 1) : [];
  const get = f => { const i = opts.indexOf(f); return i >= 0 ? opts[i + 1] : undefined; };
  const target = get('--target');
  if (!target || !argv.length) { process.stderr.write('usage: dry_run_copy.mjs --target <dir> [--keep] [--json] [--max-list N] [--with-node-modules] -- <command> [args...]\n'); process.exit(2); }
  try {
    const result = dryRun({ target, argv, keep: opts.includes('--keep'), skipNodeModules: !opts.includes('--with-node-modules') });
    process.stdout.write((opts.includes('--json') ? JSON.stringify(result, null, 2) : render(result, Number(get('--max-list')) || 20)) + '\n');
    process.exit(result.exitCode === 0 && result.originalUntouched ? 0 : 1);
  } catch (e) { process.stderr.write(`dry_run_copy: ${e.message}\n`); process.exit(2); }
}
