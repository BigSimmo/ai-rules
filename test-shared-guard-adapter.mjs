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

function run(host, payload) {
  return spawnSync(NODE, [ADAPTER, host], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, HOME, USERPROFILE: HOME, SHARED_GUARD_LOG: logPath },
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

  r = run('hermes', { tool_name: 'terminal', args: { command: 'echo hi > C:\\Users\\joshs\\ai-rules\\protect-ward-flow.mjs' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).action, 'block');

  r = run('hermes', { tool_name: 'terminal', args: { command: 'hermes gateway restart' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).action, 'block');

  // Derive MCP operation suffix when ServerName is supplied without ToolName.
  r = run('antigravity', { tool_name: 'mcp_supermemory_delete_document', tool_input: { ServerName: 'supermemory', Arguments: { id: 'doc-1' } } });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).decision, 'ask');

  r = run('hermes', { tool_name: 'mcp_supermemory_delete_document', tool_input: { ServerName: 'supermemory', Arguments: { id: 'doc-1' } } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).action, 'block');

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

  // O2: Antigravity enforces Ward Flow Supabase/Railway MCP isolation without slowing non-Ward projects.
  const wardRepo = join(tmp, 'ward-flow-synthetic');
  mkdirSync(wardRepo, { recursive: true });
  spawnSync('git', ['init', '-q', wardRepo], { encoding: 'utf8' });
  spawnSync('git', ['-C', wardRepo, 'remote', 'add', 'origin', 'https://github.com/BigSimmo/Ward-Flow.git'], { encoding: 'utf8' });

  r = run('antigravity', {
    tool_name: 'mcp_supabase_execute_sql',
    tool_input: { ServerName: 'supabase', ToolName: 'execute_sql', Arguments: { project_id: 'zakzoemeedfepxcstsou', query: 'select 1' } },
    cwd: tmp,
  });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', {
    tool_name: 'mcp_supabase_list_tables',
    tool_input: { ServerName: 'supabase', ToolName: 'list_tables', Arguments: {} },
    cwd: wardRepo,
  });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', {
    tool_name: 'mcp__12005555-6729-45da-92ca-8f263eb3efc8__redeploy',
    tool_input: {},
    cwd: wardRepo,
  });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', {
    tool_name: 'mcp_supabase_list_tables',
    tool_input: { ServerName: 'supabase', ToolName: 'list_tables', Arguments: { project_id: 'sjrfecxgysukkwxsowpy' } },
    cwd: tmp,
  });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(r.stdout.trim(), '');

  // O2 scope: the Ward isolation branch is Antigravity-only. Other hosts must behave exactly as they did on main
  // (these Ward-repo MCP calls are not blocked by this branch); if another host gains its own Ward MCP guard later,
  // update this expectation deliberately.
  for (const host of ['grok', 'openclaw', 'gemini', 'copilot', 'hermes']) {
    for (const [tool_name, tool_input] of [
      ['mcp_supabase_list_tables', { ServerName: 'supabase', ToolName: 'list_tables', Arguments: {} }],
      ['mcp__12005555-6729-45da-92ca-8f263eb3efc8__redeploy', {}],
    ]) {
      r = run(host, { tool_name, tool_input, cwd: wardRepo });
      assert.equal(r.status, 0, `${host} ${tool_name}: ${r.stderr}`);
      assert.doesNotMatch(r.stdout, /deny|block/i, `${host} ${tool_name} must not be affected by the Antigravity-only O2 branch`);
    }
    // A non-Ward project from a non-Ward cwd still passes on every host.
    r = run(host, {
      tool_name: 'mcp_supabase_list_tables',
      tool_input: { ServerName: 'supabase', ToolName: 'list_tables', Arguments: { project_id: 'sjrfecxgysukkwxsowpy' } },
      cwd: tmp,
    });
    assert.equal(r.status, 0, `${host}: ${r.stderr}`);
    assert.doesNotMatch(r.stdout, /deny|block/i, `${host} non-Ward call from a non-Ward cwd must pass`);
    // Existing main-level protection for a Ward project id is unchanged on every host.
    r = run(host, {
      tool_name: 'mcp_supabase_execute_sql',
      tool_input: { ServerName: 'supabase', ToolName: 'execute_sql', Arguments: { project_id: 'zakzoemeedfepxcstsou', query: 'select 1' } },
      cwd: tmp,
    });
    assert.match(r.stdout, /deny|block/i, `${host} keeps its main-level Ward project-id block`);
  }

  // File tools beyond the common names are covered too: patch, apply_patch, str_replace, append_file, insert, delete, move and copy.
  {
    const secret = 'D:/secrets/synthetic.env';
    const ok = `${HOME.replaceAll('\\', '/')}/notes/plain.txt`;
    for (const [tool, args] of [
      ['patch', { path: secret, old_string: 'a', new_string: 'b' }],
      ['str_replace', { path: secret, old_str: 'a', new_str: 'b' }],
      ['str_replace_based_edit_tool', { command_name: 'x', path: secret }],
      ['append_file', { path: secret, content: 'x' }],
      ['file_write', { path: secret, content: 'x' }],
      ['write_text_file', { file_path: secret, content: 'x' }],
      ['insert', { path: secret, line: 1, text: 'x' }],
      ['create', { path: secret, file_text: 'x' }],
      ['delete_file', { path: secret }],
      ['remove_file', { path: secret }],
      ['move_file', { source: ok, destination: secret }],
      ['move_file', { source: secret, destination: ok }],
      ['rename_file', { old_path: secret, new_path: ok }],
      ['copy_file', { source: ok, destination: secret }],
      ['apply_patch', { input: `*** Begin Patch\n*** Update File: ${ok}\n@@\n-a\n+b\n*** Update File: ${secret}\n@@\n-a\n+b\n*** End Patch` }],
      ['apply_patch', { input: `*** Begin Patch\n*** Add File: ${secret}\n+x\n*** End Patch` }],
      ['apply_patch', { input: `*** Begin Patch\n*** Update File: ${ok}\n*** Move to: ${secret}\n@@\n-a\n+b\n*** End Patch` }],
      ['patch', { patch: `--- a/x\n+++ b/${secret}\n@@ -1 +1 @@\n-a\n+b\n` }],
      ['mcp__files__apply_patch', { input: `*** Begin Patch\n*** Delete File: ${secret}\n*** End Patch` }],
    ]) {
      r = run('hermes', { tool_name: tool, args });
      assert.equal(r.status, 2, `${tool} on a protected path must be denied: ${JSON.stringify(args).slice(0, 80)} -> ${r.stdout}`);
    }
    for (const [tool, args] of [
      ['patch', { path: ok, old_string: 'a', new_string: 'b' }],
      ['apply_patch', { input: `*** Begin Patch\n*** Update File: ${ok}\n@@\n-a\n+b\n*** End Patch` }],
      ['str_replace', { path: ok, old_str: 'a', new_str: 'b' }],
      ['append_file', { path: ok, content: 'x' }],
      ['move_file', { source: ok, destination: `${ok}.old` }],
      ['copy_file', { source: secret, destination: ok }],
    ]) {
      r = run('hermes', { tool_name: tool, args });
      if (tool === 'copy_file') { assert.equal(r.status, 2, 'copy_file naming a protected source is refused (every named path is checked)'); continue; }
      assert.equal(r.status, 0, `${tool} on an ordinary path must pass: ${r.stdout}`);
    }
  }

  const log = readFileSync(logPath, 'utf8');
  assert.match(log, /antigravity.*ask/);
  assert.match(log, /grok.*refuse/);
  assert.match(log, /hermes.*refuse/);
  console.log('PASS shared-guard-adapter fixtures');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
