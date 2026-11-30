#!/usr/bin/env node
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  analyzePromptGaps,
  buildPerfectionDirective,
  handleEvent,
  shouldSkipPrompt,
} from './hooks-src/prompt-perfector.mjs';

const hookScript = join(dirname(fileURLToPath(import.meta.url)), 'hooks-src', 'prompt-perfector.mjs');
const stateDir = mkdtempSync(join(tmpdir(), 'pp-test-state-'));
process.env.PROMPT_PERFECTOR_STATE_DIR = stateDir;

try {
  // 1. Skip logic
  assert.equal(shouldSkipPrompt(''), true);
  assert.equal(shouldSkipPrompt('/archive'), true);
  assert.equal(shouldSkipPrompt('!git status'), true);
  assert.equal(shouldSkipPrompt('# note'), true);
  assert.equal(shouldSkipPrompt('ok'), true);
  assert.equal(shouldSkipPrompt('yes, go ahead!'), true);
  assert.equal(shouldSkipPrompt('Thanks!'), true);
  assert.equal(shouldSkipPrompt('Please run verbatim / raw prompt on this file'), true);
  assert.equal(shouldSkipPrompt('skip prompt perfection and fix typo'), true);
  assert.equal(shouldSkipPrompt('Fix it?'), false);
  assert.equal(shouldSkipPrompt('improve it'), false);
  assert.equal(shouldSkipPrompt('Change it'), false);
  assert.equal(shouldSkipPrompt('Delete it'), false);
  assert.equal(shouldSkipPrompt('Compare it'), false);
  assert.equal(shouldSkipPrompt('Build a new hook for shared agents', { isSubagent: true }), true);
  assert.equal(shouldSkipPrompt('can you improve my script and add tests etc'), false);

  // 2. Gap analysis
  const roughGaps = analyzePromptGaps('can you improve my script and add features etc');
  assert.ok(roughGaps.includes('vague-scope'), `expected vague-scope in ${roughGaps}`);
  assert.ok(roughGaps.includes('missing-verification'), `expected missing-verification in ${roughGaps}`);
  assert.ok(roughGaps.includes('domain-coding'), `expected domain-coding in ${roughGaps}`);

  assert.ok(analyzePromptGaps('Analyze this log').includes('missing-output-shape'));
  assert.ok(analyzePromptGaps('Give an analysis of this log').includes('missing-output-shape'));

  const clinicalGaps = analyzePromptGaps('Draft a clinical letter for this patient admission');
  assert.ok(clinicalGaps.includes('domain-clinical'));
  assert.ok(clinicalGaps.includes('missing-constraints'));
  assert.ok(clinicalGaps.includes('missing-output-shape'));

  const directive = buildPerfectionDirective(roughGaps);
  assert.ok(directive.includes('<prompt-perfection-protocol>'));
  assert.ok(directive.includes('Perfected Brief'));
  assert.ok(directive.includes('vague-scope'));

  // 3. Antigravity deduplication & zero raw-prompt storage
  const convId = 'conv-test-123';
  const prompt1 = 'Please build a shared hook and test it across all agents etc';
  const r1 = handleEvent('antigravity', JSON.stringify({ conversationId: convId, lastUserInput: prompt1 }));
  assert.ok(r1?.injectSteps?.[0]?.systemMessage?.systemMessage?.includes('<prompt-perfection-protocol>'));

  const r2 = handleEvent('antigravity', JSON.stringify({ conversationId: convId, lastUserInput: prompt1 }));
  assert.deepEqual(r2, {}, 'Same prompt in same Antigravity conversation must dedupe to {}');

  const prompt2 = 'Now write a summary table of the deployment results';
  const r3 = handleEvent('antigravity', JSON.stringify({ conversationId: convId, lastUserInput: prompt2 }));
  assert.ok(r3?.injectSteps?.[0]?.systemMessage?.systemMessage?.includes('<prompt-perfection-protocol>'));

  const stateFiles = readdirSync(stateDir);
  assert.equal(stateFiles.length, 1);
  const rawState = readFileSync(join(stateDir, stateFiles[0]), 'utf8');
  assert.ok(!rawState.includes(prompt1) && !rawState.includes(prompt2), 'State file must never store raw prompt text');
  assert.ok(rawState.includes('lastPromptHash'));

  // 4. Codex and Claude host adapters
  const codexFire = handleEvent('codex', JSON.stringify({ prompt: 'Refactor the shared script and verify' }));
  assert.equal(codexFire?.hookSpecificOutput?.hookEventName, 'UserPromptSubmit');
  assert.ok(codexFire?.hookSpecificOutput?.additionalContext?.includes('<prompt-perfection-protocol>'));

  const codexSkip = handleEvent('codex', JSON.stringify({ prompt: 'ok' }));
  assert.equal(codexSkip, null);

  const claudeFire = handleEvent('claude', JSON.stringify({ user_prompt: 'Build the new feature and test it' }));
  assert.equal(claudeFire?.hookSpecificOutput?.hookEventName, 'UserPromptSubmit');

  const claudeSkip = handleEvent('claude', JSON.stringify({ prompt: '/plan' }));
  assert.deepEqual(claudeSkip, { continue: true, suppressOutput: true });

  // 5. Malformed & oversized inputs fail open
  assert.deepEqual(handleEvent('antigravity', '{bad json'), {});
  assert.deepEqual(handleEvent('claude', '{bad json'), { continue: true, suppressOutput: true });
  assert.equal(handleEvent('codex', '{bad json'), null);
  const huge = JSON.stringify({ prompt: 'a'.repeat(70000) });
  assert.equal(handleEvent('codex', huge), null);

  // 6. Real CLI subprocess execution across all 3 hosts
  for (const [host, payload] of [
    ['antigravity', { conversationId: 'cli-sub-1', lastUserInput: 'Upgrade my workflow and fix issues etc' }],
    ['codex', { prompt: 'Upgrade my workflow and fix issues etc' }],
    ['claude', { prompt: 'Upgrade my workflow and fix issues etc' }],
  ]) {
    const stdout = execFileSync(process.execPath, [hookScript, host], {
      input: JSON.stringify(payload),
      encoding: 'utf8',
      env: { ...process.env, PROMPT_PERFECTOR_STATE_DIR: stateDir },
    });
    const parsed = JSON.parse(stdout);
    const body =
      host === 'antigravity'
        ? parsed?.injectSteps?.[0]?.systemMessage?.systemMessage
        : parsed?.hookSpecificOutput?.additionalContext;
    assert.ok(body && body.includes('<prompt-perfection-protocol>'), `CLI failed for host ${host}`);
  }

  // Codex skip emits empty stdout (exit 0)
  const codexQuiet = execFileSync(process.execPath, [hookScript, 'codex'], {
    input: JSON.stringify({ prompt: 'yes' }),
    encoding: 'utf8',
  });
  assert.equal(codexQuiet.trim(), '');

  console.log('PASS: all prompt-perfector hook tests passed');
} finally {
  rmSync(stateDir, { recursive: true, force: true });
}
