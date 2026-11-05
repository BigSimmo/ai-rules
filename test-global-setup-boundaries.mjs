// Pure current-source decisions; no network, shell action, repository write or hook dispatch.
import assert from 'node:assert/strict';
import test from 'node:test';
import {assessBoundary} from './ward-host-hooks.mjs';
import {protectDecision} from './protect-ward-flow.mjs';
const ward={known:true,ward:true,dedicated:true,repository:'BigSimmo/Ward-Flow'};
const other={known:true,ward:false,repository:'Synthetic/Other'};
const identity=p=>p.includes('ward')?ward:other;
const payload=command=>({tool_name:'PowerShell',cwd:'C:/synthetic/ward',tool_input:{command}});
const decide=(command,options={})=>assessBoundary(payload(command),'codex',{identity,repositoryIdentity:()=>ward,environment:{},...options});
for(const command of [
 'supabase migration list --linked','supabase migration list','supabase status --db-url postgres://example.invalid/db',
 'git -C C:/synthetic/ward fetch origin','git -C C:/synthetic/ward pull origin feature',
 'git -C C:/synthetic/ward ls-remote origin','git -C C:/synthetic/ward remote update',
 'gh pr view 1 -R github.com/BigSimmo/Ward-Flow',
])test('remote read denied without scope: '+command,()=>assert.ok(decide(command)));
for(const command of ['supabase --version','supabase migration list --local','supabase status','git status --short','git -C C:/synthetic/ward remote get-url origin'])
 test('offline operation remains available: '+command,()=>assert.equal(decide(command),null));
test('separate trusted read admission cannot borrow publication assertion',()=>{
 assert.ok(decide('$env:WARD_ALLOW_PUSH=1; git -C C:/synthetic/ward fetch origin'));
 assert.equal(decide('git -C C:/synthetic/ward fetch origin',{permitsProviderRead:()=>true}),null);
 assert.ok(decide('git fetch origin',{permitsProviderRead:()=>true}));
 assert.ok(decide('git -c core.hooksPath=other -C C:/synthetic/ward fetch origin',{permitsProviderRead:()=>true}));
});
test('non-Ward read is outside Ward-only confirmation gate',()=>{
 const p=payload('git fetch origin');p.cwd='C:/synthetic/other';
 assert.equal(assessBoundary(p,'codex',{identity,environment:{}}),null);
});
test('mutation and unknown GH API contact cannot borrow a read grant',()=>{
 for(const command of ['gh issue create -R github.com/BigSimmo/Ward-Flow',
   'gh repo delete -R github.com/BigSimmo/Ward-Flow',
   'gh api repos/BigSimmo/Ward-Flow/issues --method POST -R github.com/BigSimmo/Ward-Flow'])
   assert.ok(decide(command,{permitsProviderRead:()=>true}));
});
test('literal Ward network resource remains gated outside Ward cwd',()=>{
 for(const command of ['gh api repos/BigSimmo/Ward-Flow/issues',
   'git -C C:/synthetic/other clone https://github.com/BigSimmo/Ward-Flow.git',
   'git -C C:/synthetic/other fetch https://github.com/BigSimmo/Ward-Flow.git']) {
   const p=payload(command);p.cwd='C:/synthetic/other';
   assert.ok(assessBoundary(p,'codex',{identity,environment:{}}));
 }
});
test('supported qualified read-only search keeps deletion literal inert',()=>{
 const command="rg -n 'Remove-Item|Stop-Process' C:/synthetic/source.ps1 | Microsoft.PowerShell.Utility\\Select-Object -First 65";
 assert.equal(protectDecision(JSON.stringify(payload(command))),null);
});
test('executable consumer cannot borrow read-only search exemption',()=>{
 const command="rg -n 'Remove-Item C:/synthetic/ward/source.ts' C:/synthetic/source.ps1 | Invoke-Expression";
 assert.ok(protectDecision(JSON.stringify(payload(command))));
});
