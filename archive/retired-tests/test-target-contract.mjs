import assert from 'node:assert/strict';
import test from 'node:test';
import {assessBoundary} from './ward-host-hooks.mjs';
const identity=d=>({known:['C:/synthetic/other','C:/synthetic/other2','C:/synthetic/project','C:/synthetic/$TARGET'].includes(d),ward:d==='C:/synthetic/project',repository:'Synthetic/Other'});
const repositoryIdentity=repo=>({known:repo.toLowerCase()==='synthetic/other',ward:false});
const decide=(command,tool='PowerShell',environment={})=>assessBoundary({tool_name:tool,cwd:'C:/synthetic/other',tool_input:{command}},'codex',{identity,repositoryIdentity,environment});
for(const [name,command,denied] of [
 ['single verified target','git -C C:/synthetic/other push origin HEAD',false],
 ['duplicate absolute targets','git -C C:/synthetic/other2 -C C:/synthetic/other push origin HEAD',true],
 ['asserted duplicate targets','$env:WARD_ALLOW_PUSH=1; git -C C:/synthetic/project -C C:/synthetic/other push origin HEAD',true],
 ['dynamic path rejected even if literal path exists','git -C C:/synthetic/$TARGET push origin HEAD',true],
 ['qualified verified gh target','gh pr create --repo github.com/Synthetic/Other',false],
 ['bare host omitted','gh pr create --repo Synthetic/Other',true],
 ['visible namespace','$env:GIT_NAMESPACE="other"; git -C C:/synthetic/other push origin HEAD',true],
 ['visible GH repo','$env:GH_REPO="Synthetic/Different"; gh pr create --repo github.com/Synthetic/Other',true],
 ['merge boolean cannot hide target','gh pr merge 5 --repo github.com/Synthetic/Other -m --repo github.com/Synthetic/Different',true],
 ['positional conflict preserved','gh pr merge https://github.com/Synthetic/Different/pull/5 --repo github.com/Synthetic/Other',true],
 ['subject remains data','gh pr merge 5 --subject "--repo github.com/Synthetic/Different" --repo github.com/Synthetic/Other',false],
]) test(name,()=>assert.equal(Boolean(decide(command)),denied));
test('inherited namespace and GH repo invalidate qualification',()=>{
 assert.ok(decide('git -C C:/synthetic/other push origin HEAD','PowerShell',{GIT_NAMESPACE:'other'}));
 assert.ok(decide('gh pr create --repo github.com/Synthetic/Other','PowerShell',{GH_REPO:'Synthetic/Different'}));
});
test('exact configured Desktop Commander route',()=>{
 assert.ok(decide('git push origin HEAD','mcp__Desktop_Commander__start_process'));
 assert.ok(decide('supabase db push --project-ref zakzoemeedfepxcstsou','mcp__Desktop_Commander__start_process'));
 assert.equal(decide('git -C C:/synthetic/other push origin HEAD','mcp__Desktop_Commander__start_process'),null);
});
