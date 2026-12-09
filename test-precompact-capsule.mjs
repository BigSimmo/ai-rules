import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import { buildCapsule, handleHookPayload, preCompactOutput, sanitizeText } from './precompact-capsule.mjs';

test('#26 precompact-capsule builds sanitized multi-host capsules and merges checkpoint', () => {
  const tmp = mkdtempSync(path.join(os.tmpdir(), 'precompact-test-'));
  try {
    const repoDir = path.join(tmp, 'demo-repo');
    const cpDir = path.join(tmp, 'checkpoints');
    const stateDir = path.join(tmp, 'art-state');
    mkdirSync(repoDir, { recursive: true });
    mkdirSync(cpDir, { recursive: true });

    const normCwd = path.resolve(repoDir).replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
    const key = createHash('sha256').update(normCwd).digest('hex').slice(0, 12);
    writeFileSync(
      path.join(cpDir, `${key}.json`),
      JSON.stringify({
        task_ref: 'task-44-demo',
        current_step: 2,
        total_steps: 4,
        status: 'in_progress',
        goal: 'Test sk-proj-secret1234567890abcdef and UMRN A1234567 redaction',
        next_step: 'Verify multi-host output',
      }),
      'utf8',
    );

    const capsule = buildCapsule({ cwd: repoDir, checkpointDir: cpDir, trigger: 'precompact' });
    assert.match(capsule, /<precompact-state-capsule>/);
    assert.match(capsule, /Checkpoint: task-44-demo \| Step 2\/4 \(in_progress\)/);
    assert.ok(!capsule.includes('sk-proj-secret1234567890abcdef'), 'raw key must be redacted');
    assert.ok(!capsule.includes('A1234567'), 'UMRN must be redacted');

    assert.ok(!sanitizeText('Bearer abcdefghijklmnopqrstuvwx').includes('abcdefghijklmnopqrstuvwx'));

    const claudeOut = preCompactOutput(JSON.stringify({ cwd: repoDir, checkpointDir: cpDir }));
    assert.equal(claudeOut.hookSpecificOutput.hookEventName, 'PreCompact');
    assert.match(claudeOut.hookSpecificOutput.additionalContext, /<precompact-state-capsule>/);

    const agFirst = handleHookPayload(
      JSON.stringify({ cwd: repoDir, checkpointDir: cpDir, initialNumSteps: 40 }),
      { host: 'antigravity', stateDir },
    );
    assert.ok(Array.isArray(agFirst.injectSteps) && agFirst.injectSteps.length === 1);
    assert.ok(existsSync(path.join(stateDir, 'scratch', '.precompact-capsule.txt')));

    const agRepeatSameBucket = handleHookPayload(
      JSON.stringify({ cwd: repoDir, checkpointDir: cpDir, initialNumSteps: 45 }),
      { host: 'antigravity', stateDir },
    );
    assert.deepEqual(agRepeatSameBucket, {});

    const gemPre = handleHookPayload(
      JSON.stringify({ cwd: repoDir, checkpointDir: cpDir }),
      { host: 'gemini-precompress', stateDir },
    );
    assert.match(gemPre.systemMessage, /<precompact-state-capsule>/);

    const gemResume1 = handleHookPayload(
      JSON.stringify({ cwd: repoDir, checkpointDir: cpDir }),
      { host: 'gemini-resume', stateDir },
    );
    assert.equal(gemResume1.hookSpecificOutput.hookEventName, 'SessionStart');
    assert.ok(existsSync(path.join(stateDir, 'scratch', '.precompact-capsule.consumed')));
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
});
