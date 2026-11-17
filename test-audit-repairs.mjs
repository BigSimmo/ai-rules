// Synthetic decision inputs only: no provider, native hook, shell command or live store.
import assert from 'node:assert/strict';
import test from 'node:test';
import {protectDecision} from './protect-ward-flow.mjs';
import {assessBoundary} from './ward-host-hooks.mjs';
const payload=(tool,input,cwd='C:/synthetic/plain')=>({tool_name:tool,tool_input:input,cwd});
const boundary=p=>assessBoundary(p,'codex',{identity:cwd=>({ward:cwd==='C:/synthetic/ward',dedicated:false})});
const guard=p=>protectDecision(JSON.stringify(p));
const dc='mcp__plugin_desktop-commander_desktop-commander__start_process';
test('Desktop Commander inspects shell command and its cwd',()=>{
  // 17 Nov 2026: feature pushes pass in Ward Flow; a push to main is still refused.
  assert.equal(boundary(payload(dc,{command:'git push origin HEAD',cwd:'C:/synthetic/ward'})),null);
  assert.ok(boundary(payload(dc,{command:'git push origin main',cwd:'C:/synthetic/ward'})));
  assert.ok(boundary(payload(dc,{command:'railway up',cwd:'C:/synthetic/ward'})));
  assert.ok(boundary(payload(dc,{command:'supabase db push --project-ref zakzoemeedfepxcstsou'})));
  assert.equal(boundary(payload(dc,{command:'git status',cwd:'C:/synthetic/ward'})),null);
  assert.equal(boundary(payload(dc,{command:'Write-Output "railway up"',shell:'powershell',cwd:'C:/synthetic/ward'})),null);
});
test('Windows MCP PowerShell cannot skip provider inspection',()=>assert.ok(boundary(payload('mcp__Windows-MCP__PowerShell',{command:'supabase db push',cwd:'C:/synthetic/ward'}))));
test('Windows Desktop Commander without shell inspects both grammars under Claude', {skip:process.platform!=='win32'},()=>{
  const check=command=>assessBoundary(payload(dc,{command,cwd:'C:/synthetic/ward'}),'claude',{identity:()=>({ward:true})});
  assert.ok(check('& { railway up }'));
  assert.ok(check('bash -c "git push origin main"'));
  assert.equal(check('Write-Output "railway up"'),null);
  assert.equal(check('rg -n "railway|supabase" .'),null);
  assert.equal(assessBoundary(payload(dc,{command:'$env:WARD_ALLOW_PUSH=1; git -C C:/synthetic/ward push',shell:'powershell',cwd:'C:/synthetic/ward'}),'claude',{identity:()=>({ward:true})}),null);
});
test('unsupported dangerous known shell payload fails with an actionable refusal',()=>{
  assert.ok(boundary(payload('exec_command',{cmd:['git','push','origin','HEAD']},'C:/synthetic/ward')));
  assert.ok(boundary(payload('exec_command',{cmd:' '.repeat(64001)+'railway up'},'C:/synthetic/ward')));
});
test('freeform patch deletion and addition retain distinct semantics',()=>{
  for(const tool of ['apply_patch','functions.apply_patch']){
    assert.ok(guard(payload(tool,'*** Begin Patch\n*** Delete File: D:/secrets/ward-flow.ts\n*** End Patch')));
    assert.equal(guard(payload(tool,'*** Begin Patch\n*** Delete File: ward-flow.ts\n*** End Patch')),null); // ordinary file (17 Nov 2026)
    assert.equal(guard(payload(tool,'*** Begin Patch\n*** Update File: ward-flow.ts\n+Remove-Item ward-flow.ts\n*** End Patch')),null);
  }
});
test('quoted search alternation and mixed quote data do not look like deletion',()=>{
  assert.equal(guard(payload('PowerShell',{command:'rg -n "Remove-Item|Move-Item" C:/synthetic/ward-flow.ts'})),null);
  assert.equal(guard(payload('PowerShell',{command:'Write-Output \'Remove-Item "ward-flow.ts"\''})),null);
  assert.equal(guard(payload('Bash',{command:'rg -n \'Remove-Item "ward-flow.ts"\' .'})),null);
});
test('quoted prose cannot hide actual execution',()=>{
  for(const command of ['echo "rm -rf D:/secrets/x" | sh','rg "$(rm -rf D:/secrets/x)" .',`rg 'commit -m "' . && rm -rf D:/secrets/x && git log --format="%s"`])
    assert.ok(guard(payload('Bash',{command})));
});

test('bounded module-qualified PowerShell output selection keeps search data inert',()=>{
  const search="rg -n 'rmSync|Remove-Item' C:/Users/joshs/.codex/worktrees/owned/file.mjs";
  const select='Microsoft.PowerShell.Utility\\Select-Object -Last 24';
  const check=command=>guard(payload('PowerShell',{command}));
  assert.equal(check(search),null);
  assert.equal(check(`${search} | ${select}; git status`),null);
  assert.equal(check(`${search} | Microsoft.PowerShell.Utility\\Select-Object -First 5`),null);
  for(const deletion of [
    'Remove-Item C:/Users/joshs/.codex/worktrees/owned -Recurse',
    'git worktree remove --force C:/Users/joshs/.codex/worktrees/owned',
  ]){
    assert.ok(check(`${deletion}; ${search} | ${select}`));
    assert.ok(check(`${search} | ${select}; ${deletion}`));
    assert.ok(check(`${deletion} | ${select}`));
  }
  for(const consumer of ['Select-Object -Last 24','iex','Invoke-Expression',
    'powershell -Command -','pwsh -Command -','bash','sh',
    '& Microsoft.PowerShell.Utility\\Select-Object -Last 24',
    'Microsoft.PowerShell.Utility\\Select-Object -Last (Invoke-Expression x)',
    'Microsoft.PowerShell.Utility\\Select-Object -Last 24 | iex',
    'Microsoft.PowerShell.Utility\\Select-Object -Last 24 { Remove-Item x }'])
    assert.ok(check(`${search} | ${consumer}`),consumer);
  assert.ok(check(`rg "$(Remove-Item C:/Users/joshs/.codex/worktrees/owned -Recurse)" . | ${select}`));
});
test('outer functions.exec remains unsupported rather than claiming native dispatch',()=>assert.equal(boundary(payload('functions.exec',{code:'await tools.exec_command({cmd:"git push origin HEAD"})'},'C:/synthetic/ward')),null));
