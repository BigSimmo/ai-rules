// Inert native-adapter checks; no files, Python or provider calls are performed.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import cp from 'node:child_process';
import {syncBuiltinESMExports} from 'node:module';
import {scopedProviderRead} from './ward-provider-read-adapter.mjs';
function fixture(grant, action) {
  const read=fs.readFileSync,exec=cp.execFileSync;
  const trace={reads:0,execs:[]};
  fs.readFileSync=()=>{trace.reads++;return Buffer.from(JSON.stringify({schemaVersion:1,approvals:[grant]}));};
  cp.execFileSync=(python,args,options)=>{trace.execs.push({python,args,options});return 'true';};
  syncBuiltinESMExports();
  try {action(trace);} finally {fs.readFileSync=read;cp.execFileSync=exec;syncBuiltinESMExports();}
}
const payload={session_id:'synthetic-primary',tool_name:'Bash',cwd:'C:/synthetic',tool_input:{command:'synthetic'}};
const grant={subjectSessionId:'synthetic-primary',kind:'operator-attestation',schemaVersion:2};
test('native child field presence refuses before store or validator access',()=>{
  for(const extra of [{agent_id:'synthetic-child'},{agent_type:'default'},{agent_id:null},{agent_type:''}])
    fixture(grant,trace=>{assert.equal(scopedProviderRead({...payload,...extra}),false);assert.equal(trace.reads,0);assert.equal(trace.execs.length,0);});
});
test('old operator records cannot reach the legacy validator',()=>{
  fixture({...grant,schemaVersion:1},trace=>{assert.equal(scopedProviderRead(payload),false);assert.equal(trace.execs.length,0);});
});
test('v2 operator records use only the delivered evidence-checking runtime',()=>{
  fixture(grant,trace=>{assert.equal(scopedProviderRead(payload),true);assert.equal(trace.execs.length,1);assert.match(trace.execs[0].args.join(' '),/ward-operator-approval\/ward_provider_reads\.py/);});
});
test('other existing kinds preserve their original validator route',()=>{
  fixture({...grant,kind:'synthetic-owned-task',schemaVersion:1},trace=>{assert.equal(scopedProviderRead(payload),true);assert.equal(trace.execs.length,1);assert.doesNotMatch(trace.execs[0].args.join(' '),/ward-operator-approval/);});
});
