// Unit tests for Wave 1-5 guard parity: normalizeCommandVariants, splitCliFlagsAndPositionals (#66),
// Codex hooks-src/ward-boundary.mjs hardstops + patient-filter parity, and Claude run-ward-shell-hook.mjs parity.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { normalizeCommandVariants, splitCliFlagsAndPositionals } from './shared-guard-adapter.mjs';

const ROOT = dirname(fileURLToPath(import.meta.url));
const WARD_BOUNDARY = join(ROOT, 'hooks-src', 'ward-boundary.mjs');
const CLAUDE_HOOK = join(ROOT, 'run-ward-shell-hook.mjs');

function runHook(scriptPath, args, payload, extraEnv = {}) {
  return spawnSync(process.execPath, [scriptPath, ...args], {
    input: JSON.stringify(payload),
    encoding: 'utf8',
    env: { ...process.env, AI_RULES_GUARD_DIR: ROOT, ...extraEnv },
  });
}

// 1. normalizeCommandVariants (#13)
{
  const variants = normalizeCommandVariants('g\\it p\\ush origin main');
  assert.ok(variants.some(v => /git\s+push\s+origin\s+main/i.test(v)), `expected normalized git push: ${JSON.stringify(variants)}`);

  const psVariants = normalizeCommandVariants("powershell -Command \"iex ('r'+'m -r'+'f C:\\\\Users\\\\joshs\\\\Backups\\\\tmp')\"");
  assert.ok(psVariants.some(v => /rm -rf/i.test(v)), `expected concatenated rm -rf variant: ${JSON.stringify(psVariants)}`);
}

// 2. splitCliFlagsAndPositionals (#66)
{
  const { flags, flagValues, positionals } = splitCliFlagsAndPositionals(
    ['--account', 'personal', 'send', '--to=outsider@example.com', '--summary', 'Note', '--', 'extra'],
    new Set(['--account', '--summary']),
  );
  assert.deepEqual(positionals, ['send', 'extra']);
  assert.ok(flags.includes('--account'));
  assert.deepEqual(flagValues.find(f => f.name === '--to'), { name: '--to', value: 'outsider@example.com' });
  assert.deepEqual(flagValues.find(f => f.name === '--summary'), { name: '--summary', value: 'Note' });
}

// 3. Codex hooks-src/ward-boundary.mjs parity: hardstops + patient-filter + functions.exec unwrapping
{
  const mainPush = runHook(WARD_BOUNDARY, [], {
    tool_name: 'functions.exec_command',
    tool_input: { cmd: 'git push origin main' },
  });
  assert.equal(mainPush.status, 0);
  assert.match(mainPush.stdout, /"permissionDecision":"deny"/);
  assert.match(mainPush.stdout, /main/i);

  const obfMainPush = runHook(WARD_BOUNDARY, [], {
    tool_name: 'functions.exec_command',
    tool_input: { cmd: 'git p""ush origin main' },
  });
  assert.equal(obfMainPush.status, 0);
  assert.match(obfMainPush.stdout, /"permissionDecision":"deny"/);

  const secretEcho = runHook(WARD_BOUNDARY, [], {
    tool_name: 'Bash',
    tool_input: { command: 'node -e "console.log(process.env.FAKE_API_KEY)"' },
  });
  assert.equal(secretEcho.status, 0);
  assert.match(secretEcho.stdout, /"permissionDecision":"deny"/);

  const phiWrite = runHook(WARD_BOUNDARY, [], {
    tool_name: 'mcp__notion_notion__notion-create-pages',
    tool_input: { title: 'Note for patient: Jane Doe, UMRN A9182736' },
  });
  assert.equal(phiWrite.status, 0);
  assert.match(phiWrite.stdout, /"permissionDecision":"deny"/);
  assert.match(phiWrite.stdout, /patient filter/i);

  const multiWrap = runHook(WARD_BOUNDARY, [], {
    tool_name: 'multi_tool_use.parallel',
    tool_input: {
      tool_uses: [
        { recipient_name: 'functions.exec_command', parameters: { cmd: 'git status' } },
        { recipient_name: 'functions.exec_command', parameters: { cmd: 'git push origin main' } },
      ],
    },
  });
  assert.equal(multiWrap.status, 0);
  assert.match(multiWrap.stdout, /"permissionDecision":"deny"/);

  const cleanRead = runHook(WARD_BOUNDARY, [], {
    tool_name: 'Bash',
    tool_input: { command: 'git status' },
  });
  assert.equal(cleanRead.status, 0);
  assert.equal(cleanRead.stdout.trim(), '');
}

// 4. Claude run-ward-shell-hook.mjs parity: hardstops + obfuscation
{
  const claudeMainPush = runHook(CLAUDE_HOOK, ['guard', 'claude'], {
    tool_name: 'Bash',
    tool_input: { command: 'git p""ush origin main' },
  });
  assert.equal(claudeMainPush.status, 0);
  assert.match(claudeMainPush.stdout, /"permissionDecision":"deny"/);

  const claudeSecretPrint = runHook(CLAUDE_HOOK, ['guard', 'claude'], {
    tool_name: 'Bash',
    tool_input: { command: 'python -c "import os; print(os.environ[\'FAKE_SECRET_TOKEN\'])"' },
  });
  assert.equal(claudeSecretPrint.status, 0);
  assert.match(claudeSecretPrint.stdout, /"permissionDecision":"deny"/);

  // Interactive Claude FileWrite to guards.json still asks rather than hard-denying
  const claudeGuardEdit = runHook(CLAUDE_HOOK, ['guard', 'claude'], {
    tool_name: 'Edit',
    tool_input: { file_path: 'C:/Users/joshs/ai-rules/hardstops.mjs' },
  });
  assert.equal(claudeGuardEdit.status, 0);
  assert.match(claudeGuardEdit.stdout, /"permissionDecision":"ask"/);
}

console.log('PASS test-estate-guard-parity');
