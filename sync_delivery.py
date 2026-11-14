"""Private managed delivery. No providers; cooperating lock plus expected-byte recovery."""
from pathlib import Path
import argparse, contextlib, json, os, stat, tempfile, time

def contract(root, data=None):
    value=json.loads((root/'sync-contract.json').read_bytes() if data is None else data)
    rows=value['blocks']
    if value['version'] != 1 or value['expected_block_count'] != 14 or len(rows)!=14:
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

def plan(root,home,scope):
    sources={}; outputs={}; old={}
    def read(p):
        safe_path(p)
        data=p.read_bytes(); sources[p]=data; return data
    def target(p):
        if p not in old: old[p]=read(p); outputs[p]=old[p]
        return outputs[p]
    if scope in ('all','local'):
        master=read(root/'global-rules.md')
        for section,filename in [('core','core.md'),('detail','working-rules.md'),('core','cursor-user-rules.txt'),('curated','curated-supermemory-saving.md')]:
            lines,a,b=span(master,f'<!-- BEGIN:global-rules-{section} -->'.encode(),f'<!-- END:global-rules-{section} -->'.encode())
            wanted=normal(b''.join(lines[a+1:b]))+b'\n'
            if not wanted.strip(): raise ValueError('SECTION EMPTY')
            p=root/filename; target(p); outputs[p]=wanted
    if scope!='local':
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
    return sources,[(p,old[p],data) for p,data in outputs.items()]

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

def run(root,home,scope,check=False):
    def execute():
        sources,items=plan(root,home,scope)
        for p,old,data in items: print(('same' if old==data else 'DIFFERS' if check else 'planned')+f'             {p}')
        if check: return int(any(old!=data for _,old,data in items))
        apply(sources,items)
        for p,old,data in items:
            if old!=data: print(f'updated          {p}')
        return 0
    if check: return execute()
    with lock(root/'.rules-sync-lock'):
        if scope=='local': return execute()
        with lock(home/'.rules-sync-lock'): return execute()

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--scope',choices=['all','local','codex-subagents'],default='all'); parser.add_argument('mode',choices=['sync','--check'],nargs='?',default='sync'); parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    try: raise SystemExit(run(Path(__file__).resolve().parent,Path(os.environ.get('HOME',Path.home())),args.scope,args.check or args.mode=='--check'))
    except (ValueError,OSError,KeyError) as e: print(f'UPDATE FAILED    {e}'); raise SystemExit(1)
