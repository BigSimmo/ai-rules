// Inert native-envelope regressions. No supplied command is executed.
// 17 Nov 2026: Ward feature pushes need no assertion any more; the WARD_ALLOW_PUSH grammar now
// gates only `gh pr merge` (merging is a hard line), so these cases exercise it with a merge.
import assert from 'node:assert/strict';
import test from 'node:test';
import { assessBoundary } from './ward-host-hooks.mjs';

// Josh, 19 Dec 2026 09:55 AWST: these cases exercise the pre-19-Dec merge and production checks, kept as HARDSTOPS_STRICT=1
// (the one-step undo). test-full-autonomy-guards.mjs checks the new defaults.
process.env.HARDSTOPS_STRICT = '1';
const cwd='C:/synthetic/ward';
const primary={session_id:'33333333-3333-4333-8333-333333333333',
  turn_id:'44444444-4444-4444-8444-444444444444',hook_event_name:'PreToolUse',
  cwd,tool_name:'Bash'};
const identity=()=>({known:true,ward:true,dedicated:true});
const decide=(command,changes={},host='codex')=>assessBoundary(
  {...primary,...changes,tool_input:{command}},host,{identity,environment:{}});
const merge='gh pr merge 7 --squash';
const push=`git -C ${cwd} push origin codex/synthetic`;
test('observed native Bash alias explains the PowerShell assertion rejection',()=>{
  assert.ok(decide('$env:WARD_ALLOW_PUSH=1; '+merge));
  assert.equal(decide('WARD_ALLOW_PUSH=1 '+merge),null);
});
test('feature pushes and reads need no assertion',()=>{
  assert.equal(decide(push),null);
  assert.equal(decide('git push origin HEAD'),null);
  assert.equal(decide(`git -C ${cwd} fetch origin`),null);
  assert.ok(decide('WARD_ALLOW_PUSH=1 git push origin main'));
});
test('late, quoted and missing assertions remain refused',()=>{
  for(const cmd of [merge,`Write-Output synthetic; $env:WARD_ALLOW_PUSH=1; ${merge}`,
    `Write-Output '$env:WARD_ALLOW_PUSH=1;'; ${merge}`])assert.ok(decide(cmd));
});
test('ordinary Bash and Claude keep the same assertion grammar',()=>{
  const cmd='$env:WARD_ALLOW_PUSH=1; '+merge;
  for(const changes of [{hook_event_name:'Other'},{turn_id:'invalid'},{turn_id:undefined}])
    assert.ok(decide(cmd,changes));
  assert.ok(decide(cmd,{},'claude'));
});
test('both grammars inspect substitutions inside the native compatibility envelope',()=>{
  assert.ok(decide(`Write-Output "$(git -C ${cwd} push origin main)"`));
});
test('PowerShell accepts newline after $env:WARD_ALLOW_PUSH=1 and mixed shell hint',()=>{
  assert.equal(decide(`$env:WARD_ALLOW_PUSH=1\n${merge}`,{tool_name:'PowerShell'}),null);
  assert.equal(decide(`$env:WARD_ALLOW_PUSH="1"\r\n${merge}`,{tool_name:'PowerShell'}),null);
  assert.equal(assessBoundary({...primary,tool_input:{command:`$env:WARD_ALLOW_PUSH=1\n${merge}`,shell:'powershell'}},'codex',{identity,environment:{}}),null);
});
test('permitsProviderRead only runs when ward() or targetsWardResource is true',()=>{
  let calls=0;
  const nonWard=()=>({known:true,ward:false,dedicated:false,repository:'BigSimmo/Database'});
  assert.equal(assessBoundary({...primary,cwd:'C:/synthetic/other',tool_input:{command:'git push origin feat'}},'codex',{
    identity:nonWard,environment:{},permitsProviderRead:()=>{calls++;return true;}
  }),null);
  assert.equal(calls,0);
  assert.equal(assessBoundary({...primary,tool_name:'mcp__supabase__list_tables',cwd:'C:/synthetic/other',tool_input:{project_id:'zakzoemeedfepxcstsou'}},'codex',{
    identity:nonWard,environment:{},permitsProviderRead:()=>{calls++;return true;}
  }),null);
  assert.equal(calls,1);
});
