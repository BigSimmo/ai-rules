import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { browserGuardDecision } from './browser-secret-guard.mjs';
import { checkObjectPatientData } from './patient-filter.mjs';
import { guardFileDecision, protectDecision } from './protect-ward-flow.mjs';
import { AGENT_ENV_MARKERS, openProdWindow, signApproval } from './hardstops.mjs';
import { backupsWriteBlockReason, billingNameHit, cliMailCalendarDecision, mcpProductionOperation, nonSupermemoryMcpDecision } from './shared-guard-adapter.mjs';

// JOSA-999 I89: scrub the runner's own agent markers (see test-hardstops.mjs) so prod-window cases do not depend on the caller.
for (const key of AGENT_ENV_MARKERS) delete process.env[key];
// The verifier lets the host's prod-approval.key file override the test key; point it at a path that does not exist.
process.env.HERMES_PROD_KEY_FILE = join(tmpdir(), 'josa-999-no-such-prod-approval.key');

// Josh, 19 Dec 2026 09:55 AWST: these cases exercise the pre-19-Dec merge and production checks, kept as HARDSTOPS_STRICT=1
// (the one-step undo). test-full-autonomy-guards.mjs checks the new defaults.
process.env.HARDSTOPS_STRICT = '1';

const NODE = process.execPath;
const ADAPTER = fileURLToPath(new URL('./shared-guard-adapter.mjs', import.meta.url));
const WARD_HOOK = fileURLToPath(new URL('./run-ward-shell-hook.mjs', import.meta.url));

const tmp = mkdtempSync(join(tmpdir(), 'estate-hardening-'));
const logPath = join(tmp, 'shared-guard.log');
const HOME = process.platform === 'win32' ? join(tmp, 'home') : 'C:/Users/fixture-agent';
if (process.platform === 'win32') mkdirSync(HOME, { recursive: true });

function runAdapter(host, payload, extraEnv = {}) {
  return spawnSync(NODE, [ADAPTER, host], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, HERMES_HEADLESS_NO_ASK: '0', HOME, USERPROFILE: HOME, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logPath, ...extraEnv },
  });
}

function runWardHook(args, payload) {
  return spawnSync(NODE, [WARD_HOOK, ...args], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, HOME, USERPROFILE: HOME },
  });
}

test('HKCU PowerShell registry pipeline with PSCustomObject and hermes service match runs cleanly', () => {
  const cmd = [
    'Get-ChildItem "HKCU:\\Software\\Google\\Chrome\\NativeMessagingHosts"',
    '-ErrorAction SilentlyContinue | ForEach-Object { [PSCustomObject]@{Path=$_.Name; Default=(Get-ItemProperty $_.PSPath).\'(default)\'} };',
    'Get-Service | Where-Object {$_.Name -match \'tailscale|hermes\'} | Format-Table -AutoSize',
  ].join(' ');
  const res = runAdapter('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: cmd } });
  assert.equal(res.status, 0, `stderr=${res.stderr}`);
  assert.equal(res.stdout.trim(), '');
  assert.doesNotMatch(res.stderr, /statements is not defined/i);
});

test('C2 nonSupermemoryMcpDecision enforces policy across all named MCP servers', () => {
  const mcp = (server, tool, args = {}) => ({ tool_name: `mcp__${server}__${tool}`, tool_input: args });

  // Crosswalk
  assert.equal(nonSupermemoryMcpDecision(mcp('crosswalk', 'read'), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  const xwSecrets = nonSupermemoryMcpDecision(mcp('crosswalk', 'secrets'), 'call_mcp_tool', { canAsk: true });
  assert.equal(xwSecrets?.decision, 'deny');
  assert.equal(xwSecrets?.hard, true);
  // Josh, 13 Dec 2026 (batch A): Crosswalk 'remove' (channel membership) no longer asks, interactive or headless.
  assert.equal(nonSupermemoryMcpDecision(mcp('crosswalk', 'remove'), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('crosswalk', 'remove'), 'call_mcp_tool', { canAsk: false })?.decision, 'allow');

  // gcloud-mcp
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['projects', 'list'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['run', 'services', 'describe', 'api'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['auth', 'list'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['config', 'list'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  // Josh, 13 Dec 2026 (batch A): ordinary gcloud changes allow; billing, IAM, secrets, service-account keys, project delete and org/folder changes still ask.
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['services', 'enable', 'run.googleapis.com'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['secrets', 'create', 's'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['secrets', 'create', 's'] }), 'call_mcp_tool', { canAsk: false })?.decision, 'deny');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['billing', 'projects', 'describe', 'p'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');

  // supabase_mcp
  for (const okTool of ['list_tables', 'get_project', 'search_docs', 'query_logs', 'get_advisors']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', okTool, { project_id: 'other' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow', okTool);
  }
  for (const writeTool of ['execute_sql', 'apply_migration', 'deploy_edge_function', 'merge_branch']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', writeTool, { project_id: 'other' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask', writeTool);
    assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', writeTool, { project_id: 'other' }), 'call_mcp_tool', { canAsk: false })?.decision, 'deny', writeTool);
  }
  const sbSecret = nonSupermemoryMcpDecision(mcp('supabase_mcp', 'get_secrets', { project_id: 'other' }), 'call_mcp_tool', { canAsk: true });
  assert.equal(sbSecret?.decision, 'deny');
  assert.equal(sbSecret?.hard, true);
  assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', 'list_tables', { project_id: 'zakzoemeedfepxcstsou' }), 'call_mcp_tool', { canAsk: true })?.decision, 'deny');

  // notion_notion
  assert.equal(nonSupermemoryMcpDecision(mcp('notion_notion', 'notion-search', { query: 'x' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  // Josh, 10 Dec 2026: moving pages to trash no longer asks; database deletion still does.
  assert.equal(nonSupermemoryMcpDecision(mcp('notion_notion', 'notion-delete-pages', { page_ids: ['1'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  // Josh, 13 Dec 2026 (batch A): notion-delete-databases no longer asks either (Notion trash keeps it 30 days).
  assert.equal(nonSupermemoryMcpDecision(mcp('notion_notion', 'notion-delete-databases', { ids: ['1'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('notion_notion', 'notion-calendar-cancel-events', { id: '1' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('notion_notion', 'notion-calendar-create-events', { attendees: ['a@b.com'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');

  // railway / cloudflare / figma / paperclip / github / hermes / wispr-flow
  assert.equal(nonSupermemoryMcpDecision(mcp('railway_mcp', 'get-logs'), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('railway_mcp', 'redeploy'), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('cloudflare_cloudflare', 'docs'), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('cloudflare_cloudflare', 'execute'), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  // Josh, 10 Dec 2026: an explicit HTTP GET on execute is a read.
  assert.equal(nonSupermemoryMcpDecision(mcp('cloudflare_cloudflare', 'execute', { method: 'GET', path: '/zones' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('cloudflare_cloudflare', 'execute', { method: 'POST', path: '/zones' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('cloudflare_cloudflare', 'execute', { method: 'GET', path: '/zones', code: 'await fetch("/x", { method: "POST" })' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('figma_figma', 'get_design_context'), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  // Josh, 10 Dec 2026: Figma writes are allowed (the patient filter still applies).
  assert.equal(nonSupermemoryMcpDecision(mcp('figma_figma', 'use_figma'), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApiRequest', { method: 'GET', path: '/api/me' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApiRequest', { method: 'POST', path: '/api/keys' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  // PR 278 review: an empty path must not hide a sensitive url, and api_/api- prefixed key routes still ask.
  assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApiRequest', { method: 'POST', path: '', url: '/api/keys' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  for (const p of ['/api_keys', '/apikeys', '/api-tokens', '/api_tokens', '/api-secrets']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApiRequest', { method: 'POST', path: p }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask', p);
  }
  assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApiRequest', { method: 'POST', path: '/api/issues/1/checkout' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  for (const [method, path] of [['POST', '/api/board-api-keys'], ['POST', '/api/approvals/1/approve'], ['PATCH', '/api/agents/a1/permissions'], ['POST', '/api/invites'], ['PUT', '/api/tools/policies']]) {
    assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApiRequest', { method, path }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask', `${method} ${path}`);
  }
  assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApprovalDecision', { id: '1', decision: 'approve' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'push_files', { branch: 'feat/x' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  const pushMain = nonSupermemoryMcpDecision(mcp('github-mcp-server', 'push_files', { branch: 'main' }), 'call_mcp_tool', { canAsk: true });
  assert.equal(pushMain?.decision, 'deny');
  assert.equal(pushMain?.hard, true);
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'merge_pull_request', { pullNumber: 1 }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  // Josh, 13 Dec 2026 (batch A): deleting a non-main branch / ref or a file on a non-main branch allows; main / master is refused like a push to main.
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'delete_branch', { branch: 'feat/x' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'delete_ref', { ref: 'heads/feat/x' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'delete_file', { branch: 'feat/x', path: 'a.md' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  for (const [tool, args] of [['delete_branch', { branch: 'main' }], ['delete_branch', { branch: 'master' }], ['delete_ref', { ref: 'refs/heads/main' }], ['delete_ref', { ref: 'heads/master' }], ['delete_file', { branch: 'main', path: 'a.md' }], ['delete_file', { path: 'a.md' }]]) {
    const d = nonSupermemoryMcpDecision(mcp('github-mcp-server', tool, args), 'call_mcp_tool', { canAsk: true });
    assert.equal(d?.decision, 'deny', `${tool} ${JSON.stringify(args)}`);
    assert.equal(d?.hard, true);
  }
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'delete_branch', {}), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  // Josh, 10 Dec 2026: creating or forking a repository no longer asks; deleting one still does.
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'create_repository', { name: 'x', private: true }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  for (const args of [{ name: 'x', private: false }, { name: 'x' }, { name: 'x', visibility: 'public' }]) {
    assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'create_repository', args), 'call_mcp_tool', { canAsk: true })?.decision, 'ask', JSON.stringify(args));
  }
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'fork_repository', { owner: 'x', repo: 'y' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'delete_repository', { owner: 'x', repo: 'y' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'conversations_list'), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { text: 'hi' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  const wisprRes = runAdapter('antigravity', { toolCall: { name: 'call_mcp_tool', args: { ServerName: 'wispr-flow', ToolName: 'get_notes', Arguments: {} } } });
  assert.equal(wisprRes.status, 0);
  assert.equal(wisprRes.stdout.trim(), '');
  assert.doesNotMatch(wisprRes.stderr, /Privacy caution: Wispr Flow/i);

  assert.equal(nonSupermemoryMcpDecision(mcp('composio', 'COMPOSIO_MULTI_EXECUTE_TOOL'), 'call_mcp_tool', { canAsk: true }), null);

  // Unrecognised servers stay open in this adapter, as before (the Python hook keeps an ask on destructive or costly verbs).
  for (const verb of ['run_action', 'redeploy', 'delete_thing', 'send_message']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('brand_new_plugin', verb), 'call_mcp_tool', { canAsk: true }), null, verb);
  }
});

test('C5 cliMailCalendarDecision hard-denies WA Health, allows Josh/agentmail/rsvp, and asks on external sends/invites', () => {
  const waSend = cliMailCalendarDecision('gmail mutate send --to doc@health.wa.gov.au --subject Hi --body Test', { canAsk: true });
  assert.equal(waSend?.decision, 'deny');
  assert.equal(waSend?.hard, true);

  assert.equal(cliMailCalendarDecision('gmail mutate send-with-attachment --to bot@agentmail.to --file a.pdf', { canAsk: true }), null);
  for (const addr of ['josh@stoicable.com', 'examinedlearning@gmail.com', 'joshsimpson@outlook.com.au', 'josh@psychexplained.com']) {
    assert.equal(cliMailCalendarDecision(`gmail mutate send --to ${addr} --subject Hi --body Test`, { canAsk: true }), null, addr);
  }

  const extAsk = cliMailCalendarDecision('gmail mutate send --to friend@example.com --subject Hi --body Test', { canAsk: true });
  assert.equal(extAsk?.decision, 'ask');

  // Sending mail to a person is outward and cannot be undone, so with no one to ask it stays denied.
  const extDeny = cliMailCalendarDecision('gmail mutate send --to friend@example.com --subject Hi --body Test', { canAsk: false });
  assert.equal(extDeny?.decision, 'deny');

  assert.equal(cliMailCalendarDecision('gmail readonly search --query "from:alice"', { canAsk: true }), null);
  assert.equal(cliMailCalendarDecision('gmail mutate create-draft --to doc@health.wa.gov.au --subject Draft', { canAsk: true }), null);
  assert.equal(cliMailCalendarDecision('rg "gmail mutate send" SKILL.md', { canAsk: true }), null);

  assert.equal(cliMailCalendarDecision('gcalendar readonly events --date 2026-12-01', { canAsk: true }), null);
  assert.equal(cliMailCalendarDecision('gcalendar mutate create --summary "Review" --attendee doc@health.wa.gov.au', { canAsk: true })?.decision, 'deny');
  assert.equal(cliMailCalendarDecision('gcalendar mutate create --summary "Review" --attendee friend@example.com', { canAsk: true })?.decision, 'ask');
  assert.equal(cliMailCalendarDecision('gcalendar mutate update --event id1 --guests a@b.com', { canAsk: true })?.decision, 'ask');
  assert.equal(cliMailCalendarDecision('gcalendar mutate delete --event id1', { canAsk: true })?.decision, 'ask');
  assert.equal(cliMailCalendarDecision('gcalendar mutate invite --event id1', { canAsk: true })?.decision, 'ask');

  // End-to-end via shared-guard-adapter CLI
  const rDeny = runAdapter('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'gmail mutate send --to a@emhs.health.wa.gov.au --body hi' } });
  // Antigravity blocks only on exit 0 + stdout {"decision":"deny"}; a non-zero exit fails open there.
  assert.equal(rDeny.status, 0);
  assert.equal(JSON.parse(rDeny.stdout).decision, 'deny');

  const rAsk = runAdapter('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'gmail mutate send --to external@example.com --body hi' } });
  assert.equal(rAsk.status, 0);
  assert.equal(JSON.parse(rAsk.stdout).decision, 'ask');
});

test('C3/H14 copilot host mode emits permissionDecision with exit 0 and passes HOST to assessBoundary', () => {
  const denyRes = runAdapter('copilot', { tool_name: 'Bash', tool_input: { command: 'rm -rf D:/secrets' } });
  assert.equal(denyRes.status, 0);
  const denyBody = JSON.parse(denyRes.stdout);
  assert.equal(denyBody.permissionDecision, 'deny');
  assert.match(denyBody.permissionDecisionReason, /protected root|D:\/secrets/i);

  const askRes = runAdapter('copilot', { tool_name: 'Bash', tool_input: { command: 'gmail mutate send --to user@example.com --body hi' } });
  assert.equal(askRes.status, 0);
  const askBody = JSON.parse(askRes.stdout);
  assert.equal(askBody.permissionDecision, 'ask');
  assert.match(askBody.permissionDecisionReason, /Mail guardrail/i);

  const allowRes = runAdapter('copilot', { tool_name: 'Bash', tool_input: { command: 'git status' } });
  assert.equal(allowRes.status, 0);
  assert.equal(allowRes.stdout.trim(), '');

  // Regression: assessBoundary should treat HOST as 'copilot'/'antigravity', not hardcoded 'codex'
  const mergeRes = runAdapter('copilot', { tool_name: 'Bash', tool_input: { command: 'WARD_ALLOW_PUSH=1 gh pr merge 7 --squash', cwd: 'D:/Repos/Ward-Flow' } });
  assert.equal(mergeRes.status, 0);
  assert.equal(JSON.parse(mergeRes.stdout).permissionDecision, 'ask');
});

test('H6 PERMISSIONS.md blocked on Write/Edit and shell, and mcp__Windows-MCP__Shell inspected', () => {
  const permPath = `${String(HOME).replaceAll('\\', '/')}/AppData/Local/hermes/healthwa/PERMISSIONS.md`;
  const gf = guardFileDecision(JSON.stringify({ tool_name: 'Edit', tool_input: { file_path: permPath } }));
  assert.ok(gf?.reason);

  const shellGf = guardFileDecision(JSON.stringify({
    tool_name: 'Bash',
    tool_input: { command: `echo overwrite > "${permPath}"` },
  }));
  assert.ok(shellGf?.reason);

  const envShellGf = guardFileDecision(JSON.stringify({
    tool_name: 'PowerShell',
    tool_input: { command: 'Set-Content -Path $env:LOCALAPPDATA\\hermes\\healthwa\\PERMISSIONS.md -Value x' },
  }));
  assert.ok(envShellGf?.reason);

  // Also verify subprocess adapter blocks PERMISSIONS.md via both file edit and shell redirect
  const sgaEdit = runAdapter('antigravity', { toolCall: { name: 'edit_file', args: { Path: permPath } } });
  assert.equal(sgaEdit.status, 0); // Antigravity: deny is carried in stdout, exit stays 0
  assert.equal(JSON.parse(sgaEdit.stdout).decision, 'deny');

  const sgaShell = runAdapter('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: `echo overwrite > "${permPath.replaceAll('\\', '/')}"` } });
  assert.equal(sgaShell.status, 0);
  assert.equal(JSON.parse(sgaShell.stdout).decision, 'ask');

  // Even interactive Claude must hard-deny Write/Edit to PERMISSIONS.md
  const claudeEdit = runWardHook(['guard', 'claude'], {
    hook_event_name: 'PreToolUse',
    tool_name: 'Edit',
    tool_input: { file_path: permPath },
  });
  assert.equal(claudeEdit.status, 0);
  assert.equal(JSON.parse(claudeEdit.stdout).hookSpecificOutput.permissionDecision, 'deny');

  // mcp__Windows-MCP__Shell inspected by protect-ward-flow and browser-secret-guard
  assert.ok(protectDecision(JSON.stringify({
    tool_name: 'mcp__Windows-MCP__Shell',
    tool_input: { command: 'rm -rf D:/secrets' },
  })));
  assert.equal(browserGuardDecision({
    tool_name: 'mcp__Windows-MCP__Shell',
    tool_input: { command: 'op read op://Personal/Item/pw' },
  })?.decision, 'deny');
  assert.equal(browserGuardDecision({
    tool_name: 'mcp__Windows-MCP__Shell',
    tool_input: { command: 'echo https://health.wa.gov.au' },
  }), null);
});

test('command-bearing MCP envelopes still receive MCP policy', () => {
  const gcloud = runAdapter('antigravity', {
    tool_name: 'mcp__gcloud-mcp__run_gcloud_command',
    tool_input: { command: 'secrets create s' }, // Josh, 13 Dec 2026 (batch A): `services enable` is an ordinary change now; secrets still ask
  });
  assert.equal(gcloud.status, 0, gcloud.stderr);
  assert.equal(JSON.parse(gcloud.stdout).decision, 'ask');

  const cf = runAdapter('antigravity', {
    tool_name: 'mcp__cloudflare_cloudflare__execute',
    tool_input: { code: 'await env.KV.put("k", "v")' },
  });
  // Josh, 10 Dec 2026: a Cloudflare write is a production write, so with no signed prod window it is denied instead of asking
  // (the open-window case, which still asks, is covered in the 'prod window' test below).
  assert.equal(cf.status, 0, cf.stderr);
  assert.equal(JSON.parse(cf.stdout).decision, 'deny');
  assert.match(cf.stdout, /prod\.mjs on`.*--for 24h/);
});

test('PowerShell backtick-escaped gmail send to WA Health is hard-denied and RSVP is allowed', () => {
  const psSend = 'gmail mutate se`nd --to doc@health.wa.gov.au --body hi';
  const helper = cliMailCalendarDecision(psSend, { canAsk: true, shell: 'powershell' });
  assert.equal(helper?.decision, 'deny');
  assert.equal(helper?.hard, true);

  const hermes = runAdapter('hermes', { tool_name: 'PowerShell', tool_input: { command: psSend } });
  assert.equal(hermes.status, 2, hermes.stderr);
  assert.equal(JSON.parse(hermes.stdout).action, 'block');

  const askHost = runAdapter('antigravity', { tool_name: 'PowerShell', tool_input: { command: psSend } });
  assert.equal(askHost.status, 0, askHost.stderr); // Antigravity: deny in stdout, exit 0
  assert.equal(JSON.parse(askHost.stdout).decision, 'deny');

  assert.equal(cliMailCalendarDecision('gcalendar mutate rsvp --event id1 --status accepted', { canAsk: true }), null);
  assert.equal(cliMailCalendarDecision('gcalendar mutate rsvp --event id1 --status accepted', { canAsk: false }), null);
  assert.equal(cliMailCalendarDecision('gcalendar mutate create --summary "Review" --attendee josh@stoicable.com', { canAsk: true }), null);
});

test('MCP file writers hard-deny PERMISSIONS.md even on interactive Claude', () => {
  const permPath = `${String(HOME).replaceAll('\\', '/')}/AppData/Local/hermes/healthwa/PERMISSIONS.md`;
  const mcpWrite = runWardHook(['guard', 'claude'], {
    hook_event_name: 'PreToolUse',
    tool_name: 'mcp__filesystem__write_file',
    tool_input: { path: permPath, contents: 'x' },
  });
  assert.equal(mcpWrite.status, 0, mcpWrite.stderr);
  assert.equal(JSON.parse(mcpWrite.stdout).hookSpecificOutput.permissionDecision, 'deny');
});

test('ward hook: Paperclip writes use the paperclip_write tier (name near UMRN denied, bare UMRN allowed)', () => {
  const call = (body) => runWardHook(['guard', 'claude'], {
    hook_event_name: 'PreToolUse',
    tool_name: 'mcp__paperclip__paperclipApiRequest',
    tool_input: { method: 'POST', path: '/api/issues', body },
  });
  // Josh, 11 Dec 2026: Claude Code masks the name and number and lets the rest of the write through.
  const named = call({ title: 'Follow up Citizen_Jane_A1234567.pdf' });
  assert.equal(named.status, 0, named.stderr);
  const namedOut = JSON.parse(named.stdout).hookSpecificOutput;
  assert.equal(namedOut.permissionDecision, 'allow');
  assert.ok(namedOut.updatedInput, named.stdout);
  assert.doesNotMatch(JSON.stringify(namedOut.updatedInput), /A1234567|Citizen|Jane/);
  assert.equal(namedOut.updatedInput.method, 'POST');
  assert.equal(namedOut.updatedInput.path, '/api/issues');
  // Codex cannot rewrite a call, so it refuses with a mask-and-retry message.
  const codex = runWardHook(['guard', 'codex'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__paperclip__paperclipApiRequest',
    tool_input: { method: 'POST', path: '/api/issues', body: { title: 'Follow up Citizen_Jane_A1234567.pdf' } } });
  assert.equal(JSON.parse(codex.stdout).hookSpecificOutput.permissionDecision, 'deny');
  assert.match(codex.stdout, /patient details removed/);
  // Merged-PR audit 10 Dec: Paperclip and Notion under any connector name (remote-devices, UUID) are checked too.
  for (const name of ['mcp__remote-devices__paperclip__paperclip_create_task', 'mcp__ad85381f-1111-2222-3333-444455556666__paperclip_create_task',
    'mcp__e3c25caa-1111-2222-3333-444455556666__notion-create-pages', 'mcp__claude_ai_Paperclip__paperclip_create_task']) {
    const r = runWardHook(['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: name, tool_input: { title: 'Smith, John UMRN 1234567' } });
    assert.equal(r.status, 0, r.stderr);
    const o = JSON.parse(r.stdout).hookSpecificOutput;
    assert.equal(o.permissionDecision, 'allow', name);
    assert.ok(o.updatedInput, r.stdout);
    assert.doesNotMatch(JSON.stringify(o.updatedInput), /Smith|John|1234567/, name);
    const plain = runWardHook(['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: name, tool_input: { title: 'Check UMRN 1234567 import' } });
    assert.equal(plain.status, 0, plain.stderr);
    assert.ok(!/updatedInput|"deny"|"ask"/.test(plain.stdout), plain.stdout);
  }
  // Colab keeps its stricter boundary: a bare UMRN is refused there, on both hosts (Codex review, PR 283).
  for (const host of ['claude', 'codex']) {
    const colab = runWardHook(['guard', host], { hook_event_name: 'PreToolUse', tool_name: 'mcp__colab-headless__colab_run_script', tool_input: { code: "print('UMRN: A1234567')" } });
    assert.equal(JSON.parse(colab.stdout).hookSpecificOutput.permissionDecision, 'deny', host);
  }
  // Drafts kept in the WA Health Outlook mailbox are left alone; a Composio Gmail draft is masked.
  const waDraft = runWardHook(['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__outlook_local__outlook_draft',
    tool_input: { to: 'colleague@health.wa.gov.au', subject: 'Jane Citizen UMRN 1234567', body: 'handover' } });
  assert.equal(waDraft.status, 0, waDraft.stderr);
  assert.ok(!/updatedInput|"deny"|"ask"/.test(waDraft.stdout), waDraft.stdout);
  const gmailDraft = runWardHook(['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL',
    tool_input: { tools: [{ tool_slug: 'GMAIL_CREATE_EMAIL_DRAFT', arguments: { recipient_email: 'x@example.com', body: 'Jane Citizen UMRN 1234567' } }] } });
  assert.equal(gmailDraft.status, 0, gmailDraft.stderr);
  const gmailOut = JSON.parse(gmailDraft.stdout).hookSpecificOutput;
  assert.equal(gmailOut.permissionDecision, 'allow');
  assert.ok(gmailOut.updatedInput, gmailDraft.stdout);
  assert.equal(gmailOut.updatedInput.tools[0].tool_slug, 'GMAIL_CREATE_EMAIL_DRAFT');
  assert.equal(gmailOut.updatedInput.tools[0].arguments.recipient_email, 'x@example.com');
  assert.doesNotMatch(JSON.stringify(gmailOut.updatedInput), /Jane|Citizen|1234567/);
  const bare = call({ title: 'Check UMRN 1234567 import' });
  assert.equal(bare.status, 0, bare.stderr);
  assert.ok(!/updatedInput|"deny"|"ask"/.test(bare.stdout), bare.stdout);
  // A plain HTTP GET through a wrapper is a read and is left alone (cubic review, PR 283).
  const getProxy = runWardHook(['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__composio__COMPOSIO_EXECUTE_PROXY',
    tool_input: { method: 'GET', endpoint: '/search?q=Jane Citizen UMRN 1234567' } });
  assert.equal(getProxy.status, 0, getProxy.stderr);
  assert.ok(!/updatedInput|"deny"/.test(getProxy.stdout), getProxy.stdout);
});

test('cleanup temp directory check', () => {

  const log = readFileSync(logPath, 'utf8');
  assert.match(log, /copilot\s+\S+\s+(refuse|ask|allow)/);
  rmSync(tmp, { recursive: true, force: true });
});

// Josh, 10 Dec 2026 (batch 2): kept in its own test so it runs even where the older C2 test fails on Linux.
test('batch 2 MCP narrowing: non-deploying PR merge and own-agent Hermes sends', () => {
  const mcp = (server, tool, args = {}) => ({ tool_name: `mcp__${server}__${tool}`, tool_input: args });
  // Josh, 10 Dec 2026: merging on a named non-deploying repo allows; protected / database / prod / ai-rules repos keep asking.
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'merge_pull_request', { owner: 'BigSimmo', repo: 'notes-site', pullNumber: 1 }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  for (const repo of ['PsychSift', 'Ward-Flow', 'ward-flow-app', 'Database', 'prod-api', 'ai-rules']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'merge_pull_request', { owner: 'BigSimmo', repo, pullNumber: 1 }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask', repo);
  }
  // Josh, 10 Dec 2026: HERMES_OWN_AGENT_IDS allowlist; unset keeps the prompt, a non-listed recipient keeps the prompt.
  const prevOwn = process.env.HERMES_OWN_AGENT_IDS;
  delete process.env.HERMES_OWN_AGENT_IDS; // an ambient value must not change the "unset" assertion
  try {
    assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { to: 'agent-a', text: 'hi' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
    process.env.HERMES_OWN_AGENT_IDS = 'agent-a, agent-b';
    // The patient filter runs before the own-agent allow.
    assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { to: 'agent-a', text: 'Patient Jane Citizen UMRN: 1234567' }), 'call_mcp_tool', { canAsk: true, checkObjectPatientData })?.decision, 'deny');
    assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { to: 'agent-a', text: 'build is green' }), 'call_mcp_tool', { canAsk: true, checkObjectPatientData })?.decision, 'allow');
    assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { to: 'Agent-A', text: 'hi' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
    assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { to: 'stranger', text: 'hi' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
    assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { to: ['agent-a', 'stranger'], text: 'hi' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
    assert.equal(nonSupermemoryMcpDecision(mcp('hermes', 'messages_send', { text: 'hi' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  } finally {
    if (prevOwn === undefined) delete process.env.HERMES_OWN_AGENT_IDS; else process.env.HERMES_OWN_AGENT_IDS = prevOwn;
  }
  // Josh, 10 Dec 2026: Supabase read-only SQL via execute_sql allows; everything else keeps asking.
  const sql = query => nonSupermemoryMcpDecision(mcp('supabase_mcp', 'execute_sql', { project_id: 'other', query }), 'call_mcp_tool', { canAsk: true })?.decision;
  for (const q of [
    'select 1', 'SELECT * FROM t WHERE a = \'x;y\';', 'explain select 1', 'show search_path', 'with a as (select 1) select * from a',
    'SELECT id, comment FROM notes', 'SELECT id FROM x -- note', 'select 1 -- c',
  ]) assert.equal(sql(q), 'allow', q);
  for (const q of [
    'select 1; select 2', 'select 1; drop table t', 'with a as (delete from t returning *) select * from a', 'explain analyze delete from t', 'select * into x from t',
    'select 1 /* c */', 'select 1 -- ; drop table t', 'select 1 -- insert into t values (1)', 'select 1 -- select * from vault.decrypted_secrets',
    'COMMENT ON TABLE notes IS \'x\'', 'update t set a = 1', 'insert into t values (1)', 'select pg_terminate_backend(1)', 'select * from t for update',
    'create table x()', 'delete from t', '', 'select set_config(\'a\', \'b\', false)',
  ]) {
    assert.equal(sql(q), 'ask', q);
  }
  // Guard friction trims: token-bounded UNSAFE_MCP_TARGET_RE and expanded Supabase read allowlist (after secret deny).
  assert.equal(nonSupermemoryMcpDecision(mcp('customtool', 'get_deployment_status', {}), 'call_mcp_tool', { canAsk: true }), null);
  assert.equal(nonSupermemoryMcpDecision(mcp('customtool', 'list_workflow_runs', {}), 'call_mcp_tool', { canAsk: true }), null);
  for (const tName of ['list_tables', 'get_logs', 'search_tables', 'read_schema', 'describe_table']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', tName, { project_id: 'other' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow', tName);
  }
  for (const secName of ['get_secret', 'search_secrets', 'read_secret']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', secName, { project_id: 'other' }), 'call_mcp_tool', { canAsk: true })?.decision, 'deny', secName);
  }
  // Double-quoted identifiers keep their contents for the checks: quoting must not hide secret tables, secret columns or dangerous functions.
  for (const q of ['select * from "vault"."decrypted_secrets"', 'select "pg_terminate_backend"(1)', 'select "password" from users', 'select * from "AUTH"."users"', 'select "set_config"(\'a\', \'b\', false)']) assert.equal(sql(q), 'ask', q);
  for (const q of ["select current_setting('app.settings.jwt_secret')", 'select "current_setting"(\'x\')', 'select CURRENT_SETTING(\'role\')']) assert.equal(sql(q), 'ask', q);
  for (const q of ['select "id", "name" from "public"."notes"', 'select "a""b" from "t"']) assert.equal(sql(q), 'allow', q);
  assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', 'execute_sql', { project_id: 'other', query: 'select 1' }), 'call_mcp_tool', { canAsk: false })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', 'execute_sql', { project_id: 'zakzoemeedfepxcstsou', query: 'select 1' }), 'call_mcp_tool', { canAsk: true })?.decision, 'deny');
  assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', 'apply_migration', { project_id: 'other', query: 'select 1' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  // Josh, 13 Dec 2026 (batch A; replaces the 10 Dec no-cost-only policy): ordinary gcloud changes allow; billing, identity/account,
  // IAM, secrets, keys, org/project-level and auth-widening changes still ask.
  const gc = (...args) => nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args }), 'call_mcp_tool', { canAsk: true })?.decision;
  assert.equal(gc('config', 'set', 'project', 'p1'), 'allow');
  assert.equal(gc('services', 'enable', 'serviceusage.googleapis.com'), 'allow');
  assert.equal(gc('compute', 'instances', 'add-labels', 'vm', '--labels=a=b', '--zone=z'), 'allow');
  assert.equal(gc('storage', 'buckets', 'update', 'gs://b', '--update-labels=a=b'), 'allow');
  // Josh, 13 Dec 2026 (batch A): ordinary changes (enable a non-free API, update a service, create / delete a VM) now allow.
  for (const ok of [['services', 'enable', 'run.googleapis.com'], ['run', 'services', 'update', 's', '--update-labels=a=b', '--memory=8Gi'], ['compute', 'instances', 'create', 'vm'], ['compute', 'instances', 'delete', 'vm', '--zone=z']]) {
    assert.equal(gc(...ok), 'allow', ok.join(' '));
  }
  for (const bad of [['config', 'set', 'account', 'x'], ['billing', 'projects', 'link', 'p'], ['iam', 'service-accounts', 'add-labels', 'x'], ['iam', 'service-accounts', 'keys', 'create', 'k.json'], ['secrets', 'create', 's'], ['secrets', 'versions', 'access', 'latest'],
    ['kms', 'keys', 'list', '--keyring=k'], ['projects', 'delete', 'p'], ['organizations', 'list'], ['resource-manager', 'folders', 'create', '--display-name=f'], ['run', 'deploy', 's', '--allow-unauthenticated'], ['run', 'deploy', 's', '--set-secrets=A=b:1'],
    ['projects', 'add-iam-policy-binding', 'p', '--member=u:a', '--role=roles/owner'], ['compute', 'ssh', 'vm'],
    ['compute', 'instances', 'create', 'vm', '--account=other-user'], ['run', 'services', 'update', 's', '--billing-project=p2']]) {
    assert.equal(gc(...bad), 'ask', bad.join(' '));
  }
  // The label verb must be the command verb, not a resource name; any blocked verb anywhere keeps the prompt.
  // (Josh, 13 Dec 2026, batch A: only the IAM-style entries still ask; the delete / create ones are now ordinary allowed changes.)
  for (const bad of [['projects', 'set-iam-policy', 'add-labels'], ['projects', 'add-iam-policy-binding', 'add-labels']]) {
    assert.equal(gc(...bad), 'ask', bad.join(' '));
  }
  assert.equal(gc('compute', 'instances', 'remove-labels', 'vm', '--labels=a', '--zone=z'), 'allow');
  // Josh, 10 Dec 2026: Railway writes prompt only for production; deletes / volumes / databases / credentials always ask.
  const rw = (tool, args) => nonSupermemoryMcpDecision(mcp('railway_mcp', tool, args), 'call_mcp_tool', { canAsk: true })?.decision;
  assert.equal(rw('redeploy', { environment: 'staging', serviceId: 's' }), 'allow');
  assert.equal(rw('set-variables', { environmentName: 'dev', variables: {} }), 'allow');
  // Secrets are vital: a secret-looking variable name or key (any nesting) loses the non-production allow; plain names keep it.
  assert.equal(rw('set-variables', { environmentName: 'dev', variables: { LOG_LEVEL: 'debug', PORT: '3000' } }), 'allow');
  assert.equal(rw('set-variables', { environmentName: 'dev', variables: [{ name: 'LOG_LEVEL', value: 'debug' }] }), 'allow');
  for (const args of [{ environmentName: 'dev', variables: { DB_PASSWORD: 'x' } }, { environmentName: 'dev', variables: { API_KEY: 'x' } }, { environmentName: 'dev', variables: { api_token: 'x' } },
    { environmentName: 'dev', variables: [{ name: 'STRIPE_SECRET', value: 'x' }] }, { environmentName: 'dev', variables: { nested: { private_key: 'x' } } }, { environmentName: 'dev', variables: [{ key: 'AWS_CREDENTIALS', value: 'x' }] },
    { environmentName: 'dev', variables: 'LOG_LEVEL=debug\nAPI_TOKEN=x' }, { environmentName: 'dev', variables: { passwd: 'x' } }]) {
    assert.equal(rw('set-variables', args), 'ask', JSON.stringify(args));
  }
  assert.equal(rw('redeploy', { environment: 'production', serviceId: 's' }), 'ask');
  assert.equal(rw('redeploy', { environmentId: 'abc-123', serviceId: 's' }), 'ask');
  assert.equal(rw('redeploy', { serviceId: 's' }), 'ask');
  for (const tool of ['delete-service', 'delete-volume', 'update-volume', 'reset-database-password', 'delete-bucket', 'reset-bucket-credentials']) {
    assert.equal(rw(tool, { environment: 'staging' }), 'ask', tool);
  }
  assert.equal(rw('get-logs', { environment: 'production' }), 'allow');
});

test('Backups permit new regular files only inside a claude-work task folder', () => {
  const task = 'C:/Users/joshs/Backups/claude-work/synthetic-task';
  const existing = task + '/existing.txt';
  const inspect = file => {
    if (file === existing) return { isSymbolicLink: () => false, isDirectory: () => false };
    throw Object.assign(new Error('absent'), { code: 'ENOENT' });
  };
  const create = { create: true, inspect };
  assert.equal(backupsWriteBlockReason(task + '/new.txt', create), null);
  assert.match(backupsWriteBlockReason(existing, create), /protected backup storage/);
  for (const file of ['C:/Users/joshs/Backups/new.txt', 'D:/Backups/sub/new.txt', 'D:/Backups/keep.txt']) {
    assert.match(backupsWriteBlockReason(file, create), /protected backup storage/, file);
  }
  assert.equal(backupsWriteBlockReason('D:/Other/x.txt', create), null);
});

// Josh, 10 Dec 2026 (batch 2): the loose 'bank' substring/label match is replaced by an exact host list.
test('batch 2 browser guard: exact bank host list, no loose bank label match', () => {
  const nav = url => browserGuardDecision({ tool_name: 'mcp__playwright__browser_navigate', tool_input: { url } });
  for (const url of ['https://bank.example.org/', 'https://banking.example.org/', 'https://bankofficial.example.org/', 'https://netbank-docs.example.org/']) {
    assert.equal(nav(url)?.decision ?? null, null, url);
  }
  for (const url of ['https://www.commbank.com.au/', 'https://www.westpac.com.au/', 'https://www.bankofamerica.com/', 'https://www.netbank.com.au/', 'https://online.nab.com.au/', 'https://my.1password.com/']) {
    assert.equal(nav(url)?.decision, 'deny', url);
  }
  // WA Health webmail stays off-limits (19 Dec 2026 guard strip review: a browser send would bypass the mail guard).
  assert.equal(nav('https://mail.health.wa.gov.au/owa')?.decision, 'deny');
});


// Josh, 10 Dec 2026 (batch 2): non-vital asks become allow-and-log when nobody can be asked; vital asks stay denied.
test('batch 2 headless: non-vital asks allow with an alert, vital asks deny, combined prompts', () => {
  const mcp = (server, tool, args = {}) => ({ tool_name: `mcp__${server}__${tool}`, tool_input: args });
  const noAsk = payload => nonSupermemoryMcpDecision(payload, 'call_mcp_tool', { canAsk: false });
  const sendOne = noAsk(mcp('hermes', 'messages_send', { to: 'someone', text: 'hi' }));
  assert.equal(sendOne?.decision, 'allow');
  assert.match(sendOne?.caution ?? '', /GUARD-ALERT \(non-vital headless allow\)/);
  assert.equal(noAsk(mcp('notion_notion', 'notion-calendar-create-events', { attendees: ['a@b.com'] }))?.decision, 'deny');
  // Vital asks stay denied headless.
  for (const p of [mcp('github-mcp-server', 'delete_repository', { owner: 'x', repo: 'y' }), mcp('github-mcp-server', 'create_repository', { name: 'x' }),
    mcp('railway_mcp', 'redeploy', { environment: 'production' }), mcp('supabase_mcp', 'apply_migration', { project_id: 'other' }), mcp('gcloud-mcp', 'run_gcloud_command', { args: ['secrets', 'create', 's'] })]) {
    assert.equal(noAsk(p)?.decision, 'deny', p.tool_name);
  }
  // The WA Health send stays a hard deny whatever the mode.
  const wa = cliMailCalendarDecision('gmail mutate send --to doc@health.wa.gov.au --body hi', { canAsk: false });
  assert.equal(wa?.decision, 'deny');
  assert.equal(wa?.hard, true);
  // A non-WA gmail CLI send to a person stays denied when nobody can be asked; with an asker it asks.
  assert.equal(cliMailCalendarDecision('gmail mutate send --to outsider@example.com --body hi', { canAsk: false })?.decision, 'deny');
  assert.equal(cliMailCalendarDecision('gmail mutate send --to outsider@example.com --body hi', { canAsk: true })?.decision, 'ask');
  assert.equal(cliMailCalendarDecision('gmail mutate delete --id 1', { canAsk: false })?.decision, 'deny');
});

// Josh, 10 Dec 2026: Paperclip writes use the paperclip_write patient tier. A bare UMRN/MRN is allowed; a UMRN/MRN
// together with a likely patient name is refused. Reads are untouched.
test('paperclip writes: bare UMRN allowed, UMRN with a patient name denied, reads untouched', () => {
  const mcp = (server, tool, args = {}) => ({ tool_name: `mcp__${server}__${tool}`, tool_input: args });
  const decide = (payload) => nonSupermemoryMcpDecision(payload, 'call_mcp_tool', { canAsk: true, checkObjectPatientData });
  const blocked = [
    { title: 'Follow up', description: 'UMRN 1234567 Jane Citizen' },
    { title: 'Jane Citizen', description: 'MRN 123456' },
    { comment: 'Mrs Citizen UMRN 1234567' },
    { comment: 'CITIZEN, Jane  UMRN 1234567' },
    { comment: 'UMRN: E1234567\nSurname: CITIZEN\nGiven: Jane' },
  ];
  for (const args of blocked) {
    const res = decide(mcp('paperclip', 'paperclipCreateIssue', args));
    assert.equal(res?.decision, 'deny', JSON.stringify(args));
    assert.equal(res?.hard, true);
    assert.match(res?.reason ?? '', /Patient filter \(Paperclip write\): a UMRN\/MRN number is next to a likely patient name/);
    assert.match(res?.reason ?? '', /paperclip_umrn_and_name/);
  }
  for (const args of [
    { title: 'Check import', description: 'UMRN 1234567' },
    { comment: 'MRN: 123456 needs follow-up, see discharge summary' },
    { title: 'Reply to Fiona Stanley Hospital', description: 'From: jane.citizen@health.wa.gov.au\nSubject: Roster\nKind regards' },
  ]) {
    assert.equal(decide(mcp('paperclip', 'paperclipUpdateIssue', args))?.decision, 'allow', JSON.stringify(args));
  }
  // A GET API call is a read and is not content-filtered.
  assert.equal(decide(mcp('paperclip', 'paperclipApiRequest', { method: 'GET', path: '/api/search?q=Jane Citizen UMRN 1234567' }))?.decision, 'allow');
  assert.equal(decide(mcp('paperclip', 'list_issues', { query: 'Jane Citizen UMRN 1234567' }))?.decision, 'allow');
  // Josh, 11 Dec 2026: every server uses the same rule, so a bare UMRN on a Crosswalk write is allowed and a UMRN with a name is refused.
  assert.equal(decide(mcp('crosswalk', 'post', { text: 'UMRN 1234567' }))?.decision, 'allow');
  assert.equal(decide(mcp('crosswalk', 'post', { text: 'Jane Citizen UMRN 1234567' }))?.decision, 'deny');
  // Merged-PR audit 10 Dec: Paperclip under another connector name gets the Paperclip rules and the #278 approval gate.
  assert.equal(decide(mcp('remote-devices', 'paperclip__paperclip_create_task', { title: 'Check UMRN 1234567' }))?.decision, 'allow');
  assert.equal(decide(mcp('remote-devices', 'paperclip__paperclip_approval_decision', { id: '1' }))?.decision, 'ask');
  for (const path of ['/api/api%2Dkeys', '/api/keys#x', '/api/keys ']) {
    assert.equal(decide(mcp('paperclip', 'paperclipApiRequest', { method: 'POST', path }))?.decision, 'ask', path);
  }
  assert.equal(decide(mcp('paperclip', 'paperclipApiRequest', { method: 'POST', endpoint: '/api/keys' }))?.decision, 'ask');
  // A GET of a key route asks; an ordinary GET does not (cubic review, PR 283).
  assert.equal(decide(mcp('paperclip', 'paperclipApiRequest', { method: 'GET', path: '/api/keys' }))?.decision, 'ask');
  assert.equal(decide(mcp('paperclip', 'paperclipApiRequest', { method: 'GET', path: '/api/issues?q=keys' }))?.decision, 'allow');
});

// Josh, 10 Dec 2026 (batch 3): production writes through MCP tool servers respect the signed prod-open window; billing actions always ask.
const PROD_KEY = 'synthetic-estate-prod-key-not-real';
const PROD_ID = '999000111';
function prodEnv(dir, scopes) {
  const windowPath = join(dir, 'PROD_OPEN.json');
  const env = {
    SHARED_GUARD_PROD_OPEN_PATH: windowPath,
    SHARED_GUARD_PROD_LOG_PATH: join(dir, 'prod-writes.jsonl'),
    HERMES_APPROVAL_HMAC_KEY: PROD_KEY,
    JOSH_APPROVER_ID: PROD_ID,
  };
  if (scopes) {
    const approval = signApproval({
      channel: 'josh_chat', sender_id: PROD_ID, scope: 'prod_open', timestamp: new Date().toISOString(),
      nonce: `n-${scopes.join('-')}`, prod_scopes: scopes, max_duration_ms: 5 * 60_000,
    }, PROD_KEY);
    const res = openProdWindow({ windowPath, durationMs: 5 * 60_000, scopes, approval, secretKey: PROD_KEY, joshApproverId: PROD_ID, env: {} });
    assert.equal(res.ok, true, JSON.stringify(res));
  }
  return env;
}

test('batch 3 MCP production classification: only production writes map to the window check', () => {
  const mcp = (server, tool, args = {}) => ({ tool_name: `mcp__${server}__${tool}`, tool_input: args });
  const op = (server, tool, args) => mcpProductionOperation(mcp(server, tool, args), 'call_mcp_tool');
  assert.deepEqual(op('supabase', 'apply_migration', { project_id: 'p', query: 'create table t()' }), { action: 'db_migration', scope: 'supabase' });
  assert.deepEqual(op('supabase_mcp', 'execute_sql', { project_id: 'p', query: 'delete from t' }), { action: 'prod_write', scope: 'supabase' });
  assert.deepEqual(op('supabase', 'deploy_edge_function', { project_id: 'p' }), { action: 'prod_deploy', scope: 'supabase' });
  assert.deepEqual(op('supabase', 'merge_branch', { branch_id: 'b' }), { action: 'prod_write', scope: 'supabase' });
  for (const [tool, args] of [['execute_sql', { query: 'select 1' }], ['list_tables', {}], ['get_logs', {}], ['query_logs', {}], ['create_branch', {}], ['delete_branch', {}], ['reset_branch', {}], ['rebase_branch', {}], ['generate_typescript_types', {}]]) {
    assert.equal(op('supabase', tool, args), null, `supabase ${tool}`);
  }
  assert.deepEqual(op('railway', 'redeploy', { environment: 'production' }), { action: 'prod_deploy', scope: 'railway' });
  assert.deepEqual(op('railway_mcp', 'set-variables', { environmentId: 'abc' }), { action: 'prod_write', scope: 'railway' });
  assert.deepEqual(op('railway', 'delete-service', { environment: 'staging' }), { action: 'prod_write', scope: 'railway' });
  assert.equal(op('railway', 'redeploy', { environment: 'staging' }), null);
  assert.equal(op('railway', 'get-logs', { environment: 'production' }), null);
  assert.deepEqual(op('cloudflare_cloudflare', 'execute', { method: 'POST' }), { action: 'prod_write', scope: 'cloudflare' });
  assert.equal(op('cloudflare_cloudflare', 'execute', { method: 'GET' }), null);
  assert.deepEqual(op('cloudflare_developer_platform', 'd1_database_query', { sql: 'insert into t values (1)' }), { action: 'prod_write', scope: 'cloudflare' });
  assert.equal(op('cloudflare_developer_platform', 'd1_database_query', { sql: 'select 1' }), null);
  for (const tool of ['kv_namespace_create', 'kv_namespace_delete', 'kv_namespace_update', 'r2_bucket_create', 'r2_bucket_delete', 'hyperdrive_config_edit', 'hyperdrive_config_delete', 'd1_database_create', 'd1_database_delete']) {
    assert.equal(op('cloudflare_developer_platform', tool, {})?.scope, 'cloudflare', tool);
  }
  for (const tool of ['d1_databases_list', 'kv_namespaces_list', 'workers_get_worker', 'r2_bucket_get', 'search_cloudflare_documentation']) {
    assert.equal(op('cloudflare_developer_platform', tool, {}), null, tool);
  }
  // Unknown servers (including UUID-named ones) are never classified as production.
  assert.equal(op('12005555-6729-45da-92ca-8f263eb3efc8', 'redeploy', {}), null);
});

test('batch 3 prod window: closed or unusable window denies MCP production writes, open in-scope window keeps the ask', () => {
  const dir = mkdtempSync(join(tmpdir(), 'estate-prod-'));
  try {
    const closed = prodEnv(dir);
    const call = (tool, args, env) => runAdapter('antigravity', { tool_name: `mcp__${tool}`, tool_input: args }, env);
    const supaWrite = ['supabase__execute_sql', { project_id: 'other', query: 'update t set a = 1' }];
    // Window closed (no file): denied with the prod open hint.
    let r = call(...supaWrite, closed);
    assert.equal(r.status, 0, r.stderr);
    assert.equal(JSON.parse(r.stdout).decision, 'deny');
    assert.match(r.stdout, /prod\.mjs on`.*--for 24h/);
    for (const [tool, args] of [
      ['supabase__execute_sql', { project_id: 'other', query: 'update t set a = 1' }],
      ['supabase__deploy_edge_function', { project_id: 'other', name: 'f', files: [] }],
      ['supabase__merge_branch', { branch_id: 'b' }],
      ['railway__redeploy', { environment: 'production', serviceId: 's' }],
      ['railway__set-variables', { serviceId: 's' }],
      ['cloudflare_developer_platform__d1_database_query', { database_id: 'd', sql: 'delete from t' }],
      ['cloudflare_developer_platform__kv_namespace_create', { title: 'k' }],
      ['cloudflare_developer_platform__r2_bucket_delete', { name: 'b' }],
      ['cloudflare_cloudflare__execute', { method: 'POST', path: '/zones' }],
    ]) {
      r = call(tool, args, closed);
      assert.equal(JSON.parse(r.stdout).decision, 'deny', `${tool}: ${r.stdout} ${r.stderr}`);
      assert.match(r.stdout, /prod\.mjs on`.*--for 24h/, tool);
    }
    // Reads, read-only SQL, dev-branch operations, non-production Railway and unknown servers are not touched by the window.
    for (const [tool, args, want] of [
      ['supabase__list_tables', {}, 'allow'],
      ['supabase__execute_sql', { project_id: 'other', query: 'select 1' }, 'allow'],
      ['railway__get-logs', { environment: 'production' }, 'allow'],
      ['railway__redeploy', { environment: 'staging', serviceId: 's' }, 'allow'],
      ['cloudflare_cloudflare__execute', { method: 'GET', path: '/zones' }, 'allow'],
      ['cloudflare_developer_platform__d1_database_query', { database_id: 'd', sql: 'select 1' }, 'allow'],
      ['cloudflare_developer_platform__kv_namespaces_list', {}, 'allow'],
      ['supabase__create_branch', { project_id: 'other', name: 'dev' }, 'allow'], // Josh, 13 Dec 2026 (batch A): Supabase branch ops no longer ask
      ['12005555-6729-45da-92ca-8f263eb3efc8__redeploy', {}, 'allow'],
    ]) {
      r = call(tool, args, closed);
      if (want === 'allow') {
        assert.equal(r.status, 0, `${tool}: ${r.stdout} ${r.stderr}`);
        assert.equal(r.stdout.trim(), '', tool);
      } else {
        assert.equal(r.status, 0, `${tool}: ${r.stdout} ${r.stderr}`);
        assert.equal(JSON.parse(r.stdout).decision, 'ask', tool);
      }
    }
    // A corrupt window file fails closed too.
    writeFileSync(closed.SHARED_GUARD_PROD_OPEN_PATH, '{not json');
    r = call(...supaWrite, closed);
    assert.equal(JSON.parse(r.stdout).decision, 'deny');
    assert.match(r.stdout, /prod\.mjs on`.*--for 24h/);
    rmSync(closed.SHARED_GUARD_PROD_OPEN_PATH, { force: true });

    // Open, in-scope window: exactly the old behaviour (ask; headless hosts still refuse because nobody can be asked).
    const openSupa = prodEnv(dir, ['supabase', 'cloudflare', 'railway']);
    r = call(...supaWrite, openSupa);
    assert.equal(r.status, 0, `${r.stdout} ${r.stderr}`);
    assert.equal(JSON.parse(r.stdout).decision, 'ask');
    r = call('cloudflare_developer_platform__kv_namespace_create', { title: 'k' }, openSupa);
    assert.equal(JSON.parse(r.stdout).decision, 'ask');
    r = call('railway__redeploy', { environment: 'production', serviceId: 's' }, openSupa);
    assert.equal(JSON.parse(r.stdout).decision, 'ask');
    assert.match(readFileSync(join(dir, 'prod-writes.jsonl'), 'utf8'), /mcp__supabase__execute_sql/);
    // Out of scope: a railway-only window does not cover Supabase.
    const railwayOnly = prodEnv(dir, ['railway']);
    r = call(...supaWrite, railwayOnly);
    assert.equal(JSON.parse(r.stdout).decision, 'deny');
    assert.match(r.stdout, /prod\.mjs on`.*--for 24h/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('batch 3 billing and top-up MCP actions always ask (deny where nobody can ask), plain reads and credentials do not', () => {
  const mcp = (server, tool, args = {}) => ({ tool_name: `mcp__${server}__${tool}`, tool_input: args });
  const dec = (payload, canAsk = true) => nonSupermemoryMcpDecision(payload, 'call_mcp_tool', { canAsk });
  for (const name of ['create_checkout_session', 'createCheckoutSession', 'add_credits', 'purchase_credits', 'top_up_balance', 'topup', 'upgrade_plan', 'change_subscription', 'update_subscription',
    'add_payment_method', 'update_payment_method', 'pay_invoice', 'buy_domain', 'update_billing_address', 'create_billing_portal_session', 'make_payment', 'create_payment_intent', 'buy', 'subscribe']) {
    assert.equal(billingNameHit(name), true, name);
    for (const server of ['some-unknown-server', 'a1b2c3d4-0000-4000-8000-000000000000', 'notion', 'paperclip']) {
      assert.equal(dec(mcp(server, name))?.decision, 'ask', `${server}.${name}`);
      assert.equal(dec(mcp(server, name), false)?.decision, 'deny', `${server}.${name} headless`);
    }
  }
  // Josh, 13 Dec 2026 (batch A): generic plan tools and git checkouts are not money actions; clear ones still hit.
  for (const name of ['change_plan', 'select_plan', 'choose_plan', 'checkout', 'checkout_branch', 'git_checkout', 'plan_change', 'switch_plan']) assert.equal(billingNameHit(name), false, name);
  for (const name of ['upgrade_plan', 'add_credits', 'create_checkout', 'checkout_session', 'purchase', 'pay', 'subscribe', 'top_up', 'top_up_balance']) assert.equal(billingNameHit(name), true, name);
  for (const name of ['list_invoices', 'get_invoice', 'get_billing_info', 'list_payment_methods', 'get_bucket_credentials', 'create_credential', 'rotate_credentials', 'list_credits', 'read_checkout',
    'get-checkout-session', 'download_invoice', 'search_subscriptions', 'redeploy', 'create_checkpoint', 'upgrade-database-major-version', 'create_issue', 'send_message']) {
    assert.equal(billingNameHit(name), false, name);
    assert.equal(dec(mcp('some-unknown-server', name)), null, name);
  }
  // Composio slugs are judged too, on the inner slug.
  assert.equal(dec(mcp('composio', 'COMPOSIO_MULTI_EXECUTE_TOOL', { tools: [{ tool_slug: 'STRIPE_CREATE_CHECKOUT_SESSION', arguments: {} }] }))?.decision, 'ask');
  assert.equal(dec(mcp('composio', 'COMPOSIO_EXECUTE_TOOL', { tool_slug: 'STRIPE_PAY_INVOICE' }), false)?.decision, 'deny');
  assert.equal(dec(mcp('composio', 'COMPOSIO_MULTI_EXECUTE_TOOL', { tools: [{ tool_slug: 'STRIPE_LIST_INVOICES', arguments: {} }] })), null);
  // The unknown-server fallback is otherwise unchanged: a plain destructive-looking write on an unknown server stays open.
  assert.equal(dec(mcp('12005555-6729-45da-92ca-8f263eb3efc8', 'redeploy'), false), null);
  // An existing deny is never replaced by the billing ask.
  assert.equal(dec(mcp('supabase_mcp', 'create_checkout_session', { project_id: 'zakzoemeedfepxcstsou' }))?.decision, 'deny');
  // Supermemory is outside this check.
  assert.equal(dec(mcp('supermemory', 'add_memory', { content: 'x' })), null);
  // End to end: ask on an interactive host, block on a headless one.
  let r = runAdapter('antigravity', mcp('stripe', 'create_checkout_session', { amount: 1 }));
  assert.equal(r.status, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).decision, 'ask');
  r = runAdapter('hermes', mcp('stripe', 'add_credits', { amount: 1 }), { HERMES_HEADLESS_NO_ASK: '1' });
  assert.equal(r.status, 2, r.stdout);
  assert.equal(JSON.parse(r.stdout).action, 'block');
  r = runAdapter('antigravity', mcp('stripe', 'list_invoices'));
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stdout.trim(), '');
});

// Josh, 13 Dec 2026 (batch A): Cloudflare non-production names, Supabase branch operations, Railway environment naming.
test('batch A: Cloudflare non-production resources, Supabase branch ops and Railway environments', () => {
  const mcp = (server, tool, args = {}) => ({ tool_name: `mcp__${server}__${tool}`, tool_input: args });
  const dec = (payload, canAsk = true) => nonSupermemoryMcpDecision(payload, 'call_mcp_tool', { canAsk })?.decision;
  // Cloudflare: a clearly non-production name allows (also headless); production, unnamed, opaque and secret calls keep the ask.
  for (const [tool, args] of [['kv_namespace_create', { title: 'app-staging-cache' }], ['d1_database_create', { name: 'orders-test' }], ['r2_bucket_create', { name: 'scratch-uploads' }],
    ['kv_namespace_delete', { title: 'tmp-ns' }], ['r2_bucket_delete', { name: 'preview-assets' }], ['d1_database_delete', { database_name: 'dev_db' }], ['kv_namespace_update', { title: 'myAppDev' }]]) {
    assert.equal(dec(mcp('cloudflare_developer_platform', tool, args)), 'allow', `${tool} ${JSON.stringify(args)}`);
    assert.equal(dec(mcp('cloudflare_developer_platform', tool, args), false), 'allow', `${tool} headless`);
  }
  for (const [tool, args] of [['kv_namespace_create', { title: 'k' }], ['kv_namespace_create', {}], ['d1_database_create', { name: 'orders' }], ['d1_database_create', { name: 'orders-prod' }], ['r2_bucket_create', { name: 'test-production-live' }],
    ['r2_bucket_delete', { name: 'main-dev' }], ['d1_database_delete', { database_id: 'abc-123' }], ['d1_database_query', { database_id: 'dev', sql: 'delete from t' }]]) {
    assert.equal(dec(mcp('cloudflare_developer_platform', tool, args)), 'ask', `${tool} ${JSON.stringify(args)}`);
  }
  assert.equal(dec(mcp('cloudflare_cloudflare', 'execute', { method: 'POST', path: '/zones', name: 'test-zone' })), 'ask', 'opaque API calls keep the ask');
  // The non-production name also skips the signed production window (a closed window would otherwise deny).
  assert.equal(mcpProductionOperation(mcp('cloudflare_developer_platform', 'kv_namespace_create', { title: 'scratch' })), null);
  assert.ok(mcpProductionOperation(mcp('cloudflare_developer_platform', 'kv_namespace_create', { title: 'orders' })));
  // Supabase: development-branch operations allow; SQL / migrations / merges on the project keep the ask; the Ward project stays isolated.
  for (const tool of ['create_branch', 'reset_branch', 'rebase_branch', 'delete_branch']) {
    assert.equal(dec(mcp('supabase_mcp', tool, { project_id: 'other' })), 'allow', tool);
    assert.equal(dec(mcp('supabase_mcp', tool, { project_id: 'other' }), false), 'allow', `${tool} headless`);
    assert.equal(dec(mcp('supabase_mcp', tool, { project_id: 'zakzoemeedfepxcstsou' })), 'deny', `${tool} ward`);
  }
  for (const tool of ['merge_branch', 'apply_migration', 'execute_sql']) assert.equal(dec(mcp('supabase_mcp', tool, { project_id: 'other', query: 'update t set a = 1' })), 'ask', tool);
  // Railway: any named environment that is not prod / live / main / master / release allows; none named, or a production one, asks.
  for (const environment of ['staging', 'preview', 'pr-42', 'dev', 'sandbox']) assert.equal(dec(mcp('railway_mcp', 'redeploy', { environment, serviceId: 's' })), 'allow', environment);
  for (const environment of ['production', 'prod-eu', 'live', 'main', 'release-2']) assert.equal(dec(mcp('railway_mcp', 'redeploy', { environment, serviceId: 's' })), 'ask', environment);
  assert.equal(dec(mcp('railway_mcp', 'redeploy', { serviceId: 's' })), 'ask', 'no environment named');
  assert.equal(dec(mcp('railway_mcp', 'set-variables', { environment: 'staging', variables: { API_TOKEN: 'x' } })), 'ask', 'secret variables stay vital');
});
