import assert from 'node:assert/strict';
import test from 'node:test';
import { mailDecision } from './mail-guard.mjs';

const hosted = 'mcp__0d04791c-f10f-4bdc-ba76-dcf261f628cb__outlook_send_mail';
const local = 'mcp__outlook_local__outlook_send';
const address = 'fixture@agentmail.to';
const allowedRecipient = 'recipient@example.test';
const decide = (tool_name, tool_input, options = {}) => mailDecision({ tool_name, tool_input }, options);

test('ordinary plain-message mentions remain subject to exact-message approval', () => {
  for (const tool of [hosted, local]) {
    const input = { to: [allowedRecipient], store: 'personal', subject: 'Old inbox ' + address, body: 'Historical address: ' + address };
    const approval = decide(tool, input);
    assert.notEqual(approval.hard, true);
    assert.match(approval.message, /confirms the exact message/);
    assert.match(decide(tool, input, { refused: true }).message, /call is refused/);
  }
});

test('AgentMail destinations and non-prose fields remain an unapprovable denial', () => {
  for (const field of ['to', 'cc', 'bcc', 'from', 'sender', 'reply_to', 'store', 'headers']) {
    const input = { to: [allowedRecipient], store: 'personal', body: 'Ordinary text', [field]: address };
    assert.equal(decide(local, input).hard, true, field);
  }
});

test('unrecognised and ambiguous envelope shapes remain fail closed', () => {
  const cases = [
    ['mcp__outlook_local__outlook_send_draft', { draft_id: 'sample', body: address }],
    [local, { subject: address, store: 'personal' }],
    [local, { to: [{ name: 'sample' }], store: 'personal', body: address }],
    [local, { to: [allowedRecipient], store: 'personal', body: { text: address } }],
    [local, { to: [allowedRecipient], store: 'personal', subject: 'note\n' + address }],
  ];
  for (const [tool, input] of cases) assert.equal(decide(tool, input).hard, true);
});

test('WA Health and default-store hard lines are unchanged', () => {
  assert.equal(decide(hosted, { to: [allowedRecipient], body: 'fixture@health.wa.gov.au' }).hard, true);
  assert.equal(decide(local, { to: [allowedRecipient], body: address }).hard, true);
});
