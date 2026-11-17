// Inert native-envelope regressions. No supplied command is executed.
// 17 Nov 2026: Ward feature pushes need no assertion any more; the WARD_ALLOW_PUSH grammar now
// gates only `gh pr merge` (merging is a hard line), so these cases exercise it with a merge.
import assert from 'node:assert/strict';
import test from 'node:test';
import { assessBoundary } from './ward-host-hooks.mjs';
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
