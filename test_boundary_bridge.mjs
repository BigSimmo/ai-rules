import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import {syncBuiltinESMExports} from 'node:module';
import {fileURLToPath} from 'node:url';

// The real JS adapter serialises the real envelope into the real Python decision.
// Intercept only its subprocess destination to inject offline metadata fixtures.
const original=childProcess.execFileSync;
let options={};
childProcess.execFileSync=(program,args,settings)=>{
  if(args.at(-1)==='decide') return original(program,['-E','-s','-B',fileURLToPath(new URL('./bridge_fixture.py',import.meta.url))],{
    ...settings,input:JSON.stringify({payload:JSON.parse(settings.input),...options})});
  return original(program,args,settings);
};
syncBuiltinESMExports();
const {scopedProviderRead}=await import('./ward-provider-read-adapter.mjs');
const {assessBoundary}=await import('./ward-host-hooks.mjs');
const cwd='D:/Repos/Ward-Flow';
const session='01a1aa21-0f65-7400-9ebe-e7f225efc1a0';
const direct={session_id:session,cwd,tool_name:'exec_command',tool_input:{cmd:'railway --version',workdir:cwd}};
const bash={session_id:session,cwd,tool_name:'Bash',hook_event_name:'PreToolUse',turn_id:'11111111-1111-1111-1111-111111111111',tool_input:{command:'railway --version'}};
const identity=()=>({ward:true,dedicated:true,known:true,historyVerified:true});
const decide=payload=>assessBoundary(payload,'codex',{identity,environment:{},permitsProviderRead:scopedProviderRead});
let count=0;
for(const payload of [direct,bash]) {
  assert.equal(decide(payload),null); count++;
  for(const fixture of [{expired:true},{child:true},{environment:{GH_REPO:'other/repo'}}]) {
    options=fixture; assert.ok(decide(payload)); count++;
  }
  options={};
  assert.ok(decide({...payload,session_id:'other'})); count++;
  const key=payload.tool_name==='Bash'?'command':'cmd';
  for(const command of ['railway up','railway --version; railway up','railway variables']) {
    assert.ok(decide({...payload,tool_input:{...payload.tool_input,[key]:command}})); count++;
  }
}
const mcp={session_id:session,cwd,tool_name:'mcp__codex_apps__railway__whoami',tool_input:{link_id:'link_6a770a4f2e108191918c4dbec307e858'}};
assert.equal(decide(mcp),null); count++;
assert.ok(decide({...mcp,tool_input:{...mcp.tool_input,extra:true}})); count++;
childProcess.execFileSync=original; syncBuiltinESMExports();
console.log(`${count} real-adapter/boundary bridge assertions passed`);
