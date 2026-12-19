// 19 Dec 2026 guard strip (josh: "remove all the guards and rules you can ... while also ensuring you keep the core
// useful ones"): protect-ward-flow.mjs defaults, and HARDSTOPS_STRICT=1 as the one-step undo.
//   node --test test-guard-strip-pc.mjs
// Synthetic envelopes only; no command is executed.
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { estopDecision, guardFileDecision, protectDecision } from './protect-ward-flow.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const fixtureDir = path.join(here, 'fixtures', 'emergency-stop');

function withStrict(value, fn) {
  const prev = process.env.HARDSTOPS_STRICT;
  if (value === undefined) delete process.env.HARDSTOPS_STRICT; else process.env.HARDSTOPS_STRICT = value;
  try { return fn(); } finally { if (prev === undefined) delete process.env.HARDSTOPS_STRICT; else process.env.HARDSTOPS_STRICT = prev; }
}
const both = fn => ({ dflt: withStrict(undefined, fn), strict: withStrict('1', fn) });
const shell = (command, tool = 'Bash', cwd = 'C:/Temp') => JSON.stringify({ tool_name: tool, tool_input: { command }, cwd });
const del = (command, tool = 'Bash') => (protectDecision(shell(command, tool)) ? 'deny' : 'allow');

test('guard-file edits and tripwire control are allowed by default and asked under HARDSTOPS_STRICT=1', () => {
  for (const raw of [
    shell('echo x > C:/Users/joshs/ai-rules/browser-secret-guard.mjs'),
    shell('powershell -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 -Accept', 'PowerShell'),
    shell('powershell -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 -Init -PauseHours 2', 'PowerShell'),
  ]) {
    const r = both(() => guardFileDecision(raw));
    assert.equal(r.dflt, null, raw);
    assert.ok(r.strict?.reason, `strict: ${raw}`);
  }
});

test('the WA Health permission record and Backups overwrites stay asked by default', () => {
  const perm = 'C:/Users/x/AppData/Local/hermes/healthwa/PERMISSIONS.md';
  for (const raw of [
    JSON.stringify({ tool_name: 'Edit', tool_input: { file_path: perm } }),
    shell('Set-Content -Path $env:LOCALAPPDATA\\hermes\\healthwa\\PERMISSIONS.md -Value x', 'PowerShell'),
    shell(`echo overwrite > "${perm}"`),
    JSON.stringify({ tool_name: 'apply_patch', tool_input: `*** Begin Patch\n*** Update File: ${perm}\n*** End Patch` }),
  ]) {
    const r = withStrict(undefined, () => guardFileDecision(raw));
    assert.match(r?.reason ?? '', /PERMISSIONS/, raw);
  }
  assert.equal(withStrict(undefined, () => guardFileDecision(shell(`cat "${perm}"`))), null, 'reading it is fine');
});

test('protected-root deletes stay refused in both modes; worktree, branch and discard checks also stay on (they lose unpushed work)', () => {
  for (const c of ['rm -rf D:/Backups/old', 'rm -rf D:/secrets', 'rm -rf D:/Archive/x', 'rm -rf "D:/Ward Flow"',
    'Remove-Item -Recurse -Force C:/Users/joshs/Backups/old', 'rm -rf /d/secrets/a.txt']) {
    const r = both(() => del(c));
    assert.equal(r.dflt, 'deny', c);
    assert.equal(r.strict, 'deny', c);
  }
  for (const c of ['git worktree remove --force D:/Worktrees/made-up', 'git worktree remove -ff D:/Worktrees/made-up', 'git worktree move D:/Worktrees/a D:/Worktrees/b', 'rm -rf D:/Worktrees/made-up-repo']) {
    const r = both(() => del(c));
    assert.equal(r.dflt, 'deny', c);
    assert.equal(r.strict, 'deny', `strict: ${c}`);
  }
  const ws = JSON.stringify({ tool_name: 'mcp__ccd__discard_kept_worktree', tool_input: { discard_changes: true } });
  assert.ok(withStrict(undefined, () => protectDecision(ws)));
  assert.ok(withStrict('1', () => protectDecision(ws)));
});

test('Edge Hub offline is an alert only by default; a cached or local active ESTOP still blocks', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'strip-estop-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const estopPath = path.join(dir, 'ESTOP');
  const now = Date.parse('2026-12-08T03:35:00+08:00');
  const opts = { estopPath, edgeCachePath: path.join(fixtureDir, 'offline-over-5m.json'), now, warn: () => {} };
  const send = { tool_name: 'mcp__outlook_local__send_mail', tool_input: { to: 'a@b.com' } };
  const push = { tool_name: 'Bash', tool_input: { command: 'git push origin feature-x' } };
  const r = both(() => [estopDecision(send, opts), estopDecision(push, { ...opts, isUnattended: false })]);
  assert.deepEqual(r.dflt, [null, null]);
  assert.match(r.strict[0] ?? '', /unreachable/);
  assert.match(r.strict[1] ?? '', /unreachable/, 'strict: git push counts as delete while offline');
  writeFileSync(estopPath, JSON.stringify({ schema_version: 2, active: true, reason: 'test', created_at: '2026-12-08T03:30:00+08:00' }));
  assert.ok(withStrict(undefined, () => estopDecision(send, opts)), 'local ESTOP is enforced by default');
  assert.match(withStrict(undefined, () => estopDecision({ tool_name: 'Bash', tool_input: { command: 'node scripts/estop.mjs release' } }, { estopPath: path.join(dir, 'none') })) ?? '', /self-release/);
});

test('prod.mjs on/open runs by default and is refused under HARDSTOPS_STRICT=1', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'strip-prod-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const run = command => estopDecision({ tool_name: 'Bash', tool_input: { command } }, { estopPath: path.join(dir, 'none') });
  for (const c of ['node scripts/prod.mjs on', 'node scripts/prod.mjs open --for 2h']) {
    const r = both(() => run(c));
    assert.equal(r.dflt, null, c);
    assert.match(r.strict ?? '', /production window/, c);
  }
});
