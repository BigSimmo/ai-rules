// Inert request fixtures only. The only child process runs this snapshot's protect-only wrapper;
// it inspects stdin and emits a decision, never executes a fixture or loads providers/lifecycle.
import assert from 'node:assert/strict';
import test from 'node:test';
import path from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {spawnSync} from 'node:child_process';
const root=process.env.GUARD_FIXTURE_ROOT??path.dirname(fileURLToPath(import.meta.url));
const {protectDecision}=await import(pathToFileURL(path.join(root,'protect-ward-flow.mjs')));
const {assessBoundary}=await import(pathToFileURL(path.join(root,'ward-host-hooks.mjs')));
const payload=(tool,input)=>({tool_name:tool,tool_input:input,cwd:'C:/synthetic/ward-flow'});
const guard=input=>protectDecision(typeof input==='string'?input:JSON.stringify(input));
// 17 Nov 2026: a file inside a Ward checkout is no longer protected, so the fixture names a protected root.
const deletion='Remove-Item -LiteralPath D:/secrets/synthetic-source.ts';
const shell=cmd=>payload('exec_command',{cmd});
const identity=()=>({known:true,ward:true,dedicated:true});
const boundary=cmd=>assessBoundary(shell(cmd),'codex',{identity,environment:{}});
const literal=(body,sink='Microsoft.PowerShell.Management\\Set-Content -LiteralPath C:/synthetic/output.txt',quote="'")=>`@${quote}\n${body}\n${quote}@ | ${sink}`;

test('malformed recognized execution envelope refuses inspection failure',()=>assert.ok(guard('{"tool_name":"exec_command","tool_input":')));
test('camelCase malformed execution envelope is equally refused',()=>assert.ok(guard('{"toolName":"run_terminal_command","toolInput":')));
test('malformed dangerous raw text still receives lexical protection',()=>assert.ok(guard(deletion)));
test('unclassified benign malformed input remains outside execution admission',()=>assert.equal(guard('{'),null));
test('unknown benign tool remains allowed',()=>assert.equal(guard(payload('synthetic_reader',{text:deletion})),null));
test('known execution requires object input',()=>assert.ok(guard(payload('exec_command','Get-Location'))));
test('known execution rejects unsupported array source',()=>assert.ok(guard(shell(['Get-Location']))));
test('known execution rejects a missing command',()=>assert.ok(guard(payload('PowerShell',{}))));
test('known execution rejects conflicting command aliases',()=>assert.ok(guard(payload('exec_command',{cmd:'Get-Location',command:'Get-Date'}))));
test('known execution retains matching command aliases',()=>assert.equal(guard(payload('exec_command',{cmd:'Get-Location',command:'Get-Location'})),null));
for(const field of ['command','script','cmd','code','powershell']) test('compatible executable field '+field+' remains inspected',()=>{
 assert.equal(guard(payload('PowerShell',{[field]:'Get-Location',shell:'powershell'})),null);
 assert.ok(guard(payload('PowerShell',{[field]:deletion,shell:'powershell'})));
 assert.ok(assessBoundary(payload('PowerShell',{[field]:'git push origin main',shell:'powershell'}),'codex',{identity,environment:{}}));
});
test('shell metadata alone cannot replace executable source',()=>assert.ok(guard(payload('exec_command',{shell:'powershell'}))));
test('snake_case tool and input retain existing nullish priority',()=>{
 const input={...payload('exec_command',{cmd:'Get-Location'}),toolName:'PowerShell',toolInput:{command:deletion}};
 assert.equal(guard(input),null);
 assert.equal(assessBoundary(input,'codex',{identity,environment:{}}),null);
});
test('camelCase fallback remains supported when snake_case fields are null',()=>assert.ok(guard({tool_name:null,tool_input:null,toolName:'PowerShell',toolInput:{command:deletion}})));
test('oversized executable source is refused without requiring destructive keywords',()=>assert.ok(guard(shell(' '.repeat(64001)+'Get-Location'))));
test('ordinary supported read remains allowed',()=>assert.equal(guard(shell('Get-Location')),null));
test('large literal patch body does not become oversized executable source',()=>{
 const command="apply_patch <<'PATCH'\n*** Begin Patch\n*** Update File: C:/synthetic/ward-flow/source.ts\n+"+'x'.repeat(64001)+' push\n*** End Patch\nPATCH';
 assert.equal(guard(shell(command)),null);
 assert.equal(boundary(command),null);
});
test('PowerShell here-string retains conservative lexical inspection even at a data sink',()=>assert.ok(guard(shell(literal(deletion)))));
test('data sink does not hide later shell execution',()=>assert.ok(guard(shell(literal('text')+'\n'+deletion))));
test('double-quoted data here-string preserves PowerShell expansion',()=>assert.ok(guard(shell(literal('$('+deletion+')',undefined,'"')))));
test('unqualified sink remains conservative because commands can be shadowed',()=>assert.ok(guard(shell(literal(deletion,'Set-Content -LiteralPath C:/synthetic/output.txt')))));
test('cmdlet-name extension cannot borrow literal sink trust',()=>assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output.exe')))));
test('longer cmdlet name cannot borrow literal sink trust',()=>assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Management\\Set-Content-Other')))));
test('interpreter here-string remains executable source even with inert example strings',()=>{
 const code=`const example = ${JSON.stringify(deletion)};`;
 assert.ok(guard(shell(literal(code,'node --input-type=module -'))));
});
test('later interpreter pipeline cannot use literal data exemption',()=>assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output | node -')))));
test('next-line interpreter pipeline cannot use literal data exemption',()=>assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output')+'\n| node -'))));
test('commented pipeline continuation cannot use literal data exemption',()=>assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output')+'\n# comment\n| node -'))));
test('backtick continuation remains conservative',()=>assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output `')+'\nother'))));
test('assigned here-string remains conservative about later variable execution',()=>assert.ok(guard(shell('$source = '+literal(deletion)))));
test('provider names inside qualified data sink remain data',()=>assert.equal(boundary(literal('railway up; git push origin HEAD')),null));
test('expanded provider command in double-quoted data sink is still inspected',()=>assert.ok(boundary(literal('$(railway up)',undefined,'"'))));
test('large PowerShell here-string retains the executable-source limit',()=>{
 const source=literal(deletion+' push '+'x'.repeat(64001));
 assert.ok(guard(shell(source)));
 assert.ok(boundary(source));
});
test('here-string OutVariable capture cannot hide later expression execution',()=>{
 for(const flag of ['-OutVariable','-ov']) assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output '+flag+' captured')+'\nInvoke-Expression $captured')));
});
test('script-block output pipeline cannot hide here-string expression execution',()=>assert.ok(guard(shell('& {\n'+literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output')+'\n} | Invoke-Expression'))));
test('block-comment pipeline continuation cannot hide here-string execution',()=>assert.ok(guard(shell(literal(deletion,'Microsoft.PowerShell.Utility\\Write-Output')+'\n<# comment\ncontinues #>\n| Invoke-Expression'))));
test('outer JavaScript stays outside publication interpretation',()=>assert.equal(assessBoundary(payload('functions.exec',{code:'await tools.exec_command({cmd:"git push origin HEAD"})'}),'codex',{identity,environment:{}}),null));
test('ordinary script-file indirection remains an explicitly uninspected scope',()=>assert.equal(guard(shell('node C:/synthetic/maintenance.mjs')),null));
test('large metadata cannot skip the shared wrapper deletion decision',()=>{
 const input=JSON.stringify({...shell(deletion),metadata:'x'.repeat(32*1024*1024)});
 const result=spawnSync(process.execPath,[path.join(root,'run-ward-shell-hook.mjs'),'protect-ward-flow','claude'],{input,encoding:'utf8',timeout:10000,maxBuffer:8192,windowsHide:true,shell:false});
 assert.equal(result.status,0,result.error?.name??result.stderr);
 assert.equal(JSON.parse(result.stdout).hookSpecificOutput.permissionDecision,'deny');
});
test('large unrelated file content stays usable through the shared wrapper',()=>{
 const input=JSON.stringify(payload('mcp__synthetic__write_file',{path:'C:/synthetic/output.txt',content:'x'.repeat(32*1024*1024)+deletion}));
 const result=spawnSync(process.execPath,[path.join(root,'run-ward-shell-hook.mjs'),'protect-ward-flow','claude'],{input,encoding:'utf8',timeout:10000,maxBuffer:8192,windowsHide:true,shell:false});
 assert.equal(result.status,0,result.error?.name??result.stderr);
 assert.equal(result.stdout,'');
});
