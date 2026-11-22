// Stage 1 lane D (S1-D-T7) hook fixes: fail closed on a guard crash, protect D:/secrets,
// whole-name matching without losing any real protected path, and dead-entry clean-up.
//   node --test test-lane-d-hook-fixes.mjs
// Every case pipes a synthetic PreToolUse envelope into the hook or calls protectDecision().
// No command in these cases is ever executed. Synthetic data only.
import assert from 'node:assert/strict';
import test from 'node:test';
import { spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { protectDecision } from './protect-ward-flow.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const hook = path.join(here, 'run-ward-shell-hook.mjs');
const codexHook = process.env.CODEX_BOUNDARY_HOOK ?? 'C:/Users/joshs/.codex/hooks/ward-boundary.mjs';

const envelope = (command, { tool = 'Bash', cwd = 'C:/Temp' } = {}) =>
  JSON.stringify({ tool_name: tool, tool_input: { command }, cwd });
const decide = (command, opts) => (protectDecision(envelope(command, opts)) ? 'deny' : 'allow');
const runHook = (file, args, input) => spawnSync(process.execPath, [file, ...args], { input, encoding: 'utf8' });
const denied = r => /"permissionDecision":"deny"/.test(r.stdout);

// A scratch copy of a hook with one module replaced by a broken one. Removed after the test.
function brokenCopy(t, files, brokenName, brokenSource) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'lane-d-crash-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  for (const [name, source] of Object.entries(files)) writeFileSync(path.join(dir, name), source);
  writeFileSync(path.join(dir, brokenName), brokenSource);
  return dir;
}
const THROWS = 'export function protectDecision() { throw new Error("injected lane D failure"); }\n';
const SYNTAX = 'export const = ;\n';

// ---- 1. A crashing guard refuses the call ------------------------------------------------------
test('1 block: Claude guard with a throwing deletion module exits 2 with a deny', t => {
  const dir = brokenCopy(t, { 'run-ward-shell-hook.mjs': readFileSync(hook, 'utf8') }, 'protect-ward-flow.mjs', THROWS);
  const r = runHook(path.join(dir, 'run-ward-shell-hook.mjs'), ['guard', 'claude'], envelope('ls'));
  assert.equal(r.status, 2); assert.ok(denied(r)); assert.match(r.stderr, /guard hook failed/);
});
test('1 block: Claude guard with a deletion module that will not import exits 2 with a deny', t => {
  const dir = brokenCopy(t, { 'run-ward-shell-hook.mjs': readFileSync(hook, 'utf8') }, 'protect-ward-flow.mjs', SYNTAX);
  const r = runHook(path.join(dir, 'run-ward-shell-hook.mjs'), ['guard', 'claude'], envelope('ls'));
  assert.equal(r.status, 2); assert.ok(denied(r));
});
test('1 block: Claude guard with a broken boundary module refuses a push it must check', t => {
  const dir = brokenCopy(t, {
    'run-ward-shell-hook.mjs': readFileSync(hook, 'utf8'),
    'protect-ward-flow.mjs': readFileSync(path.join(here, 'protect-ward-flow.mjs'), 'utf8'),
  }, 'ward-host-hooks.mjs', SYNTAX);
  const r = runHook(path.join(dir, 'run-ward-shell-hook.mjs'), ['guard', 'claude'], envelope('git push origin feature/x'));
  assert.equal(r.status, 2); assert.ok(denied(r));
});
test('1 allow: the working Claude guard passes a harmless command (exit 0, no deny)', () => {
  const r = runHook(hook, ['guard', 'claude'], envelope('ls C:/Temp'));
  assert.equal(r.status, 0); assert.equal(denied(r), false);
});
test('1 allow: the advisory session banner stays fail-open (no deny, not exit 2)', t => {
  const dir = brokenCopy(t, { 'run-ward-shell-hook.mjs': readFileSync(hook, 'utf8') }, 'ward-host-hooks.mjs', SYNTAX);
  const r = runHook(path.join(dir, 'run-ward-shell-hook.mjs'), ['session', 'claude'], '{}');
  assert.notEqual(r.status, 2); assert.equal(denied(r), false);
});

// The Codex adapter imports the shared modules from C:/Users/joshs/ai-rules. Its scratch copy points
// those imports at a scratch folder instead, so the live modules are never touched.
function codexCopy(t, aiRulesFiles) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'lane-d-codex-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const rules = path.join(dir, 'ai-rules'); const hooks = path.join(dir, 'hooks');
  mkdirSync(rules); mkdirSync(hooks);
  for (const [name, source] of Object.entries(aiRulesFiles)) writeFileSync(path.join(rules, name), source);
  const source = readFileSync(codexHook, 'utf8').replaceAll('file:///C:/Users/joshs/ai-rules/', pathToFileURL(rules + path.sep).href);
  writeFileSync(path.join(hooks, 'ward-boundary.mjs'), source);
  for (const f of readdirSync(path.dirname(codexHook)).filter(f => /^ward-.*-scope\.mjs$/.test(f))) copyFileSync(path.join(path.dirname(codexHook), f), path.join(hooks, f));
  return path.join(hooks, 'ward-boundary.mjs');
}
const codexFixed = () => existsSync(codexHook) && readFileSync(codexHook, 'utf8').includes('CRASH_REASON');
test('1 block: Codex adapter with a throwing deletion module exits 2 with a deny', t => {
  if (!codexFixed()) return t.skip(`${codexHook} predates the lane D fix; set CODEX_BOUNDARY_HOOK to the reviewed copy`);
  const file = codexCopy(t, { 'protect-ward-flow.mjs': THROWS, 'ward-provider-read-adapter.mjs': 'export const scopedProviderRead = () => false;\n' });
  const r = runHook(file, [], envelope('ls'));
  assert.equal(r.status, 2); assert.ok(denied(r));
});
test('1 block: Codex adapter with a deletion module that will not import exits 2 with a deny', t => {
  if (!codexFixed()) return t.skip(`${codexHook} predates the lane D fix; set CODEX_BOUNDARY_HOOK to the reviewed copy`);
  const file = codexCopy(t, { 'protect-ward-flow.mjs': SYNTAX, 'ward-provider-read-adapter.mjs': SYNTAX });
  const r = runHook(file, [], envelope('ls'));
  assert.equal(r.status, 2); assert.ok(denied(r));
});
test('1 allow and block: working Codex adapter passes a harmless command and still refuses a protected deletion', t => {
  if (!codexFixed()) return t.skip(`${codexHook} predates the lane D fix; set CODEX_BOUNDARY_HOOK to the reviewed copy`);
  const files = Object.fromEntries(['protect-ward-flow.mjs', 'ward-provider-read-adapter.mjs', 'ward-host-hooks.mjs', 'mail-guard.mjs', 'gateway-guard.mjs', 'memory-guard.mjs']
    .map(f => [f, readFileSync(path.join(here, f), 'utf8')]));
  const file = codexCopy(t, files);
  const ok = runHook(file, [], envelope('ls C:/Temp'));
  assert.equal(ok.status, 0); assert.equal(denied(ok), false);
  const no = runHook(file, [], envelope('mv D:/secrets/a.txt C:/Temp'));
  assert.equal(no.status, 0); assert.ok(denied(no));
});

// ---- 2. D:/secrets is protected ----------------------------------------------------------------
test('2 block: deleting or moving D:/secrets or anything in it', () => {
  for (const [command, tool, cwd] of [
    ['Remove-Item -Recurse D:\\secrets\\x', 'PowerShell'],
    ['Remove-Item -Recurse -Force d:/SECRETS', 'PowerShell'],
    ['mv D:/secrets/a.txt /tmp', 'Bash'],
    ['rm -rf /d/secrets/x', 'Bash'],
    ['rm -rf /mnt/d/secrets', 'Bash'],
    ['Move-Item D:secrets\\a.txt C:\\Temp', 'PowerShell'],
    ['rm a.txt', 'Bash', 'D:/secrets'],
    ['echo start\nrm -rf "D:\\secrets"', 'Bash'],
  ]) assert.equal(decide(command, { tool, cwd }), 'deny', command);
  assert.ok(denied(runHook(hook, ['guard', 'claude'], envelope('Remove-Item -Recurse D:\\secrets\\x', { tool: 'PowerShell' }))));
  assert.ok(denied(runHook(hook, ['guard', 'claude'], envelope('mv D:/secrets/a.txt /tmp'))));
});
test('2 allow: reading D:/secrets and deleting unrelated "secrets" names', () => {
  for (const [command, tool] of [
    ['Get-ChildItem D:\\secrets', 'PowerShell'],
    ['ls D:/secrets', 'Bash'],
    ['rm C:/Temp/secrets.txt', 'Bash'],
    ['rm -rf D:/Repos/x/test-fixtures/secretsdemo', 'Bash'],
  ]) assert.equal(decide(command, { tool }), 'allow', command);
  assert.equal(denied(runHook(hook, ['guard', 'claude'], envelope('Get-ChildItem D:\\secrets', { tool: 'PowerShell' }))), false);
});

// ---- 3. Whole names, with every real protected path still protected ----------------------------
test('3 allow: names that only contain a protected word inside another word', () => {
  for (const command of [
    'rm C:/Temp/scare.txt',
    'rm -rf C:/Temp/reward-flow',
    'rm C:/Temp/toward_flow.txt',
    'rm -rf D:/Temp/forward-board',
    'rm -rf D:/Repos/Caring-contacts/backups/old',
    'rm C:/Temp/notglobal-rules.md',
  ]) assert.equal(decide(command), 'allow', command);
});
// Real names and paths found on this PC on 2026-11-14 (D:/, C:/Users/joshs, Claude project folders,
// worktrees and branch names). 17 Nov 2026 narrowing: whole checkouts, protected roots, memory and
// local-only folders stay blocked; files and folders INSIDE a git checkout are now ordinary work.
const REAL_PROTECTED = [
  'D:/Repos/Ward-Flow', 'D:/Repos/Ward-Flow-ultrareview', 'D:/Repos/ward-flow-logs', 'D:/Ward-Flow-Mockups',
  'D:/Worktrees/WardFlow', 'D:/Worktrees/WardFlow-remove-key', 'D:/Worktrees/Database/pr-2390-fix',
  'D:/Archive/ward-flow/2026-09-26/git-worktree-records/ward-design-elevation',
  'D:/Archive/ward-flow/2026-09-26/git-worktree-records/nostalgic-vaughan-7ee231',
  'C:/Users/joshs/.claude/projects/D--Repos-Ward-Flow', 'C:/Users/joshs/.claude/projects/D--Repos-Database--claude-worktrees-nostalgic-vaughan-7ee231',
  'C:/Users/joshs/.claude/projects/D--Repos-Database/memory/x.md', 'C:/Users/joshs/.claude/projects/D--Repos-Database',
  'C:/Users/joshs/.claude/projects/C--Dev-Apps-Forms/memory',
  'D:/CarePlanHandoff', 'D:/CarePlanHandoff/spec/2026-08-20-care-plan-design.md',
  'C:/Users/joshs/ai-rules', 'C:/Users/joshs/ai-rules/global-rules.md', 'C:/Users/joshs/LocalNotes',
  'C:/Users/joshs/LocalNotes/BasicMemory', 'C:/Users/joshs/Backups', 'C:/Users/joshs/Backups/claude-work/x',
  'C:/Users/joshs/.claude/worktrees/x', 'C:/Users/joshs/.codex/worktrees/x', 'C:/Users/joshs/.codex/worktrees/x/Ward-Flow',
  'D:/Worktrees/x', 'D:/Worktrees', 'D:/Repos',
];
const NOW_ORDINARY = [
  'D:/Repos/Ward-Flow/src/components/ward-management', 'D:/Repos/Ward-Flow/tests/ward-board-card-line.test.ts',
  'D:/Repos/Database/docs/outstanding-issues.md', 'D:/Repos/Database/docs/outstanding-issues-inbox',
  'D:/Worktrees/x/file.txt', 'C:/Temp/nostalgic-vaughan-7ee231',
];
test('3 block: every real protected path from the disk sweep stays blocked (Bash and PowerShell)', () => {
  for (const p of REAL_PROTECTED) {
    assert.equal(decide(`rm -rf "${p}"`), 'deny', p);
    assert.equal(decide(`Remove-Item -Recurse -Force "${p.replaceAll('/', '\\')}"`, { tool: 'PowerShell' }), 'deny', p);
  }
  for (const [command, cwd] of [
    ['git branch -D claude/Wardquestions', 'D:/Repos/Database'], // 222 commits on no remote
    ['rm -rf ward-flow-fix-x', 'D:/Worktrees'],
    ['rm -rf .', 'D:/Repos/Ward-Flow'],
    ['rm -rf ../Ward-Flow', 'D:/Repos/Ward-Flow'],
  ]) assert.equal(decide(command, { cwd }), 'deny', command);
  assert.ok(denied(runHook(hook, ['guard', 'claude'], envelope('rm -rf D:/Worktrees/ward-flow-fix-x'))));
  // Structured tools: the pre-filter must still let the worktree tool-name check run.
  const tool = (tool_name, tool_input) => protectDecision(JSON.stringify({ tool_name, tool_input, cwd: 'C:/Temp' })) ? 'deny' : 'allow';
  assert.equal(tool('ExitWorktree', { action: 'remove', discard_changes: true }), 'deny');
  assert.equal(tool('mcp__ccd_host__discard_kept_worktree', { id: 'x' }), 'deny');
  assert.equal(tool('mcp__Windows-MCP__FileSystem', { mode: 'delete', path: 'D%3A%5CRepos%5CWard-Flow' }), 'deny');
  assert.equal(tool('mcp__Windows-MCP__FileSystem', { mode: 'delete', path: 'D:\\Repos\\Ward-Flow\\src' }), 'allow');
});
test('3 allow: ordinary files and folders inside a checkout, whatever their name (17 Nov 2026)', () => {
  for (const p of NOW_ORDINARY) {
    assert.equal(decide(`rm -rf "${p}"`), 'allow', p);
    assert.equal(decide(`Remove-Item -Recurse -Force "${p.replaceAll('/', '\\')}"`, { tool: 'PowerShell' }), 'allow', p);
  }
  for (const [command, cwd] of [
    ['git branch -D claude/ward-merged-branch-cleanup-hook', 'C:/Users/joshs/ai-rules'], // its commits are on another branch
    ['git branch -D ward-flow-fix-x', 'D:/Repos/Database'], // no such branch: nothing to lose
    ['echo start\nrm -rf ward-flow-fix-x', 'C:/Temp'],
    ['rm outstanding-issues-2026-11.md', 'C:/Temp'],
    ['rm x.txt', 'D:/Repos/Ward-Flow'],
    ['git restore src/a.ts', 'D:/Repos/Ward-Flow'],
    ['mv src/a.ts src/b.ts', 'D:/Repos/Ward-Flow'],
  ]) assert.equal(decide(command, { cwd }), 'allow', command);
});

// ---- 4. Dead entries ---------------------------------------------------------------------------
test('4 allow: dropping the unused "development-system" pre-filter word changes no decision', () => {
  assert.equal(decide('rm D:/Temp/airules-head/archive/development-system.md'), 'allow');
});
test('4 block: pr-2390-fix and wardquestions stay protected structurally, not by name (17 Nov 2026)', () => {
  for (const command of ['rm -rf D:/Worktrees/Database/pr-2390-fix', 'git -C D:/Repos/Database branch -D claude/Wardquestions'])
    assert.equal(decide(command), 'deny', command);
  assert.equal(decide('rm -rf C:/Temp/nostalgic-vaughan-7ee231'), 'allow');
});
