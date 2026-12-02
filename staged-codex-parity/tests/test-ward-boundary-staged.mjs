import assert from 'node:assert/strict';
import test from 'node:test';
import { execFileSync, spawnSync } from 'node:child_process';
import { copyFileSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { shouldAssessBoundary } from '../.codex/hooks/ward-boundary.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const stagedHook = path.resolve(here, '../.codex/hooks/ward-boundary.mjs');
const stagedApprovals = path.resolve(here, '../.codex/hooks/ward-provider-read-approvals.json');
const liveHooksDir = 'C:/Users/joshs/.codex/hooks';
const liveHook = `${liveHooksDir}/ward-boundary.mjs`;
const casesFile = `${liveHooksDir}/tests/ward-boundary.cases.jsonl`;

function withStagedHooksDir(fn) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'ward-boundary-staged-'));
  try {
    copyFileSync(stagedHook, path.join(dir, 'ward-boundary.mjs'));
    for (const sibling of ['ward-railway-scope.mjs', 'ward-supabase-scope.mjs', 'ward-task-scope.mjs']) {
      copyFileSync(path.join(liveHooksDir, sibling), path.join(dir, sibling));
    }
    fn(path.join(dir, 'ward-boundary.mjs'));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test('staged ward-provider-read-approvals.json has expired 2026-11-05 entry cleaned', () => {
  const data = JSON.parse(readFileSync(stagedApprovals, 'utf8'));
  assert.deepEqual(data, { schemaVersion: 1, approvals: [] });
});

test('L90 fast-path skips routine PowerShell commands and catches obfuscated provider/publication commands', () => {
  const routine = [
    { tool_name: 'PowerShell', tool_input: { command: 'Get-Date' } },
    { tool_name: 'PowerShell', tool_input: { command: 'powershell -NoProfile -ExecutionPolicy Bypass -File script.ps1' } },
    { tool_name: 'Bash', tool_input: { command: 'pwsh -ErrorAction Stop -Command "Write-Output `hello`"' } },
    { tool_name: 'Bash', tool_input: { command: 'rg "^\\s*approval_policy" config.toml' } },
  ];
  for (const payload of routine) {
    assert.equal(shouldAssessBoundary(JSON.stringify(payload)), false, payload.tool_input.command);
  }

  const encGitPush = Buffer.from('git push origin main', 'utf16le').toString('base64');
  const sensitive = [
    { tool_name: 'PowerShell', tool_input: { command: 'git push origin feature/x' } },
    { tool_name: 'PowerShell', tool_input: { command: 'g`it p`ush origin main' } },
    { tool_name: 'Bash', tool_input: { command: 'cmd /c "g^h pr merge 3"' } },
    { tool_name: 'PowerShell', tool_input: { command: `powershell -EncodedCommand ${encGitPush}` } },
    { tool_name: 'PowerShell', tool_input: { command: `pwsh -ec ${encGitPush}` } },
    { tool_name: 'Bash', tool_input: { command: 'node -e "\\u0070ush"' } },
    { tool_name: 'mcp__railway__set-variables', tool_input: {} },
    { tool_name: 'mcp__supabase__list_tables', tool_input: {} },
    { tool_name: 'mcp__12005555-6729-45da-92ca-8f263eb3efc8__redeploy', tool_input: {} },
  ];
  for (const payload of sensitive) {
    assert.equal(shouldAssessBoundary(JSON.stringify(payload)), true, payload.tool_input?.command || payload.tool_name);
  }
});

test('staged ward-boundary.mjs enforces obfuscated PowerShell commands and allows routine PowerShell', () => {
  withStagedHooksDir(hookPath => {
    const okRes = spawnSync(process.execPath, [hookPath], {
      input: JSON.stringify({ tool_name: 'PowerShell', cwd: 'C:/Temp', tool_input: { command: 'powershell -ExecutionPolicy Bypass -Command "Write-Output `ok`"' } }),
      encoding: 'utf8',
    });
    assert.equal(okRes.status, 0, okRes.stderr);
    assert.equal(okRes.stdout.trim(), '');

    const encPush = Buffer.from('git push origin main', 'utf16le').toString('base64');
    const badRes = spawnSync(process.execPath, [hookPath], {
      input: JSON.stringify({ tool_name: 'PowerShell', cwd: 'C:/Temp', tool_input: { command: `powershell -EncodedCommand ${encPush}` } }),
      encoding: 'utf8',
    });
    assert.equal(badRes.status, 0, badRes.stderr);
    assert.match(badRes.stdout, /"permissionDecision":"deny"/);
  });
});

test('staged ward-boundary.mjs matches live ward-boundary.mjs across all ward-boundary.cases.jsonl cases', () => {
  withStagedHooksDir(hookPath => {
    const lines = readFileSync(casesFile, 'utf8').trim().split(/\r?\n/);
    for (const line of lines) {
      const stagedOut = execFileSync(process.execPath, [hookPath], { input: line, encoding: 'utf8' });
      const liveOut = execFileSync(process.execPath, [liveHook], { input: line, encoding: 'utf8' });
      const stagedDecision = stagedOut.includes('"deny"') ? 'DENY' : 'allow';
      const liveDecision = liveOut.includes('"deny"') ? 'DENY' : 'allow';
      assert.equal(stagedDecision, liveDecision, line);
    }
  });
});
