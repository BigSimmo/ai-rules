import assert from 'node:assert/strict';
import test from 'node:test';
import { classifyOutlookDraft, mailDecision } from './mail-guard.mjs';

const hosted = 'mcp__0d04791c-f10f-4bdc-ba76-dcf261f628cb__outlook_send_mail';
const local = 'mcp__outlook_local__outlook_send';
const address = 'fixture@agentmail.to';
const allowedRecipient = 'recipient@example.test';
const decide = (tool_name, tool_input, options = {}) => mailDecision({ tool_name, tool_input }, options);

test('only independent saved-draft preflight recognises signed permission', () => {
  const toolName = 'mcp__outlook_local__outlook_send_draft';
  const input = { id: 'sample', expected_sha256: 'a'.repeat(64), approval_record_json: 'synthetic' };
  const verify = request => classifyOutlookDraft(request, { probe: args =>
    args.approval_record_json === 'synthetic' ? 'approved_draft' : 'unknown' });
  const opts = { refused: true, draftClassifier: verify };
  assert.equal(decide(toolName, input, opts), null);
  for (const change of [{approval_record_json: ''}, {approval_record_json: 'wrong'},
    {approval_record_json: undefined, confirmed_by_josh: true}, {draft_id: 'different'}]) {
    assert.equal(decide(toolName, {...input, ...change}, opts).hard, true);
  }
});

test('ordinary plain-message mentions remain subject to exact-message approval', () => {
  const hostedInput = { to: [allowedRecipient], store: 'personal', subject: 'Old inbox ' + address, body: 'Historical address: ' + address };
  const hostedApproval = decide(hosted, hostedInput);
  assert.equal(hostedApproval.hard, true);
  assert.match(hostedApproval.message, /one-use permission/);
  assert.match(decide(hosted, hostedInput, { refused: true }).message, /save it as a draft/);

  // R52: direct outlook_local outlook_send is hard-blocked unless dry_run: true (draft + SHA-256 send_draft required).
  const localDirect = decide(local, hostedInput);
  assert.equal(localDirect.hard, true);
  assert.match(localDirect.message, /R52: direct send is disabled/);

  const localDryRunInput = { ...hostedInput, dry_run: true };
  const localDryRun = decide(local, localDryRunInput);
  assert.notEqual(localDryRun.hard, true);
  assert.match(localDryRun.message, /confirms the exact message/);
  assert.match(decide(local, localDryRunInput, { refused: true }).message, /save it as a draft/);
});

test('Patient filter hard-blocks external mail sends with a UMRN/MRN next to a patient name (one shared rule)', () => {
  const phiSend = decide(hosted, { to: [allowedRecipient], store: 'personal', subject: 'Follow-up', body: 'Please review Jane Citizen UMRN: A1234567.' });
  assert.equal(phiSend.hard, true);
  assert.match(phiSend.message, /patient filter/i);
  // Josh, 11 Dec 2026: a bare number on its own is no longer refused (the send still asks, as every send does).
  const bare = decide(hosted, { to: [allowedRecipient], store: 'personal', subject: 'Follow-up', body: 'Please review UMRN: A1234567.' });
  assert.equal(bare?.hard, true);
  assert.match(bare.message, /one-use permission/);
  // Claude Code masks instead of refusing, so its hook skips this check and runs the masking step itself.
  const skipped = mailDecision({ tool_name: hosted, tool_input: { to: [allowedRecipient], store: 'personal', body: 'Jane Citizen UMRN: A1234567' } }, { skipPatientCheck: true });
  assert.equal(skipped?.hard, true);
  assert.match(skipped.message, /one-use permission/);
});

test('AgentMail destinations are unblocked (hold sends, allow for drafts) while R52 direct sends remain denied', () => {
  for (const field of ['to', 'cc', 'bcc', 'from', 'sender', 'reply_to']) {
    const hostedSend = decide(hosted, { to: [allowedRecipient], store: 'personal', body: 'Ordinary text', [field]: address });
    assert.ok(hostedSend && hostedSend.hard === true, `hosted ${field} cannot verify permission`);
    const localDirect = decide(local, { to: [allowedRecipient], store: 'personal', body: 'Ordinary text', [field]: address });
    assert.equal(localDirect.hard, true, `R52 direct local ${field} stays hard-blocked`);
    const localDryRun = decide(local, { to: [allowedRecipient], store: 'personal', body: 'Ordinary text', [field]: address, dry_run: true });
    assert.ok(localDryRun && localDryRun.hard !== true, `local dry_run ${field} cannot verify permission`);
  }
  assert.equal(decide('mcp__outlook_local__outlook_draft', { to: address, store: 'personal', subject: 'Hi', body: 'Ordinary text' }), null);
});

test('R52 outlook_send_draft SHA-256 and omitted-store rules remain enforced', () => {
  assert.equal(decide('mcp__outlook_local__outlook_send_draft', { draft_id: 'sample', body: address }).hard, true);
  assert.equal(decide(local, { subject: address, store: 'personal' }).hard, true);
  const omitted = decide(local, { to: [allowedRecipient], subject: 'note\n' + address });
  assert.equal(omitted.hard, true);
  assert.match(omitted.message, /omits `store`/);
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
  assert.equal(verifyDraft({ toolName, toolInput: input }), 'unknown');
  assert.equal(decide(toolName, input, { draftClassifier: verifyDraft }).hard, true);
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

// Josh, 12 Dec 2026: calendar RSVPs pass, invite forwards and Teams sends still ask, WA Health still hard-denies.
test('calendar RSVP passes; forward invite and Teams message ask; WA Health RSVP denied', () => {
  const cal = 'mcp__0d04791c-f10f-4bdc-ba76-dcf261f628cb__';
  assert.equal(decide(cal + 'respond_to_event', { event_id: 'e1', response: 'accept' }), null);
  assert.equal(decide('mcp__calendar__rsvp', { id: 'e1' }), null);
  assert.equal(decide('mcp__calendar__decline_event', { id: 'e1' }), null);
  const invitation = decide('mcp__calendar__forward_event', { id: 'e1', to: ['a@example.test'] });
  assert.ok(invitation);
  assert.notEqual(invitation.hard, true);
  assert.match(invitation.message, /Josh confirms/);
  assert.equal(decide('mcp__gmail__forward_email', { id: 'e1', to: ['a@example.test'] }).hard, true);
  assert.ok(decide('mcp__calendar__create_event', { attendees: ['a@example.test'] }));
  const teams = decide('mcp__microsoft-teams__send_message', { text: 'hi' });
  assert.ok(teams);
  assert.match(teams.reasons[0], /Teams\/chat message/);
  assert.equal(decide(cal + 'respond_to_event', { to: 'x@health.wa.gov.au' }).hard, true);
  assert.ok(decide('mcp__teams__send_message', { text: 'hi' }));
  assert.ok(decide('mcp__chat__send_message', { text: 'hi' }));
});
