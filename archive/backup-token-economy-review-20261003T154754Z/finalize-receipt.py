from pathlib import Path
import csv, datetime, difflib, hashlib, json, re, subprocess

backup=Path(__file__).resolve().parent
root=Path('C:/Users/joshs/ai-rules')
before=json.loads((backup/'before.json').read_text(encoding='utf-8'))
sha=lambda data: hashlib.sha256(data).hexdigest()
now=datetime.datetime.now(datetime.timezone.utc).isoformat()
manifest_path=root/'adapter-manifest.json'
old_manifest=next(x for x in before['files'] if x['path']==str(manifest_path))
assert sha(manifest_path.read_bytes())==old_manifest['sha256'], 'Concurrent manifest change'
manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
mirror_before=json.loads(Path(old_manifest['backup']).read_text(encoding='utf-8'))['remote_mirror']
changed=[]
for item in before['files']:
    p=Path(item['path']); after=p.read_bytes()
    if sha(after)!=item['sha256']:
        changed.append({'path':str(p),'before_bytes':item['bytes'],'after_bytes':len(after),
                        'before_sha256':item['sha256'],'after_sha256':sha(after)})
    assert sha(Path(item['backup']).read_bytes())==item['sha256'], 'Backup hash mismatch'
for item in before['protected_files']:
    assert sha(Path(item['path']).read_bytes())==item['sha256'], 'Protected file changed: '+item['path']

def outside_blocks(raw):
    text=raw.decode('utf-8').replace('\r\n','\n')
    return re.sub(r'<!-- BEGIN:(josh-rules-core|josh-rules-reference|codex-subagent-allocation)[^\n]*\n.*?<!-- END:\1 -->', '', text, flags=re.S)

preserved=[]
for item in before['files']:
    p=Path(item['path'])
    if str(p).startswith('C:\\Users\\joshs\\.') and str(p)!=str(Path('C:/Users/joshs/.claude/CLAUDE.md')):
        assert outside_blocks(Path(item['backup']).read_bytes())==outside_blocks(p.read_bytes()), 'Outside managed block changed: '+str(p)
        preserved.append(str(p))
allocation_item=next(x for x in before['files'] if x['path'].endswith('codex-subagent-allocation.md'))
allocation_before=Path(allocation_item['backup']).read_text(encoding='utf-8')
allocation_after=Path(allocation_item['path']).read_text(encoding='utf-8')
assert allocation_before.split('## 5.')[0]==allocation_after.split('## 5.')[0]
assert allocation_before.split('## 6.')[1]==allocation_after.split('## 6.')[1]
short_rule_item=next(x for x in before['files'] if x['path'].endswith('codex-subagent-rule.md'))
assert sha(Path(short_rule_item['path']).read_bytes())==short_rule_item['sha256']
with (root/'rule-crosswalk-2026-10-01.csv').open(encoding='utf-8',newline='') as f:
    rows=list(csv.reader(f))
new_rows=[r for r in rows if r and r[0] in [f'TE{i:02d}-20261003' for i in range(6,12)]]
assert len(new_rows)==6 and all(len(r)==5 for r in new_rows)

master_hash=sha((root/'global-rules.md').read_bytes())
core_hash=sha((root/'core.md').read_bytes())
manifest['source_master'].update(version='sha256:'+master_hash,sha256=master_hash,core_sha256=core_hash)
changed_paths={str(Path(x['path']).resolve()).lower() for x in changed}
for item in manifest['tracked_files']:
    p=Path(item['path'])
    if str(p.resolve()).lower() in changed_paths:
        item['sha256']=sha(p.read_bytes())
for adapter in manifest['adapters']:
    p=Path(adapter['path'])
    if str(p.resolve()).lower() in changed_paths:
        source=root/'claude-core-import.md' if adapter['client']=='Claude Code' else root/'core.md'
        adapter['shared_block_sha256']=sha(source.read_bytes())
        adapter['source_master_version']='sha256:'+master_hash
        adapter['last_file_sync_verified_utc']=now
        adapter['token_economy_review_receipt']=str(backup/'after.json')
        adapter['token_economy_review_loading_scope']='File/generated-block equality only; fresh GUI/model loading unverified. Codex offline CLI proof is recorded separately.'
manifest['token_economy_review_20261003']={
    'task_id':before['task_id'],'verified_utc':now,
    'previous_source_master_sha256':old_manifest and json.loads(Path(old_manifest['backup']).read_text(encoding='utf-8'))['source_master']['sha256'],
    'source_master_sha256':master_hash,'core_sha256':core_hash,
    'allocation_sha256':sha((root/'codex-subagent-allocation.md').read_bytes()),
    'backup_receipt':str(backup/'before.json'),'verification_receipt':str(backup/'after.json'),
    'summary':'Qualified settings/delegation/compaction/reset/wait/output rules; absolute source map; Claude historical fold-home contradiction corrected; Codex bounded output and honest measurement.',
    'codex_offline_loading':json.loads((backup/'codex-loading.json').read_text(encoding='utf-8-sig')),
    'codex_offline_loading_receipt':str(backup/'codex-loading.json'),
    'savings':'unknown; no task-token, cache-cost or latency measurement',
    'canonical_ledger':'unsynced; sanitized local handover only',
    'remote_delivery':'not attempted; recorded same-identity Library mirror remains stale',
    'excluded':'No config, permission, hook, scheduler, implementation-skill, product-repository or provider changes. Only the existing generated Gemini rules-reference block was synced.'}
assert manifest['remote_mirror']==mirror_before
manifest_path.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')

# Receipt includes the final manifest bytes, but no receipt hashes itself.
changes=[]
for item in before['files']:
    p=Path(item['path']); after=p.read_bytes()
    if sha(after)!=item['sha256']:
        changes.append({'path':str(p),'before_bytes':item['bytes'],'after_bytes':len(after),
                        'before_sha256':item['sha256'],'after_sha256':sha(after)})
receipt={'task_id':before['task_id'],'owning_project':'shared-rules','last_verified_utc':now,
         'base_head':before['base_head'],'branch':before['branch'],'source_repo':str(root),
         'status':'edited and locally checked; final sync/freshness receipts follow',
         'changed_files':changes,'protected_files_unchanged':before['protected_files'],
         'outside_managed_blocks_preserved':preserved,'allocation_outside_section5_preserved':True,
         'codex_short_rule_unchanged':True,'crosswalk_new_rows_valid':True,
         'canonical_ledger':'unsynced','savings':'unknown','next_action':'deliver Claude handover; verify fresh Claude loading before further work'}
(backup/'after.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
diffs=[]
for item in before['files']:
    if item['path'].endswith('adapter-manifest.json'):
        continue
    p=Path(item['path'])
    old=Path(item['backup']).read_text(encoding='utf-8').splitlines(keepends=True)
    new=p.read_text(encoding='utf-8').splitlines(keepends=True)
    diffs.extend(difflib.unified_diff(old,new,fromfile=item['backup'],tofile=str(p)))
(backup/'owned-diff.patch').write_text(''.join(diffs),encoding='utf-8')
print(json.dumps({'changed_files':len(changes),'protected_files_unchanged':len(before['protected_files']),
                  'outside_blocks_preserved':len(preserved),'receipt':str(backup/'after.json'),
                  'sizes':[{k:x[k] for k in ['path','before_bytes','after_bytes']} for x in changes if x['path'].endswith(('core.md','CLAUDE.md','AGENTS.md','codex-subagent-allocation.md'))]},indent=2))
