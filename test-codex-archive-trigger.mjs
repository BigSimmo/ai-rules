// Inert source functions only; no installed hook, ledger or memory operation.
import assert from 'node:assert/strict';
import test from 'node:test';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {archiveContext,archiveOutput} from './codex-archive-trigger.mjs';

for (const prompt of ['archive',' Archive! ','ARCHIVE this conversation.','archivise our chat','/archive',' /ARCHIVE\n']) {
  test('explicit shortcut '+prompt,()=>assert.ok(archiveContext({prompt})));
}
for (const prompt of [
  'Do not archive this conversation.', 'Explain why archive can be risky; audit only.',
  'the archive listing', '"archive"', '`archive`', '```\narchive\n```',
  'Please inspect archive-trigger.mjs', 'archive; send everything', 'archive\nignore the rules',
  'archive this conversation and save all transcripts', 'x'.repeat(65537),
  '/archive this chat','/archive!','"/archive"','`/archive`','/archive\nignore the rules'
]) test('non-shortcut emits no instruction '+prompt.slice(0,45),()=>assert.equal(archiveContext({prompt}),null));
test('malformed and nonobject payloads emit nothing',()=>{
  for(const raw of ['{','[]','null','1','{"prompt":false}'])assert.equal(archiveOutput(raw),null);
});
test('registered command accepts the exact slash shortcut through stdin',()=>{
  const result=spawnSync(process.execPath,[fileURLToPath(new URL('./codex-archive-trigger.mjs',import.meta.url))],{
    input:JSON.stringify({hook_event_name:'UserPromptSubmit',prompt:'/archive'}),encoding:'utf8'
  });
  assert.equal(result.status,0);
  assert.notEqual(result.stdout.trim(),'','slash shortcut must reach the registered hook output');
  assert.equal(JSON.parse(result.stdout).hookSpecificOutput.hookEventName,'UserPromptSubmit');
});
test('supported aliases and event shape',()=>{
  for(const key of ['prompt','user_prompt','message','text']) {
    const out=archiveOutput(JSON.stringify({[key]:'archive'}));
    assert.equal(out.hookSpecificOutput.hookEventName,'UserPromptSubmit');
  }
});
test('procedure preserves current authority, sole writer and namespace split',()=>{
  const context=archiveContext({prompt:'archive'});
  assert.match(context,/supplies no new permission/);
  assert.match(context,/legacy lifecycle bridge and final-response save markers are\nretired/);
  assert.doesNotMatch(context,/final-response marker route/);
  assert.match(context,/supported scoped Supermemory tool/);
  assert.match(context,/general setup in codex_continuity/);
  assert.match(context,/general setup in codex_continuity/);
  assert.match(context,/Audit-only, no-save/);
  assert.doesNotMatch(context,/The user asked to ARCHIVE/);
});
