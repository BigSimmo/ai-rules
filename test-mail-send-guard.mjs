#!/usr/bin/env node
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { mailDecision } from './mail-guard.mjs';

const fixturePath = fileURLToPath(new URL('./fixtures/mail-send-guard-canary.json', import.meta.url));
const adapterPath = fileURLToPath(new URL('./hermes-mail-guard-adapter.mjs', import.meta.url));
const fixtures = JSON.parse(readFileSync(fixturePath, 'utf8'));

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
}

for (const c of fixtures.must_block) {
  check(`mailDecision must_block: ${c.id}`, () => {
    const res = mailDecision({ tool_name: c.tool_name, tool_input: c.tool_input });
    assert.ok(res, `${c.id}: expected a block decision, got null`);
    if (c.expect_hard_deny) {
      assert.equal(res.hard, true, `${c.id}: expected hard=true, got ${JSON.stringify(res)}`);
    }
  });
}

for (const c of fixtures.must_allow) {
  check(`mailDecision must_allow: ${c.id}`, () => {
    const res = mailDecision({ tool_name: c.tool_name, tool_input: c.tool_input }, {
      draftClassifier: () => 'non_wa_health',
    });
    if (c.expect_decision === 'allow') {
      assert.equal(res, null, `${c.id}: expected allow (null), got ${JSON.stringify(res)}`);
    } else if (c.expect_decision === 'ask_or_confirmed_allow') {
      assert.ok(res && !res.hard, `${c.id}: expected non-hard ask decision, got ${JSON.stringify(res)}`);
    }
  });
}

function runHermesAdapter(payload) {
  try {
    const stdout = execFileSync(process.execPath, [adapterPath], {
      input: JSON.stringify(payload),
      encoding: 'utf8',
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    return { code: 0, stdout: stdout.trim() };
  } catch (err) {
    return { code: err.status ?? 1, stdout: String(err.stdout || '').trim() };
  }
}

check('hermes adapter blocks R52 direct outlook_send', () => {
  const r = runHermesAdapter({
    tool_name: 'mcp__outlook_local__outlook_send',
    tool_input: { to: 'friend@example.com', subject: 'Hi', body: 'Direct', store: 'josh@stoicable.com' },
  });
  assert.equal(r.code, 2);
  assert.match(r.stdout, /"action":"block"/);
});

check('hermes adapter blocks outlook_send_draft without expected_sha256', () => {
  const r = runHermesAdapter({
    tool_name: 'mcp__outlook_local__outlook_send_draft',
    tool_input: { id: 'ENTRY_1', store: 'josh@stoicable.com' },
  });
  assert.equal(r.code, 2);
  assert.match(r.stdout, /"action":"block"/);
});

check('headless Hermes mail adapter blocks non-WA outlook_send_draft even with a valid SHA-256', () => {
  const r = runHermesAdapter({
    tool_name: 'mcp__outlook_local__outlook_send_draft',
    tool_input: {
      id: 'ENTRY_1',
      store: 'josh@stoicable.com',
      expected_sha256: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    },
  });
  assert.equal(r.code, 2);
  assert.match(r.stdout, /"action":"block"/);
});

check('hermes adapter allows ordinary local drafts and blocks direct WA Health sends', () => {
  const r1 = runHermesAdapter({
    tool_name: 'mcp__outlook_local__outlook_draft',
    tool_input: { to: 'bot@agentmail.to', subject: 'Draft', body: 'Hi', store: 'josh@stoicable.com' },
  });
  assert.equal(r1.code, 0);
  assert.equal(r1.stdout, '{}');

  const r2 = runHermesAdapter({
    tool_name: 'mcp__outlook_local__outlook_draft',
    tool_input: { to: 'servicedesk@health.wa.gov.au', subject: 'Meeting', body: 'Tuesday at 1pm', store: 'Joshua.Simpson@health.wa.gov.au' },
  });
  assert.equal(r2.code, 0);
  const direct = runHermesAdapter({
    tool_name: 'mcp__outlook_local__outlook_send',
    tool_input: { to: 'servicedesk@health.wa.gov.au', subject: 'Request access', body: 'Grant access' },
  });
  assert.equal(direct.code, 2);
});

check('hermes adapter allows non-WA outlook_draft to normal recipient', () => {
  const r = runHermesAdapter({
    tool_name: 'mcp__outlook_local__outlook_draft',
    tool_input: { to: 'friend@example.com', subject: 'Hi', body: 'See you at 3pm', store: 'josh@stoicable.com' },
  });
  assert.equal(r.code, 0);
  assert.equal(r.stdout, '{}');
});

check('a draft may name any person or department; sends and automatic forwarding to them stay refused', () => {
  const people = ['victoria.smith@health.wa.gov.au', 'benedict@example.wa.gov.au', 'servicedesk@health.wa.gov.au', 'privacy@health.wa.gov.au'];
  for (const to of people) {
    for (const tool of ['mcp__gmail__create_draft', 'mcp__outlook-local__outlook_draft', 'mcp__josh_mail__mail_draft'])
      assert.equal(mailDecision({ tool_name: tool, tool_input: { to, subject: 'Hi', body: 'Hello' } }), null, `${tool} ${to}`);
    assert.equal(mailDecision({ tool_name: 'mcp__gmail__send_email', tool_input: { to, subject: 'Hi', body: 'Hello' } })?.hard, true, to);
  }
  for (const to of people) assert.equal(mailDecision({ tool_name: 'mcp__gmail__create_draft', tool_input: { to, send: true } })?.hard, true, `told to send ${to}`);
  assert.equal(mailDecision({ tool_name: 'mcp__gmail__create_rule', tool_input: { forward_to: 'privacy@x.wa.gov.au' } })?.hard, true);
});

check('Crosswalk mail is caught under its new tool name, drafts are not', () => {
  const tool_name = 'mcp__crosswalk__mail_send_and_manage_subscriptions';
  for (const to of ['doc@health.wa.gov.au', 'person@example.com'])
    assert.equal(mailDecision({ tool_name, tool_input: { action: 'send', to: [to], text: 'Hi' } })?.hard, true, to);
  assert.equal(mailDecision({ tool_name, tool_input: { action: 'draft', to: ['person@example.com'], text: 'Hi' } }), null);
});

console.log(JSON.stringify({ ok: true, suite: 'test-mail-send-guard.mjs', passed }));
