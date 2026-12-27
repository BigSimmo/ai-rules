import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { assessBoundary, isAiRulesGuardFile } from './ward-host-hooks.mjs';
import { guardFileDecision, guardShellDecision, protectDecision } from './protect-ward-flow.mjs';

// Josh, 19 Dec 2026 09:55 AWST: these cases exercise the pre-19-Dec merge and production checks, kept as HARDSTOPS_STRICT=1
// (the one-step undo). test-full-autonomy-guards.mjs checks the new defaults.
process.env.HARDSTOPS_STRICT = '1';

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

test('Option 1A: Ward-Flow, Database, and PsychSift routine PR merges are ALLOWED while migration/guard/unverified PRs stay BLOCKED', () => {
  for (const repo of ['BigSimmo/Ward-Flow', 'BigSimmo/Database', 'BigSimmo/PsychSift']) {
    const allowedRes = assessBoundary(
      { tool_name: 'Bash', tool_input: { command: `gh pr merge 12 --merge -R ${repo}` }, cwd: 'C:/Temp' },
      'claude',
      { identity: () => ({ ward: false, known: false }), environment: {}, prChangedFiles: ['src/app.ts'] },
    );
    assert.equal(allowedRes, null, `${repo} routine PR merge must be allowed under Option 1A`);

    const migrationRes = assessBoundary(
      { tool_name: 'Bash', tool_input: { command: `gh pr merge 12 --merge -R ${repo}` }, cwd: 'C:/Temp' },
      'claude',
      { identity: () => ({ ward: false, known: false }), environment: {}, prChangedFiles: ['supabase/migrations/20261209010101_init.sql'] },
    );
    assert.equal(typeof migrationRes, 'string', `${repo} migration PR must stay blocked`);
    assert.match(migrationRes, /BLOCKED:/);
  }
  const wardGuardRes = assessBoundary(
    { tool_name: 'Bash', tool_input: { command: 'gh pr merge 12 --merge' }, cwd: 'D:/Repos/Ward-Flow' },
    'claude',
    { identity: wardId, environment: {}, prChangedFiles: ['.github/workflows/ward-flow.yml'] },
  );
  assert.equal(typeof wardGuardRes, 'string');
  assert.match(wardGuardRes, /BLOCKED:/);

  const chainedSafeRes = assessBoundary(
    { tool_name: 'Bash', tool_input: { command: 'gh pr merge 240 -R BigSimmo/ai-rules && gh pr merge 12 -R BigSimmo/Ward-Flow' }, cwd: 'C:/Temp' },
    'claude',
    { identity: aiRulesId, environment: {}, prChangedFiles: ['docs/readme.md'] },
  );
  assert.equal(chainedSafeRes, null);
});

test('Amendment 12: implicit PR lookup needs complete GitHub evidence', t => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'ai-rules-pr-lookup-'));
  const calls = [];
  const programs = [];
  const verified = { url: 'https://github.com/BigSimmo/ai-rules/pull/1', state: 'OPEN', changedFiles: 1, files: [{ path: 'global-rules.md', changeType: 'MODIFIED' }] };
  let response = verified;
  t.mock.method(childProcess, 'execFileSync', (program, args, options) => {
    programs.push(program);
    assert.equal(program, 'gh');
    calls.push({ args, cwd: options.cwd });
    if (response instanceof Error) throw response;
    return JSON.stringify(response);
  });
  syncBuiltinESMExports();
  try {
    const decision = (command = 'gh pr merge --squash', identity = aiRulesId) => assessBoundary(
      { tool_name: 'Bash', tool_input: { command }, cwd: dir },
      'claude',
      { identity, environment: {} },
    );
    assert.equal(decision(), null);
    assert.deepEqual(calls, [{ args: ['pr', 'view', '--json', 'changedFiles,files,state,url'], cwd: dir }]);
    const scopedDecision = assessBoundary(
      { tool_name: 'Bash', tool_input: { command: 'gh pr merge --squash' }, cwd: dir },
      'claude', { identity: aiRulesId, environment: { GH_REPO: 'BigSimmo/ai-rules' } },
    );
    assert.match(scopedDecision, /BLOCKED:/);
    assert.equal(calls.length, 1, 'an externally scoped selector must not be guessed');
    for (const command of ['gh pr merge --squash', 'gh pr merge 1 --squash']) {
      response = { ...verified, url: 'https://github.com/BigSimmo/PsychSift/pull/1' };
      assert.match(decision(command), /PR URL does not match target repository/);
      response = { ...verified, url: undefined };
      assert.match(decision(command), /PR URL is missing or outside BigSimmo repositories/);
      response = { ...verified, url: 'https://github.com/bigsimmo/AI-RULES/pull/1' };
      assert.equal(decision(command), null);
    }
    response = verified;
    assert.equal(decision('gh pr merge 1 --squash -R BigSimmo/ai-rules'), null);
    assert.equal(decision('gh pr -R BigSimmo/ai-rules merge 1 --squash'), null);
    assert.equal(decision('gh pr --repo=BigSimmo/ai-rules merge 1 --squash'), null);
    assert.equal(decision('gh pr -R BigSimmo/Ward-Flow view 1'), null);
    response = { ...verified, files: [{ path: 'ward-host-hooks.mjs', changeType: 'MODIFIED' }] };
    assert.match(decision('gh pr -R BigSimmo/ai-rules merge 1 --squash'), /BLOCKED:/);
    response = { ...verified, url: 'https://github.com/BigSimmo/ai-rules/pull/999' };
    assert.match(decision('gh pr merge 1 --squash -R BigSimmo/ai-rules'), /PR URL does not match target pull request number/);
    assert.match(decision('gh pr merge https://github.com/BigSimmo/ai-rules/pull/1 --squash'), /PR URL does not match target pull request number/);
    response = { ...verified, url: 'https://github.com/BigSimmo/PsychSift/pull/1' };
    assert.match(decision('gh pr merge 1 --squash -R BigSimmo/ai-rules'), /PR URL does not match target repository/);
    response = { ...verified, url: 'https://github.com/BigSimmo/PsychSift/pull/7' };
    assert.match(decision('gh pr merge 7 --squash', wardId), /PR URL does not match target repository/);
    response = { ...verified, url: 'https://github.com/BigSimmo/Ward-Flow/pull/7' };
    assert.equal(decision('gh pr merge 7 --squash', wardId), null);
    for (const inconclusive of [
      new Error('lookup unavailable'),
      { ...verified, state: 'CLOSED' },
      { ...verified, changedFiles: 2 },
      { ...verified, url: 'https://github.com/example/elsewhere/pull/1' },
      { ...verified, files: [{ path: 'ward-host-hooks.mjs', changeType: 'MODIFIED' }] },
      { ...verified, files: [{ path: 'renamed.md', changeType: 'RENAMED' }] },
    ]) {
      response = inconclusive;
      assert.match(decision(), /BLOCKED:/);
    }
    assert.ok(programs.every(program => program === 'gh'), 'implicit lookup failure must not fall back to a local diff');
  } finally {
    t.mock.restoreAll();
    syncBuiltinESMExports();
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Amendment 12 + 12 Dec 2026: protect-ward-flow allows global-rules.md edits in worktrees and in the live ai-rules copy', () => {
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

  // Josh, 12 Dec 2026: live instruction files are no longer guard files -> ALLOW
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
    assert.equal(guardFileDecision(JSON.stringify({ tool_name, tool_input, cwd })), null, `live global-rules.md edit must allow: ${tool_name} ${JSON.stringify(tool_input)}`);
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

test('Amendment 12: a Git read redirected within the shell worktree is allowed', () => {
  const cwd = 'D:/Worktrees/ai-rules-rule-fix';
  const elsewhere = `${os.homedir().replaceAll('\\', '/')}/ai-rules`;
  assert.equal(guardShellDecision(`git -C "${elsewhere}" status > "global-rules.md"`, 'bash', cwd), null);
});

test('12 Dec 2026: a compound command writing global-rules.md is allowed with or without a full path', () => {
  const cwd = 'D:/Worktrees/ai-rules-rule-fix';
  assert.equal(guardShellDecision('(\n  echo note > global-rules.md\n)', 'bash', cwd), null);
  assert.equal(guardShellDecision(`(\n  echo note > ${cwd}/global-rules.md\n)`, 'bash', cwd), null);
});

test('Amendment 12: a read-only interpreter leaves later shell worktree writes in the worktree', () => {
  const cwd = 'D:/Worktrees/ai-rules-rule-fix';
  const elsewhere = `${os.homedir().replaceAll('\\', '/')}/ai-rules`;
  for (const read of [`python -c "import os; os.chdir('${elsewhere}')"`, `node -e "process.chdir('${elsewhere}')"`]) {
    assert.equal(guardShellDecision(`${read}; echo x > "global-rules.md"`, 'bash', cwd), null);
  }
});

test('12 Dec 2026: agent instruction and skill files are editable; hook wiring, hardstops and the hard-line list stay guarded', () => {
  const home = os.homedir().replaceAll('\\', '/');
  for (const f of [`${home}/.claude/CLAUDE.md`, `${home}/.codex/AGENTS.md`, `${home}/.gemini/GEMINI.md`, `${home}/.grok/GROK.md`,
    `${home}/AppData/Local/hermes/SOUL.md`, `${home}/ai-rules/core.md`, `${home}/ai-rules/hermes-profile.md`,
    `${home}/ai-rules/skills/pr/SKILL.md`, `${home}/.claude/skills/x/SKILL.md`, `${home}/.claude/rules/style.md`]) {
    assert.equal(guardFileDecision(JSON.stringify({ tool_name: 'Edit', tool_input: { file_path: f }, cwd: 'C:/Temp' })), null, `instruction file editable: ${f}`);
  }
  for (const f of [`${home}/.claude/settings.json`, `${home}/.codex/hooks.json`, `${home}/.codex/config.toml`,
    `${home}/ai-rules/hardstops.mjs`, `${home}/ai-rules/sensitive-patterns.json`, `${home}/.claude/rules/hardstops.md`,
    `${home}/ai-rules/protect-ward-flow.mjs`]) {
    assert.ok(guardFileDecision(JSON.stringify({ tool_name: 'Edit', tool_input: { file_path: f }, cwd: 'C:/Temp' })), `guard file still guarded: ${f}`);
  }
});
