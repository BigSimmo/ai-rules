import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const NODE = process.execPath;
const ADAPTER = fileURLToPath(new URL('./shared-guard-adapter.mjs', import.meta.url));
// Do not canonicalize the fixture home here: the adapter should match the target's
// normalized identity itself even when the runner reports an aliased temp path.
const tmp = mkdtempSync(join(tmpdir(), 'sga-test-'));
const logPath = join(tmp, 'test.log');
const HOME = process.platform === 'win32' ? join(tmp, 'home') : 'C:/Users/fixture-agent';
if (process.platform === 'win32') mkdirSync(HOME);

function run(host, payload, extraEnv = {}) {
  return spawnSync(NODE, [ADAPTER, host], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, HOME, USERPROFILE: HOME, SHARED_GUARD_LOG: logPath, ...extraEnv },
  });
}

try {
  let r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'git status' } });
  assert.equal(r.status, 0);
  assert.equal(r.stdout.trim(), '');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: `echo hi > "${join(HOME, 'ai-rules', 'protect-ward-flow.mjs')}"` } });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).decision, 'ask');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 ' + '-Accept' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'hermes gateway restart' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'git push --force origin feat' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  // Antigravity write_file / edit_file allow + deny
  r = run('antigravity', { toolCall: { name: 'write_file', args: { TargetFile: 'D:\\Repos\\Ward-Flow\\src\\note.ts', CodeContent: 'x' } } });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stdout.trim(), '');

  r = run('antigravity', { toolCall: { name: 'edit_file', args: { Path: 'C:\\Users\\joshs\\.gemini\\antigravity\\scratch\\ok.md' } } });
  assert.equal(r.status, 0, r.stderr);

  for (const blockedPath of [
    'C:/Users/fixture-agent/Backups/claude-work/test.txt',
    join(HOME, 'ai-rules', 'guard-tripwire.ps1'),
    'D:\\secrets\\test.env',
    join(HOME, 'AppData', 'Local', 'hermes', 'healthwa', 'PERMISSIONS.md'),
  ]) {
    r = run('antigravity', { toolCall: { name: 'write_file', args: { Path: blockedPath } } });
    assert.equal(r.status, 2, blockedPath);
    assert.equal(JSON.parse(r.stdout).decision, 'deny', blockedPath);
  }

  // Grok CLI shell + file write/edit allow + deny
  r = run('grok', { hookEventName: 'pre_tool_use', hook_event_name: 'PreToolUse', toolName: 'run_terminal_command', toolInput: { command: 'git status' }, cwd: 'D:\\Repos\\Ward-Flow' });
  assert.equal(r.status, 0, r.stderr);

  r = run('grok', { hookEventName: 'pre_tool_use', hook_event_name: 'PreToolUse', toolName: 'run_terminal_command', toolInput: { command: 'git push --force origin feat' }, cwd: 'D:\\Repos\\Ward-Flow' });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('grok', { hookEventName: 'pre_tool_use', hook_event_name: 'PreToolUse', toolName: 'write', toolInput: { path: 'D:\\Worktrees\\x\\app.ts' } });
  assert.equal(r.status, 0, r.stderr);

  r = run('grok', { hookEventName: 'pre_tool_use', hook_event_name: 'PreToolUse', toolName: 'search_replace', toolInput: { file_path: join(HOME, 'ai-rules', 'shared-guard-adapter.mjs') } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  // Interactive Hermes emits native {"action":"approve","message","rule_key"} + exit 0 for non-hard ask verdicts
  const hermesInteractiveEnv = { HERMES_HEADLESS_NO_ASK: '0' };
  const hermesHeadlessEnv = { HERMES_HEADLESS_NO_ASK: '1' };

  const hermesApproveCases = [
    ['shell write to guard file', { tool_name: 'terminal', args: { command: 'echo hi > C:\\Users\\joshs\\ai-rules\\protect-ward-flow.mjs' } }, 'shared-guard:guard-file'],
    ['supermemory delete', { tool_name: 'mcp_supermemory_delete_document', tool_input: { ServerName: 'supermemory', Arguments: { id: 'doc-1' } } }, 'shared-guard:memory:supermemory:delete_document'],
    ['paperclip POST', { tool_name: 'mcp__paperclip__paperclipApiRequest', tool_input: { method: 'POST', path: '/api/issues/1/checkout' } }, 'shared-guard:mcp:paperclip:paperclipapirequest'],
    ['railway redeploy', { tool_name: 'mcp__railway__redeploy', tool_input: { serviceId: 'svc-1' } }, 'shared-guard:mcp:railway:redeploy'],
    ['1password MCP', { tool_name: 'mcp__1password__get_item', tool_input: { item: 'demo' } }, 'shared-guard:browser-or-1password'],
    ['WARD_ALLOW_PUSH merge', { tool_name: 'terminal', cwd: 'D:/Repos/Ward-Flow', args: { command: 'WARD_ALLOW_PUSH=1 gh pr merge 12 --squash' } }, 'shared-guard:ward-boundary'],
    ['CLAUDE_ALLOW_PROTECTED_DELETE override', { tool_name: 'terminal', args: { command: 'CLAUDE_ALLOW_PROTECTED_DELETE=1 rm -rf C:/Users/joshs/Backups/claude-work/old-task' } }, 'shared-guard:protected-delete'],
    ['CLAUDE_ALLOW_GATEWAY_RESTART override', { tool_name: 'terminal', args: { command: 'CLAUDE_ALLOW_GATEWAY_RESTART=1 hermes gateway restart' } }, 'shared-guard:gateway-restart'],
  ];
  const keysSeen = new Set();
  for (const [label, payload, expectedRuleKey] of hermesApproveCases) {
    r = run('hermes', payload, hermesInteractiveEnv);
    assert.equal(r.status, 0, `${label} interactive stderr=${r.stderr}`);
    const body = JSON.parse(r.stdout);
    assert.equal(body.action, 'approve', `${label} action`);
    assert.equal(typeof body.message, 'string', `${label} message`);
    // The key is per operation: the base key plus a digest of this exact tool and command.
    assert.match(body.rule_key, new RegExp(`^${expectedRuleKey.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}:[0-9a-f]{12}$`), `${label} rule_key`);
    keysSeen.add(body.rule_key);

    r = run('hermes', payload, hermesHeadlessEnv);
    assert.equal(r.status, 2, `${label} headless status`);
    assert.equal(JSON.parse(r.stdout).action, 'block', `${label} headless block`);
  }

  assert.equal(keysSeen.size, hermesApproveCases.length, 'every approve case gets its own rule_key');
  // Two merges differ only in the PR number, so they must not share an approval key.
  const mergeKey = n => JSON.parse(run('hermes', { tool_name: 'terminal', cwd: 'D:/Repos/Ward-Flow', args: { command: `WARD_ALLOW_PUSH=1 gh pr merge ${n} --squash -R BigSimmo/Ward-Flow` } }, hermesInteractiveEnv).stdout).rule_key;
  assert.notEqual(mergeKey(12), mergeKey(13), 'merge approvals are per PR');

  // A call that needs more than one independent approval is refused, not part-approved on one prompt.
  r = run('hermes', { tool_name: 'terminal', args: { command: 'CLAUDE_ALLOW_PROTECTED_DELETE=1 gmail mutate send --to outsider@example.com --body hi; rm -rf C:/Users/joshs/ai-rules/global-rules.md' } }, hermesInteractiveEnv);
  assert.equal(r.status, 2, `compound gated call must be refused: ${r.stdout} ${r.stderr}`);
  assert.equal(JSON.parse(r.stdout).action, 'block');
  assert.match(JSON.parse(r.stdout).message, /separate approvals|BLOCKED/);

  // Hard bans remain hard-blocked (action=block, exit=2) even when interactive Hermes can ask
  const hermesHardBlockCases = [
    ['gateway restart without override', { tool_name: 'terminal', args: { command: 'hermes gateway restart' } }],
    ['git push --force', { tool_name: 'terminal', args: { command: 'git push --force origin feat' } }],
    ['git push origin main', { tool_name: 'terminal', args: { command: 'git push origin main' } }],
    ['ward merge without override', { tool_name: 'terminal', cwd: 'D:/Repos/Ward-Flow', args: { command: 'gh pr merge 12 --squash -R BigSimmo/Ward-Flow' } }],
    ['tripwire accept', { tool_name: 'terminal', args: { command: 'powershell -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 -Accept' } }],
    ['wa health mail', { tool_name: 'terminal', args: { command: 'gmail mutate send --to doc@health.wa.gov.au --body hi' } }],
    ['outlook_send omitted store', { tool_name: 'mcp__outlook-local__outlook_send', tool_input: { to: ['user@example.com'], subject: 'hi', body: 'test' } }],
    ['ward supabase migration', { tool_name: 'mcp__supabase__apply_migration', tool_input: { project_id: 'zakzoemeedfepxcstsou', query: 'select 1' } }],
    ['github push_files to main', { tool_name: 'mcp__github__push_files', tool_input: { branch: 'main', files: [] } }],
    ['write_file secrets', { tool_name: 'write_file', args: { path: 'D:\\secrets\\test.env' } }],
    ['write_file guard', { tool_name: 'write_file', args: { path: join(HOME, 'ai-rules', 'guard-tripwire.ps1') } }],
    ['cdp 9222', { tool_name: 'terminal', args: { command: 'chrome.exe --remote-debugging-port=9222' } }],
  ];
  for (const [label, payload] of hermesHardBlockCases) {
    r = run('hermes', payload, hermesInteractiveEnv);
    assert.equal(r.status, 2, `${label} interactive hard block status`);
    assert.equal(JSON.parse(r.stdout).action, 'block', `${label} interactive hard block action`);
  }

  // HB-03: non-browser MCP servers (external-agents, edge-hub, context7, deepwiki, sentry, hermes) exempt from browser URL origin check
  for (const srv of ['external-agents', 'edge-hub', 'context7', 'deepwiki', 'sentry', 'hermes']) {
    r = run('hermes', { tool_name: `mcp__${srv}__read_url`, tool_input: { url: 'https://health.wa.gov.au/docs' } }, hermesInteractiveEnv);
    assert.equal(r.status, 0, `${srv} non-browser MCP exempt status: ${r.stdout} ${r.stderr}`);
    assert.equal(r.stdout.trim(), '', `${srv} non-browser MCP exempt stdout`);
  }

  // Derive MCP operation suffix when ServerName is supplied without ToolName.
  r = run('antigravity', { tool_name: 'mcp_supermemory_delete_document', tool_input: { ServerName: 'supermemory', Arguments: { id: 'doc-1' } } });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).decision, 'ask');

  r = run('antigravity', '{bad json');
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  // Resolve junctions before classifying their real targets on Windows.
  if (process.platform === 'win32') {
    const guardDir = join(HOME, '.claude', 'hooks');
    mkdirSync(guardDir, { recursive: true });
    const junc = join(tmp, 'guard-alias');
    symlinkSync(guardDir, junc, 'junction');
    r = run('antigravity', { toolCall: { name: 'write_file', args: { Path: join(junc, 'escape.txt') } } });
    assert.equal(r.status, 2);
    assert.equal(JSON.parse(r.stdout).decision, 'deny');
  }

  const log = readFileSync(logPath, 'utf8');
  assert.match(log, /antigravity.*ask/);
  assert.match(log, /grok.*refuse/);
  assert.match(log, /hermes.*ask/);
  assert.match(log, /hermes.*refuse/);
  console.log('PASS shared-guard-adapter fixtures');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
