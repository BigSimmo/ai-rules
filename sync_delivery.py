"""Private managed delivery. No providers; cooperating lock plus expected-byte recovery."""
from pathlib import Path, PureWindowsPath
import argparse, contextlib, errno, hashlib, json, os, stat, subprocess, tempfile, time

DERIVED_RULES = {
    'hard-lines': 'hard-lines.md',
    'core': 'core.md',
    'detail': 'working-rules.md',
    'curated': 'curated-supermemory-saving.md',
    'core-facts': 'core-facts.md',
    'codex-subagent': 'codex-subagent-rule.md',
    'clinical-rag-keys': 'clinical-rag-agent-keys.md',
    'chat-preferences': 'chat-preferences.md',
    'hermes-profile': 'hermes-profile.md',
    'agent-contract': 'AGENT-CONTRACT.md',
}
DERIVED_COPIES = {
    'cursor-user-rules.txt': 'core.md',
}
CURSOR_SECTION = 'cursor'
HARD_LINES_INCLUDE = b'<!-- INCLUDE:hard-lines.md -->'


def compose_core_section(core_bytes, read_hard_lines):
    """Inline hard-lines.md into the core section when the include marker is present."""
    lines = core_bytes.splitlines(keepends=True)
    matches = [i for i, l in enumerate(lines) if l.rstrip(b'\r\n') == HARD_LINES_INCLUDE]
    if not matches:
        return core_bytes
    if len(matches) != 1:
        raise ValueError('HARD LINES MARKER REPEATED')
    hard_lines = normal(read_hard_lines())
    if not hard_lines.strip():
        raise ValueError('HARD LINES EMPTY')
    idx = matches[0]
    newline = b'\r\n' if lines[idx].endswith(b'\r\n') else b'\n'
    inlined = hard_lines.replace(b'\n', newline) + newline
    return b''.join(lines[:idx]) + inlined + b''.join(lines[idx + 1:])

def compose_cursor_user_rules(core_bytes, master):
    """Cursor paste text is the shared core plus the Cursor-only restriction section."""
    lines, a, b = span(master, f'<!-- BEGIN:global-rules-{CURSOR_SECTION} -->'.encode(),
                       f'<!-- END:global-rules-{CURSOR_SECTION} -->'.encode())
    extra = normal(b''.join(lines[a + 1:b]))
    if not extra.strip():
        raise ValueError('SECTION EMPTY')
    return normal(core_bytes) + b'\n\n' + extra + b'\n'

def contract(root, data=None):
    value=json.loads((root/'sync-contract.json').read_bytes() if data is None else data)
    rows=value['blocks']
    # The declared count is derived from the rows, not hardcoded: it must still match exactly.
    if value['version'] != 1 or not rows or value['expected_block_count'] != len(rows):
        raise ValueError('invalid delivery contract count/version')
    if any(r.get('optional',False) not in (True,False) or not isinstance(r.get('optional',False),bool) for r in rows):
        raise ValueError('invalid optional flag')
    if len({(r['target'],r['name']) for r in rows})!=len(rows):
        raise ValueError('duplicate delivery mapping')
    for r in rows:
        for path in (r['target'], r['source'], *([r['previous_source']] if 'previous_source' in r else [])):
            win_path = PureWindowsPath(path)
            if win_path.anchor or '..' in win_path.parts or ':' in path:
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

SANDBOX_MARKER = '.rules-sandbox-home'


def account_home():
    """The signed-in account's real home, independent of a HOME override."""
    if os.name == 'nt':
        return Path(os.environ.get('USERPROFILE') or Path.home())
    import pwd
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def check_sandbox_home(home):
    """--sandbox-home is an opt-in test target. It must be a marked test directory,
    never the real home or a folder that contains it."""
    home = Path(home)
    if not (home / SANDBOX_MARKER).is_file():
        raise ValueError(f'sandbox home needs the marker file {SANDBOX_MARKER}: {home}')
    sandbox, real = home.resolve(), account_home().resolve()
    if sandbox == real or sandbox in real.parents:
        raise ValueError(f'sandbox home must not be or contain the real home: {home}')
    return home

def plan(root,home,scope,install_missing=False,managed=None):
    managed_targets={}
    notes=[]
    sources={}; outputs={}; old={}
    def read(p):
        safe_path(p)
        data=p.read_bytes(); sources[p]=data; return data
    def target(p):
        if p not in old: old[p]=read(p); outputs[p]=old[p]
        return outputs[p]
    if scope in ('all','local'):
        master=read(root/'global-rules.md')
        for section,filename in DERIVED_RULES.items():
            lines,a,b=span(master,f'<!-- BEGIN:global-rules-{section} -->'.encode(),f'<!-- END:global-rules-{section} -->'.encode())
            body=b''.join(lines[a+1:b])
            if section=='core':
                body=compose_core_section(body,lambda: outputs[root/'hard-lines.md'])
            wanted=normal(body)+b'\n'
            if not wanted.strip(): raise ValueError('HARD LINES EMPTY' if section=='hard-lines' else 'SECTION EMPTY')
            p=root/filename; target(p); outputs[p]=wanted
        for dest,src in DERIVED_COPIES.items():
            p=root/dest; target(p)
            outputs[p]=compose_cursor_user_rules(outputs[root/src], master) if dest=='cursor-user-rules.txt' else outputs[root/src]
    if scope not in ('local','skills'):
        mapping=contract(root, read(root/'sync-contract.json'))
        for row in mapping['blocks']:
            name,source=row['name'],row['source']
            if scope=='codex-subagents' and name!='codex-subagent-allocation': continue
            sp=root/source
            wanted=outputs[sp] if sp in outputs else read(sp)
            if not wanted.strip(): raise ValueError('SOURCE UNAVAILABLE')
            p=home/row['target']
            if row.get('optional') and p not in outputs and not p.exists():
                notes.append(('SKIPPED',row['target'],name)); continue
            data=target(p)
            lines,a,b=span(data,f'<!-- BEGIN:{name} '.encode(),f'<!-- END:{name} -->'.encode(),True)
            if managed is not None:
                managed_targets.setdefault(p,{})[name]=(source,wanted)
                continue
            body=b''.join(lines[a+1:b])
            if body.replace(b'\r\n',b'\n')==normal(wanted)+b'\n': continue
            newline=b'\r\n' if lines[a].endswith(b'\r\n') else b'\n'
            outputs[p]=b''.join(lines[:a])+marker(name,source)+newline+normal(wanted).replace(b'\n',newline)+newline+b''.join(lines[b:])
    for p,selected in managed_targets.items():
        managed_plan,published=managed
        relative=p.relative_to(home).as_posix()
        # Include other managed names in the same file to forbid overlaps in a scoped delivery.
        blocks={row['name']:('',[]) for row in mapping['blocks'] if row['target']==relative}
        # A block whose source file changed also accepts the old file's published versions as its last delivery.
        previous={(row['target'],row['name']):row.get('previous_source') for row in mapping['blocks']}
        for name,(source,wanted) in selected.items():
            blocks[name]=(wanted.decode('utf-8','surrogateescape'),
                          [data.decode('utf-8','surrogateescape') for src in (source,previous.get((relative,name))) if src
                           for data in published(src)])
        planned,statuses=managed_plan(outputs[p].decode('utf-8','surrogateescape'),blocks)
        outputs[p]=planned.encode('utf-8','surrogateescape')
        notes.extend(('RULE CONFLICT',relative,name) for name in selected
                     if statuses[name] in ('conflict','missing'))
    if scope in ('all','skills'):
        notes.extend(skills_plan(root,home,read,target,outputs,old=old,install_missing=install_missing))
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

def delivery_state(root):
    """Record of delivered skills. A temporary copy made by sync_source.py uses the real folder's record."""
    path=Path(os.environ.get('RULES_DELIVERY_STATE') or root/'skills-delivery-state.json')
    try: return path,json.loads(path.read_bytes()) if path.exists() else {}
    except (OSError,ValueError):
        print(f'WARNING          {path} could not be read; skills that differ are kept and reported')
        return path,{}

SKIP_SKILLS=frozenset()   # set by --skip-skill: left exactly as installed, and reported

def skills_plan(root,home,read,target,outputs,old=None,install_missing=False):
    """Skills step. Update existing targets; install missing only when install_missing or install_if_missing is set."""
    cpath=root/'skills-contract.json'
    if not cpath.exists(): return []
    spec=json.loads(read(cpath))
    if spec.get('version')!=1: raise ValueError('invalid skills contract version')
    unknown=SKIP_SKILLS-{sk['name'] for sk in spec['skills']}
    if unknown: raise ValueError('--skip-skill names no known skill: '+', '.join(sorted(unknown)))
    _,state=delivery_state(root)
    notes=[]
    for sk in spec['skills']:
        src,name=sk['source'],sk['name']
        if name in SKIP_SKILLS:
            notes.append(('LEFT',name)); continue
        for rel in [src]+list(sk['targets']):
            if Path(rel).is_absolute() or Path(rel).anchor or rel[:1] in '/\\' or '..' in Path(rel).parts or ':' in rel: raise ValueError('unsafe skills path')
        if len(set(sk['targets']))!=len(sk['targets']): raise ValueError('duplicate skills target')
        wanted=normal(read(root/src))+NL
        if not wanted.strip(): raise ValueError('SKILL SOURCE EMPTY')
        want=sha(wanted)
        entry_install=bool(install_missing or sk.get('install_if_missing'))
        for rel in sk['targets']:
            p=home/rel
            key=name+'|'+rel
            if not p.exists():
                if entry_install and old is not None:
                    safe_path(p)
                    old[p]=None
                    outputs[p]=wanted
                    notes.append(('install',name,rel,key,want))
                else:
                    notes.append(('absent',name,rel))
                continue
            data=target(p); have=sha(data)
            if have==want:
                notes.append(('current',name,rel,key,want)); continue
            legacy=[state.get(old_name+'|'+rel) for old_name in sk.get('legacy_names',[])]
            if have==state.get(key) or have in legacy or have in sk.get('known_previous_sha256',[]):
                outputs[p]=wanted.replace(NL,CRLF) if CRLF in data else wanted
                notes.append(('deliver',name,rel,key,want)); continue
            notes.append(('CONFLICT',name,rel,key,have))
    return notes

def record_skills(root,notes):
    """After a successful apply: remember what was delivered or found current."""
    spath,state=delivery_state(root)
    for n in notes:
        if n[0] in ('current','deliver','install'): state[n[3]]=n[4]
    tmp=temporary(spath,json.dumps(state,indent=2,sort_keys=True).encode()+NL)
    os.replace(tmp,spath)

def temporary(p,data):
    safe_path(p)
    fd,name=tempfile.mkstemp(prefix='.rules-sync-',dir=p.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        if os.name == 'posix' and p.exists():
            tmp.chmod(p.stat().st_mode & 0o777)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp

@contextlib.contextmanager
def lock(path, timeout=2):
    """Use a stable OS lock file so a crashed sync releases its lock automatically."""
    safe_path(path)
    deadline = time.monotonic() + timeout
    busy = f'live sync lock busy; no takeover: {path}'
    if path.is_dir():
        # A pre-upgrade mkdir lock has no owner record. Its state is ambiguous.
        raise ValueError(busy)

    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError as exc:
        if path.is_dir():
            raise ValueError(busy) from exc
        raise
    with os.fdopen(descriptor, 'r+b', buffering=0) as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError(f'not a regular sync lock file: {path}')
        if os.name == 'nt':
            import msvcrt

            def try_lock():
                # Windows can lock the first byte even when the sentinel is empty.
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def try_lock():
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        while True:
            try:
                try_lock()
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError(busy) from exc
                time.sleep(min(.05, remaining))
        # Keep the sentinel inode stable for contenders; close releases the OS lock.
        yield

def apply(sources,items,replace=os.replace):
    staged=[]; applied=[]; retained=[]
    try:
        for p,old,data in items:
            if old!=data:
                if old is None:
                    safe_path(p)
                    p.parent.mkdir(parents=True,exist_ok=True)
                    safe_path(p.parent)
                tmp=temporary(p,data)
                try: backup=None if old is None else temporary(p,old)
                except BaseException:
                    tmp.unlink(missing_ok=True); raise
                staged.append((p,old,data,tmp,backup))
        for p,old,data,tmp,backup in staged:
            expected={q:d for q,_,d,_,_ in applied}
            for q,before in sources.items():
                safe_path(q)
                if q.read_bytes()!=expected.get(q,before): raise ValueError(f'changed since planning: {q}')
            safe_path(p); safe_path(tmp)
            if old is None:
                # Publish the staged file atomically without replacing an arriving peer file.
                os.link(tmp,p)
            else:
                replace(tmp,p)
            applied.append((p,old,data,tmp,backup))
            if p.read_bytes()!=data: raise ValueError(f'readback failed: {p}')
    except BaseException as error:
        for p,old,data,tmp,backup in reversed(applied):
            try:
                safe_path(p)
                if p.read_bytes()!=data: raise ValueError('peer change')
                if old is None:
                    p.unlink()
                else:
                    safe_path(backup)
                    if backup.read_bytes()!=old: raise ValueError('backup changed; preserve for review')
                    os.replace(backup,p)
            except (OSError,ValueError): retained.append(str(backup) if backup is not None else str(p))
        if retained:
            receipt=staged[0][0].parent/f'.rules-sync-recovery-{time.time_ns()}.json'
            receipt.write_text(json.dumps({'state':'partial','error':str(error),'retained_backups':retained,'targets':[{'path':str(p),'before_sha256':None if o is None else __import__('hashlib').sha256(o).hexdigest(),'after_sha256':__import__('hashlib').sha256(d).hexdigest()} for p,o,d,_,_ in staged]},indent=2))
            raise ValueError(f'PARTIAL recovery required; receipt {receipt}') from error
        print('ROLLED BACK all applied targets; peer/source changes preserved')
        raise
    finally:
        for p,old,data,tmp,backup in staged:
            tmp.unlink(missing_ok=True)
            if backup is not None and str(backup) not in retained: backup.unlink(missing_ok=True)

def load_delivery_module(name,path):
    import importlib.util
    safe_path(path)
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def capture_agent_edits(watcher,root,home,snapshot,conflicts):
    """Capture the conflicts classified from the locked delivery snapshot."""
    import datetime
    now=datetime.datetime.now()
    for item in watcher.blocks(root,home,snapshot,conflicts):
        print(f'captured         {watcher.capture(item,now).name} (local edit preserved)')
    if watcher.INVALID: raise ValueError('invalid markers in delivery snapshot')


def require_current_source(root):
    """Verify the live branch without trusting or updating the cached tracking ref."""
    def git(*args):
        return subprocess.run(
            ['git','--no-optional-locks','-C',str(root),*args], check=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30,
            env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'never'},
        ).stdout.strip()

    try:
        # sync_source.py has just fetched main (or warned that it couldn't) and passes the exact commit it settled on.
        # It counts only if it is published: part of the origin/main that sync_source.py fetched after checking the
        # address (a plain fetch from another origin can move refs/remotes/origin/main, but not this record).
        tip=os.environ.get('RULES_SYNC_TIP')
        if tip:
            git('merge-base','--is-ancestor',tip,'refs/rules-sync/main')
            remote=[git('rev-parse','--verify',tip+'^{commit}'),b'refs/heads/main']
        else:
            remote=git('ls-remote','--exit-code','--refs','origin','refs/heads/main').split()
        head=git('rev-parse','--verify','HEAD')
        dirty=git('status','--porcelain','--untracked-files=no')
    except (OSError,subprocess.SubprocessError) as error:
        raise ValueError('cannot verify current origin/main; no delivery attempted') from error
    if len(remote)!=2 or remote[1]!=b'refs/heads/main':
        raise ValueError('cannot verify current origin/main; no delivery attempted')
    if head!=remote[0]:
        raise ValueError('source HEAD does not match current origin/main; use a clean current checkout or checked release')
    if dirty:
        raise ValueError('source has tracked changes; use a clean current checkout or checked release')
    return head.decode('ascii')


def on_hold(root,home):
    """Why rules updates are frozen, or '' when they are not. Every live delivery asks this, whichever script started it.

    A hold is any entry whose name starts with RULES-HOLD (so RULES-HOLD.txt.txt and broken links count) in this folder,
    in the main folder this one is a worktree of, in the folder a sync was started from, or in ~/ai-rules.
    """
    folders=[root,home/'ai-rules']
    if os.environ.get('RULES_DELIVERY_STATE'): folders.append(Path(os.environ['RULES_DELIVERY_STATE']).parent)
    try:
        listed=subprocess.run(['git','-C',str(root),'worktree','list','--porcelain'],stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30).stdout.decode('utf-8','replace')
        if listed.startswith('worktree '): folders.append(Path(listed.splitlines()[0].removeprefix('worktree ')))
    except (OSError,subprocess.SubprocessError): pass  # not a Git folder, or Git is unavailable
    for folder in folders:
        try: names=[name for name in os.listdir(folder) if name.lower().startswith('rules-hold')]
        except (FileNotFoundError,NotADirectoryError): continue
        except OSError: return f'on hold: {folder} could not be checked for a hold file'
        for name in sorted(names):
            try: reason=(folder/name).read_text(encoding='utf-8-sig',errors='replace').strip().splitlines()[:1]
            except OSError: reason=[]
            return f'on hold ({(reason or ["no reason given"])[0][:200]}); delete {folder/name} to carry on'
    return ''


def refuse_hold(root,home):
    reason=on_hold(root,home)
    if reason: print(f'WARNING          rules updates are {reason}. Nothing was delivered.',flush=True)
    return bool(reason)


def run(root,home,scope,check=False,sandbox=False,install_missing=False,source_check=None):
    if sandbox: home=check_sandbox_home(home)
    live=not (check or sandbox or scope=='local')
    if live and refuse_hold(root,home): return 1
    def execute(revision=None):
        watcher=None
        managed=None
        if revision is not None and scope in ('all','codex-subagents'):
            watcher=load_delivery_module('rules_watch',root/'rules-watch.py')
            planner=load_delivery_module('managed_sections',root/'tools/instruction-review/managed_sections.py')
            managed=(planner.plan,lambda source: watcher.published_sources(root,source,revision))
        sources,items,notes=plan(root,home,scope,install_missing=install_missing,managed=managed)
        for p,old,data in items:
            if old is None and check: continue
            print(('same' if old==data else 'DIFFERS' if check else 'planned')+f'             {p}')
        for n in notes:
            if n[0]=='CONFLICT': print(f'SKILL CONFLICT   {n[1]}: {n[2]} differs from the repository and from its last delivered copy; not overwritten')
            elif n[0]=='LEFT': print(f'SKILL LEFT ALONE {n[1]}: not checked or changed (--skip-skill)')
            elif n[0]=='SKIPPED': print(f'SKIPPED          {n[1]} ({n[2]}): skipped: file not found')
            elif n[0]=='RULE CONFLICT': print(f'RULE CONFLICT    {n[1]} ({n[2]}): kept installed block')
            elif n[0]=='absent': print(f'SKILL ABSENT     {n[1]}: {n[2]} target missing (not created by sync_delivery; pass --install-missing or set install_if_missing)')
            elif n[0]=='install' and check: print(f'SKILL MISSING    {n[1]}: {n[2]} target missing (will install)')
            elif n[0]=='deliver' and check: print(f'SKILL DIFFERS    {n[1]}: {n[2]}')
        rule_conflicts={(n[1],n[2]) for n in notes if n[0]=='RULE CONFLICT'}
        conflicts=rule_conflicts or any(n[0]=='CONFLICT' for n in notes)
        if check: return int(bool(any(old!=data for _,old,data in items) or conflicts))
        if watcher is not None and rule_conflicts:
            capture_agent_edits(watcher,root,home,sources,rule_conflicts)
        if live and refuse_hold(root,home): return 1  # added while this was being planned
        apply(sources,items)
        if not sandbox: record_delivered_hashes(root,scope)
        for p,old,data in items:
            if old!=data: print(('created' if old is None else 'updated')+f'          {p}')
        if not sandbox and any(n[0] in ('current','deliver','install') for n in notes): record_skills(root,notes)
        return 1 if conflicts else 0
    if check: return execute()
    with lock(root/'.rules-sync-lock'):
        if scope=='local': return execute()
        home_lock = contextlib.nullcontext() if root.resolve() == home.resolve() else lock(home/'.rules-sync-lock')
        with home_lock:
            revision=source_check(root) if not sandbox and source_check else None
            return execute(revision)

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--scope',choices=['all','local','codex-subagents','skills'],default='all'); parser.add_argument('mode',choices=['sync','--check'],nargs='?',default='sync'); parser.add_argument('--check',action='store_true')
    parser.add_argument('--install-missing',action='store_true',help='create missing skill targets declared in skills-contract.json')
    parser.add_argument('--sandbox-home',help=f'deliver into this marked test home (needs {SANDBOX_MARKER}) without recording delivery state; never the real home')
    parser.add_argument('--skip-skill',action='append',default=[],metavar='NAME',help='leave every installed copy of this skill as it is (repeatable)')
    args=parser.parse_args(); SKIP_SKILLS=frozenset(args.skip_skill)
    if SKIP_SKILLS and args.scope not in ('all','skills'): parser.error('--skip-skill needs --scope all or skills')
    home=Path(args.sandbox_home) if args.sandbox_home else Path(os.environ.get('HOME',Path.home()))
    try: raise SystemExit(run(Path(__file__).resolve().parent,home,args.scope,args.check or args.mode=='--check',sandbox=bool(args.sandbox_home),install_missing=args.install_missing,source_check=require_current_source))
    except (ValueError,OSError,KeyError) as e: print(f'UPDATE FAILED    {e}'); raise SystemExit(1)
