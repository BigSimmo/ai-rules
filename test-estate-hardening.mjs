import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { browserGuardDecision } from './browser-secret-guard.mjs';
import { guardFileDecision, protectDecision } from './protect-ward-flow.mjs';
import { cliMailCalendarDecision, nonSupermemoryMcpDecision } from './shared-guard-adapter.mjs';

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
  assert.equal(nonSupermemoryMcpDecision(mcp('crosswalk', 'remove'), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('crosswalk', 'remove'), 'call_mcp_tool', { canAsk: false })?.decision, 'deny');

  // gcloud-mcp
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['projects', 'list'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['run', 'services', 'describe', 'api'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['auth', 'list'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['config', 'list'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['services', 'enable', 'run.googleapis.com'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['services', 'enable', 'run.googleapis.com'] }), 'call_mcp_tool', { canAsk: false })?.decision, 'deny');
  assert.equal(nonSupermemoryMcpDecision(mcp('gcloud-mcp', 'run_gcloud_command', { args: ['billing', 'projects', 'describe', 'p'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');

  // supabase_mcp
  for (const okTool of ['list_tables', 'get_project', 'search_docs', 'query_logs', 'get_advisors']) {
    assert.equal(nonSupermemoryMcpDecision(mcp('supabase_mcp', okTool, { project_id: 'other' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow', okTool);
  }
  for (const writeTool of ['execute_sql', 'apply_migration', 'deploy_edge_function', 'delete_branch']) {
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
  assert.equal(nonSupermemoryMcpDecision(mcp('notion_notion', 'notion-delete-databases', { ids: ['1'] }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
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
  assert.equal(nonSupermemoryMcpDecision(mcp('paperclip', 'paperclipApiRequest', { method: 'POST', path: '/api/issues/1/checkout' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'push_files', { branch: 'feat/x' }), 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  const pushMain = nonSupermemoryMcpDecision(mcp('github-mcp-server', 'push_files', { branch: 'main' }), 'call_mcp_tool', { canAsk: true });
  assert.equal(pushMain?.decision, 'deny');
  assert.equal(pushMain?.hard, true);
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'merge_pull_request', { pullNumber: 1 }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
  assert.equal(nonSupermemoryMcpDecision(mcp('github-mcp-server', 'delete_branch', { branch: 'feat/x' }), 'call_mcp_tool', { canAsk: true })?.decision, 'ask');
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
  assert.equal(rDeny.status, 2);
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
  assert.equal(sgaEdit.status, 2);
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
    tool_input: { command: 'services enable run.googleapis.com' },
  });
  assert.equal(gcloud.status, 0, gcloud.stderr);
  assert.equal(JSON.parse(gcloud.stdout).decision, 'ask');

  const cf = runAdapter('antigravity', {
    tool_name: 'mcp__cloudflare_cloudflare__execute',
    tool_input: { code: 'await env.KV.put("k", "v")' },
  });
  assert.equal(cf.status, 0, cf.stderr);
  assert.equal(JSON.parse(cf.stdout).decision, 'ask');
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
  assert.equal(askHost.status, 2, askHost.stderr);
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

test('cleanup temp directory check', () => {

  const log = readFileSync(logPath, 'utf8');
  assert.match(log, /copilot\s+\S+\s+(refuse|ask|allow)/);
  rmSync(tmp, { recursive: true, force: true });
});
