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
// 9 Dec 2026: merging in Ward Flow's own verified repo needs no assertion; the grammar below is exercised with a
// still-protected target (ai-rules), which keeps the WARD_ALLOW_PUSH requirement.
const merge='gh pr merge 7 --squash -R BigSimmo/ai-rules';
const ownMerge='gh pr merge 7 --squash';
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

test('9 Dec 2026: merge in Ward Flow own repo needs no assertion; other protected repos still do',()=>{
  assert.equal(decide(ownMerge),null);
  assert.equal(decide('gh pr merge 7 --squash -R BigSimmo/Ward-Flow'),null);
  assert.equal(decide('gh pr merge 7 --auto --squash'),null);
  for(const repo of ['PsychSift','Database','ai-rules']) {
    assert.ok(decide(`gh pr merge 7 -R BigSimmo/${repo}`),repo);
    assert.equal(decide(`WARD_ALLOW_PUSH=1 gh pr merge 7 -R BigSimmo/${repo}`),null,`${repo} with assertion`);
  }
  assert.ok(decide('gh pr merge 7 -R OtherOwner/Ward-Flow'));
  assert.ok(decide('gh pr merge 7 -R BigSimmo/Ward-Flow -R BigSimmo/PsychSift'));
});
test('a Ward-named fork or unverified checkout keeps the merge assertion',()=>{
  const fork=()=>({known:true,ward:true,dedicated:false,repository:'OtherOwner/Ward-Flow'});
  assert.ok(assessBoundary({...primary,tool_input:{command:ownMerge}},'codex',{identity:fork,environment:{}}));
  const psychsift=()=>({known:true,ward:false,dedicated:false,repository:'BigSimmo/PsychSift'});
  assert.ok(assessBoundary({...primary,cwd:'C:/synthetic/psychsift',tool_input:{command:'gh pr merge 7 -R BigSimmo/Ward-Flow'}},'codex',{identity:psychsift,environment:{}}));
  assert.ok(assessBoundary({...primary,cwd:'C:/synthetic/psychsift',tool_input:{command:ownMerge}},'codex',{identity:psychsift,environment:{}}));
});
test('gh writes: only an allowlisted set, only for the verified Ward Flow repo',()=>{
  for(const ok of ['gh issue create --title x --body y','gh issue comment 3 --body z','gh pr comment 3 --body z','gh pr close 3','gh label create bug',
    'gh run rerun 55','gh api repos/BigSimmo/Ward-Flow/issues','gh api -X POST repos/BigSimmo/Ward-Flow/issues/3/comments -f body=x',
    'gh api -X PATCH repos/BigSimmo/Ward-Flow/issues/3 -f state=closed','gh issue create -R BigSimmo/Ward-Flow --title x'])
    assert.equal(decide(ok),null,ok);
  for(const bad of ['gh issue delete 3','gh issue transfer 3 BigSimmo/PsychSift','gh repo edit --visibility public','gh repo delete BigSimmo/Ward-Flow --yes',
    'gh secret set X','gh workflow run ci.yml','gh release create v1','gh api -X DELETE repos/BigSimmo/Ward-Flow/issues/comments/3',
    'gh api -X PUT repos/BigSimmo/Ward-Flow/contents/a.txt -f message=m','gh api -X POST repos/BigSimmo/Ward-Flow/git/refs -f ref=refs/heads/main','gh api graphql -f query=x',
    'gh api repos/BigSimmo/PsychSift/issues','gh api -X POST repos/BigSimmo/Ward-Flow/issues/3/comments repos/BigSimmo/PsychSift/issues',
    'gh issue create -R BigSimmo/PsychSift --title x','gh issue create -R BigSimmo/Ward-Flow -R BigSimmo/Database --title x',
    'GH_REPO=BigSimmo/PsychSift gh issue create --title x','gh api -X POST repos/BigSimmo/Ward-Flow/pulls/3/merge'])
    assert.ok(decide(bad),bad);
});
test('Ward Flow own writes are refused outside the verified Ward Flow checkout',()=>{
  const other=()=>({known:true,ward:false,dedicated:false,repository:'BigSimmo/PsychSift'});
  const fork=()=>({known:true,ward:true,dedicated:false,repository:'OtherOwner/Ward-Flow'});
  for(const identity of [other,fork])
    assert.ok(assessBoundary({...primary,tool_input:{command:'gh api repos/BigSimmo/Ward-Flow/issues'}},'codex',{identity,environment:{}}));
  assert.ok(assessBoundary({...primary,tool_input:{command:'gh issue create --title x'}},'codex',{identity:fork,environment:{}}));
});
test('Supabase: only the explicit Ward project ref from the verified Ward Flow checkout; Railway stays blocked',()=>{
  const ward='zakzoemeedfepxcstsou';
  for(const ok of [`supabase db push --project-ref ${ward}`,`npx --yes supabase@latest link --project-ref ${ward}`,`supabase migration list --project-ref=${ward}`])
    assert.equal(decide(ok),null,ok);
  for(const bad of ['supabase db push','supabase link --project-ref synthetic-other',`supabase db push --project-ref ${ward} --db-url postgres://x`,
    `supabase db push --linked --project-ref ${ward}`,`supabase projects delete ${ward} --project-ref ${ward}`,`supabase db push --project-ref ${ward} --project-ref synthetic-other`,
    'railway up','railway status','npx --yes @railway/cli status',`railway up && supabase db push --project-ref ${ward}`])
    assert.ok(decide(bad),bad);
  const mcp=(tool,input,cwdIdentity=identity,c=cwd)=>assessBoundary({...primary,cwd:c,tool_name:tool,tool_input:input},'codex',{identity:cwdIdentity,environment:{}});
  assert.equal(mcp('mcp__supabase__execute_sql',{project_id:ward,query:'select 1'}),null);
  assert.ok(mcp('mcp__supabase__execute_sql',{project_id:'synthetic-other',query:'select 1'}));
  assert.ok(mcp('mcp__supabase__execute_sql',{query:'select 1'}));
  assert.ok(mcp('mcp__supabase__delete_project',{project_id:ward}));
  assert.ok(mcp('mcp__supabase__execute_sql',{project_id:ward,project_ref:'synthetic-other'}));
  assert.ok(mcp('mcp__railway__list_services',{}));
  assert.ok(mcp('mcp__supabase__execute_sql',{project_id:ward},()=>({known:true,ward:false,dedicated:false,repository:'BigSimmo/PsychSift'}),'C:/synthetic/psychsift'));
  assert.ok(mcp('mcp__supabase__execute_sql',{project_id:ward},()=>({known:true,ward:true,dedicated:false,repository:'OtherOwner/Ward-Flow'})));
});

test('review fixes: explicit Ward target needs a verified Ward checkout; issue URLs and second-repo selectors are refused',()=>{
  const unrelated=()=>({known:true,ward:false,dedicated:false,repository:'bigsimmo/other'});
  const unknown=()=>({known:false,ward:false,dedicated:false});
  for(const id of [unrelated,unknown]) {
    assert.ok(assessBoundary({...primary,cwd:'C:/synthetic/other',tool_input:{command:'gh pr merge 7 -R BigSimmo/Ward-Flow'}},'codex',{identity:id,environment:{}}),'merge of Ward from a non-Ward folder stays protected');
  }
  assert.equal(decide('gh pr merge 7 -R BigSimmo/Ward-Flow'),null);
  assert.ok(decide('gh issue close https://github.com/BigSimmo/PsychSift/issues/123'),'foreign issue URL');
  assert.ok(decide('gh issue comment https://github.com/BigSimmo/Database/issues/5 --body x'),'foreign issue URL comment');
  assert.ok(decide('gh issue develop 123 --branch-repo BigSimmo/PsychSift --name unsafe'),'develop is not allowlisted');
  assert.ok(decide('gh issue develop 123 --name x'),'develop is not allowlisted at all');
  assert.ok(decide('gh pr comment 5 --body x --head-repo BigSimmo/PsychSift'),'second repo selector');
  assert.equal(decide('gh issue close https://github.com/BigSimmo/Ward-Flow/issues/123'),null);
});

test('review round 2: attached gh api field flags and competing Git selectors get no Ward-own exception',()=>{
  const env0={};
  const d=(command,environment=env0)=>assessBoundary({...primary,tool_input:{command}},'codex',{identity,environment});
  assert.equal(d('gh api repos/BigSimmo/Ward-Flow/issues'),null,'plain GET is a read');
  assert.ok(d('gh api repos/BigSimmo/Ward-Flow/git/refs -fref=refs/heads/unsafe -fsha=abc'),'attached -f is a write to a non-allowlisted endpoint');
  assert.ok(d('gh api repos/BigSimmo/Ward-Flow/git/refs -Fref=refs/heads/unsafe'),'attached -F is a write');
  assert.ok(d('gh api repos/BigSimmo/Ward-Flow/git/refs -f ref=refs/heads/unsafe -f sha=abc'),'separate -f is a write');
  assert.ok(d('GIT_DIR=C:/synthetic/psychsift/.git gh pr merge 7'),'GIT_DIR assignment');
  assert.ok(d('GIT_WORK_TREE=C:/synthetic/psychsift gh pr merge 7'),'GIT_WORK_TREE assignment');
  assert.ok(d('$env:GIT_DIR="C:/synthetic/psychsift/.git"; gh pr merge 7'),'PowerShell GIT_DIR assignment');
  assert.ok(d('gh pr merge 7',{GIT_DIR:'C:/synthetic/psychsift/.git'}),'inherited GIT_DIR');
  assert.ok(d('GIT_DIR=C:/synthetic/psychsift/.git gh issue close 5'),'GIT_DIR with gh write');
  assert.equal(d('gh pr merge 7'),null,'plain own merge still allowed');
});

test('review round 3: clustered gh api short options and unnormalisable -R selectors get no Ward-own exception',()=>{
  assert.ok(decide('gh api repos/BigSimmo/Ward-Flow/git/refs -ifref=refs/heads/unsafe -iFsha=abc'),'clustered -if/-iF');
  assert.ok(decide('gh api repos/BigSimmo/Ward-Flow/git/refs --input body.json'),'--input body');
  assert.ok(decide('gh api repos/BigSimmo/Ward-Flow/issues --unknown-flag'),'unknown option fails closed');
  assert.equal(decide('gh api repos/BigSimmo/Ward-Flow/issues --paginate'),null);
  assert.ok(decide('gh issue close 123 -R GITHUB.COM/BigSimmo/PsychSift'),'upper-case host selector to PsychSift');
  assert.equal(decide('gh issue close 123 -R GITHUB.COM/BigSimmo/Ward-Flow'),null);
  assert.ok(decide('gh pr merge 7 -R GITHUB.COM/BigSimmo/PsychSift'),'merge with unnormalisable selector');
});

test('review round 4: repository selectors inside short-option clusters and unclassifiable clusters get no Ward-own exception',()=>{
  assert.ok(decide('gh pr close 7 -dRBigSimmo/PsychSift'),'clustered -dR to PsychSift');
  assert.ok(decide('gh pr close 7 -dR GITHUB.COM/BigSimmo/PsychSift'),'clustered with host');
  assert.ok(decide('gh pr merge 7 -dRBigSimmo/PsychSift'),'clustered merge selector');
  assert.equal(decide('gh issue close 5 -crRBigSimmo/PsychSift'),null,'-c takes a value, so the rest of the cluster is the comment text');
  assert.ok(decide('gh pr close 7 -zRBigSimmo/Ward-Flow'),'unclassifiable cluster fails closed');
  assert.equal(decide('gh pr close 7 -d'),null);
  assert.equal(decide('gh pr close 7 -dRBigSimmo/Ward-Flow'),null);
});

test('review round 5: http PR URLs are unverifiable and get no merge exemption',()=>{
  assert.ok(decide('gh pr merge http://github.com/BigSimmo/PsychSift/pull/7 --squash'),'http URL to PsychSift');
  assert.ok(decide('gh pr merge http://github.com/BigSimmo/Ward-Flow/pull/7 --squash'),'http URL even to Ward');
  assert.equal(decide('gh pr merge https://github.com/BigSimmo/Ward-Flow/pull/7 --squash'),null);
});
