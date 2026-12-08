// Pure decision tests: commands are inert strings; no shell, provider or native hook runs.
import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtempSync, mkdirSync, rmSync} from 'node:fs';
import {homedir} from 'node:os';
import path from 'node:path';
import {protectDecision} from './protect-ward-flow.mjs';
import {assessBoundary} from './ward-host-hooks.mjs';
const commandPayload = (command, tool='Bash') => ({tool_name:tool,cwd:'C:/synthetic/plain',tool_input:{command,cmd:command}});
const deletion = 'rm -rf C:/Users/joshs/ai-rules/global-rules.md';
const powershellDeletion = 'Remove-Item -LiteralPath C:/Users/joshs/ai-rules/global-rules.md';

// G-HOOK-FP-01: inert archive operands, never a Move-Item invocation.
const archiveDestination = 'C:/Users/joshs/Backups/claude-work/guard-fixture/new-archive-target';
const archiveSource = 'C:/synthetic/task-owned/ordinary.txt';
const archiveCommand = `Move-Item -LiteralPath '${archiveSource}' -Destination '${archiveDestination}'`;
test('a standalone literal archive checks its source instead of its new backup destination', () => {
  assert.equal(protectDecision(JSON.stringify(commandPayload(archiveCommand, 'PowerShell'))), null);
  assert.equal(protectDecision(JSON.stringify(commandPayload(
    archiveCommand.replace('Move-Item', 'Microsoft.PowerShell.Management\\Move-Item'), 'PowerShell'))), null);
});

test('literal archive scope retains protected sources and whole checkouts', () => {
  for (const source of ['D:/secrets/file.txt', 'C:/Users/joshs/Backups/kept.txt',
    'C:/Users/joshs/ai-rules', 'D:/Worktrees/retained-checkout']) {
    const command = `Move-Item -LiteralPath '${source}' -Destination '${archiveDestination}'`;
    assert.ok(protectDecision(JSON.stringify(commandPayload(command, 'PowerShell'))), source);
  }
});

test('literal archive retains checkout protection for a double-quoted apostrophe source', () => {
  // Outside checkout containers and the guard's intentional Temp/tmp exemption.
  const fixture = mkdtempSync(path.join(homedir(), 'archive-operand-fixture-'));
  try {
    const source = path.join(fixture, "josh's-project");
    mkdirSync(path.join(source, '.git'), {recursive:true});
    const command = `Move-Item -LiteralPath "${source}" -Destination '${archiveDestination}'`;
    assert.ok(protectDecision(JSON.stringify(commandPayload(command, 'PowerShell'))));
  } finally {
    rmSync(fixture, {recursive:true, force:true});
  }
});

test('archive operand exception never covers unknown syntax, overwrite flags or wrappers', () => {
  for (const command of [
    archiveCommand + ' -Force',
    archiveCommand.replace(archiveSource, 'C:/synthetic/task-owned/*'),
    archiveCommand.replace(`'${archiveSource}'`, '$source'),
    `$destination = '${archiveDestination}'; ` + archiveCommand.replace(`'${archiveDestination}'`, '$destination'),
    archiveCommand + '; Get-Date',
    '& ' + archiveCommand,
    `powershell -Command "${archiveCommand}"`,
    archiveCommand.replace(archiveDestination, 'C:/Users/joshs/Backups'),
    archiveCommand.replace(archiveDestination, 'D:/secrets/new-archive-target'),
  ]) assert.ok(protectDecision(JSON.stringify(commandPayload(command, 'PowerShell'))), command);
});

test('archive-shaped prose does not exempt other commands or publication boundaries', () => {
  const command = archiveCommand + '; git push origin main';
  assert.ok(protectDecision(JSON.stringify(commandPayload(command, 'PowerShell'))));
  assert.ok(assessBoundary(commandPayload(command, 'PowerShell'), 'codex', {
    identity: () => ({ward:true,dedicated:true,known:true}), environment: {},
  }));
});
for (const [label, command, tool, denied] of [
  ['direct deletion', deletion, 'Bash', true],
  ['double quoted substitution', `echo "$(${deletion})"`, 'Bash', true],
  ['single quoted literal', `echo '$(${deletion})'`, 'Bash', false],
  ['backtick substitution', 'echo "`'+deletion+'`"', 'Bash', true],
  ['escaped dollar', 'echo "\\$('+deletion+')"', 'Bash', false],
  ['search expansion', `rg "$(${deletion})" .`, 'Bash', true],
  ['commit message expansion', `git commit -m "$(${deletion})"`, 'Bash', true],
  ['PowerShell expansion', `echo "$(${powershellDeletion})"`, 'PowerShell', true],
  ['PowerShell single quoted literal', `echo '$(${powershellDeletion})'`, 'PowerShell', false],
  ['PowerShell escaped dollar', 'echo "`$('+powershellDeletion+')"', 'PowerShell', false],
  ['quoted patch heredoc literal', `apply_patch <<'PATCH'\n*** Begin Patch\n*** Update File: plain.txt\n+$(${deletion})\n*** End Patch\nPATCH`, 'Bash', false],
  ['unquoted patch heredoc expansion', `apply_patch <<PATCH\n*** Begin Patch\n*** Update File: plain.txt\n+'$(${deletion})'\n*** End Patch\nPATCH`, 'Bash', true],
  ['multiline unquoted patch expansion', `apply_patch <<PATCH\n*** Begin Patch\n*** Update File: plain.txt\n+$(\n${deletion}\n)\n*** End Patch\nPATCH`, 'Bash', true],
  ['multiline quoted patch literal', `apply_patch <<'PATCH'\n*** Begin Patch\n*** Update File: plain.txt\n+$(\n${deletion}\n)\n*** End Patch\nPATCH`, 'Bash', false],
  ['multiline escaped patch literal', `apply_patch <<PATCH\n*** Begin Patch\n*** Update File: plain.txt\n+\\$(\n${deletion}\n)\n*** End Patch\nPATCH`, 'Bash', false],
  ['unquoted patch heredoc inert prose', `apply_patch <<PATCH\n*** Begin Patch\n*** Update File: plain.txt\n+${deletion}\n*** End Patch\nPATCH`, 'Bash', false],
  ['deletion after quoted heredoc', `apply_patch <<'PATCH'\n*** Begin Patch\n*** End Patch\nPATCH\n${deletion}`, 'Bash', true],
  ['literal patch tool body', `*** Begin Patch\n*** Update File: plain.txt\n+$(${deletion})\n*** End Patch`, 'apply_patch', false],
  ['patch deletion header', '*** Begin Patch\n*** Delete File: C:/Users/joshs/ai-rules/global-rules.md\n*** End Patch', 'apply_patch', true],
  ['patch deletion of an ordinary file (17 Nov 2026)', '*** Begin Patch\n*** Delete File: ward-flow.ts\n*** End Patch', 'apply_patch', false],
  ['reversible unstage', 'git restore --staged ward-flow.ts', 'Bash', false],
  ['existing override assertion', 'CLAUDE_ALLOW_PROTECTED_DELETE=1 '+deletion, 'Bash', false],
]) test(label, () => assert.equal(Boolean(protectDecision(JSON.stringify(commandPayload(command,tool)))), denied));

const wardIdentity = () => ({ward:true,dedicated:true,known:true,historyVerified:true});
const otherIdentity = () => ({ward:false,dedicated:false,known:true});
for (const [label, command, tool, denied] of [
  // 17 Nov 2026: feature pushes and gh pr create need no ceremony in Ward Flow; main, force and merge stay blocked.
  ['feature push allowed', 'git push origin HEAD', 'Bash', false],
  ['feature push with upstream allowed', 'git push -u origin feature/x', 'Bash', false],
  ['gh pr create allowed', 'gh pr create --fill', 'Bash', false],
  ['push to main blocked', 'git push origin main', 'Bash', true],
  ['force-push blocked', 'git push --force origin feature/x', 'Bash', true],
  ['force-with-lease blocked', 'git push --force-with-lease origin feature/x', 'Bash', true],
  ['nested push to main blocked', 'bash -c "git push origin HEAD:main"', 'Bash', true],
  ['merge on a still-protected repo blocked', 'gh pr merge 12 --squash -R BigSimmo/ai-rules', 'Bash', true],
  ['merge in Ward Flow own repo allowed (9 Dec 2026)', 'gh pr merge 12 --squash', 'Bash', false],
  ['PsychSift merge blocked from Ward cwd', 'gh pr merge 12 -R BigSimmo/PsychSift', 'Bash', true],
  ['Database merge blocked from Ward cwd', 'gh pr merge 12 -R BigSimmo/Database', 'Bash', true],
  ['auto-merge on a still-protected repo blocked', 'gh pr merge 12 --auto --squash -R BigSimmo/ai-rules', 'Bash', true],
  ['Bash first-token assertion allows an approved merge', 'WARD_ALLOW_PUSH=1 gh pr merge 12 --squash -R BigSimmo/ai-rules', 'Bash', false],
  ['PowerShell first-statement assertion allows an approved merge', '$env:WARD_ALLOW_PUSH=1; gh pr merge 12 --squash -R BigSimmo/ai-rules', 'PowerShell', false],
  ['PowerShell quoted assertion', '$env:WARD_ALLOW_PUSH="1"; gh pr merge 12 --squash -R BigSimmo/ai-rules', 'PowerShell', false],
  ['PowerShell syntax is not a Bash assertion', '$env:WARD_ALLOW_PUSH=1; gh pr merge 12 -R BigSimmo/ai-rules', 'Bash', true],
  ['PowerShell assertion after command', 'gh pr merge 12 -R BigSimmo/ai-rules; $env:WARD_ALLOW_PUSH=1;', 'PowerShell', true],
  ['invalid assertion value', '$env:WARD_ALLOW_PUSH=10; gh pr merge 12 -R BigSimmo/ai-rules', 'PowerShell', true],
  ['assertion does not unlock a push to main', 'WARD_ALLOW_PUSH=1 git push origin main', 'Bash', true],
  ['provider CLI from Ward', 'supabase db push', 'Bash', true],
  ['provider CLI assertion grants nothing', 'WARD_ALLOW_PUSH=1 railway up', 'Bash', true],
  ['wrapped provider CLI', 'npx --yes supabase db push', 'Bash', true],
  ['tagged provider CLI', 'npx --yes supabase@latest db push', 'Bash', true],
  ['ranged provider CLI', 'npm exec -- supabase@^2 db push', 'Bash', true],
  ['tagged railway CLI', 'pnpm exec railway@next up', 'Bash', true],
  ['scoped railway CLI package', 'npx --yes @railway/cli status', 'Bash', true],
  ['tagged scoped railway CLI package', 'npx --yes @railway/cli@latest status', 'Bash', true],
  ['scoped railway CLI prose', 'echo "npx --yes @railway/cli@latest status"', 'Bash', false],
  ['tagged provider prose', 'echo "npx supabase@latest db push"', 'Bash', false],
  ['provider CLI expansion', 'echo "$(railway up)"', 'Bash', true],
  ['provider name in prose', 'echo "supabase db push"', 'Bash', false],
  ['PowerShell true provider block (own Ward project allowed, 9 Dec 2026)', 'if ($true) { npx --yes supabase@latest link --project-ref zakzoemeedfepxcstsou }', 'PowerShell', false],
  ['PowerShell true provider block (other project)', 'if ($true) { npx --yes supabase@latest link --project-ref synthetic-other }', 'PowerShell', true],
  ['PowerShell false provider block (own Ward project allowed, 9 Dec 2026)', 'if ($false) { npx --yes supabase@latest link --project-ref zakzoemeedfepxcstsou }', 'PowerShell', false],
  ['PowerShell false provider block (other project)', 'if ($false) { npx --yes supabase@latest link --project-ref synthetic-other }', 'PowerShell', true],
  ['PowerShell true publication block', 'if ($true) { git push origin main }', 'PowerShell', true],
  ['PowerShell false publication block', 'if ($false) { git push origin main }', 'PowerShell', true],
  ['PowerShell provider block literal', "Write-Output 'if ($true) { npx --yes supabase@latest link --project-ref zakzoemeedfepxcstsou }'", 'PowerShell', false],
  ['own Ward project db push allowed', 'supabase db push --project-ref zakzoemeedfepxcstsou', 'Bash', false],
  ['own project with db-url blocked', 'supabase db push --project-ref zakzoemeedfepxcstsou --db-url postgres://x', 'Bash', true],
  ['railway beside own project blocked', 'railway up && supabase db push --project-ref zakzoemeedfepxcstsou', 'Bash', true],
  ['gh issue create in Ward allowed', 'gh issue create --title x', 'Bash', false],
  ['gh issue delete blocked', 'gh issue delete 3', 'Bash', true],
  ['gh repo edit blocked', 'gh repo edit --visibility public', 'Bash', true],
  ['gh api own issues allowed', 'gh api repos/BigSimmo/Ward-Flow/issues', 'Bash', false],
  ['gh api PsychSift blocked', 'gh api repos/BigSimmo/PsychSift/issues', 'Bash', true],
  ['PowerShell publication block literal', 'Write-Output "if ($true) { git push origin HEAD }"', 'PowerShell', false],
]) test(label, () => assert.equal(Boolean(assessBoundary(commandPayload(command,tool),'codex',{identity:wardIdentity})),denied));

const providerPayload = (project_id, cwd='C:/synthetic/plain') => ({tool_name:'mcp__codex_apps__supabase_apply_migration',cwd,tool_input:{project_id,name:'inert',query:'-- inert'}});
const forkIdentity = () => ({ward:true,dedicated:false,known:true,historyVerified:true});
test('known target denied outside the verified Ward Flow checkout', () => {
  for(const identity of [forkIdentity,otherIdentity]) assert.ok(assessBoundary(providerPayload('zakzoemeedfepxcstsou'),'codex',{identity,permitsSupabase:()=>false}));
});
test('own Ward project is allowed from the verified Ward Flow checkout only (9 Dec 2026)', () => {
  assert.equal(assessBoundary(providerPayload('zakzoemeedfepxcstsou'),'codex',{identity:wardIdentity,permitsSupabase:()=>false}),null);
});
test('existing exact MCP grant still honoured for codex only', () => {
  assert.equal(assessBoundary(providerPayload('zakzoemeedfepxcstsou'), 'codex', { identity: forkIdentity, permitsSupabase: () => true }), null);
  assert.equal(assessBoundary({ tool_name: 'mcp__railway__list_services', cwd: 'D:/Repos/Ward-Flow', tool_input: {} }, 'codex', { identity: wardIdentity, permitsRailway: () => true }), null);
  // Grant validators check Codex session provenance; other hosts have none, so a grant must never admit them.
  for (const host of ['hermes', 'antigravity']) {
    assert.ok(assessBoundary(providerPayload('zakzoemeedfepxcstsou'), host, { identity: forkIdentity, permitsSupabase: () => true }));
    assert.ok(assessBoundary({ tool_name: 'mcp__railway__list_services', cwd: 'D:/Repos/Ward-Flow', tool_input: {} }, host, { identity: wardIdentity, permitsRailway: () => true }));
  }
  assert.ok(assessBoundary(providerPayload('zakzoemeedfepxcstsou'), 'codex', { identity: forkIdentity, permitsSupabase: () => false }));
});
test('unrelated project untouched outside Ward', () => assert.equal(assessBoundary(providerPayload('synthetic-other'),'codex',{identity:otherIdentity}),null));
test('target selector is not query text', () => {
  const payload=providerPayload('synthetic-other'); payload.tool_input.query='-- zakzoemeedfepxcstsou';
  assert.equal(assessBoundary(payload,'codex',{identity:otherIdentity}),null);
});
test('CLI known target denied outside Ward', () => assert.ok(assessBoundary(commandPayload('supabase db push --project-ref zakzoemeedfepxcstsou'),'codex',{identity:otherIdentity})));
test('tagged CLI known target denied outside Ward', () => assert.ok(assessBoundary(commandPayload('npx --yes supabase@latest link --project-ref zakzoemeedfepxcstsou'),'codex',{identity:otherIdentity})));
test('tagged CLI unrelated target untouched outside Ward', () => assert.equal(assessBoundary(commandPayload('npx --yes supabase@latest link --project-ref synthetic-other'),'codex',{identity:otherIdentity}),null));
test('CLI unrelated target untouched outside Ward', () => assert.equal(assessBoundary(commandPayload('supabase db push --project-ref synthetic-other'),'codex',{identity:otherIdentity}),null));
test('unsupported MCP shell route is not silently treated as local', () => assert.equal(assessBoundary(commandPayload('git push origin HEAD','mcp__unverified__shell'),'codex',{identity:wardIdentity}),null));
