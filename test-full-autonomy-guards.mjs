// Josh, 19 Dec 2026 09:55 AWST: "Yes, change the guard code so agents can merge any PR and deploy without asking me. Keep main
// pushes blocked." These cases check the new defaults across the shared guard, the Ward host hook and the PC shell gate, and
// that the remaining hard lines still hold. The older test files run the pre-19-Dec checks with HARDSTOPS_STRICT=1 (the undo).
import assert from 'node:assert/strict';
import test from 'node:test';

import { isIrreversibleInfraDelete, nonSupermemoryMcpDecision, strictHardstops } from './shared-guard-adapter.mjs';
import { assessBoundary } from './ward-host-hooks.mjs';
import { alwaysRefusedReason } from './pc-shell-gate.mjs';

delete process.env.HARDSTOPS_STRICT;

const noPhi = () => ({ blocked: false });
const mcp = (tool, args = {}, opts = {}) => nonSupermemoryMcpDecision(
  { tool_name: tool, tool_input: args }, '', { canAsk: true, checkObjectPatientData: noPhi, ...opts },
)?.decision;
const wardIdentity = () => ({ ward: true, dedicated: true, known: true, historyVerified: true });
const shell = (command) => assessBoundary({ tool_name: 'Bash', cwd: 'D:/Repos/Ward-Flow', tool_input: { command, cmd: command } }, 'codex', { identity: wardIdentity, environment: {} });

test('strict switch is off by default and on with HARDSTOPS_STRICT=1', () => {
  assert.equal(strictHardstops({}), false);
  assert.equal(strictHardstops({ HARDSTOPS_STRICT: '1' }), true);
});

test('MCP: any PR merge, production writes, deploys and migrations pass without a prompt', () => {
  for (const repo of ['ai-rules', 'PsychSift', 'Ward-Flow', 'Database', 'agent-estate']) {
    assert.equal(mcp('mcp__github__merge_pull_request', { owner: 'BigSimmo', repo, pullNumber: 7 }), 'allow', repo);
  }
  assert.equal(mcp('mcp__github__merge_pull_request', { pullNumber: 7 }), 'allow');
  assert.equal(mcp('mcp__supabase__apply_migration', { project_id: 'p', query: 'create index i on t(a)' }), 'allow');
  assert.equal(mcp('mcp__supabase__execute_sql', { project_id: 'p', query: "update t set a = 1 where id = 2" }), 'allow');
  assert.equal(mcp('mcp__supabase__deploy_edge_function', { project_id: 'p' }), 'allow');
  assert.equal(mcp('mcp__railway__redeploy', { environment: 'production' }), 'allow');
  assert.equal(mcp('mcp__railway__set-variables', { environment: 'production', variables: { LOG_LEVEL: 'info' } }), 'allow');
  assert.equal(mcp('mcp__cloudflare__workers_deploy', { name: 'edge-hub' }), 'allow');
});

test('MCP: main writes, irreversible deletes, secrets, billing and public repos still stop', () => {
  assert.equal(mcp('mcp__github__push_files', { branch: 'main' }), 'deny');
  assert.equal(mcp('mcp__github__create_or_update_file', { branch: 'master' }), 'deny');
  assert.equal(mcp('mcp__github__delete_branch', { branch: 'main' }), 'deny');
  assert.equal(mcp('mcp__github__delete_repository', { owner: 'BigSimmo', repo: 'x' }), 'ask');
  // Josh, 19 Dec 2026 (guard strip): a public repository no longer asks (test-guard-strip-20261219.mjs).
  assert.equal(mcp('mcp__github__create_repository', { name: 'x' }), 'allow');
  assert.equal(mcp('mcp__supabase__execute_sql', { project_id: 'p', query: 'DROP TABLE patients' }), 'ask');
  assert.equal(mcp('mcp__supabase__execute_sql', { project_id: 'p', query: 'truncate audit_log' }), 'ask');
  assert.equal(mcp('mcp__supabase__delete_project', { project_id: 'p' }), 'ask');
  assert.equal(mcp('mcp__railway__delete-service', { environment: 'production' }), 'ask');
  assert.equal(mcp('mcp__railway__delete-volume', { environment: 'production' }), 'ask');
  assert.equal(mcp('mcp__supabase__create_edge_function_secret', { project_id: 'p' }), 'deny');
  assert.equal(mcp('mcp__notion__create_checkout_session', {}), 'ask');
  // Headless hosts (no prompt) refuse the vital ones instead of asking.
  assert.equal(mcp('mcp__railway__delete-service', { environment: 'production' }, { canAsk: false }), 'deny');
  assert.equal(isIrreversibleInfraDelete('create_branch', {}), false);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'alter table t drop column c' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'drop index i' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'DROP ROLE app' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'drop policy p on t' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'drop/**/table x' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'drop owned by u' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'delete from notes' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: "delete from notes where id = 1" }), false);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'select dropped_at from t' }), false);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'delete/**/from t' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'delete from t /* where id = 1 */' }), true);
  assert.equal(isIrreversibleInfraDelete('execute_sql', { query: 'delete from t -- where id = 1' }), true);
});

test('MCP: patient details still refused on merges and production writes', () => {
  const phi = () => ({ blocked: true, reasons: ['umrn_near_name'] });
  assert.equal(mcp('mcp__github__merge_pull_request', { pullNumber: 7 }, { checkObjectPatientData: phi }), 'deny');
  assert.equal(mcp('mcp__supabase__execute_sql', { project_id: 'p', query: "update t set a = 1" }, { checkObjectPatientData: phi }), 'deny');
});

test('Shell: gh pr merge passes on protected repos; main pushes and force-pushes stay blocked', () => {
  assert.equal(shell('gh pr merge 12 --squash'), null);
  assert.equal(shell('gh pr merge 12 --auto --squash'), null);
  assert.equal(shell('git push -u origin feature/x'), null);
  assert.ok(shell('git push origin main'));
  assert.ok(shell('bash -c "git push origin HEAD:main"'));
  assert.ok(shell('git push --force origin feature/x'));
});

// Josh, 19 Dec 2026 (guard strip): the bare "clinical" substring is no longer always refused (core items only).
test('PC shell gate: guards, hooks, the gate and clinical-named paths are reachable; secrets, mail store, SSH setup and ESTOP are not', () => {
  for (const c of ['notepad C:\\Users\\x\\ai-rules\\hardstops.mjs', 'Get-Content C:\\Users\\x\\.claude\\settings.json', 'Set-Content C:\\x\\pc-shell-gate\\config.json y', 'python C:\\x\\clinical-ocr\\q.py']) {
    assert.equal(alwaysRefusedReason(c), null, c);
  }
  for (const c of ['New-Item C:\\Users\\x\\AppData\\Local\\hermes\\ESTOP', 'op read op://v/i/f', 'Get-ChildItem C:\\x\\made-up.ost', 'notepad C:\\ProgramData\\ssh\\sshd_config']) {
    assert.ok(alwaysRefusedReason(c), c);
  }
});
