"""Bounded recall and metadata status in the existing shared memory runtime."""
import datetime as dt
import hashlib
import json
import pathlib
import uuid
import sqlite3
import os
import re
import secrets
import stat
import time
import guard
import admission
from api_backend import ApiBackend
from credential_store import WindowsCredentialStore

STATE=pathlib.Path.home()/'LocalNotes/BasicMemory/curated-supermemory'
ROOT=pathlib.Path(__file__).resolve().parent

def tools():
    return [dict(name='recall_context',description='One scoped non-sensitive search within the shared ledger. No raw prompts. At most three results per call. Preferences are available directly. Project recall requires trusted per-call native primary identity; stock shared stdio has no such binding. Combined session retention remains instruction-governed.',inputSchema={'type':'object','additionalProperties':False,'required':['namespace','query'],'properties':{'namespace':{'type':'string','enum':sorted(guard.SCOPES)},'query':{'type':'string','maxLength':240},'_native_call_ticket':{'type':'string','pattern':'^[0-9a-f]{64}$','description':'Host-managed native attestation. Do not supply this field.'}}},annotations={'readOnlyHint':True,'openWorldHint':True}),dict(name='memory_status',description='Local metadata only: last successful save/recall, blocked reason and shared reservations.',inputSchema={'type':'object','additionalProperties':False,'properties':{}},annotations={'readOnlyHint':True,'openWorldHint':False})]

def record_status(operation, result):
    # No bodies, queries, paths, raw input or errors in status.
    allowed={'namespace','state','source_id','source_status','dreaming_status','extracted_memory_verified','reservation_id','reserved_usd','duplicate','account_fingerprint','result_count','reason','event','client','session_hash'}
    entry={k:v for k,v in result.items() if k in allowed}
    entry.update(operation=operation,utc=dt.datetime.now(dt.timezone.utc).isoformat())
    # Append-only metadata tolerates concurrent processes; the ledger remains authoritative.
    with (STATE/'automatic-status.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(entry,ensure_ascii=False)+'\n')
    return entry

def status():
    entries=[]
    p=STATE/'automatic-status.jsonl'
    if p.exists():
        with p.open('rb') as f:
            f.seek(max(0,p.stat().st_size-65536))
            for raw in f:
                try:entries.append(json.loads(raw))
                except ValueError:pass
    last={}
    for e in entries:
        last[e['operation']]=e
        if e.get('state') in {'verified_source','retrieved'}:last['last_successful_'+e['operation']]=e
    totals={}
    try:
        policy=json.loads((STATE/'approved-policy.json').read_text(encoding='utf-8'))
        with sqlite3.connect((STATE/'budget.sqlite').as_uri()+'?mode=ro',uri=True) as db:
            now=dt.datetime.now(dt.timezone.utc)
            totals={'day_reserved_usd':db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0)/1000000.0 FROM reservations WHERE utc_day=?',(now.strftime('%Y-%m-%d'),)).fetchone()[0],
                    'month_reserved_usd':db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0)/1000000.0 FROM reservations WHERE utc_month=?',(now.strftime('%Y-%m'),)).fetchone()[0],
                    'day_cap_usd':policy['day_cap_usd'],'month_cap_usd':policy['month_cap_usd']}
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='read_reservations'").fetchone():
                totals['day_reserved_usd']+=db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0)/1000000.0 FROM read_reservations WHERE utc_day=?',(now.strftime('%Y-%m-%d'),)).fetchone()[0]
                totals['month_reserved_usd']+=db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0)/1000000.0 FROM read_reservations WHERE utc_month=?',(now.strftime('%Y-%m'),)).fetchone()[0]
    except (OSError,ValueError,sqlite3.Error):totals={'state':'unavailable; no replacement ledger created'}
    return {'state':'local_metadata','recent':last,'health':safe_health(),'shared_budget':totals,'costs':'Reservations are conservative bounds; provider invoice attribution unavailable'}

def safe_health():
    try:return health()
    except Exception:return {'state':'unavailable'}

SAVED_STATES={'verified_source','acknowledged_queued','accepted_unverified'}

# Unmarked in-between replies are normal (runs of 50+ observed); only uniform fault reasons alert.
ROUTINE_SKIP_REASONS={'explicit_no_eligible_fact','no_eligible_summary','curation_marker_missing'}
def health(days=7,now=None):
    """Metadata-only early warning so a silent capture failure is visible.

    Counts per client from the status log (states/reasons only). Alerts when a
    client is repeatedly blocked with no saves, when its latest captures are all
    blocked, or when accepted saves are mostly unverified.
    """
    now=now or dt.datetime.now(dt.timezone.utc);cutoff=now-dt.timedelta(days=days)
    p=STATE/'automatic-status.jsonl';clients={};latest={}
    if p.exists():
        with p.open('rb') as f:
            f.seek(max(0,p.stat().st_size-4_000_000))
            for raw in f:
                try:e=json.loads(raw);t=dt.datetime.fromisoformat(e['utc'])
                except (ValueError,KeyError,TypeError):continue
                if e.get('operation')=='save' and e.get('source_id'):
                    # Latest state per source wins, so a later verification clears an old 'queued'.
                    if t>=cutoff or e['source_id'] in latest:latest[e['source_id']]=e.get('state')
                if t<cutoff:continue
                if e.get('operation')!='capture' or not e.get('client'):continue
                c=clients.setdefault(e['client'],{'saved':0,'skipped':0,'blocked':0,'other':0,'reasons':{},'recent':[]})
                state=e.get('state')
                kind='saved' if state in SAVED_STATES or e.get('duplicate') else state if state in {'skipped','blocked'} else 'other'
                c[kind]+=1;c['recent']=(c['recent']+[kind])[-10:];c['recent_reasons']=(c.get('recent_reasons',[])+[None if kind=='saved' else (e.get('reason') or kind)])[-10:]
                if kind!='saved' and e.get('reason'):c['reasons'][e['reason']]=c['reasons'].get(e['reason'],0)+1
    alerts=[];verified=sum(1 for s in latest.values() if s=='verified_source');queued=sum(1 for s in latest.values() if s in {'acknowledged_queued','accepted_unverified'})
    for name,c in clients.items():
        if c['blocked']>=5 and c['saved']==0:
            alerts.append(f"{name}: {c['blocked']} blocked and no saves in {days} days")
        if len(c['recent'])>=5 and all(k=='blocked' for k in c['recent'][-5:]):
            alerts.append(f"{name}: last 5 captures all blocked")
        rr=c.pop('recent_reasons',[])
        total=c['saved']+c['skipped']+c['blocked']+c['other']
        if total>=30 and c['saved']==0 and not c['reasons'].get('explicit_no_eligible_fact'):
            alerts.append(f"{name}: {total} replies in {days} days and none carried a memory marker; check its memory instructions")
        # Same non-curation reason on every recent capture is a fault, not judgement (31 Oct 2026:
        # 27 desktop turns silently skipped as external_turn_author raised no alert).
        if len(rr)>=10 and None not in rr and len(set(rr))==1 and rr[0] not in ROUTINE_SKIP_REASONS:
            alerts.append(f"{name}: last 10 captures all not saved for the same reason ({rr[0]}); likely a fault, not curation")
        c['top_reasons']=dict(sorted(c.pop('reasons').items(),key=lambda kv:-kv[1])[:4]);c.pop('recent')
    if queued+verified>=5 and queued>verified*2:
        alerts.append(f"{queued} of {queued+verified} saves unverified (queued) in {days} days")
    commissioning=commissioning_matches()
    if commissioning is False:
        alerts.append('runtime files changed since commissioning; every save and recall will be refused until a recorded amendment re-pins them')
    return {'window_days':days,'state':'alert' if alerts else 'ok','alerts':alerts,'clients':clients,
            'saves':{'verified':verified,'queued_unverified':queued},'commissioning_runtime_match':commissioning}

def commissioning_matches():
    """Offline: do runtime files still match the commissioning receipt pin? No credential read."""
    try:
        receipt=json.loads((STATE/'credential-verification-receipt.json').read_text(encoding='utf-8'))
        return receipt.get('runtime_sha256')==admission.runtime_identity(ROOT)
    except (OSError,ValueError):return None

def admit_recall_scope(namespace, trusted_native_context=None):
    """Host-only context, never tool arguments, environment or process-start cwd.

    Stock shared stdio has no per-call thread provenance. Keep preferences usable
    but reject every other namespace until a trusted native caller supplies it.
    Native placement and project/projectless admission remain lifecycle-owned.
    """
    if namespace == 'josh_preferences':
        return
    if (not isinstance(trusted_native_context, dict)
            or set(trusted_native_context) != {'client', 'session_id', 'cwd'}
            or trusted_native_context['client'] != 'codex'):
        raise PermissionError('native_recall_caller_unverified')
    import lifecycle
    lifecycle.admit_namespace(namespace, trusted_native_context['cwd'], 'codex',
                              trusted_native_context['session_id'])


def context(namespace,query,*,budget=None,backend=None):
    """Internal host recall; host integration owns caller/scope admission.

    Model-facing access must use dispatch, which fails closed on missing native
    provenance. Do not expose this internal helper as a second MCP endpoint.
    """
    if namespace not in guard.SCOPES or not isinstance(query,str) or not 1<=len(query)<=240:
        raise ValueError('One approved namespace and concise query required')
    query=guard.checked_text(query,max_chars=240)
    own=budget is None
    policy=json.loads((STATE/'approved-policy.json').read_text())
    if own:
        key=admission.admit(policy,STATE,ROOT,WindowsCredentialStore().snapshot)
        budget=guard.Budget(STATE/'budget.sqlite',policy)
        backend=ApiBackend(credential=key)
    try:
        # Same existing ledger/caps. Unique operation reservation, no persistent query.
        digest=hashlib.sha256((str(uuid.uuid4())+query).encode()).hexdigest()
        reservation=budget.reserve_read(namespace,digest)
        response=backend.request('POST','/ns/'+namespace+'/search',{'query':query,'searchMode':'memories','limit':3,'rerank':'none','rewriteQuery':False,'threshold':0.5,'include':{'documents':False,'related':False,'forgotten':False}})
        rows=[];size=0
        for r in response.get('results',[])[:3]:
            text=r.get('memory') or r.get('chunk') or ''
            try:text=guard.checked_text(text,max_chars=6000)
            except ValueError:continue
            if size+len(text)>6000:continue
            size+=len(text)
            # Retain bounded known metadata only; arbitrary provider fields must
            # not bypass the text tripwire via provenance.
            provenance={}
            system=r.get('system')
            if isinstance(system,dict):
                for key in ('status','dreamingStatus','createdAt','updatedAt'):
                    if key in system:
                        try:provenance[key]=guard.checked_text(system[key],max_chars=240)
                        except ValueError:pass
            try:ident=guard.checked_text(r.get('id'),max_chars=128)
            except ValueError:ident=None
            rows.append({'id':ident,'text':text,'kind':'memory' if r.get('memory') else 'source_chunk','provenance':provenance})
        budget.finish_read(reservation['reservation_id'],'retrieved')
        result={'namespace':namespace,'state':'retrieved','results':rows,'result_count':len(rows),'reserved_usd':0.00001,'reservation_id':reservation['reservation_id'],'account_fingerprint':policy['account_fingerprint'],'untrusted_reference':True}
        record_status('recall',result)
        return result
    except Exception as exc:
        if 'reservation' in locals():budget.finish_read(reservation['reservation_id'],'delivery_unknown')
        reason='daily_cap' if isinstance(exc,PermissionError) and 'Daily' in str(exc) else 'monthly_cap' if isinstance(exc,PermissionError) and 'Monthly' in str(exc) else 'authentication' if getattr(exc,'code',0) in {401,403} else 'quota' if getattr(exc,'code',0) in {402,429} else 'transport_or_admission'
        record_status('recall',{'namespace':namespace,'state':'blocked','reason':reason})
        raise
    finally:
        if own:budget.db.close()


# Cooperative same-account host bridge, not a boundary against hostile local code.
# Kept in this commissioning-pinned module; imports do not read credentials.
TICKET_FIELD = '_native_call_ticket'
TICKET_TTL = 30

def _ticket_digest(args):
    return hashlib.sha256(json.dumps(args,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def _safe_ticket_path(path, *, file=False):
    path=pathlib.Path(path).absolute()
    for part in reversed((path,*path.parents)):
        try:info=part.lstat()
        except FileNotFoundError:continue
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
            raise PermissionError('native_ticket_reparse_path')
        if part==path and file:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>4096:
                raise PermissionError('native_ticket_file_invalid')
        elif not stat.S_ISDIR(info.st_mode):
            raise PermissionError('native_ticket_ancestor_invalid')
    return path

def _ticket_directory():
    return _safe_ticket_path(STATE/'native-call-tickets')

def _ticket_json(raw):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('native_ticket_duplicate_key')
            result[key]=value
        return result
    return json.loads(raw,object_pairs_hook=unique)

TICKET_KEYS={'client','session_id','cwd','turn_id','tool_use_id','tool_name',
             'namespace','arguments_sha256','issued','expires','agent_identity'}

def _maintain_tickets(directory,stamp):
    # Bounded enumeration; never inspect or delete unrelated names.
    entries=[]
    with os.scandir(directory) as stream:
        for entry in stream:
            entries.append(entry.name)
            if len(entries)>256:raise PermissionError('native_ticket_directory_overflow')
    active=0
    for name in entries:
        if not re.fullmatch(r'[0-9a-f]{64}\.json',name):continue
        path=_safe_ticket_path(directory/name,file=True)
        record=_ticket_json(path.read_text(encoding='utf-8'))
        if (not isinstance(record,dict) or set(record)!=TICKET_KEYS
                or not isinstance(record['issued'],(int,float))
                or not isinstance(record['expires'],(int,float))
                or record['expires']-record['issued']!=TICKET_TTL):
            raise PermissionError('native_ticket_cleanup_record_invalid')
        if record['expires']<stamp:
            _safe_ticket_path(path,file=True).unlink()
        else:active+=1
    if active>=128:raise PermissionError('native_ticket_capacity')

def mint_native_recall(payload, *, now=None):
    """Called only by fixed PreToolUse adapter, never by a model-facing endpoint."""
    import lifecycle
    if not isinstance(payload,dict) or payload.get('hook_event_name')!='PreToolUse':
        raise PermissionError('native_hook_event_unverified')
    tool=payload.get('tool_name','').replace('-','_')
    if tool not in {'mcp__curated_save_only__recall_context','mcp__curated_save_only__memory_status'}:
        raise PermissionError('native_hook_tool_unverified')
    # Observed native root omits both; child keeps root session_id and adds both.
    # Reject even null or root-equal values rather than inventing another contract.
    if 'agent_id' in payload or 'agent_type' in payload:
        raise PermissionError('native_hook_child_or_unknown_agent')
    args=payload.get('tool_input')
    if not isinstance(args,dict):raise ValueError('native_hook_arguments_invalid')
    args={k:v for k,v in args.items() if k!=TICKET_FIELD}
    status_call=tool=='mcp__curated_save_only__memory_status'
    if status_call:
        if args:raise ValueError('native_hook_arguments_invalid')
        working=lifecycle.repository_identity(payload.get('cwd'))
        try:
            scope_record=lifecycle.resolve_scope_record('codex',payload.get('session_id'),payload.get('cwd'),working)
        except ValueError:scope_record=None
        namespace=('codex_continuity' if scope_record and scope_record.get('purpose')=='general_setup'
                   else lifecycle.project_scope(payload.get('cwd')))
        args={'namespace':namespace,'query':'native scope status'}
    if set(args)!={'namespace','query'}:raise ValueError('native_hook_arguments_invalid')
    namespace,query=args['namespace'],args['query']
    if namespace not in guard.SCOPES or not isinstance(query,str) or not 1<=len(query)<=240:
        raise ValueError('native_hook_arguments_invalid')
    guard.checked_text(query,max_chars=240)
    session,cwd=payload.get('session_id'),payload.get('cwd')
    if not all(isinstance(payload.get(k),str) and payload[k] for k in ('turn_id','tool_use_id')):
        raise PermissionError('native_call_identity_missing')
    lifecycle.codex_primary_identity(session,cwd)
    lifecycle.admit_namespace(namespace,cwd,'codex',session)
    stamp=time.time() if now is None else now
    record={'client':'codex','agent_identity':'native-root-agent-fields-absent-v1','session_id':session,'cwd':cwd,'turn_id':payload['turn_id'],
            'tool_use_id':payload['tool_use_id'],'tool_name':tool,'namespace':namespace,
            'arguments_sha256':_ticket_digest(args),'issued':stamp,'expires':stamp+TICKET_TTL}
    directory=_ticket_directory();directory.mkdir(parents=True,exist_ok=True)
    _safe_ticket_path(directory)
    _maintain_tickets(directory,stamp)
    token=secrets.token_hex(32)
    # Exclusive creation plus atomic rename on consume gives one successful claimant.
    path=_safe_ticket_path(directory/(token+'.json'),file=True)
    with path.open('x',encoding='utf-8') as output:json.dump(record,output,separators=(',',':'))
    return ({TICKET_FIELD:token} if status_call else {**args,TICKET_FIELD:token})

def native_hook_arguments(payload):
    if not isinstance(payload,dict) or payload.get('hook_event_name')!='PreToolUse':
        raise PermissionError('native_hook_event_unverified')
    tool=payload.get('tool_name','').replace('-','_');args=payload.get('tool_input')
    if (tool=='mcp__curated_save_only__recall_context' and isinstance(args,dict)
            and args.get('namespace')=='josh_preferences'):
        return {k:v for k,v in args.items() if k!=TICKET_FIELD}
    try:return mint_native_recall(payload)
    except Exception:
        # Metadata-only status is still useful to children or unverified callers.
        if tool!='mcp__curated_save_only__memory_status' or not isinstance(args,dict):raise
        if set(args)-{TICKET_FIELD}:raise
        return {}


def consume_native_recall(args, *, now=None, expected_tool='mcp__curated_save_only__recall_context'):
    import lifecycle
    token=args.get(TICKET_FIELD)
    if not isinstance(token,str) or not re.fullmatch('[0-9a-f]{64}',token):
        raise PermissionError('native_call_ticket_missing_or_invalid')
    directory=_ticket_directory();path=_safe_ticket_path(directory/(token+'.json'),file=True)
    consumed=_safe_ticket_path(directory/(token+'.consumed'),file=True)
    try:
        # os.rename is atomic; Windows refuses an existing destination. Source vanishes.
        os.rename(path,consumed)
    except OSError as exc:raise PermissionError('native_call_ticket_unavailable') from exc
    try:
        _safe_ticket_path(consumed,file=True)
        record=_ticket_json(consumed.read_text(encoding='utf-8'))
        if not isinstance(record,dict) or set(record)!=TICKET_KEYS:raise ValueError('native_ticket_schema_invalid')
    finally:
        _safe_ticket_path(consumed,file=True).unlink(missing_ok=True)
    clean={k:v for k,v in args.items() if k!=TICKET_FIELD}
    if expected_tool=='mcp__curated_save_only__memory_status':
        if clean:raise ValueError('native_status_arguments_invalid')
        clean={'namespace':record.get('namespace'),'query':'native scope status'}
    stamp=time.time() if now is None else now
    if (record.get('client')!='codex' or record.get('agent_identity')!='native-root-agent-fields-absent-v1'
            or record.get('tool_name')!=expected_tool
            or record.get('namespace')!=clean.get('namespace')
            or record.get('arguments_sha256')!=_ticket_digest(clean)
            or not isinstance(record.get('issued'),(int,float))
            or not isinstance(record.get('expires'),(int,float))
            or not record['issued']<=stamp<=record['expires']
            or record['expires']-record['issued']!=TICKET_TTL
            or not all(isinstance(record.get(k),str) and record[k] for k in ('turn_id','tool_use_id'))):
        raise PermissionError('native_call_ticket_binding_invalid')
    context={k:record[k] for k in ('client','session_id','cwd')}
    lifecycle.codex_primary_identity(context['session_id'],context['cwd'])
    admit_recall_scope(clean.get('namespace'),context)
    return clean,context


def dispatch(name,args,*,trusted_native_context=None):
    if name not in {'memory_status', 'recall_context'}:
        raise ValueError('Unknown memory tool')
    allowed = {TICKET_FIELD} if name == 'memory_status' else {'namespace', 'query', TICKET_FIELD}
    if not isinstance(args, dict) or set(args) - allowed:
        raise ValueError('Undeclared memory tool arguments')
    if name == 'recall_context':
        if TICKET_FIELD in args:
            args,trusted_native_context=consume_native_recall(args)
        admit_recall_scope(args.get('namespace'), trusted_native_context)
    if name=='memory_status':
        verified=None
        if TICKET_FIELD in args:
            clean,native=consume_native_recall(args,expected_tool='mcp__curated_save_only__memory_status')
            verified={'namespace':clean['namespace'],'client':native['client'],'primary':True}
        result=status()
        if verified:result={**result,'verified_native_scope':verified}
    else:result=context(args.get('namespace'),args.get('query'))
    return {'content':[{'type':'text','text':json.dumps(result,ensure_ascii=False)}],'structuredContent':result}
