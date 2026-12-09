// Maintained local host adapters. No network, mutation, input-command execution or authority grants.
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { AGENTVAULT_RUN_TOOL, DESKTOP_PROCESS_INPUT, deobfuscateShell, decodeEncodedCommands, executionCommandInput, inspectionShellKind, prepareCommandForInspection } from './protect-ward-flow.mjs';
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
    let i = 0; while (/^\w+=/.test(tokens[i] || '') || ['then','do','if'].includes(tokens[i])) i++;
    let program = path.win32.basename(path.posix.basename(tokens[i] || '')).toLowerCase().replace(/\.exe$/, '');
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
      const pr=arguments_.indexOf('pr'), action=arguments_[pr+1];
      const valueFlags={
        create:['-a','--assignee','-B','--base','-b','--body','-F','--body-file','-H','--head','-l','--label','-m','--milestone','-p','--project','--recover','-r','--reviewer','-T','--template','-t','--title'],
        merge:['-A','--author-email','-b','--body','-F','--body-file','--match-head-commit','-t','--subject'],
        edit:['--add-assignee','--add-label','--add-project','--add-reviewer','-B','--base','-b','--body','-F','--body-file','-m','--milestone','--remove-assignee','--remove-label','--remove-project','--remove-reviewer','-t','--title'],
        ready:[]};
      const operation=action==='new'?'create':action;
      let help=false, literal=false;
      for(let at=0;at<arguments_.length;at++) {
        const value=arguments_[at];
        if(at===pr||at===pr+1)continue;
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
        if(['--help','-h'].includes(value)){help=true;continue;}
        if(!value.startsWith('-'))positionals.push(value);
      }
      const readOperation = (pr>=0&&['view','list','status','checks','diff'].includes(operation)) ||
        (arguments_[0]==='issue'&&['view','list','status'].includes(arguments_[1])) ||
        (arguments_[0]==='repo'&&arguments_[1]==='view') ||
        (arguments_[0]==='run'&&['view','list','watch','download'].includes(arguments_[1]));
      const publication=pr>=0&&Object.hasOwn(valueFlags,operation);
      // Unsupported gh operations are provider contact, not an approved read.
      // In particular api -X/--method and issue/repo writes cannot borrow a
      // trusted read grant. The publication path keeps its existing checks.
      if(!help) {
        const hostQualified=typeof selectors[0]==='string'&&(selectors[0].startsWith('github.com/')||selectors[0].startsWith('https://github.com/'));
        const repository=selectors.length===1&&hostQualified?githubRepository(selectors[0]):null;
        // A PR URL can override a --repo selector. Reject conflicting or unparseable URLs.
        const urlTargets=positionals.filter(value=>/^https?:\/\//i.test(value)).map(value=>/^https:\/\/github\.com\/([^/]+\/[^/]+)\/pull\/[0-9]+(?:[/?#].*)?$/i.exec(value)?.[1]??null);
        const cluster=ghClusterScan(arguments_);
        for(const sel of cluster.selectors)if(!selectors.includes(sel))selectors.push(sel);
        // Any URL-shaped argument (http or https, any host, issue or pull) must resolve to a repository, else the target is unverifiable.
        const urlLike=arguments_.filter(value=>/^[a-z][a-z0-9+.-]*:\/\//i.test(value)||/^(?:www\.)?github\.com\//i.test(value));
        const urlLikeOk=value=>/^https:\/\/github\.com\/[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+\/(?:pull|issues)\/[0-9]+(?:[\/?#].*)?$/i.test(value);
        const selectorUnverified=cluster.unknown||selectors.some(value=>!githubRepository(value,false))||urlLike.some(value=>!urlLikeOk(value));
        const explicitRepos=[...selectors.map(value=>githubRepository(value,false)),...urlTargets.map(value=>githubRepository(value,false))].filter(Boolean);
        const wardTarget=arguments_.some(value=>/^(?:\/)?repos\/BigSimmo\/Ward-Flow(?:\/|$)/i.test(value)||githubRepository(value,true)?.toLowerCase()==='bigsimmo/ward-flow');
        records.push({kind:'github',operation:pr>=0?operation:arguments_[0],argv:arguments_,selectorUnverified,...(!publication?{read:true,grantable:readOperation,wardTarget}:{}),repository,explicitRepos,qualificationInvalid:!repository||urlTargets.some(value=>!value||value.toLowerCase()!==repository.toLowerCase())});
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
  return environmentSelector?records.map(record=>({...record,qualificationInvalid:true,envSelector:true})):records;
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
      for(const extra of [deobf!==rawCommand?deobf:'',...(encoded.decoded||[])].filter(Boolean)){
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
// 9 Dec 2026 (Josh): Ward Flow's OWN repository and Supabase project are no longer behind the merge assertion,
// the gh-write boundary or the Supabase provider boundary. Only a verified BigSimmo/Ward-Flow target qualifies;
// Database, PsychSift, ai-rules, Ward-named forks, Railway and every unverified target keep the earlier boundary.
const WARD_OWN_REPO = 'bigsimmo/ward-flow';
const WARD_OWN_SELECTOR_KEYS = ['id','project_id','projectId','project_ref'];
const WARD_OWN_GH_OPS = {
  issue:new Set(['create','edit','comment','close','reopen','lock','unlock','pin','unpin','view','list','status']),
  pr:new Set(['close','comment','review','reopen','lock','unlock','update-branch','view','list','status','checks','diff']),
  label:new Set(['create','edit','clone','list']),
  run:new Set(['rerun','cancel','view','list','watch','download']),
};
const WARD_OWN_API_WRITE = /^(?:issues(?:\/\d+(?:\/(?:comments|labels|assignees|reactions))?)?|issues\/comments\/\d+|pulls\/\d+(?:\/(?:comments|reviews|requested_reviewers|update-branch))?|pulls\/comments\/\d+|labels(?:\/[^/]+)?|milestones(?:\/\d+)?|actions\/runs\/\d+\/(?:rerun|rerun-failed-jobs|cancel)|check-runs(?:\/\d+)?)$/i;
const WARD_OWN_SUPABASE_FIRST = new Set(['link','db','migration','functions','gen','inspect','test','status']);
const WARD_OWN_SUPABASE_MCP_DENY = /(?:delete|pause|restore|create)_project|create_branch|merge_branch|delete_branch/i;
// Round 4 (review, 9 Dec 2026): walk gh short-option clusters per subcommand so a clustered -R (e.g. `gh pr close 7 -dRBigSimmo/PsychSift`)
// is recognised as a repository selector, and refuse any cluster this table cannot classify.
const GH_SHORT_FLAGS = {
  'issue create':{bool:'ew',value:'abFlmpTt'},
  'issue edit':{bool:'',value:'bFmt'},
  'issue comment':{bool:'ew',value:'bF'},
  'issue close':{bool:'',value:'cr'},
  'issue reopen':{bool:'',value:'c'},
  'issue lock':{bool:'',value:'r'},
  'issue unlock':{bool:'',value:''},
  'issue pin':{bool:'',value:''},
  'issue unpin':{bool:'',value:''},
  'pr close':{bool:'d',value:'c'},
  'pr comment':{bool:'ew',value:'bF'},
  'pr review':{bool:'acr',value:'bF'},
  'pr reopen':{bool:'',value:'c'},
  'pr lock':{bool:'',value:'r'},
  'pr unlock':{bool:'',value:''},
  'pr update-branch':{bool:'',value:''},
  'pr merge':{bool:'dmrs',value:'AbFt'},
  'label create':{bool:'f',value:'cd'},
  'label edit':{bool:'',value:'cdn'},
  'label clone':{bool:'f',value:''},
  'run rerun':{bool:'d',value:'j'},
  'run cancel':{bool:'',value:''},
};
function ghClusterScan(argv) {
  const key=`${argv[0]} ${argv[1]}`;
  const spec=GH_SHORT_FLAGS[key];
  const selectors=[]; let unknown=!spec;
  for(let q=2;q<argv.length;q++) {
    const t=argv[q];
    if(t==='--')break;
    if(t==='-R'||t==='--repo'){selectors.push(argv[q+1]??'');q++;continue;}
    if(t.startsWith('--repo=')){selectors.push(t.slice(7));continue;}
    if(t.startsWith('--')){continue;}
    if(!t.startsWith('-')||t==='-')continue;
    if(!spec){unknown=true;continue;}
    let j=1, classified=true;
    while(j<t.length) {
      const ch=t[j];
      if(ch==='R'){const attached=t.slice(j+1);selectors.push(attached||(argv[q+1]??''));if(!attached)q++;break;}
      if(spec.bool.includes(ch)){j++;continue;}
      if(spec.value.includes(ch)){if(j===t.length-1)q++;break;}
      classified=false;break;
    }
    if(!classified)unknown=true;
  }
  return {selectors,unknown};
}
function ghApiAssessment(argv) {
  // Fail closed: any option this parser does not positively classify makes the call ineligible for the Ward-own exception.
  const rest=argv.slice(1); let method='', endpoint=null, fields=false, other=false, literal=false;
  const boolLong=/^--(?:paginate|include|silent|verbose|slurp|allow-escape-sequences)(?:=(?:true|false))?$/;
  const valueLong=/^--(?:jq|template|cache|preview|header)(?:=|$)/;
  for(let k=0;k<rest.length;k++) {
    const v=rest[k];
    if(literal||!v.startsWith('-')||v==='-'){if(endpoint===null)endpoint=v;else other=true;continue;}
    if(v==='--'){literal=true;continue;}
    if(v.startsWith('--')) {
      if(v==='--method'){method=String(rest[++k]??'').toUpperCase();continue;}
      if(v.startsWith('--method=')){method=v.slice(9).toUpperCase();continue;}
      if(['--field','--raw-field','--input'].includes(v)){fields=true;k++;continue;}
      if(/^--(?:field|raw-field|input)=/.test(v)){fields=true;continue;}
      if(v==='--hostname'||v.startsWith('--hostname=')){other=true;k+=v==='--hostname'?1:0;continue;}
      if(boolLong.test(v))continue;
      if(valueLong.test(v)){if(!v.includes('='))k++;continue;}
      other=true;continue;
    }
    // Short-option cluster: boolean -i; value-taking -H -q -t -p consume the remainder (or the next token);
    // -X sets the method; -f/-F add request fields (which switch gh to POST).
    let j=1, stop=false;
    while(j<v.length&&!stop) {
      const ch=v[j];
      if(ch==='i'){j++;continue;}
      if(ch==='f'||ch==='F'){fields=true;if(j===v.length-1)k++;stop=true;continue;}
      if(ch==='X'){const attached=v.slice(j+1);method=(attached||String(rest[++k]??'')).toUpperCase();stop=true;continue;}
      if('Hqtp'.includes(ch)){if(j===v.length-1)k++;stop=true;continue;}
      other=true;stop=true;
    }
  }
  return {method:method||(fields?'POST':'GET'),endpoint,other};
}
function ownSupabaseCliCall(call) {
  if(call.program!=='supabase'||!WARD_OWN_SUPABASE_FIRST.has(call.tokens[0]))return false;
  const refs=[];
  for(let k=0;k<call.tokens.length;k++) {
    const t=call.tokens[k];
    if(/^--(?:linked|db-url)(?:=|$)/.test(t))return false;
    const eq=/^--(?:project-ref|project-id|project)=(.*)$/.exec(t);
    if(eq){refs.push(eq[1]);continue;}
    if(['--project-ref','--project-id','--project'].includes(t)){refs.push(call.tokens[++k]??'');}
  }
  return refs.length>0&&refs.every(ref=>ref===WARD_SUPABASE_PROJECT);
}
const PROTECTED_MERGE_REPOS = new Set([
  'bigsimmo/ward-flow',
  'bigsimmo/database',
  'bigsimmo/psychsift',
  'bigsimmo/ai-rules',
]);
function dirProtectedRepo(dir, identity) {
  if (!dir || typeof dir !== 'string') return false;
  const id = identity(dir);
  if (id?.ward) return true;
  if (typeof id?.repository === 'string' && PROTECTED_MERGE_REPOS.has(id.repository.toLowerCase())) return true;
  if (identity === wardIdentity && existsSync(dir)) {
    for (const remote of ['origin', 'upstream']) {
      const urls = [
        ...git(dir, ['remote', 'get-url', '--all', remote]).split(/\r?\n/),
        ...git(dir, ['remote', 'get-url', '--push', '--all', remote]).split(/\r?\n/),
      ].filter(Boolean);
      for (const url of urls) {
        const repo = githubRepository(url, true)?.toLowerCase();
        if (repo && PROTECTED_MERGE_REPOS.has(repo)) return true;
      }
    }
  }
  return false;
}
export function assessBoundary(payload,host,{identity=wardIdentity,repositoryIdentity,environment=process.env,permitsRailway=()=>false,permitsSupabase=()=>false,permitsProviderRead=()=>false,overrideMode='allow'}={}) {
  if(!payload)return null;const input=boundaryInput(payload,host);if(!input)return null;
  const rawInput=payload.tool_input??payload.toolInput;
  const sources=inspectableCommands(input);
  const scanned=sources.join('\n');
  const cwdDirs=[input.cwd];for(const m of scanned.matchAll(/\bcd\s+("[^"]+"|'[^']+'|\S+)/g)){if(cwdDirs.length>=4)break;cwdDirs.push(m[1].replace(/^["']|["']$/g,''));}
  const dirs=[...cwdDirs];for(const m of scanned.matchAll(/\bgit\s+-C\s+("[^"]+"|'[^']+'|\S+)/g)){if(dirs.length>=4)break;dirs.push(m[1].replace(/^["']|["']$/g,''));}
  const ward=()=>dirs.some(d=>identity(d).ward);
  // Ward Flow's own checkout: both remotes are exactly BigSimmo/Ward-Flow (never a fork, branch-name or ancestry guess).
  // gh's default repository (gh repo set-default, stored as remote.<name>.gh-resolved=base) can differ from origin; if it is set to
  // anything other than BigSimmo/Ward-Flow, or cannot be read, the folder gets no Ward-own exception (review, 9 Dec 2026).
  const ghDefaultCache=new Map();
  const ghDefaultOk=d=>{
    if(ghDefaultCache.has(d))return ghDefaultCache.get(d);
    let ok=false;
    try {
      const out=execFileSync('git',['-C',d,'config','--get-regexp','^remote\\..*\\.gh-resolved$'],{encoding:'utf8',stdio:['ignore','pipe','pipe'],timeout:2500,env:{...process.env,GIT_OPTIONAL_LOCKS:'0'}});
      const lines=out.split(/\r?\n/).filter(Boolean);
      ok=lines.every(line=>{
        const m=/^remote\.(.+)\.gh-resolved\s+(\S+)$/i.exec(line.trim());
        if(!m||m[2].toLowerCase()!=='base')return false;
        const url=git(d,['remote','get-url',m[1]]);
        return githubRepository(url,true)?.toLowerCase()===WARD_OWN_REPO;
      });
    } catch(e) { ok = e && e.status===1 && !String(e.stdout??'').trim(); }
    ghDefaultCache.set(d,ok);
    return ok;
  };
  const isWardOwnDir=d=>{const id=identity(d);return Boolean(id?.dedicated)&&(!id.repository||id.repository.toLowerCase()===WARD_OWN_REPO)&&ghDefaultOk(d);};
  // A visible or inherited Git/GitHub repository selector (GIT_DIR, GIT_WORK_TREE, GH_REPO, GH_HOST ...) makes the effective
  // repository unverifiable, so no Ward-own exception is granted (review, 9 Dec 2026).
  const SELECTOR_ENV=/^(?:GIT_(?:DIR|WORK_TREE|COMMON_DIR|NAMESPACE|CONFIG(?:_[A-Z0-9_]+)?)|GH_(?:HOST|REPO))$/i;
  const inheritedSelector=['GIT_DIR','GIT_WORK_TREE','GIT_COMMON_DIR','GIT_NAMESPACE','GH_HOST','GH_REPO'].some(k=>typeof environment?.[k]==='string'&&environment[k]!=='');
  const gitSelectorPresent=inheritedSelector||sources.some(src=>commandSegments(src).some(tokens=>{
    let i=0; while(['then','do','if','export','set'].includes(tokens[i]))i++;
    for(;i<tokens.length;i++) {
      const m=/^(?:\$env:)?([A-Za-z_][A-Za-z0-9_]*)(?:=|$)/i.exec(tokens[i]);
      if(!m)break;
      if(SELECTOR_ENV.test(m[1]))return true;
    }
    return false;
  }));
  const wardOwnContext=!gitSelectorPresent&&dirs.length>0&&dirs.every(isWardOwnDir);
  if(input.encodedUndecodable){
    return 'BLOCKED: obfuscated or undecodable PowerShell -EncodedCommand cannot be safely inspected. Pass a plain PowerShell command instead.';
  }
  if(input.unsupported){
    if(input.oversize||input.interactive||ward()||targetsWardResource(rawInput))return 'BLOCKED: This shell payload is unsupported or exceeds the 64000-character inspection bound. Use a supported string command and explicit cwd, split oversized work into reviewable commands, and preserve the existing approval boundary.';
    return null;
  }
  // Exact current-task admission uses the same trusted native-envelope callback.
  // It must independently validate the complete operation, never arbitrary commands.
  if(host==='codex' && (ward() || targetsWardResource(rawInput)) && permitsProviderRead(payload)) return null;
  if(input.tool.startsWith('mcp__')&&LIVE_TOOL.test(input.tool)) {
    if(host==='codex'&&/supabase/i.test(input.tool)&&permitsSupabase(payload))return null;
    if(host==='codex'&&/railway/i.test(input.tool)&&!/supabase/i.test(input.tool)&&permitsRailway(payload))return null;
    if(/supabase/i.test(input.tool)&&!/railway|12005555-6729-45da-92ca-8f263eb3efc8/i.test(input.tool)&&!WARD_OWN_SUPABASE_MCP_DENY.test(input.tool)&&wardOwnContext&&
       rawInput&&typeof rawInput==='object'&&!Array.isArray(rawInput)){
      const present=WARD_OWN_SELECTOR_KEYS.filter(key=>rawInput[key]!==undefined);
      if(present.length>0&&present.every(key=>rawInput[key]===WARD_SUPABASE_PROJECT))return null;
    }
    if(targetsWardResource(rawInput)||ward())return PROVIDER_DENIAL;
    return null;
  }
  if(input.shell) {
    const rawCalls = input.shellKinds.flatMap(kind=>sources.flatMap(src=>providerCommands(src, kind)));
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
    const ownSupabaseOnly=calls.length>0&&wardOwnContext&&calls.every(ownSupabaseCliCall);
    if(calls.length && !ownSupabaseOnly && (targetsWard || ward())) return PROVIDER_DENIAL;
  }
  if(!input.shell)return null;
  const operations=input.shellKinds.flatMap(kind=>sources.flatMap(src=>publicationRecords(src,0,kind)));
  const isWard=record=>record.wardTarget || ward() ||
    (record.directory&&identity(record.directory).ward) ||
    (record.repository&&record.repository.toLowerCase()==='bigsimmo/ward-flow');
  // 17 Nov 2026 (Josh): git fetch/pull/clone/ls-remote/remote update and gh read commands (pr/issue
  // view/list/status/checks/diff, repo view, run view/list/watch/download) are ordinary read-only
  // work and pass in Ward Flow too. Other gh commands on Ward Flow (gh api, issue create, repo edit
  // and similar) keep the earlier provider boundary: a trusted Codex read grant can still admit them.
  const envGhRepoAll=githubRepository(environment?.GH_REPO,false)?.toLowerCase()??null;
  const ghOwnWard=record=>{
    if(record.kind!=='github'||record.envSelector||gitSelectorPresent||!Array.isArray(record.argv))return false;
    if(envGhRepoAll&&envGhRepoAll!==WARD_OWN_REPO)return false;
    const argv=record.argv, op=argv[0];
    if(!cwdDirs.every(isWardOwnDir))return false;
    if(op==='api') {
      const api=ghApiAssessment(argv);
      const m=/^\/?repos\/BigSimmo\/Ward-Flow\/([A-Za-z0-9_.\/-]+)$/i.exec(api.endpoint??'');
      if(!m||api.other||m[1].includes('..'))return false;
      if(api.method==='GET')return true;
      return ['POST','PATCH','PUT'].includes(api.method)&&WARD_OWN_API_WRITE.test(m[1]);
    }
    if(!WARD_OWN_GH_OPS[op]?.has(argv[1]))return false;
    // Any URL argument must be a Ward Flow issue/pull URL, and no second-repository selector (--branch-repo, --head-repo ...) is accepted.
    if(argv.some(v=>/^https?:\/\//i.test(v)&&!/^https:\/\/github\.com\/BigSimmo\/Ward-Flow\/(?:issues|pull)\/[0-9]+(?:[\/?#].*)?$/i.test(v)))return false;
    if(argv.some(v=>/^--[a-z-]*repo[a-z-]*(?:=|$)/i.test(v)&&!/^--repo(?:=|$)/i.test(v)))return false;
    // Every explicit repository selector (including one inside a short-option cluster) must itself be positively verified as Ward Flow; an unclassifiable cluster is refused.
    const scan=ghClusterScan(argv);
    if(scan.unknown||scan.selectors.some(sel=>!/^(?:(?:https:\/\/)?github\.com\/)?BigSimmo\/Ward-Flow$/i.test(sel)))return false;
    if(record.explicitRepos?.length)return record.explicitRepos.every(r=>r.toLowerCase()===WARD_OWN_REPO);
    return cwdDirs.every(isWardOwnDir);
  };
  const wardProviderCalls=operations.filter(record=>record.read&&record.kind==='github'&&record.grantable===false&&isWard(record)&&!ghOwnWard(record));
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
  const merges=publications.filter(record=>record.kind==='github'&&record.operation==='merge');
  if(merges.length) {
    const envGhRepo=githubRepository(environment?.GH_REPO,false)?.toLowerCase()??null;
    const inlineGhRepo=(()=>{
      const m=/\bGH_REPO\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s;&|]+))/i.exec(sources.find(src=>/\bGH_REPO\s*=/i.test(src))??'');
      return githubRepository(m?.[1]??m?.[2]??m?.[3],false)?.toLowerCase()??null;
    })();
    const repoIsProtected=repo=>{
      if(!repo)return false;
      const lower=repo.toLowerCase();
      if(lower===WARD_OWN_REPO)return !wardOwnContext;
      if(PROTECTED_MERGE_REPOS.has(lower)||/^ward-flow$/i.test(lower.split('/')[1]??''))return true;
      const resolved=repositoryIdentity?repositoryIdentity(repo):verifiedPublicationRepository(repo,input.cwd,identity);
      return Boolean(resolved?.ward);
    };
    // An explicit -R/--repo selector that does not normalise to a repository (e.g. an upper-case host) cannot be verified: treat the merge as protected.
    const unverifiableRepoSelector=merges.some(record=>{
      if(record.selectorUnverified)return true;
      const scan=ghClusterScan(record.argv??[]);
      return scan.unknown||scan.selectors.some(sel=>!githubRepository(sel,false));
    });
    const explicitMergeProtected=unverifiableRepoSelector||(envGhRepo&&repoIsProtected(envGhRepo))
      ||(inlineGhRepo&&repoIsProtected(inlineGhRepo))
      ||merges.some(record=>
        (record.explicitRepos??[]).some(repoIsProtected)
        ||(record.repository&&repoIsProtected(record.repository))
      );
    const dirProtected=gitSelectorPresent||dirs.some(d=>!isWardOwnDir(d)&&dirProtectedRepo(d,identity));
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
    const ghRepoOverride=inlineGhRepo??envGhRepo;
    const mergeIsWardOwn=record=>!gitSelectorPresent&&!record.envSelector&&(record.explicitRepos?.length
      ?record.explicitRepos.every(r=>r.toLowerCase()===WARD_OWN_REPO)
      :ghRepoOverride?ghRepoOverride===WARD_OWN_REPO
      :(record.directory?[record.directory]:cwdDirs).every(isWardOwnDir));
    const confirmedWardOwn=!dirProtected&&!explicitMergeProtected&&merges.every(mergeIsWardOwn);
    const protectedMerge=dirProtected
      ||explicitMergeProtected
      ||(!confirmedNonProtectedTarget&&!confirmedWardOwn&&sources.some(src=>WARD_TEXT.test(src)));
    const asserted=sources.some(src=>PUBLICATION_ASSERTION.test(src))||(input.shellKinds.every(kind=>kind==='powershell')&&sources.some(src=>POWERSHELL_PUBLICATION_ASSERTION.test(src)));
    if(protectedMerge) {
      if(!asserted) {
        return 'BLOCKED: merging a pull request on a protected repository (Database, PsychSift, ai-rules, or an unverified Ward-named repository) via gh pr merge (including --auto) is a hard line that needs Josh\'s own words. Ask Josh first. If he has approved this exact merge, start the command with WARD_ALLOW_PUSH=1 (PowerShell: $env:WARD_ALLOW_PUSH=1; as the first statement). Pushing feature branches and gh pr create/edit/ready need no assertion.';
      }
      if(overrideMode==='ask') {
        return {decision:'ask',reason:'CONFIRM MERGE: merging a pull request on a protected repository (Database, PsychSift, ai-rules, or an unverified Ward-named repository) requires Josh\'s explicit confirmation of this exact merge.'};
      }
      if(overrideMode!=='allow') {
        return {decision:'deny',reason:'BLOCKED: merging a pull request on a protected repository (Database, PsychSift, ai-rules, or an unverified Ward-named repository) cannot be approved from this host/mode; ask Josh first and run where explicit confirmation applies.'};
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
    const enc = decodeEncodedCommands(deobf, 'powershell');
    if (enc.decoded.length) candidates.push(...enc.decoded);
  }
  return candidates.some(c => pushesMainOrForcesText(c) || nestedPushesMainOrForces(c, 0));
}
const forcedOrMain=args=>args.some(a=>/^(-f|--force|--force-with-lease(=.*)?|--force-if-includes)$/i.test(a)||/^\+/.test(a))||
  args.some(a=>/^(?:\S+:)?(?:refs\/heads\/)?(main|master)$/i.test(a));
// Token-level pass for pushes the line regex cannot see: inside bash -c "...", sh -c, pwsh -Command,
// cmd /c and $(...) substitutions (17 Nov 2026, once the Ward-only push ceremony was removed).
function nestedPushesMainOrForces(command,depth) {
  if(typeof command!=='string'||depth>2||command.length>64_000)return false;
  if(commandSubstitutions(command).some(inner=>nestedPushesMainOrForces(inner,depth+1)))return true;
  for(const tokens of commandSegments(command)) {
    let i=0;while(i<tokens.length&&(/^\w+=/.test(tokens[i])||['then','do','if','env','command','exec'].includes(tokens[i])))i++;
    const program=path.win32.basename(path.posix.basename(tokens[i]||'')).toLowerCase().replace(/\.exe$/,'');
    if(program==='git') {
      let j=i+1;while(tokens[j]?.startsWith('-')){j+=['-C','-c','--git-dir','--work-tree','--namespace'].includes(tokens[j])?2:1;}
      if(tokens[j]==='push'&&forcedOrMain(tokens.slice(j+1)))return true;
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
