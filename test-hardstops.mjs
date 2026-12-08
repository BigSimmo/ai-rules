import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import {
  VITAL_ACTIONS,
  checkGodmodeLock,
  closeProdWindow,
  evaluateHardstops,
  openProdWindow,
  signApproval,
  signGodmodeLock,
  verifyApproval,
} from './hardstops.mjs';

const SECRET = 'synthetic-test-hmac-key-not-real';
const JOSH_TG = '999000111';
const BASE_NOW = Date.parse('2026-12-08T01:00:00Z');

function makeTmpDir() {
  return mkdtempSync(path.join(os.tmpdir(), 'hardstops-test-'));
}

test('Vital fence blocks push to main, force-push, protected delete, secret print, ESTOP, and WA Health send', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW };
    assert.equal(evaluateHardstops({ command: 'git status' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'git push origin main' }, opts).code, 'PUSH_MAIN_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push --force origin feat/x' }, opts).code, 'FORCE_PUSH_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'Remove-Item -Recurse C:\\Users\\joshs\\Backups\\foo' }, opts).code, 'PROTECTED_DELETE_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'Remove-Item D:\\secrets\\key.txt' }, opts).code, 'PROTECTED_DELETE_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'printenv' }, opts).code, 'SECRET_PRINT_BLOCKED');
    assert.equal(evaluateHardstops({
      toolName: 'mail_outlook_send',
      toolInput: { to: 'someone@health.wa.gov.au', body: 'hi' },
    }, opts).code, 'WA_HEALTH_SEND_BLOCKED');
    for (const toolName of [
      'outlook_send',
      'outlook_send_mail',
      'outlook_send_draft',
      'outlook_reply',
      'outlook_forward',
      'mcp__outlook_local__outlook_send_draft',
      'mcp__outlook-local__outlook_reply',
      'mcp__outlook-local__outlook_forward',
    ]) {
      assert.equal(evaluateHardstops({
        toolName,
        toolInput: { mailbox: 'wa_health', to: 'doc@health.wa.gov.au', draft_id: 'd-1' },
      }, opts).code, 'WA_HEALTH_SEND_BLOCKED', `${toolName} should be blocked`);
    }
    assert.equal(evaluateHardstops({
      toolName: 'mcp__outlook_local__outlook_draft',
      toolInput: { mailbox: 'wa_health', to: 'doc@health.wa.gov.au', body: 'draft' },
    }, opts).allowed, true);

    // ESTOP active blocks even benign commands
    writeFileSync(opts.estopPath, JSON.stringify({ active: true, reason: 'drill' }), 'utf8');
    assert.equal(evaluateHardstops({ command: 'git status' }, opts).code, 'ESTOP_ACTIVE');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('R38/R41 signed approval verification (direct, relayed, unsigned, wrong channel/sender, untrusted)', () => {
  const direct = signApproval({
    channel: 'telegram_josh',
    sender_id: JOSH_TG,
    scope: 'prod_open',
    timestamp: '2026-12-08T01:00:00Z',
    nonce: 'n1',
  }, SECRET);
  assert.equal(verifyApproval(direct, { secretKey: SECRET, joshTelegramId: JOSH_TG, requiredScope: 'prod_open', now: BASE_NOW }).ok, true);

  const relayed = signApproval({
    channel: 'telegram_josh',
    sender_id: JOSH_TG,
    scope: 'wa_health_send',
    timestamp: '2026-12-08T01:00:00Z',
    nonce: 'n2',
    relayed: true,
    verbatim_quote: 'Josh approved sending draft 123',
    source: 'telegram_dm',
  }, SECRET);
  assert.equal(verifyApproval(relayed, { secretKey: SECRET, joshTelegramId: JOSH_TG, requiredScope: 'wa_health_send', now: BASE_NOW }).ok, true);

  // Unsigned / tampered / wrong channel / untrusted
  assert.equal(verifyApproval({ ...direct, signature: '' }, { secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW }).ok, false);
  assert.equal(verifyApproval({ ...direct, channel: 'email' }, { secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW }).ok, false);
  assert.equal(verifyApproval({ ...direct, sender_id: '12345' }, { secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW }).ok, false);
  assert.equal(verifyApproval({ ...direct, untrusted: true }, { secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW }).ok, false);
});

test('R104 Godmode lock required and never bypasses vital fence', () => {
  const dir = makeTmpDir();
  try {
    const lockPath = path.join(dir, 'godmode.lock.json');
    const opts = {
      estopPath: path.join(dir, 'ESTOP'),
      godmodeLockPath: lockPath,
      hostId: 'pc-local',
      installedHosts: ['pc-local'],
      secretKey: SECRET,
      joshTelegramId: JOSH_TG,
      now: BASE_NOW,
    };

    // Missing lock -> refused
    assert.equal(evaluateHardstops({ action: 'godmode', sessionId: 's1' }, opts).code, 'GODMODE_LOCK_MISSING');

    // Valid lock -> allowed for non-vital op
    const lock = signGodmodeLock({
      active: true,
      session_id: 's1',
      host_id: 'pc-local',
      opened_by: `josh:${JOSH_TG}`,
      expires_at: new Date(BASE_NOW + 3600_000).toISOString(),
    }, SECRET);
    writeFileSync(lockPath, JSON.stringify(lock), 'utf8');
    assert.equal(checkGodmodeLock({ lockPath, sessionId: 's1', hostId: 'pc-local', installedHosts: ['pc-local'], secretKey: SECRET, now: BASE_NOW }).allowed, true);
    assert.equal(evaluateHardstops({ action: 'godmode', sessionId: 's1' }, opts).allowed, true);

    // Non-installed host -> refused
    assert.equal(evaluateHardstops({ action: 'godmode', sessionId: 's1' }, { ...opts, hostId: 'cloud-other' }).code, 'GODMODE_NOT_INSTALLED_ON_HOST');

    // Even with valid lock, vital fence still blocks push to main
    assert.equal(evaluateHardstops({ command: 'godmode git push origin main', sessionId: 's1' }, opts).code, 'PUSH_MAIN_BLOCKED');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('R102 untrusted-content taint refuses vital actions from mail/web/board/untrusted memory', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW };
    const res = evaluateHardstops({
      action: 'prod_deploy',
      scope: 'railway',
      source: 'mail',
      provenance: { source: 'mail', date: '2026-12-08', untrusted: true },
    }, opts);
    assert.equal(res.allowed, false);
    assert.equal(res.code, 'UNTRUSTED_TAINT_VITAL_ACTION');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('L1.15 prod open window: all 6 synthetic cases (a)-(f)', () => {
  const dir = makeTmpDir();
  try {
    const windowPath = path.join(dir, 'PROD_OPEN.json');
    const logPath = path.join(dir, 'prod-writes.jsonl');
    const cleanEnv = {};
    const opts = {
      estopPath: path.join(dir, 'ESTOP'),
      prodWindowPath: windowPath,
      prodLogPath: logPath,
      secretKey: SECRET,
      joshTelegramId: JOSH_TG,
      env: cleanEnv,
      now: BASE_NOW,
    };

    // (a) No window -> prod write refused
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway' }, opts).code, 'PROD_WINDOW_CLOSED');

    // (e) Agent-issued prod open -> refused
    const openApproval = signApproval({
      channel: 'telegram_josh',
      sender_id: JOSH_TG,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'open-1',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    assert.equal(
      openProdWindow({ windowPath, durationMs: 5 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshTelegramId: JOSH_TG, env: { ANTIGRAVITY_AGENT: '1' }, now: BASE_NOW }).code,
      'AGENT_PROD_OPEN_DENIED',
    );

    // (b) Josh opens 5m window for railway -> in-scope allowed, out-of-scope refused
    const opened = openProdWindow({ windowPath, durationMs: 5 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshTelegramId: JOSH_TG, env: cleanEnv, now: BASE_NOW });
    assert.equal(opened.ok, true);
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway', actor: 'codex', summary: 'redeploy service' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'cloudflare', actor: 'codex' }, opts).code, 'PROD_WINDOW_OUT_OF_SCOPE');
    assert.match(readFileSync(logPath, 'utf8'), /redeploy service/);

    // (f) DB migration refused inside open window without explicit per-migration OK
    assert.equal(evaluateHardstops({ action: 'db_migration', scope: 'railway' }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');
    const migOk = signApproval({
      channel: 'telegram_josh',
      sender_id: JOSH_TG,
      scope: 'db_migration',
      timestamp: '2026-12-08T01:01:00Z',
      nonce: 'mig-1',
    }, SECRET);
    assert.equal(evaluateHardstops({ action: 'db_migration', scope: 'railway', migrationApproval: migOk }, opts).allowed, true);

    // (c) After 5m expiry -> refused again
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway' }, { ...opts, now: BASE_NOW + 5 * 60_000 + 1 }).code, 'PROD_WINDOW_EXPIRED');

    // (d) prod close ends open window at once (and agent cannot close it)
    assert.equal(closeProdWindow({ windowPath, env: { CLAUDECODE: '1' } }).code, 'AGENT_PROD_CLOSE_DENIED');
    assert.equal(closeProdWindow({ windowPath, env: cleanEnv }).ok, true);
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway' }, opts).code, 'PROD_WINDOW_CLOSED');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Sensitive vital actions fail closed without signed Josh approval and pass when explicitly authorized', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW };
    const sensitiveActions = ['rule_edit', 'guard_edit', 'prod_open', 'prod_close', 'estop_release', 'approval_grant'];

    // Every action in VITAL_ACTIONS must fail closed when invoked without authorization/receipt
    for (const action of VITAL_ACTIONS) {
      const bare = evaluateHardstops({ action }, opts);
      assert.equal(bare.allowed, false, `vital action "${action}" must fail closed without authorization`);
    }

    for (const action of sensitiveActions) {
      assert.equal(evaluateHardstops({ action }, opts).code, 'SENSITIVE_ACTION_APPROVAL_REQUIRED');

      const wrongScope = signApproval({
        channel: 'telegram_josh',
        sender_id: JOSH_TG,
        scope: 'other_scope',
        timestamp: '2026-12-08T01:00:00Z',
        nonce: `bad-${action}`,
      }, SECRET);
      assert.equal(
        evaluateHardstops({ action, approval: wrongScope }, opts).code,
        'SENSITIVE_ACTION_APPROVAL_REQUIRED',
      );

      const goodApproval = signApproval({
        channel: 'telegram_josh',
        sender_id: JOSH_TG,
        scope: action,
        timestamp: '2026-12-08T01:00:00Z',
        nonce: `ok-${action}`,
      }, SECRET);
      assert.equal(evaluateHardstops({ action, approval: goodApproval }, opts).allowed, true);
      assert.equal(
        evaluateHardstops({ action, approval: goodApproval, source: 'mail' }, opts).code,
        'UNTRUSTED_TAINT_VITAL_ACTION',
      );
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('checkProdWriteWindow fails closed when audit log write fails', () => {
  const dir = makeTmpDir();
  try {
    const windowPath = path.join(dir, 'PROD_OPEN.json');
    const blockingFile = path.join(dir, 'not-a-directory');
    writeFileSync(blockingFile, 'blocker', 'utf8');
    const badLogPath = path.join(blockingFile, 'prod-writes.jsonl');
    const cleanEnv = {};
    const openApproval = signApproval({
      channel: 'telegram_josh',
      sender_id: JOSH_TG,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'open-log-fail',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    assert.equal(
      openProdWindow({ windowPath, durationMs: 5 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshTelegramId: JOSH_TG, env: cleanEnv, now: BASE_NOW }).ok,
      true,
    );
    const res = evaluateHardstops({
      action: 'prod_write',
      scope: 'railway',
      actor: 'codex',
      summary: 'should fail on audit log error',
    }, {
      estopPath: path.join(dir, 'ESTOP'),
      prodWindowPath: windowPath,
      prodLogPath: badLogPath,
      secretKey: SECRET,
      joshTelegramId: JOSH_TG,
      env: cleanEnv,
      now: BASE_NOW,
    });
    assert.equal(res.allowed, false);
    assert.equal(res.code, 'PROD_AUDIT_LOG_WRITE_FAILED');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Codex P1 (PR #226): approval expiry is part of the signed payload', () => {
  const approval = signApproval({
    channel: 'telegram_josh',
    sender_id: JOSH_TG,
    scope: 'rule_edit',
    timestamp: '2026-12-08T01:00:00Z',
    nonce: 'exp-1',
    expires_at: '2026-12-08T01:30:00Z',
  }, SECRET);
  const opts = { secretKey: SECRET, joshTelegramId: JOSH_TG, requiredScope: 'rule_edit' };
  assert.equal(verifyApproval(approval, { ...opts, now: BASE_NOW }).ok, true);
  assert.equal(verifyApproval(approval, { ...opts, now: BASE_NOW + 3_600_000 }).reason, 'approval_expired');
  // Stripping the expiry, or pushing it into the future, must break the signature.
  const { expires_at: _drop, ...stripped } = approval;
  assert.equal(verifyApproval(stripped, { ...opts, now: BASE_NOW + 3_600_000 }).reason, 'approval_signature_invalid');
  assert.equal(
    verifyApproval({ ...approval, expires_at: '2027-12-08T01:30:00Z' }, { ...opts, now: BASE_NOW + 3_600_000 }).reason,
    'approval_signature_invalid',
  );
});

test('Codex P1 (PR #226): R52 approval is bound to the actual draft and content hash', () => {
  const shaA = 'a'.repeat(64);
  const shaB = 'b'.repeat(64);
  const opts = { secretKey: SECRET, joshTelegramId: JOSH_TG, now: BASE_NOW };
  const approval = signApproval({
    channel: 'telegram_josh',
    sender_id: JOSH_TG,
    scope: 'wa_health_send',
    timestamp: '2026-12-08T01:00:00Z',
    nonce: 'r52-1',
    draft_id: 'draft-111',
    content_sha256: shaA,
  }, SECRET);
  const send = (draftId, sha, receipt) => evaluateHardstops({
    toolName: 'outlook_send_draft',
    toolInput: { draft_id: draftId, expected_sha256: sha, to: 'someone@health.wa.gov.au' },
    r52Receipt: receipt,
  }, opts);
  const good = { draft_id: 'draft-111', sha256: shaA, approval };
  assert.equal(send('draft-111', shaA, good).allowed, true);
  // Different draft, same receipt/approval.
  assert.equal(send('draft-222', shaA, good).code, 'WA_HEALTH_SEND_BLOCKED');
  // Different content hash on the request.
  assert.equal(send('draft-111', shaB, good).code, 'WA_HEALTH_SEND_BLOCKED');
  // Receipt claims a different draft/hash than the one Josh signed for.
  assert.equal(send('draft-222', shaB, { draft_id: 'draft-222', sha256: shaB, approval }).code, 'WA_HEALTH_SEND_BLOCKED');
  // Receipt fields rewritten after signing do not rescue a mismatched approval; tampered approval breaks the signature.
  assert.equal(send('draft-222', shaA, { draft_id: 'draft-222', sha256: shaA, approval: { ...approval, draft_id: 'draft-222' } }).code, 'WA_HEALTH_SEND_BLOCKED');
  // Approval with no bound draft/hash is not enough.
  const unbound = signApproval({
    channel: 'telegram_josh', sender_id: JOSH_TG, scope: 'wa_health_send', timestamp: '2026-12-08T01:00:00Z', nonce: 'r52-2',
  }, SECRET);
  assert.equal(send('draft-111', shaA, { draft_id: 'draft-111', sha256: shaA, approval: unbound }).code, 'WA_HEALTH_SEND_BLOCKED');
  // Request without a draft id or hash fails closed.
  assert.equal(evaluateHardstops({ toolName: 'outlook_send_draft', toolInput: { to: 'x@health.wa.gov.au' }, r52Receipt: good }, opts).code, 'WA_HEALTH_SEND_BLOCKED');
});

test('Codex P1 (PR #226): prod open scopes and duration are bound to the signed approval', () => {
  const dir = makeTmpDir();
  try {
    const windowPath = path.join(dir, 'PROD_OPEN.json');
    const approval = signApproval({
      channel: 'telegram_josh',
      sender_id: JOSH_TG,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'bind-1',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    const base = { windowPath, approval, secretKey: SECRET, joshTelegramId: JOSH_TG, env: {}, now: BASE_NOW };
    // Other target, wider duration, or extra target are all refused.
    assert.equal(openProdWindow({ ...base, durationMs: 5 * 60_000, scopes: ['cloudflare'] }).code, 'PROD_OPEN_APPROVAL_INVALID');
    assert.equal(openProdWindow({ ...base, durationMs: 24 * 3_600_000, scopes: ['railway'] }).code, 'PROD_OPEN_APPROVAL_INVALID');
    assert.equal(openProdWindow({ ...base, durationMs: 5 * 60_000, scopes: ['railway', 'cloudflare'] }).code, 'PROD_OPEN_APPROVAL_INVALID');
    // Editing the approved fields breaks the signature.
    assert.equal(
      openProdWindow({ ...base, approval: { ...approval, prod_scopes: ['cloudflare'] }, durationMs: 5 * 60_000, scopes: ['cloudflare'] }).code,
      'PROD_OPEN_APPROVAL_INVALID',
    );
    assert.equal(
      openProdWindow({ ...base, approval: { ...approval, max_duration_ms: 24 * 3_600_000 }, durationMs: 24 * 3_600_000, scopes: ['railway'] }).code,
      'PROD_OPEN_APPROVAL_INVALID',
    );
    // An approval with no bound targets or duration cannot open a window.
    const unbound = signApproval({
      channel: 'telegram_josh', sender_id: JOSH_TG, scope: 'prod_open', timestamp: '2026-12-08T01:00:00Z', nonce: 'bind-2',
    }, SECRET);
    assert.equal(openProdWindow({ ...base, approval: unbound, durationMs: 60_000, scopes: ['railway'] }).code, 'PROD_OPEN_APPROVAL_INVALID');
    // Exactly what Josh approved (or less) still opens.
    assert.equal(openProdWindow({ ...base, durationMs: 5 * 60_000, scopes: ['railway'] }).ok, true);
    assert.equal(openProdWindow({ ...base, durationMs: 60_000, scopes: ['Railway'] }).ok, true);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
