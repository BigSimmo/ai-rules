// Inert native-adapter checks; no files, Python or provider calls are performed.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import cp from 'node:child_process';
import {syncBuiltinESMExports} from 'node:module';
import {scopedProviderRead} from './ward-provider-read-adapter.mjs';
function fixture(grant, action, {size, reported, chunk = 32769} = {}) {
  const {readFileSync,openSync,readSync,closeSync,fstatSync}=fs;
  const exec=cp.execFileSync;
  const trace={reads:0,execs:[],bytes:0,closed:0,unbounded:false};
  const raw=Buffer.from(JSON.stringify({schemaVersion:1,approvals:[grant]}));
  const data=size ? Buffer.concat([raw,Buffer.alloc(size-raw.length,32)]) : raw;
  fs.readFileSync=()=>{trace.unbounded=true;return data;};
  fs.openSync=()=>{trace.reads++;return 123;};
  fs.fstatSync=()=>({isFile:()=>true,size:reported ?? data.length});
  fs.readSync=(_fd,buffer,offset,length)=>{
    const count=data.copy(buffer,offset,trace.bytes,trace.bytes+Math.min(chunk,length));
    trace.bytes+=count;
    return count;
  };
  fs.closeSync=()=>{trace.closed++;};
  cp.execFileSync=(python,args,options)=>{trace.execs.push({python,args,options});return 'true';};
  syncBuiltinESMExports();
  try {action(trace);} finally {
    Object.assign(fs,{readFileSync,openSync,readSync,closeSync,fstatSync});
    cp.execFileSync=exec;syncBuiltinESMExports();
  }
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

test('store input is bounded before parsing, including short reads',()=>{
  for(const size of [32768,32769,1024*1024]) {
    fixture(grant,trace=>{
      assert.equal(scopedProviderRead(payload),size===32768);
      assert.equal(trace.unbounded,false);
      assert.ok(trace.bytes<=32769);
      assert.equal(trace.closed,1);
      assert.equal(trace.execs.length,size===32768?1:0);
    },{size,chunk:127});
  }
});

test('a store that grows or shrinks after inspection is refused and closed',()=>{
  for(const [size,reported] of [[65536,32768],[4096,2048],[2048,4096]]) {
    fixture(grant,trace=>{
      assert.equal(scopedProviderRead(payload),false);
      assert.equal(trace.bytes,Math.min(size,32769));
      assert.equal(trace.closed,1);
      assert.equal(trace.execs.length,0);
    },{size,reported,chunk:317});
  }
});
