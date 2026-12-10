import assert from 'node:assert/strict';
import test from 'node:test';
import { classifyOutlookDraft, mailDecision } from './mail-guard.mjs';

const hosted = 'mcp__0d04791c-f10f-4bdc-ba76-dcf261f628cb__outlook_send_mail';
const local = 'mcp__outlook_local__outlook_send';
const address = 'fixture@agentmail.to';
const allowedRecipient = 'recipient@example.test';
const decide = (tool_name, tool_input, options = {}) => mailDecision({ tool_name, tool_input }, options);

test('ordinary plain-message mentions remain subject to exact-message approval', () => {
  const hostedInput = { to: [allowedRecipient], store: 'personal', subject: 'Old inbox ' + address, body: 'Historical address: ' + address };
  const hostedApproval = decide(hosted, hostedInput);
  assert.notEqual(hostedApproval.hard, true);
  assert.match(hostedApproval.message, /confirms the exact message/);
  assert.match(decide(hosted, hostedInput, { refused: true }).message, /call is refused/);

  // R52: direct outlook_local outlook_send is hard-blocked unless dry_run: true (draft + SHA-256 send_draft required).
  const localDirect = decide(local, hostedInput);
  assert.equal(localDirect.hard, true);
  assert.match(localDirect.message, /R52: direct send is disabled/);

  const localDryRunInput = { ...hostedInput, dry_run: true };
  const localDryRun = decide(local, localDryRunInput);
  assert.notEqual(localDryRun.hard, true);
  assert.match(localDryRun.message, /confirms the exact message/);
  assert.match(decide(local, localDryRunInput, { refused: true }).message, /call is refused/);
});

test('Phase A4 patient filter hard-blocks external mail sends with patient identifiers', () => {
  const phiSend = decide(hosted, { to: [allowedRecipient], store: 'personal', subject: 'Follow-up', body: 'Please review UMRN: A1234567.' });
  assert.equal(phiSend.hard, true);
  assert.match(phiSend.message, /patient filter/i);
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

// Josh, 10 Dec 2026 (batch 2): moving mail to Trash / Deleted Items is allowed; permanent deletes still ask; WA Health send stays hard-blocked.
test('trash moves are allowed while permanent deletes still ask', () => {
  for (const tool of ['mcp__gmail__trash_message', 'mcp__gmail__trash_thread', 'mcp__outlook_local__outlook_move_to_trash', 'mcp__gmail__trash_email']) {
    assert.equal(decide(tool, { id: '1' }), null, tool);
  }
  for (const tool of ['mcp__gmail__delete_message', 'mcp__gmail__batch_delete_messages', 'mcp__gmail__purge_mail', 'mcp__gmail__empty_trash']) {
    const d = decide(tool, { id: '1' });
    assert.ok(d && d.reasons.length, tool);
    assert.notEqual(d.hard, true, `${tool} permanent delete still asks, it is not a hard stop`);
    assert.match(d.message, /permanently deletes mail/, tool);
  }
  const composio = (slug) => decide('mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', { tools: [{ tool_slug: slug, arguments: {} }] });
  assert.equal(composio('GMAIL_MOVE_TO_TRASH'), null);
  assert.equal(composio('GMAIL_TRASH_THREAD'), null);
  for (const slug of ['GMAIL_DELETE_MESSAGE', 'GMAIL_BATCH_DELETE_MESSAGES', 'OUTLOOK_EMPTY_DELETED_ITEMS']) {
    const d = composio(slug);
    assert.ok(d, slug);
    assert.notEqual(d.hard, true, `${slug} permanent delete still asks, it is not a hard stop`);
  }
  // WA Health SEND is unchanged and still hard-blocked.
  assert.equal(decide(hosted, { to: ['someone@health.wa.gov.au'], body: 'x' }).hard, true);
});

test('saved Outlook draft verification remains separate from permission to send', () => {
  const toolName = 'mcp__outlook_local__outlook_send_draft';
  const input = { id: 'fixture-draft', expected_sha256: 'A'.repeat(64) };
  const probe = value => {
    assert.deepEqual(value, { id: input.id, expected_sha256: 'a'.repeat(64) });
    return 'non_wa_health';
  };
  const verifyDraft = request => classifyOutlookDraft(request, { probe });
  assert.equal(verifyDraft({ toolName, toolInput: input }), 'non_wa_health');
  assert.equal(decide(toolName, input, { draftClassifier: verifyDraft }).hard, undefined);
  assert.equal(decide(toolName, input, { refused: true, draftClassifier: verifyDraft }).hard, true);
  for (const field of [{ expected_sha256: 'bad' }, { id: '' }, { draft_id: 'different' }]) {
    assert.equal(verifyDraft({ toolName, toolInput: { ...input, ...field } }), 'unknown');
  }
  for (const store of ['fixture@health.wa.gov.au', '/o=Fixture/ou=Exchange']) {
    assert.equal(verifyDraft({ toolName, toolInput: { ...input, store } }), 'wa_health');
  }
  for (const verdict of ['wa_health', 'unknown']) {
    assert.equal(decide(toolName, input, { draftClassifier: () => verdict }).hard, true);
  }
  assert.equal(classifyOutlookDraft({ toolName, toolInput: input }, {
    probe: () => { throw new Error('COM unavailable'); },
  }), 'unknown');
});
