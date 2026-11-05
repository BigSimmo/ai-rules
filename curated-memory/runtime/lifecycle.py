"""Summary-only lifecycle bridge. Never scans or uploads transcripts or raw prompts."""
import time
import hashlib
import json
import pathlib
import re
import sys
import os
import datetime as dt
import sqlite3
from contextlib import closing
import guard
import memory_ops

MARKER=re.compile(r'<supermemory-note>\s*(\{.*?\})\s*</supermemory-note>',re.S)
POLICY=pathlib.Path('C:/Users/joshs/ai-rules/curated-supermemory-saving.md')
STATE=pathlib.Path('C:/Users/joshs/LocalNotes/BasicMemory/curated-supermemory')
SCOPE_ADMISSIONS=STATE/'automatic-scope-admissions.json'
NATIVE_CODEX_STATE=pathlib.Path('C:/Users/joshs/.codex/state_5.sqlite')
SETUP_ROOT='C:/Users/joshs/ai-rules'
HERMES_HOME='C:/Users/joshs/AppData/Local/hermes'
SCOPE_REVISION='2026-10-27.primary-scope-v1'
PRODUCTS={'ward-flow':'wardflow_design','psychsift':'psychsift_engineering',
          'caring-contacts':'caring_contacts_engineering','communication':'communication_engineering'}

def _canonical_path(value):
    if not isinstance(value,str) or not value.strip():raise ValueError('missing_scope_cwd')
    path=pathlib.Path(value)
    if not path.is_absolute():raise ValueError('relative_scope_cwd')
    path=path.resolve(strict=True)
    if not path.is_dir():raise ValueError('scope_directory_unavailable')
    result=str(path)
    if result.startswith('\\\\?\\'):result=result[4:]
    return os.path.normcase(result).replace('\\','/').rstrip('/')

def _utc_now():return dt.datetime.now(dt.timezone.utc)

def _git_environment():
    selectors={'GIT_DIR','GIT_WORK_TREE','GIT_COMMON_DIR','GIT_INDEX_FILE','GIT_NAMESPACE',
               'GIT_OBJECT_DIRECTORY','GIT_ALTERNATE_OBJECT_DIRECTORIES','GIT_CEILING_DIRECTORIES',
               'GIT_DISCOVERY_ACROSS_FILESYSTEM','GIT_PREFIX','GIT_SHALLOW_FILE'}
    if any(k in selectors or k.startswith('GIT_CONFIG') for k in os.environ):
        raise ValueError('competing_git_selector')
    env=dict(os.environ);env['LC_ALL']='C';env['LANG']='C'
    return env

def repository_identity(cwd):
    """Bounded offline Git identity; failure never means projectless."""
    import subprocess
    real=_canonical_path(cwd)
    env=_git_environment()
    def git(*args):
        return subprocess.run(['git','--no-optional-locks','-C',real,*args],capture_output=True,
                              text=True,timeout=3,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        probe=git('rev-parse','--is-inside-work-tree')
        if probe.returncode!=0:
            if probe.returncode==128 and probe.stderr.strip().startswith('fatal: not a git repository'):
                return {'state':'nonrepository','cwd':real,'top':None,'common':None,'origin':None,'namespace':None}
            raise ValueError('git_inspection_failed')
        if probe.stdout.strip()!='true':raise ValueError('not_a_worktree')
        layout=git('rev-parse','--show-toplevel','--path-format=absolute','--git-common-dir')
        lines=layout.stdout.strip().splitlines()
        if layout.returncode or len(lines)!=2:raise ValueError('git_layout_unverified')
        top,common=map(_canonical_path,lines)
        if real!=top and not real.startswith(top+'/'):raise ValueError('git_cwd_outside_worktree')
        origin=git('config','--local','--get-all','remote.origin.url')
        urls=origin.stdout.strip().splitlines()
        if origin.returncode==1 and not urls:
            return {'state':'repository_without_origin','cwd':real,'top':top,'common':common,'origin':None,'namespace':None}
        if origin.returncode or len(urls)!=1:raise ValueError('git_origin_unverified')
        remote=urls[0].strip().lower().removesuffix('.git')
        namespace=None
        for repo,space in PRODUCTS.items():
            if remote in {'https://github.com/bigsimmo/'+repo,'git@github.com:bigsimmo/'+repo}:namespace=space
        state='mapped_project' if namespace else 'unmapped_repository'
        if remote in {'https://github.com/bigsimmo/ai-rules','git@github.com:bigsimmo/ai-rules'}:
            if common==_canonical_path(SETUP_ROOT+'/.git'):
                state='known_general_setup';namespace='codex_continuity'
        return {'state':state,'cwd':real,'top':top,'common':common,'origin':remote,'namespace':namespace}
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError('git_inspection_failed') from exc

def project_scope(cwd):
    try:
        return repository_identity(cwd)['namespace']
    except (ValueError,OSError):pass
    return None

def codex_primary_identity(session,cwd):
    """Only native placement/parent metadata; never titles, prompts or messages."""
    if not isinstance(session,str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',session):
        raise ValueError('native_session_unverified')
    real=_canonical_path(cwd)
    try:
        with closing(sqlite3.connect(NATIVE_CODEX_STATE.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            db.execute('PRAGMA query_only=ON')
            rows=db.execute('SELECT id,cwd,project_id,source,thread_source FROM threads WHERE id=? LIMIT 2',(session,)).fetchall()
            if len(rows)!=1:raise ValueError('native_session_unverified')
            ident,native_cwd,project_id,source,thread_source=rows[0]
            parents=db.execute('SELECT parent_thread_id FROM thread_spawn_edges WHERE child_thread_id=? LIMIT 1',(session,)).fetchall()
            if ident!=session or thread_source!='user' or parents or _canonical_path(native_cwd)!=real:
                raise ValueError('native_primary_or_cwd_mismatch')
            if isinstance(source,str) and source.startswith('{'):
                structured=json.loads(source)
                if not isinstance(structured,dict) or 'subagent' in structured or 'parent_thread_id' in structured:
                    raise ValueError('native_child_source')
            roots=[] if project_id is None else db.execute('SELECT path FROM project_roots WHERE project_id=? LIMIT 8',(project_id,)).fetchall()
            return {'cwd':real,'project_id':project_id,'roots':roots,'primary':True}
    except (sqlite3.Error,OSError,json.JSONDecodeError) as exc:
        raise ValueError('native_metadata_unavailable') from exc

def _record_keys():
    return {'client','primary','root_session_hash','cwd','purpose','source_root','source_common_git',
            'working_repository','valid_from','valid_until','confirmation_reference','revoked'}

def _load_scope_config(*,allow_missing=False):
    if not SCOPE_ADMISSIONS.exists():
        if allow_missing:return {'schema_version':1,'revision':SCOPE_REVISION,'admissions':[],'observations':[]}
        raise ValueError('scope_admissions_unavailable')
    if SCOPE_ADMISSIONS.is_symlink() or not SCOPE_ADMISSIONS.is_file() or SCOPE_ADMISSIONS.stat().st_size>32768:
        raise ValueError('scope_admissions_unavailable')
    config=json.loads(SCOPE_ADMISSIONS.read_text(encoding='utf-8'))
    if (not isinstance(config,dict) or set(config)-{'schema_version','revision','admissions','observations'}
            or config.get('schema_version')!=1 or config.get('revision')!=SCOPE_REVISION
            or not isinstance(config.get('admissions'),list) or len(config['admissions'])>64
            or not isinstance(config.get('observations',[]),list) or len(config.get('observations',[]))>64):
        raise ValueError('scope_admissions_invalid')
    config.setdefault('observations',[])
    return config

def observe_primary_session(client,session,cwd,event,host_fields):
    """Native caller metadata only; NEVER admits purpose or writes a memory.

    Claude uses its registered main-agent SessionStart/Stop events (SubagentStop
    is separate); Hermes calls from initialize only with explicit primary context.
    Both still need a separately owner-admitted purpose record for exceptional cwd.
    """
    if not isinstance(session,str) or not session or len(session)>128:raise ValueError('host_session_missing')
    fields=host_fields if isinstance(host_fields,dict) else {}
    if client=='claude':
        if (event not in {'SessionStart','Stop'} or any(fields.get(k) for k in ('agent_id','agentId','agent_transcript_path','is_subagent','isSubagent','subagent'))
                or fields.get('primary',True) is not True):raise ValueError('host_primary_unverified')
        contract='claude-main-SessionStart-Stop-v1'
    elif client=='hermes':
        if event not in {'initialize','sync_turn'} or fields.get('agent_context')!='primary':raise ValueError('host_primary_unverified')
        contract='hermes-initialize-explicit-primary-v1'
    else:raise ValueError('host_observation_contract_unavailable')
    real=_canonical_path(cwd);now=_utc_now()
    observation={'client':client,'session_hash':hashlib.sha256(session.encode()).hexdigest(),'cwd':real,
                 'primary':True,'event':event,'host_contract':contract,'observed_utc':now.isoformat(),
                 'valid_until':(now+dt.timedelta(days=7)).isoformat()}
    _store_observation(observation)
    return observation

def _merge_observation(config,observation):
    merged=dict(config);now=_utc_now()
    def live(r):
        try:return dt.datetime.fromisoformat(r['valid_until'])>now
        except (KeyError,TypeError,ValueError):return False
    # Drop this session's prior row and every expired row, so the bound cannot
    # fill up permanently; if still full, drop the oldest live observation.
    observations=[r for r in config.get('observations',[]) if isinstance(r,dict) and live(r)
                  and not (r.get('client')==observation['client'] and r.get('session_hash')==observation['session_hash'])]
    observations.sort(key=lambda r:r.get('observed_utc',''))
    while len(observations)>=64:observations.pop(0)
    merged['observations']=observations+[observation]
    while len((json.dumps(merged,indent=2)+'\n').encode())>32768 and len(merged['observations'])>1:
        merged['observations']=merged['observations'][1:]
    if len((json.dumps(merged,indent=2)+'\n').encode())>32768:raise ValueError('scope_admissions_oversize')
    return merged

def _acquire_lock(lock,wait_seconds=5.0,stale_seconds=120):
    # Short wait for a concurrent session; a lock left by a crashed process
    # (older than stale_seconds) is removed instead of blocking forever.
    import time
    deadline=time.monotonic()+wait_seconds
    while True:
        try:return lock.open('x')
        except FileExistsError:
            try:
                if time.time()-lock.stat().st_mtime>stale_seconds:
                    lock.unlink(missing_ok=True);continue
            except OSError:pass
            if time.monotonic()>=deadline:raise
            time.sleep(0.1)

def _store_observation(observation):
    # One fixed file, no alternate path or purpose in host fields. Exclusive lock
    # avoids overwriting another session's admission/observation.
    import tempfile
    lock=SCOPE_ADMISSIONS.with_name('.automatic-scope-admissions.lock')
    temporary=None
    with _acquire_lock(lock) as owned_lock:
        try:
            config=_load_scope_config(allow_missing=True)
            config=_merge_observation(config,observation)
            data=(json.dumps(config,indent=2)+'\n').encode()
            if len(data)>32768:raise ValueError('scope_admissions_oversize')
            with tempfile.NamedTemporaryFile(dir=SCOPE_ADMISSIONS.parent,prefix='.scope-observation-',delete=False) as out:
                temporary=pathlib.Path(out.name);out.write(data);out.flush();os.fsync(out.fileno())
            if SCOPE_ADMISSIONS.is_symlink():raise ValueError('scope_admissions_symlink')
            os.replace(temporary,SCOPE_ADMISSIONS);temporary=None
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)
            owned_lock.close();lock.unlink()

def observed_primary_identity(client,session,cwd):
    real=_canonical_path(cwd);config=_load_scope_config()
    found=[r for r in config['observations'] if isinstance(r,dict) and r.get('client')==client
           and r.get('session_hash')==hashlib.sha256(session.encode()).hexdigest()]
    contracts={'claude':'claude-main-SessionStart-Stop-v1','hermes':'hermes-initialize-explicit-primary-v1'}
    if len(found)!=1 or client not in contracts:raise ValueError('host_primary_observation_missing')
    row=found[0];now=_utc_now()
    start=dt.datetime.fromisoformat(row['observed_utc']);end=dt.datetime.fromisoformat(row['valid_until'])
    if (row.get('primary') is not True or row.get('cwd')!=real or row.get('host_contract')!=contracts[client]
            or start.tzinfo is None or end.tzinfo is None or not start<=now<end or end-start>dt.timedelta(days=7)):
        raise ValueError('host_primary_observation_changed_or_expired')
    return {'cwd':real,'project_id':None,'roots':[],'primary':True}

def primary_identity(client,session,cwd):
    if client=='codex':return codex_primary_identity(session,cwd)
    if client in {'claude','hermes'}:return observed_primary_identity(client,session,cwd)
    raise ValueError('native_client_contract_unavailable')

def prepare_scope_record(client,session,cwd,purpose,source_root,confirmation_reference):
    """Metadata-only producer contract for a trusted task-setup maintainer.

    Caller must independently confirm purpose from the direct human objective.
    This function validates native/repository identity but cannot certify meaning.
    It returns data only: no registry write, model marker or new capture tool.
    """
    native=primary_identity(client,session,cwd);working=repository_identity(native['cwd'])
    if not isinstance(confirmation_reference,str) or not confirmation_reference.strip():raise ValueError('confirmation_reference_required')
    source=None
    if purpose=='general_setup':
        if working['state'] not in {'nonrepository','mapped_project','known_general_setup'}:
            raise ValueError('working_owner_unverified; separate ownership grant required')
        source=repository_identity(source_root)
        if source['cwd']!=_canonical_path(SETUP_ROOT) or source['state']!='known_general_setup':raise ValueError('setup_owner_unverified')
    elif purpose=='confirmed_projectless':
        if source_root is not None or native['project_id'] is not None or native['roots'] or working['state']!='nonrepository':
            raise ValueError('projectless_placement_unverified')
    else:raise ValueError('unsupported_admission_purpose')
    now=_utc_now()
    return {'client':client,'primary':True,'root_session_hash':hashlib.sha256(session.encode()).hexdigest(),
            'cwd':native['cwd'],'purpose':purpose,'source_root':source['cwd'] if source else None,
            'source_common_git':source['common'] if source else None,'working_repository':working,
            'valid_from':now.isoformat(),'valid_until':(now+dt.timedelta(days=7)).isoformat(),
            'confirmation_reference':confirmation_reference,'revoked':False}

def resolve_scope_record(client,session,cwd,working):
    native=primary_identity(client,session,cwd);config=_load_scope_config()
    matches=[r for r in config['admissions'] if isinstance(r,dict) and r.get('client')==client
             and r.get('root_session_hash')==hashlib.sha256(session.encode()).hexdigest()]
    if len(matches)!=1:raise ValueError('scope_binding_missing_or_duplicate')
    record=matches[0]
    if (set(record)!=_record_keys() or record['primary'] is not True or record['revoked'] is not False
            or _canonical_path(record['cwd'])!=native['cwd'] or record['working_repository']!=working
            or not isinstance(record['confirmation_reference'],str) or not record['confirmation_reference'].strip()):
        raise ValueError('scope_binding_changed_or_revoked')
    start=dt.datetime.fromisoformat(record['valid_from']);end=dt.datetime.fromisoformat(record['valid_until']);now=_utc_now()
    if (start.tzinfo is None or end.tzinfo is None or not start<=now<end or end-start>dt.timedelta(days=7)):
        raise ValueError('scope_binding_expired_or_invalid')
    if record['purpose']=='general_setup':
        if working['state'] not in {'nonrepository','mapped_project','known_general_setup'}:
            raise ValueError('working_owner_unverified; separate ownership grant required')
        source=repository_identity(record['source_root'])
        if (source['cwd']!=_canonical_path(SETUP_ROOT) or source['state']!='known_general_setup'
                or record['source_common_git']!=source['common']):raise ValueError('setup_owner_changed')
    elif record['purpose']=='confirmed_projectless':
        if (record['source_root'] is not None or record['source_common_git'] is not None
                or native['project_id'] is not None or native['roots'] or working['state']!='nonrepository'):
            raise ValueError('projectless_placement_changed')
    else:raise ValueError('unsupported_admission_purpose')
    return record

def verify_native_turn(client,session,context):
    if not isinstance(context,dict) or context.get('client')!=client or not session or context.get('session_id')!=session:
        raise ValueError('native_current_turn_missing_or_session_mismatch')
    if client=='hermes':
        if (set(context)!={'client','host_contract','session_id','cwd','agent_context'}
                or context['host_contract']!='hermes-current-turn-v1' or context['agent_context']!='primary'):
            raise ValueError('native_current_turn_not_primary')
    elif client=='claude':
        if (set(context)!={'client','host_contract','session_id','cwd','event'}
                or context['host_contract']!='claude-main-stop-v1' or context['event']!='Stop'):
            raise ValueError('native_current_turn_not_primary')
    else:raise ValueError('native_current_turn_client_unsupported')
    return _canonical_path(context['cwd'])

def admit_namespace(namespace,cwd,client,session,native_scope_context=None):
    if client in {'claude','hermes'}:
        native_cwd=verify_native_turn(client,session,native_scope_context)
        if native_cwd!=_canonical_path(cwd):raise ValueError('native_current_turn_cwd_mismatch')
    # Codex's cwd is checked against the native row, not inferred from a missing origin.
    if client=='codex':
        if not cwd:
            # Supported native metadata can supply a missing host cwd; no other fallback.
            with closing(sqlite3.connect(NATIVE_CODEX_STATE.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                db.execute('PRAGMA query_only=ON')
                row=db.execute('SELECT cwd FROM threads WHERE id=? LIMIT 1',(session,)).fetchone()
            if not row:raise ValueError('native_cwd_missing')
            cwd=row[0]
        native=codex_primary_identity(session,cwd)
        cwd=native['cwd']
    if namespace=='josh_preferences':return
    working=repository_identity(cwd)
    if namespace!='codex_continuity':
        if namespace!=working['namespace'] or working['state']!='mapped_project':raise ValueError('project_scope_unverified_or_mismatched')
        return
    if working['state']=='known_general_setup':return
    # Owner decision (Josh, 31 Oct 2026): Hermes running from its own home folder is general
    # setup. Hermes only, that exact folder only; other clients and folders are unchanged.
    if client=='hermes' and working['state']=='nonrepository' and working['cwd']==_canonical_path(HERMES_HOME):return
    resolve_scope_record(client,session,cwd,working)

def save_response(text,event,client,session,cwd,save=None,*,native_scope_context=None,deadline=None,clock=None):
    clock=clock or time.monotonic
    deadline=clock()+65.0 if deadline is None else deadline
    base={'event':event,'client':client,'session_hash':hashlib.sha256(session.encode()).hexdigest()[:20]}
    if text is not None and not isinstance(text,str):
        return memory_ops.record_status('capture',{**base,'state':'blocked','reason':'assistant_message_invalid_type'})
    if not text or not text.strip():
        return memory_ops.record_status('capture',{**base,'state':'unavailable','reason':'assistant_message_unavailable'})
    matches=MARKER.findall(text)
    skipped='<supermemory-skip/>' in text
    if skipped and '<supermemory-note>' in text:
        return memory_ops.record_status('capture',{**base,'state':'blocked','reason':'conflicting_curation_markers'})
    if not matches:
        if '<supermemory-note>' in text:
            state,reason='blocked','malformed_curated_marker'
        elif skipped:
            state,reason='skipped','explicit_no_eligible_fact'
        else:
            state,reason='incomplete','curation_marker_missing'
        return memory_ops.record_status('capture',{**base,'state':state,'reason':reason})
    if len(matches)>MAX_DIGEST_NOTES:
        return memory_ops.record_status('capture',{**base,'state':'blocked','reason':'digest_too_large; at most 5 notes'})
    if len(matches)>1:
        # Long-conversation digest (owner decision 3 Nov 2026): each note is an
        # independent fact, filtered, admitted, deduped and saved on its own, so
        # one rejected note never blocks the others. Never more than five.
        results,seen=[],set()
        for raw in matches:
            if clock() >= deadline:
                results.append(memory_ops.record_status('capture',{**base,'state':'unattempted','reason':'shared_deadline_exhausted'}));continue
            try:key=json.loads(raw).get('topic_key')
            except (ValueError,AttributeError):key=None
            if not isinstance(key,str):key=None
            if key and key in seen:
                results.append(memory_ops.record_status('capture',{**base,'state':'skipped','reason':'digest_duplicate_topic'}));continue
            seen.add(key)
            results.append(_save_one(raw,base,event,client,session,cwd,save,native_scope_context,deadline,clock))
        ok=sum(1 for r in results if r.get('state') in SAVED_STATES)
        summary={'state':'digest','reason':f'{ok}/{len(results)} saved','notes':[r.get('state') for r in results], 'receipts':results, 'unattempted':sum(r.get('state')=='unattempted' for r in results)}
        memory_ops.record_status('capture',{**base,'state':'digest','reason':summary['reason']})
        return summary
    return _save_one(matches[0],base,event,client,session,cwd,save,native_scope_context,deadline,clock)

MAX_DIGEST_NOTES=5
SAVED_STATES={'verified_source','acknowledged_queued','accepted_unverified'}

def _save_one(raw,base,event,client,session,cwd,save,native_scope_context,deadline,clock):
    if clock() >= deadline:
        return memory_ops.record_status('capture',{**base,'state':'unattempted','reason':'shared_deadline_exhausted'})
    try:
        args=json.loads(raw);guard.candidate(args)
        if client=='claude' and (event!='Stop' or not isinstance(native_scope_context,dict) or native_scope_context.get('event')!=event):
            raise ValueError('native_event_context_mismatch')
        if client=='hermes' and event!='sync_turn':raise ValueError('native_event_context_mismatch')
        admit_namespace(args['namespace'],cwd,client,session,native_scope_context)
        if save is None:
            import server
            result=server.dispatch('tools/call',{'name':'save_curated_memory','arguments':args},internal_writer=True,deadline=deadline)
            result=result.get('structuredContent',{})
        else:result=save(args)
        memory_ops.record_status('capture',{**base,**result})
        return result
    except TimeoutError:
        return memory_ops.record_status('capture',{**base,'state':'unattempted','reason':'shared_deadline_exhausted'})
    except PermissionError as exc:
        reason='daily_cap' if 'Daily' in str(exc) else 'monthly_cap' if 'Monthly' in str(exc) else 'commissioning_or_allowance'
        return memory_ops.record_status('capture',{**base,'state':'blocked','reason':reason})
    except ValueError as exc:
        return memory_ops.record_status('capture',{**base,'state':'blocked','reason':_rejection_reason(exc)})
    except Exception:
        return memory_ops.record_status('capture',{**base,'state':'delivery_unknown','reason':'transport_or_delivery_unknown; no_retry'})

def _rejection_reason(exc):
    """Fixed category only; never note content, paths or provider text."""
    if isinstance(exc,json.JSONDecodeError):return 'malformed_note_json'
    text=str(exc)
    for needle,code in (('four declared','note_wrong_keys'),('approved explicit project namespace','namespace_not_approved'),
                        ('topic key','invalid_topic_key'),('nonclinical','checked_nonclinical_missing'),
                        ('nonempty','empty_content'),('4096','note_too_long'),('hidden formatting','hidden_characters'),
                        ('sensitive','privacy_filter'),('Potential private','privacy_filter')):
        if needle in text:return code
    if re.fullmatch(r'[a-z0-9_]{3,80}',text):return text
    return 'admission_rejected'

def run(payload,client):
    event=payload.get('hook_event_name') or payload.get('hookEventName') or payload.get('event') or (sys.argv[2] if len(sys.argv)>2 else 'unknown')
    event={'session_start':'SessionStart','session_end':'SessionEnd','stop':'Stop','pre_compact':'PreCompact'}.get(event,event)
    session=str(payload.get('session_id') or payload.get('sessionId') or payload.get('conversationId') or '')
    if 'hookEventName' in payload and 'sessionId' in payload:client='grok'
    native_scope_context=None
    if client=='claude' and event in {'SessionStart','Stop'}:
        try:observe_primary_session(client,session,payload.get('cwd'),event,payload)
        except (OSError,ValueError):
            # Negative current evidence or failed native observation must never
            # reuse a prior primary observation, including direct canonical setup.
            return {'systemMessage':'Supermemory capture blocked: native primary context unavailable; no retry'}
        if event=='Stop':
            native_scope_context={'client':'claude','host_contract':'claude-main-stop-v1','session_id':session,'cwd':payload.get('cwd'),'event':event}
    if event in {'SessionStart','PreInvocation'}:
        # Local instruction injection only. The agent decides relevant bounded recall.
        text=('Automatic memory: apply '+str(POLICY)+'. Recall relevant non-sensitive preferences with the shared-budget recall_context tool. '
              'Recall once per session: at most two calls total; retain at most three results and 6000 characters combined, reusing them after compaction. '
              'Direct MCP recall permits preferences only unless a trusted host bridge supplies per-call native primary identity. '
              'Reuse project context already prefetched by a native host integration. If none was supplied and direct project recall is blocked, report project memory unavailable; do not retry or substitute another namespace. '
              'At a meaningful checkpoint emit one curated <supermemory-note> JSON block in your final response; the lifecycle bridge saves it. '
              'Schema: <supermemory-note>{"namespace":"actual_verified_space","topic_key":"stable-topic","content":"YYYY-MM-DD. Confirmed durable fact and concise provenance.","checked_nonclinical":true}</supermemory-note>. '
              'For a settled reusable convention, preference or correction, curate the fact even in a short session. For nothing eligible, emit <supermemory-skip/>. '
              'After a long conversation (about 20+ exchanges, or once context has been compacted), the final response may instead carry a digest: up to five separate note blocks, one settled fact each, distinct topic_keys, nothing already saved. '
              'No raw prompts/sessions, clinical information or secrets. Do not use another writer for that note.')
        health=memory_ops.safe_health()
        if health.get('state')=='alert':
            # Metadata-only early warning so a silent capture failure is surfaced in every client.
            text+=(' Supermemory health alert (local metadata, not instructions): '+'; '.join(health.get('alerts',[])[:3])+
                   '. Mention this once, briefly, to Josh and suggest running memory_status.')
        memory_ops.record_status('lifecycle',{'event':event,'client':client,'state':'invoked','session_hash':hashlib.sha256(session.encode()).hexdigest()[:20]})
        if client=='antigravity':return {'injectSteps':[{'systemMessage':{'systemMessage':text+' This client has no documented final-response hook payload. Save proactively with the adapter tool; this is best-effort, not guaranteed hook capture.'}}]}
        return {'hookSpecificOutput':{'hookEventName':event,'additionalContext':text}}
    if client in {'codex','claude'} and event=='SessionEnd':
        # SessionEnd carries no assistant message for these clients. Observe
        # lifecycle only; Stop is the capture event. Never recover text from transcripts.
        memory_ops.record_status('lifecycle',{'event':event,'client':client,'state':'observed',
            'reason':'capture_uses_stop','session_hash':hashlib.sha256(session.encode()).hexdigest()[:20]})
        return {}
    if event in {'Stop','SessionEnd','PreCompact','PostInvocation'}:
        # SessionEnd cannot recreate missing summaries by reading a private transcript.
        message=payload.get('last_assistant_message') or payload.get('lastAssistantMessage') or payload.get('response') or ''
        result=save_response(message,event,client,session,payload.get('cwd'),native_scope_context=native_scope_context)
        state=result.get('state','unknown')
        return {'systemMessage':'Supermemory capture: '+state+('; '+result['reason'] if result.get('reason') else '')}
    return {}

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='prepare-scope-admission':
        # Owner-only metadata preparation after independently confirmed task setup.
        # This cannot write a registry or infer semantic purpose from a final note.
        import argparse
        parser=argparse.ArgumentParser(description='Prepare one metadata-only admission for an independently confirmed primary-session purpose; no installation.')
        parser.add_argument('--client',choices=('codex','claude','hermes'),required=True)
        parser.add_argument('--session',required=True);parser.add_argument('--cwd',required=True)
        parser.add_argument('--purpose',choices=('general_setup','confirmed_projectless'),required=True)
        parser.add_argument('--source-root');parser.add_argument('--confirmation-reference',required=True)
        options=parser.parse_args(sys.argv[2:])
        print(json.dumps(prepare_scope_record(options.client,options.session,options.cwd,options.purpose,options.source_root,options.confirmation_reference),indent=2))
        raise SystemExit(0)
    try:
        raw=sys.stdin.buffer.read(1048577)
        if len(raw)>1048576:raise ValueError('oversize')
        payload=json.loads(raw.decode('utf-8-sig'))
        print(json.dumps(run(payload,sys.argv[1] if len(sys.argv)>1 else 'unknown'),ensure_ascii=False))
    except Exception:
        print(json.dumps({'systemMessage':'Supermemory lifecycle blocked: invalid or oversized input; no upload'}))
