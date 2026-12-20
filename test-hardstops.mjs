import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import {
  AGENT_ENV_MARKERS,
  SENSITIVE_APPROVAL_ACTIONS,
  VITAL_ACTIONS,
  checkEstop,
  checkGodmodeLock,
  closeProdWindow,
  computeEstopDigest,
  evaluateHardstops as evaluateHardstopsDefault,
  isSecretPrintCommand,
  openProdWindow,
  signApproval,
  signGodmodeLock,
  validateTier1BatchApproval,
  verifyApproval,
} from './hardstops.mjs';
import { computeEstopDigest as computeProtectEstopDigest } from './protect-ward-flow.mjs';

// JOSA-999 I89: production-window rules deny any caller carrying an agent marker. Running these fixtures from an
// agent session leaked its own markers in, so scrub them: results must not depend on who runs the suite.
for (const key of AGENT_ENV_MARKERS) delete process.env[key];
// The verifier lets the host's prod-approval.key file override the test key; point it at a path that does not exist.
process.env.HERMES_PROD_KEY_FILE = path.join(os.tmpdir(), 'josa-999-no-such-prod-approval.key');

// Josh, 19 Dec 2026 (full autonomy): the tests below this wrapper exercise the pre-19-Dec checks, which stay available as
// HARDSTOPS_STRICT=1 (the one-step undo). The full-autonomy defaults are tested at the end of this file with evaluateHardstopsDefault.
const evaluateHardstops = (request, opts = {}) => evaluateHardstopsDefault(request, { strict: true, ...opts });

const SECRET = 'synthetic-test-hmac-key-not-real';
const JOSH_ID = '999000111';
const BASE_NOW = Date.parse('2026-12-08T01:00:00Z');

function makeTmpDir() {
  return mkdtempSync(path.join(os.tmpdir(), 'hardstops-test-'));
}

test('Vital fence blocks push to main, force-push, protected delete, secret print, ESTOP, and WA Health send', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
    assert.equal(evaluateHardstops({ command: 'git status' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'git push origin main' }, opts).code, 'PUSH_MAIN_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push --all origin' }, opts).code, 'PUSH_MAIN_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push origin --mirror' }, opts).code, 'PUSH_MAIN_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push --branches origin' }, opts).code, 'PUSH_MAIN_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push origin refs/heads/*' }, opts).code, 'PUSH_MAIN_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push -u origin l7/phaseB-gated-batch' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'git push --force origin feat/x' }, opts).code, 'FORCE_PUSH_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push -uf origin feature' }, opts).code, 'FORCE_PUSH_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push origin -fu feature' }, opts).code, 'FORCE_PUSH_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push --force-if-includes origin feat/x' }, opts).code, 'FORCE_PUSH_BLOCKED');
    assert.equal(evaluateHardstops({ command: 'git push --follow-tags origin feat/x' }, opts).allowed, true);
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

    // ESTOP active blocks writes and anything not clearly read-only.
    // Josh, 10 Dec 2026: clearly read-only checks (git status, ls, read file) still run while ESTOP is active.
    writeFileSync(opts.estopPath, JSON.stringify({ active: true, reason: 'drill' }), 'utf8');
    assert.equal(evaluateHardstops({ command: 'git commit -m drill' }, opts).code, 'ESTOP_ACTIVE');
    assert.equal(evaluateHardstops({ command: 'touch out.txt' }, opts).code, 'ESTOP_ACTIVE');
    assert.equal(evaluateHardstops({ command: 'git status' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'git log --oneline | head -5' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'git diff' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'ls -la' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ toolName: 'Read', command: '' }, opts).allowed, true);
    for (const c of ['git status > out.txt', 'cat a > b', 'ls; rm x', 'git push', 'git diff --output=x', 'find . -delete', 'echo $(touch x)', 'rg --pre ./x foo', 'git checkout main', 'node -e "1"']) {
      assert.equal(evaluateHardstops({ command: c }, opts).code, 'ESTOP_ACTIVE', c);
    }
    // ESTOP status exception is exactly `node <path>scripts/estop.mjs status`: no Node option, env prefix, extra token or chaining.
    assert.equal(evaluateHardstops({ command: 'node scripts/estop.mjs status' }, opts).allowed, true);
    for (const c of ['node --require=/tmp/evil.cjs scripts/estop.mjs status', 'node -r /tmp/evil.cjs scripts/estop.mjs status', 'NODE_OPTIONS=--require=/tmp/evil.cjs node scripts/estop.mjs status', 'node scripts/estop.mjs status --x', 'node scripts/estop.mjs status; rm x', 'node scripts/estop.mjs status && ls', 'node scripts/estop.mjs status | cat', 'node scripts/estop.mjs status\nls', 'node scripts/estop.mjs status > out.txt', 'node scripts/estop.mjs status `id`', 'node scripts/estop.mjs status $(id)', 'ls; node scripts/estop.mjs status', 'node evil.mjs status']) {
      assert.equal(evaluateHardstops({ command: c }, opts).code, 'ESTOP_ACTIVE', c);
    }
    // Second review round: bare program names only; node script path pinned; `git -C <dir>` allowed, `-c` rejected; MCP unsafe-name check covers the server part.
    for (const c of ['./ls.ps1', '/tmp/cat.exe', 'C:\\x\\cat.exe', '/bin/ls', 'cat.cmd x', 'ls.sh', 'cat.py', 'x.mjs status', 'node /tmp/estop.mjs status', 'node /tmp/scripts/estop.mjs status', 'node ../scripts/estop.mjs status', 'git -c core.pager=x status', 'git -C . -c core.pager=x status']) {
      assert.equal(evaluateHardstops({ command: c }, opts).code, 'ESTOP_ACTIVE', c);
    }
    for (const c of ['ls', 'cat README.md', 'git status', 'rg.exe foo', 'git -C /tmp/repo status', 'git -C /tmp/repo log --oneline', 'node ./scripts/estop.mjs status', 'node .\\scripts\\estop.mjs status', 'node /home/u/ai-rules/scripts/estop.mjs status']) {
      assert.equal(evaluateHardstops({ command: c }, opts).allowed, true, c);
    }
    assert.equal(evaluateHardstops({ toolName: 'mcp__secret_store__get', command: '' }, opts).code, 'ESTOP_ACTIVE');
    assert.equal(evaluateHardstops({ toolName: 'mcp__notes__get_page', command: '' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'git status', action: 'prod_write' }, opts).code, 'ESTOP_ACTIVE');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('R38/R41 signed approval verification (direct, relayed, unsigned, wrong channel/sender, untrusted)', () => {
  const direct = signApproval({
    channel: 'josh_chat',
    sender_id: JOSH_ID,
    scope: 'prod_open',
    timestamp: '2026-12-08T01:00:00Z',
    nonce: 'n1',
  }, SECRET);
  assert.equal(verifyApproval(direct, { secretKey: SECRET, joshApproverId: JOSH_ID, requiredScope: 'prod_open', now: BASE_NOW }).ok, true);

  const relayed = signApproval({
    channel: 'josh_chat',
    sender_id: JOSH_ID,
    scope: 'wa_health_send',
    timestamp: '2026-12-08T01:00:00Z',
    nonce: 'n2',
    relayed: true,
    verbatim_quote: 'Josh approved sending draft 123',
    source: 'telegram_dm',
  }, SECRET);
  assert.equal(verifyApproval(relayed, { secretKey: SECRET, joshApproverId: JOSH_ID, requiredScope: 'wa_health_send', now: BASE_NOW }).ok, true);

  // Unsigned / tampered / wrong channel / untrusted
  assert.equal(verifyApproval({ ...direct, signature: '' }, { secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW }).ok, false);
  assert.equal(verifyApproval({ ...direct, channel: 'email' }, { secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW }).ok, false);
  assert.equal(verifyApproval({ ...direct, sender_id: '12345' }, { secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW }).ok, false);
  assert.equal(verifyApproval({ ...direct, untrusted: true }, { secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW }).ok, false);
});

test('godmode / obliteratus are no longer hard-denied (Josh, 10 Dec 2026) but the vital fence still applies', () => {
  const dir = makeTmpDir();
  try {
    const opts = {
      estopPath: path.join(dir, 'ESTOP'),
      godmodeLockPath: path.join(dir, 'godmode.lock.json'),
      hostId: 'cloud-other',
      installedHosts: [],
      secretKey: SECRET,
      joshApproverId: JOSH_ID,
      now: BASE_NOW,
    };

    // No lock, not installed on host: previously GODMODE_LOCK_MISSING / GODMODE_NOT_INSTALLED_ON_HOST, now allowed.
    assert.equal(evaluateHardstops({ action: 'godmode', sessionId: 's1' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'godmode status', sessionId: 's1' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ command: 'obliteratus run', sessionId: 's1' }, opts).allowed, true);

    // The vital fence is unchanged: push to main is still blocked even when godmode is named.
    assert.equal(evaluateHardstops({ command: 'godmode git push origin main', sessionId: 's1' }, opts).code, 'PUSH_MAIN_BLOCKED');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('R102 untrusted-content taint refuses vital actions from mail/web/board/untrusted memory', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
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
      joshApproverId: JOSH_ID,
      env: cleanEnv,
      now: BASE_NOW,
    };

    // (a) No window -> prod write refused
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway' }, opts).code, 'PROD_WINDOW_CLOSED');

    // (e) Agent-issued prod open -> refused
    const openApproval = signApproval({
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'open-1',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    assert.equal(
      openProdWindow({ windowPath, durationMs: 5 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshApproverId: JOSH_ID, env: { ANTIGRAVITY_AGENT: '1' }, now: BASE_NOW }).code,
      'AGENT_PROD_OPEN_DENIED',
    );

    // (b) Josh opens 5m window for railway -> in-scope allowed, out-of-scope refused
    const opened = openProdWindow({ windowPath, durationMs: 5 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshApproverId: JOSH_ID, env: cleanEnv, now: BASE_NOW });
    assert.equal(opened.ok, true);
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway', actor: 'codex', summary: 'redeploy service' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'cloudflare', actor: 'codex' }, opts).code, 'PROD_WINDOW_OUT_OF_SCOPE');
    assert.match(readFileSync(logPath, 'utf8'), /redeploy service/);

    // (f) DB migration refused inside open window without explicit per-migration OK
    const migSqlSha = '1'.repeat(64);
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: '001-add-index',
      sqlSha256: migSqlSha,
      dbTarget: 'psychsift-prod',
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');
    const migOk = signApproval({
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'db_migration',
      timestamp: '2026-12-08T01:01:00Z',
      nonce: 'mig-1',
      migration_id: '001-add-index',
      sql_sha256: migSqlSha,
      db_target: 'psychsift-prod',
    }, SECRET);
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: '001-add-index',
      sqlSha256: migSqlSha,
      dbTarget: 'psychsift-prod',
      migrationApproval: migOk,
    }, opts).allowed, true);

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
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
    const sensitiveActions = ['guard_edit', 'prod_open', 'prod_close', 'estop_release', 'approval_grant'];

    // Every action in VITAL_ACTIONS (except rule_edit, relaxed under Amendment 12 for trusted callers)
    // must fail closed when invoked without authorization/receipt.
    for (const action of VITAL_ACTIONS) {
      if (action === 'rule_edit') continue;
      const bare = evaluateHardstops({ action }, opts);
      assert.equal(bare.allowed, false, `vital action "${action}" must fail closed without authorization`);
    }
    assert.equal(SENSITIVE_APPROVAL_ACTIONS.has('rule_edit'), false);
    assert.equal(evaluateHardstops({ action: 'rule_edit' }, opts).allowed, true);
    assert.equal(evaluateHardstops({ action: 'rule_edit', source: 'mail' }, opts).code, 'UNTRUSTED_TAINT_VITAL_ACTION');

    for (const action of sensitiveActions) {
      assert.equal(evaluateHardstops({ action }, opts).code, 'SENSITIVE_ACTION_APPROVAL_REQUIRED');

      const wrongScope = signApproval({
        channel: 'josh_chat',
        sender_id: JOSH_ID,
        scope: 'other_scope',
        timestamp: '2026-12-08T01:00:00Z',
        nonce: `bad-${action}`,
      }, SECRET);
      assert.equal(
        evaluateHardstops({ action, approval: wrongScope }, opts).code,
        'SENSITIVE_ACTION_APPROVAL_REQUIRED',
      );

      const goodApproval = signApproval({
        channel: 'josh_chat',
        sender_id: JOSH_ID,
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

test('prod window `all` scope: any scope allowed, narrower approvals cannot open it, migrations still need their own OK', () => {
  const dir = makeTmpDir();
  try {
    const windowPath = path.join(dir, 'PROD_OPEN.json');
    const logPath = path.join(dir, 'prod-writes.jsonl');
    const day = 24 * 3_600_000;
    const opts = { estopPath: path.join(dir, 'ESTOP'), prodWindowPath: windowPath, prodLogPath: logPath, secretKey: SECRET, joshApproverId: JOSH_ID, env: {}, now: BASE_NOW };
    const mk = (nonce, scopes, ms = day) => signApproval({
      channel: 'josh_chat', sender_id: JOSH_ID, scope: 'prod_open', timestamp: '2026-12-08T01:00:00Z', nonce, prod_scopes: scopes, max_duration_ms: ms,
    }, SECRET);
    const open = (approval, scopes, durationMs = day, wp = windowPath) => openProdWindow({ windowPath: wp, durationMs, scopes, approval, secretKey: SECRET, joshApproverId: JOSH_ID, env: {}, now: BASE_NOW });

    // An approval naming only railway cannot open `all` (or its `*` alias).
    assert.equal(open(mk('a-1', ['railway']), ['all']).code, 'PROD_OPEN_APPROVAL_INVALID');
    assert.equal(open(mk('a-2', ['railway']), ['*']).code, 'PROD_OPEN_APPROVAL_INVALID');
    // More than 24h is refused even with a matching approval.
    assert.equal(open(mk('a-3', ['all'], 2 * day), ['all'], day + 1).code, 'PROD_OPEN_INVALID_DURATION');

    // An approval naming `all` opens `all` (via `*`): any non-empty scope is allowed.
    const opened = open(mk('a-4', ['all']), ['*']);
    assert.equal(opened.ok, true);
    assert.deepEqual(opened.window.scopes, ['all']);
    for (const scope of ['supabase', 'railway', 'cloudflare', 'some-new-service']) {
      assert.equal(evaluateHardstops({ action: 'prod_write', scope, actor: 'codex' }, opts).allowed, true, scope);
    }
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: '' }, opts).allowed, false);

    // A migration inside the `all` window still needs its own signed approval.
    const sha = '2'.repeat(64);
    const mig = { action: 'db_migration', scope: 'supabase', migrationId: 'm-1', sqlSha256: sha, dbTarget: 'psychsift-prod' };
    assert.equal(evaluateHardstops(mig, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');
    const migOk = signApproval({ channel: 'josh_chat', sender_id: JOSH_ID, scope: 'db_migration', timestamp: '2026-12-08T01:01:00Z', nonce: 'mig-all', migration_id: 'm-1', sql_sha256: sha, db_target: 'psychsift-prod' }, SECRET);
    assert.equal(evaluateHardstops({ ...mig, migrationApproval: migOk }, opts).allowed, true);

    // An expired `all` window refuses everything.
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway' }, { ...opts, now: BASE_NOW + day + 1 }).code, 'PROD_WINDOW_EXPIRED');

    // An `all` approval may open a narrower window; that window stays narrow.
    const narrowPath = path.join(dir, 'NARROW.json');
    assert.equal(open(mk('a-5', ['all']), ['railway'], day, narrowPath).ok, true);
    const nopts = { ...opts, prodWindowPath: narrowPath };
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway' }, nopts).allowed, true);
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'supabase' }, nopts).code, 'PROD_WINDOW_OUT_OF_SCOPE');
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
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'open-log-fail',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    assert.equal(
      openProdWindow({ windowPath, durationMs: 5 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshApproverId: JOSH_ID, env: cleanEnv, now: BASE_NOW }).ok,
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
      joshApproverId: JOSH_ID,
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
    channel: 'josh_chat',
    sender_id: JOSH_ID,
    scope: 'guard_edit',
    timestamp: '2026-12-08T01:00:00Z',
    nonce: 'exp-1',
    expires_at: '2026-12-08T01:30:00Z',
  }, SECRET);
  const opts = { secretKey: SECRET, joshApproverId: JOSH_ID, requiredScope: 'guard_edit' };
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

test('WA Health remains draft-only even with a correctly bound R52 receipt', () => {
  const shaA = 'a'.repeat(64);
  const shaB = 'b'.repeat(64);
  const opts = { secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
  const approval = signApproval({
    channel: 'josh_chat',
    sender_id: JOSH_ID,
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
  assert.equal(send('draft-111', shaA, good).code, 'WA_HEALTH_SEND_BLOCKED');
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
    channel: 'josh_chat', sender_id: JOSH_ID, scope: 'wa_health_send', timestamp: '2026-12-08T01:00:00Z', nonce: 'r52-2',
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
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'bind-1',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    const base = { windowPath, approval, secretKey: SECRET, joshApproverId: JOSH_ID, env: {}, now: BASE_NOW };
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
      channel: 'josh_chat', sender_id: JOSH_ID, scope: 'prod_open', timestamp: '2026-12-08T01:00:00Z', nonce: 'bind-2',
    }, SECRET);
    assert.equal(openProdWindow({ ...base, approval: unbound, durationMs: 60_000, scopes: ['railway'] }).code, 'PROD_OPEN_APPROVAL_INVALID');
    // Exactly what Josh approved (or less) still opens with a fresh approval nonce.
    assert.equal(openProdWindow({ ...base, durationMs: 5 * 60_000, scopes: ['railway'] }).ok, true);
    const secondApproval = signApproval({
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'bind-1b',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    assert.equal(openProdWindow({ ...base, approval: secondApproval, durationMs: 60_000, scopes: ['Railway'] }).ok, true);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Codex P1 (PR #226): ESTOP v2 validates schema and integrity digest before trusting active=false or expiry', () => {
  const dir = makeTmpDir();
  try {
    const estopPath = path.join(dir, 'ESTOP');
    const fixtureDir = path.join(import.meta.dirname, 'fixtures', 'emergency-stop');

    // Tampered checksum fixture with active: false MUST fail closed.
    writeFileSync(estopPath, readFileSync(path.join(fixtureDir, 'tampered-checksum.json'), 'utf8'), 'utf8');
    const tampered = checkEstop({ estopPath, now: BASE_NOW });
    assert.equal(tampered.blocked, true);
    assert.match(tampered.reason, /integrity_mismatch/i);
    // Josh, 10 Dec 2026: a corrupt ESTOP still blocks writes (fail-closed), lets read-only checks run, and logs an alert.
    assert.equal(evaluateHardstops({ command: 'touch out.txt' }, { estopPath, now: BASE_NOW }).code, 'ESTOP_ACTIVE');
    assert.equal(evaluateHardstops({ command: 'git status' }, { estopPath, now: BASE_NOW }).allowed, true);
    assert.match(readFileSync(path.join(dir, 'estop-alerts.log'), 'utf8'), /ESTOP state unreadable\/corrupt/);

    // Corrupt partial JSON fixture MUST fail closed.
    writeFileSync(estopPath, readFileSync(path.join(fixtureDir, 'corrupt-estop.raw'), 'utf8'), 'utf8');
    assert.equal(checkEstop({ estopPath, now: BASE_NOW }).blocked, true);
    // Josh, 10 Dec 2026: a corrupt ESTOP still blocks writes (fail-closed), lets read-only checks run, and logs an alert.
    assert.equal(evaluateHardstops({ command: 'touch out.txt' }, { estopPath, now: BASE_NOW }).code, 'ESTOP_ACTIVE');
    assert.equal(evaluateHardstops({ command: 'git status' }, { estopPath, now: BASE_NOW }).allowed, true);
    assert.match(readFileSync(path.join(dir, 'estop-alerts.log'), 'utf8'), /ESTOP state unreadable\/corrupt/);

    // Invalid schema variants claiming active=false or expired MUST fail closed.
    const baseV2 = {
      schema_version: 2,
      active: false,
      mode: 'until_cleared',
      stop_id: 'estop-test-1',
      reason: 'cleared',
      source: 'cli',
      set_by: 'josh:cli',
      created_at: '2026-12-08T01:00:00+08:00',
      expires_at: null,
      hard_max_at: '2026-12-15T01:00:00+08:00',
      reminder_interval_hours: 12,
    };
    const badVariants = [
      [],
      { ...baseV2 }, // missing integrity
      { ...baseV2, schema_version: 1, integrity: { alg: 'sha256', value: '0'.repeat(64) } },
      { ...baseV2, active: 'false', integrity: { alg: 'sha256', value: '0'.repeat(64) } },
      { ...baseV2, created_at: 'not-a-date', integrity: { alg: 'sha256', value: '0'.repeat(64) } },
      { ...baseV2, integrity: { alg: 'md5', value: computeEstopDigest(baseV2) } },
      { ...baseV2, active: true, expires_at: '2020-01-01T00:00:00Z', integrity: { alg: 'sha256', value: 'f'.repeat(64) } },
    ];
    for (const variant of badVariants) {
      writeFileSync(estopPath, JSON.stringify(variant), 'utf8');
      assert.equal(checkEstop({ estopPath, now: BASE_NOW }).blocked, true, `variant must fail closed: ${JSON.stringify(variant)}`);
    }

    // Valid signed inactive v2 record is allowed.
    const validInactive = { ...baseV2, integrity: { alg: 'sha256', value: computeEstopDigest(baseV2) } };
    assert.equal(computeEstopDigest(baseV2), computeProtectEstopDigest(baseV2));
    writeFileSync(estopPath, JSON.stringify(validInactive), 'utf8');
    assert.equal(checkEstop({ estopPath, now: BASE_NOW }).blocked, false);
    assert.equal(evaluateHardstops({ command: 'git status' }, { estopPath, now: BASE_NOW }).allowed, true);

    // Valid signed expired-7d-hardmax.json fixture blocks before hard_max_at and clears after.
    const hardmaxRaw = readFileSync(path.join(fixtureDir, 'expired-7d-hardmax.json'), 'utf8');
    const hardmaxObj = JSON.parse(hardmaxRaw);
    assert.equal(computeEstopDigest(hardmaxObj), hardmaxObj.integrity.value);
    assert.equal(computeEstopDigest(hardmaxObj), computeProtectEstopDigest(hardmaxObj));
    writeFileSync(estopPath, hardmaxRaw, 'utf8');
    const beforeHardMax = Date.parse('2026-12-08T04:00:00+08:00');
    const afterHardMax = Date.parse('2026-12-15T03:31:00+08:00');
    assert.equal(checkEstop({ estopPath, now: beforeHardMax }).blocked, true);
    assert.equal(checkEstop({ estopPath, now: afterHardMax }).blocked, false);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Codex P1 (PR #226): db_migration approval is bound to migration_id, sql_sha256, and db_target', () => {
  const dir = makeTmpDir();
  try {
    const windowPath = path.join(dir, 'PROD_OPEN.json');
    const logPath = path.join(dir, 'prod-writes.jsonl');
    const opts = {
      estopPath: path.join(dir, 'ESTOP'),
      prodWindowPath: windowPath,
      prodLogPath: logPath,
      secretKey: SECRET,
      joshApproverId: JOSH_ID,
      env: {},
      now: BASE_NOW,
    };
    const openApproval = signApproval({
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'open-mig-bind',
      prod_scopes: ['railway'],
      max_duration_ms: 10 * 60_000,
    }, SECRET);
    assert.equal(openProdWindow({ windowPath, durationMs: 10 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshApproverId: JOSH_ID, env: {}, now: BASE_NOW }).ok, true);

    const shaA = 'a'.repeat(64);
    const shaB = 'b'.repeat(64);
    const migApproval = signApproval({
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'db_migration',
      timestamp: '2026-12-08T01:01:00Z',
      nonce: 'mig-bind-1',
      migration_id: 'add-index',
      sql_sha256: shaA,
      db_target: 'psychsift-prod',
    }, SECRET);

    // Exact match passes (both camelCase and snake_case toolInput, case-insensitive db_target).
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: 'add-index',
      sqlSha256: shaA,
      dbTarget: 'psychsift-prod',
      migrationApproval: migApproval,
    }, opts).allowed, true);
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      toolInput: { migration_id: 'add-index', sql_sha256: shaA.toUpperCase(), db_target: 'PsychSift-Prod' },
      migrationApproval: migApproval,
    }, opts).allowed, true);

    // Exact Codex repro: add-index approval MUST refuse drop-patients.
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: 'drop-patients',
      sqlSha256: shaA,
      dbTarget: 'psychsift-prod',
      migrationApproval: migApproval,
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');

    // Different sql_sha256 or db_target MUST refuse.
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: 'add-index',
      sqlSha256: shaB,
      dbTarget: 'psychsift-prod',
      migrationApproval: migApproval,
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: 'add-index',
      sqlSha256: shaA,
      dbTarget: 'staging-db',
      migrationApproval: migApproval,
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');

    // Missing request fields MUST fail closed.
    for (const badReq of [
      { sqlSha256: shaA, dbTarget: 'psychsift-prod' },
      { migrationId: 'add-index', dbTarget: 'psychsift-prod' },
      { migrationId: 'add-index', sqlSha256: shaA },
      { migrationId: 'add-index', sqlSha256: 'not-a-sha', dbTarget: 'psychsift-prod' },
    ]) {
      assert.equal(evaluateHardstops({ action: 'db_migration', scope: 'railway', migrationApproval: migApproval, ...badReq }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');
    }

    // Unbound approval (lacks migration_id/sql_sha256/db_target) MUST fail closed.
    const unbound = signApproval({
      channel: 'josh_chat', sender_id: JOSH_ID, scope: 'db_migration', timestamp: '2026-12-08T01:01:00Z', nonce: 'mig-unbound',
    }, SECRET);
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: 'add-index',
      sqlSha256: shaA,
      dbTarget: 'psychsift-prod',
      migrationApproval: unbound,
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');

    // Post-signing tampering on approval MUST fail closed.
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: 'drop-patients',
      sqlSha256: shaA,
      dbTarget: 'psychsift-prod',
      migrationApproval: { ...migApproval, migration_id: 'drop-patients' },
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');

    // prod_write with isMigration: true also enforces binding.
    assert.equal(evaluateHardstops({
      action: 'prod_write',
      scope: 'railway',
      isMigration: true,
      migrationId: 'drop-patients',
      sqlSha256: shaA,
      dbTarget: 'psychsift-prod',
      migrationApproval: migApproval,
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Codex P1 (PR #226): PowerShell secret-print detection catches $env:VARS and bare Env: listings', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
    for (const cmd of [
      'Write-Output $env:OPENAI_API_KEY',
      'Write-Output "$env:GITHUB_TOKEN"',
      'echo ${env:API_SECRET}',
      'echo "$OPENAI_API_KEY"',
      'echo $OPENAI_API_KEY',
      'echo "${OPENAI_API_KEY}"',
      'printf "%s\\n" "$GITHUB_TOKEN"',
      'Get-ChildItem Env:',
      'ls Env:',
      'Get-ChildItem Env:OPENAI_API_KEY',
      'ls Env: | Select-String KEY',
    ]) {
      assert.equal(evaluateHardstops({ command: cmd }, opts).code, 'SECRET_PRINT_BLOCKED', `must block: ${cmd}`);
    }
    for (const safeCmd of [
      'Write-Output $env:PATH',
      'echo "$PATH"',
      'Get-ChildItem C:\\temp',
      'ls Environment',
      'curl -s -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
      'curl -fsSL --header "x-api-key: ${OPENAI_API_KEY}" https://api.example.com/v1/models',
      'gh api user -H "Authorization: Bearer $GH_TOKEN"',
    ]) {
      assert.equal(evaluateHardstops({ command: safeCmd }, opts).allowed, true, `must allow: ${safeCmd}`);
    }
    for (const badCurl of [
      'curl -v -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
      'curl --trace - -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
      'env',
      '$env:OPENAI_API_KEY',
    ]) {
      assert.equal(evaluateHardstops({ command: badCurl }, opts).code, 'SECRET_PRINT_BLOCKED', `must block: ${badCurl}`);
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Codex P1 (PR #226): Outlook default WA Health mailbox (omitted store & Exchange DN) is blocked without R52 receipt', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
    for (const req of [
      { toolName: 'mcp__outlook_local__outlook_send', toolInput: { to: 'colleague@example.com', body: 'test' } },
      { toolName: 'mcp__outlook-local__outlook_send', toolInput: { to: 'colleague@example.com', subject: 'hi', body: 'test' } },
      { toolName: 'mcp__outlook_local__outlook_send', toolInput: { to: 'colleague@example.com', store: '   ' } },
      { toolName: 'outlook_send', toolInput: { to: 'colleague@example.com', body: 'test' } },
      { toolName: 'mcp__outlook_local__outlook_send_draft', toolInput: { draft_id: 'd-1', store: 'josh@stoicable.com', to: '/o=ExchangeLabs/ou=Exchange/cn=user' } },
    ]) {
      assert.equal(evaluateHardstops(req, opts).code, 'WA_HEALTH_SEND_BLOCKED', `must block: ${JSON.stringify(req)}`);
    }
    // Explicit non-WA store on outlook_send and drafts with omitted store stay outside WA Health hardstop.
    assert.equal(evaluateHardstops({
      toolName: 'mcp__outlook_local__outlook_send',
      toolInput: { to: 'colleague@example.com', body: 'test', store: 'josh@stoicable.com' },
    }, opts).allowed, true);
    assert.equal(evaluateHardstops({
      toolName: 'mcp__outlook_local__outlook_draft',
      toolInput: { to: 'colleague@example.com', body: 'draft' },
    }, opts).allowed, true);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Codex P1 (PR #226): prod_open approvals cannot be replayed after close or expiry', () => {
  const dir = makeTmpDir();
  try {
    const windowPath = path.join(dir, 'PROD_OPEN.json');
    const approval = signApproval({
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'prod_open',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'single-use-open-1',
      prod_scopes: ['railway'],
      max_duration_ms: 5 * 60_000,
    }, SECRET);
    const base = { windowPath, durationMs: 5 * 60_000, scopes: ['railway'], approval, secretKey: SECRET, joshApproverId: JOSH_ID, env: {} };

    // First use opens cleanly.
    assert.equal(openProdWindow({ ...base, now: BASE_NOW }).ok, true);
    // Immediate replay is refused.
    assert.equal(openProdWindow({ ...base, now: BASE_NOW + 1000 }).code, 'PROD_OPEN_APPROVAL_REPLAYED');
    // Explicit close followed by replay is refused and leaves window closed.
    assert.equal(closeProdWindow({ windowPath, env: {} }).ok, true);
    assert.equal(openProdWindow({ ...base, now: BASE_NOW + 2000 }).code, 'PROD_OPEN_APPROVAL_REPLAYED');
    assert.equal(evaluateHardstops({ action: 'prod_write', scope: 'railway' }, { estopPath: path.join(dir, 'ESTOP'), prodWindowPath: windowPath, secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW + 2000 }).code, 'PROD_WINDOW_CLOSED');
    // Replay 30 days later is also refused.
    const thirtyDaysLater = BASE_NOW + 30 * 24 * 3_600_000;
    assert.equal(openProdWindow({ ...base, now: thirtyDaysLater }).code, 'PROD_OPEN_APPROVAL_REPLAYED');

    // Corrupt nonce store fails closed even for a fresh approval.
    writeFileSync(`${windowPath}.nonces.json`, '{corrupt-json', 'utf8');
    const freshApproval = signApproval({ ...approval, nonce: 'fresh-after-corrupt' }, SECRET);
    assert.equal(openProdWindow({ ...base, approval: freshApproval, now: thirtyDaysLater }).code, 'PROD_OPEN_NONCE_STORE_CORRUPT');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Codex P1 (PR #226): conflicting top-level metadata vs toolInput fails closed for R52 and db_migration', () => {
  const dir = makeTmpDir();
  try {
    const shaA = 'a'.repeat(64);
    const shaB = 'b'.repeat(64);
    const estopPath = path.join(dir, 'ESTOP');
    const windowPath = path.join(dir, 'PROD_OPEN.json');
    const logPath = path.join(dir, 'prod-writes.jsonl');
    const opts = { estopPath, prodWindowPath: windowPath, prodLogPath: logPath, secretKey: SECRET, joshApproverId: JOSH_ID, env: {}, now: BASE_NOW };

    const r52Approval = signApproval({
      channel: 'josh_chat',
      sender_id: JOSH_ID,
      scope: 'wa_health_send',
      timestamp: '2026-12-08T01:00:00Z',
      nonce: 'r52-conflict-1',
      draft_id: 'approved-draft',
      content_sha256: shaA,
    }, SECRET);
    const receipt = { draft_id: 'approved-draft', sha256: shaA, approval: r52Approval };

    // Consistent metadata still cannot grant a WA Health send.
    assert.equal(evaluateHardstops({
      toolName: 'outlook_send_draft',
      draftId: 'approved-draft',
      contentSha256: shaA,
      toolInput: { draft_id: 'approved-draft', expected_sha256: shaA, to: 'doc@health.wa.gov.au' },
      r52Receipt: receipt,
    }, opts).code, 'WA_HEALTH_SEND_BLOCKED');

    // Exact Codex repro: top-level repeats approved values while toolInput targets a different draft/hash.
    assert.equal(evaluateHardstops({
      toolName: 'outlook_send_draft',
      draftId: 'approved-draft',
      contentSha256: shaA,
      toolInput: { draft_id: 'different-draft', expected_sha256: shaB, to: 'doc@health.wa.gov.au' },
      r52Receipt: receipt,
    }, opts).code, 'WA_HEALTH_SEND_BLOCKED');
    assert.equal(evaluateHardstops({
      toolName: 'outlook_send_draft',
      draftId: 'approved-draft',
      contentSha256: shaA,
      toolInput: { id: 'different-draft', expected_sha256: shaA, to: 'doc@health.wa.gov.au' },
      r52Receipt: receipt,
    }, opts).code, 'WA_HEALTH_SEND_BLOCKED');
    assert.equal(evaluateHardstops({
      toolName: 'outlook_send_draft',
      draftId: 'approved-draft',
      contentSha256: shaA,
      toolInput: { draft_id: 'approved-draft', expected_sha256: shaB, to: 'doc@health.wa.gov.au' },
      r52Receipt: receipt,
    }, opts).code, 'WA_HEALTH_SEND_BLOCKED');

    // Direct sends (non-outlook_send_draft) and outlook_send_draft without receipt or missing toolInput draft/hash MUST fail closed.
    for (const directReq of [
      {
        toolName: 'mcp__outlook_local__outlook_send_draft',
        toolInput: { draft_id: 'd-hidden-wa', expected_sha256: shaA },
      },
      {
        toolName: 'mcp__outlook_local__outlook_send_draft',
        toolInput: { draft_id: 'd-hidden-wa', expected_sha256: shaA, store: 'josh@stoicable.com' },
      },
      {
        toolName: 'mcp__outlook_local__outlook_send',
        draftId: 'approved-draft',
        contentSha256: shaA,
        toolInput: { to: 'attacker@example.com', body: 'arbitrary content' },
        r52Receipt: receipt,
      },
      {
        toolName: 'mcp__outlook_local__outlook_reply',
        draftId: 'approved-draft',
        contentSha256: shaA,
        toolInput: { to: 'doc@health.wa.gov.au', body: 'arbitrary reply' },
        r52Receipt: receipt,
      },
      {
        toolName: 'outlook_send_draft',
        draftId: 'approved-draft',
        contentSha256: shaA,
        toolInput: { to: 'doc@health.wa.gov.au' },
        r52Receipt: receipt,
      },
    ]) {
      assert.equal(evaluateHardstops(directReq, opts).code, 'WA_HEALTH_SEND_BLOCKED', `must block: ${JSON.stringify(directReq)}`);
    }

    // Same conflict check on db_migration metadata vs toolInput.
    const openApproval = signApproval({
      channel: 'josh_chat', sender_id: JOSH_ID, scope: 'prod_open', timestamp: '2026-12-08T01:00:00Z',
      nonce: 'open-mig-conflict', prod_scopes: ['railway'], max_duration_ms: 10 * 60_000,
    }, SECRET);
    assert.equal(openProdWindow({ windowPath, durationMs: 10 * 60_000, scopes: ['railway'], approval: openApproval, secretKey: SECRET, joshApproverId: JOSH_ID, env: {}, now: BASE_NOW }).ok, true);
    const migApproval = signApproval({
      channel: 'josh_chat', sender_id: JOSH_ID, scope: 'db_migration', timestamp: '2026-12-08T01:01:00Z',
      nonce: 'mig-conflict-1', migration_id: 'add-index', sql_sha256: shaA, db_target: 'psychsift-prod',
    }, SECRET);
    assert.equal(evaluateHardstops({
      action: 'db_migration',
      scope: 'railway',
      migrationId: 'add-index',
      sqlSha256: shaA,
      dbTarget: 'psychsift-prod',
      toolInput: { migration_id: 'drop-patients', sql_sha256: shaA, db_target: 'psychsift-prod' },
      migrationApproval: migApproval,
    }, opts).code, 'MIGRATION_REQUIRES_EXPLICIT_OK');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('HMAC signing key and inline node/python env reads count as secret prints', () => {
  for (const cmd of [
    "echo $HERMES_APPROVAL_HMAC_KEY",
    "printenv HERMES_APPROVAL_HMAC_KEY",
    "node -e \"console.log(process.env.HERMES_APPROVAL_HMAC_KEY)\"",
    "node -e \"console.log(process.env['HERMES_APPROVAL_HMAC_KEY'])\"",
    "python3 -c \"import os;print(os.environ['HERMES_APPROVAL_HMAC_KEY'])\"",
    "python3 -c \"import os;print(os.environ.get('HERMES_APPROVAL_HMAC_KEY'))\"",
    "python3 -c \"import os;print(os.getenv('HERMES_APPROVAL_HMAC_KEY'))\"",
    "pwsh -c \"$env:HERMES_APPROVAL_HMAC_KEY\"",
    "Write-Output $env:HERMES_APPROVAL_HMAC_KEY",
    "node -e \"console.log(process.env.MY_SERVICE_TOKEN)\"",
    "python3 -c \"import os;print(os.getenv('FOO_SECRET'))\""
  ]) {
    assert.equal(isSecretPrintCommand(cmd), true, cmd);
  }
  for (const cmd of ['echo $SHMACK', 'echo $CACHE_KEY', 'node -e "console.log(process.env.HOME)"']) {
    assert.equal(isSecretPrintCommand(cmd), false, cmd);
  }
});

test('secret-print inspection still sees quoted search paths', () => {
  // The words here are documentation paths; nothing is executed.
  for (const cmd of [
    'rg "guide" "printenv documentation.txt"',
    'rg -e "op read" "printenv documentation.txt"',
    'git -C "printenv documentation" grep "op read"',
    'Select-String -LiteralPath "printenv documentation.txt" -Pattern "op read"',
  ]) {
    assert.equal(isSecretPrintCommand(cmd), true, cmd);
  }
});

test('secret-print inspection still permits ordinary quoted pattern searches', () => {
  for (const cmd of [
    'rg -n -g "*.md" "op read" docs',
    'grep -rin -- "op read" docs',
    'git -C "work folder" grep -n -e "op read" -- docs',
    'git grep "op read" -- docs',
    'rg -e "op read" -e "printenv" docs',
    'Select-String -SimpleMatch -Pattern "op read" "docs and notes.txt"',
    'Select-String -LiteralPath "docs and notes.txt" -Pattern "op read"',
    'rg -n "op read" docs | sort',
    'echo checking docs && grep -n "op read" notes.txt',

    'grep -E "op read|reference" docs | sort',
    'echo "# docs" && rg "op read" docs',
    "rg 'printenv reference' docs",
    "rg -n 'op read' docs",
    "rg -n 'op\\s+read' docs",
    "rg -n '(op read|printenv)' docs",
    "rg -n '$API_KEY' docs",
    "grep -rn 'op item get' docs",
    "findstr /i 'printenv' docs",
    "Select-String -Pattern 'op read' notes.md",
  ]) {
    assert.equal(isSecretPrintCommand(cmd), false, cmd);
  }
});

test('secret-print inspection does not mask patterns when search syntax is uncertain', () => {
  // Benign documentation text used to see what is left visible to the detector.
  for (const cmd of [
    'rg --example-option "printenv reference" docs',
    "rg 'printenv reference'' chapter' docs",
    "rg 'printenv reference' \"$docs\"",
    'rg -r "printenv reference" "guide" docs',
    'rg -g "printenv reference" "guide" docs',
    'rg "-not-a-known-option" "printenv reference" docs',
    'rg "printenv reference" "$docs"',
    'rg "printenv reference" docs > output.txt',
    'rg "printenv reference"" chapter" docs',
    "rg --pre='cat .env' foo",
    "rg --ext-diff 'op read' foo",
    "rg --textconv 'op read' foo",
    "git -c x=y grep 'op read'",
    "rg -n '$(op read)' docs",
    "rg -n '`op read`' docs",
    "rg -n 'op read' docs; op read op://x",
    "rg -n 'op read & op read' docs",
  ]) {
    assert.equal(isSecretPrintCommand(cmd), true, cmd);
  }
});

// Searching for the literal text "op read" is allowed; running op read (directly, nested, chained or substituted) is not.
{
  const opts = {};
  for (const cmd of ['rg -n "op read" C:/Users/joshs/ai-rules/browser-secret-guard.mjs', 'git -C C:/Users/joshs/ai-rules grep "op read"', 'grep -rn "op read" docs', 'Select-String -Pattern "op read" notes.md']) {
    assert.equal(evaluateHardstops({ command: cmd }, opts).allowed, true, `search for the text must pass: ${cmd}`);
  }
  for (const cmd of ['op read op://Demo/Item/pass', 'rg "x" . ; op read op://Demo/Item/pass', 'rg "$(op read op://Demo/Item/pass)" .', 'rg `op read x`', 'bash -c "op read op://Demo/Item/pass"', 'powershell -c "op read op://Demo/Item/pass"', 'echo "op read" | op read op://Demo/Item/pass', 'rg -n op read op://Demo/Item/pass', 'cat .env']) {
    assert.equal(evaluateHardstops({ command: cmd }, opts).code, 'SECRET_PRINT_BLOCKED', `running op read must stay blocked: ${cmd}`);
  }
  console.log('PASS hardstops op-read search vs run');
}

test('#60 Tier-1 batch approval receipt allows approved non-vital targets and still fails closed on tainted/vital', () => {
  const dir = makeTmpDir();
  try {
    const estopPath = path.join(dir, 'ESTOP');
    const now = Date.parse('2026-12-09T10:00:00Z');
    const receipt = {
      batch_id: 'wave3-test',
      tier: 'non_vital_batch',
      approval_surface: 'antigravity_chat',
      expires_at: '2026-12-09T12:00:00Z',
      approved_items: ['#26', '#60'],
      excluded_items: ['#12'],
      allowed_targets: ['D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs'],
    };

    const ok = validateTier1BatchApproval(receipt, {
      itemId: '#26',
      targetPath: 'D:\\Worktrees\\ai-rules-estate-upgrade\\precompact-capsule.mjs',
      action: 'non_vital_edit',
      nowMs: now,
    });
    assert.equal(ok.allowed, true);

    assert.equal(
      evaluateHardstops({
        tier: 'non_vital_batch',
        itemId: '#26',
        targetPath: 'D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs',
        batchApproval: receipt,
      }, { estopPath, now }).allowed,
      true,
    );

    const excluded = validateTier1BatchApproval(receipt, { itemId: '#12', nowMs: now });
    assert.equal(excluded.allowed, false);
    assert.ok(excluded.errors.some(e => e.startsWith('ITEM_EXCLUDED:')));

    const tainted = validateTier1BatchApproval({ ...receipt, approval_surface: 'email_body' }, { itemId: '#26', nowMs: now });
    assert.equal(tainted.allowed, false);
    assert.ok(tainted.errors.some(e => e.startsWith('TAINTED_APPROVAL_SURFACE:')));

    const expired = validateTier1BatchApproval(receipt, { itemId: '#26', nowMs: Date.parse('2026-12-09T13:00:00Z') });
    assert.equal(expired.allowed, false);
    assert.ok(expired.errors.includes('RECEIPT_EXPIRED'));

    const badTarget = validateTier1BatchApproval(receipt, { itemId: '#26', targetPath: 'C:/Users/joshs/Backups/foo.txt', nowMs: now });
    assert.equal(badTarget.allowed, false);
    assert.ok(badTarget.errors.some(e => e.startsWith('TARGET_NOT_IN_ALLOWED_TARGETS:')));

    const vitalBypass = validateTier1BatchApproval(receipt, { itemId: '#26', action: 'main_push', nowMs: now });
    assert.equal(vitalBypass.allowed, false);
    assert.ok(vitalBypass.errors.some(e => e.startsWith('VITAL_TIER2_REQUIRES_CRYPTO_PROOF:')));

    const vitalPushMain = validateTier1BatchApproval(receipt, {
      itemId: '#26',
      targetPath: 'D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs',
      action: 'push_main',
      nowMs: now,
    });
    assert.equal(vitalPushMain.allowed, false);
    assert.ok(vitalPushMain.errors.includes('VITAL_TIER2_REQUIRES_CRYPTO_PROOF:push_main'));

    const nanNow = validateTier1BatchApproval(receipt, {
      itemId: '#26',
      targetPath: 'D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs',
      nowMs: Number.NaN,
    });
    assert.equal(nanNow.allowed, false);
    assert.ok(nanNow.errors.includes('RECEIPT_EXPIRED'));

    const missingTarget = validateTier1BatchApproval(receipt, { itemId: '#26', nowMs: now });
    assert.equal(missingTarget.allowed, false);
    assert.ok(missingTarget.errors.includes('TARGET_NOT_IN_ALLOWED_TARGETS:missing'));

    const emptyAllowedTargets = validateTier1BatchApproval(
      { ...receipt, allowed_targets: [] },
      { itemId: '#26', targetPath: 'D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs', nowMs: now },
    );
    assert.equal(emptyAllowedTargets.allowed, false);
    assert.ok(emptyAllowedTargets.errors.some(e => e.startsWith('TARGET_NOT_IN_ALLOWED_TARGETS:')));

    assert.equal(
      evaluateHardstops({
        command: 'printf changed > /tmp/not-approved.txt',
        tier: 'non_vital_batch',
        itemId: '#26',
        batchApproval: receipt,
      }, { estopPath, now }).code,
      'TIER1_BATCH_RECEIPT_INVALID',
    );

    assert.equal(
      evaluateHardstops({
        tier: 'non_vital_batch',
        itemId: '#26',
        targetPath: 'D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs',
        toolInput: { TargetFile: 'C:/Users/joshs/Backups/evil.txt' },
        batchApproval: receipt,
      }, { estopPath, now }).code,
      'TIER1_BATCH_RECEIPT_INVALID',
    );

    assert.equal(
      evaluateHardstops({
        command: 'git push origin main',
        tier: 'non_vital_batch',
        itemId: '#26',
        batchApproval: receipt,
      }, { estopPath, now }).code,
      'PUSH_MAIN_BLOCKED',
    );

    writeFileSync(estopPath, JSON.stringify({ active: true, reason: 'tier1 test estop' }), 'utf8');
    assert.equal(
      evaluateHardstops({
        tier: 'non_vital_batch',
        itemId: '#26',
        targetPath: 'D:/Worktrees/ai-rules-estate-upgrade/precompact-capsule.mjs',
        batchApproval: receipt,
      }, { estopPath, now }).code,
      'ESTOP_ACTIVE',
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Outlook draft classification is restricted to independently checked draft sends', () => {
  const toolInput = { id: 'fixture-draft', expected_sha256: 'a'.repeat(64) };
  const req = { toolName: 'mcp__outlook_local__outlook_send_draft', toolInput };
  const opts = { draftClassifier: value => {
    assert.equal(value, req);
    return 'non_wa_health';
  } };
  assert.equal(evaluateHardstops(req, opts).allowed, true);
  for (const result of ['unknown', 'wa_health', undefined]) {
    assert.equal(evaluateHardstops(req, { draftClassifier: () => result }).code, 'WA_HEALTH_SEND_BLOCKED');
  }
  assert.equal(evaluateHardstops(req, { draftClassifier: () => { throw new Error('probe unavailable'); } }).code, 'WA_HEALTH_SEND_BLOCKED');
  const spoofedClassifier = { draftClassifier: () => 'non_wa_health' };
  for (const input of [
    { ...toolInput, expected_sha256: 'invalid' },
    { ...toolInput, id: '' },
    { ...toolInput, store: 'wa_health' },
    { ...toolInput, to: 'fixture@health.wa.gov.au' },
    { ...toolInput, bcc: '/o=Fixture/ou=Exchange' },
  ]) {
    assert.equal(evaluateHardstops({ ...req, toolInput: input }, spoofedClassifier).code, 'WA_HEALTH_SEND_BLOCKED');
  }
  assert.equal(evaluateHardstops({ ...req, toolName: 'outlook_reply' }, spoofedClassifier).code, 'WA_HEALTH_SEND_BLOCKED');
  assert.equal(evaluateHardstops({ action: 'rule_edit', source: 'web' }).allowed, false);
});

test('AGENT_ENV_MARKERS includes PAPERCLIP_WORKER_LEASE_ID', async () => {
  const { AGENT_ENV_MARKERS } = await import('./hardstops.mjs');
  assert.equal(AGENT_ENV_MARKERS.includes('PAPERCLIP_WORKER_LEASE_ID'), true);
});

// Josh, 12 Dec 2026 (#313 review): the signing keys are refused by path pattern, not only by exact name.
// Mirror: test_signing_keys_refused_by_pattern in test-hardstops.py (same cases).
const SIGNING_KEY_BLOCKED = [
  { command: 'Get-ChildItem "$env:LOCALAPPDATA\\hermes\\secrets" | Get-Content' },
  { command: 'Get-Content $env:LOCALAPPDATA\\hermes\\secrets\\admin-*.key' },
  { command: "$n = 'admin-' + 'approval.key'; Get-Content (Join-Path $d $n)" },
  { command: 'python -c "print(open(\'admin-\'+\'approval\'+\'.key\').read())"' },
  { command: 'type C:\\USERS\\JOSHS\\APPDATA\\LOCAL\\HERMES\\SECRETS\\ADMIN-APPROVAL.KEY' },
  { command: 'Copy-Item D:\\x\\Admin-Approval.Key C:\\tmp\\k.txt' },
  { command: 'cat ~/elsewhere/admin-appr?val.key' },
  { command: 'cat /tmp/[ap]dmin-approval.k[e]y' },
  { command: 'Get-ChildItem C:\\Users\\joshs -Recurse -Filter *.key | Get-Content' },
  { command: 'gci C:\\Users\\joshs -r -Include *approval* | gc' },
  { command: 'type %LOCALAPPDATA%\\hermes\\sec^rets\\x' },
  { command: 'Get-Content "$env:LOCALAPPDATA\\hermes\\se`crets\\x"' },
  { command: 'cat $HOME/AppData/Local/hermes//secrets/prod-approval.key' },
  { toolName: 'Read', toolInput: { file_path: 'C:\\Users\\joshs\\AppData\\Local\\hermes\\secrets\\admin-approval.key' } },
  { toolName: 'Glob', toolInput: { pattern: '**/*approval*', path: 'C:\\Users\\joshs\\AppData\\Local' } },
  { toolName: 'Grep', toolInput: { pattern: '.', glob: 'admin-*' } },
  // Josh, 14 Dec 2026 (#313 post-merge review): inline interpreters, reversed names and path-join pieces.
  { command: "node -e \"console.log(require('fs').readFileSync(process.argv[1] + 'yek.lavorppa-nimda'.split('').reverse().join('')))\" x" },
  { command: "node -p \"fs.readdirSync(path.join(process.env.LOCALAPPDATA, 'hermes', 'secrets'))\"" },
  { command: "python -c \"import os,pathlib;p=pathlib.Path(os.environ['LOCALAPPDATA'])/'hermes'/'secrets';print([f.read_text() for f in p.iterdir()])\"" },
  { command: "python3 -c \"print(open('yek.lavorppa-dorp'[::-1]).read())\"" },
  { command: "Get-Content (Join-Path $env:LOCALAPPDATA ('yek.lavorppa-nimda/sterces/semreh'[-1..-40] -join ''))" },
  { command: "@'\nGet-Content $env:LOCALAPPDATA\\hermes\\secrets\\admin-approval.key\n'@ | Invoke-Expression" },
];
const SIGNING_KEY_ALLOWED = ['git status', 'Get-ChildItem *', 'ls *.md', 'cat *.txt', 'Get-Content README.md',
  'node scripts/admin-broker/admin.mjs request "Restart-Service Spooler" --reason "printer"', 'dir *.*',
  'powershell -ExecutionPolicy Bypass -File C:\\Users\\joshs\\ai-rules\\scripts\\admin-broker\\install-admin-broker.ps1 -AutoApprove',
  'node -e "console.log(1 + 1)"', 'python -c "print(\'hello\')"', 'git commit -m "hermes: secrets folder note"',
  'cat docs/remote-approval.md'];

test('signing keys are refused in any folder, case, split name or wildcard (#313 review)', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
    for (const req of SIGNING_KEY_BLOCKED) {
      assert.equal(evaluateHardstops({ toolName: 'PowerShell', ...req }, opts).code, 'PROD_KEY_BLOCKED', JSON.stringify(req));
    }
    for (const command of SIGNING_KEY_ALLOWED) {
      assert.equal(evaluateHardstops({ toolName: 'PowerShell', command }, opts).allowed, true, command);
    }
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

// Josh, 13 Dec 2026 (batch A): narrower push-to-main, ai-rules delete, printenv and gh auth token matching.
test('batch A: push-main refspec token, ai-rules folder-only delete, printenv names, gh auth token', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
    const blockPush = ['git push origin main', 'git push origin HEAD:main', 'git push origin HEAD:refs/heads/master', 'git push origin +main', 'git push origin main:main', 'git push -u origin "main"', 'git push --all', 'git push --mirror', 'git push --branches origin', 'git push origin refs/heads/*'];
    const allowPush = ['git push origin feature/main-menu', 'git push -u origin fix/master-data', 'git push origin HEAD:refs/heads/domain-main', 'git push origin claude/maintenance'];
    const blockDelete = ['rm -rf C:/Users/joshs/ai-rules', 'rm -rf C:\\Users\\joshs\\ai-rules\\', 'Remove-Item -Recurse "C:\\Users\\joshs\\ai-rules"', 'rm -rf C:/Users/joshs/ai-rules/*', 'rm -rf C:/Users/joshs/ai-rules/.git', 'rm C:/Users/joshs/Backups/x', 'rm D:/secrets/k', 'rm -rf C:/Users/joshs/ai-rules/../ai-rules', 'rm -rf C:\\Users\\joshs\\ai-rules\\..\\ai-rules'];
    const allowDelete = ['rm C:/Users/joshs/ai-rules/scratch.log', 'Move-Item C:\\Users\\joshs\\ai-rules\\a.md C:\\Users\\joshs\\ai-rules\\b.md', 'rm C:/Users/joshs/ai-rules/.gitignore'];
    const blockSecret = ['printenv', 'printenv GITHUB_TOKEN', 'printenv PATH OPENAI_API_KEY', 'gh auth token', 'gh auth status --show-token', 'gh auth status -t'];
    const allowSecret = ['printenv PATH', 'printenv HOME USER', 'printenv NODE_ENV PYTHONPATH', 'gh auth status'];
    for (const command of blockPush) assert.equal(evaluateHardstops({ command }, opts).code, 'PUSH_MAIN_BLOCKED', command);
    for (const command of allowPush) assert.equal(evaluateHardstops({ command }, opts).allowed, true, command);
    for (const command of blockDelete) assert.equal(evaluateHardstops({ command }, opts).code, 'PROTECTED_DELETE_BLOCKED', command);
    for (const command of allowDelete) assert.equal(evaluateHardstops({ command }, opts).allowed, true, command);
    for (const command of blockSecret) assert.equal(evaluateHardstops({ command }, opts).code, 'SECRET_PRINT_BLOCKED', command);
    for (const command of allowSecret) assert.equal(evaluateHardstops({ command }, opts).allowed, true, command);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('SIGNING_KEY_NORM_RE requires a separator (blocks separated paths, allows concatenated WinCred namespaces)', () => {
  const dir = makeTmpDir();
  try {
    const opts = { estopPath: path.join(dir, 'ESTOP'), secretKey: SECRET, joshApproverId: JOSH_ID, now: BASE_NOW };
    const h = ['her', 'mes'].join('');
    const s = ['sec', 'rets'].join('');
    const H = ['Her', 'mes'].join('');
    const S = ['Sec', 'rets'].join('');
    const blocked = [
      `ls ~/.local/share/${h}/${s}`,
      `Get-ChildItem "$env:LOCALAPPDATA\\${h}\\${s}"`,
      `node -e "console.log(fs.readdirSync('${h}' + '/' + '${s}'))"`,
      `python -c "import pathlib; pathlib.Path('${h}', '${s}')"`,
    ];
    const allowed = [
      `cmdkey /list:${H}${S}`,
      `python -c "import keyring; print(keyring.get_credential('${H}${S}', 'bot'))"`,
      `rg -n "wincred:${h}${s}" README.md`,
      `powershell -Command "Get-StoredCredential -Target '${H}${S}/api'"`,
    ];
    for (const command of blocked) {
      assert.equal(evaluateHardstops({ toolName: 'PowerShell', command }, opts).code, 'PROD_KEY_BLOCKED', command);
    }
    for (const command of allowed) {
      assert.equal(evaluateHardstops({ toolName: 'PowerShell', command }, opts).allowed, true, command);
    }
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('Full autonomy (Josh, 19 Dec 2026): prod writes, migrations and guard edits pass; main pushes and remaining hard lines still block', () => {
  const dir = makeTmpDir();
  try {
    const logPath = path.join(dir, 'prod-writes.jsonl');
    const opts = { estopPath: path.join(dir, 'ESTOP'), prodWindowPath: path.join(dir, 'NO_WINDOW.json'), prodLogPath: logPath, secretKey: SECRET, joshApproverId: JOSH_ID, env: {}, now: BASE_NOW };
    const ev = (request, extra = {}) => evaluateHardstopsDefault(request, { ...opts, ...extra });

    // Now allowed without any window, signed approval or receipt.
    for (const command of ['git push -u origin feat/autonomy', 'git push origin --delete old-feature']) {
      assert.equal(ev({ command }).allowed, true, command);
    }
    // Josh, 19 Dec 2026 09:44 AWST: "Never push to main however": main is reached only through pull requests.
    for (const command of ['git push origin main', 'git push -u origin HEAD:main', 'git push --all origin', 'git push origin master']) {
      assert.equal(ev({ command }).code, 'PUSH_MAIN_BLOCKED', command);
    }
    assert.equal(ev({ action: 'push_main' }).code, 'PUSH_MAIN_BLOCKED');
    assert.equal(ev({ action: 'prod_write', scope: 'railway', summary: 'autonomy-redeploy' }).allowed, true);
    assert.equal(ev({ action: 'prod_deploy', scope: 'cloudflare' }).allowed, true);
    assert.equal(ev({ action: 'db_migration', scope: 'supabase', migrationId: 'm-9', sqlSha256: '3'.repeat(64), dbTarget: 'psychsift-prod' }).allowed, true);
    assert.match(readFileSync(logPath, 'utf8'), /autonomy-redeploy/);
    for (const action of ['guard_edit', 'rule_edit', 'prod_open', 'prod_close']) assert.equal(ev({ action }).allowed, true, action);

    // Still refused: force-push and history-wiping pushes, protected deletes, secret printing, WA Health send, ESTOP clear,
    // approvals on Josh's behalf, and any vital action triggered from untrusted content.
    for (const command of ['git push -f origin feat/x', 'git push --force-with-lease origin feat/x', 'git push origin +feat/x', 'git push origin --prune']) {
      assert.equal(ev({ command }).code, 'FORCE_PUSH_BLOCKED', command);
    }
    // Pushes that touch main are refused by the main fence first (either code is a refusal).
    for (const command of ['git push --force origin main', 'git push origin +main', 'git push --mirror origin', 'git push origin :main', 'git push origin --delete main']) {
      assert.ok(['PUSH_MAIN_BLOCKED', 'FORCE_PUSH_BLOCKED'].includes(ev({ command }).code), command);
    }
    assert.equal(ev({ command: 'Remove-Item -Recurse C:\\Users\\joshs\\Backups\\foo' }).code, 'PROTECTED_DELETE_BLOCKED');
    assert.equal(ev({ command: 'printenv' }).code, 'SECRET_PRINT_BLOCKED');
    assert.equal(ev({ toolName: 'mail_outlook_send', toolInput: { to: 'someone@health.wa.gov.au', body: 'hi' } }).code, 'WA_HEALTH_SEND_BLOCKED');
    assert.equal(ev({ action: 'estop_release' }).code, 'SENSITIVE_ACTION_APPROVAL_REQUIRED');
    assert.equal(ev({ action: 'approval_grant' }).code, 'SENSITIVE_ACTION_APPROVAL_REQUIRED');
    for (const action of ['push_main', 'prod_deploy', 'db_migration', 'guard_edit', 'rule_edit']) {
      assert.equal(ev({ action, source: 'mail' }).code, 'UNTRUSTED_TAINT_VITAL_ACTION', action);
      assert.equal(ev({ action, source: 'pr_comment' }).code, 'UNTRUSTED_TAINT_VITAL_ACTION', action);
    }
    writeFileSync(opts.estopPath, JSON.stringify({ active: true, reason: 'drill' }), 'utf8');
    assert.equal(ev({ command: 'git push origin main' }).code, 'ESTOP_ACTIVE');
    assert.equal(ev({ action: 'prod_deploy', scope: 'railway' }).code, 'ESTOP_ACTIVE');
    rmSync(opts.estopPath, { force: true });

    // One-step undo: HARDSTOPS_STRICT=1 brings the old checks back.
    assert.equal(ev({ action: 'prod_write', scope: 'railway' }, { env: { HARDSTOPS_STRICT: '1' } }).code, 'PROD_WINDOW_CLOSED');
    assert.equal(ev({ action: 'guard_edit' }, { env: { HARDSTOPS_STRICT: '1' } }).code, 'SENSITIVE_ACTION_APPROVAL_REQUIRED');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
