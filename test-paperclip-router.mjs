#!/usr/bin/env node
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { buildRoutingDirective, evaluateRouting, handleEvent } from './hooks-src/paperclip-router.mjs';

for (const request of ['Please edit JOSA-2139', 'Update a Paperclip task', 'Please update the status of JOSA-2139', 'Review the evidence and close JOSA-2139', 'Resolve this Paperclip job', 'Can you update the Paperclip task?']) {
  const route = evaluateRouting(request);
  assert.equal(route.reason, 'trigger:task_edit');
  const hint = buildRoutingDirective(route.reason);
  assert.match(hint, /paperclipMe.*paperclipUpdateIssue.*proof-backed closure/);
  assert.match(hint, /field edits alone.*paperclip_update_task/);
  assert.match(hint, /switch identities to overcome a denial/);
  assert.match(hint, /adapter owns updates/);
  assert.match(hint, /Never post agent comments/);
  assert.doesNotMatch(hint, /JOSA-2139|handoff --from/);
}
for (const request of ['Close JOSA-2139-updater.exe', 'Do not edit JOSA-2139', 'Edit my notes about JOSA-2139', 'Explain how to close JOSA-2139']) {
  assert.notEqual(evaluateRouting(request).reason, 'trigger:task_edit');
}

for (const request of [
  'Add a comment to JOSA-2081', 'Please post a progress note on JOSA-2081',
  'Can you comment on the Paperclip task?', 'Leave an update for JOSA-2081',
  'Paperclip rejected a comment with 403', 'Paperclip returned 403',
  'Ok.., please can you find why Paperclip rejected it',
  'Cross-issue writes need a run to attribute them to',
]) {
  const route = evaluateRouting(request);
  assert.equal(route.reason, 'trigger:task_comment', request);
  const hint = buildRoutingDirective(route.reason);
  assert.match(hint, /own run-scoped client/);
  assert.match(hint, /paperclipMe.*unlocked tasks/);
  assert.match(hint, /read back before any retry/);
  assert.doesNotMatch(hint, /paperclip_update_task|paperclip_add_comment|JOSA-2081/);
}
for (const request of [
  'Do not comment on JOSA-2081', 'Comment on JOSA-2081-file.txt',
  'Explain how to comment on JOSA-2081', '"Paperclip returned 403"',
  'Skip Paperclip. Add a comment to JOSA-2081', 'Add a comment to my draft about JOSA-2081',
]) assert.equal(evaluateRouting(request).trigger, false, request);

for (const request of ['Post a comment in Paperclip on JOSA-2081', 'Use Paperclip to post a comment on JOSA-2081', '/paperclip comment on JOSA-2081']) {
  const route = evaluateRouting(request);
  assert.equal(route.trigger, true, request);
  const hint = buildRoutingDirective(route.reason);
  assert.match(hint, /own run-scoped client or managing adapter/);
  assert.match(hint, /Never post comments, approvals or closures as Josh/);
}

// 1. Positive triggers
for (const text of [
  'Please ask Codex to review this diff when done',
  'Hand this over to hermes-cloud for deployment verification',
  'Can we get a second opinion from Claude Code on this bug?',
  'Check Paperclip status for open issues',
  '/paperclip list my open tasks',
  'I am stuck and need help from another agent on this timeout',
  'Run parallel agents to audit both services',
  'Please keep this task alive across sessions',
  'Track this multi-session migration',
  'Have Codex review this PR',
  'Can we have Hermes Cloud check the tunnel?',
  'Do not ask Codex to work on this. Ask Claude Code instead.',
  'Ask grokbot to research this API',
  'Ask Grok to review this',
  'Ask Grok CLI to research this',
  'Have grokbot check the docs',
]) {
  const res = evaluateRouting(text, {});
  assert.equal(res.trigger, true, `Expected trigger for: ${text} (got ${res.reason})`);
}

// 2. Non-triggers (normal tasks, short acks, slash commands, opt-out)
for (const text of [
  'ok',
  'thanks',
  '/compact',
  'Fix the typo in README.md and run tests',
  'Do not use paperclip for this quick edit',
  'Do not route this through Paperclip',
  'Do not ask Codex to work on this',
  'Do not ask grokbot to handle this',
  'Do not have Codex review this',
  "Don't send this to Hermes Cloud",
  'I have Codex installed but it is not working',
  'I have grokbot installed locally',
  'I grok the issue, please send me the report',
  'What is the capital of Australia?',
]) {
  const res = evaluateRouting(text, {});
  assert.equal(res.trigger, false, `Expected skip for: ${text} (got ${res.reason})`);
}

// 3. Secret / private-marker / UMRN-with-name suppression even if peer/paperclip mentioned
for (const text of [
  'Ask codex to summarize referral for Patient: Jane Citizen, UMRN A1234567',
  'Use paperclip to store this api key for hermes',
  'Ask codex to review <private>my note</private>',
]) {
  const res = evaluateRouting(text, {});
  assert.equal(res.trigger, false, `Expected secret/PHI skip for: ${text}`);
  assert.equal(res.reason, 'skip:secret_or_phi');
}

// 3a. Josh, 10 Dec 2026: WA Health and work-mail content may go to Paperclip; only UMRN/MRN with a name is refused.
for (const text of [
  'Check UMRN 123456 in Outlook Drafts and ask hermes',
  'Ask codex to summarize referral for UMRN A1234567',
  'Use paperclip for Patient: Jane Citizen, DOB 12/03/1980 clinical note cleanup',
  'Ask hermes to triage my work mail drafts',
]) {
  const res = evaluateRouting(text, {});
  assert.notEqual(res.reason, 'skip:secret_or_phi', `Expected no content skip for: ${text}`);
  assert.equal(res.trigger, true, `Expected routing for: ${text} (got ${res.reason})`);
}

// 3a2. Option A near-misses: a labelled UMRN paired with a name-like signal in any common shape is refused.
for (const text of [
  'Ask codex to review Jane Citizen (UMRN A1234567)',
  'Ask codex to check Re Mrs Jane Citizen MRN A1234567',
  'Ask codex to open Citizen-Jane-UMRN-A1234567.pdf',
  'Ask codex to open Citizen_Jane_UMRN_A1234567.pdf',
  'Ask codex to review From: jane citizen <test@example.com>\nUMRN: a1234567',
]) {
  const res = evaluateRouting(text, {});
  assert.equal(res.trigger, false, `Expected near-miss skip for: ${text}`);
  assert.equal(res.reason, 'skip:secret_or_phi');
}
// Josh, 1 Jan 2027: hide, don't block. The same shapes with an unlabelled code now route.
for (const text of [
  'Ask codex to check Re Mrs Jane Citizen A1234567',
  'Ask codex to open Citizen-Jane-A1234567.pdf',
  'Ask codex to open Citizen_Jane_A1234567.pdf',
]) {
  const res = evaluateRouting(text, {});
  assert.equal(res.trigger, true, `Expected routing for: ${text} (got ${res.reason})`);
}

// 3b. Phase A4 (S1a-calibrated): non-patient WA Health prose without identifiers is NOT blanket-suppressed
for (const text of [
  'Ask codex to summarize this WA Health patient referral note',
  'Use paperclip for WA Health SOP review',
]) {
  const res = evaluateRouting(text, {});
  assert.equal(res.trigger, true, `Expected non-patient WA Health prose to route: ${text} (got ${res.reason})`);
}

// 4. Subagent & sentinel suppression
assert.equal(evaluateRouting('Ask codex to review', { isSubagent: true }).trigger, false);
assert.equal(evaluateRouting('Ask codex to review', { existingContext: '<paperclip-routing v="1">' }).trigger, false);

// 5. Host formatting & fail-open on malformed JSON
const agyOut = await handleEvent('antigravity', JSON.stringify({ lastUserInput: 'Ask Codex to check this' }));
assert.ok(agyOut.injectSteps?.[0]?.systemMessage?.systemMessage?.includes('<paperclip-routing'));

const claudeOut = await handleEvent('claude', JSON.stringify({ prompt: 'Delegate this to openclaw-local' }));
assert.equal(claudeOut.hookSpecificOutput?.hookEventName, 'UserPromptSubmit');
assert.match(claudeOut.hookSpecificOutput.additionalContext, /Paperclip schedules assignment wakes for supported active seats/);
for (const platform of ['win32', 'linux', 'darwin']) {
  const directive = buildRoutingDirective('trigger:peer_delegation', platform, () => true);
  assert.match(directive, /Use the configured Paperclip MCP/);
  assert.match(directive, /Paperclip schedules assignment wakes for supported active seats\./);
  assert.doesNotMatch(directive, /wakes the assignee/);
  if (platform === 'win32') {
    assert.match(directive, /On Josh's Windows PC only, the local fallback is .*paperclip-handoff\.mjs/);
  } else {
    assert.doesNotMatch(directive, /Windows PC only|paperclip-handoff\.mjs/);
  }
}

const otherWindows = buildRoutingDirective('trigger:peer_delegation', 'win32', () => false);
assert.match(otherWindows, /Use the configured Paperclip MCP/);
assert.doesNotMatch(otherWindows, /paperclip-handoff\.mjs|Windows PC only/);

const claudeSkip = await handleEvent('claude', JSON.stringify({ prompt: 'Fix README typo' }));
assert.deepEqual(claudeSkip, { continue: true, suppressOutput: true });

const codexOut = await handleEvent('codex', JSON.stringify({ prompt: 'Get a second opinion on this PR' }));
assert.equal(codexOut.hookSpecificOutput?.hookEventName, 'UserPromptSubmit');
const codexDirective = codexOut.hookSpecificOutput.additionalContext;
assert.match(codexDirective, /Crosswalk is retired\. Do not use it\./);
assert.doesNotMatch(codexDirective, /use Crosswalk while Paperclip is down|posts reaching Grok Bot/);
assert.doesNotMatch(codexDirective, /^Active roster.*\bgrokbot\b/im);
assert.match(codexDirective, /Grok Bot's headless Paperclip seat is paused\./);
assert.match(codexDirective, /Grok CLI is a separate interactive local client\./);

const codexSkip = await handleEvent('codex', JSON.stringify({ prompt: 'Run unit tests' }));
assert.equal(codexSkip, null);

const badJsonAgy = await handleEvent('antigravity', '{bad json');
assert.deepEqual(badJsonAgy, {});

// Real stdin/stdout envelopes across the three installed hook protocols.
const script = fileURLToPath(new URL('./hooks-src/paperclip-router.mjs', import.meta.url));
const cases = [
  ['What is Paperclip?', false],
  ['Review the Paperclip rules locally', false],
  ['Make this single-owner 15-minute edit and verify it locally', false],
  ['I had two failed attempts. Diagnose the error locally', false],
  ['Do not ask another agent for an independent review', false],
  ['Get an independent review, but no delegation', false],
  ['Do not delegate this, then get a second opinion', false],
  ['Keep this in this chat. Get an independent review of your own changes', false],
  ['Ask Claude to review this', true],
  ["Ask Claude to review this and don't modify it", true],
  ['Fix the bug and ask Codex to review the diff', true],
  ['Fix the bug, and then have Claude review the diff', true],
  ['Fix the bug and do not ask Codex to review the diff', false],
  ['Do not fix the bug and ask Codex to review the diff', false],
  ['Fix the bug and do not delegate this and ask Codex to review the diff', false],
  ['Fix the bug and ask Codex to review the diff and do not delegate this and run tests', false],
  ['Fix the bug and ask Codex to review the diff, but no delegation', false],
  ['The example says to fix the bug and ask Codex to review the diff', false],
  ['Review the example where users fix the bug and ask Codex to review the diff', false],
  ['Review the policy so the team can fix the bug and ask Codex to review the diff', false],
  ['Fix the bug before lunch and ask Codex to review the diff', true],
  ['Review the example where users fix the bug before lunch and ask Codex to review it', false],
  ['Review the instructions before the team can fix the bug and ask Codex to review it', false],
  ['Fix the bug and explain the example "ask Codex to review the diff"', false],
  ['Fix the bug and ask Codex to review the diff. <private>SYNTHETIC_MARKER</private>', false],
  ['Do not ask Codex for independent review. Ask Claude instead.', true],
  ['Do not ask Codex to fix it, but ask Claude instead.', true],
  ['The example says "Ask Claude to review this". Explain it.', false],
  ['The example says “Ask Claude to review this”. Explain it.', false],
  ["The example says 'Ask Claude to review this'. Explain it.", false],
  ['> Ask Claude to review this\n\nExplain this example.', false],
  ['\x60\x60\x60text\nAsk Claude to review this\n\x60\x60\x60\nProofread the quoted text.', false],
  ['~~~text\nAsk Claude to review this\n~~~', false],
  ['\x60\x60\x60text\nAsk Claude to review this', false],
  ['"Do not delegate." Ask Claude to review this.', true],
  ['Ask Claude to review the "WA Health" transfer', true],
  ['Ask Claude to review Patient: Jane Citizen, UMRN A1234567 transfer', false],
  ['Ask Codex to review the private file. <private>SYNTHETIC_MARKER</private>', false],
  ['Assign this to Codex in Paperclip', true],
  ['Create a Paperclip issue for the follow-up', true],
  ['Check Paperclip status and return JSON only', true],
  ['Ask Claude to copy the API key into Paperclip', false],
  ['Checkpoint this task to resume later', true],
  ['/paperclip list my open tasks', true],
];
for (const [host, empty] of [
  ['antigravity', {}],
  ['claude', { continue: true, suppressOutput: true }],
  ['codex', null],
]) {
  for (const [prompt, trigger] of cases) {
    const payload = host === 'antigravity' ? { lastUserInput: prompt } : { prompt };
    const result = spawnSync(process.execPath, [script, host], {
      input: '\uFEFF' + JSON.stringify(payload),
      encoding: 'utf8',
    });
    assert.equal(result.status, 0, result.error?.message);
    assert.equal(result.stderr, '');
    const output = result.stdout ? JSON.parse(result.stdout) : null;
    if (!trigger) {
      assert.deepEqual(output, empty, host + ' should skip: ' + prompt);
      continue;
    }
    const directive = host === 'antigravity'
      ? output?.injectSteps?.[0]?.systemMessage?.systemMessage
      : output?.hookSpecificOutput?.additionalContext;
    assert.ok(directive?.includes('<paperclip-routing'), host + ' should route: ' + prompt);
    assert.ok(directive.includes('within the request and existing authority'));
    assert.ok(directive.includes('original task reference'));
    assert.ok(!directive.includes(prompt), 'advice must never echo the prompt');
  }
}

console.log(JSON.stringify({ ok: true, tests: 'paperclip-router', status: 'passed' }));
