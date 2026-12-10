#!/usr/bin/env node
// Manual, read-only registration inventory. Never runs handlers or reads transcripts.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
const home='C:/Users/joshs';
export function inspectRegistration(file,host,owner,purpose){
  const bytes=fs.readFileSync(file);
  const config=JSON.parse(bytes.toString('utf8').replace(/^\uFEFF/,''));
  const hooks=[];
  const registries=config.hooks?[[null,config.hooks]]:[];
  if(host==='Antigravity') registries.push(...Object.entries(config).filter(([name,events])=>
    !['hooks','plugins','enabledPlugins'].includes(name)&&events&&typeof events==='object'&&!Array.isArray(events)));
  for(const [registrationOwner,events] of registries){
  for(const [event,definition] of Object.entries(events)){
    const groups=Array.isArray(definition)?definition:definition&&typeof definition==='object'?[definition]:[];
    for(const [groupIndex,group] of groups.entries()){
      const entries=Array.isArray(group.hooks)?group.hooks:[group];
      for(const [handlerIndex,entry] of entries.entries()){
        if(!entry||typeof entry!=='object')continue;
        hooks.push({event,registrationOwner,groupIndex,handlerIndex,matcher:group.matcher??null,
          type:entry.type??'host-command',timeout:entry.timeout??entry.timeoutSec??null,
          hasWindowsOverride:typeof entry.commandWindows==='string'||typeof entry.powershell==='string',
          definitionSha256:crypto.createHash('sha256').update(JSON.stringify(entry)).digest('hex')});
      }
    }
  }
  }
  return {host,owner,purpose,source:file,sourceSha256:crypto.createHash('sha256').update(bytes).digest('hex'),
    status:'configured; native trust and dispatch not established',hooks,
    pluginFlags:Object.fromEntries(Object.entries(config.enabledPlugins??config.plugins??{}).map(([name,value])=>[
      name,typeof value==='boolean'?value:typeof value?.enabled==='boolean'?value.enabled:null]))};
}
export function inspectHermesHooks(file,host,owner,purpose){
  const bytes=fs.readFileSync(file);
  const text=bytes.toString('utf8').replace(/^\uFEFF/,'');
  const lines=text.split(/\r?\n/);
  const hooks=[];
  let inHooks=false, currentEvent=null, item=null;
  const flush=()=>{
    if(!item||!currentEvent)return;
    hooks.push({event:currentEvent,registrationOwner:null,groupIndex:0,handlerIndex:hooks.length,
      matcher:item.matcher??null,type:'host-command',timeout:item.timeout??null,
      hasWindowsOverride:false,
      definitionSha256:crypto.createHash('sha256').update(JSON.stringify(item)).digest('hex')});
    item=null;
  };
  for(const line of lines){
    if(!inHooks){
      if(/^hooks:\s*(?:#.*)?$/.test(line))inHooks=true;
      continue;
    }
    if(/^\S/.test(line)&&!/^#/.test(line)){flush();break;}
    const ev=/^  ([A-Za-z0-9_]+):\s*(?:#.*)?$/.exec(line);
    if(ev){flush();currentEvent=ev[1];continue;}
    const start=/^    -\s+([A-Za-z0-9_]+):\s*(.*)$/.exec(line);
    if(start){flush();item={[start[1]]:start[2].trim().replace(/^["']|["']$/g,'')};continue;}
    const prop=/^      ([A-Za-z0-9_]+):\s*(.*)$/.exec(line);
    if(prop&&item){
      const k=prop[1], v=prop[2].trim().replace(/^["']|["']$/g,'');
      item[k]=k==='timeout'&&/^\d+$/.test(v)?Number(v):v;
    }
  }
  flush();
  return {host,owner,purpose,source:file,sourceSha256:crypto.createHash('sha256').update(bytes).digest('hex'),
    status:'configured; native trust and dispatch not established',hooks,pluginFlags:{}};
}
export function inventory(homeDir=home){
  const grokHooksDir=path.join(homeDir,'.grok/hooks');
  const grokHookEntries=[];
  const discoveryWarnings=[];
  try{
    for(const fileName of fs.readdirSync(grokHooksDir).filter((name)=>name.endsWith('.json')).sort()){
      if(fileName==='supermemory.json'){
        grokHookEntries.push(['.grok/hooks/supermemory.json','Grok CLI','Shared AI guard owner','Grok CLI Supermemory lifecycle and PreToolUse safety hooks']);
      }else if(fileName==='guards.json'){
        grokHookEntries.push(['.grok/hooks/guards.json','Grok CLI (guards)','Shared AI guard owner','Grok CLI PreToolUse safety guard']);
      }else{
        grokHookEntries.push([`.grok/hooks/${fileName}`,`Grok CLI (${fileName.replace(/\.json$/,'')})`,'Shared AI guard owner',`Grok CLI hook registration (${fileName})`]);
      }
    }
  }catch(error){
    if(error?.code!=='ENOENT'){
      discoveryWarnings.push({host:'Grok CLI',status:'incomplete',errorType:'DirectoryReadError'});
    }
  }
  const hasSupermemory=grokHookEntries.some(([relative])=>relative==='.grok/hooks/supermemory.json');
  const entries=[
    ['.codex/hooks.json','Codex','Shared AI guard owner','Protected work, Ward boundary, model routing, and session ownership'],
    ['.claude/settings.json','Claude Code','Shared AI guard owner','Guard/model/ownership and notifications'],
    ['.gemini/config/hooks.json','Antigravity','Shared AI guard owner','Named summary-policy startup registration; native dispatch separately evidenced'],
    ['.gemini/settings.json','Gemini CLI','User configuration','CLI hook registrations, separate from Antigravity'],
    ...grokHookEntries,
    ...(hasSupermemory?[]:[['.grok/hooks/supermemory.json','Grok CLI','Shared AI guard owner','Grok CLI Supermemory lifecycle and PreToolUse safety hooks']]),
    ...(fs.existsSync(path.join(homeDir,'.grok/hooks.json'))?[['.grok/hooks.json','Grok CLI (hooks.json)','Shared AI guard owner','Grok CLI root hook registrations']]:[]),
    ...(fs.existsSync(path.join(homeDir,'.copilot/hooks/safety-guard.json'))?[['.copilot/hooks/safety-guard.json','Copilot CLI','Shared AI guard owner','Copilot CLI PreToolUse shared safety guard']]:[]),
  ];
  const hermesEntries=[
    ['AppData/Local/hermes/config.yaml','Hermes Local (default)','Hermes setup owner','Hermes default profile pre_tool_call safety, cloud-limit, and mail guards'],
    ['AppData/Local/hermes/profiles/joshmail/config.yaml','Hermes Local (joshmail)','Hermes setup owner','Hermes joshmail profile pre_tool_call safety, cloud-limit, and mail guards'],
    ...(fs.existsSync(path.join(homeDir,'AppData/Local/hermes/profiles/questions/config.yaml'))?[['AppData/Local/hermes/profiles/questions/config.yaml','Hermes Local (questions)','Hermes setup owner','Hermes questions profile pre_tool_call safety, cloud-limit, and mail guards']]:[]),
  ];
  return {schema:1,checkedUtc:new Date().toISOString(),readOnly:true,handlersExecuted:0,
    privacy:'No command text, tool arguments, transcript, environment or credential values included',
    discoveryWarnings,
    registrations:[
      ...entries.map(([relative,host,owner,purpose])=>{
        const file=path.join(homeDir,relative).replaceAll('\\','/');
        try{return inspectRegistration(file,host,owner,purpose);}
        catch(error){return {host,source:file,status:'unavailable',errorType:error.name};}
      }),
      ...hermesEntries.map(([relative,host,owner,purpose])=>{
        const file=path.join(homeDir,relative).replaceAll('\\','/');
        try{return inspectHermesHooks(file,host,owner,purpose);}
        catch(error){return {host,source:file,status:'unavailable',errorType:error.name};}
      }),
    ],
    otherControls:[
      {host:'Hermes',source:homeDir+'/AppData/Local/hermes/config.yaml',owner:'Hermes setup owner',purpose:'Explicit profile memory, skill, provider and cleanup policies; inspect via sanitized repair receipt'},
      {host:'Windows Turbo',source:homeDir+'/turbo_coding_boost.ps1',owner:'Shared AI machine-maintenance owner',purpose:'Scheduled task \\TurboCodingAutoBoost (Ready/active) runs a read-only health/boost report; no process culling, cache rewriting/deletion or dependency replacement'},
      {host:'Hermes watchdog',source:homeDir+'/AppData/Local/hermes/pc-control/watchdog/watchdog.ps1',owner:'Hermes setup owner',purpose:'Separate service and power supervision; no credential propagation'},
      {host:'Repository Git hooks',owner:'Each repository',purpose:'Staged content and push guards; checkout-specific source and wiring must be checked'},
    ]};
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url)){
  process.stdout.write(JSON.stringify(inventory(),null,2)+'\n');
}
