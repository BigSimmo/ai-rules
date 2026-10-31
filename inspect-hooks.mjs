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
          type:entry.type??'host-command',timeout:entry.timeout??null,
          hasWindowsOverride:typeof entry.commandWindows==='string',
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
export function inventory(){
  const entries=[
    ['.codex/hooks.json','Codex','Shared AI guard owner','Protected work, Ward boundary, model routing, and session ownership'],
    ['.claude/settings.json','Claude Code','Shared AI guard owner','Guard/model/ownership and notifications'],
    ['.gemini/config/hooks.json','Antigravity','Shared AI guard owner','Named summary-policy startup registration; native dispatch separately evidenced'],
    ['.gemini/settings.json','Gemini CLI','User configuration','CLI hook registrations, separate from Antigravity'],
    ['.cursor/hooks.json','Cursor','User-owned platform adapter','Project/session queued local security scan lifecycle'],
    ['.cursor/settings.json','Cursor plugin policy','User configuration','Explicit plugin enablement flags'],
  ];
  return {schema:1,checkedUtc:new Date().toISOString(),readOnly:true,handlersExecuted:0,
    privacy:'No command text, tool arguments, transcript, environment or credential values included',
    registrations:entries.map(([relative,host,owner,purpose])=>{
      const file=path.join(home,relative).replaceAll('\\','/');
      try{return inspectRegistration(file,host,owner,purpose);}
      catch(error){return {host,source:file,status:'unavailable',errorType:error.name};}
    }),
    otherControls:[
      {host:'Hermes',source:home+'/AppData/Local/hermes/config.yaml',owner:'Hermes setup owner',purpose:'Explicit profile memory, skill, provider and cleanup policies; inspect via sanitized repair receipt'},
      {host:'Windows Turbo',source:home+'/turbo_coding_boost.ps1',owner:'Shared AI machine-maintenance owner',purpose:'Manual read-only health report; former automatic task disabled'},
      {host:'Hermes watchdog',source:home+'/AppData/Local/hermes/pc-bridge/watchdog.ps1',owner:'Hermes setup owner',purpose:'Separate service and power supervision; no credential propagation'},
      {host:'Repository Git hooks',owner:'Each repository',purpose:'Staged content and push guards; checkout-specific source and wiring must be checked'},
    ]};
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url)){
  process.stdout.write(JSON.stringify(inventory(),null,2)+'\n');
}
