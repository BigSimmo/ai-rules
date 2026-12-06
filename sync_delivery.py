"""Private managed delivery. No providers; cooperating lock plus expected-byte recovery."""
from pathlib import Path
import argparse, contextlib, hashlib, json, os, stat, subprocess, tempfile, time

DERIVED_RULES = {'core': 'core.md', 'detail': 'working-rules.md',
                 'curated': 'curated-supermemory-saving.md'}

def contract(root, data=None):
    value=json.loads((root/'sync-contract.json').read_bytes() if data is None else data)
    rows=value['blocks']
    if value['version'] != 1 or value['expected_block_count'] != 13 or len(rows)!=13:
        raise ValueError('invalid delivery contract count/version')
    if len({(r['target'],r['name']) for r in rows})!=len(rows):
        raise ValueError('duplicate delivery mapping')
    for r in rows:
        if any(Path(r[k]).is_absolute() or '..' in Path(r[k]).parts or ':' in r[k] for k in ('target','source')):
            raise ValueError('unsafe delivery path')
    return value

def marker(name, source):
    if name in ('josh-rules-core','josh-rules-reference','curated-supermemory-saving'):
        approval='approved by Josh 18 Oct 2026, 17:12 AWST; ' if name=='curated-supermemory-saving' else ''
        return f'<!-- BEGIN:{name} (generated from C:/Users/joshs/ai-rules/global-rules.md by sync.sh; {approval}edit that file, not this block) -->'.encode()
    return f'<!-- BEGIN:{name} (copied from C:/Users/joshs/ai-rules/{source} by sync.sh; edit that file, not this block) -->'.encode()

def span(data, begin, end, prefix=False):
    lines=data.splitlines(keepends=True)
    starts=[i for i,l in enumerate(lines) if (l.startswith(begin) if prefix else l.rstrip(b'\r\n')==begin)]
    ends=[i for i,l in enumerate(lines) if l.rstrip(b'\r\n')==end]
    if len(starts)!=1 or len(ends)!=1 or starts[0]>=ends[0]:
        raise ValueError('MARKERS INVALID')
    return lines,starts[0],ends[0]

def normal(b): return b.replace(b'\r\n',b'\n').rstrip(b'\n')

def safe_path(path):
    # lstat is essential: Windows junctions/reparse points are not is_symlink().
    for component in (path, *path.parents):
        try: info=component.lstat()
        except FileNotFoundError: continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'reparse/symlink refused: {component}')

def is_linked_worktree(root):
    try:
        result = subprocess.run(
            ['git', '-C', str(root), 'rev-parse', '--path-format=absolute',
             '--show-toplevel', '--git-dir', '--git-common-dir'],
            check=True, capture_output=True, text=True, timeout=15,
        )
        top, git_dir, common_dir = map(Path, result.stdout.splitlines())
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return top.resolve() == root.resolve() and git_dir.resolve() != common_dir.resolve()


SANDBOX_MARKER = '.rules-sandbox-home'


def remedy(root):
    return (f'. Fix: git -C "{root}" fetch origin main && git -C "{root}" merge --ff-only origin/main, '
            'then re-run. To try a draft, run from a linked worktree with --sandbox-home <empty test dir>.')


def account_home():
    """The signed-in account's real home, independent of a HOME override."""
    if os.name == 'nt':
        return Path(os.environ.get('USERPROFILE') or Path.home())
    import pwd
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def check_sandbox_home(home):
    """A sandbox home receives draft delivery without published-source checks.
    It must be a marked test directory, never the real home or a folder that contains it."""
    home = Path(home)
    if not (home / SANDBOX_MARKER).is_file():
        raise ValueError(f'sandbox home needs the marker file {SANDBOX_MARKER}: {home}')
    sandbox, real = home.resolve(), account_home().resolve()
    if sandbox == real or sandbox in real.parents:
        raise ValueError(f'sandbox home must not be or contain the real home: {home}')
    return home


def published_source_verifier(root):
    """Pin client delivery to the tracked release and verify each policy input."""
    git = ['git', '-C', str(root)]
    try:
        result = subprocess.run(
            [*git, 'rev-parse', '--show-toplevel', 'HEAD', 'refs/remotes/origin/main^{commit}'],
            check=True, capture_output=True, text=True, timeout=15,
        )
        top, head, release = result.stdout.splitlines()
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise ValueError('published origin/main could not be verified' + remedy(root)) from error
    if Path(top).resolve() != root.resolve() or head != release:
        raise ValueError(f'client delivery requires the published origin/main checkout '
                         f'(HEAD {head[:12]}, origin/main {release[:12]})' + remedy(root))

    expected = {}

    def verify(path, content):
        relative = path.relative_to(root).as_posix()
        if relative not in expected:
            try:
                expected[relative] = subprocess.run(
                    [*git, 'cat-file', 'blob', f'{release}:{relative}'],
                    check=True, capture_output=True, timeout=15,
                ).stdout
            except (OSError, subprocess.SubprocessError) as error:
                raise ValueError(f'could not verify published source: {relative}') from error
        if content != expected[relative]:
            raise ValueError(f'differs from published source: {relative}. Publish it through a reviewed PR '
                             'first, or try it from a linked worktree with --sandbox-home <empty test dir>.')

    script = root/'sync_delivery.py'
    safe_path(script)
    verify(script, script.read_bytes())
    return verify

def plan(root,home,scope,verify=None):
    sources={}; outputs={}; old={}
    def snapshot(p):
        safe_path(p)
        data=p.read_bytes(); sources[p]=data; return data
    def read(p):
        data=snapshot(p)
        if verify is not None: verify(p,data)
        return data
    def target(p):
        if p not in old: old[p]=snapshot(p); outputs[p]=old[p]
        return outputs[p]
    if scope in ('all','local'):
        master=read(root/'global-rules.md')
        for section,filename in DERIVED_RULES.items():
            lines,a,b=span(master,f'<!-- BEGIN:global-rules-{section} -->'.encode(),f'<!-- END:global-rules-{section} -->'.encode())
            wanted=normal(b''.join(lines[a+1:b]))+b'\n'
            if not wanted.strip(): raise ValueError('SECTION EMPTY')
            p=root/filename; target(p); outputs[p]=wanted
    if scope not in ('local','skills'):
        mapping=contract(root, read(root/'sync-contract.json'))
        for row in mapping['blocks']:
            name,source=row['name'],row['source']
            if scope=='codex-subagents' and name!='codex-subagent-allocation': continue
            sp=root/source
            wanted=outputs[sp] if sp in outputs else read(sp)
            if not wanted.strip(): raise ValueError('SOURCE UNAVAILABLE')
            p=home/row['target']; data=target(p)
            lines,a,b=span(data,f'<!-- BEGIN:{name} '.encode(),f'<!-- END:{name} -->'.encode(),True)
            body=b''.join(lines[a+1:b])
            if normal(body)==normal(wanted) and lines[a].rstrip(b'\r\n')==marker(name,source): continue
            newline=b'\r\n' if lines[a].endswith(b'\r\n') else b'\n'
            outputs[p]=b''.join(lines[:a])+marker(name,source)+newline+normal(wanted).replace(b'\n',newline)+newline+b''.join(lines[b:])
    notes=[]
    if scope in ('all','skills'):
        notes=skills_plan(root,home,read,target,outputs)
    return sources,[(p,old[p],data) for p,data in outputs.items()],notes

NL=bytes([10]); CRLF=bytes([13,10])
DEFAULT_DELIVERED_HASHES='C:/Users/joshs/Backups/claude-work/agent-estate/alignment/delivered-hashes.json'

def sha(b): return hashlib.sha256(normal(b)).hexdigest()

def delivered_hashes_path():
    raw=os.environ.get('RULES_DELIVERED_HASHES',DEFAULT_DELIVERED_HASHES).strip()
    return Path(raw) if raw else None

def record_delivered_hashes(root,scope):
    """Best-effort ring buffer (last 50 normalized SHA-256 hashes per source) after apply()."""
    if scope not in ('all','codex-subagents'): return
    dh_path=delivered_hashes_path()
    if dh_path is None: return
    try:
        mapping=contract(root)
        sources=sorted({r['source'] for r in mapping['blocks'] if scope=='all' or r['name']=='codex-subagent-allocation'})
        dh_path.parent.mkdir(parents=True,exist_ok=True)
        existing={}
        if dh_path.is_file():
            loaded=json.loads(dh_path.read_bytes())
            if isinstance(loaded,dict): existing=loaded
        for source in sources:
            sp=root/source
            if not sp.is_file(): continue
            digest=sha(sp.read_bytes())
            ring=[h for h in existing.get(source,[]) if isinstance(h,str) and h!=digest]
            ring.append(digest)
            existing[source]=ring[-50:]
        tmp=temporary(dh_path,json.dumps(existing,indent=2,sort_keys=True).encode()+NL)
        os.replace(tmp,dh_path)
    except (OSError,ValueError,KeyError,json.JSONDecodeError):
        return

def skills_plan(root,home,read,target,outputs):
    """Skills step. Update existing targets only; never overwrite a copy that changed since it was last delivered."""
    cpath=root/'skills-contract.json'
    if not cpath.exists(): return []
    spec=json.loads(read(cpath))
    if spec.get('version')!=1: raise ValueError('invalid skills contract version')
    spath=root/'skills-delivery-state.json'
    state=json.loads(spath.read_bytes()) if spath.exists() else {}
    notes=[]
    for sk in spec['skills']:
        src,name=sk['source'],sk['name']
        for rel in [src]+list(sk['targets']):
            if Path(rel).is_absolute() or Path(rel).anchor or rel[:1] in '/\\' or '..' in Path(rel).parts or ':' in rel: raise ValueError('unsafe skills path')
        if len(set(sk['targets']))!=len(sk['targets']): raise ValueError('duplicate skills target')
        wanted=normal(read(root/src))+NL
        if not wanted.strip(): raise ValueError('SKILL SOURCE EMPTY')
        want=sha(wanted)
        for rel in sk['targets']:
            p=home/rel
            if not p.exists(): notes.append(('absent',name,rel)); continue
            data=target(p); have=sha(data)
            key=name+'|'+rel
            if have==want:
                notes.append(('current',name,rel,key,want)); continue
            if have==state.get(key) or have in sk.get('known_previous_sha256',[]):
                outputs[p]=wanted.replace(NL,CRLF) if CRLF in data else wanted
                notes.append(('deliver',name,rel,key,want)); continue
            notes.append(('CONFLICT',name,rel,key,have))
    return notes

def record_skills(root,notes):
    """After a successful apply: remember what was delivered or found current."""
    spath=root/'skills-delivery-state.json'
    state=json.loads(spath.read_bytes()) if spath.exists() else {}
    for n in notes:
        if n[0] in ('current','deliver'): state[n[3]]=n[4]
    tmp=temporary(spath,json.dumps(state,indent=2,sort_keys=True).encode()+NL)
    os.replace(tmp,spath)

def temporary(p,data):
    safe_path(p)
    fd,name=tempfile.mkstemp(prefix='.rules-sync-',dir=p.parent)
    with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
    return Path(name)

@contextlib.contextmanager
def lock(path,timeout=2):
    safe_path(path)
    deadline=time.monotonic()+timeout
    while True:
        try:
            safe_path(path); path.mkdir(); break
        except FileExistsError:
            if time.monotonic()>=deadline: raise ValueError(f'live sync lock busy; no takeover: {path}')
            time.sleep(.05)
    try: yield
    finally: path.rmdir()

def apply(sources,items,replace=os.replace):
    staged=[]; applied=[]; retained=[]
    try:
        for p,old,data in items:
            if old!=data:
                tmp=temporary(p,data)
                try: backup=temporary(p,old)
                except BaseException:
                    tmp.unlink(missing_ok=True); raise
                staged.append((p,old,data,tmp,backup))
        for p,old,data,tmp,backup in staged:
            expected={q:d for q,_,d,_,_ in applied}
            for q,before in sources.items():
                safe_path(q)
                if q.read_bytes()!=expected.get(q,before): raise ValueError(f'changed since planning: {q}')
            safe_path(p); safe_path(tmp)
            replace(tmp,p); applied.append((p,old,data,tmp,backup))
    except BaseException as error:
        for p,old,data,tmp,backup in reversed(applied):
            try:
                safe_path(p)
                if p.read_bytes()!=data: raise ValueError('peer change')
                safe_path(backup)
                if backup.read_bytes()!=old: raise ValueError('backup changed; preserve for review')
                os.replace(backup,p)
            except (OSError,ValueError): retained.append(str(backup))
        if retained:
            receipt=staged[0][0].parent/f'.rules-sync-recovery-{time.time_ns()}.json'
            receipt.write_text(json.dumps({'state':'partial','error':str(error),'retained_backups':retained,'targets':[{'path':str(p),'before_sha256':__import__('hashlib').sha256(o).hexdigest(),'after_sha256':__import__('hashlib').sha256(d).hexdigest()} for p,o,d,_,_ in staged]},indent=2))
            raise ValueError(f'PARTIAL recovery required; receipt {receipt}') from error
        print('ROLLED BACK all applied targets; peer/source changes preserved')
        raise
    finally:
        for p,old,data,tmp,backup in staged:
            tmp.unlink(missing_ok=True)
            if str(backup) not in retained: backup.unlink(missing_ok=True)

def capture_agent_edits(root,home):
    """Save edits to managed blocks as proposals before a full sync.
    A failing capture stops the sync, so an edit is never overwritten unsaved."""
    w=root/'rules-watch.py'
    import importlib.util, datetime
    spec=importlib.util.spec_from_file_location('rules_watch',w); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    now=datetime.datetime.now()
    for item in m.edited(root,home):
        print(f'captured         {m.capture(item,now).name} (pending owner review)')


def run(root,home,scope,check=False,sandbox=False):
    if sandbox: home=check_sandbox_home(home)
    def execute(verify=None):
        sources,items,notes=plan(root,home,scope,verify)
        if not check and scope=='all' and not sandbox:
            watcher = root/'rules-watch.py'
            safe_path(watcher)
            verify(watcher,watcher.read_bytes())
            # Capture reads the current generated files before delivery replaces them.
            for filename in DERIVED_RULES.values():
                path = root/filename
                verify(path,sources[path])
            capture_agent_edits(root,home)
            sources,items,notes=plan(root,home,scope,verify)
        for p,old,data in items: print(('same' if old==data else 'DIFFERS' if check else 'planned')+f'             {p}')
        for n in notes:
            if n[0]=='CONFLICT': print(f'SKILL CONFLICT   {n[1]}: {n[2]} differs from the repository and from its last delivered copy; not overwritten')
            elif n[0]=='absent': print(f'SKILL ABSENT     {n[1]}: {n[2]} target missing (not created by sync_delivery; installation requires a coordinated installer integration)')
            elif n[0]=='deliver' and check: print(f'SKILL DIFFERS    {n[1]}: {n[2]}')
        conflicts=any(n[0]=='CONFLICT' for n in notes)
        if check: return int(any(old!=data for _,old,data in items) or conflicts)
        apply(sources,items)
        if not sandbox: record_delivered_hashes(root,scope)
        for p,old,data in items:
            if old!=data: print(f'updated          {p}')
        if not sandbox and any(n[0] in ('current','deliver') for n in notes): record_skills(root,notes)
        return 1 if conflicts else 0
    if check: return execute()
    with lock(root/'.rules-sync-lock'):
        if scope=='local':
            # Draft generation is limited to a linked worktree. A primary checkout
            # can be a native instruction source on more than one runtime or home.
            verify = None if is_linked_worktree(root) else published_source_verifier(root)
            return execute(verify)
        with lock(home/'.rules-sync-lock'):
            # A marked sandbox home is a disposable test target: drafts may be delivered there,
            # and nothing is recorded in the real delivery state.
            return execute(None if sandbox else published_source_verifier(root))

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--scope',choices=['all','local','codex-subagents','skills'],default='all'); parser.add_argument('mode',choices=['sync','--check'],nargs='?',default='sync'); parser.add_argument('--check',action='store_true')
    parser.add_argument('--sandbox-home',help=f'deliver drafts into this marked test home (needs {SANDBOX_MARKER}); never the real home')
    args=parser.parse_args()
    home=Path(args.sandbox_home) if args.sandbox_home else Path(os.environ.get('HOME',Path.home()))
    try: raise SystemExit(run(Path(__file__).resolve().parent,home,args.scope,args.check or args.mode=='--check',sandbox=bool(args.sandbox_home)))
    except (ValueError,OSError,KeyError) as e: print(f'UPDATE FAILED    {e}'); raise SystemExit(1)
