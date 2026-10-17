// Inert decision fixtures only; no publication, provider or network execution.
import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {assessBoundary,wardIdentity} from './ward-host-hooks.mjs';
const other='C:/synthetic/other', ward='C:/synthetic/ward';
const identity=dir=>({known:[other,ward].includes(dir),ward:dir===ward,dedicated:dir===ward});
const repositoryIdentity=repo=>({known:['BigSimmo/PsychSift','BigSimmo/Ward-Flow'].includes(repo),ward:repo==='BigSimmo/Ward-Flow'});
const decide=(command,tool='PowerShell',cwd=other,environment={})=>assessBoundary(
  {tool_name:tool,cwd,tool_input:{command,cmd:command,shell:tool==='Bash'?'bash':'powershell'}},
  'codex',{identity,repositoryIdentity,environment});
for(const [label,command,denied] of [
  ['known caller still needs explicit Git path','git push origin HEAD',true],
  ['known caller cd is insufficient','cd C:/synthetic/other; git push origin HEAD',true],
  ['assertion cannot replace target','$env:WARD_ALLOW_PUSH=1; git push origin HEAD',true],
  ['each known-caller push is qualified','git -C C:/synthetic/other push; git push',true],
  ['explicit verified non-Ward Git target','git -C C:/synthetic/other push origin HEAD',false],
  ['attached explicit Git target','git -CC:/synthetic/other push origin HEAD',false],
  ['relative target refused even in known caller','git -C other push',true],
  ['missing checkout refused','git -C C:/synthetic/missing push',true],
  ['alternate Git directory refused','git -C C:/synthetic/other --git-dir C:/elsewhere push',true],
  ['configuration override invalidates verification','git -c remote.origin.url=https://example.invalid/repo -C C:/synthetic/other push',true],
  ['inline env invalidates known-caller qualification','$env:GIT_DIR="C:/elsewhere"; git -C C:/synthetic/other push',true],
  ['unqualified GH create refused','gh pr create --title synthetic',true],
  ['verified GH create','gh pr create -R github.com/BigSimmo/PsychSift --title synthetic',false],
  ['verified long GH selector','gh pr edit --repo=github.com/BigSimmo/PsychSift --title synthetic',false],
  ['verified GH global selector','gh --repo github.com/BigSimmo/PsychSift pr ready',false],
  ['unknown GH selector refused','gh pr create -R synthetic/missing',true],
  ['duplicate GH selectors refused','gh pr create -R github.com/BigSimmo/PsychSift --repo github.com/BigSimmo/Ward-Flow',true],
  ['GH URL positional target is not selector','gh pr merge https://github.com/BigSimmo/PsychSift/pull/1',true],
  ['GH conflicting positional URL refused','gh pr merge https://github.com/BigSimmo/Ward-Flow/pull/1 -R github.com/BigSimmo/PsychSift',true],
  ['GH matching positional URL','gh pr merge https://github.com/BigSimmo/PsychSift/pull/1 -R github.com/BigSimmo/PsychSift',false],
  ['GH body URL remains data','gh pr create -R github.com/BigSimmo/PsychSift --body https://example.invalid/document',false],
  ['GH title URL remains data','gh pr edit 1 -R github.com/BigSimmo/PsychSift --title https://example.invalid/document',false],
  ['GH host assignment refused','GH_HOST=enterprise.invalid gh pr create -R github.com/BigSimmo/PsychSift',true],
  ['PowerShell GH host assignment refused','$env:GH_HOST="enterprise.invalid"; gh pr create -R github.com/BigSimmo/PsychSift',true],
  ['global Git config assignment refused','GIT_CONFIG_GLOBAL=C:/synthetic/override git -C C:/synthetic/other push',true],
  ['GH nested target needs qualification','pwsh -Command "gh pr create"',true],
  ['GH substitution needs qualification','Write-Output "$(gh pr create)"',true],
  ['literal target remains data',"Write-Output 'git push; gh pr create'",false],
  ['read-only Git unchanged','git status',false],
  ['read-only GH unchanged','gh pr view 1',false],
  ['GH publication help is read-only','gh pr create --help',false],
  ['GH body is not a repository selector',"gh pr create --body '--repo=github.com/BigSimmo/PsychSift'",true],
  ['GH title is not a repository selector',"gh pr create --title '-Rgithub.com/BigSimmo/PsychSift'",true],
  ['GH body help is not a help flag',"gh pr create --body '--help'",true],
  ['Ward explicit target still needs authority assertion','git -C C:/synthetic/ward push origin HEAD',true],
  ['Ward Git assertion plus explicit target','$env:WARD_ALLOW_PUSH=1; git -C C:/synthetic/ward push origin HEAD',false],
  ['Ward GH target still needs assertion','gh pr create -R github.com/BigSimmo/Ward-Flow',true],
  ['Ward GH assertion plus explicit target','$env:WARD_ALLOW_PUSH=1; gh pr create -R github.com/BigSimmo/Ward-Flow',false],
]) test(label,()=>assert.equal(Boolean(decide(command)),denied));
test('inherited repository selectors invalidate explicit qualification',()=>{
  assert.ok(decide('git -C C:/synthetic/other push','PowerShell',other,{GIT_DIR:'synthetic'}));
  assert.ok(decide('gh pr create -R github.com/BigSimmo/PsychSift','PowerShell',other,{GH_HOST:'example.invalid'}));
  assert.ok(decide('gh pr create -R github.com/BigSimmo/PsychSift','PowerShell',other,{Gh_Host:'example.invalid'}));
  assert.ok(decide('git -C C:/synthetic/other push','PowerShell',other,{GIT_CONFIG_GLOBAL:'synthetic'}));
  assert.ok(decide('git -C C:/synthetic/other push','PowerShell',other,{GIT_CONFIG_SYSTEM:'synthetic'}));
});
test('local Git identity needs unanimous explicit GitHub transport URLs',()=>{
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'publication-origin-'));
  const fixture=(name,fetch,push=fetch)=>{
    const directory=path.join(root,name);
    fs.mkdirSync(path.join(directory,'.git/objects'),{recursive:true});
    fs.mkdirSync(path.join(directory,'.git/refs'),{recursive:true});
    fs.writeFileSync(path.join(directory,'.git/HEAD'),'ref: refs/heads/main\n');
    fs.writeFileSync(path.join(directory,'.git/config'),`[core]\nrepositoryformatversion = 0\nbare = false\n[remote "origin"]\nurl = ${fetch}\npushurl = ${push}\n`);
    return wardIdentity(directory).repository;
  };
  try {
    assert.equal(fixture('relative','BigSimmo/PsychSift'),null);
    assert.equal(fixture('transport','https://github.com/BigSimmo/PsychSift.git','git@github.com:BigSimmo/PsychSift.git'),'BigSimmo/PsychSift');
    assert.equal(fixture('divergent','https://github.com/BigSimmo/PsychSift.git','https://github.com/synthetic/other.git'),null);
  } finally {
    const resolved=fs.realpathSync(root),parent=fs.realpathSync(os.tmpdir());
    assert.equal(path.dirname(resolved),parent);
    assert.ok(path.basename(resolved).startsWith('publication-origin-'));
    fs.rmSync(resolved,{recursive:true});
  }
});
test('explicit policy applies to every supported host shell route',()=>{
  for(const host of ['codex','claude','gemini','cursor']) for(const tool of ['Bash','PowerShell','mcp__Windows-MCP__PowerShell','mcp__desktop-commander__start_process']) {
    assert.ok(assessBoundary({tool_name:tool,cwd:other,tool_input:{command:'git push'}},host,{identity,repositoryIdentity,environment:{}}));
  }
});
