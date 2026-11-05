"""Read-only known rule-route byte inventory. File evidence never proves native loading."""
from pathlib import Path
import argparse,json,re
from sync_delivery import contract

def expand(path,allowed,seen=None,active=None):
    path=path.resolve(); seen=set() if seen is None else seen; active=set() if active is None else active
    if path in active: raise ValueError(f'import cycle: {path}')
    if path in seen: return 0,[]
    if path not in allowed: return 0,[f'unresolved import: {path}']
    if not path.is_file(): return 0,[f'absent: {path}']
    active.add(path);seen.add(path);data=path.read_bytes();size=len(data);unknown=[]
    for value in re.findall(rb'^@([^\s]+)\s*$',data,re.M):
        imported=Path(value.decode()); imported=imported if imported.is_absolute() else path.parent/imported
        n,gaps=expand(imported,allowed,seen,active);size+=n;unknown+=gaps
    active.remove(path);return size,unknown

def inventory(root,home,projects=()):
    mapping=contract(root); targets=sorted({r['target'] for r in mapping['blocks'] if r['name']!='josh-rules-reference'})
    paths=[home/t for t in targets]; allowed={p.resolve() for p in paths}|{(root/'core.md').resolve()}
    rows=[]
    for p in paths:
        size,gaps=expand(p,allowed)
        rows.append({'path':str(p),'file_bytes':p.stat().st_size if p.is_file() else None,'known_expanded_bytes':size,'unknown':gaps,'native_loaded':'unknown'})
    return {'read_only':True,'routes':rows,'project_additions':[{'path':str(p),'file_bytes':p.stat().st_size if p.is_file() else None,'loaded':'unknown'} for p in projects], 'limits':['Known standalone native @ imports only; no shell or loader execution.','On-demand reference spans and unlisted includes are not inferred as loaded.','No engine total-context cap is enforced.']}
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--home',type=Path,default=Path.home());parser.add_argument('--project-file',type=Path,action='append',default=[]);args=parser.parse_args()
    try: print(json.dumps(inventory(Path(__file__).resolve().parent,args.home,args.project_file),indent=2))
    except (ValueError,OSError) as e: print(json.dumps({'blocked':str(e)}));raise SystemExit(1)
