// Josh, 12 Dec 2026: searches that only mention "op read" are data, not a 1Password read.
import test from 'node:test';
import assert from 'node:assert/strict';
import { browserSecretDecision } from './browser-secret-guard.mjs';

const decide = command => browserSecretDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: 'C:/Temp' }));

test('search-only pipelines that mention op read are allowed', () => {
  for (const c of [
    'grep -rn "op read" hooks 2>/dev/null | sort | head -20',
    "rg -n 'op item get' . | wc -l",
    `git -C C:/x grep -n "op run" -- '*.ps1' | head`,
  ]) assert.equal(browserSecretDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command: c }, cwd: 'C:/Temp' })), null, c);
});

test('real 1Password secret reads stay blocked', () => {
  for (const c of [
    'op read op://vault/x/y',
    'grep x f | op read op://a/b/c',
    'grep x $(op read op://a/b/c)',
    'rg --pre op read x',
    "rg '--pre=op' read x",
    'grep x f & op read op://v/x/y',
    'echo hi; op read op://a',
    "Get-Content x.txt | Select-Object @{n='v';e={op read op://a/b/c}}",
    "gc x.txt | Format-Table { op read op://a/b/c }",
  ]) assert.match(String(decide(c)?.reason ?? decide(c)), /1Password secret retrieval/, c);
});
