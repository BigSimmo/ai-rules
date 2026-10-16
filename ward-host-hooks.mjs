// Maintained local host adapters. No network, mutation, input-command execution or authority grants.
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
const WARD_URL = /^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)BigSimmo\/Ward-Flow(?:\.git)?\/?$/i;
const WARD_HISTORY_ANCHOR = 'f113ee8fac4bc154fa89908f25e91401d559da7f'; // Reviewed cached public-main baseline; no fetch.
const WARD_BRANCH = /^ward\/|^(codex|claude)\/.*ward|^backup\/.*ward/i;
const WARD_TEXT = /\bward[-/_]|ward-flow|task-ward|ward-lead/i;
const LIVE_TOOL = /railway|supabase|12005555-6729-45da-92ca-8f263eb3efc8/i;
export function parsePayload(raw) {
  try { const value = JSON.parse(raw || '{}'); return value && typeof value === 'object' && !Array.isArray(value) ? value : null; } catch { return null; }
}
function stdin() { try { const raw = readFileSync(0, 'utf8'); return raw.length <= 2_000_000 ? parsePayload(raw) : null; } catch { return null; } }
function git(dir, args) {
  // 2.5 s (was 1.2 s): on a fully loaded PC git took longer, and the context silently vanished.
  try { return execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore','pipe','ignore'], timeout: 2500, maxBuffer: 128_000, env: {...process.env, GIT_OPTIONAL_LOCKS:'0'} }).trim(); } catch { return ''; }
}
export function wardIdentity(dir) {
  if (!dir || typeof dir !== 'string') return {ward:false,dedicated:false};
  const fetch = git(dir,['remote','get-url','--all','origin']).split(/\r?\n/).filter(Boolean);
  const push = git(dir,['remote','get-url','--push','--all','origin']).split(/\r?\n/).filter(Boolean);
  const dedicated = fetch.length>0 && push.length>0 && fetch.every(url=>WARD_URL.test(url)) && push.every(url=>WARD_URL.test(url));
  if (dedicated) {
    let historyVerified=false;
    try { execFileSync('git',['-C',dir,'merge-base','--is-ancestor',WARD_HISTORY_ANCHOR,'HEAD'],{stdio:'ignore',timeout:2500,env:{...process.env,GIT_OPTIONAL_LOCKS:'0'}});historyVerified=true; } catch {}
    return {ward:true,dedicated:true,historyVerified};
  }
  const top = git(dir,['rev-parse','--show-toplevel']);
  return {ward:!!top && (path.basename(top).toLowerCase().startsWith('ward-') || WARD_BRANCH.test(git(dir,['rev-parse','--abbrev-ref','HEAD']))),dedicated:false};
}
// Tokenise shell commands without treating separators inside quoted data as executable commands.
// This bounded conservative adapter is not a shell parser or script/provider authority proof.
export function commandSegments(command) {
  const segments=[]; let tokens=[], token='', quote='', escaped=false;
  const flush=()=>{if(token){tokens.push(token);token='';}};
  for (const c of command) {
    if (escaped) {token+=c;escaped=false;continue;}
    if (c==='`' || (c==='\\' && quote!=="'")) {token+=c;escaped=true;continue;}
    if (quote) {if(c===quote){quote='';}else{token+=c;}continue;}
    if(c==='"'||c==="'"){quote=c;continue;}
    if(/[;&|\n()]/.test(c)){flush();if(tokens.length){segments.push(tokens);tokens=[];}continue;}
    if(/\s/.test(c)){flush();continue;}token+=c;
  }
  flush();if(tokens.length)segments.push(tokens);return segments;
}
// Bash backticks/$() and PowerShell $() execute within double quotes but not single quotes.
// Never execute the extracted text; recursively inspect only bounded command substitutions.
export function commandSubstitutions(command,shell='bash') {
  const found=[];let quote='';
  for(let i=0;i<command.length;i++) {
    const c=command[i];
    if((shell==='powershell'&&c==='`')||(shell!=='powershell'&&c==='\\')){i++;continue;}
    if(quote==="'"){if(c==="'")quote='';continue;}
    if(c==="'"&&!quote){quote="'";continue;}
    if(c==='"'){quote=quote==='"'?'':'"';continue;}
    if(c==='`'&&shell!=='powershell') {
      let j=i+1;for(;j<command.length;j++){if(command[j]==='\\'){j++;continue;}if(command[j]==='`')break;}
      if(j<command.length){found.push(command.slice(i+1,j));i=j;}continue;
    }
    if(c==='$'&&command[i+1]==='(') {
      let j=i+2,level=1,innerQuote='';
      for(;j<command.length;j++){
        const x=command[j];
        if((shell==='powershell'&&x==='`')||(shell!=='powershell'&&x==='\\')){j++;continue;}
        if(innerQuote){if(x===innerQuote)innerQuote='';continue;}
        if(x==='"'||x==="'"){innerQuote=x;continue;}
        if(x==='(')level++;if(x===')'&&--level===0)break;
      }
      if(j<command.length){found.push(command.slice(i+2,j));i=j;}
    }
  }
  return found;
}
export function publicationCommand(command,depth=0,shell='bash') {
  if(typeof command!=='string'||command.length>64_000||depth>2)return false;
  if(commandSubstitutions(command,shell).some(value=>publicationCommand(value,depth+1,shell)))return true;
  for(const tokens of commandSegments(command)) {
    let i=0;while(i<tokens.length&&(/^\w+=/.test(tokens[i])||['then','do','if'].includes(tokens[i])))i++;
    const program=path.basename(tokens[i]||'').toLowerCase().replace(/\.exe$/,'');
    if(program==='git') {
      i++;
      while(tokens[i]?.startsWith('-')) {
        if(['--help','--version','-h','-v'].includes(tokens[i]))break;
        if(['-C','-c','--git-dir','--work-tree','--namespace','--config-env','--exec-path'].includes(tokens[i]))i+=2;
        else i++;
      }
      if(tokens[i]==='push')return true;
    }
    if(program==='gh'&&tokens[i+1]==='pr'&&['create','merge','edit','ready'].includes(tokens[i+2]))return true;
    if(['bash','sh','powershell','pwsh','cmd'].includes(program)) {
      const at=tokens.findIndex((t,j)=>j>i&&['-c','-Command','-command','/c'].includes(t));
      if(at>=0&&publicationCommand(tokens.slice(at+1).join(' '),depth+1,['powershell','pwsh'].includes(program)?'powershell':'bash'))return true;
    }
  }
  return false;
}
function boundaryInput(payload,host) {
  const tool=payload.tool_name; const value=payload.tool_input;
  if(typeof tool!=='string')return null;
  const input=value&&typeof value==='object'&&!Array.isArray(value)?value:{};
  const shell=['Bash','PowerShell'].includes(tool)||(host==='codex'&&['exec_command','functions.exec_command'].includes(tool));
  const command=shell?(input.command??input.cmd):'';
  if(shell&&typeof command!=='string')return null;
  const shellKind=tool==='PowerShell'||/powershell|pwsh/i.test(input.shell||'')||(host==='codex'&&tool!=='Bash'&&!input.shell&&process.platform==='win32')?'powershell':'bash';
  return {tool,command,shell,shellKind,cwd:input.workdir??payload.cwd??process.cwd()};
}
export function assessBoundary(payload,host,{identity=wardIdentity,permitsRailway=()=>false,permitsSupabase=()=>false}={}) {
  if(!payload)return null;const input=boundaryInput(payload,host);if(!input)return null;
  const dirs=[input.cwd];for(const m of input.command.matchAll(/(?:\bgit\s+-C|\bcd)\s+("[^"]+"|'[^']+'|\S+)/g)){if(dirs.length>=4)break;dirs.push(m[1].replace(/^["']|["']$/g,''));}
  const ward=()=>dirs.some(d=>identity(d).ward);
  if(input.tool.startsWith('mcp__')&&LIVE_TOOL.test(input.tool)) {
    if(host==='codex'&&/supabase/i.test(input.tool)&&permitsSupabase(payload))return null;
    if(host==='codex'&&/railway/i.test(input.tool)&&!/supabase/i.test(input.tool)&&permitsRailway(payload))return null;
    if(ward())return 'BLOCKED: This Ward live-service call is outside the separately approved scope. Supabase remains blocked; Codex Railway requires the existing approved chat/repository/exact resource grant. Other hosts retain their conservative provider boundary. Verify the exact Ward resource and applicable authority; no general provider override is granted.';
    return null;
  }
  if(!input.shell||!publicationCommand(input.command,0,input.shellKind))return null;
  if(/^\s*WARD_ALLOW_PUSH=1\s/.test(input.command))return null;
  if(WARD_TEXT.test(input.command)||ward())return 'BLOCKED: Ward publication needs explicit authority for this exact action and a verified BigSimmo/Ward-Flow destination. The former Database fold line is historical. Preserve ownership, destination, armed auto-merge and selected readiness guards. For an explicitly authorised push/PR use the existing WARD_ALLOW_PUSH=1 first-token contract; that prefix creates no authority and bypasses no project guard.';
  return null;
}
function emit(event,{deny,context}={}) {if(!deny&&!context)return;const output={hookEventName:event};if(deny){output.permissionDecision='deny';output.permissionDecisionReason=deny;}if(context)output.additionalContext=context;process.stdout.write(JSON.stringify({hookSpecificOutput:output})+'\n');}
export function runBoundaryFromStdin(host,permitsRailway,permitsSupabase) {emit('PreToolUse',{deny:assessBoundary(stdin(),host,{permitsRailway,permitsSupabase})});}
export function assessModel(payload,host,allowInherited=false) {
  if(!payload||typeof payload.tool_name!=='string'||!payload.tool_input||typeof payload.tool_input!=='object'||Array.isArray(payload.tool_input))return null;
  const input=payload.tool_input;
  if(host==='claude'&&payload.tool_name==='Agent') {
    if(allowInherited||(typeof input.model==='string'&&input.model.trim()))return null;
    return {deny:'Choose a model through this Claude host\'s supported controls, preserving the actual capability and independent-review floors. No most-expensive-parent assumption or universal cheap-model rule applies. Deliberate inheritance uses the existing CLAUDE_ALLOW_INHERITED_MODEL=1 contract only when governing instructions permit it; this hook grants no delegation or paid-service authority.'};
  }
  if(host==='codex'&&['collaboration.spawn_agent','spawn_agent'].includes(payload.tool_name)) {
    const full=input.fork_turns===undefined||input.fork_turns==='all';
    if(full&&(input.model!==undefined||input.reasoning_effort!==undefined))return {deny:'Codex inherited full-history forks do not accept model/effort overrides. Omit those overrides or use a host-supported bounded/no-history fork with permitted routing. Preserve required capability/review floors; this does not grant delegation authority.'};
    return {context:'Use the current Codex allocation policy and supported host model/effort/fork controls. Inherited routing is allowed when suitable. Requested routing is not observed execution; no Claude model names or paid-service authority are imposed.'};
  }
  return null; // Unsupported host/tool payload is not enforcement proof.
}
// One git call for folder, commit and branch (was three): each git start costs ~1 s on a busy PC.
function headInfo(dir) {
  const [top,sha,branch]=git(dir,['rev-parse','--show-toplevel','HEAD','--abbrev-ref','HEAD']).split(/\r?\n/);
  if(top&&/^[0-9a-f]{40}$/.test(sha??''))return {top,sha:sha.slice(0,8),branch:branch||'unknown'};
  const onlyTop=git(dir,['rev-parse','--show-toplevel']); // e.g. a repository with no commits yet
  return {top:onlyTop,sha:'unknown',branch:'unknown'};
}
export function ownershipContext(payload) {
  const cwd=typeof payload?.cwd==='string'?payload.cwd:process.cwd();const {top,branch,sha}=headInfo(cwd);if(!top)return '';
  let banner='';try{banner=readFileSync('C:/Users/joshs/.claude/worktree-ownership.md','utf8').split(/\r?\n/)[0];}catch{}
  return ['WORKTREE COORDINATION (read-only advisory; snapshot, not ownership proof)',`Worktree: ${top}; branch: ${branch} @ ${sha}.`,banner,'Check current project instructions, exact active file claims and relevant peer changes before writing. Mere file existence on another branch is not ownership or a conflict. Coordinate an owner release or scoped takeover for true overlap; preserve unrelated work/processes. Reuse the existing sign-out/receipt routes; create no competing registry.'].filter(Boolean).join('\n');
}
export function wardContext(payload,manual=false) {
  const cwd=typeof payload?.cwd==='string'?payload.cwd:process.cwd();const id=wardIdentity(cwd);
  if(!id.dedicated) {
    if(!manual || process.env.WARD_FOLD_CHECK==='0')return '';
    const common=git(cwd,['rev-parse','--path-format=absolute','--git-common-dir']);const legacy=git('D:/Repos/Database',['rev-parse','--path-format=absolute','--git-common-dir']);
    const legacyRemote=/^https:\/\/github\.com\/BigSimmo\/(?:Database|PsychSift)\.git$|^git@github\.com:BigSimmo\/(?:Database|PsychSift)\.git$/;
    if(!legacy || common!==legacy || !legacyRemote.test(git(cwd,['remote','get-url','origin'])) || !legacyRemote.test(git(cwd,['remote','get-url','--push','origin'])))return '';
    const top=git(cwd,['rev-parse','--show-toplevel']);const branch=git(cwd,['rev-parse','--abbrev-ref','HEAD']);if(!existsSync(path.join(top,'docs/ward-flow')) || (process.env.WARD_FOLD_CHECK!=='1'&&!WARD_BRANCH.test(branch)))return '';
    const line='codex/task-ward-flow-live-state-20260831';const tip=git(cwd,['rev-parse','--verify','--quiet',`refs/heads/${line}`]);
    const comparison=tip?`Historical line: ${line}; behind: ${git(cwd,['rev-list','--count',`HEAD..${line}`])||'unknown'}; ahead: ${git(cwd,['rev-list','--count',`${line}..HEAD`])||'unknown'}`:'Historical comparison line unavailable.';
    return `LEGACY DATABASE WARD COMPARISON (local, read-only)\nWorktree: ${top}; branch: ${branch}\n${comparison}\nNo merge or relocation is required by this report. Follow current owner/project instructions.`;
  }
  const {branch,sha}=headInfo(cwd);
  return `WARD FLOW DEDICATED REPOSITORY (local read-only snapshot)\nBranch: ${branch} @ ${sha}; all fetch/push URLs match BigSimmo/Ward-Flow; cached reviewed-history anchor ${id.historyVerified?'verified':'unverified (do not infer checkout/history readiness)'}.\nComplete the requested audit/preview/local stage with its required evidence. Integration, publication and providers need separate applicable authority/evidence. No retired Database fold or home-folder action is required.\nNative host loading/routing beyond this observed output remains unverified.`;
}
const direct=process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href;
if(direct) {
  const host=process.argv[process.argv.indexOf('--host')+1];const adapter=process.argv[process.argv.indexOf('--adapter')+1];const payload=stdin();
  if(['codex','claude'].includes(host)) {
    if(adapter==='model')emit('PreToolUse',assessModel(payload,host,process.env.CLAUDE_ALLOW_INHERITED_MODEL==='1')||{});
    if(adapter==='ownership')emit('SessionStart',{context:ownershipContext(payload)});
    if(adapter==='ward-context') {const context=wardContext(payload,process.argv.includes('--report'));if(process.argv.includes('--report')){if(context)process.stdout.write(context+'\n');}else emit('SessionStart',{context});}
  }
}
