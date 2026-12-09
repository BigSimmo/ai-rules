import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { assessBoundary, isAiRulesGuardFile } from './ward-host-hooks.mjs';
import { guardFileDecision, guardShellDecision, protectDecision } from './protect-ward-flow.mjs';

const aiRulesId = d => (/ai-rules/i.test(d) ? { ward: false, known: true, repository: 'BigSimmo/ai-rules' } : { ward: false, known: false });
const wardId = () => ({ ward: true, dedicated: true, known: true, repository: 'BigSimmo/Ward-Flow' });

test('Amendment 12: ai-rules rule-text-only PR merge is ALLOWED without WARD_ALLOW_PUSH=1 across hosts', () => {
  const safeFiles = ['global-rules.md', 'core.md', 'working-rules.md', 'README.md', 'skills/google-drive-stoicable/SKILL.md', 'rules-rollout.py'];
  for (const overrideMode of ['allow', 'ask', 'deny']) {
    for (const [command, cwd, identity] of [
      ['gh pr merge 240 --squash -R BigSimmo/ai-rules', 'C:/Temp', aiRulesId],
      ['gh pr merge https://github.com/BigSimmo/ai-rules/pull/240 --squash', 'C:/Temp', aiRulesId],
      ['GH_REPO=BigSimmo/ai-rules gh pr merge 240 --auto --squash', 'C:/Temp', aiRulesId],
      ['gh pr merge 240 --squash', 'D:/Worktrees/ai-rules-rule-fix', aiRulesId],
      ['gh pr merge --squash', 'D:/Worktrees/ai-rules-rule-fix', aiRulesId],
    ]) {
      const res = assessBoundary(
        { tool_name: 'Bash', tool_input: { command }, cwd },
        'claude',
        { identity, environment: {}, overrideMode, aiRulesChangedFiles: safeFiles },
      );
      assert.equal(res, null, `${overrideMode} should allow safe ai-rules PR merge: ${command}`);
    }
  }
});

test('Amendment 12: ai-rules guard-file PR merge is BLOCKED without WARD_ALLOW_PUSH=1', () => {
  const guardSamples = [
    'ward-host-hooks.mjs',
    'protect-ward-flow.mjs',
    'hardstops.mjs',
    'hardstops.py',
    'shared-guard-adapter.mjs',
    '.github/workflows/root-budget.yml',
    '.github/CODEOWNERS',
    '.claude/settings.json',
    '.codex/hooks.json',
    '.gemini/settings.json',
    'hooks-src/pretool.mjs',
    'PERMISSIONS.md',
    'guards.json',
    'estop.mjs',
    'patient-filter.mjs',
    'old/mail-guard.mjs',
  ];
  for (const guardFile of guardSamples) {
    assert.equal(isAiRulesGuardFile(guardFile), true, `isAiRulesGuardFile must flag ${guardFile}`);
    const res = assessBoundary(
      { tool_name: 'Bash', tool_input: { command: 'gh pr merge 241 --squash -R BigSimmo/ai-rules' }, cwd: 'C:/Temp' },
      'claude',
      { identity: aiRulesId, environment: {}, aiRulesChangedFiles: [guardFile] },
    );
    assert.equal(typeof res, 'string', `guard-only PR touching ${guardFile} must be blocked`);
    assert.match(res, /BLOCKED:/);
  }
});

test('Amendment 12: ai-rules mixed rule-text + guard-file PR merge is BLOCKED', () => {
  const res = assessBoundary(
    { tool_name: 'Bash', tool_input: { command: 'gh pr merge 242 --squash -R BigSimmo/ai-rules' }, cwd: 'C:/Temp' },
    'claude',
    { identity: aiRulesId, environment: {}, aiRulesChangedFiles: ['global-rules.md', 'core.md', 'protect-ward-flow.mjs'] },
  );
  assert.equal(typeof res, 'string');
  assert.match(res, /BLOCKED:/);
});

test('Amendment 12: ai-rules unknown or empty changed-file list FAILS CLOSED (BLOCKED)', () => {
  for (const badList of [[], null, () => undefined, [''], [123], () => null, () => []]) {
    const res = assessBoundary(
      { tool_name: 'Bash', tool_input: { command: 'gh pr merge 243 --squash -R BigSimmo/ai-rules' }, cwd: 'C:/Temp' },
      'claude',
      { identity: aiRulesId, environment: {}, aiRulesChangedFiles: badList },
    );
    assert.equal(typeof res, 'string', `fail-closed expected for ${JSON.stringify(badList)}`);
    assert.match(res, /BLOCKED:/);
  }
});

test('Amendment 12: Ward-Flow, Database, and PsychSift PR merges stay 100% BLOCKED (even with safe files injected)', () => {
  for (const repo of ['BigSimmo/Ward-Flow', 'BigSimmo/Database', 'BigSimmo/PsychSift']) {
    const res = assessBoundary(
      { tool_name: 'Bash', tool_input: { command: `gh pr merge 12 --squash -R ${repo}` }, cwd: 'C:/Temp' },
      'claude',
      { identity: () => ({ ward: false, known: false }), environment: {}, aiRulesChangedFiles: ['global-rules.md'] },
    );
    assert.equal(typeof res, 'string', `${repo} must stay blocked`);
    assert.match(res, /BLOCKED:/);
  }
  const wardRes = assessBoundary(
    { tool_name: 'Bash', tool_input: { command: 'gh pr merge 12 --squash' }, cwd: 'D:/Repos/Ward-Flow' },
    'claude',
    { identity: wardId, environment: {}, aiRulesChangedFiles: ['global-rules.md'] },
  );
  assert.equal(typeof wardRes, 'string');
  assert.match(wardRes, /BLOCKED:/);

  const chainedRes = assessBoundary(
    { tool_name: 'Bash', tool_input: { command: 'gh pr merge 240 -R BigSimmo/ai-rules && gh pr merge 12 -R BigSimmo/Ward-Flow' }, cwd: 'C:/Temp' },
    'claude',
    { identity: aiRulesId, environment: {}, aiRulesChangedFiles: ['global-rules.md'] },
  );
  assert.equal(typeof chainedRes, 'string');
  assert.match(chainedRes, /BLOCKED:/);
});

test('Amendment 12: live git diff fallback on local ai-rules repo allows non-main rule branch and fails closed on guard/main', () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'ai-rules-live-diff-'));
  try {
    const git = (...args) => execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
    git('init', '-b', 'main');
    git('config', 'user.email', 'test@example.invalid');
    git('config', 'user.name', 'Test');
    git('remote', 'add', 'origin', 'https://github.com/BigSimmo/ai-rules.git');
    writeFileSync(path.join(dir, 'global-rules.md'), 'base\n', 'utf8');
    writeFileSync(path.join(dir, 'ward-host-hooks.mjs'), '// base\n', 'utf8');
    git('add', '.');
    git('commit', '-m', 'init');
    git('update-ref', 'refs/remotes/origin/main', 'HEAD');

    // On main -> fail closed
    assert.equal(typeof assessBoundary(
      { tool_name: 'Bash', tool_input: { command: 'gh pr merge --squash' }, cwd: dir },
      'claude',
    ), 'string');

    // Non-main branch with rule-text only -> ALLOW
    git('checkout', '-b', 'fix/rule-only');
    writeFileSync(path.join(dir, 'global-rules.md'), 'updated rule\n', 'utf8');
    git('commit', '-am', 'rule edit');
    assert.equal(assessBoundary(
      { tool_name: 'Bash', tool_input: { command: 'gh pr merge --squash' }, cwd: dir },
      'claude',
    ), null);

    // Non-main branch touching guard file -> BLOCK
    writeFileSync(path.join(dir, 'ward-host-hooks.mjs'), '// guard edit\n', 'utf8');
    git('commit', '-am', 'guard edit');
    const blocked = assessBoundary(
      { tool_name: 'Bash', tool_input: { command: 'gh pr merge --squash' }, cwd: dir },
      'claude',
    );
    assert.equal(typeof blocked, 'string');
    assert.match(blocked, /BLOCKED:/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Amendment 12: protect-ward-flow allows global-rules.md edits in worktrees while protecting live ai-rules/global-rules.md', () => {
  const home = os.homedir().replaceAll('\\', '/');
  const liveRules = `${home}/ai-rules/global-rules.md`;
  const worktreeRules = 'D:/Worktrees/ai-rules-rule-fix/global-rules.md';

  // Worktree shell & native edits -> ALLOW
  for (const [tool_name, tool_input, cwd] of [
    ['Bash', { command: `echo "rule" >> "${worktreeRules}"` }, 'C:/Temp'],
    ['Bash', { command: `python -c "open('${worktreeRules}','a').write('x')"` }, 'C:/Temp'],
    ['PowerShell', { command: `Set-Content -Path "${worktreeRules.replaceAll('/', '\\')}" -Value "x"` }, 'C:/Temp'],
    ['Bash', { command: 'echo "rule" >> global-rules.md' }, 'D:/Worktrees/ai-rules-rule-fix'],
    ['Bash', { command: 'git -C D:/Worktrees/ai-rules-rule-fix restore global-rules.md' }, 'C:/Temp'],
    ['Edit', { file_path: worktreeRules }, 'C:/Temp'],
    ['edit_file', { TargetFile: worktreeRules }, 'C:/Temp'],
    ['apply_patch', { patch: `*** Begin Patch\n*** Update File: ${worktreeRules}\n*** End Patch` }, 'C:/Temp'],
  ]) {
    assert.equal(guardFileDecision(JSON.stringify({ tool_name, tool_input, cwd })), null, `worktree edit must allow: ${tool_name} ${JSON.stringify(tool_input)}`);
  }

  // Live ai-rules/global-rules.md direct edits -> ASK/BLOCK (guardFileDecision returns { reason })
  for (const [tool_name, tool_input, cwd] of [
    ['Bash', { command: `echo "rule" >> "${liveRules}"` }, 'C:/Temp'],
    ['Bash', { command: `python -c "open('${liveRules}','a').write('x')"` }, 'C:/Temp'],
    ['PowerShell', { command: `Set-Content -Path "${liveRules.replaceAll('/', '\\')}" -Value "x"` }, 'C:/Temp'],
    ['Bash', { command: 'echo "rule" >> global-rules.md' }, `${home}/ai-rules`],
    ['Bash', { command: `cd "${home}/ai-rules" && echo "rule" >> global-rules.md` }, 'D:/Worktrees/ai-rules-rule-fix'],
    ['Bash', { command: `python -c "import os; os.chdir('${home}/ai-rules'); open('global-rules.md','w')"` }, 'D:/Worktrees/ai-rules-rule-fix'],
    ['Bash', { command: `python -c "open('${worktreeRules}','a'); open('${liveRules}','w')"` }, 'D:/Worktrees/ai-rules-rule-fix'],
    ['Bash', { command: 'echo "rule" >> global-rules.md' }, 'C:/Temp'],
    ['Edit', { file_path: liveRules }, 'C:/Temp'],
    ['edit_file', { TargetFile: liveRules }, 'C:/Temp'],
    ['apply_patch', { patch: `*** Begin Patch\n*** Update File: ${liveRules}\n*** End Patch` }, 'C:/Temp'],
  ]) {
    assert.ok(guardFileDecision(JSON.stringify({ tool_name, tool_input, cwd })), `live/stray global-rules.md edit must trigger guard: ${tool_name} ${JSON.stringify(tool_input)}`);
  }

  // Live global-rules.md deletes stay blocked by protectDecision
  assert.ok(protectDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command: `rm "${liveRules}"` }, cwd: 'C:/Temp' })));
  assert.ok(protectDecision(JSON.stringify({ tool_name: 'PowerShell', tool_input: { command: `Remove-Item "${liveRules.replaceAll('/', '\\')}"` }, cwd: 'C:/Temp' })));

  // True guard files inside a worktree still trigger GUARD_NAMES
  for (const guardFile of ['protect-ward-flow.mjs', 'ward-host-hooks.mjs', 'run-ward-shell-hook.mjs', 'PERMISSIONS.md']) {
    assert.ok(guardShellDecision(`echo x >> D:/Worktrees/ai-rules-rule-fix/${guardFile}`, 'bash', 'C:/Temp'), `worktree guard file must still trigger GUARD_NAMES: ${guardFile}`);
  }
  assert.ok(guardFileDecision(JSON.stringify({ tool_name: 'Edit', tool_input: { file_path: `${home}/ai-rules/protect-ward-flow.mjs` }, cwd: 'C:/Temp' })));
});
