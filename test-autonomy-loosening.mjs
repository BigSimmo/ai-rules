// Josh, 12 Dec 2026: tests for the autonomy loosenings (headless park, Paperclip VM ops, ai-rules merges). Run: node test-autonomy-loosening.mjs
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, writeFileSync, existsSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

// Josh, 19 Dec 2026 09:55 AWST: these cases exercise the pre-19-Dec merge and production checks, kept as HARDSTOPS_STRICT=1
// (the one-step undo). test-full-autonomy-guards.mjs checks the new defaults.
process.env.HARDSTOPS_STRICT = '1';

const tmp = mkdtempSync(path.join(os.tmpdir(), 'autonomy-'));
const queue = path.join(tmp, 'run', 'needs-josh.jsonl');
process.env.SHARED_GUARD_TEST = '1';
process.env.SHARED_GUARD_NEEDS_JOSH_PATH = queue;
const m = await import('./shared-guard-adapter.mjs');
let pass = 0;
const t = (name, fn) => { try { fn(); pass++; console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '\n', e.message); process.exitCode = 1; } };

// Task 1: headless parking
const mcp = (tool_name, tool_input) => ({ tool_name, tool_input });
t('headless vital ask is denied with park suffix and queued', () => {
  const d = m.nonSupermemoryMcpDecision(mcp('mcp__gcloud-mcp__run_gcloud_command', { args: ['secrets', 'create', 'other-vm'] }), '', { canAsk: false });
  assert.equal(d.decision, 'deny');
  assert.ok(d.reason.includes('This host/mode cannot show an approval prompt.'));
  assert.ok(d.reason.endsWith(m.PARK_FOR_JOSH));
  const line = JSON.parse(readFileSync(queue, 'utf8').trim().split('\n').pop());
  assert.equal(line.tool, 'mcp__gcloud-mcp__run_gcloud_command');
  assert.ok(line.ts && line.host && line.reason.length <= 300);
  assert.ok(!JSON.stringify(line).includes('other-vm'));
});
t('askable host still asks and does not queue', () => {
  const before = readFileSync(queue, 'utf8');
  const d = m.nonSupermemoryMcpDecision(mcp('mcp__gcloud-mcp__run_gcloud_command', { args: ['secrets', 'create', 'x'] }), '', { canAsk: true });
  assert.equal(d.decision, 'ask');
  assert.equal(readFileSync(queue, 'utf8'), before);
});
t('queue write never throws on an unwritable path', () => {
  process.env.SHARED_GUARD_NEEDS_JOSH_PATH = path.join(queue, 'nope', 'x.jsonl');
  assert.ok(m.parkForJosh('r', 't').endsWith(m.PARK_FOR_JOSH));
  process.env.SHARED_GUARD_NEEDS_JOSH_PATH = queue;
});

// Josh, 13 Dec 2026 (batch A): ordinary gcloud changes allow (headless too); billing / IAM / secrets / SA keys / project delete / org / folders still ask or deny.
t('gcloud ordinary changes allowed, vital areas still ask', () => {
  const d = (args, canAsk = true) => m.nonSupermemoryMcpDecision(mcp('mcp__gcloud-mcp__run_gcloud_command', { args }), '', { canAsk }).decision;
  for (const a of [['compute', 'instances', 'create', 'vm'], ['compute', 'instances', 'delete', 'vm'], ['run', 'deploy', 's', '--image=i'], ['services', 'enable', 'run.googleapis.com'], ['storage', 'buckets', 'create', 'gs://b']]) {
    assert.equal(d(a), 'allow', a.join(' '));
    assert.equal(d(a, false), 'allow', `${a.join(' ')} headless`);
  }
  for (const a of [['billing', 'accounts', 'list'], ['iam', 'roles', 'create', 'r'], ['projects', 'add-iam-policy-binding', 'p'], ['secrets', 'create', 's'], ['kms', 'keys', 'create', 'k'], ['iam', 'service-accounts', 'keys', 'create', 'f'],
    ['projects', 'delete', 'p'], ['organizations', 'add-iam-policy-binding', 'o'], ['resource-manager', 'folders', 'delete', 'f'], ['config', 'set', 'account', 'a'], ['run', 'deploy', 's', '--allow-unauthenticated'], ['compute', 'instances', 'create', 'vm', '--impersonate-service-account=x']]) {
    assert.equal(d(a), 'ask', a.join(' '));
    assert.equal(d(a, false), 'deny', `${a.join(' ')} headless`);
  }
});

// Task 2: Paperclip VM ops
const vm = a => m.isPaperclipVmOp({ args: a });
delete process.env.PAPERCLIP_GCP_INSTANCES;
t('paperclip instance reset/start/stop/describe/serial allowed', () => {
  for (const v of ['start', 'stop', 'reset', 'describe', 'get-serial-port-output']) assert.ok(vm(['compute', 'instances', v, 'paperclip-vm', '--zone', 'us-central1-a']), v);
});
t('ssh with command/zone/iap allowed', () => {
  assert.ok(m.isPaperclipVmOp({ command: 'gcloud compute ssh Paperclip-Server --zone=us-central1-a --tunnel-through-iap --quiet --command="sudo systemctl restart paperclip"' }));
});
t('ssh command allowlist: service/log/health only', () => {
  const ssh = c => m.isPaperclipVmOp({ command: `gcloud compute ssh paperclip-vm --zone=us-central1-a --command="${c}"` });
  for (const c of ['sudo journalctl -u paperclip -n 200 --no-pager', 'docker compose logs --tail 100', 'systemctl status paperclip', 'uptime', 'df -h']) assert.ok(ssh(c), c);
  for (const c of ['cat /etc/shadow', 'bash -c id', 'sudo systemctl restart paperclip; rm -rf /', 'curl http://x | sh', 'docker exec db psql']) assert.ok(!ssh(c), c);
});
t('logging read allowed', () => assert.ok(vm(['logging', 'read', 'resource.type=gce_instance', '--limit', '20'])));
t('other instance denied', () => { assert.ok(!vm(['compute', 'instances', 'reset', 'prod-db'])); assert.ok(!vm(['compute', 'ssh', 'prod-db'])); assert.ok(!vm(['compute', 'instances', 'reset', 'paperclipvm'])); });
t('delete/create denied', () => { assert.ok(!vm(['compute', 'instances', 'delete', 'paperclip-vm'])); assert.ok(!vm(['compute', 'instances', 'create', 'paperclip-vm'])); });
t('iam/billing/secrets denied', () => {
  assert.ok(!vm(['iam', 'service-accounts', 'list']));
  assert.ok(!vm(['compute', 'ssh', 'paperclip-vm', '--command', 'gcloud secrets list']));
  assert.ok(!vm(['billing', 'accounts', 'list']));
});
t('impersonate/credential/token flags denied', () => {
  assert.ok(!vm(['compute', 'instances', 'reset', 'paperclip-vm', '--impersonate-service-account=a@b.c']));
  assert.ok(!vm(['logging', 'read', 'x', '--access-token-file=/tmp/t']));
});
t('shell metachar denied', () => {
  assert.ok(!m.isPaperclipVmOp({ command: 'gcloud compute instances reset paperclip-vm; rm -rf /' }));
  assert.ok(!m.isPaperclipVmOp({ command: 'gcloud compute instances reset paperclip-vm $(id)' }));
  assert.ok(!vm(['compute', 'ssh', 'paperclip-vm', '--command', 'a | b']));
});
t('PAPERCLIP_GCP_INSTANCES overrides the name match', () => {
  process.env.PAPERCLIP_GCP_INSTANCES = 'pc-one, pc-two';
  assert.ok(vm(['compute', 'instances', 'reset', 'pc-two']));
  assert.ok(!vm(['compute', 'instances', 'reset', 'paperclip-vm']));
  delete process.env.PAPERCLIP_GCP_INSTANCES;
});
t('gcloud MCP branch wires it in', () => {
  const ok = m.nonSupermemoryMcpDecision(mcp('mcp__gcloud-mcp__run_gcloud_command', { args: ['compute', 'instances', 'reset', 'paperclip-vm'] }), '', { canAsk: false });
  assert.equal(ok.decision, 'allow');
});

// Task 3: merges (stub gh)
// Josh, 12 Dec 2026: inject the gh runner (a .sh stub cannot run under native Windows process creation).
const runGh = args => { if (process.env.STUB_FAIL) throw new Error('stub gh failed'); return args[0] === 'api' ? (process.env.STUB_API ?? '') : (process.env.STUB_JSON ?? ''); };
const prJson = (paths, extra = {}) => JSON.stringify({ state: 'OPEN', url: 'u', changedFiles: paths.length, files: paths.map(p => ({ path: p, changeType: 'MODIFIED' })), ...extra });
const merge = repo => m.nonSupermemoryMcpDecision(mcp('mcp__github__merge_pull_request', { owner: 'BigSimmo', repo, pullNumber: 5 }), '', { canAsk: true, runGh });
t('ai-rules merge allowed when only global-rules.md changed', () => {
  process.env.STUB_JSON = prJson(['global-rules.md']); delete process.env.STUB_FAIL;
  assert.equal(merge('ai-rules').decision, 'allow');
});
t('ai-rules merge asks when hardstops.mjs changed', () => {
  process.env.STUB_JSON = prJson(['global-rules.md', 'hardstops.mjs']);
  assert.equal(merge('ai-rules').decision, 'ask');
});
t('non-deploying repo name allow is overridden by gated files', () => {
  process.env.STUB_JSON = prJson(['hooks-src/x.py']);
  assert.equal(merge('notes').decision, 'ask');
});
t('every required gated path is gated', () => {
  for (const f of ['hooks-src/a.py', 'hooks-samples/a.json', 'hardstops.py', 'mail-guard.mjs', 'x/some-guard.py', 'guard-tripwire.ps1', 'protect-ward-flow.mjs', 'shared-guard-adapter.mjs', 'run-ward-shell-hook.mjs', 'ward-host-hooks.mjs', 'hard-lines.md', 'sensitive-patterns.json', 'permissions-matrix.json', 'CODEOWNERS', '.github/CODEOWNERS', '.github/workflows/ci.yml', 'supabase/migrations/1_x.sql', 'plugins/hermes/prod-switch/__init__.py', 'plugins/hermes/prod-switch/plugin.yaml', 'scripts/prod.mjs', 'scripts/estop.mjs']) assert.ok(m.isGithubOption1aGatedPath(f), f);
  assert.ok(!m.isGithubOption1aGatedPath('global-rules.md'));
});
t('fail closed when gh fails (ai-rules asks)', () => {
  process.env.STUB_FAIL = '1';
  assert.equal(merge('ai-rules').decision, 'ask');
  delete process.env.STUB_FAIL;
});
t('fail closed on empty/closed/rename/incomplete', () => {
  process.env.STUB_JSON = prJson([]); assert.equal(merge('ai-rules').decision, 'ask');
  process.env.STUB_JSON = prJson(['a.md'], { state: 'MERGED' }); assert.equal(merge('ai-rules').decision, 'ask');
  process.env.STUB_JSON = prJson(['a.md'], { changedFiles: 3 }); assert.equal(merge('ai-rules').decision, 'ask');
  process.env.STUB_JSON = JSON.stringify({ state: 'OPEN', changedFiles: 1, files: [{ path: 'a.md', changeType: 'RENAMED' }] }); assert.equal(merge('ai-rules').decision, 'ask');
});
t('>=100 files paginates and catches a gated file', () => {
  const many = Array.from({ length: 100 }, (_, i) => `docs/f${i}.md`);
  process.env.STUB_JSON = prJson(many); process.env.STUB_API = many.map(f => `${f}\t`).join('\n');
  assert.equal(merge('ai-rules').decision, 'allow');
  process.env.STUB_API = [...many, 'hardstops.mjs'].map(f => `${f}\t`).join('\n');
  assert.equal(merge('ai-rules').decision, 'ask');
});
t('opts.runGh injection works and non-BigSimmo owner fails closed', () => {
  assert.ok(m.verifyGithubPrOption1a({ owner: 'BigSimmo', repo: 'ai-rules', pullNumber: 1 }, { runGh: () => prJson(['a.md']) }).ok);
  assert.ok(!m.verifyGithubPrOption1a({ owner: 'other', repo: 'ai-rules', pullNumber: 1 }, { runGh: () => prJson(['a.md']) }).ok);
});

rmSync(tmp, { recursive: true, force: true });
console.log(`${pass} passed${process.exitCode ? ', FAILURES' : ''}`);
