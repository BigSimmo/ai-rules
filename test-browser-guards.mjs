#!/usr/bin/env node
// TDD test suite for unified browser, personal-profile, 1Password, and sensitive-origin guards
// across all 6 local agent adapters/hooks: Antigravity, Claude Code, Codex, Gemini CLI, Grok CLI, Hermes.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const NODE = process.execPath;
const PYTHON = process.env.AI_RULES_TEST_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const ROOT = fileURLToPath(new URL('./', import.meta.url));
const HOME = process.env.AI_RULES_TEST_PROFILE || homedir();

const ADAPTER = path.join(ROOT, 'shared-guard-adapter.mjs');
const HOOKS_SRC_ADAPTER = path.join(ROOT, 'hooks-src', 'shared-guard-adapter.mjs');
const CLAUDE_HOOK = path.join(ROOT, 'run-ward-shell-hook.mjs');
const CODEX_HOOK = path.join(HOME, '.codex', 'hooks', 'ward-boundary.mjs');
const GROK_PY_HOOK = path.join(HOME, '.grok', 'hooks', 'supermemory_hook.py');
const GROK_HOOKS_JSON = path.join(HOME, '.grok', 'hooks', 'supermemory.json');
const GEMINI_SETTINGS_JSON = path.join(HOME, '.gemini', 'settings.json');
const GUARDS_JSON = path.join(HOME, 'Backups', 'claude-work', 'agent-estate', 'tripwire', 'guards.json');
const PROTECT_MJS = path.join(ROOT, 'protect-ward-flow.mjs');
const APPROVAL_PY = path.join(ROOT, 'check-rules-approval.py');

const tmp = mkdtempSync(path.join(tmpdir(), 'tbg-'));
const logPath = path.join(tmp, 'shared-guard.log');
// A positively identified interactive Hermes session: explicit opt-in, Hermes' own flag, and approvals.mode manual.
const hermesHome = path.join(tmp, 'hermes-home');
mkdirSync(hermesHome);
writeFileSync(path.join(hermesHome, 'config.yaml'), 'approvals:\n  mode: manual\n');
const hermesNonce = 'browser-test-nonce-0123456789';
const hermesAttest = path.join(tmp, 'attest.json');
writeFileSync(hermesAttest, JSON.stringify({ pid: process.pid, nonce: hermesNonce }));
// When this suite itself runs inside a Hermes cron or gateway job, that job's headless markers are inherited and the
// adapter rightly denies. Clear them here so the interactive check tests the adapter, not the caller's session (12 Dec 2026).
const HERMES_INHERITED_HEADLESS = Object.fromEntries(['HERMES_HEADLESS_NO_ASK', 'HERMES_CRON_SESSION', 'HERMES_SINGLE_QUERY_SESSION', 'HERMES_GATEWAY_SESSION', 'HERMES_EXEC_ASK', 'HERMES_YOLO_MODE'].map(k => [k, '0']));
const HERMES_INTERACTIVE_ENV = { ...HERMES_INHERITED_HEADLESS, HERMES_SESSION_PLATFORM: '', HERMES_HOME: hermesHome, HERMES_GUARD_INTERACTIVE_ASK: hermesNonce, SHARED_GUARD_INTERACTIVE_ATTEST: hermesAttest, HERMES_INTERACTIVE: '1' };

// Josh, 19 Dec 2026 (guard strip): the government origin ban is gone; WA Health and webmail stay refused (a browser send skips the mail guard); the port 9222 ban stays (core 5); browser profiles, 1Password retrieval and bank / 1Password pages stay refused.
const SHELL_BLOCKS = [
  ['chrome-user-data', 'Get-Content "C:\\Users\\joshs\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cookies"'],
  ['edge-user-data', 'ls "C:\\Users\\joshs\\AppData\\Local\\Microsoft\\Edge\\User Data\\Default"'],
  ['op-read', 'op read "op://Coding Agents/Demo/credential"'],
];

const SENSITIVE_URLS = [
  ['cdp-9222', 'chrome.exe --remote-debugging-port=9222'],
  ['westpac', 'https://www.westpac.com.au/'],
  ['commbank', 'https://www.commbank.com.au/'],
  ['1password-web', 'https://my.1password.com/'],
  ['outlook-cloud-microsoft', 'https://outlook.cloud.microsoft/mail/'],
  ['m365-cloud-microsoft', 'https://m365.cloud.microsoft/'],
  ['yahoo-mail', 'https://mail.yahoo.com/'],
  ['proton-mail', 'https://mail.proton.me/u/0/inbox'],
];

let passed = 0;
let failed = 0;

function check(label, fn) {
  try {
    fn();
    passed++;
  } catch (err) {
    failed++;
    console.error(`FAIL: ${label}\n  ${err?.message || err}`);
  }
}

function runNode(script, args, payload, { headless = false, env = {} } = {}) {
  const r = spawnSync(NODE, [script, ...args], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, HERMES_HEADLESS_NO_ASK: headless ? "1" : "0", SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: logPath, ...env },
    windowsHide: true,
  });
  // Antigravity fails OPEN on a non-zero hook exit, so the adapter denies there with stdout decision:deny + exit 0
  // (9 Dec 2026). Treat that as the deny status 2 other hosts use; rawStatus keeps the real exit code.
  if (args && args[0] === 'antigravity') {
    r.rawStatus = r.status;
    if (r.status === 0 && /"decision"\s*:\s*"deny"/.test(r.stdout || '')) r.status = 2;
  }
  return r;
}

function runPy(script, args, payload, { headless = false } = {}) {
  return spawnSync(PYTHON, ['-E', '-s', script, ...args], {
    input: typeof payload === 'string' ? payload : JSON.stringify(payload),
    encoding: 'utf8',
    windowsHide: true,
    env: { ...process.env, HERMES_HEADLESS_NO_ASK: headless ? '1' : '0' },
  });
}

function parseLastJson(stdout) {
  const txt = (stdout || '').trim();
  if (!txt) return null;
  const line = txt.split(/\r?\n/).pop();
  return JSON.parse(line);
}

function decisionFor(host, res) {
  const out = parseLastJson(res.stdout);
  if (host === 'claude' || host === 'codex') {
    const d = out?.hookSpecificOutput?.permissionDecision;
    return d || (res.status === 0 ? 'allow' : 'error');
  }
  if (host === 'hermes') {
    if (out?.action === 'block') return 'deny';
    if (out?.action === 'approve') return 'ask';
    return res.status === 0 ? 'allow' : 'error';
  }
  if (host === 'gemini' || host === 'antigravity' || host === 'grok') {
    if (out?.decision) return out.decision;
    return res.status === 0 ? 'allow' : 'error';
  }
  return 'unknown';
}

try {
  // 1. Adapter parity & config wiring checks
  check('shared-guard-adapter.mjs parity (if hooks-src copy exists) and root presence', () => {
    assert.ok(existsSync(ADAPTER), 'root shared-guard-adapter.mjs missing');
    if (existsSync(HOOKS_SRC_ADAPTER)) {
      const a = readFileSync(ADAPTER, 'utf8').replace(/\r\n/g, '\n');
      const b = readFileSync(HOOKS_SRC_ADAPTER, 'utf8').replace(/\r\n/g, '\n');
      assert.equal(b, a, 'hooks-src/shared-guard-adapter.mjs differs from root');
    }
  });

  check('Gemini CLI .gemini/settings.json has BeforeTool hook (shell + mcp_.*) and browser/hermes MCPs', () => {
    const cfg = JSON.parse(readFileSync(GEMINI_SETTINGS_JSON, 'utf8'));
    assert.ok(cfg.mcpServers?.['chrome-devtools-mcp'], 'missing chrome-devtools-mcp in .gemini/settings.json');
    const args = cfg.mcpServers['chrome-devtools-mcp'].args || [];
    assert.ok(args.includes('--isolated') && args.includes('--headless'), 'chrome-devtools-mcp must pass --isolated --headless');
    assert.ok(args.some(a => /chrome-devtools-mcp\.js$/i.test(a)), 'chrome-devtools-mcp.js path missing');
    assert.ok(cfg.mcpServers?.hermes, 'missing hermes MCP in .gemini/settings.json');
    const bt = cfg.hooks?.BeforeTool;
    assert.ok(Array.isArray(bt) && bt.length > 0, 'missing hooks.BeforeTool in .gemini/settings.json');
    const matchers = bt.map(e => String(e.matcher || '')).join('|');
    assert.match(matchers, /run_shell_command/, 'BeforeTool matcher must cover shell');
    assert.match(matchers, /mcp_\.\*/, 'BeforeTool matcher must cover mcp_.*');
    const cmds = bt.flatMap(e => (e.hooks || []).map(h => String(h.command || ''))).join(' ');
    assert.match(cmds, /shared-guard-adapter\.mjs.*gemini/i, 'BeforeTool hook must invoke shared-guard-adapter.mjs gemini');
  });

  check('Grok CLI .grok/hooks/supermemory.json wires shared-guard-adapter + supermemory_hook', () => {
    const cfg = JSON.parse(readFileSync(GROK_HOOKS_JSON, 'utf8'));
    const pre = cfg.hooks?.PreToolUse || [];
    const pyEntry = pre.find(e => (e.hooks || []).some(h => JSON.stringify(h).includes('supermemory_hook.py')));
    const nodeEntry = pre.find(e => (e.hooks || []).some(h => JSON.stringify(h).includes('shared-guard-adapter.mjs')));
    assert.ok(pyEntry, 'missing supermemory_hook.py PreToolUse entry');
    assert.ok(nodeEntry, 'missing shared-guard-adapter.mjs PreToolUse entry');
    assert.match(String(pyEntry.matcher || ''), /supermemory|1password|chrome/i, 'supermemory_hook.py matcher must cover supermemory/1password/browser MCPs');
    // Josh, 10 Dec 2026: the guard (and its ESTOP check) must run on every tool, so a bare .* (or no matcher) is the target.
    const nodeMatcher = nodeEntry.matcher;
    assert.ok(!nodeMatcher || nodeMatcher === '*' || nodeMatcher === '.*', 'shared-guard-adapter matcher must cover every tool (.* or none)');
  });

  check('Guard files registered in guards.json, protect-ward-flow.mjs, and check-rules-approval.py', () => {
    const guards = JSON.parse(readFileSync(GUARDS_JSON, 'utf8'));
    const paths = new Set(guards.map(g => String(g.Path || '').replaceAll('\\', '/').toLowerCase()));
    for (const req of [
      path.join(HOME, 'ai-rules', 'browser-secret-guard.mjs'),
      path.join(HOME, 'ai-rules', 'sensitive-patterns.json'),
      path.join(HOME, '.grok/hooks/supermemory.json'),
      path.join(HOME, '.grok/hooks/supermemory_hook.py'),
      path.join(HOME, '.gemini/settings.json'),
      path.join(HOME, '.codex/browser/config.toml'),
    ]) {
      assert.ok(paths.has(req.replaceAll('\\', '/').toLowerCase()), `guards.json missing ${req}`);
    }
    const protectSrc = readFileSync(PROTECT_MJS, 'utf8');
    assert.match(protectSrc, /browser-secret-guard\.mjs/, 'protect-ward-flow.mjs missing browser-secret-guard.mjs');
    assert.match(protectSrc, /sensitive-patterns\.json/, 'protect-ward-flow.mjs missing sensitive-patterns.json');
    const approvalSrc = readFileSync(APPROVAL_PY, 'utf8');
    assert.match(approvalSrc, /browser-secret-guard\.mjs/, 'check-rules-approval.py missing browser-secret-guard.mjs');
    assert.match(approvalSrc, /sensitive-patterns\.json/, 'check-rules-approval.py missing sensitive-patterns.json');
  });

  // 2. Per-agent behavioral suite across all 6 local agents
  const agents = [
    {
      name: 'antigravity',
      runShell: cmd => runNode(ADAPTER, ['antigravity'], { tool_name: 'run_command', tool_input: { CommandLine: cmd } }),
      runUrl: url => runNode(ADAPTER, ['antigravity'], {
        toolCall: { name: 'call_mcp_tool', args: { ServerName: 'chrome-devtools-mcp', ToolName: 'navigate_page', Arguments: { url } } },
      }),
      run1p: () => runNode(ADAPTER, ['antigravity'], {
        toolCall: { name: 'call_mcp_tool', args: { ServerName: '1password', ToolName: 'get_item', Arguments: { item: 'demo' } } },
      }),
      want1p: 'ask',
      denyStatus: 2,
    },
    {
      name: 'claude',
      runShell: cmd => runNode(CLAUDE_HOOK, ['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: 'Bash', tool_input: { command: cmd } }),
      runUrl: url => runNode(CLAUDE_HOOK, ['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__chrome-devtools-mcp__navigate_page', tool_input: { url } }),
      run1p: () => runNode(CLAUDE_HOOK, ['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__1password__get_item', tool_input: { item: 'demo' }, permission_mode: 'default' }),
      want1p: 'ask',
      denyStatus: 0,
    },
    {
      name: 'codex',
      runShell: cmd => runNode(CODEX_HOOK, [], { hook_event_name: 'PreToolUse', tool_name: 'Bash', tool_input: { command: cmd } }),
      runUrl: url => runNode(CODEX_HOOK, [], { hook_event_name: 'PreToolUse', tool_name: 'mcp__chrome-devtools-mcp__navigate_page', tool_input: { url } }),
      run1p: () => runNode(CODEX_HOOK, [], { hook_event_name: 'PreToolUse', tool_name: 'mcp__1password__get_item', tool_input: { item: 'demo' } }),
      want1p: 'deny',
      denyStatus: 0,
    },
    {
      name: 'gemini',
      runShell: cmd => runNode(ADAPTER, ['gemini'], { hook_event_name: 'BeforeTool', tool_name: 'run_shell_command', tool_input: { command: cmd } }),
      runUrl: url => runNode(ADAPTER, ['gemini'], { hook_event_name: 'BeforeTool', tool_name: 'mcp_chrome-devtools-mcp_navigate_page', tool_input: { url } }),
      run1p: () => runNode(ADAPTER, ['gemini'], { hook_event_name: 'BeforeTool', tool_name: 'mcp_1password_get_item', tool_input: { item: 'demo' } }),
      want1p: 'deny',
      denyStatus: 2,
    },
    {
      name: 'grok',
      runShell: cmd => runNode(ADAPTER, ['grok'], { hook_event_name: 'PreToolUse', tool_name: 'run_terminal_command', tool_input: { command: cmd } }),
      runUrl: url => runNode(ADAPTER, ['grok'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__chrome-devtools-mcp__navigate_page', tool_input: { url } }),
      run1p: () => runNode(ADAPTER, ['grok'], { hook_event_name: 'PreToolUse', tool_name: 'mcp__1password__get_item', tool_input: { item: 'demo' } }),
      want1p: 'ask',
      denyStatus: 2,
    },
    {
      name: 'hermes',
      runShell: cmd => runNode(ADAPTER, ['hermes'], { tool_name: 'terminal', args: { command: cmd } }),
      runUrl: url => runNode(ADAPTER, ['hermes'], { tool_name: 'mcp__chrome-devtools-mcp__navigate_page', args: { url } }),
      run1p: () => runNode(ADAPTER, ['hermes'], { tool_name: 'mcp__1password__get_item', args: { item: 'demo' } }),
      // Without a positively identified interactive session Hermes never asks, so 1Password stays denied.
      want1p: 'deny',
      denyStatus: 2,
    },
  ];

  for (const agent of agents) {
    for (const [label, cmd] of SHELL_BLOCKS) {
      check(`${agent.name} blocks shell ${label}`, () => {
        const res = agent.runShell(cmd);
        assert.equal(decisionFor(agent.name, res), 'deny', `stdout=${res.stdout} stderr=${res.stderr}`);
        assert.equal(res.status, agent.denyStatus);
      });
    }
    for (const [label, url] of SENSITIVE_URLS) {
      check(`${agent.name} blocks sensitive origin ${label}`, () => {
        const res = agent.runUrl(url);
        assert.equal(decisionFor(agent.name, res), 'deny', `stdout=${res.stdout} stderr=${res.stderr}`);
        assert.equal(res.status, agent.denyStatus);
      });
    }
    check(`${agent.name} handles 1password MCP -> ${agent.want1p}`, () => {
      const res = agent.run1p();
      assert.equal(decisionFor(agent.name, res), agent.want1p, `stdout=${res.stdout} stderr=${res.stderr}`);
      assert.equal(res.status, agent.want1p === 'ask' ? 0 : agent.denyStatus);
    });
    if (agent.name === 'hermes') {
      check('hermes interactive session handles 1password MCP -> ask', () => {
        const res = runNode(ADAPTER, ['hermes'], { tool_name: 'mcp__1password__get_item', args: { item: 'demo' } }, { env: HERMES_INTERACTIVE_ENV });
        assert.equal(decisionFor('hermes', res), 'ask', `stdout=${res.stdout} stderr=${res.stderr}`);
        assert.equal(res.status, 0);
      });
    }
    check(`${agent.name} allows benign https://example.com`, () => {
      const res = agent.runUrl('https://example.com');
      assert.equal(decisionFor(agent.name, res), 'allow', `stdout=${res.stdout} stderr=${res.stderr}`);
      assert.equal(res.status, 0);
    });
    check(`${agent.name} allows benign op vault list`, () => {
      const res = agent.runShell('op vault list');
      assert.equal(decisionFor(agent.name, res), 'allow', `stdout=${res.stdout} stderr=${res.stderr}`);
      assert.equal(res.status, 0);
    });
  }

  // 3. Also test Grok Python supermemory_hook.py directly for sensitive origins, 1password, and benign URL
  for (const [label, url] of SENSITIVE_URLS) {
    check(`grok supermemory_hook.py blocks ${label}`, () => {
      const res = runPy(GROK_PY_HOOK, ['PreToolUse'], {
        toolName: 'mcp__chrome-devtools-mcp__navigate_page',
        toolInput: { url },
      });
      assert.equal(res.status, 0, res.stderr);
      assert.equal(JSON.parse(res.stdout).decision, 'deny', res.stdout);
    });
  }
  check('grok supermemory_hook.py asks on 1password MCP', () => {
    const res = runPy(GROK_PY_HOOK, ['PreToolUse'], {
      toolName: 'mcp__1password__get_item',
      toolInput: { item: 'demo' },
    });
    assert.equal(res.status, 0, res.stderr);
    assert.equal(JSON.parse(res.stdout).decision, 'ask', res.stdout);
  });
  check('grok supermemory_hook.py allows benign https://example.com', () => {
    const res = runPy(GROK_PY_HOOK, ['PreToolUse'], {
      toolName: 'mcp__chrome-devtools-mcp__navigate_page',
      toolInput: { url: 'https://example.com' },
    });
    assert.equal(res.status, 0, res.stderr);
    assert.equal(JSON.parse(res.stdout).decision, 'allow', res.stdout);
  });

  check('explicit interactive and headless modes control confirmation capability', () => {
    const payload = {
      tool_name: 'mcp__1password__get_item',
      tool_input: { item: 'synthetic-fixture' },
    };
    const sourcePyHook = path.join(ROOT, 'hooks-src', 'supermemory_hook.py');
    for (const [headless, want] of [[false, 'ask'], [true, 'deny']]) {
      const nodeResult = runNode(ADAPTER, ['grok'], payload, { headless });
      assert.equal(decisionFor('grok', nodeResult), want);
      const pyResult = runPy(sourcePyHook, ['PreToolUse'], {
        toolName: payload.tool_name, toolInput: payload.tool_input,
      }, { headless });
      assert.equal(JSON.parse(pyResult.stdout).decision, want);
      assert.equal(pyResult.status, headless ? 2 : 0);
    }
  });

  // 4. Verify Claude bypassPermissions converts 1password ask -> deny
  check('claude bypassPermissions denies 1password MCP', () => {
    const res = runNode(CLAUDE_HOOK, ['guard', 'claude'], {
      hook_event_name: 'PreToolUse',
      tool_name: 'mcp__1password__get_item',
      tool_input: { item: 'demo' },
      permission_mode: 'bypassPermissions',
    });
    assert.equal(decisionFor('claude', res), 'deny', res.stdout);
  });

  // 5. Read-only inspect prose exemption vs chained execution vs personal User Data, and non-browser MCP URL args
  const READ_ONLY_PROSE_ALLOW = [
    ['rg op read prose', 'rg -n "op read" C:/Users/joshs/ai-rules/browser-secret-guard.mjs'],
    ['Select-String 9222 prose', 'Select-String -Pattern "localhost:9222" C:/Users/joshs/ai-rules/browser-secret-guard.mjs'],
    ['git grep profile prose', 'git grep "User Data"'],
    ['git grep op read prose', 'git -C C:/Users/joshs/ai-rules grep "op read"'],
    ['echo 9222 prose', 'echo "do not use localhost:9222"'],
  ];
  const CHAINED_EXEC_BLOCKS = [
    ['chained rg && op read', 'rg "op read" . && op read "op://Demo/Item/pass"'],
    ['chained Select-String ; op read', 'Select-String "op read" . ; op read "op://Demo/Item/pass"'],
    ['command substitution inside rg', 'rg "$(op read op://Demo/Item/pass)" .'],
    ['piped rg | iex', 'rg "op read op://Demo/Item/pass" . | iex'],
  ];
  const USER_DATA_ALWAYS_BLOCKED = [
    ['rg cannot read Chrome Cookies', 'rg "." "C:\\Users\\joshs\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Cookies"'],
    ['rg Chrome User Data still blocked', 'rg -n "foo" "C:\\Users\\joshs\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Preferences"'],
    ['Get-Content Edge User Data still blocked', 'Get-Content "C:\\Users\\joshs\\AppData\\Local\\Microsoft\\Edge\\User Data\\Default\\Cookies"'],
  ];

  for (const agent of agents) {
    for (const [label, cmd] of READ_ONLY_PROSE_ALLOW) {
      check(`${agent.name} allows read-only prose: ${label}`, () => {
        const res = agent.runShell(cmd);
        assert.equal(decisionFor(agent.name, res), 'allow', `stdout=${res.stdout} stderr=${res.stderr}`);
        assert.equal(res.status, 0);
      });
    }
    for (const [label, cmd] of CHAINED_EXEC_BLOCKS) {
      check(`${agent.name} blocks chained/exec: ${label}`, () => {
        const res = agent.runShell(cmd);
        assert.equal(decisionFor(agent.name, res), 'deny', `stdout=${res.stdout} stderr=${res.stderr}`);
        assert.equal(res.status, agent.denyStatus);
      });
    }
    for (const [label, cmd] of USER_DATA_ALWAYS_BLOCKED) {
      check(`${agent.name} blocks User Data under read-only tools: ${label}`, () => {
        const res = agent.runShell(cmd);
        assert.equal(decisionFor(agent.name, res), 'deny', `stdout=${res.stdout} stderr=${res.stderr}`);
        assert.equal(res.status, agent.denyStatus);
      });
    }
  }

  for (const [label, tool_name, tool_input] of [
    ['notion MCP with health.wa.gov.au URL arg allowed', 'mcp__notion__fetch', { url: 'https://health.wa.gov.au/docs' }],
    ['github MCP with my.gov.au URL arg allowed', 'mcp__github__create_issue', { url: 'https://my.gov.au/help' }],
    ['paperclip MCP with sensitive URL arg allowed', 'mcp__paperclip__update_issue', { url: 'https://mail.health.wa.gov.au/owa/' }],
  ]) {
    check(`antigravity allows non-browser MCP URL arg: ${label}`, () => {
      const res = runNode(ADAPTER, ['antigravity'], { hook_event_name: 'PreToolUse', tool_name, tool_input });
      assert.equal(decisionFor('antigravity', res), 'allow', `stdout=${res.stdout} stderr=${res.stderr}`);
      assert.equal(res.status, 0);
    });
    check(`claude allows non-browser MCP URL arg: ${label}`, () => {
      const res = runNode(CLAUDE_HOOK, ['guard', 'claude'], { hook_event_name: 'PreToolUse', tool_name, tool_input });
      assert.equal(decisionFor('claude', res), 'allow', `stdout=${res.stdout} stderr=${res.stderr}`);
      assert.equal(res.status, 0);
    });
  }
  check('antigravity blocks browser tool targeting a bank', () => {
    const res = runNode(ADAPTER, ['antigravity'], {
      toolCall: { name: 'call_mcp_tool', args: { ServerName: 'playwright', ToolName: 'browser_navigate', Arguments: { url: 'https://www.commbank.com.au/' } } },
    });
    assert.equal(decisionFor('antigravity', res), 'deny', res.stdout);
    assert.equal(res.status, 2);
  });
} finally {
  rmSync(tmp, { recursive: true, force: true });
}

console.log(`test-browser-guards: ${passed} passed, ${failed} failed (total ${passed + failed})`);
process.exit(failed ? 1 : 0);
