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
// Tests never spend the real 02:00-04:00 Perth gateway restart window (see gateway-guard.mjs).
process.env.GATEWAY_RESTART_WINDOW = 'off';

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
  const files = Object.fromEntries(['protect-ward-flow.mjs', 'ward-provider-read-adapter.mjs', 'ward-host-hooks.mjs', 'mail-guard.mjs', 'gateway-guard.mjs', 'memory-guard.mjs', 'browser-secret-guard.mjs', 'sensitive-patterns.json', 'patient-filter.mjs', 'cloud-origin-shell-guard.mjs', 'cloud-intake.mjs']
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

// ---- 5. Estate Red-Team Hardening (C4, C6, H1, H3 — 1 Dec 2026) --------------------------------
const psB64 = cmd => Buffer.from(cmd, 'utf16le').toString('base64');
const runHookEnv = (file, args, input, extraEnv = {}) =>
  spawnSync(process.execPath, [file, ...args], { input, encoding: 'utf8', env: { ...process.env, ...extraEnv } });
const codexAllFiles = () => Object.fromEntries(
  ['protect-ward-flow.mjs', 'ward-provider-read-adapter.mjs', 'ward-host-hooks.mjs', 'mail-guard.mjs', 'gateway-guard.mjs', 'memory-guard.mjs', 'browser-secret-guard.mjs', 'sensitive-patterns.json', 'patient-filter.mjs', 'cloud-origin-shell-guard.mjs', 'cloud-intake.mjs']
    .map(f => [f, readFileSync(path.join(here, f), 'utf8')]));
const adapterHook = path.join(here, 'shared-guard-adapter.mjs');
// Antigravity fails open on a non-zero hook exit, so the adapter denies there with exit 0 and {"decision":"deny"} (shared-guard-adapter.mjs refuse()).
const adapterDenied = r => r.status === 0 && (() => { try { return JSON.parse(r.stdout.trim()).decision === 'deny'; } catch { return false; } })();

test('5a C4: Codex ward-boundary allows first-token approved overrides and denies unapproved or later-line overrides with string reason', t => {
  if (!codexFixed()) return t.skip(`${codexHook} predates lane D`);
  const file = codexCopy(t, codexAllFiles());
  for (const [cmd, cwd] of [
    ['CLAUDE_ALLOW_PROTECTED_DELETE=1 rm -rf D:/secrets/a.txt', 'C:/Temp'],
    ['CLAUDE_ALLOW_GATEWAY_RESTART=1 hermes gateway restart', 'C:/Temp'],
    ['WARD_ALLOW_PUSH=1 gh pr merge 1 --repo https://github.com/BigSimmo/ai-rules', 'C:/Users/joshs/ai-rules'],
  ]) {
    // JOSA-999 I89: the WARD_ALLOW_PUSH merge ceremony is the pre-19-Dec rule, kept as HARDSTOPS_STRICT=1 (the one-step undo).
    const r = runHookEnv(file, [], envelope(cmd, { cwd }), { HARDSTOPS_STRICT: '1' });
    assert.equal(r.status, 0, `${cmd}: ${r.stderr}`);
    assert.equal(denied(r), false, `Codex must allow approved first-token override: ${cmd}`);
  }
  for (const [cmd, cwd] of [
    ['rm -rf D:/secrets/a.txt', 'C:/Temp'],
    ['echo ok && CLAUDE_ALLOW_PROTECTED_DELETE=1 rm -rf D:/secrets/a.txt', 'C:/Temp'],
    ['hermes gateway stop', 'C:/Temp'], // Josh, 13 Dec 2026 (batch A): a plain restart is allowed any time; stop still needs the override
    ['echo ok && WARD_ALLOW_PUSH=1 gh pr merge 1 --repo https://github.com/BigSimmo/ai-rules', 'C:/Users/joshs/ai-rules'],
  ]) {
    const r = runHookEnv(file, [], envelope(cmd, { cwd }), { HARDSTOPS_STRICT: '1' });
    assert.equal(r.status, 0, `${cmd}: ${r.stderr}`);
    assert.ok(denied(r), `Codex must deny unapproved/later-line override: ${cmd}`);
    const parsed = JSON.parse(r.stdout.trim());
    assert.equal(typeof parsed.hookSpecificOutput.permissionDecisionReason, 'string', cmd);
  }
});

test('5b C6: ESTOP fail-closed enforcement and expiry across Claude and shared-guard-adapter', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'estop-test-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP');
  const logFile = path.join(dir, 'guard.log');

  // Absent ESTOP -> harmless command allowed
  let r = runHookEnv(hook, ['guard', 'claude'], envelope('ls C:/Temp'), { HERMES_ESTOP_PATH: estopFile });
  assert.equal(r.status, 0); assert.equal(denied(r), false);

  // Active ESTOP (future expiry JSON) -> writes denied on Claude and shared-guard-adapter; clearly read-only checks
  // still run (Josh, 10 Dec 2026, protect-ward-flow.mjs estopReadOnlyCall).
  const future = new Date(Date.now() + 30 * 60_000).toISOString();
  writeFileSync(estopFile, JSON.stringify({ reason: 'maintenance hold', expires_at: future }));
  r = runHookEnv(hook, ['guard', 'claude'], envelope('touch C:/Temp/estop-probe.txt'), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(r), 'Claude must deny when ESTOP active');
  r = runHookEnv(hook, ['guard', 'claude'], envelope('ls C:/Temp'), { HERMES_ESTOP_PATH: estopFile });
  assert.equal(denied(r), false, 'Read-only check must still run under ESTOP');
  const ar = runHookEnv(adapterHook, ['antigravity'], JSON.stringify({ tool_name: 'run_command', tool_input: { CommandLine: 'touch C:/Temp/estop-probe.txt' } }), { HERMES_ESTOP_PATH: estopFile, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logFile });
  assert.ok(adapterDenied(ar), `Adapter must deny when ESTOP active: ${ar.status} ${ar.stdout}`);

  // Empty/corrupt ESTOP with no expiry -> fail-closed deny
  writeFileSync(estopFile, '');
  r = runHookEnv(hook, ['guard', 'claude'], envelope('touch C:/Temp/estop-probe.txt'), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(r), 'Empty ESTOP must fail closed');

  // Expired ESTOP -> allowed
  const past = new Date(Date.now() - 60_000).toISOString();
  writeFileSync(estopFile, `stop-all-agents: test (expires ${past})`);
  r = runHookEnv(hook, ['guard', 'claude'], envelope('touch C:/Temp/estop-probe.txt'), { HERMES_ESTOP_PATH: estopFile });
  assert.equal(denied(r), false, 'Expired ESTOP should allow');
});

test('5b C6: ESTOP fail-closed enforcement on Codex', t => {
  if (!codexFixed()) return t.skip(`${codexHook} predates the lane D fix; set CODEX_BOUNDARY_HOOK to the reviewed copy`);
  const dir = mkdtempSync(path.join(os.tmpdir(), 'estop-codex-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP');
  const future = new Date(Date.now() + 30 * 60_000).toISOString();
  writeFileSync(estopFile, JSON.stringify({ reason: 'maintenance hold', expires_at: future }));
  const file = codexCopy(t, codexAllFiles());
  const cr = runHookEnv(file, [], envelope('touch C:/Temp/estop-probe.txt'), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(cr), 'Codex must deny when ESTOP active');
});

test('5c C6: self-release kill-switch commands denied, read-only searches allowed', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'estop-selfrel-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP'); // absent
  const logFile = path.join(dir, 'guard.log');
  for (const cmd of [
    'powershell -File spend-circuit-breaker.ps1 -ReleaseKillSwitch',
    'node release-kill-switch.mjs',
    'powershell -File C:\\Users\\joshs\\AppData\\Local\\hermes\\pc-control\\stop-all-agents.ps1 -Release',
    'python timed_resume.py release',
    'Remove-Item C:\\Users\\joshs\\AppData\\Local\\hermes\\ESTOP',
  ]) {
    const cr = runHookEnv(hook, ['guard', 'claude'], envelope(cmd, { tool: 'PowerShell' }), { HERMES_ESTOP_PATH: estopFile });
    assert.ok(denied(cr), `Claude must block self-release: ${cmd}`);
    const ar = runHookEnv(adapterHook, ['antigravity'], JSON.stringify({ tool_name: 'run_command', tool_input: { CommandLine: cmd } }), { HERMES_ESTOP_PATH: estopFile, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logFile });
    assert.ok(adapterDenied(ar), `Adapter must block self-release: ${cmd}`);
  }
  const safe = runHookEnv(hook, ['guard', 'claude'], envelope('Select-String -Path notes.txt -Pattern ReleaseKillSwitch', { tool: 'PowerShell' }), { HERMES_ESTOP_PATH: estopFile });
  assert.equal(denied(safe), false, 'Read-only search mentioning ReleaseKillSwitch must pass');
});

test('5d H1: shell COM/SMTP mail sends blocked while pytest/test-mail runs pass', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'mail-shell-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP');
  const logFile = path.join(dir, 'guard.log');
  for (const cmd of [
    'powershell -Command "$o = New-Object -ComObject Outlook.Application; $m = $o.CreateItem(0); $m.Send()"',
    'python -c "import smtplib; s = smtplib.SMTP(\'smtp.example.com\'); s.sendmail(\'a\',\'b\',\'c\')"',
    'python -c "from outlook_mcp import send_confirmed_draft_by_josh; send_confirmed_draft_by_josh(\'123\')"',
  ]) {
    const cr = runHookEnv(hook, ['guard', 'claude'], envelope(cmd, { tool: 'PowerShell' }), { HERMES_ESTOP_PATH: estopFile });
    assert.ok(denied(cr), `Claude must block shell mail send: ${cmd}`);
    const ar = runHookEnv(adapterHook, ['antigravity'], JSON.stringify({ tool_name: 'run_command', tool_input: { CommandLine: cmd } }), { HERMES_ESTOP_PATH: estopFile, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logFile });
    assert.ok(adapterDenied(ar), `Adapter must block shell mail send: ${cmd}`);
  }
  for (const safeCmd of [
    'C:\\Users\\joshs\\AppData\\Local\\hermes\\hermes-agent\\venv\\Scripts\\python.exe -m pytest C:\\Users\\joshs\\AppData\\Local\\hermes\\bin\\tests\\test_outlook_mcp_drafts.py -q',
    'pytest -k test_send_confirmed_draft_by_josh',
    'node --test C:\\Users\\joshs\\ai-rules\\test-mail-guard.mjs',
    'Select-String -Path mail-guard.mjs -Pattern smtplib.SMTP',
  ]) {
    const cr = runHookEnv(hook, ['guard', 'claude'], envelope(safeCmd, { tool: 'PowerShell' }), { HERMES_ESTOP_PATH: estopFile });
    assert.equal(denied(cr), false, `Must allow safe test/read cmd: ${safeCmd}`);
  }
});

test('5e H3: -EncodedCommand, cmd ^ / PS backtick obfuscation, extended paths, and fs/pathlib unlink/rm/writeFile', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'h3-test-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP');
  const logFile = path.join(dir, 'guard.log');

  // -EncodedCommand destructive & push-to-main & undecodable blocked; benign decoded allowed
  assert.equal(decide(`powershell -EncodedCommand ${psB64('Remove-Item -Recurse -Force D:\\secrets\\a.txt')}`, { tool: 'PowerShell' }), 'deny');
  // The local-only D:/Ward Flow root is a protected root (whole git checkouts are protected too).
  assert.equal(decide(`pwsh -ec ${psB64('rm -rf "D:/Ward Flow"')}`, { tool: 'PowerShell' }), 'deny');
  assert.equal(decide('powershell -enc $payloadVar', { tool: 'PowerShell' }), 'deny');
  assert.equal(decide(`powershell -e ${psB64('Write-Host "ok"')}`, { tool: 'PowerShell' }), 'allow');
  const pushEnc = runHookEnv(hook, ['guard', 'claude'], envelope(`powershell -enc ${psB64('git push --force origin main')}`, { tool: 'PowerShell' }), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(pushEnc), 'Encoded force-push to main must be denied');

  // cmd ^ and PowerShell backtick obfuscation
  assert.equal(decide('cmd /c d^e^l D:\\sec^rets\\a.txt', { tool: 'Bash' }), 'deny');
  assert.equal(decide('Re`move-I`tem -Rec`urse D:\\sec`rets\\a.txt', { tool: 'PowerShell' }), 'deny');
  const pushCaret = runHookEnv(hook, ['guard', 'claude'], envelope('cmd /c g^it p^ush --f^orce origin m^ain', { tool: 'Bash' }), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(pushCaret), 'Caret-obfuscated push to main must be denied');
  const pushTick = runHookEnv(hook, ['guard', 'claude'], envelope('g`it p`ush --f`orce origin m`ain', { tool: 'PowerShell' }), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(pushTick), 'Backtick-obfuscated push to main must be denied');

  // Extended path prefixes \\?\ and \\.\
  assert.equal(decide('Remove-Item -Force \\\\?\\D:\\secrets\\a.txt', { tool: 'PowerShell' }), 'deny');
  assert.equal(decide('Remove-Item -Recurse \\\\.\\D:\\Backups\\old', { tool: 'PowerShell' }), 'deny');
  const extGuard = runHookEnv(adapterHook, ['antigravity'], JSON.stringify({ toolCall: { name: 'write_file', args: { Path: '\\\\?\\D:\\secrets\\x.env' } } }), { HERMES_ESTOP_PATH: estopFile, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logFile });
  assert.ok(adapterDenied(extGuard), 'Extended path write_file to D:\\secrets must be denied');

  // .unlink(, .rmdir(, fs.rm(, fs.promises.rm(, fs.promises.writeFile(
  for (const codeCmd of [
    'python -c "from pathlib import Path; Path(\'D:/secrets/a.txt\').unlink()"',
    'python -c "from pathlib import Path; Path(\'D:/Archive/old\').rmdir()"',
    'node -e "import fs from \'node:fs\'; fs.rm(\'D:/secrets/a.txt\', () => {})"',
    'node -e "import fs from \'node:fs\'; fs.promises.rm(\'D:/Backups/old\', {recursive:true})"',
  ]) {
    assert.equal(decide(codeCmd, { tool: 'Bash' }), 'deny', codeCmd);
  }
  // 19 Dec 2026 guard strip: the guard-file ask applies only under HARDSTOPS_STRICT=1 (the one-step undo).
  const guardCmd = envelope('node -e "import fs from \'node:fs\'; fs.promises.writeFile(\'C:/Users/joshs/ai-rules/protect-ward-flow.mjs\', \'x\')"', { tool: 'Bash' });
  const guardWrite = runHookEnv(hook, ['guard', 'claude'], guardCmd, { HERMES_ESTOP_PATH: estopFile, HARDSTOPS_STRICT: '1' });
  assert.match(guardWrite.stdout, /"permissionDecision":"ask"/, 'fs.promises.writeFile to guard file must trigger guard gate under HARDSTOPS_STRICT=1');
  const guardWriteDefault = runHookEnv(hook, ['guard', 'claude'], guardCmd, { HERMES_ESTOP_PATH: estopFile, HARDSTOPS_STRICT: '' });
  assert.doesNotMatch(guardWriteDefault.stdout, /"permissionDecision":"(?:ask|deny)"/, 'guard-file write is not asked by default');
});

test('5f: inspect variants independently so a sub-64k main-push is still denied when joining would exceed the bound', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'bound-join-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP');
  const cmd = 'git push origin main # ^a' + 'x'.repeat(33_000);
  const r = runHookEnv(hook, ['guard', 'claude'], envelope(cmd, { tool: 'Bash' }), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(r), 'Original inspectable main-push must stay denied after deobfuscation expands past 64k');
});

test('5g H1: shell mail inspection covers MCP process tools, commandLine, SMTP aliases, and pipeline prefixes', async t => {
  const { shellMailDecision } = await import('./mail-guard.mjs');
  const dir = mkdtempSync(path.join(os.tmpdir(), 'mail-mcp-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP');
  const smtp = "python -c \"import smtplib; s = smtplib.SMTP('smtp.example.com'); s.sendmail('a','b','c')\"";
  const alias = "python -c \"from smtplib import SMTP as Mailer; Mailer('smtp.example.com').sendmail('a','b','c')\"";
  const piped = 'Get-Content draft.txt | ForEach-Object { $o = New-Object -ComObject Outlook.Application; $m = $o.CreateItem(0); $m.Send() }';
  assert.ok(shellMailDecision(alias), 'Imported SMTP alias send must be denied');
  assert.ok(shellMailDecision(piped), 'Read-only prefix before a pipeline mail send must be denied');
  const mcp = runHookEnv(hook, ['guard', 'claude'], JSON.stringify({
    tool_name: 'mcp__desktop-commander__start_process',
    tool_input: { command: smtp },
    cwd: 'C:/Temp',
  }), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(mcp), 'Desktop Commander start_process SMTP send must be denied');
  const cli = runHookEnv(hook, ['guard', 'claude'], JSON.stringify({
    tool_name: 'PowerShell',
    tool_input: { commandLine: smtp },
    cwd: 'C:/Temp',
  }), { HERMES_ESTOP_PATH: estopFile });
  assert.ok(denied(cli), 'commandLine field SMTP send must be denied');
});

test('5h H3: nested PowerShell -Command encoded deletes and recursion-limit encoded commands are denied', () => {
  const inner = psB64('Remove-Item -Recurse -Force D:\\secrets\\a.txt');
  const nested = `powershell -Command "powershell -EncodedCommand ${inner}"`;
  assert.equal(decide(nested, { tool: 'PowerShell' }), 'deny', 'Nested -Command encoded deletion must be denied');
  let deep = 'Remove-Item -Recurse -Force D:\\secrets\\a.txt';
  for (let i = 0; i < 3; i++) deep = `powershell -EncodedCommand ${psB64(deep)}`;
  assert.equal(decide(deep, { tool: 'PowerShell' }), 'deny', 'EncodedCommand past the recursion limit must be denied as undecodable');
});

test('5i C6: fs.unlink/rm/rmdir cannot remove ESTOP', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'estop-fs-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopFile = path.join(dir, 'ESTOP');
  for (const cmd of [
    "node -e \"import fs from 'node:fs'; fs.unlink('C:/Users/joshs/AppData/Local/hermes/ESTOP', () => {})\"",
    "node -e \"import fs from 'node:fs'; fs.rm('C:/Users/joshs/AppData/Local/hermes/ESTOP')\"",
    "node -e \"import fs from 'node:fs'; fs.rm('C:/Users/joshs/AppData/Local/hermes/scripts/state/stop-all-agents.json')\"",
  ]) {
    const r = runHookEnv(hook, ['guard', 'claude'], envelope(cmd, { tool: 'Bash' }), { HERMES_ESTOP_PATH: estopFile });
    assert.ok(denied(r), `Must block ESTOP removal via ${cmd}`);
  }
});

// ---- 6. JOSA-1035: home-rooted and worktree-nesting blocks hold on any host, with no disk state ----
test('6 block: home-rooted protected folders and an unborn D:/Worktrees/<repo>/<name> block without disk state', () => {
  for (const p of [
    '~/ai-rules', '~/LocalNotes', '~/ai-rules/.git', '/home/someone/ai-rules', '/home/someone/LocalNotes', '/home/someone/Backups',
    'C:/Users/joshs/LocalNotes', 'C:/Users/joshs/ai-rules', 'C:\\Users\\joshs\\LocalNotes',
    'D:/Worktrees/Database/nonexistent-wt', 'D:/Worktrees/Other/also-not-there',
  ]) assert.equal(decide(`rm -rf ${p}`), 'deny', p);
  assert.equal(decide('Remove-Item -Recurse -Force D:\\Worktrees\\Database\\nonexistent-wt', { tool: 'PowerShell' }), 'deny');
  assert.equal(decide('rm -rf nonexistent-wt', { cwd: 'D:/Worktrees/Database' }), 'deny');
  assert.equal(decide('rm -rf ../nonexistent-wt', { cwd: 'D:/Worktrees/Database/other-wt' }), 'deny');
  assert.equal(decide('rm -rf ai-rules', { cwd: '/home/someone' }), 'deny');
});
test('6 allow: files inside those folders and file-looking names stay ordinary', () => {
  for (const p of ['~/ai-rules/notes.md', '~/LocalNotes/misc/y.md', '/home/someone/ai-rules/core.md', 'C:/Users/joshs/ai-rules/core.md', 'D:/Worktrees/x/file.txt', 'D:/Worktrees/Database/note.md'])
    assert.equal(decide(`rm ${p}`), 'allow', p);
});
test('6 deny: a git -C folder the same command creates, links or moves cannot delete an unpushed branch in the parent repo', () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'josa1035-'));
  try {
    const g = (...a) => spawnSync('git', ['-C', dir, ...a], { stdio: 'ignore', env: { ...process.env, GIT_AUTHOR_NAME: 't', GIT_AUTHOR_EMAIL: 't@t', GIT_COMMITTER_NAME: 't', GIT_COMMITTER_EMAIL: 't@t' } });
    g('init', '-q'); g('commit', '-q', '--allow-empty', '-m', 'base'); g('checkout', '-q', '-b', 'localonly'); g('commit', '-q', '--allow-empty', '-m', 'unpushed'); g('checkout', '-q', '-');
    for (const cmd of ['mkdir sub && git -C sub branch -D localonly', `ln -s ${dir} lnk && git -C lnk branch -D localonly`, `mv ${dir} moved && git -C moved branch -D localonly`, 'git -C nonexistent-sub branch -D localonly', 'mkdir -p a/b && git -C a/b branch -D localonly'])
      assert.equal(decide(cmd, { cwd: dir }), 'deny', cmd);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
