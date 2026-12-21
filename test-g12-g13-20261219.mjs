// G12 (replies and invites to known contacts) and G13 (one yes per job for patient lookups), Josh 19 Dec 2026. Made-up data only.
// Run: node --test test-g12-g13-20261219.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, writeFileSync, readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { mailDecision, recordKnownContact, loadKnownContacts } from './mail-guard.mjs';
import { guardStateFileWriteReason, guardStateShellWriteReason, isPatientWriteTool, lookupJobGranted, nonSupermemoryMcpDecision, recordLookupJobGrant } from './shared-guard-adapter.mjs';

delete process.env.HARDSTOPS_STRICT;
const here = p => fileURLToPath(new URL(p, import.meta.url));
const tmp = mkdtempSync(path.join(os.tmpdir(), 'g12g13-'));
const known = new Set(['sam@example.test', 'pat@example.test']);
const decide = (tool, input, opts = {}) => mailDecision({ tool_name: tool, tool_input: input }, { knownContacts: known, ...opts });
const REPLY = 'mcp__Gmail__reply';

test('G12: a reply naming only known people passes; a reply naming nobody cannot be checked and asks', () => {
  assert.ok(decide(REPLY, { thread_id: 't1', body: 'Thanks' }), 'no named recipients: thread may include someone new');
  assert.ok(decide('mcp__Gmail__reply_all', { thread_id: 't1', body: 'Thanks' }), 'reply-all with no named recipients asks');
  assert.equal(decide(REPLY, { thread_id: 't1', to: ['Sam@Example.test'], cc: ['pat@example.test'], body: 'ok' }), null);
  assert.equal(decide('mcp__Microsoft_365__outlook_create_reply_draft', { id: 'm1', body: 'x' }), null); // drafts always passed
});

test('G12: a reply that adds a new person asks, and the relayed yes is recorded once per address', () => {
  const ask = decide(REPLY, { thread_id: 't1', cc: ['new.person@example.test'], body: 'ok' });
  assert.ok(ask && !ask.hard);
  assert.match(ask.message, /confirms the exact message/);
  assert.ok(decide(REPLY, { thread_id: 't1', to: ['A Name'], body: 'ok' }), 'a name with no address cannot be checked');
  const file = path.join(tmp, 'known-contacts.json');
  recordKnownContact(['New.Person@example.test', 'new.person@example.test'], { file });
  const set = loadKnownContacts(file);
  assert.deepEqual([...set], ['new.person@example.test']);
  assert.equal(decide(REPLY, { thread_id: 't1', cc: ['new.person@example.test'], body: 'ok' }, { knownContacts: set }), null);
  assert.deepEqual([...loadKnownContacts(path.join(tmp, 'missing.json'))], []);
  writeFileSync(path.join(tmp, 'bad.json'), '{nope'); assert.equal(loadKnownContacts(path.join(tmp, 'bad.json')).size, 0);
});

test('G12: invites to known attendees pass; any unknown attendee asks', () => {
  const ev = 'mcp__Microsoft_365__outlook_create_event';
  assert.equal(decide(ev, { subject: 'Catch up', attendees: [{ email: 'sam@example.test' }] }), null);
  assert.ok(decide(ev, { subject: 'Catch up', attendees: [{ email: 'sam@example.test' }, { email: 'stranger@example.test' }] }));
  assert.equal(decide(ev, { subject: 'Solo block' }), null); // no attendees: never a reason
});

test('G12: forwarding setup, plain sends, forwards and unknown tools still ask; WA Health stays hard-blocked', () => {
  assert.ok(decide('mcp__outlook-local__mail_rule_create', { name: 'r', action: 'forward to x@example.test' }));
  assert.ok(decide('mcp__Gmail__forward', { id: 'm1', to: 'sam@example.test' }));
  assert.ok(decide('mcp__Gmail__send_message', { to: ['sam@example.test'], body: 'hi' }));
  const wa = decide(REPLY, { thread_id: 't1', to: ['someone@health.wa.gov.au'], body: 'x' }, { knownContacts: new Set(['someone@health.wa.gov.au']) });
  assert.equal(wa.hard, true);
  assert.equal(decide('mcp__outlook_local__outlook_send', { to: ['sam@example.test'], body: 'x' }).hard, true); // R52 unchanged
  const waBody = decide(REPLY, { thread_id: 't1', body: 'cc someone@health.wa.gov.au' });
  assert.equal(waBody.hard, true);
});

test('G12: away (host cannot ask) – an unknown reply is refused with a save-a-draft message; known passes', () => {
  const r = decide(REPLY, { cc: ['new.person@example.test'], body: 'x' }, { refused: true });
  assert.match(r.message, /save it as a draft/);
  assert.match(decide(REPLY, { body: 'x' }, { refused: true }).message, /save it as a draft/);
  assert.equal(decide(REPLY, { to: ['sam@example.test'], body: 'x' }, { refused: true }), null);
});

test('G12 off-switch: HARDSTOPS_STRICT=1 asks on every reply and invite again', () => {
  process.env.HARDSTOPS_STRICT = '1';
  try {
    assert.ok(decide(REPLY, { thread_id: 't1', body: 'Thanks' }));
    assert.ok(decide('mcp__Microsoft_365__outlook_create_event', { attendees: [{ email: 'sam@example.test' }] }));
  } finally { delete process.env.HARDSTOPS_STRICT; }
});

// ---- G13 ----
const jobsFile = path.join(tmp, 'lookup-jobs.json');
const env = (extra = {}) => ({ ...process.env, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOOKUP_JOBS: jobsFile, ...extra });
const noPhi = () => ({ blocked: false });
const LOOKUP = 'mcp__Josh_Personal_MCP__mail_patient_lookup';
const mcp = (tool, payloadExtra = {}) => nonSupermemoryMcpDecision({ tool_name: tool, tool_input: { umrn: 'A1234567' }, ...payloadExtra }, '', { canAsk: true, checkObjectPatientData: noPhi });

test('G13 (21 Dec 2026): lookups are allowed without a grant; strict switch restores asking', () => {
  assert.equal(mcp(LOOKUP, { job_id: 'job-1' }).decision, 'allow');
  assert.equal(lookupJobGranted({ job_id: 'job-1' }, { env: env() }), false);
});

test('G13: one recorded yes covers read-only lookups for that job only, and expires', () => {
  const now = Date.now();
  const e = env();
  recordLookupJobGrant('job-1', { env: e, now, hours: 1 });
  assert.equal(lookupJobGranted({ job_id: 'job-1' }, { env: e, now }), true);
  assert.equal(lookupJobGranted({ session_id: 'job-1' }, { env: e, now }), true);
  assert.equal(lookupJobGranted({ job_id: 'job-2' }, { env: e, now }), false);
  assert.equal(lookupJobGranted({}, { env: e, now }), false);
  assert.equal(lookupJobGranted({ job_id: 'job-1' }, { env: e, now: now + 2 * 3600_000 }), false);
  assert.throws(() => recordLookupJobGrant('bad id; rm', { env: e }));
  // 12 hours at most (Codex review of PR 721): a longer request is refused, and a hand-edited long grant is ignored.
  assert.throws(() => recordLookupJobGrant('job-long', { env: e, now, hours: 48 }));
  assert.throws(() => recordLookupJobGrant('job-long', { env: e, now, hours: 0 }));
  recordLookupJobGrant('job-12', { env: e, now, hours: 12 });
  assert.equal(lookupJobGranted({ job_id: 'job-12' }, { env: e, now }), true);
  assert.equal(lookupJobGranted({ job_id: 'job-12' }, { env: e, now: now - 3600_000 }), false, 'expiry further than 12 h ahead is not trusted');
});

test('G13: changing or sharing a patient record always asks, grant or not; strict switch restores asking', () => {
  const now = Date.now();
  const e = env({ SHARED_GUARD_JOB_ID: 'job-9' });
  recordLookupJobGrant('job-9', { env: e, now });
  for (const t of ['mcp__x__patient_update', 'mcp__x__patientRecordShare', 'mcp__x__share_patient_record', 'mcp__x__patient_record_export', 'mcp__x__update_patient']) assert.equal(isPatientWriteTool(t), true, t);
  for (const t of [LOOKUP, 'mcp__x__patient_search', 'mcp__x__patients_count_dashboard']) assert.equal(isPatientWriteTool(t), false, t);
  assert.equal(lookupJobGranted({ job_id: 'job-9' }, { env: { ...e, HARDSTOPS_STRICT: '1' }, now }), false);
});

const hook = (tool, payloadExtra = {}, extraEnv = {}) => {
  const r = spawnSync(process.execPath, [here('./run-ward-shell-hook.mjs'), 'guard', 'claude'], {
    input: JSON.stringify({ hook_event_name: 'PreToolUse', tool_name: tool, tool_input: { umrn: 'A1234567' }, cwd: '/tmp', ...payloadExtra }), env: env(extraEnv), encoding: 'utf8', timeout: 60_000,
  });
  const m = /"permissionDecision":"(\w+)"/.exec(r.stdout);
  return { decision: m ? m[1] : 'allow', out: r.stdout + r.stderr };
};
const adapter = (tool, payloadExtra = {}, extraEnv = {}) => {
  const r = spawnSync(process.execPath, [here('./shared-guard-adapter.mjs'), 'antigravity'], {
    // Interactive adapter: set the mode explicitly so a headless worker's inherited flag cannot turn the expected ask into deny.
    input: JSON.stringify({ tool_name: tool, tool_input: { umrn: 'A1234567' }, ...payloadExtra }), env: env({ HERMES_HEADLESS_NO_ASK: '0', ...extraEnv }), encoding: 'utf8', timeout: 60_000,
  });
  const m = /"decision":"(\w+)"/.exec(r.stdout);
  return { decision: m ? m[1] : 'allow', out: r.stdout + r.stderr };
};

test('G13 end to end: Claude Code hook and shared adapter honour the per-job grant, writes still ask', () => {
  recordLookupJobGrant('job-e2e', { env: env() });
  assert.equal(hook(LOOKUP, { session_id: 'job-other' }).decision, 'allow');
  assert.equal(hook(LOOKUP, { session_id: 'job-other' }, { HARDSTOPS_STRICT: '1' }).decision, 'ask');
  assert.equal(hook(LOOKUP, { session_id: 'job-e2e' }).decision, 'allow');
  assert.equal(hook(LOOKUP, { session_id: 'job-e2e' }, { HARDSTOPS_STRICT: '1' }).decision, 'ask');
  assert.equal(hook('mcp__x__patient_update', { session_id: 'job-e2e' }).decision, 'ask');
  assert.equal(adapter(LOOKUP, { session_id: 'job-other' }).decision, 'allow');
  assert.equal(adapter(LOOKUP, { session_id: 'job-other' }, { HARDSTOPS_STRICT: '1' }).decision, 'ask');
  assert.equal(adapter(LOOKUP, { session_id: 'job-e2e' }).decision, 'allow');
  assert.equal(adapter('mcp__x__patient_update', { session_id: 'job-e2e' }).decision, 'ask');
});

test('G13/G12: the grant files are guard state an agent cannot write, by file tool or by shell', () => {
  for (const f of ['lookup-jobs.json', 'known-contacts.json', 'interactive-session.json']) {
    const target = `C:/Users/fixture-agent/AppData/Local/hermes/run/${f}`;
    assert.match(guardStateFileWriteReason(target) ?? '', /guard state/, f);
    assert.match(guardStateShellWriteReason(`echo {} > ${target}`) ?? '', /guard state/, f);
  }
});

test('G12/G13: record-guard-approval refuses without Josh\'s signed approval bound to that job or address', async () => {
  const { checkApproval, approvalScopes } = await import('./scripts/record-guard-approval.mjs');
  const { signApproval } = await import('./hardstops.mjs');
  const key = 'fixture-hmac-key-not-a-secret';
  const cfg = { secretKey: key, joshApproverId: 'josh-fixture' };
  const base = { channel: 'josh_chat', sender_id: 'josh-fixture', timestamp: '2026-12-20T12:00:00Z', nonce: 'n1',
    expires_at: new Date(Date.now() + 3600_000).toISOString() };
  const job = approvalScopes('lookup-job', ['job-1']);
  assert.equal(checkApproval(null, job, cfg), 'approval_missing_or_malformed');
  assert.equal(checkApproval(signApproval({ ...base, scope: 'guard_lookup_job:job-1' }, key), job, cfg), null);
  // Wrong job, unsigned, forged key, no expiry, wildcard, missing verifier config: all refused.
  assert.equal(checkApproval(signApproval({ ...base, scope: 'guard_lookup_job:job-2' }, key), job, cfg), 'approval_scope_mismatch');
  assert.equal(checkApproval({ ...base, scope: 'guard_lookup_job:job-1' }, job, cfg), 'approval_signature_invalid');
  assert.equal(checkApproval(signApproval({ ...base, scope: 'guard_lookup_job:job-1' }, 'agent-made-key'), job, cfg), 'approval_signature_invalid');
  assert.equal(checkApproval(signApproval({ ...base, expires_at: '', scope: 'guard_lookup_job:job-1' }, key), job, cfg), 'approval_needs_expiry');
  assert.equal(checkApproval(signApproval({ ...base, scope: '*' }, key), job, cfg), 'approval_scope_too_broad');
  assert.equal(checkApproval(signApproval({ ...base, scope: 'guard_lookup_job:job-1' }, key), job, {}), 'verifier_config_missing');
  // Every address needs its own scope.
  const two = approvalScopes('mail-contact', ['a@example.org', 'B@example.org']);
  assert.equal(checkApproval(signApproval({ ...base, scope: 'guard_mail_contact:a@example.org' }, key), two, cfg), 'approval_scope_mismatch');
  assert.equal(checkApproval(signApproval({ ...base, scope: 'guard_mail_contact:a@example.org,guard_mail_contact:b@example.org' }, key), two, cfg), null);
});

test('G12/G13: the script itself refuses with no approval file and writes nothing', () => {
  const r = spawnSync(process.execPath, [here('./scripts/record-guard-approval.mjs'), 'lookup-job', 'job-x'], { env: env(), encoding: 'utf8' });
  assert.equal(r.status, 2);
  const r2 = spawnSync(process.execPath, [here('./scripts/record-guard-approval.mjs'), '--approval', '/nonexistent.json', 'lookup-job', 'job-x'], { env: env(), encoding: 'utf8' });
  assert.equal(r2.status, 3);
  assert.match(r2.stderr, /Refused/);
});

test('21 Dec 2026: an allowed patient lookup is logged by tool name only, never the query', () => {
  const log = path.join(tmp, 'lookup-guard.log');
  hook(LOOKUP, { session_id: 'job-log' }, { SHARED_GUARD_LOG: log });
  const text = readFileSync(log, 'utf8');
  assert.match(text, /patient-lookup-allowed mcp__Josh_Personal_MCP__mail_patient_lookup/);
  assert.doesNotMatch(text, /A1234567/);
});
