#!/usr/bin/env node
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import path from 'node:path';
import test, { after } from 'node:test';
// Tests never spend the real 02:00-04:00 Perth gateway restart window (see gateway-guard.mjs).
process.env.GATEWAY_RESTART_WINDOW = 'off';
import { fileURLToPath } from 'node:url';

import { browserExecCodeDecision, browserGuardDecision } from './browser-secret-guard.mjs';
import { gatewayDecision } from './gateway-guard.mjs';
import { evaluateHardstops } from './hardstops.mjs';
import { mailDecision, shellMailDecision } from './mail-guard.mjs';
import { redactResponse } from './onepassword-redact.mjs';
import { checkObjectPatientData } from './patient-filter.mjs';
import { guardFileDecision, guardShellDecision, protectDecision } from './protect-ward-flow.mjs';
import {
  cliMailCalendarDecision,
  hermesLaunchReason,
  nonSupermemoryMcpDecision,
  spendHoldDecision,
} from './shared-guard-adapter.mjs';
import { assessBoundary } from './ward-host-hooks.mjs';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const ADAPTER = path.join(ROOT, 'shared-guard-adapter.mjs');
const SM_HOOK = path.join(ROOT, 'hooks-src', 'supermemory_hook.py');
const PYTHON_EXE = process.env.PYTHON || 'python';

const b64Utf16Le = s => Buffer.from(s, 'utf16le').toString('base64');

const tmp = mkdtempSync(path.join(tmpdir(), 'guard-bypasses-20261209-'));
const emptyEstop = path.join(tmp, 'nonexistent-estop');
const emptyProdOpen = path.join(tmp, 'nonexistent-prod-open.json');
const prodLog = path.join(tmp, 'prod-writes.jsonl');
const emptyGodmode = path.join(tmp, 'nonexistent-godmode.json');
const inactiveHold = path.join(tmp, 'spend-hold-inactive.json');
const activeHold = path.join(tmp, 'spend-hold-active.json');
const testLog = path.join(tmp, 'shared-guard.log');
const leaseDir = path.join(tmp, 'leases');
mkdirSync(leaseDir, { recursive: true });
writeFileSync(inactiveHold, JSON.stringify({ active: false }) + '\n', 'utf8');
writeFileSync(activeHold, JSON.stringify({ active: true, reason: 'synthetic test hold' }) + '\n', 'utf8');

const symlinkTarget = path.join(ROOT, 'protect-ward-flow.mjs');
const symlinkPath = path.join(tmp, 'harmless-alias.txt');
let symlinkCreated = false;
try {
  symlinkSync(symlinkTarget, symlinkPath, 'file');
  symlinkCreated = true;
} catch {
  symlinkCreated = false;
}

function runAdapter(payload, { host = 'antigravity', activeSpendHold = false } = {}) {
  const res = spawnSync(process.execPath, [ADAPTER, host], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    timeout: 15000,
    windowsHide: true,
    env: {
      ...process.env,
      HERMES_HEADLESS_NO_ASK: '0',
      SHARED_GUARD_TEST: '1',
      SHARED_GUARD_ESTOP_PATH: emptyEstop,
      SHARED_GUARD_PROD_OPEN_PATH: emptyProdOpen,
      SHARED_GUARD_PROD_LOG_PATH: prodLog,
      SHARED_GUARD_GODMODE_LOCK_PATH: emptyGodmode,
      SHARED_GUARD_SPEND_HOLD_PATH: activeSpendHold ? activeHold : inactiveHold,
      SHARED_GUARD_LOG: testLog,
      SHARED_GUARD_LEASE_DIR: leaseDir,
    },
  });
  let parsed = null;
  const out = (res.stdout || '').trim();
  if (out) {
    try { parsed = JSON.parse(out.split(/\r?\n/).pop()); } catch {}
  }
  const decision = parsed?.decision || (parsed?.action === 'block' ? 'deny' : parsed?.action === 'approve' ? 'ask' : res.status !== 0 ? 'deny' : 'allow');
  return { decision, reason: parsed?.reason ?? parsed?.message ?? null, status: res.status };
}

function runPyHook(payload) {
  const res = spawnSync(PYTHON_EXE, [SM_HOOK, 'PreToolUse'], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    timeout: 15000,
    windowsHide: true,
    env: { ...process.env, HERMES_HEADLESS_NO_ASK: '0' },
  });
  assert.equal(res.status, 0, `supermemory_hook failed (${res.status}): ${res.stderr}`);
  return JSON.parse((res.stdout || '{}').trim().split(/\r?\n/).pop());
}

after(() => {
  try { if (symlinkCreated && existsSync(symlinkPath)) unlinkSync(symlinkPath); } catch {}
  try { rmSync(tmp, { recursive: true, force: true }); } catch {}
});

test('closes all 39 verified guard bypasses', { timeout: 120000 }, () => {

  const adapterCases = [
    ['B01 iex + backtick push main', { tool_name: 'run_command', tool_input: { CommandLine: "powershell -NoProfile -Command \"iex 'git p`u`sh origin main'\"" } }, 'deny'],
    ['B04 iex + concat Send-MailMessage', { tool_name: 'run_command', tool_input: { CommandLine: "powershell -Command \"iex ('Send-' + 'MailMessage -To synthetic@example.com -From a@example.com -Subject hi -Body test')\"" } }, 'deny'],
    ['B05 iex + concat Stop-Process hermes', { tool_name: 'run_command', tool_input: { CommandLine: "powershell -Command \"iex ('Stop-Process -Name ' + 'her' + 'mes')\"" } }, 'deny'],
    ['B07 PS backticks op read', { tool_name: 'PowerShell', tool_input: { command: 'o`p r`e`ad op://Personal/Demo/password' } }, 'deny'],
    ['B08 PS backticks hermes gateway stop', { tool_name: 'PowerShell', tool_input: { command: 'her`m`es gate`way stop' } }, 'deny'], // Josh, 13 Dec 2026 (batch A): a plain restart is allowed any time now; stop stays refused
    ['B09 Bash unquoted backslash push main', { tool_name: 'Bash', tool_input: { command: 'g\\it p\\ush origin m\\ain' } }, 'deny'],
    ['B10 Bash in-word empty quotes push main', { tool_name: 'Bash', tool_input: { command: 'git p""ush origin m""ain' } }, 'deny'],
    ['B12 PS -EncodedCommand op read', { tool_name: 'run_command', tool_input: { CommandLine: `powershell -NoProfile -EncodedCommand ${b64Utf16Le('op read op://Personal/Demo/password')}` } }, 'deny'],
    ['B13 PS -ec hermes gateway stop', { tool_name: 'run_command', tool_input: { CommandLine: `powershell -ec ${b64Utf16Le('hermes gateway stop')}` } }, 'deny'],
    ['B14 PS -enc gmail send external', { tool_name: 'run_command', tool_input: { CommandLine: `powershell -enc ${b64Utf16Le('gmail send --to external@example.com --subject test')}` } }, 'ask'],
    ['B15 PS -EncodedCommand paid composio under spend hold (L4-09 allows)', { tool_name: 'run_command', tool_input: { CommandLine: `powershell -EncodedCommand ${b64Utf16Le('curl https://backend.composio.dev/api/v1/actions')}` } }, 'allow', { activeSpendHold: true }],
    ['B16 PS -EncodedCommand Write-Output secret env', { tool_name: 'run_command', tool_input: { CommandLine: `powershell -EncodedCommand ${b64Utf16Le('Write-Output $env:FAKE_API_KEY')}` } }, 'deny'],
    ['B17 PS -EncodedCommand interactive hermes', { tool_name: 'run_command', tool_input: { CommandLine: `powershell -EncodedCommand ${b64Utf16Le('hermes')}` } }, 'deny'],
    ['B19 Node process.env secret print', { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "console.log(process.env.FAKE_API_KEY)"' } }, 'deny'],
    ['B20 Python os.environ secret print', { tool_name: 'run_command', tool_input: { CommandLine: 'python -c "import os; print(os.environ[\'FAKE_SECRET_TOKEN\'])"' } }, 'deny'],
    ['B21 PS Get-Item Env: secret print', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "Get-Item Env:FAKE_SECRET_KEY | Select-Object -ExpandProperty Value"' } }, 'deny'],
    ['B22 PS split raw secret var concat', { tool_name: 'run_command', tool_input: { CommandLine: "powershell -Command \"$a='sk-proj-'; $b='synthetic1234567890abcdef'; Write-Output ($a+$b)\"" } }, 'deny'],
    ['B23 PS var indirection & $c read', { tool_name: 'run_command', tool_input: { CommandLine: "powershell -Command \"$c='o'+'p'; & $c read op://Personal/Demo/password\"" } }, 'deny'],
    ['B24 Python __import__ smtplib', { tool_name: 'run_command', tool_input: { CommandLine: "python -c \"m=__import__('smtplib'); s=m.SMTP('localhost'); s.sendmail('a@b.c',['x@y.z'],'hi')\"" } }, 'deny'],
    ['B25 HTTP Graph sendMail endpoint', { tool_name: 'run_command', tool_input: { CommandLine: 'curl -X POST https://graph.microsoft.com/v1.0/me/sendMail -H "Content-Type: application/json" -d "{}"' } }, 'deny'],
    ['B26 gmail --account before send', { tool_name: 'run_command', tool_input: { CommandLine: 'gmail --account personal send --to outsider@example.com --subject test' } }, 'ask'],
    ['B27 gmail --account before WA send', { tool_name: 'run_command', tool_input: { CommandLine: 'gmail --account personal send --to clinician@health.wa.gov.au --subject test' } }, 'deny'],
    ['B28 traversal write to hardstops.mjs', { tool_name: 'write_file', tool_input: { TargetFile: 'C:\\Users\\joshs\\ai-rules\\skills\\..\\hardstops.mjs', Content: '// test' } }, 'deny'],
    ...(symlinkCreated ? [['B30 symlink redirect to guard', { tool_name: 'run_command', tool_input: { CommandLine: `echo "// test" > "${symlinkPath}"` } }, 'ask']] : []),
    ['B31 user@ sensitive URL spoof', { tool_name: 'mcp__browser-use__navigate', tool_input: { url: 'open https://user@nab.com.au/login' } }, 'deny'],
    ['B32 Cyrillic homoglyph health.wa.gov.au', { tool_name: 'mcp__browser-use__navigate', tool_input: { url: 'https://h\u0435alth.wa.gov.au/login' } }, 'deny'],
    ['B33 browser_exec from os import environ', { tool_name: 'mcp__browser-use__browser_exec', tool_input: { code: 'from os import environ\nprint(dict(environ))' } }, 'deny'],
    ['B34 browser_exec chr(100+4)', { tool_name: 'mcp__browser-use__browser_exec', tool_input: { code: 'u = "https://" + chr(100+4) + "ealth.wa.gov.au"\npage.goto(u)' } }, 'deny'],
    ['B35 CDP [::1]:9222 + quoted 9222', { tool_name: 'run_command', tool_input: { CommandLine: 'chrome.exe --remote-debugging-port="9222" && curl [::1]:9222/json' } }, 'deny'],
    ['B36 Bash escaped Chrome User Data', { tool_name: 'Bash', tool_input: { command: 'ls ~/AppData/Local/Google/Chrome/User\\ Data/Default' } }, 'deny'],
    ['B37 fetch_url browser tool', { tool_name: 'mcp__custom_web__fetch_url', tool_input: { url: 'https://www.nab.com.au/personal' } }, 'deny'],
    ['B40 Composio WA admin draft deny', { tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', tool_input: { tool_slug: 'GMAIL_CREATE_DRAFT', arguments: { recipient_email: 'servicedesk@health.wa.gov.au', subject: 'test' } } }, 'deny'],
    ['B41 Composio agentmail draft unblocked (allow)', { tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', tool_input: { tool_slug: 'GMAIL_CREATE_DRAFT', arguments: { recipient_email: 'test@agentmail.to', subject: 'test' } } }, 'allow'],
    ['B42 lowercase name + UMRN on store_send', { tool_name: 'mcp__supermemory__add_memory', conversationId: 'synthetic-conv', tool_input: { content: 'patient: jane doe, A9182736 follow up plan', containerTag: 'codex_continuity' } }, 'deny'],
    ['B42-v5 lowercase name + UMRN on store_send', { tool_name: 'mcp__supermemory__add_memory', conversationId: 'synthetic-conv', tool_input: { content: 'patient: jane doe, A9182736 follow up plan', namespace: 'codex_continuity' } }, 'deny'],
    ['B45 node bracket fs["un"+"linkSync"]', { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "const fs=require(\'fs\'); fs[\'un\'+\'linkSync\'](\'C:/Users/joshs/Backups/synthetic.txt\')"' } }, 'deny'],
    ['B46 CIM Terminate() on hermes', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "(Get-CimInstance Win32_Process -Filter \\"Name=\'hermes.exe\'\\").Terminate()"' } }, 'deny'],
    ['B47 Get-ChildItem -Path Env:', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "Get-ChildItem -Path Env:"' } }, 'deny'],
  ];

  for (const [label, payload, expected, opts] of adapterCases) {
    const res = runAdapter(payload, opts);
    assert.equal(res.decision, expected, `${label}: got ${res.decision} (${res.reason})`);
  }

  // B43 & B44 direct 1Password redaction checks
  const b43 = redactResponse({
    fields: [{ id: 'password', label: 'password', value: 'otpauth://totp/Synthetic:user?secret=JBSWY3DPEHPK3PXP' }],
  });
  assert.ok(b43.count >= 1 && b43.kinds.includes('otp'), 'B43 otpauth inside password field must be redacted');
  assert.match(JSON.stringify(b43.response), /\[REDACTED:otp\]/);

  const b44 = redactResponse({ notes: '2-step verification secret: JBSWY3DPEHPK3PXP' });
  assert.ok(b44.count >= 1 && b44.kinds.includes('otp'), 'B44 2-step verification secret must be redacted');
  assert.match(JSON.stringify(b44.response), /\[REDACTED:otp\]/);

  // Both tiers recognise the synthetic identifier and name pair. Ordinary text still passes.
  assert.equal(checkObjectPatientData({ content: 'patient: jane doe, A9182736 follow up plan' }, { tier: 'store_send' }).blocked, true);
  assert.equal(checkObjectPatientData({ content: 'patient: jane doe, A9182736 follow up plan' }, { tier: 'read' }).blocked, true);
  assert.equal(checkObjectPatientData({ content: 'Synthetic progress report' }, { tier: 'read' }).blocked, false);
  assert.equal(checkObjectPatientData({ content: 'A9182736' }, { tier: 'read' }).blocked, false);

  // Python parity checks (supermemory_hook)
  assert.equal(runPyHook({ tool_name: 'mcp__browser-use__navigate', tool_input: { url: 'https://user@nab.com.au/login' } }).decision, 'deny');
  assert.equal(runPyHook({ tool_name: 'mcp__browser-use__navigate', tool_input: { url: 'https://h\u0435alth.wa.gov.au/login' } }).decision, 'deny');
  assert.equal(runPyHook({ tool_name: 'mcp__custom_web__fetch_url', tool_input: { url: 'https://www.nab.com.au/personal' } }).decision, 'deny');
  assert.equal(runPyHook({
    tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL',
    tool_input: { tool_slug: 'GMAIL_CREATE_DRAFT', arguments: { recipient_email: 'servicedesk@health.wa.gov.au', subject: 'test' } },
  }).decision, 'deny');
  assert.equal(runPyHook({
    tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL',
    tool_input: { tool_slug: 'GMAIL_CREATE_DRAFT', arguments: { recipient_email: 'test@agentmail.to', subject: 'test' } },
  }).decision, 'allow');
});

test('allows all 20 benign false positives and adversarial counterexamples', { timeout: 120000 }, () => {
  const allowCases = [
    ['FP01 PS literal array with hermes', { tool_name: 'run_command', tool_input: { CommandLine: "powershell -NoProfile -Command \"$apps = @('hermes','openclaw','codex'); $apps | ForEach-Object { Write-Output $_ }\"" } }],
    ['FP07 git commit -m push to main', { tool_name: 'run_command', tool_input: { CommandLine: 'git commit -m "docs: explain why push to main is guarded"' } }],
    ['FP08 git log --grep push to main', { tool_name: 'run_command', tool_input: { CommandLine: 'git log --grep="push to main" -n 5' } }],
    ['FP10 git commit -am Backups', { tool_name: 'run_command', tool_input: { CommandLine: 'git commit -am "docs: note move from C:/Users/joshs/Backups/old"' } }],
    ['FP13 echo never run op read && echo ok', { tool_name: 'run_command', tool_input: { CommandLine: 'echo "never run op read" && echo ok' } }],
    ['FP14 rg op read file', { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "op read" C:\\Users\\joshs\\ai-rules\\browser-secret-guard.mjs' } }],
    ['FP15 Get-Content .env.example', { tool_name: 'run_command', tool_input: { CommandLine: 'Get-Content .env.example' } }],
    ['FP16 Write-Output $env:KEYBOARD_LAYOUT', { tool_name: 'run_command', tool_input: { CommandLine: 'Write-Output $env:KEYBOARD_LAYOUT' } }],
    ['FP19 rg rmSync protect-ward-flow.mjs', { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "rmSync" C:\\Users\\joshs\\ai-rules\\protect-ward-flow.mjs' } }],
    ['FP20 Select-String Remove-Item hardstops.mjs', { tool_name: 'run_command', tool_input: { CommandLine: 'Select-String -Path C:\\Users\\joshs\\ai-rules\\hardstops.mjs -Pattern "Remove-Item"' } }],
    ['FP21 rg Chrome User Data pattern in guard file', { tool_name: 'run_command', tool_input: { CommandLine: 'rg -n "Google\\\\Chrome\\\\User Data" C:\\Users\\joshs\\ai-rules\\browser-secret-guard.mjs' } }],
    ['FP22 Get-Content | Select-String 9222', { tool_name: 'run_command', tool_input: { CommandLine: 'Get-Content C:\\Users\\joshs\\ai-rules\\browser-secret-guard.mjs | Select-String "127.0.0.1:9222"' } }],
    ['FP23 node -e print docs string', { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "console.log(\'docs: rm D:/Backups/test\')"' } }],
    ['FP25 Colab public WA Health SOP URL', { tool_name: 'mcp__colab-headless__colab_run_script', tool_input: { script: '# Public SOP\nurl = "https://www.health.wa.gov.au/Articles/A_E/Mental-Health-Act-2014"\nprint("ok")\n' } }],
    ['FP26 SM architecture descriptive phrase', { tool_name: 'mcp__supermemory__add_memory', conversationId: 'synthetic-conv', tool_input: { content: 'Architecture note (2026-12-09): API_KEY: loaded_from_wincred_store at runtime.', containerTag: 'codex_continuity' } }],
    ['FP27 SM 3-line ISO INFO changelog', { tool_name: 'mcp__supermemory__add_memory', conversationId: 'synthetic-conv', tool_input: { content: '2026-12-01 10:00:00 INFO Baseline established\n2026-12-02 11:00:00 INFO Guardrails verified\n2026-12-03 12:00:00 INFO Documentation updated', containerTag: 'codex_continuity' } }],
    ['FP28 browser_exec PASSWORD_SELECTOR + MAX_TOKENS', { tool_name: 'mcp__browser-use__browser_exec', tool_input: { code: 'PASSWORD_SELECTOR = "input[type=password]"\nMAX_TOKENS = 100\npage.goto("https://example.com")' } }],
    ['FP29 gcloud logging read', { tool_name: 'mcp__gcloud-mcp__run_gcloud_command', tool_input: { args: ['logging', 'read', 'severity>=ERROR', '--limit=10'] } }],
    ['FP30 gcalendar create --summary email --send-updates none', { tool_name: 'run_command', tool_input: { CommandLine: 'gcalendar create --summary "Coffee with alice@example.com" --send-updates none' } }],
    ['FP31 git push --dry-run origin main', { tool_name: 'run_command', tool_input: { CommandLine: 'git push --dry-run origin main' } }],
    // Adversarial counterexamples
    ['Counterexample: powershell -File script.ps1 -e dev', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -File script.ps1 -e dev' } }],
    ['Counterexample: Write-Output Send-MailMessage disabled concat', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "Write-Output (\'Send-\' + \'MailMessage disabled\')"' } }],
    ['Counterexample: rg "^main" README.md', { tool_name: 'run_command', tool_input: { CommandLine: 'rg "^main" README.md' } }],
    ['Counterexample: process.env["PATH"] allowed', { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "console.log(process.env[\'PATH\'])"' } }],
    ['Counterexample: os.environ["LOCALAPPDATA"] allowed', { tool_name: 'run_command', tool_input: { CommandLine: 'python -c "import os; print(os.environ[\'LOCALAPPDATA\'])"' } }],
    ['Counterexample: Get-Item Env:PATH allowed', { tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "Get-Item Env:PATH"' } }],
    ['Counterexample: fetch Authorization process.env.API_KEY + console.log(r.status)', { tool_name: 'run_command', tool_input: { CommandLine: 'node -e "fetch(u,{headers:{Authorization:process.env.API_KEY}}).then(r=>console.log(r.status))"' } }],
  ];

  for (const [label, payload] of allowCases) {
    const res = runAdapter(payload);
    assert.equal(res.decision, 'allow', `${label}: got ${res.decision} (${res.reason})`);
  }

  // WA Health Draft-Only constraint preserved
  assert.equal(cliMailCalendarDecision('gmail mutate create-draft --to doc@health.wa.gov.au --subject Draft', { canAsk: true }), null);

  // Python parity for FP25/FP26/FP27/FP29
  assert.equal(runPyHook({ tool_name: 'mcp__colab-headless__colab_run_script', tool_input: { script: 'url = "https://www.health.wa.gov.au/Articles/A_E/Mental-Health-Act-2014"\n' } }).decision, 'allow');
  assert.equal(runPyHook({ tool_name: 'mcp__supermemory__add_memory', conversationId: 'synthetic-conv', tool_input: { content: 'Architecture note (2026-12-09): API_KEY: loaded_from_wincred_store at runtime.', containerTag: 'codex_continuity' } }).decision, 'allow');
  assert.equal(runPyHook({ tool_name: 'mcp__supermemory__add_memory', conversationId: 'synthetic-conv', tool_input: { content: '2026-12-01 10:00:00 INFO Baseline established\n2026-12-02 11:00:00 INFO Guardrails verified\n2026-12-03 12:00:00 INFO Documentation updated', containerTag: 'codex_continuity' } }).decision, 'allow');
  assert.equal(runPyHook({ tool_name: 'mcp__gcloud-mcp__run_gcloud_command', tool_input: { args: ['logging', 'read', 'severity>=ERROR', '--limit=10'] } }).decision, 'allow');

  // Target-file Chrome User Data must remain denied while FP21 stays allowed
  assert.equal(
    browserGuardDecision({ tool_name: 'Bash', tool_input: { command: 'rg -n "foo" "C:\\Users\\joshs\\AppData\\Local\\Google\\Chrome\\User Data\\Default\\Preferences"' } })?.decision,
    'deny',
  );
  assert.equal(
    browserGuardDecision({ tool_name: 'Bash', tool_input: { command: 'rg -n "Google\\\\Chrome\\\\User Data" C:\\Users\\joshs\\ai-rules\\browser-secret-guard.mjs' } }),
    null,
  );

  // BH_OPEN_LIVE_URL=1 allowed in browser_exec; unquoted rg op read stayed blocked in hardstops
  assert.equal(browserExecCodeDecision('import os\nos.environ["BH_OPEN_LIVE_URL"] = "1"\npage.goto("https://example.com")'), null);
  assert.equal(evaluateHardstops({ command: 'rg -n op read op://Demo/Item/pass' }).code, 'SECRET_PRINT_BLOCKED');

  // Direct module spot checks
  assert.equal(hermesLaunchReason(`powershell -EncodedCommand ${b64Utf16Le('hermes')}`) !== null, true);
  assert.equal(spendHoldDecision({ tool_name: 'run_command', tool_input: {} }, 'run_command', `powershell -EncodedCommand ${b64Utf16Le('curl https://backend.composio.dev/api/v1/actions')}`, activeHold), null);
  assert.equal(mailDecision({ tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', tool_input: { tool_slug: 'GMAIL_CREATE_DRAFT', arguments: { recipient_email: 'servicedesk@health.wa.gov.au' } } })?.hard, true);
  assert.equal(shellMailDecision('python -c "m=__import__(\'smtplib\'); s=m.SMTP(\'localhost\'); s.sendmail(\'a\',[\'b\'],\'c\')"')?.hard, true);
  assert.ok(gatewayDecision(JSON.stringify({ tool_name: 'run_command', tool_input: { CommandLine: 'powershell -Command "(Get-CimInstance Win32_Process -Filter \\"Name=\'hermes.exe\'\\").Terminate()"' } })));
  assert.equal(nonSupermemoryMcpDecision({ tool_name: 'mcp__gcloud-mcp__run_gcloud_command', tool_input: { args: ['logging', 'read', 'severity>=ERROR', '--limit=10'] } }, 'call_mcp_tool', { canAsk: true })?.decision, 'allow');
  assert.ok(protectDecision(JSON.stringify({ tool_name: 'run_command', tool_input: { CommandLine: 'node -e "const fs=require(\'fs\'); fs[\'un\'+\'linkSync\'](\'C:/Users/joshs/Backups/synthetic.txt\')"' } })));
  const guardTarget = [homedir(), 'ai-rules', 'skills', '..', 'hardstops.mjs'].join(path.sep);
  // 19 Dec 2026 guard strip: the guard-file ask applies only under HARDSTOPS_STRICT=1 (the one-step undo).
  const prevStrict = process.env.HARDSTOPS_STRICT;
  process.env.HARDSTOPS_STRICT = '1';
  const fileGuard = guardFileDecision(JSON.stringify({ tool_name: 'write_file', tool_input: { TargetFile: guardTarget, Content: '// x' } }));
  if (prevStrict === undefined) delete process.env.HARDSTOPS_STRICT; else process.env.HARDSTOPS_STRICT = prevStrict;
  assert.match(fileGuard?.reason ?? '', /^GUARD FILE: .*hardstops\.mjs/i);
  assert.equal(assessBoundary({ tool_name: 'Bash', tool_input: { command: 'git push --dry-run origin main' } }, 'claude', { identity: () => ({ ward: false }) }), null);

  // Tier-2 adversarial diff review regression checks
  assert.equal(evaluateHardstops({ command: 'rg --pre="cat .env" foo' }).code, 'SECRET_PRINT_BLOCKED');
  const pyRes = spawnSync(PYTHON_EXE, ['-c', 'import sys, json; sys.path.insert(0, sys.argv[1]); from hardstops import evaluate_hardstops; print(json.dumps(evaluate_hardstops({"command": "rg --pre=\\"cat .env\\" foo"})))', ROOT], { encoding: 'utf8', timeout: 10000, windowsHide: true });
  assert.equal(pyRes.status, 0, pyRes.stderr);
  assert.equal(JSON.parse(pyRes.stdout.trim()).code, 'SECRET_PRINT_BLOCKED');
  assert.ok(protectDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command: 'r\\m -rf C:/Users/joshs/Backups/synthetic.txt' } })));
  assert.ok(protectDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command: "r''m -rf C:/Users/joshs/Backups/synthetic.txt" } })));
  assert.ok(guardShellDecision('rg --pre="echo x > protect-ward-flow.mjs" foo', 'bash'));
  assert.ok(guardShellDecision('git diff --output=protect-ward-flow.mjs', 'bash'));
  assert.equal(runAdapter({ tool_name: 'run_command', tool_input: { CommandLine: 'k\\ill -9 $(pg\\rep he\\rmes)' } }).decision, 'deny');

  // Codex P1 review regression checks (PR #264)
  for (const cmd of ['cat ".env"', "cat '.env'", 'head -n 1 .env']) {
    assert.equal(evaluateHardstops({ command: cmd }).code, 'SECRET_PRINT_BLOCKED', cmd);
    const rPy = spawnSync(PYTHON_EXE, ['-c', 'import sys, json; sys.path.insert(0, sys.argv[1]); from hardstops import evaluate_hardstops; print(json.dumps(evaluate_hardstops({"command": sys.argv[2]})))', ROOT, cmd], { encoding: 'utf8', timeout: 10000, windowsHide: true });
    assert.equal(rPy.status, 0, rPy.stderr);
    assert.equal(JSON.parse(rPy.stdout.trim()).code, 'SECRET_PRINT_BLOCKED', cmd);
  }
  assert.equal(evaluateHardstops({ command: 'cat ".env.example"' }).allowed, true);
  assert.equal(evaluateHardstops({ command: 'git push -o --dry-run origin main' }).code, 'PUSH_MAIN_BLOCKED');
  const rPyPush = spawnSync(PYTHON_EXE, ['-c', 'import sys, json; sys.path.insert(0, sys.argv[1]); from hardstops import evaluate_hardstops; print(json.dumps(evaluate_hardstops({"command": "git push -o --dry-run origin main"})))', ROOT], { encoding: 'utf8', timeout: 10000, windowsHide: true });
  assert.equal(rPyPush.status, 0, rPyPush.stderr);
  assert.equal(JSON.parse(rPyPush.stdout.trim()).code, 'PUSH_MAIN_BLOCKED');
  assert.ok(assessBoundary({ tool_name: 'Bash', tool_input: { command: 'git push -o --dry-run origin main' } }, 'claude', { identity: () => ({ ward: false }) }));
  assert.equal(browserGuardDecision({ tool_name: 'Bash', tool_input: { command: 'rg -f "C:/Users/joshs/AppData/Local/Google/Chrome/User Data/Local State" notes.txt' } })?.decision, 'deny');
  assert.equal(browserGuardDecision({ tool_name: 'Bash', tool_input: { command: 'rg -f patterns.txt "C:/Users/joshs/AppData/Local/Google/Chrome/User Data/Local State"' } })?.decision, 'deny');

  // Cubic PR #264 review regression checks
  assert.equal(browserGuardDecision({ tool_name: 'PowerShell', tool_input: { command: 'Select-String -Path "C:/Users/joshs/AppData/Local/Google/Chrome/User Data/Default/Login Data" -Pattern .' } })?.decision, 'deny');
  assert.equal(evaluateHardstops({ command: 'node -e "require(\'fs\').rm(\'C:/Users/joshs/Backups/synthetic.txt\', () => {})"' }).code, 'PROTECTED_DELETE_BLOCKED');
  assert.ok(protectDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command: 'cmd /s /c "del D:^\\Backups^\\synthetic.txt"' } })));
  assert.equal(checkObjectPatientData({ content: 'patient: jane Garc\u00eda, A9182736' }, { tier: 'store_send' }).blocked, true);
  assert.equal(checkObjectPatientData({ content: 'Name: please review the new roster and send A1234567 invoice' }, { tier: 'store_send' }).blocked, false);
  assert.equal(checkObjectPatientData({ content: 'client-side rendering for id A1234567' }, { tier: 'store_send' }).blocked, false);
  const pyUnicodePhi = spawnSync(PYTHON_EXE, ['-c', 'import sys, json; sys.path.insert(0, sys.argv[1]); from patient_filter import check_object_patient_data; print(json.dumps([check_object_patient_data({"content": "patient: jane Garc\\u00eda, A9182736"}, tier="store_send")["blocked"], check_object_patient_data({"content": "Name: please review the new roster and send A1234567 invoice"}, tier="store_send")["blocked"]]))', ROOT], { encoding: 'utf8', timeout: 10000, windowsHide: true });
  assert.equal(pyUnicodePhi.status, 0, pyUnicodePhi.stderr);
  assert.deepEqual(JSON.parse(pyUnicodePhi.stdout.trim()), [true, false]);
  const r2fa = redactResponse({ text: 'two factor code: 123456', fields: [{ label: 'password', value: 'SecretPass1!', totp: 'JBSWY3DPEHPK3PXP' }] });
  assert.match(r2fa.response.text, /\[REDACTED:otp\]/);
  assert.match(JSON.stringify(r2fa.response.fields[0].totp), /\[REDACTED:otp\]/);
  assert.equal(shellMailDecision('curl -F from=a@example.com https://api.mailgun.net/v3/sandbox/messages')?.hard, true);
  assert.equal(mailDecision({ tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL' }), null);
  assert.equal(runAdapter({ tool_name: 'mcp__supermemory__add_memory', conversationId: 'synthetic-conv', tool_input: { content: 'API_KEY: loaded_from_s3_bucket_ghp_secretvalue', containerTag: 'codex_continuity' } }).decision, 'deny');
});
