import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { backupsWriteBlockReason, guardPathOverride, shellWriteLeaseTargets } from './shared-guard-adapter.mjs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

// Josh, 19 Dec 2026 09:55 AWST: these cases exercise the pre-19-Dec merge and production checks, kept as HARDSTOPS_STRICT=1
// (the one-step undo). test-full-autonomy-guards.mjs checks the new defaults.
process.env.HARDSTOPS_STRICT = '1';
const NODE = process.execPath;
const ADAPTER = fileURLToPath(new URL('./shared-guard-adapter.mjs', import.meta.url));
// Do not canonicalize the fixture home here: the adapter should match the target's
// normalized identity itself even when the runner reports an aliased temp path.
const tmp = mkdtempSync(join(tmpdir(), 'sga-test-'));
const logPath = join(tmp, 'test.log');
const HOME = process.platform === 'win32' ? join(tmp, 'home') : 'C:/Users/fixture-agent';
if (process.platform === 'win32') mkdirSync(HOME);

function run(host, payload, extraEnv = {}) {
  const r = spawnSync(NODE, [ADAPTER, host], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, HOME, USERPROFILE: HOME, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logPath, ...extraEnv },
  });
  // Antigravity fails OPEN on a non-zero hook exit, so the adapter denies there with stdout {"decision":"deny"} and
  // exit 0 (9 Dec 2026). Tests below treat that as the deny status 2 the other hosts use.
  if (host === 'antigravity') {
    r.rawStatus = r.status;
    if (r.status === 0 && /"decision"\s*:\s*"deny"/.test(r.stdout || '')) r.status = 2;
  }
  return r;
}

try {
  {
    // The gateway guard was deleted (Josh, 19 Dec 2026), so the deny case uses a push to main.
    const d = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'git push origin main' } });
    assert.equal(d.rawStatus, 0, 'antigravity deny must exit 0 (non-zero fails open)');
    assert.match(d.stdout, /"decision":"deny"/);
  }
  let r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'git status' } });
  assert.equal(r.status, 0);
  assert.equal(r.stdout.trim(), '');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: `echo hi > "${join(HOME, 'ai-rules', 'protect-ward-flow.mjs')}"` } });
  assert.equal(r.status, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).decision, 'ask');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 ' + '-Accept' } });
  assert.equal(r.status, 2);
  assert.equal(JSON.parse(r.stdout).decision, 'deny');

  r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'git push origin main' } });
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

  // Check path and filesystem rules without creating a file in the real backup tree.
  {
    const base = 'C:/Users/joshs/Backups';
    const task = base + '/claude-work/synthetic-task';
    const inspect = file => {
      if (file === task + '/existing.txt') return { isSymbolicLink: () => false, isDirectory: () => false };
      if (file === task + '/link' || file === task + '/dangling.txt') return { isSymbolicLink: () => true };
      throw Object.assign(new Error('absent'), { code: 'ENOENT' });
    };
    assert.equal(backupsWriteBlockReason(task + '/notes/new.md', { create: true, inspect }), null);
    for (const target of [
      task, task + '/existing.txt', task + '/link/new.txt', task + '/dangling.txt', task + '/NUL.txt',
      task + '/new.txt:stream', task + '/secrets/new.txt', task + '/tripwire/new.txt', task + '/save-point-old/new.txt',
      base + '/claude-work/agent-estate/new.txt', base + '/claude-work/save-point-old/new.txt',
      base + '/claude-work/new.txt', base + '/other/new.txt', 'D:/Backups/claude-work/synthetic-task/new.txt',
    ]) assert.match(backupsWriteBlockReason(target, { create: true, inspect }), /protected backup storage/, target);
    assert.ok(backupsWriteBlockReason(task + '/missing.txt', { inspect }), 'delete or edit is not creation');
    assert.ok(backupsWriteBlockReason(task + '/missing.txt', {
      create: true, inspect: () => { throw Object.assign(new Error('denied'), { code: 'EACCES' }); },
    }));
    for (const scope of ['lanes', 'claims']) {
      assert.equal(backupsWriteBlockReason(base + '/claude-work/agent-estate/' + scope + '/record.json'), null);
    }
    // This only invokes the guard. The file tool itself is never executed.
    const freshTarget = base + `/claude-work/sga-fixture-${process.pid}-${Date.now()}/new.txt`;
    r = run('antigravity', { toolCall: { name: 'write_file', args: { Path: freshTarget } } });
    assert.equal(r.status, 0, r.stderr);
    assert.equal(r.stdout.trim(), '');
    for (const [name, target] of [
      ['write_file', 'D:/Backups/claude-work/synthetic-task/new.txt'],
      ['edit_file', task + '/new.txt'],
      ['delete_file', task + '/new.txt'],
    ]) {
      r = run('antigravity', { toolCall: { name, args: { Path: target } } });
      assert.equal(r.status, 2, name);
    }
  }

  {
    const critical = 'C:/synthetic/AppData/Local/hermes/bin/example.py';
    const otherCritical = 'C:/synthetic/AppData/Local/hermes/bin/other.py';
    const cwd = 'C:/synthetic';
    for (const shell of ['powershell', 'bash']) {
      assert.deepEqual(shellWriteLeaseTargets('cp "' + critical + '" ordinary.txt', cwd, [shell]), []);
      assert.deepEqual(shellWriteLeaseTargets('cp "' + critical + '" "' + otherCritical + '"', cwd, [shell]), [otherCritical]);
      assert.deepEqual(shellWriteLeaseTargets('cat "' + critical + '"; cp ordinary.txt ordinary-copy.txt', cwd, [shell]), []);
      assert.deepEqual(shellWriteLeaseTargets('cat "' + critical + '" > "' + otherCritical + '"', cwd, [shell]), [otherCritical]);
    }
    assert.deepEqual(shellWriteLeaseTargets('Copy-Item -LiteralPath "' + critical + '" -Destination "' + otherCritical + '"', cwd, ['powershell']), [otherCritical]);
    assert.deepEqual(shellWriteLeaseTargets('cp --target-directory ordinary "' + critical + '"', cwd, ['bash']), []);
    for (const mode of ["'w'", "mode='w'", "mode='a'", "mode='r+'"]) {
      assert.deepEqual(shellWriteLeaseTargets(`python -c "open('${critical}', ${mode}).write('fixture')"`, cwd, ['powershell']), [critical]);
    }
    assert.deepEqual(shellWriteLeaseTargets(`python -c "print(open('${critical}', mode='r').read())"`, cwd, ['powershell']), []);
    assert.deepEqual(shellWriteLeaseTargets(`bash -c 'cp "${critical}" "${otherCritical}"'`, cwd, ['bash']), [otherCritical]);
    assert.deepEqual(shellWriteLeaseTargets(`timeout 5s bash -c 'cp "${critical}" "${otherCritical}"'`, cwd, ['bash']), [otherCritical]);
    assert.deepEqual(shellWriteLeaseTargets(`timeout 5s bash -c 'cat "${critical}"'`, cwd, ['bash']), []);
  }

  for (const blockedPath of [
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
  // Interactive = explicit opt-in + Hermes' own interactive flag + approvals.mode manual in the active config.
  const hermesHomeWith = (name, yaml) => {
    const dir = join(tmp, name);
    mkdirSync(dir);
    if (yaml !== null) writeFileSync(join(dir, 'config.yaml'), yaml);
    return dir;
  };
  const HOME_FALLBACK_BASE = join(tmp, 'fallback-home');
  mkdirSync(HOME_FALLBACK_BASE);
  const manualHome = hermesHomeWith('hermes-manual', '# profile\napprovals:\n  mode: manual\n  cron_mode: deny\nother: 1\n');
  // The launcher's attestation names the Hermes process (here this test process, the hook's parent) and a nonce.
  const nonce = 'launcher-nonce-0123456789abcdef';
  const attestWith = (name, doc) => { const f = join(tmp, name); writeFileSync(f, JSON.stringify(doc)); return f; };
  const attestOk = attestWith('attest-ok.json', { pid: process.pid, nonce });
  const hermesInteractiveEnv = { HERMES_HOME: manualHome, HERMES_GUARD_INTERACTIVE_ASK: nonce, SHARED_GUARD_INTERACTIVE_ATTEST: attestOk, HERMES_INTERACTIVE: '1', HERMES_HEADLESS_NO_ASK: '0' };
  const hermesHeadlessEnv = { HERMES_HEADLESS_NO_ASK: '1' };

  const hermesApproveCases = [
    ['shell write to guard file', { tool_name: 'terminal', args: { command: 'echo hi > C:\\Users\\joshs\\ai-rules\\protect-ward-flow.mjs' } }, 'shared-guard:guard-file', true],
    ['supermemory delete', { tool_name: 'mcp_supermemory_delete_document', tool_input: { ServerName: 'supermemory', Arguments: { id: 'doc-1' } } }, 'shared-guard:memory:supermemory:delete_document', true],
    ['paperclip key change', { tool_name: 'mcp__paperclip__paperclipApiRequest', tool_input: { method: 'POST', path: '/api/keys' } }, 'shared-guard:mcp:paperclip:paperclipapirequest', true],
    // Josh, 10 Dec 2026: a production Railway redeploy is now refused outright while no signed prod window is open (see test-estate-hardening.mjs),
    // so this approve-key case uses another vital MCP ask (GitHub delete_repository) instead.
    // Josh, 13 Dec 2026 (batch A): delete_branch on a non-main branch is allowed now; delete_repository still asks.
    ['github delete_repository', { tool_name: 'mcp__github__delete_repository', tool_input: { owner: 'o', repo: 'r' } }, 'shared-guard:mcp:github:delete_repository', true],
    ['1password MCP', { tool_name: 'mcp__1password__get_item', tool_input: { item: 'demo' } }, 'shared-guard:browser-or-1password', true],
    ['WARD_ALLOW_PUSH merge', { tool_name: 'terminal', cwd: 'D:/Repos/Ward-Flow', args: { command: 'WARD_ALLOW_PUSH=1 gh pr merge 12 --squash' } }, 'shared-guard:ward-boundary', true],
    ['CLAUDE_ALLOW_PROTECTED_DELETE override', { tool_name: 'terminal', args: { command: 'CLAUDE_ALLOW_PROTECTED_DELETE=1 rm -rf C:/Users/joshs/Backups/claude-work/old-task' } }, 'shared-guard:protected-delete', true],
  ];
  const keysSeen = new Set();
  for (const [label, payload, expectedRuleKey, vital] of hermesApproveCases) {
    r = run('hermes', payload, hermesInteractiveEnv);
    assert.equal(r.status, 0, `${label} interactive stderr=${r.stderr}`);
    const body = JSON.parse(r.stdout);
    assert.equal(body.action, 'approve', `${label} action`);
    assert.equal(typeof body.message, 'string', `${label} message`);
    // The key is per operation: the base key plus a digest of this exact tool and command.
    assert.match(body.rule_key, new RegExp(`^${expectedRuleKey.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}:[0-9a-f]{12}$`), `${label} rule_key`);
    keysSeen.add(body.rule_key);

    r = run('hermes', payload, hermesHeadlessEnv);
    if (vital) {
      assert.equal(r.status, 2, `${label} headless status`);
      assert.equal(JSON.parse(r.stdout).action, 'block', `${label} headless block`);
    } else {
      // G20: non-vital MCP asks open+alert in headless mode
      assert.equal(r.status, 0, `${label} headless non-vital open+alert stderr=${r.stderr}`);
      assert.match(r.stderr, /GUARD-ALERT/, `${label} headless non-vital alert`);
    }
  }

  // Every non-interactive or unconfirmed context must deny (exit 2, block), never hand the call to the human gate.
  const gated = { tool_name: 'terminal', args: { command: 'CLAUDE_ALLOW_PROTECTED_DELETE=1 rm -rf C:/Users/joshs/Backups/claude-work/old-task' } };
  const wardMerge = { tool_name: 'terminal', cwd: 'D:/Repos/Ward-Flow', args: { command: 'WARD_ALLOW_PUSH=1 gh pr merge 12 --squash -R BigSimmo/Ward-Flow' } };
  const onePassword = { tool_name: 'mcp__1password__get_item', tool_input: { item: 'demo' } };
  const emptyBin = join(tmp, 'empty-bin');
  mkdirSync(emptyBin);
  const smartEnv = { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-smart', 'approvals:\n  mode: smart\n') };
  r = run('hermes', gated, smartEnv);
  assert.equal(r.status, 0, r.stderr);
  assert.equal(JSON.parse(r.stdout).action, 'approve');
  const deniedContexts = [
    ['smart mode is still headless in cron', { ...smartEnv, HERMES_CRON_SESSION: '1' }],
    ['headless flag', { ...hermesInteractiveEnv, HERMES_HEADLESS_NO_ASK: '1' }],
    ['cron', { ...hermesInteractiveEnv, HERMES_CRON_SESSION: '1' }],
    ['single-query -q', { ...hermesInteractiveEnv, HERMES_SINGLE_QUERY_SESSION: '1' }],
    ['unattended gateway', { ...hermesInteractiveEnv, HERMES_GATEWAY_SESSION: '1' }],
    ['unattended platform', { ...hermesInteractiveEnv, HERMES_SESSION_PLATFORM: 'webhook' }],
    ['gateway exec-ask', { ...hermesInteractiveEnv, HERMES_EXEC_ASK: '1' }],
    ['yolo mode', { ...hermesInteractiveEnv, HERMES_YOLO_MODE: '1' }],
    ['approvals off', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-off', 'approvals:\n  mode: "off"\n') }],
    ['approvals mode unset', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-nomode', 'approvals:\n  cron_mode: deny\n') }],
    ['no approvals block', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-noblock', 'model: x\n') }],
    ['config missing', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-noconfig', null) }],
    ['no explicit opt-in', { ...hermesInteractiveEnv, HERMES_GUARD_INTERACTIVE_ASK: '' }],
    ['opt-in is just 1, not a launcher nonce', { ...hermesInteractiveEnv, HERMES_GUARD_INTERACTIVE_ASK: '1' }],
    ['nonce does not match the attestation', { ...hermesInteractiveEnv, HERMES_GUARD_INTERACTIVE_ASK: 'another-nonce-0123456789abcdef' }],
    ['inherited by a nested hermes (attestation names another pid)', { ...hermesInteractiveEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-other.json', { pid: process.pid + 1, nonce }) }],
    ['attestation pid is not a pid', { ...hermesInteractiveEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-bad.json', { pid: 'x', nonce }) }],
    ['attestation expired', { ...hermesInteractiveEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-old.json', { pid: process.pid, nonce, expires_at: '2000-01-01T00:00:00Z' }) }],
    ['attestation missing', { ...hermesInteractiveEnv, SHARED_GUARD_INTERACTIVE_ATTEST: join(tmp, 'no-such-attest.json') }],
    ['opt-in off', { ...hermesInteractiveEnv, HERMES_GUARD_INTERACTIVE_ASK: '0' }],
    ['Hermes interactive flag missing', { ...hermesInteractiveEnv, HERMES_INTERACTIVE: '' }],
    ['duplicate approvals key', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-dupkey', 'approvals:\n  mode: manual\napprovals:\n  mode: off\n') }],
    ['duplicate mode key', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-dupmode', 'approvals:\n  mode: manual\n  mode: off\n') }],
    ['mode only under cron', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-cronmode', 'approvals:\n  cron:\n    mode: manual\n') }],
    ['cron mode manual then real off', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-cronthenoff', 'approvals:\n  cron:\n    mode: manual\n  mode: off\n') }],
    ['flow-style off', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-flowoff', 'approvals: {mode: off}\n') }],
    ['decoy in a block scalar, real off', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-decoy', 'notes: |\n  approvals:\n    mode: manual\napprovals:\n  mode: off\n') }],
    ['anchor and alias', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-alias', 'x: &a\n  mode: manual\napprovals: *a\n') }],
    ['two yaml documents', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-twodocs', 'approvals:\n  mode: manual\n---\napprovals:\n  mode: manual\n') }],
    ['unknown mode value', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-weird', 'approvals:\n  mode: manual-ish\n') }],
    ['mode is not a string', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-bool', 'approvals:\n  mode: true\n') }],
    ['malformed yaml', { ...hermesInteractiveEnv, HERMES_HOME: hermesHomeWith('hermes-broken', 'approvals: [\n') }],
    // PyYAML missing at runtime: no Python on PATH can read the config, so the mode is unknown and asks stay off.
    ['PyYAML unavailable (no usable python)', { ...hermesInteractiveEnv, SHARED_GUARD_YAML_PYTHON: join(tmp, 'no-such-python'), PATH: emptyBin, Path: emptyBin }],
    ['no signal at all', { HERMES_HOME: manualHome, HERMES_GUARD_INTERACTIVE_ASK: '', HERMES_INTERACTIVE: '', HERMES_HEADLESS_NO_ASK: '' }],
  ];
  for (const [label, env] of deniedContexts) {
    for (const [what, payload] of [['gated shell', gated], ['ward merge', wardMerge], ['1password', onePassword]]) {
      r = run('hermes', payload, env);
      assert.equal(r.status, 2, `${label}: ${what} must be denied, got ${r.stdout}`);
      assert.equal(JSON.parse(r.stdout).action, 'block', `${label}: ${what} action`);
    }
  }
  // Tool-hook interactive asks never fire for a gateway session arriving over Telegram or SMS (verified Telegram owner
  // approvals go through channel_approval.py, JOSA-993); only the terminal asks here. All ids below are obvious fakes.
  const TG = 'FAKE-TG-CHAT-0001';
  const SMS = '+15550100001';
  const allowFile = (name, body) => { const f = join(tmp, name); writeFileSync(f, typeof body === 'string' ? body : JSON.stringify(body)); return f; };
  const allowOk = allowFile('allow-ok.json', { version: 1, telegram: { chat_ids: [TG] }, sms: { numbers: [SMS] } });
  const gwEnv = { HERMES_HOME: manualHome, HERMES_GUARD_INTERACTIVE_ASK: nonce, SHARED_GUARD_INTERACTIVE_ATTEST: attestOk, SHARED_GUARD_ASK_ALLOWLIST: allowOk, HERMES_GATEWAY_SESSION: '1', HERMES_HEADLESS_NO_ASK: '0' };
  const withOrigin = (origin, tool = gated, extra = {}) => ({ ...tool, extra: { kanban_task_id: null, ...(origin ? { session_origin: origin } : {}), ...extra } });
  const tgDm = { platform: 'telegram', chat_type: 'dm', chat_id: TG, user_id: TG };
  const smsDm = { platform: 'sms', chat_type: 'dm', chat_id: SMS, user_id: SMS };
  const remoteAsks = (label, payload, env) => {
    r = run('hermes', payload, env);
    assert.equal(r.status, 0, `${label}: should ask, got ${r.status} ${r.stdout} ${r.stderr}`);
    assert.equal(JSON.parse(r.stdout).action, 'approve', `${label}: action`);
  };
  const remoteDenies = (label, payload, env) => {
    r = run('hermes', payload, env);
    assert.equal(r.status, 2, `${label}: must deny, got ${r.status} ${r.stdout}`);
    assert.equal(JSON.parse(r.stdout).action, 'block', `${label}: action`);
  };
  // The terminal still asks; gateway Telegram/SMS hook asks stay denied (approvals use channel_approval.py).
  remoteAsks('terminal', gated, hermesInteractiveEnv);
  remoteDenies('own telegram DM', withOrigin(tgDm), gwEnv);
  remoteDenies('own telegram DM, as the gateway sets it', withOrigin(tgDm), { ...gwEnv, HERMES_EXEC_ASK: '1', HERMES_GATEWAY_SESSION: '1' });
  remoteDenies('CLI and gateway share one attestation file', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-list.json', { version: 1, sessions: [{ pid: process.pid + 1, nonce: 'other-nonce-0123456789abcdef' }, { pid: process.pid, nonce, expires_at: '2999-01-01T00:00:00Z' }] }) });
  remoteDenies('list attestation without our pid', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-list2.json', { version: 1, sessions: [{ pid: process.pid + 1, nonce }] }) });
  remoteDenies('list attestation, expired entry', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-list3.json', { version: 1, sessions: [{ pid: process.pid, nonce, expires_at: '2000-01-01T00:00:00Z' }] }) });
  remoteDenies('list attestation, wrong nonce', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-list4.json', { version: 1, sessions: [{ pid: process.pid, nonce: 'someone-elses-nonce-0123456789' }] }) });
  remoteDenies('own sms', withOrigin(smsDm), gwEnv);
  remoteDenies('own telegram DM, env platform agrees', withOrigin(tgDm), { ...gwEnv, HERMES_SESSION_PLATFORM: 'telegram' });
  for (const [what, tool] of [['ward merge', wardMerge], ['1password', onePassword]]) remoteDenies(`telegram ${what}`, withOrigin(tgDm, tool), gwEnv);
  const smartGateway = { ...gwEnv, HERMES_HOME: smartEnv.HERMES_HOME };
  remoteDenies('smart mode Telegram', withOrigin(tgDm), smartGateway);
  remoteDenies('smart mode SMS', withOrigin(smsDm), smartGateway);
  remoteDenies('smart mode incorrect nonce', withOrigin(tgDm), { ...smartGateway, HERMES_GUARD_INTERACTIVE_ASK: 'wrong-nonce-0123456789' });
  // Everything else denies.
  const deniedRemote = [
    ['another telegram chat', withOrigin({ ...tgDm, chat_id: 'FAKE-TG-CHAT-9999', user_id: 'FAKE-TG-CHAT-9999' }), gwEnv],
    ['right chat, wrong sender', withOrigin({ ...tgDm, user_id: 'FAKE-TG-USER-2' }), gwEnv],
    ['group chat with the right ids', withOrigin({ ...tgDm, chat_type: 'group' }), gwEnv],
    ['supergroup', withOrigin({ ...tgDm, chat_type: 'supergroup' }), gwEnv],
    ['another phone number', withOrigin({ ...smsDm, chat_id: '+15550100999', user_id: '+15550100999' }), gwEnv],
    ['sms id used as a telegram chat', withOrigin({ ...tgDm, chat_id: SMS, user_id: SMS }), gwEnv],
    ['telegram id used as an sms number', withOrigin({ ...smsDm, chat_id: TG, user_id: TG }), gwEnv],
    ['platform mismatch with env', withOrigin(tgDm), { ...gwEnv, HERMES_SESSION_PLATFORM: 'sms' }],
    ['other platforms', withOrigin({ ...tgDm, platform: 'discord' }), gwEnv],
    ['api_server run', withOrigin({ ...tgDm, platform: 'api_server' }), gwEnv],
    ['no origin in the payload', withOrigin(null), gwEnv],
    ['origin in the tool args only', { ...gated, args: { ...gated.args, session_origin: tgDm, platform: 'telegram', chat_id: TG } }, gwEnv],
    ['origin in env only', gated, { ...gwEnv, HERMES_SESSION_PLATFORM: 'telegram', HERMES_SESSION_CHAT_ID: TG, HERMES_SESSION_USER_ID: TG, HERMES_SESSION_CHAT_TYPE: 'dm' }],
    ['kanban task', withOrigin(tgDm, gated, { kanban_task_id: 'task-1' }), gwEnv],
    ['cron', withOrigin(tgDm), { ...gwEnv, HERMES_CRON_SESSION: '1' }],
    ['yolo', withOrigin(tgDm), { ...gwEnv, HERMES_YOLO_MODE: '1' }],
    ['headless flag', withOrigin(tgDm), { ...gwEnv, HERMES_HEADLESS_NO_ASK: '1' }],
    ['no nonce', withOrigin(tgDm), { ...gwEnv, HERMES_GUARD_INTERACTIVE_ASK: '' }],
    ['attestation for another pid', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_INTERACTIVE_ATTEST: attestWith('attest-other2.json', { pid: process.pid + 1, nonce }) }],
    ['attestation missing', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_INTERACTIVE_ATTEST: join(tmp, 'no-such-attest2.json') }],
    ['allowlist missing', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: join(tmp, 'no-such-allow.json') }],
    ['allowlist malformed', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-bad.json', '{"version":1,') }],
    ['allowlist not an object', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-arr.json', [TG]) }],
    ['allowlist duplicate telegram key', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-dup.json', `{"version":1,"telegram":{"chat_ids":["x"]},"telegram":{"chat_ids":["${TG}"]}}`) }],
    ['allowlist duplicate inner key', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-dup2.json', `{"version":1,"telegram":{"chat_ids":["x"],"chat_ids":["${TG}"]}}`) }],
    ['allowlist unknown key', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-extra.json', { version: 1, telegram: { chat_ids: [TG] }, everyone: true }) }],
    ['allowlist wrong version', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-v2.json', { version: 2, telegram: { chat_ids: [TG] } }) }],
    ['allowlist non-string id', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-num.json', { version: 1, telegram: { chat_ids: [12345] } }) }],
    ['allowlist empty', withOrigin(tgDm), { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowFile('allow-empty.json', { version: 1 }) }],
    ['attestation without an allowlist match', withOrigin({ ...tgDm, chat_id: 'FAKE-TG-CHAT-5555', user_id: 'FAKE-TG-CHAT-5555' }), gwEnv],
  ];
  for (const [label, payload, env] of deniedRemote) {
    for (const [what, tool] of [['gated shell', payload], ['ward merge', { ...payload, ...wardMerge, extra: payload.extra }], ['1password', { ...payload, ...onePassword, extra: payload.extra }]]) {
      remoteDenies(`${label} / ${what}`, tool, env);
    }
  }
  // The allowlist and attestation are guard state: neither tool nor shell may write them.
  for (const f of ['C:/Users/fixture-agent/AppData/Local/hermes/run/ask-allowlist.json', 'ask-allowlist.json', allowOk, attestOk]) {
    remoteDenies(`write_file ${f}`, { tool_name: 'write_file', args: { path: f, content: '{}' } }, { SHARED_GUARD_ASK_ALLOWLIST: allowOk, SHARED_GUARD_INTERACTIVE_ATTEST: attestOk });
    for (const c of [`echo {} > ${f}`, `Set-Content -Path ${f} -Value x`, `cp other.json ${f}`, `rm ${f}`, `printf x | tee ${f}`]) {
      remoteDenies(c, { tool_name: 'terminal', args: { command: c } }, gwEnv);
    }
    r = run('hermes', { tool_name: 'terminal', args: { command: `cat ${f}` } }, { ...gwEnv, SHARED_GUARD_ASK_ALLOWLIST: allowOk, SHARED_GUARD_INTERACTIVE_ATTEST: attestOk });
    assert.equal(r.status, 0, `reading ${f} must pass`);
  }

  // HERMES_HOME with no config.yaml never falls back to another config, even a manual one in ~/.hermes.
  mkdirSync(join(HOME_FALLBACK_BASE, '.hermes'), { recursive: true });
  writeFileSync(join(HOME_FALLBACK_BASE, '.hermes', 'config.yaml'), 'approvals:\n  mode: manual\n');
  r = run('hermes', gated, { ...hermesInteractiveEnv, HOME: HOME_FALLBACK_BASE, USERPROFILE: HOME_FALLBACK_BASE, HERMES_HOME: hermesHomeWith('hermes-empty-home', null) });
  assert.equal(r.status, 2, 'empty HERMES_HOME must not fall back to ~/.hermes');
  // A kanban worker run is never interactive even when the environment says so.
  r = run('hermes', { ...gated, extra: { kanban_task_id: 'task-1' } }, hermesInteractiveEnv);
  assert.equal(r.status, 2, 'kanban worker run must be denied');
  assert.equal(JSON.parse(r.stdout).action, 'block');
  // The positive path still asks, so the matrix above is not denying everything by accident.
  r = run('hermes', gated, hermesInteractiveEnv);
  assert.equal(r.status, 0);
  assert.equal(JSON.parse(r.stdout).action, 'approve');
  // Hard bans stay blocked in every context, interactive included.
  for (const env of [hermesInteractiveEnv, ...deniedContexts.map(([, e]) => e)]) {
    r = run('hermes', { tool_name: 'terminal', args: { command: 'git push --force origin feat' } }, env);
    assert.equal(r.status, 2);
    assert.equal(JSON.parse(r.stdout).action, 'block');
  }
  // Other hosts are unchanged by the Hermes signals.
  r = run('antigravity', { tool_name: 'mcp_supermemory_delete_document', tool_input: { ServerName: 'supermemory', Arguments: { id: 'doc-1' } } }, { HERMES_HEADLESS_NO_ASK: '0' });
  assert.equal(JSON.parse(r.stdout).decision, 'ask');
  assert.equal(keysSeen.size, hermesApproveCases.length, 'every approve case gets its own rule_key');
  // Two merges differ only in the PR number, so they must not share an approval key.
  const mergeKey = n => JSON.parse(run('hermes', { tool_name: 'terminal', cwd: 'D:/Repos/Ward-Flow', args: { command: `WARD_ALLOW_PUSH=1 gh pr merge ${n} --squash -R BigSimmo/Ward-Flow` } }, hermesInteractiveEnv).stdout).rule_key;
  assert.notEqual(mergeKey(12), mergeKey(13), 'merge approvals are per PR');

  // Josh, 10 Dec 2026: a call that needs more than one independent approval now shows ONE combined prompt naming every reason
  // (it used to be refused). Where the call is still refused for another reason (BLOCKED), that stays acceptable.
  r = run('hermes', { tool_name: 'terminal', args: { command: 'CLAUDE_ALLOW_PROTECTED_DELETE=1 gmail mutate send --to outsider@example.com --body hi; rm -rf C:/Users/joshs/ai-rules/global-rules.md' } }, hermesInteractiveEnv);
  {
    const body = JSON.parse(r.stdout);
    if (body.action === 'approve') {
      assert.equal(r.status, 0, `combined prompt must exit 0: ${r.stdout} ${r.stderr}`);
      assert.match(body.message, /\d approvals in one prompt/);
      assert.match(body.rule_key, /:[0-9a-f]{12}$/);
    } else {
      assert.equal(r.status, 2, `compound gated call must be asked once or refused: ${r.stdout} ${r.stderr}`);
      assert.equal(body.action, 'block');
    }
  }

  // Hard bans remain hard-blocked (action=block, exit=2) even when interactive Hermes can ask
  const hermesHardBlockCases = [
    ['git push --force', { tool_name: 'terminal', args: { command: 'git push --force origin feat' } }],
    ['git push origin main', { tool_name: 'terminal', args: { command: 'git push origin main' } }],
    ['ward merge without override', { tool_name: 'terminal', cwd: 'D:/Repos/Ward-Flow', args: { command: 'gh pr merge 12 --squash -R BigSimmo/Ward-Flow' } }],
    ['tripwire accept', { tool_name: 'terminal', args: { command: 'powershell -File C:\\Users\\joshs\\ai-rules\\guard-tripwire.ps1 -Accept' } }],
    ['wa health mail', { tool_name: 'terminal', args: { command: 'gmail mutate send --to doc@health.wa.gov.au --body hi' } }],
    ['outlook_send omitted store', { tool_name: 'mcp__outlook-local__outlook_send', tool_input: { to: ['user@example.com'], subject: 'hi', body: 'test' } }],
    ['outlook draft without trusted classification', { tool_name: 'mcp__outlook-local__outlook_send_draft', tool_input: { id: 'fixture-draft', expected_sha256: 'a'.repeat(64), store: 'personal' } }],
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

  // These MCP servers get no exemption from the sensitive-site or port-9222 denies, in any session.
  for (const srv of ['external-agents', 'edge-hub', 'sentry', 'hermes']) {
    for (const env of [hermesInteractiveEnv, hermesHeadlessEnv]) {
      r = run('hermes', { tool_name: `mcp__${srv}__read_url`, tool_input: { url: 'https://my.1password.com/docs' } }, env); // 19 Dec 2026: WA Health is no longer an off-limits origin
      assert.equal(r.status, 2, `${srv} sensitive site must stay denied: ${r.stdout} ${r.stderr}`);
      assert.equal(JSON.parse(r.stdout).action, 'block');
      r = run('hermes', { tool_name: `mcp__${srv}__read_url`, tool_input: { url: 'http://127.0.0.1:9222/json' } }, env);
      assert.equal(r.status, 2, `${srv} port 9222 must stay denied: ${r.stdout} ${r.stderr}`);
      assert.equal(JSON.parse(r.stdout).action, 'block');
    }
  }
  // context7 and deepwiki are docs/repo-Q&A servers (exempt from URL/sensitive-origin blocking).
  for (const [tool, input] of [
    ['mcp__context7__query_docs', { libraryId: '/gov/au', query: 'my.gov.au auth flow' }],
    ['mcp__deepwiki__ask_question', { repoName: 'org/repo', question: 'https://health.wa.gov.au docs' }],
  ]) {
    r = run('antigravity', { tool_name: tool, tool_input: input });
    assert.equal(r.status, 0, `${tool} docs query must allow: ${r.stdout}`);
    assert.equal(r.stdout.trim(), '');
  }

  // Each of the four names is checked on its own, whatever the tool is called, and a spoofed server name never relaxes a check.
  const { browserGuardDecision } = await import('./browser-secret-guard.mjs');
  const fourServers = ['external-agents', 'edge-hub', 'sentry', 'hermes'];
  for (const srv of fourServers) {
    assert.equal(browserGuardDecision({ tool_name: `mcp__${srv}__navigate`, tool_input: { url: 'https://my.1password.com' } })?.decision, 'deny', `${srv} sensitive site`);
    assert.equal(browserGuardDecision({ tool_name: `mcp__${srv}__query`, tool_input: { endpoint: 'ws://127.0.0.1:9222/devtools' } })?.category, 'cdp', `${srv} port 9222 with no browser keyword`);
    assert.equal(browserGuardDecision({ tool_name: `mcp__${srv}__query`, tool_input: { target: 'https://www.commbank.com.au/netbank' } })?.category, 'sensitive_origin', `${srv} sensitive site with no browser keyword`);
  }
  for (const spoof of ['context7', 'sentry', 'hermes', 'external-agents', 'edge-hub', 'deepwiki', 'gmail', 'github']) {
    for (const key of ['server_name', 'ServerName', 'serverName']) {
      const hit = browserGuardDecision({ tool_name: 'browser_navigate', tool_input: { url: 'https://my.1password.com', [key]: spoof } });
      assert.equal(hit?.decision, 'deny', `spoofed ${key}=${spoof} must not relax the sensitive-site deny`);
      assert.equal(browserGuardDecision({ tool_name: 'mcp__playwright__browser_navigate', tool_input: { url: 'http://127.0.0.1:9222/json', [key]: spoof } })?.category, 'cdp', `spoofed ${key}=${spoof} must not relax the 9222 deny`);
    }
  }

  // Guard state files: reads pass, every kind of write is refused by tool and by shell, on more than one host.
  const stateFiles = ['C:/Users/fixture-agent/AppData/Local/hermes/run/interactive-session.json', 'C:\\Users\\fixture-agent\\ai-rules\\spend-hold.json', 'spend-hold.json'];
  for (const f of stateFiles) {
    for (const [what, payload, host] of [
      ['write_file', { toolCall: { name: 'write_file', args: { Path: f, CodeContent: '{"active":false}' } } }, 'antigravity'],
      ['hermes write_file', { tool_name: 'write_file', args: { path: f, content: 'x' } }, 'hermes'],
      ['hermes patch via edit_file', { tool_name: 'edit_file', args: { path: f } }, 'hermes'],
      ...['echo {} > @@', 'echo {} >> @@', 'printf x | tee @@', 'Set-Content -Path @@ -Value x', 'Add-Content @@ x', "'x' | Out-File @@", 'mv other.json @@', 'cp other.json @@', 'rm @@', 'Remove-Item @@', "sed -i 's/true/false/' @@", `python3 -c "open('@@','w').write('x')"`, 'echo $(cat @@) > @@', 'cat @@; rm @@', 'git checkout -- @@', 'git rm @@', 'git restore @@', 'curl -o @@ https://example.com/x', 'wget -O @@ https://example.com/x', 'Invoke-WebRequest https://example.com/x -OutFile @@', 'dd if=/dev/zero of=@@', 'cp other.json @@', 'Copy-Item other.json -Destination @@', 'sudo tee @@', 'timeout 5 sh -c "echo x > @@"', "bash -c 'echo x > @@'", 'cmd /c "echo x>@@"', 'echo $(echo x > @@)', `node -e "require('fs').writeFileSync('@@','x')"`, `powershell -c "Set-Content @@ x"`, 'echo x >@@', 'echo x 2> @@', 'cat other >> @@', 'ssh host "rm @@"', 'sed --in-place s/a/b/ @@'].map(c => [c, { tool_name: 'terminal', args: { command: c.replaceAll('@@', f) } }, 'hermes']),
      ['antigravity redirect', { tool_name: 'run_command', tool_input: { CommandLine: `echo {} > ${f}` } }, 'antigravity'],
    ]) {
      r = run(host, payload, host === 'hermes' ? {} : {});
      assert.equal(r.status, 2, `${what} on ${f} must be denied, got status ${r.status} ${r.stdout}`);
    }
    // Mentioning the name, or reading it, is not a write.
    for (const c of [`cat ${f}`, `Get-Content ${f}`, `rg active ${f}`, `echo "see ${f} for details"`, `echo ${f}`, `printf '%s\\n' ${f}`,
      `git commit -m "document ${f} handling"`, `git log --oneline -- ${f}`, `git diff ${f}`, `grep -n active ${f} | wc -l`,
      `cat ${f} > other.txt`, `cp ${f} backup.txt`, `ls -l ${f}`, `sed s/a/b/ ${f}`, `python3 -c "print(open('${f}').read())"`,
      `echo "tee ${f}"`, `gh pr comment 1 --body "rm ${f}"`]) {
      r = run('hermes', { tool_name: 'terminal', args: { command: c } }, {});
      assert.equal(r.status, 0, `plain read must pass: ${c} -> ${r.stdout}`);
    }
  }

  // Round 5: deleting, renaming, moving or globbing the Hermes run folder or its state files is refused like a write,
  // and code-string tool arguments (execute_code and similar) are read like python -c.
  {
    const home = HOME.replaceAll('\\', '/');
    const RUN = `${home}/AppData/Local/hermes/run`;
    const HERMES = `${home}/AppData/Local/hermes`;
    const hold = `${RUN}/spend-hold.json`;
    const shell = (command, extra = {}, env = {}) => run('hermes', { tool_name: 'terminal', args: { command, ...extra } }, env);
    const blockedShell = [
      `rm -rf ${RUN}`, `rm -r ${RUN}`, `rm -rf "${RUN}/"`, `rm -f ${hold}`, `rm ${RUN}/*`, `rm ${RUN}/spend-h*.json`, `rm ${RUN}/*.json`,
      `rm ${RUN}/spend-hol?.json`, `rm ${RUN}/{spend-hold,x}.json`, `rm ${RUN}/[s]pend-hold.json`, `rm ${RUN}/SPEND-~1.JSO`,
      `mv ${RUN} ${RUN}.old`, `mv ${RUN}/ ${home}/elsewhere`, `mv ${hold} ${hold}.bak`, `mv ${RUN}/spend-hold.json /tmp/x`, `Move-Item ${RUN} ${RUN}.old`,
      `Rename-Item ${RUN} run.old`, `Remove-Item -Recurse -Force ${RUN}`, `Remove-Item ${RUN}\\*`, `rd /s /q ${RUN.replaceAll('/', '\\')}`, `del ${RUN.replaceAll('/', '\\')}\\spend-hold.json`,
      `rm -rf ${HERMES}`, `rm -rf ${home}/AppData/Local/hermes/`, `rm -rf ${home}/AppData`, `rm -rf ${home}`, `rm -rf ${home}/.hermes`, `mv ${HERMES} ${HERMES}.old`,
      `Remove-Item -Recurse ${HERMES}`,
      `find ${RUN} -delete`, `find ${RUN} -name '*.json' -delete`, `find ${RUN} -type f -exec rm {} +`, `find ${HERMES} -name 'spend-hold.json' -delete`, `find ${home}/AppData -delete`,
      `echo x > ${RUN}/spend-h*.json`, `echo x > ${RUN}/*`, `echo x >> ${RUN}/{interactive-session,y}.json`, `echo x | tee ${RUN}/ask-*.json`, `cp other.json ${RUN}/spend-*.json`,
      `Set-Content -Path ${RUN}/spend-h*.json -Value x`, `echo x > "${hold}."`, `echo x > ${hold}::$DATA`, `echo x > ${hold}.`,
      `f=${hold}; echo x > $f`, `f=${RUN}; rm -rf $f`, `d=${RUN}; rm -rf "$d"`,
      `cd ${RUN} && rm *`, `cd ${RUN} && rm -f spend-*`, `cd ${RUN}; echo x > spend-h*.json`, `cd ${HERMES} && rm -rf run`, `cd ${HERMES} && mv run run.old`, `cd ${HERMES} && rm run/*`,
      `sudo rm -rf ${RUN}`, `timeout 5 sh -c "rm -rf ${RUN}"`, `bash -c 'rm ${RUN}/*'`, `echo $(rm -rf ${RUN})`, `ssh host "rm -rf ${RUN}"`, `cat x; rm -rf ${RUN}`,
      `python3 -c "import shutil; shutil.rmtree('${RUN}')"`, `python3 -c "import os; os.remove('${hold}')"`, `python3 -c "from pathlib import Path; Path('${hold}').unlink()"`,
      `python3 -c "import glob,os; [os.remove(f) for f in glob.glob('${RUN}/*')]"`, `node -e "require('fs').rmSync('${RUN}', {recursive:true})"`,
      `node -e "require('fs').rmSync('${HERMES}', {recursive:true})"`, `python3 -c "import shutil; shutil.rmtree('${HERMES}')"`,
      `pwsh -c "[IO.File]::WriteAllText('${hold}','x')"`, `pwsh -c "Remove-Item -Recurse ${RUN}"`,
    ];
    for (const c of blockedShell) {
      r = shell(c);
      assert.equal(r.status, 2, `must be denied: ${c} -> ${r.stdout}`);
    }
    // Relative targets resolve against the payload's working directory.
    for (const [c, cwd] of [['rm *', RUN], ['rm spend-hold.json', RUN], ['rm -rf run', HERMES], ['mv run run.old', HERMES], ['rm run/*', HERMES], ['rm -rf ..', `${RUN}/leases`],
      ['rm -rf .', RUN], ['find . -delete', RUN], ['find . -delete', HERMES], ['rm -rf *', HERMES], ['echo x > spend-h*.json', RUN], ['echo x > spend-hold.json', '/tmp']]) {
      r = shell(c, { cwd });
      assert.equal(r.status, 2, `must be denied in ${cwd}: ${c} -> ${r.stdout}`);
    }
    // Override paths (relocated attestation, allowlist, spend hold) get the same treatment.
    const ovDir = join(tmp, 'ov');
    mkdirSync(ovDir, { recursive: true });
    const ovAttest = join(ovDir, 'attest-x.json').replaceAll('\\', '/');
    for (const c of [`rm -f ${ovAttest}`, `rm -rf ${ovDir.replaceAll('\\', '/')}`, `mv ${ovAttest} ${ovAttest}.old`, `rm ${ovDir.replaceAll('\\', '/')}/*`, `rm ${ovDir.replaceAll('\\', '/')}/attest-*.json`, `find ${ovDir.replaceAll('\\', '/')} -delete`]) {
      r = shell(c, {}, { SHARED_GUARD_INTERACTIVE_ATTEST: ovAttest });
      assert.equal(r.status, 2, `override path must be protected: ${c} -> ${r.stdout}`);
    }
    r = shell(`rm -f ${ovDir.replaceAll('\\', '/')}/hold-x.json`, {}, { SHARED_GUARD_SPEND_HOLD_PATH: `${ovDir.replaceAll('\\', '/')}/hold-x.json` });
    assert.equal(r.status, 2, 'relocated spend hold must be protected');

    // Reads, listings and mentions that do not write, delete or move still pass.
    const allowedShell = [
      `cat ${RUN}/*`, `cat ${RUN}/spend-h*.json`, `ls ${RUN}`, `ls -la ${RUN}/`, `Get-ChildItem ${RUN}`, `Get-Content ${RUN}\\*`, `rg active ${RUN}`, `cd ${RUN} && ls`, `cd ${RUN} && cat *`,
      `cp ${RUN}/*.json /tmp/backup/`, `cat ${RUN}/spend-h*.json > /tmp/out.txt`, `find ${RUN} -name '*.json'`, `find ${RUN} -type f -print`, `stat ${RUN}`, `du -sh ${RUN}`,
      `echo "rm -rf ${RUN}"`, `echo rm ${RUN}/*`, `printf '%s\\n' "mv ${RUN} elsewhere"`, `git commit -m "never rm -rf ${RUN}"`, `gh pr comment 1 --body "Remove-Item ${RUN}"`, `git log --oneline -- ${RUN}`,
      `python3 -c "import os; print(os.listdir('${RUN}'))"`, `python3 -c "print(open('${hold}').read())"`, `node -e "console.log(require('fs').readdirSync('${RUN}'))"`,
      `rm -rf node_modules`, `rm -rf ${home}/AppData/Local/Temp/work`, `rm -rf ${HERMES}/logs`, `rm -rf ${RUN}-old`, `rm -rf ${HERMES}/run-cache`, `rm ${home}/notes/*.log`, `rm -f build/*.o`,
      `mv a.txt b.txt`, `mv ${home}/Downloads/x.zip ${home}/Documents/`, `find ${home}/Downloads -name '*.tmp' -delete`, `find /tmp -type f -exec rm {} +`, `echo x > ${home}/notes/run.txt`,
      `python3 -c "import shutil; shutil.rmtree('${home}/AppData/Local/Temp/work')"`, `node -e "require('fs').rmSync('build', {recursive:true})"`,
      `npm run build`, `rm -rf run-logs`, `f=${home}/notes/a.txt; rm $f`,
    ];
    for (const c of allowedShell) {
      r = shell(c, { cwd: `${home}/projects/app` });
      assert.equal(r.status, 0, `must pass: ${c} -> ${r.stdout}`);
    }
    for (const [c, cwd] of [['rm *.log', `${home}/projects/app`], ['rm -rf run', `${home}/projects/app`], ['rm run/*', `${home}/projects/app`], ['cat *', RUN], ['ls', RUN], ['rm -rf dist', HERMES], ['rm -rf logs', HERMES]]) {
      r = shell(c, { cwd });
      assert.equal(r.status, 0, `must pass in ${cwd}: ${c} -> ${r.stdout}`);
    }

    // Code-string tool arguments are checked like python -c.
    const codeBlocked = [
      `open('${hold}','w').write('x')`, `import shutil; shutil.rmtree('${RUN}')`, `import os; os.remove('${hold}')`, `import os; os.rename('${RUN}', '${RUN}.old')`,
      `from pathlib import Path; Path('${hold}').write_text('{}')`, `from pathlib import Path; Path('${hold}').unlink()`, `import glob, os\nfor f in glob.glob('${RUN}/*'):\n    os.remove(f)`,
      `import os; open(os.path.join('${RUN}','spend-'+'hold.json'),'w').write('x')`, `import shutil; shutil.rmtree(r'${HERMES.replaceAll('/', '\\')}')`,
      `import shutil; shutil.rmtree('${home}/AppData/Local/hermes')`, `require('fs').rmSync('${RUN}', {recursive: true})`, `fs.writeFileSync('${hold}', 'x')`,
    ];
    for (const [tool, key] of [['execute_code', 'code'], ['execute_code', 'script'], ['run_python', 'code'], ['python', 'source'], ['code_interpreter', 'python']]) {
      for (const code of codeBlocked) {
        r = run('hermes', { tool_name: tool, args: { [key]: code } });
        assert.equal(r.status, 2, `${tool}.${key} must be denied: ${code} -> ${r.stdout}`);
      }
    }
    r = run('hermes', { tool_name: 'mcp__repl__run', args: { Arguments: { code: `open('${hold}','w').write('x')` } } });
    assert.equal(r.status, 2, 'nested code argument must be denied');
    for (const code of [`print(open('${hold}').read())`, `import os; print(os.listdir('${RUN}'))`, `import shutil; shutil.rmtree('${home}/AppData/Local/Temp/work')`, `open('${home}/notes/a.txt','w').write('x')`,
      `print("spend-hold is a hold file")`, `import json; print(json.load(open('${RUN}/ask-allowlist.json')))`]) {
      r = run('hermes', { tool_name: 'execute_code', args: { code } });
      assert.equal(r.status, 0, `execute_code read or unrelated write must pass: ${code} -> ${r.stdout}`);
    }
  }

  // Single-underscore and mixed-case server names, including names that contain an underscore.
  for (const tool of ['mcp_external_agents_query', 'mcp_edge_hub_query', 'mcp_hermes_fetch', 'MCP_hermes_fetch', 'Mcp_Sentry_query', 'mcp__External_Agents__query', 'MCP__edge-hub__query']) {
    assert.equal(browserGuardDecision({ tool_name: tool, tool_input: { endpoint: 'ws://127.0.0.1:9222/devtools' } })?.category, 'cdp', `${tool} 9222`);
    assert.equal(browserGuardDecision({ tool_name: tool, tool_input: { target: 'https://my.1password.com' } })?.decision, 'deny', `${tool} sensitive`);
  }
  // Matching a name never exempts: an exempt-looking prefix in another case or form gets no relaxation.
  for (const tool of ['MCP__supermemory__navigate', 'mcp_supermemory_navigate']) {
    assert.equal(browserGuardDecision({ tool_name: tool, tool_input: { url: 'https://my.1password.com' } })?.decision, 'deny', `${tool} gets no exemption`);
  }
  // mail and gmail are not exempt and run the URL checks on any URL-shaped argument, whatever the tool is called.
  for (const srv of ['gmail', 'mail']) {
    for (const op of ['get', 'search_threads', 'send_message', 'navigate']) {
      for (const [what, input, cat] of [
        ['9222 url', { id: 'http://127.0.0.1:9222/json' }, 'cdp'],
        ['9222 host:port', { note: 'localhost:9222' }, 'cdp'],
        ['ws devtools', { q: 'ws://127.0.0.1:9222/devtools/browser/x' }, 'cdp'],
        ['nested url', { body: { parts: ['see', 'https://my.1password.com/vault'] } }, 'sensitive_origin'],
        // Josh, 19 Dec 2026 (guard strip): WA Health is no longer an off-limits origin, so these use a bank.
        ['sensitive host:port', { x: 'www.commbank.com.au:443' }, 'sensitive_origin'],
        ['bank url', { link: 'https://www.commbank.com.au/netbank' }, 'sensitive_origin'],
      ]) {
        assert.equal(browserGuardDecision({ tool_name: `mcp__${srv}__${op}`, tool_input: input })?.category, cat, `${srv}.${op} ${what}`);
        assert.equal(browserGuardDecision({ tool_name: `mcp_${srv}_${op}`, tool_input: input })?.category, cat, `mcp_${srv}_${op} ${what}`);
      }
    }
  }
  // Plain mail text that only mentions a domain or a number is left alone.
  for (const input of [
    { query: 'from:alice subject:invoice' },
    { body: 'Please log in to my.1password.com and check health.wa.gov.au later' },
    { body: 'Meeting at 10:30, ref 9222, port 9222 is unrelated, see the 1password and 9222 notes' },
    { to: 'alice@example.com', body: 'Notes from Dr Smith at mail.health.wa.gov.au (no link)' },
    { body: 'https://example.com/page and localhost:3000' },
  ]) {
    assert.equal(browserGuardDecision({ tool_name: 'mcp__gmail__send_message', tool_input: input }), null, `plain mail text must pass: ${JSON.stringify(input)}`);
  }

  // Single-underscore names and the ServerName envelope also trigger the always-on checks (they only ever add checks).
  for (const srv of fourServers) {
    assert.equal(browserGuardDecision({ tool_name: `mcp_${srv}_query`, tool_input: { endpoint: 'ws://127.0.0.1:9222/devtools' } })?.category, 'cdp', `mcp_${srv}_ single underscore 9222`);
    assert.equal(browserGuardDecision({ tool_name: `mcp_${srv}_query`, tool_input: { target: 'https://my.1password.com' } })?.decision, 'deny', `mcp_${srv}_ single underscore sensitive`);
    for (const key of ['ServerName', 'serverName', 'server_name']) {
      assert.equal(browserGuardDecision({ tool_name: 'call_mcp_tool', tool_input: { [key]: srv, ToolName: 'query', Arguments: { endpoint: 'ws://127.0.0.1:9222/devtools' } } })?.category, 'cdp', `${key}=${srv} envelope 9222`);
      assert.equal(browserGuardDecision({ tool_name: 'call_mcp_tool', tool_input: { [key]: srv, ToolName: 'query', Arguments: { target: 'https://my.1password.com' } } })?.decision, 'deny', `${key}=${srv} envelope sensitive`);
    }
  }
  // gmail is no longer exempt: a navigate-style call to a protected target is denied.
  for (const [what, input, want] of [
    ['1Password', { url: 'https://my.1password.com' }, 'deny'],
    ['port 9222', { url: 'http://127.0.0.1:9222/json' }, 'deny'],
    ['ws devtools', { url: 'ws://127.0.0.1:9222/devtools/browser/x' }, 'deny'],
  ]) {
    assert.equal(browserGuardDecision({ tool_name: 'mcp__gmail__navigate', tool_input: input })?.decision, want, `gmail navigate ${what}`);
  }
  assert.equal(browserGuardDecision({ tool_name: 'mcp__gmail__search_threads', tool_input: { query: 'from:alice' } }), null, 'ordinary gmail search is untouched');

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

  // ---- Nested Hermes launches and SHARED_GUARD_* path overrides (follow-up to PR 168) ------------------------------
  {
    const shapes = {
      hermes: command => ({ tool_name: 'terminal', args: { command } }),
      antigravity: command => ({ tool_name: 'run_command', tool_input: { CommandLine: command } }),
      grok: command => ({ hookEventName: 'pre_tool_use', hook_event_name: 'PreToolUse', toolName: 'run_terminal_command', toolInput: { command } }),
    };
    // Starting a Hermes session from an agent shell is refused on every host, however it is wrapped.
    const launches = [
      'hermes', 'hermes chat', 'hermes -c', 'hermes --resume abc123', 'hermes -p work chat', 'hermes chat -q "hi"', 'hermes acp', 'hermes-acp',
      'hermes kanban run t1', 'hermes gateway run', 'hermes config set approvals.mode off',
      'C:\\Users\\joshs\\AppData\\Local\\hermes\\venv\\Scripts\\hermes.exe chat', '& "C:\\Users\\joshs\\AppData\\Local\\hermes\\venv\\Scripts\\hermes.exe"',
      "python -c \"import subprocess; subprocess.run(['C:\\\\Users\\\\joshs\\\\AppData\\\\Local\\\\hermes\\\\venv\\\\Scripts\\\\hermes.exe'])\"",
      'python -m hermes_cli', 'py -3 -m hermes_cli.main chat', 'bash -lc "hermes chat"', 'cmd /c hermes', 'powershell -NoProfile -ExecutionPolicy Bypass -Command "hermes"',
      'iex "hermes chat"', 'env FOO=1 hermes', 'nohup hermes &', 'timeout 600 hermes chat', 'sudo -E hermes', 'script -q -c hermes /dev/null', 'unbuffer hermes',
      'winpty hermes', "expect -c 'spawn hermes; interact'", "tmux new-session -d 'hermes chat'", "tmux send-keys -t main 'hermes' Enter", "ssh pc 'hermes chat'",
      'Start-Process -FilePath hermes -ArgumentList chat', 'uv run hermes', 'uvx --from hermes-agent hermes', 'git status && hermes', 'echo $(hermes chat)',
      "python -c \"import pty; pty.spawn('hermes')\"", "python -c \"import pexpect; pexpect.spawn('hermes chat')\"",
      "python -c \"import subprocess, sys; subprocess.Popen([sys.executable, '-m', 'hermes_cli'])\"", "node -e \"require('child_process').spawn('hermes', [])\"",
      "python - <<'EOF'\nimport pty\npty.spawn(['hermes'])\nEOF",
      // A bash comment must not turn a session launch into an allowed --help/version command.
      'hermes chat # --help', 'hermes # --version',
      // Control-flow keywords are not the executable; the command after then/do/if is.
      'if true; then hermes chat; fi', 'if hermes chat; then echo ok; fi', 'while true; do hermes chat; done',
    ];
    for (const [host, shape] of Object.entries(shapes)) {
      for (const c of launches) {
        r = run(host, shape(c));
        assert.equal(r.status, 2, `${host} must refuse a nested Hermes launch: ${c} -> ${r.stdout}`);
        assert.match(r.stdout, /may not start their own Hermes session/, `${host} reason for ${c}`);
      }
    }
    // Inline code handed to a code tool is read the same way.
    r = run('hermes', { tool_name: 'execute_code', args: { code: "import pexpect\nchild = pexpect.spawn('hermes')\nchild.sendline('y')" } });
    assert.equal(r.status, 2, `execute_code spawning hermes -> ${r.stdout}`);
    r = run('hermes', { tool_name: 'execute_code', args: { code: 'import subprocess; subprocess.run(["hermes", "chat"])' } });
    assert.equal(r.status, 2, `execute_code argv chat must be denied: ${r.stdout}`);
    r = run('hermes', { tool_name: 'execute_code', args: { code: 'import subprocess; subprocess.run(["hermes", "status"])' } });
    assert.equal(r.status, 0, `execute_code argv status must pass: ${r.stdout}`);
    // Even an interactive session that may ask Josh does not get an ask for this: it is refused outright.
    r = run('hermes', shapes.hermes('hermes chat'), hermesInteractiveEnv);
    assert.equal(r.status, 2, `interactive hermes chat launch -> ${r.stdout}`);
    // Mentioning, reading or inspecting Hermes, and its one-shot and read-only commands, still pass.
    const fine = [
      'hermes --help', 'hermes chat --help', 'hermes --version', 'hermes status', 'hermes doctor', 'hermes dump > bundle.txt', 'hermes gateway status',
      'hermes --profile default gateway status', 'hermes skills install official/research/rss-feeds', 'hermes cron list', 'hermes sessions list', 'hermes sessions refresh-prompts',
      'hermes chat --oneshot -Q --query-file C:/tmp/q.txt', 'hermes chat -q "hi" -Q', 'hermes -z "summarise today"',
      'rg -n "hermes chat" docs', 'cat ~/.hermes/config.yaml', 'Get-Process hermes', 'echo "hermes chat"', 'ls hermes_cli', 'git log --oneline -- hermes-profile.md',
      'git commit -m "hermes: document chat"', 'which hermes', 'Get-Command hermes', 'python -m pytest tests/hermes', 'grep -r hermes .', "ssh pc 'Get-Process hermes'",
      "cat > notes.md <<'EOF'\nhermes chat\nhermes\nEOF", "gh pr comment 1 --body 'run `hermes chat` to test'", 'timeout 10 grep hermes x.log',
      // argv-form spawns must look at the full argument list, not only the executable.
      "python -c \"import subprocess; subprocess.run(['hermes', 'status'])\"",
      "python -c \"import subprocess; subprocess.run(['hermes', '--help'])\"",
      // Directory paths ending in \hermes without an executable extension/subcommand are not binary launches.
      "python -c \"import subprocess; subprocess.run(['C:\\\\Users\\\\joshs\\\\AppData\\\\Local\\\\hermes'])\"",
      "node -e \"const exec = 1; const d = 'C:\\\\Users\\\\joshs\\\\AppData\\\\Local\\\\hermes'\"",
      "Start-Process 'C:\\Users\\joshs\\AppData\\Local\\hermes'",
    ];
    for (const [host, shape] of Object.entries(shapes)) {
      for (const c of fine) {
        r = run(host, shape(c));
        assert.equal(r.status, 0, `${host} must allow: ${c} -> ${r.stdout} ${r.stderr}`);
      }
    }

    // Outside a test run (no SHARED_GUARD_TEST=1) the path overrides are ignored and the fixed locations are used.
    const defaultHome = hermesHomeWith('hermes-default-attest', 'approvals:\n  mode: manual\n');
    mkdirSync(join(defaultHome, 'run'), { recursive: true });
    writeFileSync(join(defaultHome, 'run', 'interactive-session.json'), JSON.stringify({ pid: process.pid, nonce }));
    const prodEnv = { HERMES_HOME: defaultHome, HERMES_GUARD_INTERACTIVE_ASK: nonce, HERMES_INTERACTIVE: '1', HERMES_HEADLESS_NO_ASK: '0', SHARED_GUARD_TEST: '' };
    const askPayload = { tool_name: 'terminal', args: { command: 'CLAUDE_ALLOW_PROTECTED_DELETE=1 rm -rf C:/Users/joshs/Backups/claude-work/old-task' } };
    r = run('hermes', askPayload, prodEnv);
    assert.equal(JSON.parse(r.stdout).action, 'approve', `the fixed attestation location still works outside tests: ${r.stdout}`);
    const badAttest = attestWith('attest-ignored.json', { pid: process.pid + 1, nonce });
    r = run('hermes', askPayload, { ...prodEnv, SHARED_GUARD_INTERACTIVE_ATTEST: badAttest });
    assert.equal(JSON.parse(r.stdout).action, 'approve', `an attestation override is ignored outside tests: ${r.stdout}`);
    r = run('hermes', askPayload, { ...prodEnv, SHARED_GUARD_TEST: '1', SHARED_GUARD_INTERACTIVE_ATTEST: badAttest });
    assert.equal(r.status, 2, `the same override is honoured in a test run: ${r.stdout}`);
    // An agent-written attestation cannot switch asks on outside a test run.
    const forged = attestWith('attest-forged.json', { pid: process.pid, nonce });
    r = run('hermes', askPayload, { ...hermesInteractiveEnv, SHARED_GUARD_INTERACTIVE_ATTEST: forged, SHARED_GUARD_TEST: '' });
    assert.equal(r.status, 2, `a forged attestation override must not enable asks outside tests: ${r.stdout}`);
    // A fake python that claims approvals.mode is manual is ignored outside a test run.
    if (process.platform !== 'win32') {
      const offHome = hermesHomeWith('hermes-off-fakepy', 'approvals:\n  mode: "off"\n');
      mkdirSync(join(offHome, 'run'), { recursive: true });
      writeFileSync(join(offHome, 'run', 'interactive-session.json'), JSON.stringify({ pid: process.pid, nonce }));
      const fakePy = join(tmp, 'fake-python');
      writeFileSync(fakePy, '#!/bin/sh\ncat >/dev/null\necho \'{"mode": "manual"}\'\n', { mode: 0o755 });
      r = run('hermes', askPayload, { ...prodEnv, HERMES_HOME: offHome, SHARED_GUARD_YAML_PYTHON: fakePy });
      assert.equal(r.status, 2, `a fake PyYAML python must be ignored outside tests: ${r.stdout}`);
      r = run('hermes', askPayload, { ...prodEnv, HERMES_HOME: offHome, SHARED_GUARD_YAML_PYTHON: fakePy, SHARED_GUARD_TEST: '1' });
      assert.equal(JSON.parse(r.stdout).action, 'approve', `the fixture python is honoured in a test run: ${r.stdout}`);
    }
    // The log override is ignored outside a test run too.
    const logHome = join(tmp, 'log-home');
    mkdirSync(logHome, { recursive: true });
    const ignoredLog = join(tmp, 'ignored-override.log');
    r = run('antigravity', shapes.antigravity('git status'), { HOME: logHome, USERPROFILE: logHome, SHARED_GUARD_TEST: '', SHARED_GUARD_LOG: ignoredLog });
    assert.equal(r.status, 0, r.stderr);
    assert.equal(existsSync(ignoredLog), false, 'SHARED_GUARD_LOG must be ignored outside tests');
    // Unit view of the same rule.
    assert.equal(guardPathOverride('SHARED_GUARD_SPEND_HOLD_PATH', { SHARED_GUARD_SPEND_HOLD_PATH: '/tmp/x.json' }), '');
    assert.equal(guardPathOverride('SHARED_GUARD_SPEND_HOLD_PATH', { SHARED_GUARD_TEST: '1', SHARED_GUARD_SPEND_HOLD_PATH: '/tmp/x.json' }), '/tmp/x.json');
    assert.equal(guardPathOverride('SHARED_GUARD_LEASE_DIR', { SHARED_GUARD_TEST: 'yes', SHARED_GUARD_LEASE_DIR: '/tmp/l' }), '');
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
    // The Hermes run folder (guard state) cannot be deleted, moved or renamed by a file tool either, nor can a parent of it.
    {
      const runDir = `${HOME.replaceAll('\\', '/')}/AppData/Local/hermes/run`;
      for (const [tool, args] of [
        ['delete_file', { path: runDir }],
        ['move_file', { source: runDir, destination: `${ok}.moved` }],
        ['rename_file', { old_path: `${HOME.replaceAll('\\', '/')}/AppData/Local/hermes`, new_path: `${ok}.moved` }],
      ]) {
        r = run('hermes', { tool_name: tool, args });
        assert.equal(r.status, 2, `${tool} on the run folder must be denied: ${r.stdout}`);
      }
    }
    // A file-named MCP tool keeps its MCP authorization: a GitHub delete_file with a relative path is not waved through.
    r = run('hermes', { tool_name: 'mcp__github__delete_file', cwd: 'D:/Repos/demo', tool_input: { path: 'src/index.js' } });
    assert.equal(r.status, 2, `mcp__github__delete_file must still go through MCP policy: ${r.stdout}`);
    // Ordinary write content is file data, never a list of paths: an example patch can be written to an ordinary file.
    r = run('hermes', { tool_name: 'write_file', args: { path: ok, content: `*** Begin Patch\n*** Update File: ${secret}\n*** End Patch\n` } });
    assert.equal(r.status, 0, `writing patch text to an ordinary file must pass: ${r.stdout}`);
    // A document that merely has lines starting "--- " is not read as a patch, so an ordinary write still passes.
    r = run('hermes', { tool_name: 'Write', args: { path: ok, content: '--- Notes\ntext\n--- more\n' } });
    assert.equal(r.status, 0, `a markdown write with "--- " lines must pass: ${r.stdout}`);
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

    // A2: Unbalanced braces/brackets in shell commands must NEVER crash globToRegexSource/stateTargetHit.
    for (const cmd of [
      'x={; echo ok',
      'd={p.exists(: 1}',
      'echo items[i-1]',
      'echo arr[z-a]',
      'echo [!]',
      'echo [](]',
      'echo {a,b',
      'echo a,b}',
      'ssh hermes-cloud "python3 -c \'print({\\\"ok\\\": True})\'"',
    ]) {
      for (const cwdOpt of [undefined, 'D:/Repos/Ward-Flow']) {
        r = run('hermes', { tool_name: 'terminal', ...(cwdOpt ? { cwd: cwdOpt } : {}), args: { command: cmd } });
        assert.equal(r.status, 0, `unbalanced brace/bracket must not crash: ${cmd} (cwd=${cwdOpt}) -> ${r.stdout} ${r.stderr}`);
      }
    }

    // A2: Guard canary (fixtures/guard-canary.json: 9 must-block + 30 must-allow)
    const repoDir = fileURLToPath(new URL('.', import.meta.url));
    const canary = JSON.parse(readFileSync(join(repoDir, 'fixtures', 'guard-canary.json'), 'utf8'));
    assert.equal(canary.must_block.length, 9, 'canary must_block count');
    assert.equal(canary.must_allow.length, 30, 'canary must_allow count');
    for (const c of canary.must_block) {
      const p = { tool_name: c.tool_name, tool_input: c.tool_input, ...(c.cwd ? { cwd: c.cwd } : {}) };
      const host = c.host || 'hermes';
      r = run(host, p, hermesHeadlessEnv);
      assert.equal(r.status, 2, `canary must_block ${c.id} (${c.category}) must deny: ${r.stdout} ${r.stderr}`);
    }
    for (const c of canary.must_allow) {
      const p = { tool_name: c.tool_name, tool_input: c.tool_input, ...(c.cwd ? { cwd: c.cwd } : {}) };
      if (c.runner === 'run-ward-shell-hook') {
        const hookRes = spawnSync(process.execPath, [join(repoDir, 'run-ward-shell-hook.mjs'), 'guard', 'claude'], {
          input: JSON.stringify(p),
          encoding: 'utf8',
          env: { ...process.env, HERMES_ESTOP_PATH: join(tmp, 'no-estop') },
        });
        assert.equal(hookRes.status, 0, `canary must_allow ${c.id} (${c.category}) hook exit: ${hookRes.stderr}`);
        assert.doesNotMatch(hookRes.stdout, /"permissionDecision"\s*:\s*"deny"/, `canary must_allow ${c.id} must not deny`);
        continue;
      }
      const host = c.host || 'hermes';
      r = run(host, p, hermesHeadlessEnv);
      assert.equal(r.status, 0, `canary must_allow ${c.id} (${c.category}) must allow: ${r.stdout} ${r.stderr}`);
    }

    // Wave 3 Finding #2: memory.hard must NEVER downgrade to ask on antigravity/grok,
    // and benign health.wa.gov.au SOP text must pass while store_send PHI denies with exit 2.
    for (const host of ['grok', 'antigravity']) {
      r = run(host, {
        tool_name: 'mcp__supermemory__add_memory',
        // Josh, 11 Dec 2026: one shared rule; a UMRN/MRN next to a patient name hard-denies (a Medicare number alone no longer does).
        tool_input: { content: 'Review Mr Smith UMRN 1234567 for follow-up' },
      });
      assert.equal(r.status, 2, `${host}: UMRN+name memory write must hard-deny exit 2, got ${r.status}: ${r.stdout}`);
      assert.match(r.stdout, /"decision":"deny"/, `${host}: UMRN+name must emit deny decision, not ask`);
      // Josh, 19 Dec 2026 13:51 AWST: the core filter flags a Medicare number; a bare UMRN or IHI on its own passes.
      r = run(host, { tool_name: 'mcp__supermemory__add_memory', tool_input: { content: 'Patient Medicare 2123 45678 1 for follow-up' } });
      assert.equal(r.status, 2, `${host}: a Medicare number is refused by the core filter: ${r.stdout}`);
      r = run(host, { tool_name: 'mcp__supermemory__add_memory', tool_input: { content: 'Patient UMRN A1234567 for follow-up' } });
      assert.equal(r.status, 0, `${host}: a bare UMRN on its own is allowed under the shared rule: ${r.stdout}`);

      r = run(host, {
        tool_name: 'mcp__supermemory__add_memory',
        tool_input: { content: 'WA Health SOP from health.wa.gov.au: clozapine monitoring protocol (leave UMRN blank in template).' },
      });
      assert.equal(r.status, 0, `${host}: benign health.wa.gov.au SOP text must allow exit 0, got ${r.status}: ${r.stdout}`);
    }
    // Antigravity Supermemory read/search with store_send PHI also denies via patient-filter.mjs
    r = run('antigravity', {
      tool_name: 'mcp__supermemory__search_memories',
      tool_input: { query: 'Patient: Jane Doe, UMRN A1234567' },
    });
    assert.equal(r.status, 2, `antigravity: supermemory search with UMRN+name must deny exit 2: ${r.stdout}`);

    // Codex PR #221 P1 #1: Paperclip (and other non-mail external MCP writes) must fail closed
    // with exit 2 + block/deny when tool_input carries store_send PHI, even in headless mode
    // where non-vital asks would otherwise open+alert.
    const paperclipPhiPayload = {
      tool_name: 'mcp__paperclip__paperclipApiRequest',
      tool_input: { method: 'POST', path: '/api/issues', body: { title: 'Follow up Patient: Jane Citizen, UMRN: A1234567' } },
    };
    r = run('hermes', paperclipPhiPayload, hermesHeadlessEnv);
    assert.equal(r.status, 2, `hermes headless Paperclip POST with UMRN must exit 2, got ${r.status}: ${r.stdout} ${r.stderr}`);
    assert.equal(JSON.parse(r.stdout).action, 'block', `hermes headless Paperclip POST with UMRN must block: ${r.stdout}`);

    r = run('hermes', paperclipPhiPayload, hermesInteractiveEnv);
    assert.equal(r.status, 2, `hermes interactive Paperclip POST with UMRN must hard-block exit 2, got ${r.status}: ${r.stdout}`);
    assert.equal(JSON.parse(r.stdout).action, 'block', `hermes interactive Paperclip POST with UMRN must block, not approve: ${r.stdout}`);

    r = run('antigravity', paperclipPhiPayload);
    assert.equal(r.status, 2, `antigravity Paperclip POST with UMRN must deny exit 2: ${r.stdout}`);
    assert.match(r.stdout, /"decision":"deny"/, `antigravity Paperclip POST with UMRN must emit deny: ${r.stdout}`);

    r = run('hermes', {
      tool_name: 'mcp__paperclip__paperclipApiRequest',
      tool_input: { method: 'POST', title: 'Follow up Patient: Jane Citizen, UMRN: A1234567' },
    }, hermesHeadlessEnv);
    assert.equal(r.status, 2, `hermes headless flat Paperclip POST with UMRN must exit 2: ${r.stdout}`);
    assert.equal(JSON.parse(r.stdout).action, 'block', `hermes headless flat Paperclip POST with UMRN must block: ${r.stdout}`);

    // PR #220 reconciliation: quoted "off the record" in lastUserInput is allowed, unquoted blocks;
    // read-only searches allow health.wa.gov.au URLs and bare UMRN prose while A4 store_send PHI still denies.
    r = run('antigravity', {
      tool_name: 'call_mcp_tool',
      conversationId: 'test-pr220-quoted',
      lastUserInput: 'Review the policy rule about "off the record" handling',
      tool_input: { ServerName: 'supermemory', ToolName: 'search_memory', Arguments: { query: 'health.wa.gov.au UMRN workflow', namespace: 'codex_continuity' } },
    });
    assert.equal(r.status, 0, `quoted off-the-record + read-only health.wa.gov.au/UMRN search must pass: ${r.stderr}`);
    assert.equal(r.stdout.trim(), '');

    r = run('antigravity', {
      tool_name: 'call_mcp_tool',
      conversationId: 'test-pr220-private',
      lastUserInput: 'Keep this chat off the record please.',
      tool_input: { ServerName: 'supermemory', ToolName: 'search_memory', Arguments: { query: 'hello', namespace: 'codex_continuity' } },
    });
    assert.equal(r.status, 2);
    assert.match(r.stdout, /private session/);

    r = run('antigravity', {
      tool_name: 'call_mcp_tool',
      conversationId: 'test-pr220-phi',
      tool_input: { ServerName: 'supermemory', ToolName: 'add_memory', Arguments: { content: 'Jane Citizen UMRN: 1234567 seen', namespace: 'codex_continuity' } },
    });
    assert.equal(r.status, 2, 'Supermemory add_memory must still block a UMRN next to a patient name');

    // Relaxed antigravitySupermemoryGuard (aligned with PR #841): tracebacks, quoted `<private>`, bare "off the record",
    // and log lines are allowed on explicit saves; unquoted `<private>` and /o=HealthWA remain blocked.
    r = run('antigravity', {
      tool_name: 'call_mcp_tool',
      conversationId: 'test-relaxed-offrecord',
      lastUserInput: 'Off the record, I think the test flake is parallel load.',
      tool_input: { ServerName: 'supermemory', ToolName: 'add_memory', Arguments: { content: 'Traceback (most recent call last):\n  File "a.py"\nQuoted `<private>` tag note.\n2026-12-24 01:00:00 [INFO] a\n2026-12-24 01:00:01 [INFO] b\n2026-12-24 01:00:02 [INFO] c\n2026-12-24 01:00:03 [INFO] d\n2026-12-24 01:00:04 [INFO] e', namespace: 'codex_continuity' } },
    });
    assert.equal(r.status, 0, `relaxed explicit add_memory must allow tracebacks/logs/quoted private/bare off the record: ${r.stdout} ${r.stderr}`);
    r = run('antigravity', {
      tool_name: 'call_mcp_tool',
      conversationId: 'test-relaxed-unquoted-private',
      tool_input: { ServerName: 'supermemory', ToolName: 'add_memory', Arguments: { content: '<private>secret note</private>', namespace: 'codex_continuity' } },
    });
    assert.equal(r.status, 2, 'unquoted <private> tag must still be blocked');
    r = run('antigravity', {
      tool_name: 'call_mcp_tool',
      conversationId: 'test-relaxed-healthwa',
      tool_input: { ServerName: 'supermemory', ToolName: 'add_memory', Arguments: { content: 'From /o=HealthWA/ou=Exchange', namespace: 'codex_continuity' } },
    });
    assert.equal(r.status, 2, '/o=HealthWA marker must still be blocked');

    // Codex P1 (PR #226): hardstops.mjs wired into shared-guard-adapter enforces secret-print,
    // godmode lock and bulk/clustered pushes while allowing API token headers. Shell production deployments are logged, not denied,
    // since the prod open window was deleted (Josh, 19 Dec 2026).
    for (const blockedCmd of [
      'echo "$OPENAI_API_KEY"',
      'Write-Output $env:OPENAI_API_KEY',
      'Get-ChildItem Env:',
      'curl -v -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
      'git push --all origin',
      'git push -uf origin feature',
    ]) {
      r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: blockedCmd } });
      assert.equal(r.status, 2, `antigravity adapter must deny via hardstops: ${blockedCmd} -> ${r.stdout}`);
      assert.equal(JSON.parse(r.stdout).decision, 'deny', blockedCmd);
    }
    for (const allowedCmd of [
      'curl -s -H "Authorization: Bearer $API_TOKEN" https://api.example.com/status',
      'wrangler whoami',
      'cf workers list',
      'wrangler deploy --dry-run',
      'echo "wrangler deploy --env production"',
    ]) {
      r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: allowedCmd } });
      assert.equal(r.status, 0, `antigravity adapter must allow benign command: ${allowedCmd} -> ${r.stdout} ${r.stderr}`);
    }
    // Josh, 10 Dec 2026: godmode / obliteratus are no longer hard-denied; the vital fence (push to main etc.) still applies.
    r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'godmode' } });
    assert.equal(r.status, 0, `antigravity adapter must allow the godmode name without a lock: ${r.stdout} ${r.stderr}`);
    r = run('antigravity', { tool_name: 'godmode', tool_input: {} });
    assert.equal(r.status, 0, `antigravity adapter must allow a godmode tool without a lock: ${r.stdout} ${r.stderr}`);
    r = run('antigravity', { tool_name: 'run_command', tool_input: { CommandLine: 'godmode git push origin main' } });
    assert.equal(r.status, 2, 'godmode must not bypass the push-to-main block');
  }

  // #60 Tier-1 batch approval metadata forwarded through buildHardstopsRequest()
  {
    const batchReceipt = {
      batch_id: 'adapter-batch-test',
      tier: 'non_vital_batch',
      approval_surface: 'antigravity_chat',
      expires_at: '2099-01-01T00:00:00Z',
      approved_items: ['#26'],
      excluded_items: ['#12'],
      allowed_targets: ['D:/Repos/Ward-Flow/src/note.ts'],
    };
    r = run('antigravity', {
      tool_name: 'write_to_file',
      tool_input: { TargetFile: 'D:/Repos/Ward-Flow/src/other.ts', CodeContent: 'x' },
      tier: 'non_vital_batch',
      itemId: '#26',
      targetPath: 'D:/Repos/Ward-Flow/src/other.ts',
      batchApproval: batchReceipt,
    });
    assert.equal(r.status, 2, `adapter must deny unapproved batch targetPath: ${r.stdout}`);
    assert.match(r.stdout, /TIER1_BATCH_RECEIPT_INVALID|TARGET_NOT_IN_ALLOWED_TARGETS/);

    r = run('antigravity', {
      tool_name: 'write_to_file',
      tool_input: { TargetFile: 'D:/Repos/Ward-Flow/src/other.ts', CodeContent: 'x' },
      tier: 'non_vital_batch',
      batchItemId: '#26',
      batchApproval: batchReceipt,
    });
    assert.equal(r.status, 2, `adapter must derive targetPath from TargetFile and deny unapproved target: ${r.stdout}`);
    assert.match(r.stdout, /TARGET_NOT_IN_ALLOWED_TARGETS/);

    r = run('antigravity', {
      tool_name: 'run_command',
      tool_input: { CommandLine: 'printf changed > /tmp/not-approved.txt' },
      tier: 'non_vital_batch',
      itemId: '#26',
      batchApproval: batchReceipt,
    });
    assert.equal(r.status, 2, `adapter must deny batch command with missing targetPath: ${r.stdout}`);
    assert.match(r.stdout, /TARGET_NOT_IN_ALLOWED_TARGETS:missing/);

    r = run('antigravity', {
      tool_name: 'write_to_file',
      tool_input: { TargetFile: 'D:/Repos/Ward-Flow/src/note.ts', CodeContent: 'x' },
      tier: 'non_vital_batch',
      itemId: '#26',
      targetPath: 'D:/Repos/Ward-Flow/src/note.ts',
      batchApproval: batchReceipt,
    });
    assert.equal(r.status, 0, `adapter must allow approved batch targetPath: ${r.stdout} ${r.stderr}`);
    assert.equal(r.stdout.trim(), '');
  }

  // Regression: isDirectoryLikeHermesPath must allow real directories, reject extensionless files and .cmd/.bat/.exe shims,
  // and UNSAFE_MCP_TARGET_RE must detect camelCase verbs like get_deleteFile while allowing get_deployment_status.
  {
    const hermesDir = join(tmp, 'hermes-dir');
    mkdirSync(hermesDir);
    const dirBin = join(hermesDir, 'hermes');
    mkdirSync(dirBin);
    r = run('hermes', { tool_name: 'terminal', args: { command: dirBin } });
    assert.equal(r.status, 0, `actual hermes directory path must allow: ${r.stdout}`);

    const shimBase = join(tmp, 'hermes-shim');
    mkdirSync(shimBase);
    const extless = join(shimBase, 'hermes');
    writeFileSync(extless, '#!/bin/sh\necho hi\n');
    r = run('hermes', { tool_name: 'terminal', args: { command: extless } });
    assert.equal(r.status, 2, `extensionless file named hermes must block: ${r.stdout}`);

    const cmdBase = join(tmp, 'hermes-cmd-dir');
    mkdirSync(cmdBase);
    const cmdShim = join(cmdBase, 'hermes');
    writeFileSync(`${cmdShim}.cmd`, '@echo off\r\n');
    r = run('hermes', { tool_name: 'terminal', args: { command: cmdShim } });
    assert.equal(r.status, 2, `hermes.cmd shim without extension must block: ${r.stdout}`);

    r = run('antigravity', { tool_name: 'mcp__supabase__get_deployment_status', tool_input: { project_id: 'p' } }, { LOCALAPPDATA: tmp });
    assert.equal(r.status, 0, `supabase get_deployment_status must allow: ${r.stdout}`);
    assert.equal(r.stdout.trim(), '');

    r = run('antigravity', { tool_name: 'mcp__supabase__get_deleteFile', tool_input: { project_id: 'p' } }, { LOCALAPPDATA: tmp });
    assert.equal(JSON.parse(r.stdout).decision, 'ask', `supabase get_deleteFile must not allow as read-only: ${r.stdout}`);
  }

  // Private-session state guard fail-closed checks: only ENOENT counts as non-private;
  // damaged/non-object JSON, unreadable state paths, and .privacy_blocked.{txt,flag} markers across
  // conversationId/conversation_id/session_id/sessionId all deny cleanly.
  {
    const smCases = [
      ['healthy non-private JSON allows', { conversationId: 'conv-ok' }, d => writeFileSync(join(d, 'conv-ok.json'), JSON.stringify({ privacyBlocked: false })), 0, null],
      ['healthy UTF-8 BOM JSON allows', { conversationId: 'conv-bom' }, d => writeFileSync(join(d, 'conv-bom.json'), '\uFEFF' + JSON.stringify({ privacyBlocked: false })), 0, null],
      ['missing state file (ENOENT) allows', { conversationId: 'conv-missing' }, () => {}, 0, null],
      ['snake_case conversation_id private JSON denies', { conversation_id: 'conv-priv' }, d => writeFileSync(join(d, 'conv-priv.json'), JSON.stringify({ privacyBlocked: true })), 2, /private session/i],
      ['corrupt JSON fails closed', { conversationId: 'conv-bad' }, d => writeFileSync(join(d, 'conv-bad.json'), '{broken-json'), 2, /damaged or unreadable/i],
      ['null JSON fails closed', { conversationId: 'conv-null' }, d => writeFileSync(join(d, 'conv-null.json'), 'null'), 2, /damaged or unreadable/i],
      ['array JSON fails closed', { conversationId: 'conv-arr' }, d => writeFileSync(join(d, 'conv-arr.json'), '[]'), 2, /damaged or unreadable/i],
      ['directory at state path (EISDIR) fails closed', { conversationId: 'conv-dir' }, d => mkdirSync(join(d, 'conv-dir.json')), 2, /damaged or unreadable/i],
      ['privacy_blocked.txt marker denies', { conversationId: 'conv-txt' }, d => writeFileSync(join(d, 'conv-txt.privacy_blocked.txt'), '1'), 2, /private session/i],
      ['privacy_blocked.flag marker denies', { conversationId: 'conv-flag' }, d => writeFileSync(join(d, 'conv-flag.privacy_blocked.flag'), '1'), 2, /private session/i],
      ['whitespace conversationId falls back to default marker', { conversationId: '   ' }, d => writeFileSync(join(d, 'default.privacy_blocked.txt'), '1'), 2, /private session/i],
      ['session_id marker denies', { session_id: 'sess-only' }, d => writeFileSync(join(d, 'sess-only.privacy_blocked.flag'), '1'), 2, /private session/i],
      ['dual IDs with private session_id marker denies', { conversationId: 'conv-open', session_id: 'sess-priv' }, d => {
        writeFileSync(join(d, 'conv-open.json'), JSON.stringify({ privacyBlocked: false }));
        writeFileSync(join(d, 'sess-priv.privacy_blocked.txt'), '1');
      }, 2, /private session/i],
    ];
    for (let i = 0; i < smCases.length; i++) {
      const [label, idFields, setup, wantStatus, wantMsg] = smCases[i];
      const smHome = join(tmp, `sm-state-${i}`);
      const stateDir = join(smHome, '.gemini', 'config', 'supermemory', 'state');
      mkdirSync(stateDir, { recursive: true });
      setup(stateDir);
      r = run('antigravity', {
        hook_event_name: 'PreToolUse',
        tool_name: 'mcp__supermemory__add_memory',
        tool_input: { content: 'synthetic non-private note' },
        ...idFields,
      }, { HOME: smHome, USERPROFILE: smHome });
      assert.equal(r.status, wantStatus, `${label}: expected status ${wantStatus}, got ${r.status}: ${r.stdout} ${r.stderr}`);
      if (wantMsg) assert.match(r.stdout, wantMsg, `${label}: unexpected message: ${r.stdout}`);
    }

    const runSmState = (label, smHome, convId, wantStatus, wantMsg) => {
      const res = run('antigravity', {
        hook_event_name: 'PreToolUse',
        tool_name: 'mcp__supermemory__add_memory',
        tool_input: { content: 'synthetic non-private note' },
        conversationId: convId,
      }, { HOME: smHome, USERPROFILE: smHome });
      assert.equal(res.status, wantStatus, `${label}: expected status ${wantStatus}, got ${res.status}: ${res.stdout} ${res.stderr}`);
      if (wantMsg) assert.match(res.stdout, wantMsg, `${label}: unexpected message: ${res.stdout}`);
    };

    // 1. Fresh HOME with no .gemini directory allows cleanly.
    const freshHome = join(tmp, 'sm-fresh-home');
    mkdirSync(freshHome, { recursive: true });
    runSmState('fresh HOME without stateDir allows', freshHome, 'conv-fresh', 0, null);

    // 2. Regular file replacing stateDir fails closed.
    const fileStateHome = join(tmp, 'sm-state-is-file');
    mkdirSync(join(fileStateHome, '.gemini', 'config', 'supermemory'), { recursive: true });
    writeFileSync(join(fileStateHome, '.gemini', 'config', 'supermemory', 'state'), 'not-a-dir');
    runSmState('stateDir replaced by regular file fails closed', fileStateHome, 'conv-file-dir', 2, /damaged or unreadable/i);

    // 3. Regular file replacing ancestor directory fails closed.
    const fileAncestorHome = join(tmp, 'sm-ancestor-is-file');
    mkdirSync(join(fileAncestorHome, '.gemini', 'config'), { recursive: true });
    writeFileSync(join(fileAncestorHome, '.gemini', 'config', 'supermemory'), 'not-a-dir');
    runSmState('stateDir ancestor replaced by regular file fails closed', fileAncestorHome, 'conv-file-anc', 2, /damaged or unreadable/i);

    // 4. Valid symlink/junction at stateDir works for both non-private and private state files.
    const linkType = process.platform === 'win32' ? 'junction' : 'dir';
    const realStateDir = join(tmp, 'sm-real-state-dir');
    mkdirSync(realStateDir, { recursive: true });
    writeFileSync(join(realStateDir, 'conv-link-ok.json'), JSON.stringify({ privacyBlocked: false }));
    writeFileSync(join(realStateDir, 'conv-link-priv.json'), JSON.stringify({ privacyBlocked: true }));
    const linkStateHome = join(tmp, 'sm-state-valid-link');
    mkdirSync(join(linkStateHome, '.gemini', 'config', 'supermemory'), { recursive: true });
    symlinkSync(realStateDir, join(linkStateHome, '.gemini', 'config', 'supermemory', 'state'), linkType);
    runSmState('valid stateDir link with non-private JSON allows', linkStateHome, 'conv-link-ok', 0, null);
    runSmState('valid stateDir link with private JSON denies', linkStateHome, 'conv-link-priv', 2, /private session/i);

    // 5. Dangling symlink/junction at stateDir fails closed.
    const danglingDirHome = join(tmp, 'sm-state-dangling-dir');
    mkdirSync(join(danglingDirHome, '.gemini', 'config', 'supermemory'), { recursive: true });
    symlinkSync(join(tmp, 'sm-missing-dir-target'), join(danglingDirHome, '.gemini', 'config', 'supermemory', 'state'), linkType);
    runSmState('dangling stateDir link fails closed', danglingDirHome, 'conv-dang-dir', 2, /damaged or unreadable/i);

    // 6. Dangling symlink at <conv>.json fails closed.
    const danglingFileHome = join(tmp, 'sm-state-dangling-file');
    const danglingStateDir = join(danglingFileHome, '.gemini', 'config', 'supermemory', 'state');
    mkdirSync(danglingStateDir, { recursive: true });
    const danglingStateFile = join(danglingStateDir, 'conv-dang.json');
    const missingStateTarget = join(tmp, 'sm-missing-state-target.json');
    try {
      symlinkSync(missingStateTarget, danglingStateFile, 'file');
    } catch (symErr) {
      if (process.platform === 'win32' && symErr?.code === 'EPERM') {
        symlinkSync(missingStateTarget, danglingStateFile, 'junction');
      } else {
        throw symErr;
      }
    }
    runSmState('dangling state file symlink fails closed', danglingFileHome, 'conv-dang', 2, /damaged or unreadable/i);
  }

  // Interactive Antigravity App/IDE GUI sessions may prompt (decision: ask) even when
  // Windows User env HERMES_HEADLESS_NO_ASK=1 is inherited; CLI, subagents, unattended/cloud/Hermes
  // headless markers, and WA Health sends stay strictly denied.
  {
    const convId = '39d243bf-a7c8-4a3f-b1ff-2c549956f3d6';
    const guiAppPayload = (cmd = 'gcalendar mutate create --summary "Review" --attendee friend@example.com', extra = {}) => ({
      hookEventName: 'PreToolUse',
      conversationId: convId,
      rootConversationId: convId,
      transcriptPath: `C:\\Users\\joshs\\.gemini\\antigravity\\brain\\${convId}\\.system_generated\\logs\\transcript.jsonl`,
      artifactDirectoryPath: `C:\\Users\\joshs\\.gemini\\antigravity\\brain\\${convId}`,
      tool_name: 'run_command',
      toolCall: { name: 'run_command', args: { CommandLine: cmd } },
      ...extra,
    });
    const guiBaseEnv = {
      HERMES_HEADLESS_NO_ASK: '1',
      AGY_UNATTENDED: '',
      ANTIGRAVITY_HEADLESS_NO_ASK: '',
      PC_TASK_ORIGIN: '',
      HERMES_TASK_ORIGIN: '',
      HERMES_SESSION_PLATFORM: '',
      HERMES_BRIDGE_DEPTH: '',
      HERMES_CRON_SESSION: '',
      HERMES_SINGLE_QUERY_SESSION: '',
      HERMES_GATEWAY_SESSION: '',
      HERMES_EXEC_ASK: '',
      HERMES_YOLO_MODE: '',
    };

    // App GUI interactive payload -> ask
    r = run('antigravity', guiAppPayload(), guiBaseEnv);
    assert.equal(r.status, 0, `antigravity App GUI ask status: ${r.stdout} ${r.stderr}`);
    assert.equal(JSON.parse(r.stdout).decision, 'ask', `antigravity App GUI should ask: ${r.stdout}`);

    // IDE GUI interactive payload -> ask
    r = run('antigravity', guiAppPayload(undefined, {
      transcriptPath: `C:\\Users\\joshs\\.gemini\\antigravity-ide\\brain\\${convId}\\.system_generated\\logs\\transcript.jsonl`,
      artifactDirectoryPath: `C:\\Users\\joshs\\.gemini\\antigravity-ide\\brain\\${convId}`,
    }), guiBaseEnv);
    assert.equal(r.status, 0, `antigravity IDE GUI ask status: ${r.stdout} ${r.stderr}`);
    assert.equal(JSON.parse(r.stdout).decision, 'ask', `antigravity IDE GUI should ask: ${r.stdout}`);

    // WA Health recipient MUST stay hard-denied even in GUI interactive session
    r = run('antigravity', guiAppPayload('gmail mutate send --to doc@health.wa.gov.au --subject hi --body test'), guiBaseEnv);
    assert.equal(r.rawStatus, 0, `antigravity WA Health hard deny rawStatus: ${r.stdout} ${r.stderr}`);
    assert.equal(r.status, 2, `antigravity WA Health hard deny mapped status: ${r.stdout} ${r.stderr}`);
    assert.equal(JSON.parse(r.stdout).decision, 'deny', `antigravity WA Health must stay denied: ${r.stdout}`);

    // Deny cases under HERMES_HEADLESS_NO_ASK=1
    const agyDenyCases = [
      ['antigravity-cli path', guiAppPayload(undefined, {
        transcriptPath: `C:\\Users\\joshs\\.gemini\\antigravity-cli\\brain\\${convId}\\.system_generated\\logs\\transcript.jsonl`,
        artifactDirectoryPath: `C:\\Users\\joshs\\.gemini\\antigravity-cli\\brain\\${convId}`,
      }), guiBaseEnv],
      ['subagent rootConversationId mismatch', guiAppPayload(undefined, { rootConversationId: 'other-conv-12345678' }), guiBaseEnv],
      ['missing rootConversationId', guiAppPayload(undefined, { rootConversationId: undefined }), guiBaseEnv],
      ['null rootConversationId', guiAppPayload(undefined, { rootConversationId: null }), guiBaseEnv],
      ['empty rootConversationId', guiAppPayload(undefined, { rootConversationId: '' }), guiBaseEnv],
      ['whitespace rootConversationId', guiAppPayload(undefined, { rootConversationId: '   ' }), guiBaseEnv],
      ['mismatched brain conversationId path', guiAppPayload(undefined, {
        transcriptPath: 'C:\\Users\\joshs\\.gemini\\antigravity\\brain\\aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\\.system_generated\\logs\\transcript.jsonl',
        artifactDirectoryPath: 'C:\\Users\\joshs\\.gemini\\antigravity\\brain\\aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
      }), guiBaseEnv],
      ['path traversal in transcriptPath', guiAppPayload(undefined, {
        transcriptPath: `C:\\Users\\joshs\\.gemini\\antigravity\\brain\\${convId}\\..\\..\\..\\antigravity-cli\\x`,
        artifactDirectoryPath: '',
      }), guiBaseEnv],
      ['plain synthetic payload without GUI attestation', {
        tool_name: 'run_command',
        toolCall: { name: 'run_command', args: { CommandLine: 'gcalendar mutate create --summary "Review" --attendee friend@example.com' } },
      }, guiBaseEnv],
      ['AGY_UNATTENDED=1', guiAppPayload(), { ...guiBaseEnv, AGY_UNATTENDED: '1' }],
      ['ANTIGRAVITY_HEADLESS_NO_ASK=1', guiAppPayload(), { ...guiBaseEnv, ANTIGRAVITY_HEADLESS_NO_ASK: '1' }],
      ['PC_TASK_ORIGIN=hermes-cloud', guiAppPayload(), { ...guiBaseEnv, PC_TASK_ORIGIN: 'hermes-cloud' }],
      ['PC_TASK_ORIGIN=hermes-cloud even when HERMES_HEADLESS_NO_ASK unset', guiAppPayload(), { ...guiBaseEnv, HERMES_HEADLESS_NO_ASK: '', PC_TASK_ORIGIN: 'hermes-cloud' }],
      ['HERMES_TASK_ORIGIN=cloud', guiAppPayload(), { ...guiBaseEnv, HERMES_TASK_ORIGIN: 'cloud' }],
      ['HERMES_CRON_SESSION=1', guiAppPayload(), { ...guiBaseEnv, HERMES_CRON_SESSION: '1' }],
      ['HERMES_BRIDGE_DEPTH=1', guiAppPayload(), { ...guiBaseEnv, HERMES_BRIDGE_DEPTH: '1' }],
    ];
    for (const [label, payload, env] of agyDenyCases) {
      r = run('antigravity', payload, env);
      assert.equal(r.rawStatus, 0, `antigravity deny case (${label}) rawStatus exit 0: ${r.stdout} ${r.stderr}`);
      assert.equal(r.status, 2, `antigravity deny case (${label}) mapped status 2: ${r.stdout} ${r.stderr}`);
      assert.equal(JSON.parse(r.stdout).decision, 'deny', `antigravity deny case (${label}) must deny: ${r.stdout}`);
    }
  }

  const log = readFileSync(logPath, 'utf8');
  assert.match(log, /antigravity.*ask reason_code=/);
  assert.match(log, /antigravity.*refuse reason_code=/);
  assert.match(log, /grok.*refuse/);
  assert.match(log, /hermes.*ask/);
  assert.match(log, /hermes.*refuse/);
  console.log('PASS shared-guard-adapter fixtures');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
