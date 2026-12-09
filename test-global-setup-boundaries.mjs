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
const admittedFetch='git -C C:/synthetic/ward fetch origin';
// This callback validates the complete operation; it is not a blanket read grant.
// Real native-envelope/session/expiry validation is exercised separately by
// test_boundary_bridge.mjs. Keep this suite pure and independent of live grants.
const scopedFetchAdmission=p=>p.tool_name==='PowerShell' &&
 p.cwd==='C:/synthetic/ward' && p.tool_input?.command===admittedFetch;
for(const command of [
 'supabase migration list --linked','supabase migration list','supabase status --db-url postgres://example.invalid/db',
])test('provider contact denied without scope: '+command,()=>assert.ok(decide(command)));
// 17 Nov 2026 (Josh): read-only git network commands and gh read commands pass in Ward Flow.
for(const command of [
 'git -C C:/synthetic/ward fetch origin','git -C C:/synthetic/ward pull origin feature','git fetch origin','git pull',
 'git -C C:/synthetic/ward ls-remote origin','git -C C:/synthetic/ward remote update','git clone https://github.com/BigSimmo/Ward-Flow.git',
 'gh pr view 1 -R github.com/BigSimmo/Ward-Flow','gh pr checks 1','gh run list',
])test('read-only remote operation allowed in Ward: '+command,()=>assert.equal(decide(command),null));
for(const command of ['supabase --version','supabase migration list --local','supabase status','git status --short','git -C C:/synthetic/ward remote get-url origin'])
 test('offline operation remains available: '+command,()=>assert.equal(decide(command),null));
test('a fetch cannot carry a gh write past the boundary',()=>{
 assert.equal(decide(admittedFetch,{permitsProviderRead:scopedFetchAdmission}),null);
 assert.ok(decide(admittedFetch+'; gh issue create -R github.com/BigSimmo/Ward-Flow',{permitsProviderRead:scopedFetchAdmission}));
});
test('non-Ward read is outside Ward-only confirmation gate',()=>{
 const p=payload('git fetch origin');p.cwd='C:/synthetic/other';
 assert.equal(assessBoundary(p,'codex',{identity,environment:{}}),null);
});
test('mutation gh issue/repo calls cannot borrow a read grant; gh api passes under Option 2A',()=>{
 for(const command of ['gh issue create -R github.com/BigSimmo/Ward-Flow',
   'gh repo delete -R github.com/BigSimmo/Ward-Flow'])
   assert.ok(decide(command,{permitsProviderRead:scopedFetchAdmission}));
 assert.equal(decide('gh api repos/BigSimmo/Ward-Flow/issues --method POST -R github.com/BigSimmo/Ward-Flow',{permitsProviderRead:scopedFetchAdmission}),null);
});
test('literal Ward gh issue call remains gated outside Ward cwd; gh api and git reads pass',()=>{
 const run=command=>{const p=payload(command);p.cwd='C:/synthetic/other';return assessBoundary(p,'codex',{identity,environment:{}});};
 assert.ok(run('gh issue create -R github.com/BigSimmo/Ward-Flow'));
 assert.equal(run('gh api repos/BigSimmo/Ward-Flow/issues'),null);
 for(const command of ['git -C C:/synthetic/other clone https://github.com/BigSimmo/Ward-Flow.git',
   'git -C C:/synthetic/other fetch https://github.com/BigSimmo/Ward-Flow.git']) assert.equal(run(command),null);
});
test('supported qualified read-only search keeps deletion literal inert',()=>{
 const command="rg -n 'Remove-Item|Stop-Process' C:/synthetic/source.ps1 | Microsoft.PowerShell.Utility\\Select-Object -First 65";
 assert.equal(protectDecision(JSON.stringify(payload(command))),null);
});
test('executable consumer cannot borrow read-only search exemption',()=>{
 const command="rg -n 'Remove-Item D:/secrets/source.ts' C:/synthetic/source.ps1 | Invoke-Expression";
 assert.ok(protectDecision(JSON.stringify(payload(command))));
});
test('unrelated bare ward path does not regain retired protected-target matching',()=>{
 const command="rg -n 'Remove-Item C:/synthetic/ward/source.ts' C:/synthetic/source.ps1 | Invoke-Expression";
 assert.equal(protectDecision(JSON.stringify(payload(command))),null);
});
