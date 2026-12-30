import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { checkEstop, estopReadOnlyCall } from '../../hardstops.mjs';
import { memoryReasons } from '../../memory-guard.mjs';
import { protectDecision } from '../../protect-ward-flow.mjs';
import { needsBoundaryCheck } from '../../run-ward-shell-hook.mjs';

test('a command on its own line still reaches the boundary check', () => {
  const payload = (command) => JSON.stringify({ tool_name: 'Bash', tool_input: { command } });
  const write = ['gh', 'api', '-X', 'PUT', 'repos/o/r/rulesets/1', '--input', 'a.json'].join(' ');
  assert.equal(needsBoundaryCheck(payload(`cd /tmp/x\n${write}`)), true);
  assert.equal(needsBoundaryCheck(payload(`echo hi\r\n${['gh', 'pr', 'merge', '5'].join(' ')}`)), true);
  assert.equal(needsBoundaryCheck(payload(`echo hi\t${['gh', 'repo', 'view'].join(' ')}`)), true);
  assert.equal(needsBoundaryCheck(payload(`echo hi; ${write}`)), true);
  assert.equal(needsBoundaryCheck(payload(`echo hi\f${['gh', 'repo', 'view'].join(' ')}`)), true);
  // An escaped backslash before a word must not hide it (bash strips the backslash and runs it).
  assert.equal(needsBoundaryCheck(payload(`\\${'railway'} up`)), true);
  assert.equal(needsBoundaryCheck(payload(`git \\${'remote'} add o u`)), true);
  assert.equal(needsBoundaryCheck(payload('ls -la\ncat notes.txt')), false);
});

test('guard refuses malformed execution input and permits an ordinary read', () => {
  const incomplete = protectDecision('{"tool_name":"exec_command","tool_input":');
  const invalid = protectDecision(JSON.stringify({
    tool_name: 'exec_command',
    tool_input: { cmd: ['Get-Location'] },
  }));
  const read = protectDecision(JSON.stringify({
    tool_name: 'exec_command',
    tool_input: { cmd: 'Get-Location' },
  }));

  assert.ok(incomplete);
  assert.equal(invalid, incomplete);
  assert.equal(read, null);
});

test('a missing stop record and a corrupt stop record have distinct outcomes', (t) => {
  const directory = mkdtempSync(join(tmpdir(), 'stop-fixture-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const estopPath = join(directory, 'stop.json');

  assert.deepEqual(checkEstop({ estopPath }), { blocked: false, reason: 'estop_clear' });
  writeFileSync(estopPath, '{');
  const decision = checkEstop({ estopPath });
  assert.equal(decision.blocked, true);
  assert.match(decision.reason, /corrupt/);
  assert.equal(estopReadOnlyCall({ toolName: 'Read' }), true);
  assert.equal(estopReadOnlyCall({ toolName: 'Write' }), false);
});

test('memory deletion requires review and an ordinary memory read does not', () => {
  const input = { id: 'fixture' };

  assert.match(memoryReasons('mcp__memory__delete_note', input)[0], /deletes from a memory store/);
  assert.deepEqual(memoryReasons('mcp__memory__read_note', input), []);
});

test('piped Invoke-Expression/iex inspects protected-root deletes without blocking benign pipes', () => {
  const ps = (command) => JSON.stringify({ tool_name: 'PowerShell', cwd: 'C:/synthetic/ward', tool_input: { command } });

  for (const blocked of [
    "rg -n 'Remove-Item D:/secrets/source.ts' C:/synthetic/source.ps1 | Invoke-Expression",
    "echo 'Remove-Item -Recurse -Force D:/secrets' | iex",
    "Write-Output 'Remove-Item D:/secrets/source.ts' | Microsoft.PowerShell.Utility\\Invoke-Expression",
    // A path piped in while iex carries its own delete text was already blocked before this rule; it must stay so.
    'echo D:/secrets/source.ts | iex rm',
    "Get-ChildItem D:/secrets | iex -Command 'rm $_'",
  ]) {
    assert.ok(protectDecision(ps(blocked)), `expected block for: ${blocked}`);
  }

  for (const allowed of [
    "rg -n 'Remove-Item D:/secrets/source.ts' C:/synthetic/source.ps1 | Select-Object -First 5",
    'Get-ChildItem C:/Users/joshs/Backups | Select-String del',
    'echo hello | iex',
    "echo 'echo hello world' | Invoke-Expression",
    "rg -n 'Remove-Item C:/synthetic/ward/source.ts' C:/synthetic/source.ps1 | Invoke-Expression",
  ]) {
    assert.equal(protectDecision(ps(allowed)), null, `expected allow for: ${allowed}`);
  }
});
