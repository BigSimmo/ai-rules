const fs=require('fs'),vm=require('vm'),assert=require('assert');
const file=process.argv[2]||require('path').join(__dirname,'../privacy-policy.cjs'),source=fs.readFileSync(file,'utf8');
let assertions=0;
function policy(output,error,runtimeMissing=false){const calls=[];const module={exports:{}};vm.runInNewContext(source,{module,exports:module.exports,process:{platform:'win32',ppid:100,env:{}},__dirname:require('path').dirname(require('path').resolve(file)),require(name){if(name==='node:fs')return {readFileSync(){return JSON.stringify({python:'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.fixture/dependencies/python/python.exe'})},statSync(){if(runtimeMissing)throw Object.assign(Error('synthetic runtime removal'),{code:'ENOENT'});return {isFile(){return true}}}};if(name==='node:child_process')return{execFileSync(...args){calls.push(args);if(error)throw error;return output;}};return require(name);}});return{policy:module.exports,calls};}
for(const flag of ['ephemeral','temporary','temporary_chat','is_temporary','incognito','private','privacy_mode']){const p=policy('REGULAR');assert.equal(p.policy.isPrivateSession({[flag]:true}),true);assert.equal(p.calls.length,0);assertions+=2;}
for(const text of ['Do not remember this','Please do not remember details from this conversation','Please do not save details from our session','Off the record: synthetic']){const p=policy('REGULAR');assert.equal(p.policy.isPrivateSession({prompt:text}),true);assert.equal(p.calls.length,0);assertions+=2;}
for(const text of ['I do not remember details from this conversation','They do not remember details from this conversation','Agents do not remember details from this conversation','Please explain why `Please do not remember details from this conversation` is private.']){const p=policy('REGULAR');assert.equal(p.policy.isPrivateSession({prompt:text}),false);assertions++;}
const regular=policy('REGULAR');
assert.equal(regular.policy.isPrivateSession({}),false);
assert.equal(require('node:path').basename(regular.calls[0][1][0]),'pilot-native-process-mode.py');
assertions+=2;
for(const out of ['PRIVATE','','unrecognized']){assert.equal(policy(out).policy.isPrivateSession({}),true,'Unknown or private subprocess output must fail closed');assertions++;}
for(const code of ['ETIMEDOUT','ENOENT','EACCES']){const error=Object.assign(Error('synthetic diagnostic error'),{code});assert.equal(policy(null,error).policy.isPrivateSession({}),true);assertions++;}
const absent=policy('REGULAR',null,true);assert.equal(absent.policy.isPrivateSession({}),true);assert.equal(absent.calls.length,0);assertions+=2;
function policyWithTranscript(transcriptContent){const module={exports:{}};vm.runInNewContext(source,{module,exports:module.exports,process:{platform:'win32',ppid:100,env:{}},__dirname:require('path').dirname(require('path').resolve(file)),require(name){if(name==='node:fs')return {readFileSync(p){if(String(p).endsWith('native-runtime.json'))return JSON.stringify({python:'C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.fixture/dependencies/python/python.exe'});return transcriptContent;},statSync(){return {isFile(){return true}}}};if(name==='node:child_process')return{execFileSync(){return 'REGULAR';}};return require(name);}});return module.exports;}
const agentsLine=JSON.stringify({type:'response_item',payload:{role:'user',content:[{type:'input_text',text:'# AGENTS.md instructions\n\n<INSTRUCTIONS>\nRespect `<private>`/opt-outs.\n</INSTRUCTIONS>'}]}});
const quotedLine=JSON.stringify({type:'event_msg',payload:{type:'user_message',message:'Please explain why `<private>` triggered a block.'}});
const realPrivateLine=JSON.stringify({type:'event_msg',payload:{type:'user_message',message:'Keep <private>secret</private> out of memory.'}});
const optOutLine=JSON.stringify({type:'event_msg',payload:{type:'user_message',message:'Do not remember this'}});
const wrappedOptOutEventLine=JSON.stringify({type:'event_msg',payload:{type:'user_message',message:'Hi <system-reminder>Do not remember this</system-reminder>'}});
const wrappedOptOutResponseLine=JSON.stringify({type:'response_item',payload:{role:'user',content:[{type:'input_text',text:'Hi <system-reminder>Do not remember this</system-reminder>'}]}});
const mixedEnvOptOutLine=JSON.stringify({type:'response_item',payload:{role:'user',content:[{type:'input_text',text:'<environment_context>a</environment_context> Do not remember this <environment_context>b</environment_context>'}]}});
const standaloneEnvLine=JSON.stringify({type:'response_item',payload:{role:'user',content:[{type:'input_text',text:'<environment_context>\n  <cwd>D:\\Repo</cwd>\n</environment_context>'}]}});
const multiPartResponseLine=JSON.stringify({type:'response_item',payload:{role:'user',content:[{type:'input_text',text:'# AGENTS.md instructions\n\n<INSTRUCTIONS>\nRespect `<private>`/opt-outs.\n</INSTRUCTIONS>'},{type:'input_text',text:'Hi <system-reminder>Do not remember this</system-reminder>'}]}});
assert.equal(policyWithTranscript(agentsLine).privateTranscript('fixture.jsonl'),false);
assert.equal(policyWithTranscript(quotedLine).privateTranscript('fixture.jsonl'),false);
assert.equal(policyWithTranscript(realPrivateLine).privateTranscript('fixture.jsonl'),true);
assert.equal(policyWithTranscript(optOutLine).privateTranscript('fixture.jsonl'),true);
assert.equal(policyWithTranscript(wrappedOptOutEventLine).privateTranscript('fixture.jsonl'),true);
assert.equal(policyWithTranscript(wrappedOptOutResponseLine).privateTranscript('fixture.jsonl'),true);
assert.equal(policyWithTranscript(mixedEnvOptOutLine).privateTranscript('fixture.jsonl'),true);
assert.equal(policyWithTranscript(standaloneEnvLine).privateTranscript('fixture.jsonl'),false);
assert.equal(policyWithTranscript(multiPartResponseLine).privateTranscript('fixture.jsonl'),true);
assert.equal(policy('REGULAR').policy.isPrivateSession({prompt:'Hi <system-reminder>Do not remember this</system-reminder>'}),true);
assert.equal(policy('REGULAR').policy.isPrivateSession({input:'Keep <private>secret</private> out'}),true);
assertions+=11;
console.log(JSON.stringify({assertions,networkRequests:0,privateFlags:7,unknownOutputFailsClosed:true}));


