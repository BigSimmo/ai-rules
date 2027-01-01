#!/usr/bin/env node
// Signed v2 approvals in scripts/record-guard-approval.mjs. Made-up jobs and addresses; keys are made at run time.
// Run: node --test test-record-guard-approval.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { generateKeyPairSync, sign } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { signApproval } from './hardstops.mjs';
import { canonicalV2 } from './scripts/admin-broker/owner-record.mjs';
import { approvalScopes, checkApproval } from './scripts/record-guard-approval.mjs';

const script = fileURLToPath(new URL('./scripts/record-guard-approval.mjs', import.meta.url));
const tmp = mkdtempSync(path.join(os.tmpdir(), 'guard-approval-'));
after(() => rmSync(tmp, { recursive: true, force: true }));

const makeKey = () => generateKeyPairSync('ed25519');
const owner = makeKey();
const stranger = makeKey();
const publicKeys = new Map([['owner-key', owner.publicKey]]);
const now = Date.now();
const iso = (ms) => new Date(ms).toISOString();
const JOB = approvalScopes('lookup-job', ['job-1']);
const CONTACT = approvalScopes('mail-contact', ['a@example.org']);

function record(targets, steps, over = {}, key = owner.privateKey) {
  const body = {
    v: 1, id: 'rec-1', kind: 'typed', claude_msg_id: 'msg-1', said_at: iso(now - 60_000), issued_at: iso(now - 50_000),
    expires_at: iso(now + 600_000), scope: { targets, steps }, risk: 'hard_line', key_id: 'owner-key',
    words: 'I approve this', taken_by: 'owner-channel', ...over,
  };
  return { ...body, sig: sign(null, canonicalV2(body), key).toString('base64') };
}
const check = (rec, scopes, over = {}) => checkApproval(rec, scopes, { publicKeys, agent: 'codex', env: {}, now, ...over });

test('a signed record of typed words covers exactly its own job or address', () => {
  assert.equal(check(record(JOB, ['lookup-job']), JOB), null);
  assert.equal(check(record(CONTACT, ['mail-contact'], { risk: 'low' }), CONTACT), null);
  assert.equal(check(record(JOB, ['lookup-job']), approvalScopes('lookup-job', ['job-2'])), 'scope-mismatch');
  assert.equal(check(record(JOB, ['mail-contact']), JOB), 'scope-mismatch');
  const two = approvalScopes('mail-contact', ['a@example.org', 'b@example.org']);
  assert.equal(check(record(CONTACT, ['mail-contact']), two), 'scope-mismatch');
  assert.equal(check(record(two, ['mail-contact']), two), null);
});

test('a forged, changed, expired, early or keyless record is refused', () => {
  const good = record(JOB, ['lookup-job']);
  assert.equal(check(record(JOB, ['lookup-job'], {}, stranger.privateKey), JOB), 'bad-signature');
  assert.equal(check({ ...good, scope: { ...good.scope, targets: approvalScopes('lookup-job', ['job-2']) } }, approvalScopes('lookup-job', ['job-2'])), 'bad-signature');
  assert.equal(check({ ...good, sig: undefined }, JOB), 'missing-field');
  assert.equal(check(record(JOB, ['lookup-job'], { key_id: 'other-key' }), JOB), 'unknown-key');
  assert.equal(check(record(JOB, ['lookup-job'], { expires_at: iso(now - 1) }), JOB), 'expired');
  assert.equal(check(record(JOB, ['lookup-job'], { expires_at: '' }), JOB), 'approval_needs_expiry');
  assert.equal(check(record(JOB, ['lookup-job'], { said_at: iso(now + 3600_000), expires_at: iso(now + 7200_000) }), JOB), 'bad-time');
  assert.equal(check(record(JOB, ['lookup-job'], { expires_at: iso(now + 48 * 3600_000) }), JOB), 'ttl-too-long');
  assert.equal(check(good, JOB, { publicKeys: new Map() }), 'verifier_config_missing');
  assert.equal(check(good, JOB, { publicKeys: undefined }), 'verifier_config_missing');
});

test('patient lookups and WA Health contacts need typed words on a hard-line record', () => {
  assert.equal(check(record(JOB, ['lookup-job'], { risk: 'low' }), JOB), 'hard-line-needs-hard-line-record');
  for (const address of ['x@health.wa.gov.au', 'x@sub.health.wa.gov.au']) {
    const scopes = approvalScopes('mail-contact', [address]);
    assert.equal(check(record(scopes, ['mail-contact'], { risk: 'low' }), scopes), 'hard-line-needs-hard-line-record', address);
    assert.equal(check(record(scopes, ['mail-contact']), scopes), null, address);
  }
  const card = { kind: 'card', card: { id: 'card-1', question: 'Add this contact?', option: 'Yes', approves: true } };
  for (const [scopes, step] of [[JOB, 'lookup-job'], [CONTACT, 'mail-contact']]) {
    assert.equal(check(record(scopes, [step], card), scopes), 'approval_needs_typed_words');
  }
  assert.equal(check(record(JOB, ['lookup-job'], { words: 'no, not yet' }), JOB), 'words-not-affirmative');
});

test('wildcards, an unnamed agent and odd records are refused', () => {
  assert.equal(check(record(['*'], ['lookup-job']), JOB), 'approval_scope_too_broad');
  assert.equal(check(record(JOB, ['*']), JOB), 'approval_scope_too_broad');
  const good = record(JOB, ['lookup-job']);
  assert.equal(check(good, JOB, { agent: undefined }), 'unknown-agent');
  assert.equal(check(good, JOB, { agent: 'someone-else' }), 'unknown-agent');
  for (const odd of [null, undefined, 'yes', 7, [], [good]]) assert.equal(check(odd, JOB), 'approval_missing_or_malformed');
  for (const scope of [null, [], 'guard_lookup_job:job-1', { targets: 'x', steps: 'y' }]) assert.ok(check({ ...good, scope }, JOB));
});

test('a v2 record never falls back to the HMAC check', () => {
  const secretKey = 'fixture-hmac-key-not-a-secret';
  const legacy = signApproval({ channel: 'josh_chat', sender_id: 'josh-fixture', timestamp: iso(now), nonce: 'n1',
    expires_at: iso(now + 600_000), scope: JOB[0] }, secretKey);
  const cfg = { secretKey, joshApproverId: 'josh-fixture' };
  assert.equal(check(legacy, JOB, cfg), null, 'the legacy kind still works');
  for (const v of [1, 2, '1', null]) {
    const mixed = signApproval({ ...legacy, sig: undefined, signature: undefined, v }, secretKey);
    assert.ok(check(mixed, JOB, cfg), `v=${v}`);
  }
});

test('the script records a contact only for a good record and a named agent', () => {
  const keys = path.join(tmp, 'pubkeys.json');
  const raw = owner.publicKey.export({ format: 'der', type: 'spki' }).subarray(-32).toString('base64');
  writeFileSync(keys, JSON.stringify({ 'owner-key': raw }));
  const run = (rec, args) => {
    const file = path.join(tmp, 'record.json');
    writeFileSync(file, JSON.stringify(rec));
    const { HERMES_APPROVAL_HMAC_KEY, JOSH_APPROVER_ID, OWNER_APPROVAL_AGENT, ...rest } = process.env;
    return spawnSync(process.execPath, [script, '--approval', file, ...args], { encoding: 'utf8',
      env: { ...rest, HOME: tmp, USERPROFILE: tmp, LOCALAPPDATA: tmp, HERMES_HOME: tmp, OWNER_APPROVAL_PUBKEYS_PATH: keys } });
  };
  const good = record(CONTACT, ['mail-contact']);
  const unnamed = run(good, ['mail-contact', 'a@example.org']);
  assert.equal(unnamed.status, 3);
  assert.match(unnamed.stderr, /unknown-agent/);
  assert.equal(run(good, ['--agent', 'codex', 'mail-contact', 'b@example.org']).status, 3);
  const contacts = path.join(tmp, 'run', 'known-contacts.json');
  assert.equal(existsSync(contacts), false, 'a refusal writes nothing');
  const ok = run(good, ['--agent', 'codex', 'mail-contact', 'a@example.org']);
  assert.equal(ok.status, 0, ok.stderr);
  assert.match(ok.stdout, /Recorded: a@example\.org/);
  assert.match(readFileSync(contacts, 'utf8'), /a@example\.org/);
});
