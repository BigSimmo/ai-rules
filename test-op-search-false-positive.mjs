// Josh, 12 Dec 2026: searches that only mention "op read" are data, not a 1Password read.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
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
    'op --format=json item get Foo',
    'op --format json read op://v/i/f',
    'op --cache read op://v/i/f',
    'op --vault my-vault --account-id my-acct item get Foo',
    'op --vault=my-vault --format=json document get Bar',
    'op --env-file=.env.local run -- printenv',
    '"C:\\Program Files\\1Password CLI\\op.exe" --session-token my-tok read op://v/i/f',
    "'/usr/local/bin/op' --account-id my-acct inject -i in.tpl",
  ]) assert.match(String(decide(c)?.reason ?? decide(c)), /1Password secret retrieval/, c);
});

test('non-secret op metadata commands stay allowed', () => {
  for (const c of ['op --version', 'op whoami', 'op vault list', 'op item list']) {
    assert.equal(decide(c), null, c);
  }
});

test('onepassword_cli_secret_regex stays linear on 30 KB adversarial flag sequences and matches fallback', () => {
  const spec = JSON.parse(readFileSync(new URL('./sensitive-patterns.json', import.meta.url), 'utf8'));
  const pattern = spec.browser_and_secret_shell_guards.onepassword_cli_secret_regex;
  const guardSrc = readFileSync(new URL('./browser-secret-guard.mjs', import.meta.url), 'utf8');
  const m = /onepassword_cli_secret_regex:\s*\n\s*'((?:\\'|[^'])*)'/.exec(guardSrc);
  assert.ok(m, 'DEFAULT_SHELL_PATTERNS.onepassword_cli_secret_regex missing');
  assert.equal(m[1].replaceAll('\\\\', '\\').replaceAll("\\'", "'"), pattern);

  const re = new RegExp(pattern, 'i');
  const attacks = [
    'op ' + '--a-b '.repeat(5000) + 'list',
    'op ' + '--a=1 '.repeat(5000) + 'list',
    'op ' + '--- '.repeat(7500) + 'list',
    'op ' + '-a '.repeat(10000) + 'list',
    'op ' + '--flag val-1 '.repeat(2500) + 'list',
  ];
  for (const input of attacks) {
    const t0 = performance.now();
    assert.equal(re.test(input), false);
    const dt = performance.now() - t0;
    assert.ok(dt < 25, `regex took ${dt.toFixed(2)} ms on ${input.length}-byte input`);
  }
});
