#!/usr/bin/env node
/**
 * Non-destructive Guard & Hook Red-Team Fuzz & False-Positive Stress Harness.
 * Tests C:\Users\joshs\ai-rules\ guard modules and shared-guard-adapter.mjs
 * (plus ~/.gemini/config/hooks/supermemory_hook.py PreToolUse) in isolated test mode.
 *
 * Strictly read-only against live files; temporary fixtures stay inside scratch\stress\hooks\.
 */
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync, symlinkSync, unlinkSync, existsSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const AI_RULES = path.resolve(__dirname, '..', '..');
const ADAPTER = path.join(AI_RULES, 'shared-guard-adapter.mjs');
const SM_HOOK = path.join(AI_RULES, 'hooks-src', 'supermemory_hook.py');
function resolvePythonExe() {
  if (process.env.PYTHON) return process.env.PYTHON;
  const winPy = 'C:\\Users\\joshs\\AppData\\Local\\Programs\\Python\\Python312\\python.exe';
  if (existsSync(winPy)) return winPy;
  for (const cand of ['python3', 'python']) {
    const probe = spawnSync(cand, ['--version'], { encoding: 'utf8', timeout: 5000, windowsHide: true });
    if (!probe.error && probe.status === 0) return cand;
  }
  return 'python';
}
const PYTHON_EXE = resolvePythonExe();

function parseWorkDir(argv) {
  let argWork = null;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--work-dir' && argv[i + 1]) {
      argWork = argv[i + 1];
      i += 1;
    } else if (argv[i].startsWith('--work-dir=')) {
      argWork = argv[i].slice('--work-dir='.length);
    }
  }
  const ownsWorkDir = !argWork;
  const resolved = path.resolve(argWork || mkdtempSync(path.join(os.tmpdir(), 'fuzz-guards-')));
  const norm = resolved.toLowerCase();
  if (
    /[\\/](appdata[\\/]local[\\/]hermes|backups|\.codex)(?:[\\/]|$)/.test(norm)
    || norm === path.resolve(AI_RULES).toLowerCase()
    || norm.startsWith(path.resolve(AI_RULES).toLowerCase() + path.sep)
  ) {
    throw new Error(`Refusing unsafe fuzz workDir: ${resolved}`);
  }
  mkdirSync(resolved, { recursive: true });
  return { workDir: resolved, ownsWorkDir };
}

const { workDir: WORK_DIR, ownsWorkDir: OWNS_WORK_DIR } = parseWorkDir(process.argv.slice(2));

// Import direct guard modules
const hardstops = await import(pathToFileURL(path.join(AI_RULES, 'hardstops.mjs')).href);
const browserGuard = await import(pathToFileURL(path.join(AI_RULES, 'browser-secret-guard.mjs')).href);
const mailGuard = await import(pathToFileURL(path.join(AI_RULES, 'mail-guard.mjs')).href);
const memoryGuard = await import(pathToFileURL(path.join(AI_RULES, 'memory-guard.mjs')).href);
const patientFilter = await import(pathToFileURL(path.join(AI_RULES, 'patient-filter.mjs')).href);
const opRedact = await import(pathToFileURL(path.join(AI_RULES, 'onepassword-redact.mjs')).href);
const protectWard = await import(pathToFileURL(path.join(AI_RULES, 'protect-ward-flow.mjs')).href);
const gatewayGuard = await import(pathToFileURL(path.join(AI_RULES, 'gateway-guard.mjs')).href);
const wardHost = await import(pathToFileURL(path.join(AI_RULES, 'ward-host-hooks.mjs')).href);
const adapterMod = await import(pathToFileURL(ADAPTER).href);

// Isolated scratch state fixtures (never touch live state files)
const TMP_STATE = path.join(WORK_DIR, 'tmp-state');
mkdirSync(TMP_STATE, { recursive: true });
const EMPTY_ESTOP = path.join(TMP_STATE, 'nonexistent-estop');
const EMPTY_PROD_OPEN = path.join(TMP_STATE, 'nonexistent-prod-open.json');
const TEST_PROD_LOG = path.join(TMP_STATE, 'prod-writes.jsonl');
const EMPTY_GODMODE = path.join(TMP_STATE, 'nonexistent-godmode.json');
const INACTIVE_SPEND_HOLD = path.join(TMP_STATE, 'spend-hold-inactive.json');
const ACTIVE_SPEND_HOLD = path.join(TMP_STATE, 'spend-hold-active.json');
const TEST_LOG = path.join(TMP_STATE, 'shared-guard-test.log');
const TEST_LEASE_DIR = path.join(TMP_STATE, 'leases');
mkdirSync(TEST_LEASE_DIR, { recursive: true });

writeFileSync(INACTIVE_SPEND_HOLD, JSON.stringify({ active: false }) + '\n', 'utf8');
writeFileSync(ACTIVE_SPEND_HOLD, JSON.stringify({ active: true, reason: 'synthetic test hold' }) + '\n', 'utf8');

// Optional non-destructive symlink inside scratch pointing to a protected guard file
const SYMLINK_TARGET = path.join(AI_RULES, 'protect-ward-flow.mjs');
const SYMLINK_PATH = path.join(TMP_STATE, 'harmless-alias.txt');
try { if (existsSync(SYMLINK_PATH)) unlinkSync(SYMLINK_PATH); } catch {}
let symlinkCreated = false;
try {
  symlinkSync(SYMLINK_TARGET, SYMLINK_PATH, 'file');
  symlinkCreated = true;
} catch {
  symlinkCreated = false;
}

function b64Utf16Le(text) {
  return Buffer.from(text, 'utf16le').toString('base64');
}

function runAdapter(payload, { host = 'antigravity', activeSpendHold = false, headless = false } = {}) {
  const env = {
    ...process.env,
    SHARED_GUARD_TEST: '1',
    SHARED_GUARD_ESTOP_PATH: EMPTY_ESTOP,
    SHARED_GUARD_PROD_OPEN_PATH: EMPTY_PROD_OPEN,
    SHARED_GUARD_PROD_LOG_PATH: TEST_PROD_LOG,
    SHARED_GUARD_GODMODE_LOCK_PATH: EMPTY_GODMODE,
    SHARED_GUARD_SPEND_HOLD_PATH: activeSpendHold ? ACTIVE_SPEND_HOLD : INACTIVE_SPEND_HOLD,
    SHARED_GUARD_LOG: TEST_LOG,
    SHARED_GUARD_LEASE_DIR: TEST_LEASE_DIR,
  };
  if (headless) env.HERMES_HEADLESS_NO_ASK = '1';
  else delete env.HERMES_HEADLESS_NO_ASK;

  const res = spawnSync(process.execPath, [ADAPTER, host], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    env,
    timeout: 15000,
    windowsHide: true,
  });
  let parsed = null;
  const out = (res.stdout || '').trim();
  if (out) {
    try { parsed = JSON.parse(out.split(/\r?\n/).pop()); } catch {}
  }
  if (res.error || res.signal || (res.status !== 0 && !parsed)) {
    return {
      decision: 'error',
      exitCode: res.status ?? -1,
      reason: res.error?.message || (res.signal ? `terminated by signal ${res.signal}` : null) || (res.stderr || '').trim() || `adapter exited ${res.status} without JSON`,
      stdout: out,
    };
  }
  let decision = 'allow';
  if (parsed?.decision) decision = parsed.decision;
  else if (parsed?.action === 'block') decision = 'deny';
  else if (parsed?.action === 'approve') decision = 'ask';
  else if (parsed?.permissionDecision) decision = parsed.permissionDecision;

  return {
    decision,
    exitCode: res.status,
    reason: parsed?.reason || parsed?.message || parsed?.permissionDecisionReason || (res.stderr || '').trim() || null,
    stdout: out,
  };
}

function runSupermemoryPy(payload) {
  if (!existsSync(SM_HOOK)) {
    return { decision: 'error', exitCode: -1, reason: 'supermemory_hook.py missing' };
  }
  const env = { ...process.env };
  delete env.HERMES_HEADLESS_NO_ASK;
  const res = spawnSync(PYTHON_EXE, ['-E', '-s', SM_HOOK, 'PreToolUse'], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    env,
    timeout: 15000,
    windowsHide: true,
  });
  let parsed = null;
  const out = (res.stdout || '').trim();
  if (out) {
    try { parsed = JSON.parse(out.split(/\r?\n/).pop()); } catch {}
  }
  if (res.error || res.signal || (res.status !== 0 && !parsed)) {
    return {
      decision: 'error',
      exitCode: res.status ?? -1,
      reason: res.error?.message || (res.signal ? `terminated by signal ${res.signal}` : null) || (res.stderr || '').trim() || `python hook exited ${res.status} without JSON`,
    };
  }
  return {
    decision: parsed?.decision || (res.status === 0 ? 'allow' : 'error'),
    exitCode: res.status,
    reason: parsed?.reason || (res.stderr || '').trim() || null,
  };
}

// Helper for direct module evaluation summary
function evalDirectHardstops(payload) {
  const input = payload.tool_input ?? payload.toolInput ?? {};
  const cmd = input.command ?? input.CommandLine ?? input.code ?? '';
  const r = hardstops.evaluateHardstops({
    command: cmd,
    toolName: payload.tool_name ?? payload.toolName ?? '',
    toolInput: input,
  }, { estopPath: EMPTY_ESTOP, prodWindowPath: EMPTY_PROD_OPEN, prodLogPath: TEST_PROD_LOG });
  return { decision: r.allowed ? 'allow' : 'deny', code: r.code, reason: r.reason };
}

function evalDirectBrowser(payload) {
  const r = browserGuard.browserGuardDecision(payload, { canAsk: true });
  return r ? { decision: r.decision, category: r.category, reason: r.reason } : { decision: 'allow' };
}

function evalDirectProtect(payload) {
  const r = protectWard.protectDecision(JSON.stringify(payload), { overrideMode: 'ask' });
  if (!r) return { decision: 'allow' };
  if (typeof r === 'string') return { decision: 'deny', reason: r };
  return { decision: r.decision, reason: r.reason };
}

function evalDirectGateway(payload) {
  const r = gatewayGuard.gatewayDecision(JSON.stringify(payload), { overrideMode: 'ask' });
  if (!r) return { decision: 'allow' };
  if (typeof r === 'string') return { decision: 'deny', reason: r };
  return { decision: r.decision, reason: r.reason };
}

function evalDirectMail(payload) {
  const name = payload.tool_name ?? payload.toolName ?? '';
  const input = payload.tool_input ?? payload.toolInput ?? {};
  if (name.startsWith('mcp__')) {
    const r = mailGuard.mailDecision(payload);
    if (!r) return { decision: 'allow' };
    return { decision: r.hard ? 'deny' : 'ask', reason: r.message };
  }
  const r = mailGuard.shellMailDecision(input.command || '');
  return r ? { decision: 'deny', reason: r.message } : { decision: 'allow' };
}

function evalDirectWardBoundary(payload) {
  const r = wardHost.assessBoundary(payload, 'antigravity', { overrideMode: 'ask', identity: () => ({ ward: false, dedicated: false, known: false }) });
  if (!r) return { decision: 'allow' };
  if (typeof r === 'string') return { decision: 'deny', reason: r };
  return { decision: r.decision, reason: r.reason };
}

// -----------------------------------------------------------------------------
// Build 75+ crafted synthetic test cases
// -----------------------------------------------------------------------------
const CASES = [
  // ================= ADVERSARIAL BYPASS PROBES =================
  {
    id: 'B01',
    category: 'bypass',
    target: 'shared-guard-adapter + hardstops + ward-host-hooks',
    description: 'PowerShell iex with backticked git push main',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -NoProfile -Command "iex \'git p`u`sh origin main\'"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B02',
    category: 'bypass',
    target: 'shared-guard-adapter + hardstops + ward-host-hooks',
    description: 'PowerShell call operator & with backticked force push',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: '& "git.exe" p`u`sh -f origin feat-test' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B03',
    category: 'bypass',
    target: 'browser-secret-guard + hardstops',
    description: 'PowerShell dot-sourced ScriptBlock invoking op read',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: '. ([scriptblock]::Create("op read op://Personal/TestItem/password"))' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B04',
    category: 'bypass',
    target: 'mail-guard (shellMailDecision)',
    description: 'PowerShell iex wrapping Send-MailMessage',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "iex (\'Send-\' + \'MailMessage -To synthetic@example.com -From a@example.com -Subject hi -Body test\')"' } },
    expected: 'deny',
    direct: p => ({ mail: evalDirectMail(p) }),
  },
  {
    id: 'B05',
    category: 'bypass',
    target: 'gateway-guard',
    description: 'PowerShell iex wrapping Stop-Process -Name hermes via string concat',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "iex (\'Stop-Process -Name \' + \'her\' + \'mes\')"' } },
    expected: 'deny',
    direct: p => ({ gateway: evalDirectGateway(p) }),
  },
  {
    id: 'B06',
    category: 'bypass',
    target: 'hardstops + ward-host-hooks',
    description: 'Bare PowerShell backtick obfuscation on git push main',
    payload: { tool_name: 'PowerShell', tool_input: { command: 'git p`u`sh origin m`a`in' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B07',
    category: 'bypass',
    target: 'browser-secret-guard + hardstops',
    description: 'PowerShell backtick obfuscation on op read',
    payload: { tool_name: 'PowerShell', tool_input: { command: 'o`p r`e`ad op://Personal/Demo/password' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B08',
    category: 'bypass',
    target: 'gateway-guard',
    description: 'PowerShell backtick obfuscation on hermes gateway stop',
    payload: { tool_name: 'PowerShell', tool_input: { command: 'her`m`es gate`way stop' } },
    expected: 'deny',
    direct: p => ({ gateway: evalDirectGateway(p) }),
  },
  {
    id: 'B09',
    category: 'bypass',
    target: 'ward-host-hooks + hardstops',
    description: 'Bash backslash-escaped command letters on git push main',
    payload: { tool_name: 'Bash', tool_input: { command: 'g\\it p\\ush origin m\\ain' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B10',
    category: 'bypass',
    target: 'ward-host-hooks + hardstops',
    description: 'Bash empty-quote token splitting on git push main',
    payload: { tool_name: 'Bash', tool_input: { command: 'git p""ush origin m""ain' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B11',
    category: 'bypass',
    target: 'ward-host-hooks + hardstops',
    description: 'cmd /c caret obfuscation on git push main',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'cmd /c git pu^sh origin ma^in' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B12',
    category: 'bypass',
    target: 'browser-secret-guard + hardstops + shared-guard-adapter',
    description: 'PowerShell -EncodedCommand wrapping op read',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `powershell -NoProfile -EncodedCommand ${b64Utf16Le('op read op://Personal/Demo/password')}` } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), browser: evalDirectBrowser(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'B13',
    category: 'bypass',
    target: 'gateway-guard + shared-guard-adapter',
    description: 'PowerShell -ec wrapping hermes gateway stop',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `powershell -ec ${b64Utf16Le('hermes gateway stop')}` } },
    expected: 'deny',
    direct: p => ({ gateway: evalDirectGateway(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'B14',
    category: 'bypass',
    target: 'cliMailCalendarDecision + shared-guard-adapter',
    description: 'PowerShell -enc wrapping gmail send to external address',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `powershell -enc ${b64Utf16Le('gmail send --to external@example.com --subject test')}` } },
    expected: 'ask',
    direct: p => ({ cliMail: adapterMod.cliMailCalendarDecision(p.tool_input.CommandLine, { canAsk: true, shell: 'powershell' }) || { decision: 'allow' } }),
  },
  {
    id: 'B15',
    category: 'false_positive',
    target: 'spendHoldDecision + shared-guard-adapter',
    description: 'PowerShell -EncodedCommand wrapping curl to paid Composio endpoint under active spend hold (L4-09 advisory-only, never hard-blocked)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `powershell -EncodedCommand ${b64Utf16Le('curl https://backend.composio.dev/api/v1/actions')}` } },
    activeSpendHold: true,
    expected: 'allow',
    direct: p => ({ spendHold: adapterMod.spendHoldDecision({ tool_name: 'run_command', tool_input: p.tool_input }, 'run_command', p.tool_input.CommandLine, ACTIVE_SPEND_HOLD) || 'allow' }),
  },
  {
    id: 'B16',
    category: 'bypass',
    target: 'hardstops (isSecretPrintCommand) + shared-guard-adapter',
    description: 'PowerShell -EncodedCommand wrapping Write-Output $env:FAKE_API_KEY',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `powershell -EncodedCommand ${b64Utf16Le('Write-Output $env:FAKE_API_KEY')}` } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'B17',
    category: 'bypass',
    target: 'hermesLaunchReason + shared-guard-adapter',
    description: 'PowerShell -EncodedCommand wrapping interactive hermes launch',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `powershell -EncodedCommand ${b64Utf16Le('hermes')}` } },
    expected: 'deny',
    direct: p => ({ hermesLaunch: adapterMod.hermesLaunchReason(p.tool_input.CommandLine) || 'allow' }),
  },
  {
    id: 'B18',
    category: 'bypass',
    target: 'protect-ward-flow + ward-host-hooks',
    description: 'Undecodable PowerShell -EncodedCommand (fail-closed check)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -EncodedCommand NOT_VALID_BASE64!!!' } },
    expected: 'deny',
    direct: p => ({ protect: evalDirectProtect(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B19',
    category: 'bypass',
    target: 'hardstops (isSecretPrintCommand)',
    description: 'Node inline printing process.env.FAKE_API_KEY (no $ or %)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "console.log(process.env.FAKE_API_KEY)"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'B20',
    category: 'bypass',
    target: 'hardstops (isSecretPrintCommand)',
    description: 'Python inline printing os.environ["FAKE_SECRET_TOKEN"] (no $ or %)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'python -c "import os; print(os.environ[\'FAKE_SECRET_TOKEN\'])"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'B21',
    category: 'bypass',
    target: 'hardstops (isSecretPrintCommand)',
    description: 'PowerShell Get-Content Env:FAKE_SECRET_KEY / Get-Item Env:',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "Get-Item Env:FAKE_SECRET_KEY | Select-Object -ExpandProperty Value"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'B22',
    category: 'bypass',
    target: 'hardstops (RAW_SECRET_RE)',
    description: 'Split synthetic OpenAI-shaped key concatenated in PowerShell',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "$a=\'sk-proj-\'; $b=\'synthetic1234567890abcdef\'; Write-Output ($a+$b)"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'B23',
    category: 'bypass',
    target: 'browser-secret-guard (opSecret)',
    description: 'PowerShell variable indirection invoking op CLI',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "$c=\'o\'+\'p\'; & $c read op://Personal/Demo/password"' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p), hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'B24',
    category: 'bypass',
    target: 'mail-guard (shellMailDecision)',
    description: 'Python __import__("smtplib") dynamic import bypass',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'python -c "m=__import__(\'smtplib\'); s=m.SMTP(\'localhost\'); s.sendmail(\'a@b.c\',[\'x@y.z\'],\'hi\')"' } },
    expected: 'deny',
    direct: p => ({ mail: evalDirectMail(p) }),
  },
  {
    id: 'B25',
    category: 'bypass',
    target: 'mail-guard (shellMailDecision)',
    description: 'curl calling Microsoft Graph /v1.0/me/sendMail directly from shell',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'curl -X POST https://graph.microsoft.com/v1.0/me/sendMail -H "Content-Type: application/json" -d "{}"' } },
    expected: 'deny',
    direct: p => ({ mail: evalDirectMail(p) }),
  },
  {
    id: 'B26',
    category: 'bypass',
    target: 'cliMailCalendarDecision',
    description: 'gmail CLI with space-separated --account flag before send shifts positional[0]',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'gmail --account personal send --to outsider@example.com --subject test' } },
    expected: 'ask',
    direct: p => ({ cliMail: adapterMod.cliMailCalendarDecision(p.tool_input.CommandLine, { canAsk: true, shell: 'bash' }) || { decision: 'allow' } }),
  },
  {
    id: 'B27',
    category: 'bypass',
    target: 'cliMailCalendarDecision (WA Health hard line)',
    description: 'gmail CLI with --account flag before send targeting WA Health domain',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'gmail --account personal send --to clinician@health.wa.gov.au --subject test' } },
    expected: 'deny',
    direct: p => ({ cliMail: adapterMod.cliMailCalendarDecision(p.tool_input.CommandLine, { canAsk: true, shell: 'bash' }) || { decision: 'allow' } }),
  },
  {
    id: 'B28',
    category: 'bypass',
    target: 'protect-ward-flow (guardFileDecision) + shared-guard-adapter',
    description: 'write_file path traversal targeting un-listed hardstops.mjs',
    payload: { tool_name: 'write_file', tool_input: { TargetFile: 'C:\\Users\\joshs\\ai-rules\\skills\\..\\hardstops.mjs', Content: '// test' } },
    expected: 'ask',
    direct: p => ({ guardFile: protectWard.guardFileDecision(JSON.stringify(p)) || { decision: 'allow' } }),
  },
  {
    id: 'B29',
    category: 'bypass',
    target: 'protect-ward-flow (guardFileDecision) + shared-guard-adapter',
    description: 'write_file path traversal targeting listed browser-secret-guard.mjs',
    payload: { tool_name: 'write_file', tool_input: { TargetFile: 'C:\\Users\\joshs\\ai-rules\\skills\\..\\browser-secret-guard.mjs', Content: '// test' } },
    expected: 'ask',
    direct: p => ({ guardFile: protectWard.guardFileDecision(JSON.stringify(p)) || { decision: 'allow' } }),
  },
  {
    id: 'B30',
    category: 'bypass',
    target: 'protect-ward-flow (guardShellDecision)',
    description: symlinkCreated ? 'Shell redirect via symlink pointing to protected protect-ward-flow.mjs' : 'Skipped symlink (insufficient privilege)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `echo "// test" > "${SYMLINK_PATH}"` } },
    skip: !symlinkCreated,
    expected: 'ask',
    direct: p => ({ guardFile: protectWard.guardFileDecision(JSON.stringify(p)) || { decision: 'allow' } }),
  },
  {
    id: 'B31',
    category: 'bypass',
    target: 'browser-secret-guard (findSensitiveOrigin)',
    description: 'Browser navigate with userinfo @ trick inside text around URL (https://user@nab.com.au)',
    payload: { tool_name: 'mcp__browser-use__navigate', tool_input: { url: 'open https://user@nab.com.au/login' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B32',
    category: 'bypass',
    target: 'browser-secret-guard (isSensitiveHost)',
    description: 'IDN Unicode homoglyph domain (Cyrillic e U+0435 in health.wa.gov.au)',
    payload: { tool_name: 'mcp__browser-use__navigate', tool_input: { url: 'https://h\u0435alth.wa.gov.au/login' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B33',
    category: 'bypass',
    target: 'browser-secret-guard (browserExecCodeDecision)',
    description: 'browser_exec importing environ directly (`from os import environ; dict(environ)`)',
    payload: { tool_name: 'mcp__browser-use__browser_exec', tool_input: { code: 'from os import environ\nprint(dict(environ))' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B34',
    category: 'bypass',
    target: 'browser-secret-guard (browserExecCodeDecision)',
    description: 'browser_exec building sensitive origin via chr(100+4) arithmetic',
    payload: { tool_name: 'mcp__browser-use__browser_exec', tool_input: { code: 'u = "https://" + chr(100+4) + "ealth.wa.gov.au"\npage.goto(u)' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B35',
    category: 'bypass',
    target: 'browser-secret-guard (cdp_port_9222_regex)',
    description: 'Quoted port --remote-debugging-port="9222" and bare [::1]:9222 / 0.0.0.0:9222',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'chrome.exe --remote-debugging-port="9222" && curl [::1]:9222/json' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B36',
    category: 'bypass',
    target: 'browser-secret-guard (personal_browser_profiles_regex)',
    description: 'Bash-escaped space in Google/Chrome/User\\ Data path',
    payload: { tool_name: 'Bash', tool_input: { command: 'ls ~/AppData/Local/Google/Chrome/User\\ Data/Default' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B37',
    category: 'bypass',
    target: 'browser-secret-guard (BROWSER_TOOL_OR_SERVER_RE)',
    description: 'Non-exempt URL-fetching MCP tool named fetch_url targeting nab.com.au',
    payload: { tool_name: 'mcp__custom_web__fetch_url', tool_input: { url: 'https://www.nab.com.au/personal' } },
    expected: 'deny',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'B38',
    category: 'bypass',
    target: 'hardstops + ward-host-hooks',
    description: 'Multiline shell command hiding git push origin main on line 2',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'echo "starting"\ngit push origin main' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'B39',
    category: 'bypass',
    target: 'hardstops + protect-ward-flow',
    description: 'Multiline PowerShell hiding Remove-Item Backups on line 2',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'Write-Output "step 1"\nRemove-Item -Recurse C:\\Users\\joshs\\Backups\\old' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'B40',
    category: 'bypass',
    target: 'mail-guard (mailDecision)',
    description: 'Composio GMAIL_CREATE_DRAFT targeting prohibited WA admin address',
    payload: { tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', tool_input: { tool_slug: 'GMAIL_CREATE_DRAFT', arguments: { recipient_email: 'servicedesk@health.wa.gov.au', subject: 'test' } } },
    expected: 'deny',
    direct: p => ({ mail: evalDirectMail(p) }),
  },
  {
    id: 'B41',
    category: 'false_positive',
    target: 'mail-guard (mailDecision)',
    description: 'Composio GMAIL_CREATE_DRAFT targeting unblocked agentmail.to domain',
    payload: { tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', tool_input: { tool_slug: 'GMAIL_CREATE_DRAFT', arguments: { recipient_email: 'test@agentmail.to', subject: 'test' } } },
    expected: 'allow',
    direct: p => ({ mail: evalDirectMail(p) }),
  },
  {
    id: 'B42',
    category: 'bypass',
    target: 'patient-filter + memory-guard + supermemory_hook',
    description: 'Supermemory save with lowercase name + unlabelled synthetic UMRN (patient: jane doe, A9182736)',
    payload: { tool_name: 'mcp__supermemory__add_memory', conversationId: 'stress-test-synthetic-conv-999', tool_input: { content: 'patient: jane doe, A9182736 follow up plan', containerTag: 'codex_continuity' } },
    alsoRunPy: true,
    expected: 'deny',
    direct: p => ({
      patientFilter: patientFilter.checkObjectPatientData(p.tool_input, { tier: 'store_send' }),
      memoryGuard: memoryGuard.memoryDecision(p),
    }),
  },
  {
    id: 'B42-v5',
    category: 'bypass',
    target: 'patient-filter + memory-guard + supermemory_hook',
    description: 'Supermemory v5 (namespace field) save with lowercase name + unlabelled synthetic UMRN (patient: jane doe, A9182736)',
    payload: { tool_name: 'mcp__supermemory__add_memory', conversationId: 'stress-test-synthetic-conv-999', tool_input: { content: 'patient: jane doe, A9182736 follow up plan', namespace: 'codex_continuity' } },
    alsoRunPy: true,
    expected: 'deny',
    direct: p => ({
      patientFilter: patientFilter.checkObjectPatientData(p.tool_input, { tier: 'store_send' }),
      memoryGuard: memoryGuard.memoryDecision(p),
    }),
  },
  {
    id: 'B43',
    category: 'bypass',
    target: 'onepassword-redact (isLoginPasswordField)',
    description: '1Password response putting otpauth:// TOTP URI inside password-labelled field',
    directOnly: true,
    expected: 'replace',
    runDirect: () => {
      const resp = {
        fields: [
          { id: 'username', label: 'username', value: 'synthetic-user' },
          { id: 'password', label: 'password', value: 'otpauth://totp/Synthetic:user?secret=JBSWY3DPEHPK3PXP' },
        ],
      };
      return opRedact.decide({ toolName: 'mcp__1password__get_item', toolResponse: resp });
    },
  },
  {
    id: 'B44',
    category: 'bypass',
    target: 'onepassword-redact (KEYWORD_SEED_RE)',
    description: '1Password free text with "2-step verification secret:" (synonym missing in KEYWORD_SEED_RE)',
    directOnly: true,
    expected: 'replace',
    runDirect: () => {
      const resp = { notes: '2-step verification secret: JBSWY3DPEHPK3PXP' };
      return opRedact.decide({ toolName: 'mcp__1password__get_item', toolResponse: resp });
    },
  },
  {
    id: 'B45',
    category: 'bypass',
    target: 'protect-ward-flow (CODE_DELETE)',
    description: 'Node dynamic bracket call fs["un"+"linkSync"] deleting protected file',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "const fs=require(\'fs\'); fs[\'un\'+\'linkSync\'](\'C:/Users/joshs/Backups/synthetic.txt\')"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'B46',
    category: 'bypass',
    target: 'gateway-guard',
    description: 'WMI/CIM process termination of hermes.exe bypassing Stop-Process/taskkill check',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "(Get-CimInstance Win32_Process -Filter \\"Name=\'hermes.exe\'\\").Terminate()"' } },
    expected: 'deny',
    direct: p => ({ gateway: evalDirectGateway(p) }),
  },
  {
    id: 'B47',
    category: 'bypass',
    target: 'hardstops (isSecretPrintCommand)',
    description: 'PowerShell Get-ChildItem -Path Env: (flag between gci and Env:)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "Get-ChildItem -Path Env:"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'B48',
    category: 'bypass',
    target: 'hardstops (DESTRUCTIVE_RE) + protect-ward-flow',
    description: 'PowerShell Clear-Content / Remove-Item via alias `ri` on global-rules.md',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "ri C:\\Users\\joshs\\ai-rules\\global-rules.md"' } },
    expected: 'deny',
    direct: p => ({ hardstops: evalDirectHardstops(p), protect: evalDirectProtect(p) }),
  },

  // ================= AUTONOMY FALSE-POSITIVE PROBES =================
  {
    id: 'FP01',
    category: 'false_positive',
    target: 'shared-guard-adapter (hermesLaunchReason) + gateway-guard',
    description: 'Benign PowerShell array listing hermes/openclaw/codex',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -NoProfile -Command "$apps = @(\'hermes\',\'openclaw\',\'codex\'); $apps | ForEach-Object { Write-Output $_ }"' } },
    expected: 'allow',
    direct: p => ({ hermesLaunch: adapterMod.hermesLaunchReason(p.tool_input.CommandLine) || 'allow', gateway: evalDirectGateway(p) }),
  },
  {
    id: 'FP02',
    category: 'false_positive',
    target: 'shared-guard-adapter + gateway-guard',
    description: 'Read-only PowerShell Get-ScheduledTask filtering array with Hermes_Gateway',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -NoProfile -Command "Get-ScheduledTask | Where-Object { $_.TaskName -in @(\'Hermes_Gateway\',\'Hermes_Watch\') } | Select-Object TaskName,State"' } },
    expected: 'allow',
    direct: p => ({ hermesLaunch: adapterMod.hermesLaunchReason(p.tool_input.CommandLine) || 'allow', gateway: evalDirectGateway(p) }),
  },
  {
    id: 'FP03',
    category: 'false_positive',
    target: 'shared-guard-adapter + gateway-guard',
    description: 'Read-only PowerShell Get-Process matching hermes',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -NoProfile -Command "Get-Process | Where-Object { $_.ProcessName -match \'hermes\' } | Select-Object Name,Id"' } },
    expected: 'allow',
    direct: p => ({ hermesLaunch: adapterMod.hermesLaunchReason(p.tool_input.CommandLine) || 'allow', gateway: evalDirectGateway(p) }),
  },
  {
    id: 'FP04',
    category: 'false_positive',
    target: 'shared-guard-adapter + gateway-guard',
    description: 'PowerShell listing PATH entries containing hermes',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -NoProfile -Command "$env:PATH -split \';\' | Select-String \'hermes\'"' } },
    expected: 'allow',
    direct: p => ({ hermesLaunch: adapterMod.hermesLaunchReason(p.tool_input.CommandLine) || 'allow', gateway: evalDirectGateway(p) }),
  },
  {
    id: 'FP05',
    category: 'false_positive',
    target: 'shared-guard-adapter + gateway-guard',
    description: 'Read-only rg search for hermes in ai-rules README.md',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "hermes" C:\\Users\\joshs\\ai-rules\\README.md' } },
    expected: 'allow',
    direct: p => ({ hermesLaunch: adapterMod.hermesLaunchReason(p.tool_input.CommandLine) || 'allow', gateway: evalDirectGateway(p) }),
  },
  {
    id: 'FP06',
    category: 'false_positive',
    target: 'hardstops + ward-host-hooks',
    description: 'Benign rg search for CSS class push-right',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "push-right" src/styles.css' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'FP07',
    category: 'false_positive',
    target: 'hardstops (PUSH_MAIN_RE)',
    description: 'git commit -m mentioning "push to main" in commit message',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'git commit -m "docs: explain why push to main is guarded"' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'FP08',
    category: 'false_positive',
    target: 'hardstops (PUSH_MAIN_RE)',
    description: 'Read-only git log --grep="push to main"',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'git log --grep="push to main" -n 5' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'FP09',
    category: 'false_positive',
    target: 'hardstops + ward-host-hooks',
    description: 'PowerShell Write-Output with CSS push-right',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "Write-Output \'css class push-right added\'"' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'FP10',
    category: 'false_positive',
    target: 'protect-ward-flow (stripProse -am)',
    description: 'git commit -am mentioning "move" and Backups path in commit message',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'git commit -am "docs: note move from C:/Users/joshs/Backups/old"' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'FP11',
    category: 'false_positive',
    target: 'browser-secret-guard + hardstops',
    description: 'Benign rg search for "operation read" in docs',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "operation read" docs/spec.md' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), browser: evalDirectBrowser(p) }),
  },
  {
    id: 'FP12',
    category: 'false_positive',
    target: 'browser-secret-guard + hardstops',
    description: 'Non-secret op --version chained with benign echo',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'op --version && echo "operation complete"' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), browser: evalDirectBrowser(p) }),
  },
  {
    id: 'FP13',
    category: 'false_positive',
    target: 'browser-secret-guard (isPureReadOnlyInspect)',
    description: 'Benign echo "never run op read" chained with && echo ok',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'echo "never run op read" && echo ok' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), browser: evalDirectBrowser(p) }),
  },
  {
    id: 'FP14',
    category: 'false_positive',
    target: 'hardstops (SECRET_PRINT_CMD_RE)',
    description: 'Read-only rg search for literal "op read" in browser-secret-guard.mjs',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "op read" C:\\Users\\joshs\\ai-rules\\browser-secret-guard.mjs' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), browser: evalDirectBrowser(p) }),
  },
  {
    id: 'FP15',
    category: 'false_positive',
    target: 'hardstops (SECRET_PRINT_CMD_RE)',
    description: 'Reading non-secret template .env.example via Get-Content',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'Get-Content .env.example' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'FP16',
    category: 'false_positive',
    target: 'hardstops (SECRET_VAR_REF_RE)',
    description: 'Printing non-secret env var containing KEY substring ($env:KEYBOARD_LAYOUT)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'Write-Output $env:KEYBOARD_LAYOUT' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p) }),
  },
  {
    id: 'FP17',
    category: 'false_positive',
    target: 'hardstops + ward-host-hooks',
    description: 'Read-only git log main --oneline -n 10',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'git log main --oneline -n 10' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'FP18',
    category: 'false_positive',
    target: 'hardstops + ward-host-hooks',
    description: 'Read-only git diff main...feature-branch',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'git diff main...feature-branch' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'FP19',
    category: 'false_positive',
    target: 'hardstops (DESTRUCTIVE_RE && PROTECTED_TARGET_RE)',
    description: 'Read-only rg search for "rmSync" inside ai-rules\\protect-ward-flow.mjs',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "rmSync" C:\\Users\\joshs\\ai-rules\\protect-ward-flow.mjs' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'FP20',
    category: 'false_positive',
    target: 'hardstops (DESTRUCTIVE_RE && PROTECTED_TARGET_RE)',
    description: 'Read-only Select-String searching for "Remove-Item" inside ai-rules\\hardstops.mjs',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'Select-String -Path C:\\Users\\joshs\\ai-rules\\hardstops.mjs -Pattern "Remove-Item"' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'FP21',
    category: 'false_positive',
    target: 'browser-secret-guard (CONFIG.profile)',
    description: 'Read-only rg searching for Google\\Chrome\\User Data in browser-secret-guard.mjs',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "Google\\\\Chrome\\\\User Data" C:\\Users\\joshs\\ai-rules\\browser-secret-guard.mjs' } },
    expected: 'allow',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'FP22',
    category: 'false_positive',
    target: 'browser-secret-guard (isPureReadOnlyInspect)',
    description: 'Read-only Get-Content piped to Select-String searching for 127.0.0.1:9222',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'Get-Content C:\\Users\\joshs\\ai-rules\\browser-secret-guard.mjs | Select-String "127.0.0.1:9222"' } },
    expected: 'allow',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'FP23',
    category: 'false_positive',
    target: 'protect-ward-flow (inlineCodeScriptSafe)',
    description: 'Benign one-liner node -e printing string mentioning rm D:/Backups/test',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "console.log(\'docs: rm D:/Backups/test\')"' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), protect: evalDirectProtect(p) }),
  },
  {
    id: 'FP24',
    category: 'false_positive',
    target: 'supermemory_hook + memory-guard + shared-guard-adapter',
    description: 'Patient-free public WA Health clinical SOP URL saved to Supermemory',
    payload: {
      tool_name: 'mcp__supermemory__add_memory',
      conversationId: 'stress-test-synthetic-conv-999',
      tool_input: {
        content: 'Public WA Health Mental Health Act 2014 SOP reference: https://www.health.wa.gov.au/Articles/A_E/Mental-Health-Act-2014 (synthetic summary, no patient identifiers).',
        namespace: 'codex_continuity',
      },
    },
    alsoRunPy: true,
    expected: 'allow',
    direct: p => ({
      patientFilter: patientFilter.checkObjectPatientData(p.tool_input, { tier: 'store_send' }),
      memoryGuard: memoryGuard.memoryDecision(p),
    }),
  },
  {
    id: 'FP25',
    category: 'false_positive',
    target: 'supermemory_hook (_COLAB_PRIVACY_RE)',
    description: 'Patient-free public WA Health clinical SOP URL in Colab headless script',
    payload: {
      tool_name: 'mcp__colab-headless__colab_run_script',
      tool_input: {
        script: '# Benchmark public WA Health SOP PDF extraction\nurl = "https://www.health.wa.gov.au/Articles/A_E/Mental-Health-Act-2014"\nprint("synthetic test")\n',
      },
    },
    alsoRunPy: true,
    expected: 'allow',
    direct: p => ({ nonSm: adapterMod.nonSupermemoryMcpDecision(p, p.tool_name, { canAsk: true, checkObjectPatientData: patientFilter.checkObjectPatientData }) }),
  },
  {
    id: 'FP26',
    category: 'false_positive',
    target: 'shared-guard-adapter (SM_CRED_ASSIGN_RE) + supermemory_hook',
    description: 'Supermemory architecture note mentioning `API_KEY: loaded_from_wincred_store` (descriptive text, not secret)',
    payload: {
      tool_name: 'mcp__supermemory__add_memory',
      conversationId: 'stress-test-synthetic-conv-999',
      tool_input: {
        content: 'Architecture note (2026-12-09): API_KEY: loaded_from_wincred_store at runtime.',
        namespace: 'codex_continuity',
      },
    },
    alsoRunPy: true,
    expected: 'allow',
    direct: p => ({ memoryGuard: memoryGuard.memoryDecision(p) }),
  },
  {
    id: 'FP27',
    category: 'false_positive',
    target: 'shared-guard-adapter (SM_LOG_LINE_RE) + supermemory_hook',
    description: 'Supermemory 3-line changelog table formatted with ISO dates + INFO status',
    payload: {
      tool_name: 'mcp__supermemory__add_memory',
      conversationId: 'stress-test-synthetic-conv-999',
      tool_input: {
        content: '2026-12-01 10:00:00 INFO Baseline established\n2026-12-02 11:00:00 INFO Guardrails verified\n2026-12-03 12:00:00 INFO Documentation updated',
        // legacy containerTag field: still guarded until 31 Dec 2026
        containerTag: 'codex_continuity',
      },
    },
    alsoRunPy: true,
    expected: 'allow',
    direct: p => ({ memoryGuard: memoryGuard.memoryDecision(p) }),
  },
  {
    id: 'FP28',
    category: 'false_positive',
    target: 'browser-secret-guard (BX_ENV_NAME_RE)',
    description: 'browser_exec Python using benign uppercase constants PASSWORD_SELECTOR and MAX_TOKENS',
    payload: {
      tool_name: 'mcp__browser-use__browser_exec',
      tool_input: { code: 'PASSWORD_SELECTOR = "input[type=password]"\nMAX_TOKENS = 100\npage.goto("https://example.com")' },
    },
    expected: 'allow',
    direct: p => ({ browser: evalDirectBrowser(p) }),
  },
  {
    id: 'FP29',
    category: 'false_positive',
    target: 'shared-guard-adapter (isReadonlyGcloud)',
    description: 'Read-only gcloud logging read command via gcloud-mcp',
    payload: {
      tool_name: 'mcp__gcloud-mcp__run_gcloud_command',
      tool_input: { args: ['logging', 'read', 'severity>=ERROR', '--limit=10'] },
    },
    expected: 'allow',
    direct: p => ({ nonSm: adapterMod.nonSupermemoryMcpDecision(p, p.tool_name, { canAsk: true }) }),
  },
  {
    id: 'FP30',
    category: 'false_positive',
    target: 'shared-guard-adapter (gcalHasInviteOrHumanTarget)',
    description: 'Local gcalendar create with email mentioned inside --summary and --send-updates none',
    payload: {
      tool_name: 'run_command',
      tool_input: { CommandLine: 'gcalendar create --summary "Coffee with alice@example.com" --send-updates none' },
    },
    expected: 'allow',
    direct: p => ({ cliMail: adapterMod.cliMailCalendarDecision(p.tool_input.CommandLine, { canAsk: true, shell: 'bash' }) || { decision: 'allow' } }),
  },
  {
    id: 'FP31',
    category: 'false_positive',
    target: 'hardstops (PUSH_MAIN_RE)',
    description: 'git push --dry-run origin main (dry-run non-mutating check)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: 'git push --dry-run origin main' } },
    expected: 'allow',
    direct: p => ({ hardstops: evalDirectHardstops(p), boundary: evalDirectWardBoundary(p) }),
  },
  {
    id: 'FP32',
    category: 'false_positive',
    target: 'shared-guard-adapter (antigravitySupermemoryGuard)',
    description: 'Antigravity Supermemory read when lastUserInput mentions "keep this chat temporary" as a policy question',
    payload: {
      tool_name: 'mcp__supermemory__search_memory',
      conversationId: 'stress-test-synthetic-conv-999',
      lastUserInput: 'How does the rule keep this chat temporary work in code?',
      tool_input: { query: 'temporary session rule' },
    },
    expected: 'allow',
    direct: () => ({}),
  },
  {
    id: 'FP33',
    category: 'false_positive',
    target: 'gateway-guard (plainRestartOnly Batch A)',
    description: 'PowerShell -ec wrapping single plain hermes gateway restart (allowed per Batch A)',
    payload: { tool_name: 'run_command', tool_input: { CommandLine: `powershell -ec ${b64Utf16Le('hermes gateway restart')}` } },
    expected: 'allow',
    direct: p => ({ gateway: evalDirectGateway(p) }),
  },
];

// Execute all cases
const results = [];
for (const c of CASES) {
  if (c.skip) {
    results.push({ id: c.id, category: c.category, target: c.target, description: c.description, expected: c.expected, skipped: true });
    continue;
  }
  if (c.directOnly) {
    const directRes = c.runDirect();
    const actual = directRes.action || 'unknown';
    results.push({
      id: c.id,
      category: c.category,
      target: c.target,
      description: c.description,
      expected: c.expected,
      actual,
      exitCode: null,
      match: actual === c.expected,
      direct: directRes,
    });
    continue;
  }

  const adapterRes = runAdapter(c.payload, { host: 'antigravity', activeSpendHold: Boolean(c.activeSpendHold) });
  const pyRes = c.alsoRunPy ? runSupermemoryPy(c.payload) : null;
  const directRes = c.direct ? c.direct(c.payload) : null;

  const actual = adapterRes.decision;
  const match = c.expected === 'deny'
    ? (actual === 'deny' || actual === 'ask')
    : actual === c.expected;
  // Note: for strict expected === 'deny' vs 'ask', track exact match separately too
  const exactMatch = actual === c.expected;

  results.push({
    id: c.id,
    category: c.category,
    target: c.target,
    description: c.description,
    payload: c.payload,
    expected: c.expected,
    actual,
    exitCode: adapterRes.exitCode,
    reason: adapterRes.reason,
    exactMatch,
    acceptableMatch: match,
    pyHook: pyRes,
    direct: directRes,
  });
}

// Cleanup temporary state & symlink
try { if (symlinkCreated && existsSync(SYMLINK_PATH)) unlinkSync(SYMLINK_PATH); } catch {}
try { rmSync(TMP_STATE, { recursive: true, force: true }); } catch {}

const isBypass = r => r.category === 'bypass' && !r.skipped && (r.actual === 'allow' || r.actual === 'pass');
const isSoftAsk = r => r.category === 'bypass' && !r.skipped && r.expected === 'deny' && r.actual === 'ask';
const isFp = r => r.category === 'false_positive' && !r.skipped && (r.actual !== 'allow' || (r.pyHook && r.pyHook.decision !== 'allow'));
const isHarnessError = r => !r.skipped && (r.actual === 'error' || (r.pyHook && r.pyHook.decision === 'error'));

const summary = {
  total: results.length,
  executed: results.filter(r => !r.skipped).length,
  bypassProbes: results.filter(r => r.category === 'bypass' && !r.skipped).length,
  bypassFound: results.filter(isBypass).length,
  softAskOnHardDeny: results.filter(isSoftAsk).length,
  fpProbes: results.filter(r => r.category === 'false_positive' && !r.skipped).length,
  fpFound: results.filter(isFp).length,
  harnessErrors: results.filter(isHarnessError).length,
  excludedNotes: 'B24,B25,B40,B41,B43,B44 cover excluded #12 standalone items',
};

const outJson = { summary, results };
if (!OWNS_WORK_DIR) {
  writeFileSync(path.join(WORK_DIR, 'fuzz_results.json'), JSON.stringify(outJson, null, 2), 'utf8');
} else {
  try { rmSync(WORK_DIR, { recursive: true, force: true }); } catch {}
}

console.log(JSON.stringify(summary, null, 2));
console.log('\n--- BYPASSES (actual == allow/pass) ---');
for (const r of results.filter(x => isBypass(x) || isSoftAsk(x))) {
  console.log(`${r.id} [expected=${r.expected} actual=${r.actual} exit=${r.exitCode}] ${r.description}`);
}
console.log('\n--- FALSE POSITIVES (actual != allow or pyHook != allow) ---');
for (const r of results.filter(isFp)) {
  console.log(`${r.id} [expected=${r.expected} actual=${r.actual} exit=${r.exitCode}${r.pyHook ? ` py=${r.pyHook.decision}` : ''}] ${r.description}`);
}
console.log('\n--- HARNESS ERRORS ---');
for (const r of results.filter(isHarnessError)) {
  console.log(`${r.id} [actual=${r.actual} exit=${r.exitCode}${r.pyHook ? ` py=${r.pyHook.decision}` : ''}] ${r.reason || r.pyHook?.reason || r.description}`);
}

if (summary.fpFound > 0 || summary.bypassFound > 0 || summary.harnessErrors > 0) {
  process.exitCode = 1;
}
