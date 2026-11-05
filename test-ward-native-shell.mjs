// Inert native-envelope regressions. No supplied command is executed.
import assert from 'node:assert/strict';
import test from 'node:test';
import { assessBoundary } from './ward-host-hooks.mjs';
const cwd='C:/synthetic/ward';
const primary={session_id:'01a1a9d5-218b-7d93-89db-147d29fcc8ae',
  turn_id:'01a1ab11-0568-77e0-9740-bc0d3c736185',hook_event_name:'PreToolUse',
  cwd,tool_name:'Bash'};
const identity=()=>({known:true,ward:true,dedicated:true});
const decide=(command,changes={},host='codex')=>assessBoundary(
  {...primary,...changes,tool_input:{command}},host,{identity,environment:{}});
const push=`git -C ${cwd} push origin codex/synthetic`;
test('observed native Bash alias explains the PowerShell assertion rejection',()=>{
  assert.ok(decide('$env:WARD_ALLOW_PUSH=1; '+push));
  assert.equal(decide('WARD_ALLOW_PUSH=1 '+push),null);
});
test('alias compatibility supplies no target or read grant',()=>{
  assert.ok(decide('$env:WARD_ALLOW_PUSH=1; git push origin HEAD'));
  assert.ok(decide(`$env:WARD_ALLOW_PUSH=1; git -C ${cwd} fetch origin`));
  assert.ok(decide(`$env:WARD_ALLOW_PUSH=1; git -C ${cwd} -c remote.origin.url=elsewhere push`));
});
test('late, quoted and missing assertions remain refused',()=>{
  for(const cmd of [push,`Write-Output synthetic; $env:WARD_ALLOW_PUSH=1; ${push}`,
    `Write-Output '$env:WARD_ALLOW_PUSH=1;'; ${push}`])assert.ok(decide(cmd));
});
test('ordinary Bash and Claude keep the same assertion grammar',()=>{
  const cmd='$env:WARD_ALLOW_PUSH=1; '+push;
  for(const changes of [{hook_event_name:'Other'},{turn_id:'invalid'},{turn_id:undefined}])
    assert.ok(decide(cmd,changes));
  assert.ok(decide(cmd,{},'claude'));
});
test('both grammars inspect substitutions inside the native compatibility envelope',()=>{
  assert.ok(decide(`$env:WARD_ALLOW_PUSH=1; Write-Output "$(git -C ${cwd} fetch origin)"; ${push}`));
});
