#!/usr/bin/env node
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { performance } from 'node:perf_hooks';
import { fileURLToPath } from 'node:url';
import {
  analyzePromptGaps,
  buildPerfectionDirective,
  evaluateGate,
  handleEvent,
  shouldSkipPrompt,
} from './hooks-src/prompt-perfector.mjs';

const rootDir = dirname(fileURLToPath(import.meta.url));
const hookScript = join(rootDir, 'hooks-src', 'prompt-perfector.mjs');
const casesPath = join(rootDir, 'tests', 'prompt-perfector-cases.json');
const fixture = JSON.parse(readFileSync(casesPath, 'utf8'));
assert.equal(fixture.cases.length, 20, 'Expected 20 cases in tests/prompt-perfector-cases.json');

const stateDir = mkdtempSync(join(tmpdir(), 'pp-test-state-'));
process.env.PROMPT_PERFECTOR_STATE_DIR = stateDir;

let passedChecks = 0;
function check(fn) {
  fn();
  passedChecks += 1;
}

try {
  check(() => {
    const gate = evaluateGate('Please compare caféCodex with GitHub based on reliability');
    assert.equal(gate.score, 2);
    assert.deepEqual(gate.signals, ['multi_system']);
  });
  // 1. 20-prompt parity suite: evaluateGate + async handleEvent across claude, codex, antigravity (+ unsupported gemini)
  for (const c of fixture.cases) {
    check(() => {
      const gate = evaluateGate(c.prompt);
      assert.equal(gate.trigger, c.expect_trigger, `${c.id} trigger mismatch: ${JSON.stringify(gate)}`);
      assert.equal(gate.reason, c.expected_reason, `${c.id} reason mismatch: ${JSON.stringify(gate)}`);
      assert.equal(shouldSkipPrompt(c.prompt), !c.expect_trigger, `${c.id} shouldSkipPrompt mismatch`);
      if (typeof c.expected_min_score === 'number') {
        assert.ok(gate.score >= c.expected_min_score, `${c.id} score ${gate.score} < ${c.expected_min_score}`);
      }
      if (typeof c.expected_score === 'number') {
        assert.equal(gate.score, c.expected_score, `${c.id} score ${gate.score} != ${c.expected_score}`);
      }
    });

    // Codex (stateless skipDedupe for fixture sweep)
    const codexOut = await handleEvent('codex', JSON.stringify({ prompt: c.prompt }), { skipDedupe: true });
    check(() => {
      if (c.expect_trigger) {
        assert.equal(codexOut?.hookSpecificOutput?.hookEventName, 'UserPromptSubmit', `${c.id} codex event`);
        const ctx = codexOut?.hookSpecificOutput?.additionalContext || '';
        assert.ok(ctx.includes('<prompt-perfection-protocol'), `${c.id} codex directive`);
        assert.ok(ctx.length <= 620, `${c.id} codex directive too long: ${ctx.length}`);
      } else {
        assert.equal(codexOut, null, `${c.id} codex skip must be null`);
      }
    });

    // Claude
    const claudeOut = await handleEvent('claude', JSON.stringify({ user_prompt: c.prompt }));
    check(() => {
      if (c.expect_trigger) {
        assert.equal(claudeOut?.hookSpecificOutput?.hookEventName, 'UserPromptSubmit', `${c.id} claude event`);
        const ctx = claudeOut?.hookSpecificOutput?.additionalContext || '';
        assert.ok(ctx.includes('<prompt-perfection-protocol'), `${c.id} claude directive`);
        assert.ok(ctx.length <= 620, `${c.id} claude directive too long: ${ctx.length}`);
      } else {
        assert.deepEqual(claudeOut, { continue: true, suppressOutput: true }, `${c.id} claude skip`);
      }
    });

    // Antigravity (stateless skipDedupe for fixture sweep)
    const agyOut = await handleEvent(
      'antigravity',
      JSON.stringify({ conversationId: `fixture-${c.id}`, lastUserInput: c.prompt }),
      { skipDedupe: true },
    );
    check(() => {
      if (c.expect_trigger) {
        const ctx = agyOut?.injectSteps?.[0]?.systemMessage?.systemMessage || '';
        assert.ok(ctx.includes('<prompt-perfection-protocol'), `${c.id} antigravity directive`);
        assert.ok(ctx.length <= 620, `${c.id} antigravity directive too long: ${ctx.length}`);
      } else {
        assert.deepEqual(agyOut, {}, `${c.id} antigravity skip must be {}`);
      }
    });

    // Unsupported host 'gemini' (no prompt-perfector hook) returns null
    const geminiOut = await handleEvent('gemini', JSON.stringify({ prompt: c.prompt }));
    check(() => {
      assert.equal(geminiOut, null, `${c.id} unsupported host gemini must return null`);
    });
  }

  // 2. Additional skip, precedence & gap analysis invariants
  check(() => {
    assert.equal(shouldSkipPrompt(''), true);
    assert.equal(shouldSkipPrompt('!git status'), true);
    assert.equal(shouldSkipPrompt('# note'), true);
    assert.equal(shouldSkipPrompt('raw prompt: perfect this: write a welcome email'), true);
    assert.equal(
      shouldSkipPrompt('Design a unified architecture across Antigravity, Codex, Claude, and Hermes.', { isSubagent: true }),
      true,
    );
    assert.equal(
      shouldSkipPrompt('Design a unified architecture across Antigravity, Codex, Claude, and Hermes.', {
        existing_context: '<prompt-perfection-protocol v="2">prior</prompt-perfection-protocol>',
      }),
      true,
    );

    const c04 = fixture.cases.find((c) => c.id === 'C04');
    const c04Gaps = analyzePromptGaps(c04.prompt);
    assert.ok(c04Gaps.includes('domain-clinical'));
    assert.ok(c04Gaps.includes('missing-output-shape'));
    assert.ok(c04Gaps.length <= 3);

    const c07 = fixture.cases.find((c) => c.id === 'C07');
    assert.ok(analyzePromptGaps(c07.prompt).includes('vague-scope'));

    const directive = buildPerfectionDirective(c04Gaps);
    assert.ok(directive.includes('<prompt-perfection-protocol v="2">'));
    assert.ok(directive.includes('Perfected Brief'));
  });

  // 3. Antigravity deduplication & zero raw-prompt storage
  const convId = 'conv-test-123';
  const c01Prompt = fixture.cases.find((c) => c.id === 'C01').prompt;
  const c02Prompt = fixture.cases.find((c) => c.id === 'C02').prompt;

  const r1 = await handleEvent('antigravity', JSON.stringify({ conversationId: convId, lastUserInput: c01Prompt }));
  const r2 = await handleEvent('antigravity', JSON.stringify({ conversationId: convId, lastUserInput: c01Prompt }));
  const r3 = await handleEvent('antigravity', JSON.stringify({ conversationId: convId, lastUserInput: c02Prompt }));
  check(() => {
    assert.ok(r1?.injectSteps?.[0]?.systemMessage?.systemMessage?.includes('<prompt-perfection-protocol'));
    assert.deepEqual(r2, {}, 'Same prompt in same Antigravity conversation must dedupe to {}');
    assert.ok(r3?.injectSteps?.[0]?.systemMessage?.systemMessage?.includes('<prompt-perfection-protocol'));

    const stateFiles = readdirSync(stateDir);
    assert.equal(stateFiles.length, 1);
    const rawState = readFileSync(join(stateDir, stateFiles[0]), 'utf8');
    assert.ok(!rawState.includes(c01Prompt) && !rawState.includes(c02Prompt), 'State file must never store raw prompt text');
    assert.ok(rawState.includes('lastPromptHash'));
  });

  // 3b. Codex deduplication keyed on session_id / thread_id; no id means never dedupe
  const cxSid1 = await handleEvent('codex', JSON.stringify({ session_id: 'codex-sess-1', prompt: c01Prompt }));
  const cxSid2 = await handleEvent('codex', JSON.stringify({ session_id: 'codex-sess-1', prompt: c01Prompt }));
  const cxSid3 = await handleEvent('codex', JSON.stringify({ session_id: 'codex-sess-1', prompt: c02Prompt }));
  const cxThread1 = await handleEvent('codex', JSON.stringify({ thread_id: 'codex-thread-1', prompt: c01Prompt }));
  const cxThread2 = await handleEvent('codex', JSON.stringify({ thread_id: 'codex-thread-1', prompt: c01Prompt }));
  const cxDef1 = await handleEvent('codex', JSON.stringify({ prompt: c02Prompt }));
  const cxDef2 = await handleEvent('codex', JSON.stringify({ prompt: c02Prompt }));
  check(() => {
    assert.ok(cxSid1?.hookSpecificOutput?.additionalContext?.includes('<prompt-perfection-protocol'));
    assert.equal(cxSid2, null, 'Same prompt in same Codex session_id must dedupe to null');
    assert.ok(cxSid3?.hookSpecificOutput?.additionalContext?.includes('<prompt-perfection-protocol'));
    assert.ok(cxThread1?.hookSpecificOutput?.additionalContext?.includes('<prompt-perfection-protocol'));
    assert.equal(cxThread2, null, 'Same prompt in same Codex thread_id must dedupe to null');
    assert.ok(cxDef1?.hookSpecificOutput?.additionalContext?.includes('<prompt-perfection-protocol'));
    assert.ok(cxDef2?.hookSpecificOutput?.additionalContext?.includes('<prompt-perfection-protocol'), 'Codex without a session/thread id must never dedupe');
  });

  // 4. Malformed & oversized inputs fail open
  const badAgy = await handleEvent('antigravity', '{bad json');
  const badClaude = await handleEvent('claude', '{bad json');
  const badCodex = await handleEvent('codex', '{bad json');
  const huge = JSON.stringify({ prompt: 'a'.repeat(70000) });
  const hugeCodex = await handleEvent('codex', huge);
  check(() => {
    assert.deepEqual(badAgy, {});
    assert.deepEqual(badClaude, { continue: true, suppressOutput: true });
    assert.equal(badCodex, null);
    assert.equal(hugeCodex, null);
  });

  // 5. Real CLI subprocess execution across all 3 active hosts
  for (const [host, payload] of [
    ['antigravity', { conversationId: 'cli-sub-1', lastUserInput: c01Prompt }],
    ['codex', { session_id: 'cli-sub-codex', prompt: c01Prompt }],
    ['claude', { prompt: c01Prompt }],
  ]) {
    const stdout = execFileSync(process.execPath, [hookScript, host], {
      input: JSON.stringify(payload),
      encoding: 'utf8',
      env: { ...process.env, PROMPT_PERFECTOR_STATE_DIR: stateDir },
    });
    check(() => {
      const parsed = JSON.parse(stdout);
      const body =
        host === 'antigravity'
          ? parsed?.injectSteps?.[0]?.systemMessage?.systemMessage
          : parsed?.hookSpecificOutput?.additionalContext;
      assert.ok(body && body.includes('<prompt-perfection-protocol'), `CLI trigger failed for host ${host}`);
    });
  }

  // BOM-prefixed real hook entry points must recognise requested formats.
  for (const host of ['antigravity', 'codex', 'claude']) {
    for (const [index, { prompt, missing_shape }] of fixture.output_shape_cases.entries()) {
      const payload = host === 'antigravity'
        ? { conversationId: 'output-shape-' + index, lastUserInput: prompt }
        : { prompt };
      const stdout = execFileSync(process.execPath, [hookScript, host], {
        input: '\uFEFF' + JSON.stringify(payload),
        encoding: 'utf8',
        env: { ...process.env, PROMPT_PERFECTOR_STATE_DIR: stateDir },
      });
      check(() => {
        assert.equal(analyzePromptGaps(prompt).includes('missing-output-shape'), missing_shape);
        const parsed = JSON.parse(stdout);
        const directive = host === 'antigravity'
          ? parsed?.injectSteps?.[0]?.systemMessage?.systemMessage
          : parsed?.hookSpecificOutput?.additionalContext;
        assert.ok(directive?.includes('<prompt-perfection-protocol'));
        assert.equal(directive.includes('use answer-first plain English structure'), missing_shape);
        assert.ok(directive.includes('the requested output format permits it'));
        assert.ok(!directive.includes(prompt), 'advice must never echo the prompt');
      });
    }
  }

  const s01Prompt = fixture.cases.find((c) => c.id === 'S01').prompt;
  const codexQuiet = execFileSync(process.execPath, [hookScript, 'codex'], {
    input: JSON.stringify({ prompt: s01Prompt }),
    encoding: 'utf8',
  });
  const agyQuiet = execFileSync(process.execPath, [hookScript, 'antigravity'], {
    input: JSON.stringify({ conversationId: 'cli-sub-skip', lastUserInput: s01Prompt }),
    encoding: 'utf8',
  });
  const claudeQuiet = execFileSync(process.execPath, [hookScript, 'claude'], {
    input: JSON.stringify({ prompt: s01Prompt }),
    encoding: 'utf8',
  });
  check(() => {
    assert.equal(codexQuiet.trim(), '');
    assert.deepEqual(JSON.parse(agyQuiet), {});
    assert.deepEqual(JSON.parse(claudeQuiet), { continue: true, suppressOutput: true });
  });

  // 6. Performance benchmark across all 20 prompts (must average and max < 50ms in-process)
  // Warm up JIT once
  for (const c of fixture.cases) {
    evaluateGate(c.prompt);
  }
  const perPromptMs = [];
  for (const c of fixture.cases) {
    const samples = Array.from({ length: 5 }, () => {
      const t0 = performance.now();
      const g = evaluateGate(c.prompt);
      if (g.trigger) {
        const gaps = analyzePromptGaps(g.body || c.prompt);
        buildPerfectionDirective(gaps, g.reason);
      }
      return performance.now() - t0;
    }).sort((a, b) => a - b);
    perPromptMs.push(samples[2]); // One scheduler pause does not set the gate result.
  }
  const totalMs = perPromptMs.reduce((a, b) => a + b, 0);
  const avgMs = totalMs / perPromptMs.length;
  const maxMs = Math.max(...perPromptMs);
  check(() => {
    assert.ok(avgMs < 50, `Expected avg < 50ms, got ${avgMs.toFixed(4)}ms`);
    assert.ok(maxMs < 50, `Expected max < 50ms, got ${maxMs.toFixed(4)}ms`);
  });

  console.log(
    `BENCHMARK 20 prompt medians: total=${totalMs.toFixed(4)}ms avg=${avgMs.toFixed(4)}ms max=${maxMs.toFixed(4)}ms`,
  );
  console.log(`PASS: ${passedChecks} checks across 20-prompt fixture + host/CLI/benchmark checks`);
} finally {
  rmSync(stateDir, { recursive: true, force: true });
}
