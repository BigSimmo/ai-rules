// Stage 1 lane F (standing yes): D:/Backups and D:/Ward Flow are protected deletion targets, with D:/secrets.
//   node --test test-lane-f-protected-targets.mjs
// Synthetic envelopes only; no command is executed.
import assert from 'node:assert/strict';
import test from 'node:test';
import { protectDecision } from './protect-ward-flow.mjs';

const decide = command => (protectDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: 'C:/Temp' })) ? 'deny' : 'allow');

test('deleting D:/Backups, D:/Ward Flow or D:/secrets is blocked', () => {
  for (const c of ['rm -rf D:/Backups/old', 'rm -rf "D:/Ward Flow"', 'rm -rf /d/Backups', 'rm -rf D:/secrets'])
    assert.equal(decide(c), 'deny', c);
});
test('listing them and look-alike names stay allowed', () => {
  for (const c of ['ls D:/Backups', 'cat "D:/Ward Flow/readme.txt"', 'rm -rf D:/Backups2-old', 'rm -rf D:/Temp/claude/x'])
    assert.equal(decide(c), 'allow', c);
});
