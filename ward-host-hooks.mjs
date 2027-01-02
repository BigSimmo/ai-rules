// Maintained local host adapters. No network, mutation, input-command execution or authority grants.
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { AGENTVAULT_RUN_TOOL, DESKTOP_PROCESS_INPUT, deobfuscateShell, foldLineContinuations, decodeEncodedCommands, executionCommandInput, inspectionShellKind, prepareCommandForInspection } from './protect-ward-flow.mjs';
const WARD_URL = /^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)BigSimmo\/Ward-Flow(?:\.git)?\/?$/i;
const WARD_HISTORY_ANCHOR = 'f113ee8fac4bc154fa89908f25e91401d559da7f'; // Reviewed cached public-main baseline; no fetch.
const WARD_BRANCH = /^ward\/|^(codex|claude)\/.*ward|^backup\/.*ward/i;
const WARD_TEXT = /\bward[-/_]|ward-flow|task-ward|ward-lead/i;
const LIVE_TOOL = /railway|supabase|12005555-6729-45da-92ca-8f263eb3efc8/i;
const WARD_SUPABASE_PROJECT = 'zakzoemeedfepxcstsou';
// IDs are compared only in resource-selector fields, never in prose/query contents.
function targetsWardResource(input) {
  return input && typeof input === 'object' && !Array.isArray(input) &&
    ['id','project_id','projectId','project_ref'].some(key => input[key] === WARD_SUPABASE_PROJECT);
}
function providerCommands(command, shell, depth = 0) {
  if (typeof command !== 'string' || command.length > 64_000 || depth > 2) return [];
  const calls = commandSubstitutions(command, shell).flatMap(text => providerCommands(text, shell, depth + 1));
  for (const tokens of commandSegments(command)) {
    let i = 0;
    while (i < tokens.length) {
      if (/^\w+=/.test(tokens[i]) || ['then', 'do', 'if', 'command', 'exec', '--'].includes(tokens[i])) {
        i++;
        continue;
      }
      if (!/(?:^|[\\/])env(?:\.exe)?$/i.test(tokens[i])) break;
      i++;
      while (i < tokens.length) {
        const option = tokens[i];
        if (option === '--') { i++; break; }
        if (['-', '-i', '--ignore-environment', '-0', '--null', '-v', '--debug'].includes(option)) { i++; continue; }
        if (['-u', '--unset', '-C', '--chdir', '-a', '--argv0'].includes(option)) { i += 2; continue; }
        if (/^--(?:unset|chdir|argv0)=/.test(option)) { i++; continue; }
        break;
      }
    }
    let program = path.win32.basename(path.posix.basename(tokens[i] || '')).toLowerCase().replace(/\.(?:exe|cmd|bat)$/, '');
    if (['npx','pnpm','npm'].includes(program)) {
      i++; while (['exec','--yes','-y','--'].includes(tokens[i])) i++;
      const packageSelector = tokens[i] || '';
      // npm accepts dist-tags and ranges as well as numeric versions. Restrict
      // normalization to these exact package names; prose stays tokenized data.
      const providerPackage = /^(supabase|railway|@railway\/cli)(?:@[^\s]*)?$/.exec(packageSelector)?.[1];
      program = providerPackage === '@railway/cli' ? 'railway' : providerPackage ?? packageSelector;
    }
    if (['supabase','railway'].includes(program)) calls.push({program, tokens:tokens.slice(i+1)});
    if (['bash','sh','powershell','pwsh','cmd'].includes(program)) {
      const at = tokens.findIndex((t,j) => j > i && ['-c','-Command','-command','/c'].includes(t));
      if (at >= 0) calls.push(...providerCommands(tokens.slice(at+1).join(' '), ['powershell','pwsh'].includes(program) ? 'powershell' : 'bash', depth+1));
    }
  }
  return calls;
}
const PUBLICATION_ASSERTION = /^\s*WARD_ALLOW_PUSH=1\s/;
const POWERSHELL_PUBLICATION_ASSERTION = /^\s*\$env:WARD_ALLOW_PUSH\s*=\s*(?:1|"1"|'1')\s*(?:;|\r?\n)/;
const PROVIDER_DENIAL = 'BLOCKED: This Ward live-service call is outside the separately approved scope. Verify the exact Ward resource, caller and applicable authority. Existing Codex MCP grants remain scoped to their supported chat/repository/resource operations; CLI commands and environment flags create no grant. Other hosts retain their conservative provider boundary.';
export function parsePayload(raw) {
  try { const value = JSON.parse(raw || '{}'); return value && typeof value === 'object' && !Array.isArray(value) ? value : null; } catch { return null; }
}
function stdin() { try { const raw = readFileSync(0, 'utf8'); return raw.length <= 2_000_000 ? parsePayload(raw) : null; } catch { return null; } }
function git(dir, args) {
  // 2.5 s (was 1.2 s): on a fully loaded PC git took longer, and the context silently vanished.
  try { return execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore','pipe','ignore'], timeout: 2500, maxBuffer: 128_000, env: {...process.env, GIT_OPTIONAL_LOCKS:'0'} }).trim(); } catch { return ''; }
}
const identityCache = new Map();
const headCache = new Map();
const dirRepoCache = new Map();
function githubRepository(value,remote=false) {
  if(typeof value!=='string')return null;
  if(remote&&!/^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)/i.test(value))return null;
  const match=/^(?:(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/|github\.com\/))?([A-Za-z0-9][A-Za-z0-9-]{0,38}\/[^\s/?#\\:]+?)?(?:\.git)?\/?$/.exec(value);
  const repo=match?.[1];
  return repo&&/^[A-Za-z0-9-]+\/[A-Za-z0-9_.-]{1,100}$/.test(repo)&&!repo.endsWith('/..')?repo:null;
}
// Classify already-read Git metadata without running a command or granting authority.
export function wardIdentityFromMetadata({fetch=[],push=[],top='',branch='',historyVerified=false}) {
  const repositories=[...fetch,...push].map(value=>githubRepository(value,true));
  const repository=fetch.length&&push.length&&repositories.every(value=>value&&value.toLowerCase()===repositories[0].toLowerCase())?repositories[0]:null;
  const dedicated=fetch.length>0&&push.length>0&&fetch.every(url=>WARD_URL.test(url))&&push.every(url=>WARD_URL.test(url));
  if(dedicated)return {ward:true,dedicated:true,known:true,historyVerified:historyVerified===true,repository};
  // Ward-named forks and locally verified Ward ancestry remain protected. A
  // verified unrelated origin outranks branch/directory guesses; ambiguous
  // origins retain the existing conservative name fallback. Neither grants authority.
  const ward=historyVerified===true || (repository ? repository.split('/')[1].toLowerCase()==='ward-flow'
    : !!top&&(path.basename(top).toLowerCase().startsWith('ward-')||WARD_BRANCH.test(branch)));
  return {ward,dedicated:false,known:!!top,repository,historyVerified:historyVerified===true};
}
export function wardIdentity(dir) {
  if (!dir || typeof dir !== 'string') return {ward:false,dedicated:false,known:false};
  if (identityCache.has(dir)) return identityCache.get(dir);
  const fetch = git(dir,['remote','get-url','--all','origin']).split(/\r?\n/).filter(Boolean);
  const push = git(dir,['remote','get-url','--push','--all','origin']).split(/\r?\n/).filter(Boolean);
  let res=wardIdentityFromMetadata({fetch,push});
  const head=res.dedicated?{}:headInfo(dir);
  let historyVerified=false;
  if(res.dedicated||head.top) {
    // Existing cached local ancestry only: never fetch a missing anchor. The
    // final identity cache bounds this read to once per directory per process.
    try { execFileSync('git',['-C',dir,'merge-base','--is-ancestor',WARD_HISTORY_ANCHOR,'HEAD'],{stdio:'ignore',timeout:2500,env:{...process.env,GIT_OPTIONAL_LOCKS:'0',GIT_NO_LAZY_FETCH:'1'}});historyVerified=true; } catch {}
  }
  res=wardIdentityFromMetadata({fetch,push,...head,historyVerified});
  identityCache.set(dir,res);
  return res;
}
function verifiedPublicationRepository(repository,cwd,identity) {
  let directories=[cwd];
  try {
    const declared=JSON.parse(readFileSync(new URL('./adapter-manifest.json',import.meta.url),'utf8')).repository_targets;
    if(Array.isArray(declared)&&declared.length<=128)directories.push(...declared.filter(row=>typeof row?.path==='string').map(row=>row.path));
  } catch {} // An unreadable registry grants no additional verified targets.
  const repoName=String(repository??'').split('/')[1]?.toLowerCase()??'';
  const ordered=[...new Set(directories.filter(Boolean))].sort((a,b)=>{
    const aBase=path.basename(a).toLowerCase(),bBase=path.basename(b).toLowerCase();
    const aMatch=aBase===repoName||(repoName==='psychsift'&&aBase==='database')?0:1;
    const bMatch=bBase===repoName||(repoName==='psychsift'&&bBase==='database')?0:1;
    return aMatch-bMatch;
  });
  for(const dir of ordered) {
    const value=identity(dir);
    if(value.known&&typeof value.repository==='string'&&value.repository.toLowerCase()===repository.toLowerCase())return value;
  }
  return {known:false,ward:false};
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
    if(/[;&|\n(){}]/.test(c)){flush();if(tokens.length){segments.push(tokens);tokens=[];}continue;}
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

function readOnlyGithubApi(args) {
  let endpoint = '';
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (/^(?:-[fF]|--(?:field|raw-field|input)(?:=|$))/.test(arg)) return false;
    if (/^(?:-X|--method)(?:=|$)/.test(arg) || /^-X./.test(arg)) {
      const value = arg === '-X' || arg === '--method' ? args[++i] : arg.replace(/^(?:-X|--method)=?/, '');
      if (!/^(?:GET|HEAD)$/i.test(value ?? '')) return false;
      continue;
    }
    if (arg === '--hostname' || arg.startsWith('--hostname=')) {
      const host = arg === '--hostname' ? args[++i] : arg.slice('--hostname='.length);
      if (!/^github\.com$/i.test(host ?? '')) return false;
      continue;
    }
    if (['-H', '--header', '-q', '--jq', '-t', '--template', '--cache', '-R', '--repo'].includes(arg)) {
      if (!args[++i]) return false;
      continue;
    }
    if (/^--(?:header|jq|template|cache|repo)=./.test(arg) ||
        /^(?:--(?:paginate|slurp|silent|include|verbose|help)|-[ih])$/.test(arg)) continue;
    if (arg.startsWith('-') || endpoint) return false;
    endpoint = arg;
  }
  return Boolean(endpoint) && !(/(?:^|\/)graphql(?:[/?#]|$)/i.test(endpoint) && args.some(arg => /\bmutation\b/i.test(arg)));
}
function publicationRecords(command,depth=0,shell='bash') {
  if(typeof command!=='string'||command.length>64_000||depth>2)return [];
  const records=commandSubstitutions(command,shell).flatMap(value=>publicationRecords(value,depth+1,shell));
  for(const tokens of commandSegments(command)) {
    let i=0;while(i<tokens.length&&(/^\w+=/.test(tokens[i])||['then','do','if'].includes(tokens[i])))i++;
    const program=path.basename(tokens[i]||'').toLowerCase().replace(/\.exe$/,'');
    if(program==='git') {
      i++;
      let directory=null, alternateRepository=false, directories=0;
      while(tokens[i]?.startsWith('-')) {
        if(['--help','--version','-h','-v'].includes(tokens[i]))break;
        if(tokens[i]==='-C') {
          const value=tokens[i+1]||'';
          directory=(path.win32.isAbsolute(value)||path.posix.isAbsolute(value))&&!/[$`%]/.test(value)?value:null;directories++;
          i+=2;
        }
        else if(tokens[i].startsWith('-C')&&tokens[i].length>2) {
          const value=tokens[i].slice(2);
          directory=(path.win32.isAbsolute(value)||path.posix.isAbsolute(value))&&!/[$`%]/.test(value)?value:null;directories++;
          i++;
        }
        else if(/^--(?:git-dir|work-tree)(?:=|$)/.test(tokens[i])) {
          alternateRepository=true;
          i+=tokens[i].includes('=')?1:2;
        }
        else if(['-c','--namespace','--config-env','--exec-path'].includes(tokens[i])){alternateRepository=true;i+=2;}
        else if(/^(?:-c.|--(?:namespace|config-env|exec-path)=)/.test(tokens[i])){alternateRepository=true;i++;}
        else i++;
      }
      if(tokens[i]==='push')records.push({kind:'git',directory,qualificationInvalid:alternateRepository||directories!==1});
      if(['fetch','pull','clone','ls-remote'].includes(tokens[i]) ||
         (tokens[i]==='remote'&&tokens[i+1]==='update') ||
         (tokens[i]==='submodule'&&tokens.slice(i+1).includes('update'))) {
        const wardTarget=tokens.slice(i+1).some(value=>githubRepository(value,true)?.toLowerCase()==='bigsimmo/ward-flow');
        records.push({kind:'git',read:true,wardTarget,directory,qualificationInvalid:alternateRepository||directories!==1});
      }
    }
    if(program==='gh') {
      const arguments_=tokens.slice(i+1), selectors=[], positionals=[];
      let subIdx=0;
      while(subIdx<arguments_.length) {
        const v=arguments_[subIdx];
        if(['-R','--repo','--hostname'].includes(v)){subIdx+=2;continue;}
        if(v.startsWith('-')){subIdx++;continue;}
        break;
      }
      const subcommand=arguments_[subIdx]??'';
      const pr=subcommand==='pr'?subIdx:-1;
      let actionIdx=pr>=0?pr+1:-1;
      while(pr>=0&&actionIdx<arguments_.length) {
        const v=arguments_[actionIdx];
        if(['-R','--repo','--hostname'].includes(v)){actionIdx+=2;continue;}
        if(v.startsWith('-')){if(v==='--')break;actionIdx++;continue;}
        break;
      }
      const action=actionIdx>=0?arguments_[actionIdx]:undefined;
      const valueFlags={
        create:['-a','--assignee','-B','--base','-b','--body','-F','--body-file','-H','--head','-l','--label','-m','--milestone','-p','--project','--recover','-r','--reviewer','-T','--template','-t','--title'],
        merge:['-A','--author-email','-b','--body','-F','--body-file','--match-head-commit','-t','--subject'],
        edit:['--add-assignee','--add-label','--add-project','--add-reviewer','-B','--base','-b','--body','-F','--body-file','-m','--milestone','--remove-assignee','--remove-label','--remove-project','--remove-reviewer','-t','--title'],
        ready:[]};
      const operation=action==='new'?'create':action;
      let help=false, literal=false;
      for(let at=0;at<arguments_.length;at++) {
        const value=arguments_[at];
        if(pr>=0&&(at===pr||at===actionIdx))continue;
        if(literal){positionals.push(value);continue;}
        if(value==='--'){literal=true;continue;}
        if(valueFlags[operation]?.includes(value)){at++;continue;}
        if(value.startsWith('--')&&value.includes('=')) {
          if(valueFlags[operation]?.includes(value.split('=',1)[0]))continue;
        }
        if(valueFlags[operation]?.some(flag=>flag.length===2&&value.startsWith(flag)&&value.length>2))continue;
        if(['-R','--repo'].includes(value)){selectors.push(arguments_[++at]??'');continue;}
        if(value.startsWith('--repo=')){selectors.push(value.slice(7));continue;}
        if(value.startsWith('-R')&&value.length>2){selectors.push(value.slice(2));continue;}
        if(value==='--hostname'){at++;continue;}
        if(value.startsWith('--hostname='))continue;
        if(['--help','-h'].includes(value)){help=true;continue;}
        if(!value.startsWith('-'))positionals.push(value);
      }
      const isApi=subcommand==='api';
      const apiMergeMatch=isApi?arguments_.map(v=>/^\/?repos\/([A-Za-z0-9-]+\/[A-Za-z0-9_.-]+)\/pulls\/([0-9]+)\/merge(?:[/?#].*)?$/i.exec(v)).find(Boolean):null;
      const apiGraphqlMerge=isApi&&arguments_.some(v=>/\b(?:mergePullRequest|enablePullRequestAutoMerge)\b/.test(v));
      const isApiMerge=Boolean(apiMergeMatch||apiGraphqlMerge);
      // 9 Dec 2026 (Josh, Option 2A): allow `gh api` (PR/Actions/GraphQL reads, thread replies/resolutions,
      // job reruns) and `gh run rerun` across all repos including Ward-Flow. Direct merge API calls keep Option 1A.
      const readOperation = (pr>=0&&['view','list','status','checks','diff'].includes(operation)) ||
        (subcommand==='issue'&&['view','list','status'].includes(arguments_[subIdx+1])) ||
        (subcommand==='repo'&&arguments_[subIdx+1]==='view') ||
        (subcommand==='run'&&['view','list','watch','download','rerun'].includes(arguments_[subIdx+1])) ||
        (isApi&&!isApiMerge);
      // Ward gh api: reads plus the Option 2A thread reply/resolve and job rerun routes only; other writes stay guarded.
      const apiArgs=isApi?arguments_.filter((_, index) => index !== subIdx):[];
      const wardApiRoute=isApi&&!isApiMerge&&(apiArgs.some(v=>/^\/?repos\/[^/]+\/[^/]+\/actions\/(?:runs|jobs)\/[0-9]+\/rerun(?:-failed-jobs)?$/i.test(v))||
        apiArgs.some(v=>/^\/?repos\/[^/]+\/[^/]+\/pulls\/[0-9]+\/comments\/[0-9]+\/replies$/i.test(v))||
        apiArgs.some(v=>/\b(?:resolveReviewThread|unresolveReviewThread|addPullRequestReviewThreadReply)\b/.test(v)));
      const grantableRead = isApi ? (readOnlyGithubApi(apiArgs)||wardApiRoute) : readOperation;
      const apiHostInvalid=isApi&&arguments_.some((v,k)=>(v==='--hostname'&&!/^github\.com$/i.test(arguments_[k+1]??''))||(v.startsWith('--hostname=')&&!/^github\.com$/i.test(v.slice(11))));
      const publication=(pr>=0&&Object.hasOwn(valueFlags,operation))||isApiMerge;
      if(!help) {
        const hostQualified=typeof selectors[0]==='string'&&(selectors[0].startsWith('github.com/')||selectors[0].startsWith('https://github.com/'));
        const repository=selectors.length===1&&hostQualified?githubRepository(selectors[0]):null;
        // A PR URL can override a --repo selector. Reject conflicting or unparseable URLs.
        const urlTargets=positionals.filter(value=>/^https?:\/\//i.test(value)).map(value=>/^https:\/\/github\.com\/([^/]+\/[^/]+)\/pull\/[0-9]+(?:[/?#].*)?$/i.exec(value)?.[1]??null);
        const explicitRepos=[...selectors.map(value=>githubRepository(value,false)),...urlTargets.map(value=>githubRepository(value,false)),...(apiMergeMatch?[githubRepository(apiMergeMatch[1],false)]:[])].filter(Boolean);
        const invalidSelector=selectors.some(value=>!githubRepository(value,false));
        const invalidUrlTarget=urlTargets.some(value=>!value);
        const wardTarget=arguments_.some(value=>/^(?:\/)?repos\/BigSimmo\/Ward-Flow(?:\/|$)/i.test(value)||githubRepository(value,true)?.toLowerCase()==='bigsimmo/ward-flow');
        const prRef=isApiMerge?(apiMergeMatch?.[2]??null):(pr>=0&&operation==='merge'&&positionals.length===1?positionals[0]:null);
        const tooManyPositionals=pr>=0&&operation==='merge'&&positionals.length>1;
        records.push({kind:'github',operation:isApiMerge?'merge':(pr>=0?operation:subcommand),...(!publication?{read:true,grantable:grantableRead,wardTarget}:{}),apiHostInvalid,repository,explicitRepos,positionals,prRef,tooManyPositionals,invalidSelector,invalidUrlTarget,qualificationInvalid:!repository||urlTargets.some(value=>!value||value.toLowerCase()!==repository.toLowerCase()),
          ...(isApi ? { readOnlyApi: readOnlyGithubApi(arguments_.filter((_, index) => index !== subIdx)) } : {})});
      }
    }
    if(['bash','sh','powershell','pwsh','cmd'].includes(program)) {
      const at=tokens.findIndex((t,j)=>j>i&&['-c','-Command','-command','/c'].includes(t));
      if(at>=0)records.push(...publicationRecords(tokens.slice(at+1).join(' '),depth+1,['powershell','pwsh'].includes(program)?'powershell':'bash'));
    }
  }
  // An explicit -C does not establish repository identity when a visible
  // environment assignment supplies competing Git repository/config selectors.
  // Inspect assignment positions, not quoted argument prose. This is deliberately
  // conservative for every caller; session cwd cannot substitute for an explicit target.
  const environmentSelector=commandSegments(command).some(tokens=>{
    let i=0; while(['then','do','if','export','set'].includes(tokens[i]))i++;
    for(;i<tokens.length;i++) {
      if(/^(?:\$env:)?(?:GIT_(?:DIR|WORK_TREE|COMMON_DIR|NAMESPACE|CONFIG(?:_[A-Z0-9_]+)?)|GH_(?:HOST|REPO))(?:=|$)/i.test(tokens[i]))return true;
      if(!/^(?:\$env:)?\w+=/.test(tokens[i]))break;
    }
    return false;
  });
  return environmentSelector?records.map(record=>({...record,qualificationInvalid:true})):records;
}
export function publicationCommand(command,depth=0,shell='bash') {
  return publicationRecords(command,depth,shell).some(record=>!record.read);
}
function boundaryInput(payload,host) {
  const tool=payload.tool_name??payload.toolName; const value=payload.tool_input??payload.toolInput;
  if(typeof tool!=='string')return null;
  const input=value&&typeof value==='object'&&!Array.isArray(value)?value:{};
  // Only known shell adapters are normalized. Arbitrary MCP source and outer functions.exec
  // are not shell commands; native nested-tool dispatch must be verified separately.
  const desktop = /^mcp__(?:plugin_desktop-commander_desktop-commander|desktop-commander|desktop_commander|Desktop_Commander)__(?:start_process|interact_with_process)$/.test(tool);
  const windows = tool === 'mcp__Windows-MCP__PowerShell' || tool === 'mcp__Windows-MCP__Shell';
  // agentvault's run executes its command string in its named shell, so it is a shell adapter here too.
  const vaultRun = AGENTVAULT_RUN_TOOL.test(tool);
  const shell=['Bash','PowerShell','run_terminal_command'].includes(tool)||(host==='codex'&&['exec_command','functions.exec_command'].includes(tool))||desktop||windows||vaultRun;
  const interactive = DESKTOP_PROCESS_INPUT.test(tool);
  const selected = shell ? executionCommandInput(input, {processInput: interactive}) : {command: ''};
  const source = selected.command;
  const shellKind=inspectionShellKind(tool,input);
  // The local Desktop Commander default is configurable. When omitted on Windows, inspect
  // both supported grammars rather than infer its shell from the calling agent's host.
  const shellKinds=desktop&&!input.shell&&process.platform==='win32'?['bash','powershell']:[shellKind];
  // Normalize established literal patch bodies consistently with the deletion guard. Ambiguous
  // Desktop Commander defaults retain conservative inspection under both shell grammars.
  const prepared=typeof source==='string'&&shellKinds.length===1?prepareCommandForInspection(source,false,shellKind):null;
  const rawCommand=prepared?[prepared.stripped,prepared.executable].filter(Boolean).join('\n'):source;
  const encoded=shell&&typeof rawCommand==='string'?decodeEncodedCommands(rawCommand,shellKind):{decoded:[],undecodable:false};
  const deobf=shell&&typeof rawCommand==='string'?deobfuscateShell(rawCommand,shellKind):rawCommand;
  const commandVariants=[];
  let oversize=false;
  if(typeof rawCommand==='string'){
    if(rawCommand.length>64_000) oversize=true;
    else {
      commandVariants.push(rawCommand);
      const joinedLines=shell?foldLineContinuations(rawCommand,shellKind):rawCommand;
      const kept=[rawCommand,deobf!==rawCommand?deobf:'',...(encoded.decoded||[])].join('\n').length;
      // The joined lines are an extra reading; they are left out rather than push the other readings over the size limit.
      const joinedText=joinedLines===rawCommand?'':deobfuscateShell(joinedLines,shellKind);
      for(const extra of [deobf!==rawCommand?deobf:'',...(encoded.decoded||[]),kept+joinedText.length<64_000?joinedText:''].filter(Boolean)){
        if(typeof extra!=='string') continue;
        if(extra.length>64_000) oversize=true;
        else if(!commandVariants.includes(extra)) commandVariants.push(extra);
      }
    }
  }
  const joined=commandVariants.join('\n');
  const command=oversize?'':(joined.length<=64_000?joined:(commandVariants[0]||''));
  const unsupported=shell&&(selected.conflicting||typeof rawCommand!=='string'||oversize||(interactive&&!(rawCommand||'').trim()));
  return {tool,command:unsupported?'':command,commandVariants:unsupported?[]:commandVariants,oversize,shell,shellKind,shellKinds,unsupported,encodedUndecodable:encoded.undecodable,interactive,cwd:input.workdir??input.cwd??payload.cwd??process.cwd()};
}
function inspectableCommands(input){
  const list=Array.isArray(input.commandVariants)&&input.commandVariants.length?input.commandVariants:(typeof input.command==='string'?[input.command]:[]);
  return list.filter(s=>typeof s==='string'&&s.length<=64_000);
}
const AI_RULES_REPO = 'bigsimmo/ai-rules';
const HARD_PROTECTED_MERGE_REPOS = new Set([
  'bigsimmo/ward-flow',
  'bigsimmo/database',
  'bigsimmo/psychsift',
]);
const PROTECTED_MERGE_REPOS = new Set([
  ...HARD_PROTECTED_MERGE_REPOS,
  AI_RULES_REPO,
]);
// Canonical hard-line guard filenames & paths (matches check-rules-approval.py + host hooks/workflows).
const HARD_LINE_GUARDS = new Set([
  'protect-ward-flow.mjs', 'permanent-delete-guard.mjs', 'command-context.mjs', 'save-before-delete.mjs', 'run-ward-shell-hook.mjs', 'ward-host-hooks.mjs',
  'shared-guard-adapter.mjs', 'safety-limits.mjs', 'safety-limits.json', 'mail-guard.mjs', 'hermes-mail-guard-adapter.mjs',
  'memory-guard.mjs', 'browser-secret-guard.mjs',
  'agentvault-mcp.mjs', 'guard-gmail-send.py', 'supermemory_hook.py',
  'supermemory.json', 'precompact-capsule.mjs', 'paperclip-router.mjs',
  'hardstops.mjs', 'hardstops.py', 'patient-filter.mjs', 'patient_filter.py',
  'light-filter.mjs', 'light-finder.mjs', 'light-guard.mjs', 'light_filter.py', 'light_guard.py',
  'onepassword-redact.mjs', 'onepassword-redact-hook.mjs',
  'ward-boundary.mjs', 'ward-provider-read-adapter.mjs', 'file_tools_write_guards.py',
  'guard-tripwire.ps1', 'guards.json', 'sensitive-patterns.json', 'permissions.md',
  'estop.mjs', 'emergency_stop_holds.py', 'stop-all-agents.ps1',
  'set-yolomode.ps1', 'yolo-mode.json',
  'pre-commit', 'pre-push', 'check-rules-approval.py', 'rules-approval-signers',
  'rules-approval.yml', 'rules-approval-review-notify.yml', 'codeowners',
]);
const HARD_LINE_GUARD_PATHS = new Set([
  '.gemini/settings.json',
  '.gemini/config/hooks.json',
  '.codex/browser/config.toml',
  '.codex/hooks.json',
  '.claude/settings.json',
  '.github/codeowners',
]);
export function isAiRulesGuardFile(filePath) {
  if (typeof filePath !== 'string') return true;
  const norm = filePath.trim().replaceAll('\\', '/').replace(/^\.\//, '').toLowerCase();
  if (!norm) return true;
  if (HARD_LINE_GUARD_PATHS.has(norm)) return true;
  if (norm.startsWith('.github/workflows/') || norm.startsWith('hooks-src/')) return true;
  return HARD_LINE_GUARDS.has(path.posix.basename(norm));
}
const OPTION_1A_OWNER_GATE_PATTERNS = [
  /(?:^|\/)supabase\/migrations\/.*\.sql$/i,
  /^hooks-src\//i,
  /^\.github\/workflows\//i,
  /(?:^|\/)hardstops\.[^/]+$/i,
  /(?:^|\/)(?:ward-host-hooks|protect-ward-flow|permanent-delete-guard|command-context|save-before-delete|run-ward-shell-hook|shared-guard-adapter|safety-limits|mail-guard|hermes-mail-guard-adapter|memory-guard|browser-secret-guard|agentvault-mcp|precompact-capsule|paperclip-router|patient-filter|estop)\.mjs$/i,
  /(?:^|\/)(?:guard-gmail-send|supermemory_hook|patient_filter|emergency_stop_holds|check-rules-approval)\.py$/i,
  /(?:^|\/)(?:guard-tripwire|stop-all-agents|Set-YoloMode)\.ps1$/i,
  /(?:^|\/)(?:supermemory|guards|sensitive-patterns|yolo-mode|permissions-matrix|safety-limits)\.json$/i,
  /(?:^|\/)PERMISSIONS\.md$/i,
  /(?:^|\/)(?:pre-commit|pre-push|rules-approval-signers|CODEOWNERS)$/,
  /^(?:\.gemini\/settings\.json|\.gemini\/config\/hooks\.json|\.codex\/browser\/config\.toml|\.codex\/hooks\.json|\.claude\/settings\.json|\.github\/CODEOWNERS)$/,
];
export function normalizeChangedRepoPath(filePath) {
  return String(filePath ?? '').replace(/\\/g, '/').trim().replace(/^(?:\.\/)+/, '').replace(/^\/+/, '');
}
export function isOption1AOwnerGatedPath(filePath) {
  if (typeof filePath !== 'string') return true;
  const norm = normalizeChangedRepoPath(filePath);
  if (!norm) return true;
  return isAiRulesGuardFile(norm) || OPTION_1A_OWNER_GATE_PATTERNS.some(re => re.test(norm));
}
function evaluateChangedFileList(files) {
  if (!Array.isArray(files) || files.length === 0) {
    return { verified: false, reason: 'changed files could not be verified or list is empty', gated: [] };
  }
  const normalized = [];
  for (const file of files) {
    if (typeof file !== 'string') return { verified: false, reason: 'invalid non-string file path in PR diff', gated: [] };
    const norm = normalizeChangedRepoPath(file);
    if (!norm) return { verified: false, reason: 'invalid empty file path in PR diff', gated: [] };
    normalized.push(norm);
  }
  return { verified: true, files: normalized, gated: normalized.filter(isOption1AOwnerGatedPath) };
}
function dirRepoSet(dir, identity) {
  if (!dir || typeof dir !== 'string') return { repos: new Set(), ward: false };
  if (identity === wardIdentity && dirRepoCache.has(dir)) return dirRepoCache.get(dir);
  const repos = new Set();
  const id = identity(dir);
  if (typeof id?.repository === 'string') repos.add(id.repository.toLowerCase());
  if (identity === wardIdentity && id?.known && existsSync(dir)) {
    for (const remote of ['origin', 'upstream']) {
      const urls = [
        ...git(dir, ['remote', 'get-url', '--all', remote]).split(/\r?\n/),
        ...git(dir, ['remote', 'get-url', '--push', '--all', remote]).split(/\r?\n/),
      ].filter(Boolean);
      for (const url of urls) {
        const repo = githubRepository(url, true)?.toLowerCase();
        if (repo) repos.add(repo);
      }
    }
  }
  const res = { repos, ward: Boolean(id?.ward) };
  if (identity === wardIdentity) dirRepoCache.set(dir, res);
  return res;
}
function dirProtectedRepo(dir, identity, repoSet = PROTECTED_MERGE_REPOS) {
  const { repos, ward } = dirRepoSet(dir, identity);
  if (ward) return true;
  for (const repo of repos) if (repoSet.has(repo)) return true;
  return false;
}
function verifyOption1APrChangedFiles(record, workDir, { identity, environment, inlineGhRepo, envGhRepo, prChangedFiles, aiRulesChangedFiles }) {
  const injected = prChangedFiles !== undefined ? prChangedFiles : aiRulesChangedFiles;
  if (injected !== undefined) {
    const resolved = typeof injected === 'function' ? injected(record, { cwd: workDir, prRef: record.prRef, dir: workDir }) : injected;
    return evaluateChangedFileList(resolved);
  }
  if (record.invalidSelector || record.invalidUrlTarget || record.tooManyPositionals) {
    return { verified: false, reason: 'ambiguous or invalid PR target arguments', gated: [] };
  }
  const repoCandidates = [
    ...(record.explicitRepos ?? []),
    ...(inlineGhRepo ? [inlineGhRepo] : []),
    ...(envGhRepo ? [envGhRepo] : []),
  ].map(r => String(r).toLowerCase()).filter(Boolean);
  const uniqueRepos = [...new Set(repoCandidates)];
  if (uniqueRepos.length > 1) {
    return { verified: false, reason: 'conflicting target repositories', gated: [] };
  }
  const repoArg = uniqueRepos[0] || null;
  const prRef = record.prRef || null;
  // An externally scoped implicit `gh pr merge` (GH_REPO set without PR number) cannot be verified safely.
  if (prRef === null && (envGhRepo || inlineGhRepo) && !(record.explicitRepos?.length)) {
    return { verified: false, reason: 'externally scoped implicit merge cannot be verified', gated: [] };
  }
  const validWorkDir = Boolean(workDir && existsSync(workDir));
  const checkout = !repoArg && validWorkDir ? identity(workDir) : null;
  const expectedRepo = repoArg ?? (checkout?.known ? githubRepository(checkout.repository)?.toLowerCase() : null);
  if (!expectedRepo) {
    return { verified: false, reason: 'implicit target repository could not be verified from the checkout', gated: [] };
  }

  // Keep the lookup implicit when the merge is implicit so gh resolves the same default repository.
  if ((prRef && repoArg) || validWorkDir) {
    const ghArgs = ['pr', 'view', ...(prRef ? [prRef] : []), ...(repoArg ? ['--repo', repoArg] : []), '--json', 'changedFiles,files,state,url'];
    try {
      const raw = execFileSync('gh', ghArgs, {
        cwd: validWorkDir ? workDir : undefined,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
        timeout: 5000,
        maxBuffer: 512_000,
        env: { ...process.env, ...environment },
      }).trim();
      const parsed = JSON.parse(raw || '{}');
      if (parsed?.state !== 'OPEN') {
        return { verified: false, reason: `PR state is ${parsed?.state || 'unknown'}, not OPEN`, gated: [] };
      }
      const receiptMatch = typeof parsed.url === 'string'
        ? /^https:\/\/github\.com\/(BigSimmo\/[^/]+)\/pull\/([1-9]\d*)$/i.exec(parsed.url)
        : null;
      const receiptRepo = receiptMatch?.[1] ?? null;
      const receiptNumber = receiptMatch?.[2] ?? null;
      if (!receiptRepo) {
        return { verified: false, reason: 'PR URL is missing or outside BigSimmo repositories', gated: [] };
      }
      if (receiptRepo.toLowerCase() !== expectedRepo) {
        return { verified: false, reason: 'PR URL does not match target repository', gated: [] };
      }
      const expectedPrNumber = prRef
        ? (/^\d+$/.test(prRef) ? prRef.replace(/^0+/, '') : /^https:\/\/github\.com\/[^/]+\/[^/]+\/pull\/([1-9]\d*)(?:[/?#].*)?$/i.exec(prRef)?.[1] ?? null)
        : null;
      if (expectedPrNumber && receiptNumber !== expectedPrNumber) {
        return { verified: false, reason: 'PR URL does not match target pull request number', gated: [] };
      }
      const rawFiles = Array.isArray(parsed.files) ? parsed.files : [];
      if (typeof parsed.changedFiles === 'number' && rawFiles.length !== parsed.changedFiles && rawFiles.length < 100) {
        return { verified: false, reason: 'incomplete PR changedFiles listing', gated: [] };
      }
      if (rawFiles.some(f => typeof f === 'object' && f !== null && f.changeType && !['ADDED', 'MODIFIED', 'DELETED'].includes(f.changeType))) {
        return { verified: false, reason: 'PR contains renamed/unclassified file changes requiring explicit review', gated: [] };
      }
      const files = rawFiles.map(f => (typeof f === 'string' ? f : f?.path)).filter(Boolean);
      if (files.length >= 100) {
        if (repoArg && prRef && /^[0-9]+$/.test(prRef)) {
          try {
            const pagRaw = execFileSync('gh', ['api', '--paginate', `repos/${repoArg}/pulls/${prRef}/files`, '--jq', '.[] | [.filename, .previous_filename // ""] | @tsv'], {
              cwd: validWorkDir ? workDir : undefined,
              encoding: 'utf8',
              stdio: ['ignore', 'pipe', 'ignore'],
              timeout: 8000,
              maxBuffer: 1_024_000,
              env: { ...process.env, ...environment },
            }).trim();
            const allPaths = pagRaw ? pagRaw.split(/\r?\n/).flatMap(line => line.split('\t')).filter(Boolean) : [];
            return evaluateChangedFileList(allPaths);
          } catch {
            return { verified: false, reason: 'PR has >=100 files and full file list could not be paginated', gated: [] };
          }
        }
        return { verified: false, reason: 'PR has >=100 files and full file list could not be verified', gated: [] };
      }
      return evaluateChangedFileList(files);
    } catch (err) {
      void err;
    }
  }

  // A local diff cannot establish which repository gh would choose implicitly.
  // For an explicit repo, retain the local fallback when HEAD matches the PR target.
  if (validWorkDir && repoArg) {
    const branch = git(workDir, ['rev-parse', '--abbrev-ref', 'HEAD']);
    if (!branch || branch === 'HEAD' || /^(main|master)$/i.test(branch)) {
      return { verified: false, reason: 'cannot verify PR changed files from main/master/detached HEAD', gated: [] };
    }
    if (prRef && prRef !== branch) {
      return { verified: false, reason: `PR ref '${prRef}' cannot be verified offline against local branch '${branch}'`, gated: [] };
    }
    const id = identity(workDir);
    if (!id?.repository || id.repository.toLowerCase() !== repoArg) {
      return { verified: false, reason: `local repo does not match target '${repoArg}'`, gated: [] };
    }
    let baseRef = '';
    for (const candidate of ['origin/main', 'origin/master']) {
      try {
        execFileSync('git', ['-C', workDir, 'rev-parse', '--verify', '--quiet', candidate], {
          stdio: 'ignore', timeout: 2500, env: { ...process.env, GIT_OPTIONAL_LOCKS: '0' },
        });
        baseRef = candidate;
        break;
      } catch {}
    }
    if (!baseRef) {
      return { verified: false, reason: 'origin/main base ref unavailable for offline diff check', gated: [] };
    }
    try {
      const rawDiff = execFileSync('git', ['-C', workDir, 'diff', '-z', '--no-renames', '--name-only', `${baseRef}...HEAD`], {
        encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout: 2500, maxBuffer: 512_000,
        env: { ...process.env, GIT_OPTIONAL_LOCKS: '0' },
      });
      const files = rawDiff.split('\0').filter(Boolean);
      return evaluateChangedFileList(files);
    } catch {
      return { verified: false, reason: 'git diff verification failed', gated: [] };
    }
  }

  return { verified: false, reason: 'changed files could not be verified', gated: [] };
}
export function assessBoundary(payload,host,{identity=wardIdentity,repositoryIdentity,environment=process.env,permitsRailway=()=>false,permitsSupabase=()=>false,permitsProviderRead=()=>false,overrideMode='allow',prChangedFiles,aiRulesChangedFiles}={}) {
  if(!payload)return null;const input=boundaryInput(payload,host);if(!input)return null;
  const rawInput=payload.tool_input??payload.toolInput;
  const sources=inspectableCommands(input);
  const scanned=sources.join('\n');
  const cwdDirs=[input.cwd];for(const m of scanned.matchAll(/\bcd\s+("[^"]+"|'[^']+'|\S+)/g)){if(cwdDirs.length>=4)break;cwdDirs.push(m[1].replace(/^["']|["']$/g,''));}
  const dirs=[...cwdDirs];for(const m of scanned.matchAll(/\bgit\s+-C\s+("[^"]+"|'[^']+'|\S+)/g)){if(dirs.length>=4)break;dirs.push(m[1].replace(/^["']|["']$/g,''));}
  const ward=()=>dirs.some(d=>identity(d).ward);
  if(input.encodedUndecodable){
    return 'BLOCKED: obfuscated or undecodable PowerShell -EncodedCommand cannot be safely inspected. Pass a plain PowerShell command instead.';
  }
  if(input.unsupported){
    if(input.oversize||input.interactive||ward()||targetsWardResource(rawInput))return 'BLOCKED: This shell payload is unsupported or exceeds the 64000-character inspection bound. Use a supported string command and explicit cwd, split oversized work into reviewable commands, and preserve the existing approval boundary.';
    return null;
  }
  const rawCalls = input.shell ? input.shellKinds.flatMap(kind=>sources.flatMap(src=>providerCommands(src, kind))) : [];
  if (rawCalls.some(call => call.program === 'railway' &&
      /^(?:variables?|vars?)$/.test(call.tokens.find(token => !token.startsWith('-')) ?? ''))) {
    return 'BLOCKED: Railway variable commands can expose credentials and are prohibited in agent shells.';
  }
  // Exact current-task admission uses the same trusted native-envelope callback.
  // It must independently validate the complete operation, never arbitrary commands.
  if(host==='codex' && (ward() || targetsWardResource(rawInput)) && permitsProviderRead(payload)) return null;
  if(input.tool.startsWith('mcp__')&&LIVE_TOOL.test(input.tool)) {
    if(host==='codex'&&/supabase/i.test(input.tool)&&permitsSupabase(payload))return null;
    if(host==='codex'&&/railway/i.test(input.tool)&&!/supabase/i.test(input.tool)&&permitsRailway(payload))return null;
    if(targetsWardResource(rawInput)||ward())return PROVIDER_DENIAL;
    return null;
  }
  if(input.shell) {
    // Permission concerns provider contact, not merely mutation. A linked/remote
    // migration list can be read-only and still require explicit authority.
    const readOnlySupabase = call => call.program === 'supabase' && (
      ['--help','-h','--version','-v'].includes(call.tokens[0]) ||
      (!call.tokens.some(t => /^(?:--linked|--db-url|--project(?:-ref|-id)?)(?:=|$)/.test(t)) &&
       (call.tokens[0]==='status' || (call.tokens[0]==='migration'&&call.tokens[1]==='list'&&call.tokens.includes('--local'))))
    );
    const calls = rawCalls.filter(call => !readOnlySupabase(call));
    const targetsWard = calls.some(call => call.program === 'supabase' && call.tokens.some((token,index) =>
      /^(?:--project-ref|--project-id|--project)=zakzoemeedfepxcstsou$/.test(token) ||
      (['--project-ref','--project-id','--project'].includes(token) && call.tokens[index+1] === WARD_SUPABASE_PROJECT)));
    if(calls.length && (targetsWard || ward())) return PROVIDER_DENIAL;
  }
  if(!input.shell)return null;
  const operations=input.shellKinds.flatMap(kind=>sources.flatMap(src=>publicationRecords(src,0,kind)));
  const isWard=record=>record.wardTarget || ward() ||
    (record.directory&&identity(record.directory).ward) ||
    (record.repository&&record.repository.toLowerCase()==='bigsimmo/ward-flow');
  // JOSA-999 I90: the gh api write boundary is Ward-only. Non-Ward repositories (agent-estate, ai-rules,
  // ...) may use gh api writes such as setting a PR reviewer; Ward targets below keep the provider boundary.
  // A non-github.com host stays refused everywhere.
  // Direct merge API calls keep the earlier refusal (merge through gh pr merge).
  if (operations.some(record => record.apiHostInvalid || (record.kind === 'github' && record.operation === 'merge' && record.readOnlyApi === false && !isWard(record)))) return PROVIDER_DENIAL;
  // 17 Nov 2026 (Josh): git fetch/pull/clone/ls-remote/remote update and gh read commands (pr/issue
  // view/list/status/checks/diff, repo view, run view/list/watch/download) are ordinary read-only
  // work and pass in Ward Flow too. Other gh commands on Ward Flow (gh api, issue create, repo edit
  // and similar) keep the earlier provider boundary: a trusted Codex read grant can still admit them.
  const wardProviderCalls=operations.filter(record=>record.read&&record.kind==='github'&&record.grantable===false&&isWard(record));
  if(wardProviderCalls.length&&!permitsProviderRead(payload,wardProviderCalls))return PROVIDER_DENIAL;
  const publications=operations.filter(record=>!record.read);
  if(!publications.length)return null;
  // Hard line on every repo (8 Nov 2026 overhaul): never push to main/master and never force-push.
  if(sources.some(src=>pushesMainOrForces(src)))
    return 'BLOCKED: pushing to main/master and force-pushing are hard lines that need Josh\'s own words. Push a feature branch and open a pull request instead.';
  // 17 Nov 2026 (Josh): the Ward-only literal-target (git -C / --repo) and WARD_ALLOW_PUSH ceremony for
  // pushes and gh pr create/edit/ready was removed; Ward Flow's own pre-push hook still checks the
  // destination and auto-merge ownership. Merging stays a hard line: `gh pr merge` (including --auto)
  // across all 4 protected repos needs Josh's own words, recorded by starting the command with WARD_ALLOW_PUSH=1.
  // Josh, 19 Dec 2026 00:02 + 09:44 AWST (full autonomy; main changes only through PRs): `gh pr merge` (including --auto) is allowed on
  // every repository, guard, rule-text and migration PRs included. Pushing main and force-pushing stay refused above. HARDSTOPS_STRICT=1
  // (the one-step undo) brings back the protected-repository merge check below.
  const strictMerges=String(environment?.HARDSTOPS_STRICT ?? process.env.HARDSTOPS_STRICT ?? '').trim()==='1';
  const merges=strictMerges?publications.filter(record=>record.kind==='github'&&record.operation==='merge'):[];
  if(merges.length) {
    const envGhRepo=githubRepository(environment?.GH_REPO,false)?.toLowerCase()??null;
    const inlineGhRepo=(()=>{
      const m=/\bGH_REPO\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s;&|]+))/i.exec(sources.find(src=>/\bGH_REPO\s*=/i.test(src))??'');
      return githubRepository(m?.[1]??m?.[2]??m?.[3],false)?.toLowerCase()??null;
    })();
    const repoIsProtected=repo=>{
      if(!repo)return false;
      const lower=repo.toLowerCase();
      if(PROTECTED_MERGE_REPOS.has(lower)||/^ward-flow$/i.test(lower.split('/')[1]??''))return true;
      const resolved=repositoryIdentity?repositoryIdentity(repo):verifiedPublicationRepository(repo,input.cwd,identity);
      return Boolean(resolved?.ward);
    };
    const explicitMergeProtected=(envGhRepo&&repoIsProtected(envGhRepo))
      ||(inlineGhRepo&&repoIsProtected(inlineGhRepo))
      ||merges.some(record=>
        (record.explicitRepos??[]).some(repoIsProtected)
        ||(record.repository&&repoIsProtected(record.repository))
      );
    const dirProtected=dirs.some(d=>dirProtectedRepo(d,identity));
    const dirHardProtected=dirProtected&&dirs.some(d=>dirProtectedRepo(d,identity,HARD_PROTECTED_MERGE_REPOS));
    const confirmedNonProtectedTarget=!dirProtected&&!explicitMergeProtected&&merges.every(record=>
      (record.explicitRepos?.length??0)>0
      ||Boolean(record.repository)
      ||Boolean(inlineGhRepo)
      ||Boolean(envGhRepo)
      ||(record.directory?[record.directory]:cwdDirs).some(d=>{
        const id=identity(d);
        return Boolean(id?.known&&!id.ward&&id.repository&&!PROTECTED_MERGE_REPOS.has(id.repository.toLowerCase()));
      })
    );
    let protectedMerge=dirProtected
      ||explicitMergeProtected
      ||(!confirmedNonProtectedTarget&&sources.some(src=>WARD_TEXT.test(src)));
    const asserted=sources.some(src=>PUBLICATION_ASSERTION.test(src))||(input.shellKinds.every(kind=>kind==='powershell')&&sources.some(src=>POWERSHELL_PUBLICATION_ASSERTION.test(src)));
    if(protectedMerge) {
      if(asserted) {
        if(overrideMode==='ask') {
          return {decision:'ask',reason:'CONFIRM MERGE: merging a pull request on a protected repository (Ward-Flow, Database, PsychSift, ai-rules) requires Josh\'s explicit confirmation of this exact merge.'};
        }
        if(overrideMode!=='allow') {
          return {decision:'deny',reason:'BLOCKED: merging a pull request on a protected repository (Ward-Flow, Database, PsychSift, ai-rules) cannot be approved from this host/mode; ask Josh first and run where explicit confirmation applies.'};
        }
        return null;
      }
      // 9 Dec 2026 (Josh, Option 1A): allow gh pr merge (including --auto) without WARD_ALLOW_PUSH=1 when
      // changed files are verified non-empty and touch ZERO supabase/migrations/*.sql or Lane-2 guard files.
      // Fail closed whenever gated files are present or changed files cannot be verified.
      const workDir=cwdDirs.at(-1)||input.cwd;
      const checks=merges.map(record=>verifyOption1APrChangedFiles(record,workDir,{
        identity,environment,inlineGhRepo,envGhRepo,prChangedFiles,aiRulesChangedFiles,
      }));
      const failed=checks.find(c=>!c.verified||c.gated.length>0);
      if(failed) {
        const detail=!failed.verified
          ? `whose ${failed.reason}`
          : `that modifies owner-gated files (${failed.gated.slice(0,3).join(', ')})`;
        return `BLOCKED: merging a pull request on a protected repository (Ward-Flow, Database, PsychSift, ai-rules) ${detail} via gh pr merge (including --auto) requires Josh's own words. Ask Josh first. If he has approved this exact merge, start the command with WARD_ALLOW_PUSH=1 (PowerShell: $env:WARD_ALLOW_PUSH=1; as the first statement). Routine PRs without supabase/migrations/*.sql or Lane-2 guard changes merge without WARD_ALLOW_PUSH=1.`;
      }
    }
  }
  return null;
}
// A real `git push` command (at the start of a command segment), whose own arguments force-push or
// target main/master. Prose and heredoc text that merely mention these words do not match.
export function pushesMainOrForces(command) {
  if (typeof command === 'string' && !/[\^`]|powershell|pwsh/i.test(command)) {
    return pushesMainOrForcesText(command) || nestedPushesMainOrForces(command, 0);
  }
  const candidates = [command];
  if (typeof command === 'string') {
    const deobf = deobfuscateShell(command, 'powershell');
    if (deobf !== command) candidates.push(deobf);
    const joined = foldLineContinuations(command, 'powershell');
    if (joined !== command) candidates.push(deobfuscateShell(joined, 'powershell'));
    const enc = decodeEncodedCommands(deobf, 'powershell');
    if (enc.decoded.length) candidates.push(...enc.decoded);
  }
  return candidates.some(c => pushesMainOrForcesText(c) || nestedPushesMainOrForces(c, 0));
}
// Parallel lexical path: exemptions must be unambiguous across shell wrappers.
const isUnambiguousDryPush=args=>['--dry-run','-n'].includes(args[0])&&
  args.slice(1).every(a=>/^[A-Za-z0-9_./:@+][A-Za-z0-9_./:@+=-]*$/.test(a));
const forcedOrMain=args=>args.some(a=>/^(-f|--force|--force-with-lease(=.*)?|--force-if-includes)$/i.test(a)||/^\+/.test(a))||
  args.some(a=>/^(?:\S+:)?(?:refs\/heads\/)?(main|master)$/i.test(a));
// Token-level pass for pushes the line regex cannot see: inside bash -c "...", sh -c, pwsh -Command,
// cmd /c and $(...) substitutions (17 Nov 2026, once the Ward-only push ceremony was removed).
const PUSH_VALUE_OPTS = new Set(['-o', '--push-option', '--repo', '--exec', '--receive-pack']);
function gitPushArgsHaveDryRun(pushArgs) {
  for (let k = 0; k < pushArgs.length; k++) {
    const a = String(pushArgs[k] || '').replace(/^["']|["']$/g, '');
    if (a === '--') break;
    if (PUSH_VALUE_OPTS.has(a)) { k++; continue; }
    if (/^(?:--(?:push-option|repo|exec|receive-pack)=|-o.)/i.test(a)) continue;
    if (a === '--dry-run' || a === '-n' || (/^-[unfqv46]+$/.test(a) && a.includes('n'))) return true;
  }
  return false;
}
function nestedPushesMainOrForces(command,depth) {
  if(typeof command!=='string'||depth>2||command.length>64_000)return false;
  if(commandSubstitutions(command).some(inner=>nestedPushesMainOrForces(inner,depth+1)))return true;
  for(const tokens of commandSegments(command)) {
    let i=0;while(i<tokens.length&&(/^\w+=/.test(tokens[i])||['then','do','if','env','command','exec'].includes(tokens[i])))i++;
    const program=path.win32.basename(path.posix.basename(tokens[i]||'')).toLowerCase().replace(/\.exe$/,'');
    if(program==='git') {
      let j=i+1;while(tokens[j]?.startsWith('-')){j+=['-C','-c','--git-dir','--work-tree','--namespace'].includes(tokens[j])?2:1;}
      if(tokens[j]==='push'&&!isUnambiguousDryPush(tokens.slice(j+1))&&forcedOrMain(tokens.slice(j+1)))return true;
    }
    if(['bash','sh','zsh','powershell','pwsh','cmd'].includes(program)) {
      const at=tokens.findIndex((t,k)=>k>i&&['-c','-command','/c','/k'].includes(t.toLowerCase()));
      if(at>=0&&nestedPushesMainOrForces(tokens.slice(at+1).join(' '),depth+1))return true;
    }
  }
  return false;
}
function pushesMainOrForcesText(command) {
  const re=/(?:^|[;&|\n(]|\$\()\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:&\s*)?["']?[^\s"';&|]*?git(?:\.exe)?["']?(?:\s+(?:-C|-c)\s+(?:"[^"]*"|'[^']*'|\S+))*\s+push\b([^;&|\n`]*)/gi;
  for(const m of String(command||'').matchAll(re)) {
    const args=m[1].trim().split(/\s+/).filter(Boolean);
    if(isUnambiguousDryPush(args))continue;
    if(args.some(a=>/^(-f|--force|--force-with-lease(=.*)?|--force-if-includes)$/i.test(a)||/^\+/.test(a)))return true;
    if(args.some(a=>/^(?:\S+:)?(?:refs\/heads\/)?(main|master)$/i.test(a)))return true;
  }
  return false;
}
function emit(event,{deny,context}={}) {if(!deny&&!context)return;const output={hookEventName:event};if(deny){output.permissionDecision='deny';output.permissionDecisionReason=deny;}if(context)output.additionalContext=context;process.stdout.write(JSON.stringify({hookSpecificOutput:output})+'\n');}
export function runBoundaryFromStdin(host,permitsRailway,permitsSupabase) {emit('PreToolUse',{deny:assessBoundary(stdin(),host,{permitsRailway,permitsSupabase})});}
export function assessModel(payload,host,allowInherited=false) {
  // RG58 (8 Dec 2026): retired. Retained as a clean no-op export so legacy callers do not crash.
  void payload; void host; void allowInherited;
  return null;
}
// One git call for folder, commit and branch (was three): each git start costs ~1 s on a busy PC.
function headInfo(dir) {
  if (headCache.has(dir)) return headCache.get(dir);
  const [top,sha,branch]=git(dir,['rev-parse','--show-toplevel','HEAD','--abbrev-ref','HEAD']).split(/\r?\n/);
  if(top&&/^[0-9a-f]{40}$/.test(sha??'')) {
    const res = {top,sha:sha.slice(0,8),branch:branch||'unknown'};
    headCache.set(dir, res);
    return res;
  }
  const onlyTop=git(dir,['rev-parse','--show-toplevel']); // e.g. a repository with no commits yet
  const res = {top:onlyTop,sha:'unknown',branch:'unknown'};
  headCache.set(dir, res);
  return res;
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
