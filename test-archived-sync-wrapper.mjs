import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const path = new URL('./archive/sync-and-sign.ps1', import.meta.url);
const source = readFileSync(path, 'utf8').replaceAll('\r\n', '\n');

test('archived wrapper cannot launch the old alignment, alert or sign-off steps', () => {
  assert.doesNotMatch(source, /alignment-check\.py|alignment-watch\.ps1|refresh-manifest\.py|--write/);
  assert.match(source, /if \(-not \$CheckOnly\) \{[\s\S]*?exit 2\n\}/);
  assert.match(source, /Release, alignment and alerts were not run/);
});

test('each retained external invocation checks its exit status before the final success', () => {
  const steps = source.match(/^Invoke-Step "[^"]+" \{\n[^\n]*\n[^\n]*\n\}/gm) ?? [];
  assert.equal(steps.length, 4);
  for (const step of steps) assert.match(step, /if \(\$LASTEXITCODE -ne 0\) \{ throw /);
  assert.match(source, /catch \{[\s\S]*?exit 1\n    \}/);
  assert.match(source, /Drift and freshness checks passed[\s\S]*?\nexit 0\s*$/);
});
