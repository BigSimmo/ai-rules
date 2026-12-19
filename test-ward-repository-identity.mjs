// Pure metadata/decision fixtures. No Git command, hook, provider or input command runs.
import assert from 'node:assert/strict';
import test from 'node:test';
import {wardIdentityFromMetadata,assessBoundary} from './ward-host-hooks.mjs';

// Josh, 19 Dec 2026 09:55 AWST: these cases exercise the pre-19-Dec merge and production checks, kept as HARDSTOPS_STRICT=1
// (the one-step undo). test-full-autonomy-guards.mjs checks the new defaults.
process.env.HARDSTOPS_STRICT = '1';
const other='https://github.com/BigSimmo/ai-rules.git';
const ward='https://github.com/BigSimmo/Ward-Flow.git';
const fixture=(changes={})=>({fetch:[other],push:[other],top:'C:/synthetic/ai-rules',branch:'claude/ward-merged-branch-cleanup-hook',...changes});
// 9 Dec 2026 (Option 2A): `gh api` passes everywhere, so a Ward-only gated call (`gh issue create`) probes Ward identity.
const PROBE='gh issue create';
const decide=(command,metadata)=>assessBoundary({tool_name:'exec_command',tool_input:{cmd:command,workdir:metadata.top},cwd:'C:/synthetic/plain'},'codex',{identity:()=>wardIdentityFromMetadata(metadata),environment:{}});

test('verified ai-rules origin outranks a Ward-named branch for fetch routing',()=>{
 const metadata=fixture();
 assert.equal(wardIdentityFromMetadata(metadata).ward,false);
 assert.equal(decide(PROBE,metadata),null);
});
test('verified non-Ward origin outranks a Ward-named checkout directory',()=>{
 const metadata=fixture({top:'C:/synthetic/ward-identity-repair',branch:'feature/plain'});
 assert.equal(wardIdentityFromMetadata(metadata).ward,false);
 assert.equal(decide(PROBE,metadata),null);
});
test('equivalent non-Ward fetch and push origin forms still establish identity',()=>{
 const metadata=fixture({push:['git@github.com:BigSimmo/ai-rules.git']});
 assert.equal(wardIdentityFromMetadata(metadata).ward,false);
});
test('exact Ward origin stays protected even under ordinary branch and directory names',()=>{
 const metadata=fixture({fetch:[ward],push:[ward],branch:'feature/plain'});
 assert.deepEqual(wardIdentityFromMetadata(metadata),{ward:true,dedicated:true,known:true,historyVerified:false,repository:'BigSimmo/Ward-Flow'});
 assert.ok(decide(PROBE,metadata));
});
for(const [label,changes] of [
 ['missing origins',{fetch:[],push:[]}],
 ['missing push origin',{push:[]}],
 ['conflicting fetch and push origins',{push:[ward]}],
 ['mixed fetch origins',{fetch:[other,ward]}],
 ['mixed push origins',{push:[other,ward]}],
 ['unparseable origin',{fetch:['https://example.invalid/unknown'],push:['https://example.invalid/unknown']}],
])test(label+' retains the conservative Ward-name fallback',()=>{
 const metadata=fixture(changes),identity=wardIdentityFromMetadata(metadata);
 assert.equal(identity.repository,null);
 assert.equal(identity.ward,true);
 assert.ok(decide(PROBE,metadata));
});
test('explicit Ward URL remains protected from a verified non-Ward checkout; gh api passes',()=>{
 assert.ok(decide('gh issue create -R github.com/BigSimmo/Ward-Flow',fixture()));
 assert.equal(decide('gh api repos/BigSimmo/Ward-Flow/issues',fixture()),null); // Option 2A (9 Dec 2026)
 assert.equal(decide('git fetch https://github.com/BigSimmo/Ward-Flow.git',fixture()),null); // read-only (17 Nov 2026)
});
test('the fix supplies no universal main or force-push exception',()=>{
 for(const command of ['git push origin main','git push --force origin feature/test'])assert.ok(decide(command,fixture()));
});
const fork='https://github.com/OtherOwner/Ward-Flow.git';
test('a Ward-named fork remains protected without canonical-origin privileges',()=>{
 const metadata=fixture({fetch:[fork],push:[fork],top:'C:/synthetic/ward-flow',branch:'codex/ward-task'});
 const identity=wardIdentityFromMetadata(metadata);
 assert.equal(identity.ward,true);
 assert.equal(identity.dedicated,false);
 assert.ok(decide(PROBE,metadata));
 assert.ok(decide('gh pr merge 3 --squash',metadata));
 assert.equal(decide('git -C C:/synthetic/ward-flow push origin feature/test',metadata),null);
});
test('a renamed fork with verified Ward ancestry remains protected',()=>{
 const renamed='https://github.com/OtherOwner/RenamedProject.git';
 const metadata=fixture({fetch:[renamed],push:[renamed],top:'C:/synthetic/renamed',branch:'feature/plain',historyVerified:true});
 const identity=wardIdentityFromMetadata(metadata);
 assert.equal(identity.ward,true);
 assert.equal(identity.dedicated,false);
 assert.equal(identity.historyVerified,true);
 assert.ok(decide(PROBE,metadata));
 assert.ok(decide('gh pr merge 3 --squash',metadata));
});
test('a similarly named but unrelated repository needs real Ward ancestry',()=>{
 const unrelated='https://github.com/OtherOwner/ward-notes.git';
 const metadata=fixture({fetch:[unrelated],push:[unrelated],top:'C:/synthetic/ward-notes',branch:'codex/ward-task',historyVerified:false});
 assert.equal(wardIdentityFromMetadata(metadata).ward,false);
 assert.equal(decide(PROBE,metadata),null);
});
