import assert from 'node:assert/strict';
import test from 'node:test';
import {assessBoundary,publicationCommand,wardIdentity} from './ward-host-hooks.mjs';

// Pure dispatch decisions, no shell/native/provider execution.
const knownOther='C:/synthetic/other';
const knownWard='C:/synthetic/ward';
const unknown='C:/synthetic/plain';
const identity=directory=>({known:[knownOther,knownWard].includes(directory),ward:directory===knownWard,dedicated:directory===knownWard});
const decide=(command,cwd=unknown)=>assessBoundary({tool_name:'exec_command',cwd,tool_input:{cmd:command,shell:'powershell.exe'}},'codex',{identity,permitsRailway:()=>false,permitsSupabase:()=>false});
for(const [name,command,cwd,denied] of [
  ['unknown unqualified publication','git push origin HEAD',unknown,true],
  ['unknown inert block publication','if ($false) { git push origin HEAD }',unknown,true],
  ['unknown assertion cannot qualify','$env:WARD_ALLOW_PUSH=1; git push origin HEAD',unknown,true],
  ['unrelated preceding qualification cannot qualify','git -C C:/synthetic/other status; git push origin HEAD',unknown,true],
  ['quoted path cannot qualify',"Write-Output 'git -C C:/synthetic/other push'; git push origin HEAD",unknown,true],
  ['later cd cannot qualify','git push origin HEAD; cd C:/synthetic/other',unknown,true],
  ['earlier cd is not inferred','cd C:/synthetic/other; git push origin HEAD',unknown,true],
  ['relative qualifier remains unknown','git -C other push origin HEAD',unknown,true],
  ['absolute missing checkout remains unknown','git -C C:/synthetic/missing push origin HEAD',unknown,true],
  ['verified explicit unrelated checkout','git -C C:/synthetic/other push origin HEAD',unknown,false],
  ['verified attached unrelated checkout','git -CC:/synthetic/other push origin HEAD',unknown,false],
  ['known unrelated caller requires explicit target','git push origin HEAD',knownOther,true],
  ['known Ward caller retains assertion requirement','git push origin HEAD',knownWard,true],
  ['known Ward assertion cannot replace target','$env:WARD_ALLOW_PUSH=1; git push origin HEAD',knownWard,true],
  ['explicit Ward retains assertion requirement','git -C C:/synthetic/ward push origin HEAD',unknown,true],
  ['explicit Ward with assertion','$env:WARD_ALLOW_PUSH=1; git -C C:/synthetic/ward push origin HEAD',unknown,false],
  ['each publication needs its own qualifier','git -C C:/synthetic/other push origin HEAD; git push origin HEAD',unknown,true],
  ['each independently verified qualifier','git -C C:/synthetic/other push origin HEAD; git -C C:/synthetic/other push origin branch',unknown,false],
  ['alternate git-dir cannot borrow C qualifier','git -C C:/synthetic/other --git-dir C:/synthetic/missing push origin HEAD',unknown,true],
  ['later relative C invalidates absolute qualifier','git -C C:/synthetic/other -C child push origin HEAD',unknown,true],
  ['nested unqualified publication','powershell -Command "git push origin HEAD"',unknown,true],
  ['substitution unqualified publication','Write-Output "$(git push origin HEAD)"',unknown,true],
  ['unknown gh publication refused','gh pr create',unknown,true],
  ['quoted publication remains literal',"Write-Output 'git push origin HEAD'",unknown,false],
  ['unrelated provider remains outside this mitigation','supabase link --project-ref synthetic-other',unknown,false],
]) test(name,()=>assert.equal(Boolean(decide(command,cwd)),denied));

test('unknown denial comes before assertion',()=>assert.match(decide('$env:WARD_ALLOW_PUSH=1; git push origin HEAD'),/cannot establish the execution repository/));
test('boolean publication API retained',()=>{
  assert.equal(publicationCommand('git push origin HEAD'),true);
  assert.equal(publicationCommand('git -C C:/synthetic/other status'),false);
  assert.equal(publicationCommand('echo "git push origin HEAD"'),false);
});
test('absent identity is explicitly unknown',()=>assert.deepEqual(wardIdentity(null),{ward:false,dedicated:false,known:false}));

// Integration with the independently repaired multi-grammar Windows adapter.
test('unknown Desktop Commander context inspects both grammars before assertion',()=>{
 const check=command=>assessBoundary({tool_name:'mcp__plugin_desktop-commander_desktop-commander__start_process',cwd:unknown,tool_input:{command}},'claude',{identity});
 assert.ok(check('if ($false) { git push origin HEAD }'));
 assert.ok(check('$env:WARD_ALLOW_PUSH=1; git push origin HEAD'));
 assert.equal(check("echo 'git push origin HEAD'"),null);
});

for(const [label,command] of [
 ['Bash inline Git directory','GIT_DIR=C:/synthetic/project/.git git -C C:/synthetic/other push origin HEAD'],
 ['Bash export Git directory','export GIT_DIR=C:/synthetic/project/.git; git -C C:/synthetic/other push origin HEAD'],
 ['PowerShell Git directory','$env:GIT_DIR="C:/synthetic/project/.git"; git -C C:/synthetic/other push origin HEAD'],
 ['PowerShell spaced assignment','$env:GIT_WORK_TREE = "C:/synthetic/project"; git -C C:/synthetic/other push origin HEAD'],
 ['configuration environment','GIT_CONFIG_COUNT=1 git -C C:/synthetic/other push origin HEAD'],
]) test('unknown qualification refuses competing '+label,()=>assert.ok(decide(command)));
test('repository environment text in prose does not invalidate explicit qualification',()=>{
 assert.equal(decide("echo 'GIT_DIR=C:/synthetic/project/.git'; git -C C:/synthetic/other push origin HEAD"),null);
 assert.equal(decide("Write-Output '$env:GIT_DIR=C:/synthetic/project/.git'; git -C C:/synthetic/other push origin HEAD"),null);
});

test('environment qualification refusal retains Ward target evidence for known callers',()=>{
 const identity=d=>({known:['C:/synthetic/other','C:/synthetic/project'].includes(d),ward:d==='C:/synthetic/project',dedicated:d==='C:/synthetic/project'});
 for(const [tool,command] of [
  ['Bash','GIT_CONFIG_COUNT=0 git -CC:/synthetic/project push origin HEAD'],
  ['PowerShell','$env:GIT_CONFIG_COUNT=0; git -CC:/synthetic/project push origin HEAD'],
  ['Bash','GIT_CONFIG_COUNT=0 git -c color.ui=false -C C:/synthetic/project push origin HEAD'],
 ]) assert.ok(assessBoundary({tool_name:tool,cwd:'C:/synthetic/other',tool_input:{command}},'codex',{identity}));
});
