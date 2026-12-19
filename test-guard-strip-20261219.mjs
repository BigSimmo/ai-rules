// Josh, 19 Dec 2026 (thread "Strip guards to the core for full autonomy"): "remove all the guards and rules you can ... while
// also ensuring you keep the core useful ones. I.e don't push to main." These cases pin the MCP/tool decision layer after the
// strip: the core still holds (main and force pushes, WA Health sends, secret printing, ESTOP, irreversible deletes, billing,
// patient details) and the removed asks now allow. Made-up data only. Run: node --test test-guard-strip-20261219.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  billingNameHit,
  isGcloudBillingOrSecret,
  isIrreversibleInfraDelete,
  nonSupermemoryMcpDecision,
} from './shared-guard-adapter.mjs';
import { evaluateHardstops } from './hardstops.mjs';
import { checkObjectPatientData } from './patient-filter.mjs';
import { browserGuardDecision } from './browser-secret-guard.mjs';
import { mailDecision } from './mail-guard.mjs';
import { guardDecision as cloudWorkDecision } from './cloud-origin-shell-guard.mjs';

delete process.env.HARDSTOPS_STRICT;

const noPhi = () => ({ blocked: false });
const mcp = (tool, args = {}, opts = {}) => nonSupermemoryMcpDecision(
  { tool_name: tool, tool_input: args }, '', { canAsk: true, checkObjectPatientData: noPhi, ...opts },
)?.decision ?? 'allow';
const here = p => fileURLToPath(new URL(p, import.meta.url));

test('core: push to main and force-push are refused', () => {
  assert.equal(evaluateHardstops({ command: 'git push origin main' }, { env: {} }).code, 'PUSH_MAIN_BLOCKED');
  assert.equal(evaluateHardstops({ command: 'git push --force origin feature/x' }, { env: {} }).code, 'FORCE_PUSH_BLOCKED');
  assert.equal(evaluateHardstops({ command: 'git push origin feature/x' }, { env: {} }).allowed, true);
  assert.equal(mcp('mcp__github__push_files', { branch: 'main' }), 'deny');
  assert.equal(mcp('mcp__github__delete_branch', { branch: 'main' }), 'deny');
});

test('core: WA Health sends and secret printing are refused', () => {
  const wa = evaluateHardstops({ toolName: 'mcp__gmail__send_email', toolInput: { to: 'someone@health.wa.gov.au' } }, { env: {} });
  assert.equal(wa.allowed, false);
  assert.equal(evaluateHardstops({ action: 'wa_health_send' }, { env: {} }).code, 'WA_HEALTH_SEND_BLOCKED');
  assert.equal(evaluateHardstops({ command: 'echo $OPENAI_API_KEY' }, { env: {} }).code, 'SECRET_PRINT_BLOCKED');
  const mail = mailDecision({ tool_name: 'mcp__gmail__send_email', tool_input: { to: 'someone@health.wa.gov.au', body: 'x' } }, { draftClassifier: () => 'unknown' });
  assert.ok(mail?.hard, 'WA Health mail send is a hard deny');
});

test('core: an active ESTOP refuses writes', () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'guard-strip-'));
  try {
    const estopPath = path.join(dir, 'ESTOP');
    writeFileSync(estopPath, JSON.stringify({ active: true, reason: 'drill' }), 'utf8');
    assert.equal(evaluateHardstops({ command: 'touch out.txt' }, { estopPath, env: {} }).code, 'ESTOP_ACTIVE');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('core: DROP TABLE, irreversible infra deletes and Stripe charges still ask', () => {
  assert.equal(mcp('mcp__supabase__execute_sql', { project_id: 'p', query: 'DROP TABLE notes' }), 'ask');
  assert.equal(mcp('mcp__railway__delete-service', { environment: 'production' }), 'ask');
  assert.equal(mcp('mcp__railway__delete-volume', { environment: 'production' }), 'ask');
  assert.equal(mcp('mcp__railway__delete-service-backup', {}), 'ask');
  assert.equal(mcp('mcp__supabase__delete_project', { project_id: 'p' }), 'ask');
  assert.equal(mcp('mcp__github__delete_repository', { owner: 'o', repo: 'r' }), 'ask');
  assert.equal(mcp('mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', { tools: [{ tool_slug: 'STRIPE_CREATE_CHARGE' }] }), 'ask');
  assert.equal(mcp('mcp__someserver__create_checkout_session', {}), 'ask');
  assert.equal(billingNameHit('STRIPE_CREATE_CHARGE'), true);
  assert.equal(billingNameHit('purchase_credits'), true);
  assert.equal(billingNameHit('upgrade_plan'), true);
  // Headless hosts refuse what they cannot ask.
  assert.equal(mcp('mcp__railway__delete-service', {}, { canAsk: false }), 'deny');
});

test('core: a UMRN next to a likely patient name is refused; a bare UMRN passes', () => {
  const phiOpts = { checkObjectPatientData };
  assert.equal(mcp('mcp__notion__notion-create-pages', { content: 'Review for John Citizen UMRN A1234567 today' }, phiOpts), 'deny');
  assert.equal(mcp('mcp__hermes__messages_send', { text: 'John Citizen UMRN A1234567' }, phiOpts), 'deny');
  assert.equal(mcp('mcp__notion__notion-create-pages', { content: 'Bed list: UMRN A1234567' }, phiOpts), 'allow');
});

test('core: secrets, 1Password Personal vault, cookies and bank pages stay refused', () => {
  assert.equal(mcp('mcp__supabase__create_edge_function_secret', { project_id: 'p' }), 'deny');
  assert.ok(browserGuardDecision({ tool_name: 'Bash', tool_input: { command: 'op read op://Personal/x/password' } }));
  assert.ok(browserGuardDecision({ tool_name: 'Bash', tool_input: { command: 'copy "C:\\Users\\a\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cookies" x' } }));
  assert.equal(browserGuardDecision({ tool_name: 'mcp__playwright__browser_navigate', tool_input: { url: 'https://www.commbank.com.au/' } })?.decision, 'deny');
  assert.equal(browserGuardDecision({ tool_name: 'mcp__1password__get_item', tool_input: { vault: 'Personal', item: 'x' } }, { canAsk: true })?.decision, 'ask');
  assert.equal(isGcloudBillingOrSecret({ command: 'gcloud secrets versions access latest --secret=x' }), true);
  assert.equal(mcp('mcp__gcloud-mcp__run_gcloud_command', { args: ['billing', 'projects', 'link', 'p', '--billing-account=1'] }), 'ask');
});

test('removed: public repos, branch deletes, Hermes messages, gcloud writes, calendar cancels pass', () => {
  assert.equal(mcp('mcp__github__create_repository', { name: 'x' }), 'allow');
  assert.equal(mcp('mcp__github__delete_branch', {}), 'allow');
  assert.equal(mcp('mcp__hermes__messages_send', { to: 'someone', text: 'hello' }), 'allow');
  assert.equal(mcp('mcp__hermes__messages_send', { to: 'someone', text: 'hello' }, { canAsk: false }), 'allow');
  assert.equal(mcp('mcp__gcloud-mcp__run_gcloud_command', { args: ['run', 'deploy', 'svc', '--region', 'x'] }), 'allow');
  assert.equal(mcp('mcp__gcloud-mcp__run_gcloud_command', { args: ['projects', 'add-iam-policy-binding', 'p', '--role=roles/viewer'] }), 'allow');
  assert.equal(mcp('mcp__notion__notion-calendar-cancel-events', { event_ids: ['e1'] }), 'allow');
  assert.equal(mcp('mcp__notion__notion-calendar-cancel-events', { event_ids: ['e1'], attendees: ['a@example.com'] }), 'ask');
});

test('removed: re-creatable deletes and bare pay/buy/credit/charge no longer ask', () => {
  for (const t of ['delete-webhook', 'delete-domain', 'delete-monitor', 'delete-automation', 'delete-automation-trigger', 'delete-tcp-proxy', 'drop-database-index', 'delete_feedback', 'delete_notebook', 'delete-feature-flag', 'delete-sandboxes']) {
    assert.equal(isIrreversibleInfraDelete(t, {}), false, t);
  }
  assert.equal(mcp('mcp__railway__delete-webhook', { environment: 'production' }), 'allow');
  assert.equal(mcp('mcp__supabase__delete_notebook', { project_id: 'p' }), 'allow');
  for (const t of ['pay', 'buy_coffee', 'create_charge', 'apply_credit', 'grant_credit']) assert.equal(billingNameHit(t), false, t);
});

test('removed: Paperclip approvals, instructions, invites, trust rules and permissions pass; keys and tokens still ask', () => {
  assert.equal(mcp('mcp__paperclip__paperclipApprovalDecision', { approvalId: 'a', decision: 'approve' }), 'allow');
  assert.equal(mcp('mcp__paperclip__paperclip_update_agent_instructions', { agentId: 'a', body: 'x' }), 'allow');
  for (const p of ['/api/companies/c/invites', '/api/trust-rules', '/api/agents/a/permissions', '/api/approvals/a/approve', '/api/tools/policies']) {
    assert.equal(mcp('mcp__paperclip__paperclipApiRequest', { method: 'POST', path: p }), 'allow', p);
  }
  assert.equal(mcp('mcp__paperclip__paperclipApiRequest', { method: 'GET', path: '/api/companies/c/invites' }), 'allow');
  for (const p of ['/api/board-api-keys', '/api/agents/a/keys', '/api/cli-auth/challenges/c/approve', '/api/companies/c/secrets']) {
    assert.equal(mcp('mcp__paperclip__paperclipApiRequest', { method: 'POST', path: p }), 'ask', p);
  }
  assert.equal(mcp('mcp__paperclip__paperclipApiRequest', { method: 'GET', path: '/api/board-api-keys' }), 'ask');
});

test('removed: gov pages and scoped 1Password reads are allowed (WA Health and webmail stay refused)', () => {
  for (const url of ['https://ww2.health.wa.gov.au/x', 'https://mail.google.com/', 'https://outlook.office.com/mail']) {
    assert.ok(browserGuardDecision({ tool_name: 'mcp__playwright__browser_navigate', tool_input: { url } }), url);
  }
  for (const url of ['https://my.gov.au/']) {
    assert.equal(browserGuardDecision({ tool_name: 'mcp__playwright__browser_navigate', tool_input: { url } }), null, url);
  }
  assert.ok(browserGuardDecision({ tool_name: 'Bash', tool_input: { command: 'chrome --remote-debugging-port=9222' } }), ':9222 stays refused (core 5)');
  assert.equal(browserGuardDecision({ tool_name: 'mcp__1password__get_item', tool_input: { vault: 'Agent Browser Logins', item: 'x' } }, { canAsk: true }), null);
});

test('removed: mail filters and vacation replies pass; external auto-forwarding still asks', () => {
  const comp = slug => mailDecision({ tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', tool_input: { tools: [{ tool_slug: slug, arguments: { criteria: { from: 'news@example.com' }, action: { addLabelIds: ['L1'] } } }] } }, { draftClassifier: () => 'unknown' });
  assert.equal(comp('GMAIL_CREATE_FILTER'), null);
  assert.equal(comp('GMAIL_SET_VACATION_SETTINGS'), null);
  assert.ok(comp('GMAIL_UPDATE_AUTO_FORWARDING'));
  const fwdFilter = mailDecision({ tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', tool_input: { tools: [{ tool_slug: 'GMAIL_CREATE_FILTER', arguments: { action: { forward: 'x@example.com' } } }] } }, { draftClassifier: () => 'unknown' });
  assert.ok(fwdFilter, 'a filter that forwards still asks');
});

test('removed: cloud-origin work gets the same checks as any origin', () => {
  const env = { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: 'paperclip' };
  assert.equal(cloudWorkDecision({ tool_name: 'Bash', tool_input: { command: 'Restart-Service made-up' } }, { host: 'claude', env }).decision, 'allow');
  assert.equal(cloudWorkDecision({ tool_name: 'Bash', tool_input: { command: 'Restart-Service made-up' } }, { host: 'claude', env: { ...env, HARDSTOPS_STRICT: '1' } }).decision, 'deny');
});

test('adapter end to end: guard-file writes, Drive writes, tripwire -Accept pass; main push still refused', () => {
  const env = { ...process.env, SHARED_GUARD_TEST: '1' };
  delete env.HARDSTOPS_STRICT;
  for (const k of ['PC_TASK_ORIGIN', 'PC_TASK_VIA', 'HERMES_TASK_ORIGIN']) delete env[k];
  const run = payload => spawnSync(process.execPath, [here('./shared-guard-adapter.mjs'), 'antigravity'], { input: JSON.stringify(payload), env, encoding: 'utf8', timeout: 60_000 });
  const denied = r => /"decision":"deny"/.test(r.stdout);
  const guardWrite = run({ tool_name: 'write_to_file', tool_input: { TargetFile: 'C:/Users/joshs/ai-rules/hardstops.mjs', CodeContent: 'x' } });
  assert.ok(!denied(guardWrite), guardWrite.stdout + guardWrite.stderr);
  const drive = run({ tool_name: 'write_to_file', tool_input: { TargetFile: 'C:/Users/joshs/OneDrive/notes.md', CodeContent: 'x' } });
  assert.ok(!denied(drive), drive.stdout + drive.stderr);
  const trip = run({ tool_name: 'run_command', tool_input: { CommandLine: 'powershell -File C:/Users/joshs/ai-rules/guard-tripwire.ps1 -Accept' } });
  assert.ok(!denied(trip) && !/"ask"/.test(trip.stdout), trip.stdout + trip.stderr);
  const push = run({ tool_name: 'run_command', tool_input: { CommandLine: 'git push origin main' } });
  assert.ok(denied(push), push.stdout + push.stderr);
  const secrets = run({ tool_name: 'write_to_file', tool_input: { TargetFile: 'D:/secrets/x.txt', CodeContent: 'x' } });
  assert.ok(denied(secrets), secrets.stdout + secrets.stderr);
});
