"""Inert private-sync regression checks; no installed files or hooks accessed."""
from pathlib import Path
import importlib.util, json, os, tempfile, unittest
ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('delivery',ROOT/'sync_delivery.py'); d=importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
def isolated_fixture(case):
    directory = tempfile.TemporaryDirectory()
    case.addCleanup(directory.cleanup)
    return Path(directory.name)

class Delivery(unittest.TestCase):
    def setUp(self):
        self.p=isolated_fixture(self); self.a=self.p/'a'; self.b=self.p/'b'
        self.a.write_bytes(b'old a'); self.b.write_bytes(b'old b')

    @unittest.skipUnless(os.name == 'nt', 'requires Git for Windows')
    def test_git_bash_home_without_argument_conversion(self):
        import subprocess
        bash = Path(os.environ['ProgramFiles']) / 'Git' / 'bin' / 'bash.exe'
        if not bash.is_file() and not os.environ.get('GITHUB_ACTIONS'):
            self.skipTest('Git for Windows unavailable')
        root = self.p / 'rules checkout'
        root.mkdir()
        (root / 'test home').mkdir()
        (root / 'sync.sh').write_bytes((ROOT / 'sync.sh').read_bytes())
        (root / 'sync_delivery.py').write_text(
            "from pathlib import Path\n"
            "import os, sys\n"
            "assert sys.argv[1:] == ['--scope', 'local', '--check']\n"
            "assert Path(os.environ['HOME']).samefile(Path.cwd() / 'test home')\n"
            "print('native paths verified')\n", encoding='utf-8')
        result = subprocess.run(
            [str(bash), '--noprofile', '--norc', '-c',
             'export HOME="$PWD/test home"; '
             'expected=$(/usr/bin/cygpath -m "$HOME") || exit 2; '
             'python() { [[ "$HOME" == "$expected" ]] || '
             '{ echo "ostype=$OSTYPE expected=$expected got=$HOME" >&2; exit 3; }; command python "$@"; }; '
             'source ./sync.sh --local --check', './sync.sh'],
            cwd=root, env={**os.environ, 'MSYS_NO_PATHCONV': '1', 'MSYS2_ARG_CONV_EXCL': '*'},
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('native paths verified', result.stdout)

    def items(self): return [(self.a,b'old a',b'new a'),(self.b,b'old b',b'new b')]
    def test_peer_edit_after_plan(self):
        sources={self.a:b'old a',self.b:b'old b'}; self.a.write_bytes(b'peer outside block')
        with self.assertRaisesRegex(ValueError,'changed since planning'): d.apply(sources,self.items())
        self.assertEqual(self.a.read_bytes(),b'peer outside block'); self.assertEqual(self.b.read_bytes(),b'old b')
    def test_late_failure_rolls_back(self):
        def replace(src,dst):
            if dst==self.b: raise OSError('late fixture failure')
            os.replace(src,dst)
        with self.assertRaisesRegex(OSError,'late fixture failure'): d.apply({self.a:b'old a',self.b:b'old b'},self.items(),replace)
        self.assertEqual(self.a.read_bytes(),b'old a'); self.assertEqual(self.b.read_bytes(),b'old b')
        self.assertEqual(list(self.p.glob('.rules-sync-*')),[])
    @unittest.skipUnless(os.name == 'posix', 'POSIX file modes')
    def test_existing_permissions_survive_apply_and_rollback(self):
        self.a.chmod(0o644)
        self.b.chmod(0o640)
        sources = {self.a: b'old a', self.b: b'old b'}

        def replace(src, dst):
            if dst == self.b:
                self.assertEqual(self.a.stat().st_mode & 0o777, 0o644)
                raise OSError('late fixture failure')
            os.replace(src, dst)

        with self.assertRaisesRegex(OSError, 'late fixture failure'):
            d.apply(sources, self.items(), replace)
        self.assertEqual(self.a.stat().st_mode & 0o777, 0o644)
        d.apply(sources, self.items())
        self.assertEqual(self.b.stat().st_mode & 0o777, 0o640)

    def test_contract_rejects_rooted_and_parent_windows_paths(self):
        original = json.loads((ROOT / 'sync-contract.json').read_text())
        for bad in ('/outside.txt', r'\outside.txt', r'..\outside.txt'):
            with self.subTest(path=bad), self.assertRaisesRegex(ValueError, 'unsafe delivery path'):
                original['blocks'][0]['target'] = bad
                d.contract(ROOT, json.dumps(original))

    def test_peer_change_prevents_rollback_retains_receipt(self):
        def replace(src,dst):
            if dst==self.b:
                self.a.write_bytes(b'peer after apply'); raise OSError('late failure')
            os.replace(src,dst)
        with self.assertRaisesRegex(ValueError,'PARTIAL'): d.apply({self.a:b'old a',self.b:b'old b'},self.items(),replace)
        self.assertEqual(self.a.read_bytes(),b'peer after apply')
        receipt=json.loads(next(self.p.glob('.rules-sync-recovery-*')).read_text())
        self.assertEqual(receipt['state'],'partial'); self.assertEqual(Path(receipt['retained_backups'][0]).read_bytes(),b'old a')
    def test_overlapping_lock_refuses_no_takeover(self):
        with d.lock(self.p/'lock'):
            with self.assertRaisesRegex(ValueError,'lock busy'):
                with d.lock(self.p/'lock',timeout=.01): self.fail('entered busy lock')
        self.assertTrue((self.p/'lock').is_file())
        with d.lock(self.p/'lock'):
            pass

    def test_killed_sync_releases_os_lock(self):
        import subprocess
        import sys

        lock_path = self.p/'lock'
        ready_path = self.p/'ready'
        code = """\
from pathlib import Path
import sys, time, sync_delivery
with sync_delivery.lock(Path(sys.argv[1])):
    Path(sys.argv[2]).touch()
    time.sleep(30)
"""
        process = subprocess.Popen(
            [sys.executable, '-B', '-c', code, str(lock_path), str(ready_path)], cwd=ROOT,
        )
        try:
            deadline = d.time.monotonic() + 10
            while not ready_path.exists() and process.poll() is None and d.time.monotonic() < deadline:
                d.time.sleep(.01)
            self.assertTrue(ready_path.exists())
            with self.assertRaisesRegex(ValueError, 'lock busy'):
                with d.lock(lock_path, timeout=.01):
                    self.fail('entered another process lock')
        finally:
            process.kill()
            process.wait(timeout=10)
        with d.lock(lock_path, timeout=.1):
            pass
    def test_sources_rechecked_before_each_replace(self):
        source=self.p/'source'; source.write_bytes(b'original')
        def replace(src,dst):
            os.replace(src,dst); source.write_bytes(b'peer source')
        with self.assertRaisesRegex(ValueError,'changed since planning'): d.apply({self.a:b'old a',self.b:b'old b',source:b'original'},self.items(),replace)
        self.assertEqual(self.a.read_bytes(),b'old a'); self.assertEqual(source.read_bytes(),b'peer source')
    def test_stale_temp_ignored_and_unique_staging(self):
        stale=self.p/'a.sync-tmp'; stale.write_bytes(b'peer temp')
        d.apply({self.a:b'old a',self.b:b'old b'},self.items()); self.assertEqual(stale.read_bytes(),b'peer temp')
    def test_every_contract_mapping_and_marker_refusal(self):
        mapping=d.contract(ROOT); self.assertEqual(len(mapping['blocks']),mapping['expected_block_count'])
        for row in mapping['blocks']:
            name=row['name']; begin=d.marker(name,row['source']); end=f'<!-- END:{name} -->'.encode()
            data=b'PREFIX\r\n'+begin+b'\r\nOLD\r\n'+end+b'\r\nSUFFIX NO NEWLINE'
            lines,a,b=d.span(data,f'<!-- BEGIN:{name} '.encode(),end,True)
            self.assertEqual(b''.join(lines[:a]),b'PREFIX\r\n'); self.assertEqual(b''.join(lines[b:]),end+b'\r\nSUFFIX NO NEWLINE')
            for bad in (b'NO MARKERS',begin+b'\n'+begin+b'\n'+end,end+b'\n'+begin):
                with self.assertRaises(ValueError): d.span(bad,f'<!-- BEGIN:{name} '.encode(),end,True)
    def test_contract_rejects_missing_duplicate_and_new_target(self):
        original=json.loads((ROOT/'sync-contract.json').read_text())
        for action in ('missing','duplicate','extra'):
            value=json.loads(json.dumps(original))
            if action=='missing': value['blocks'].pop()
            elif action=='duplicate': value['blocks'][-1]=value['blocks'][0]
            else: value['blocks'].append(dict(value['blocks'][0],target='new'))
            (self.p/'sync-contract.json').write_text(json.dumps(value))
            with self.assertRaises(ValueError): d.contract(self.p)
    def test_a_block_that_changed_source_is_an_upgrade_not_a_conflict(self):
        root=self.p/'rules'; home=self.p/'home'; root.mkdir(); home.mkdir()
        row={'name':'demo','source':'new.md','previous_source':'old.md','target':'T.md'}
        (root/'new.md').write_bytes(b'NEW\n')
        target=home/'T.md'
        spec=importlib.util.spec_from_file_location('managed',ROOT/'tools/instruction-review/managed_sections.py')
        planner=importlib.util.module_from_spec(spec); spec.loader.exec_module(planner)
        published={'new.md':[], 'old.md':[b'OLD\n']}
        def outcome(row,body):
            (root/'sync-contract.json').write_text(json.dumps({'version':1,'expected_block_count':1,'blocks':[row]}))
            target.write_bytes(b'MINE\n<!-- BEGIN:demo (x) -->\n'+body+b'<!-- END:demo -->\n')
            _,items,notes=d.plan(root,home,'blocks',managed=(planner.plan,published.__getitem__))
            return dict((p,new) for p,_old,new in items)[target],notes
        data,notes=outcome(row,b'OLD\n')
        self.assertIn(b'NEW',data); self.assertIn(b'MINE',data); self.assertEqual(notes,[])
        for body,mapping in ((b'HAND EDITED\n',row),(b'OLD\n',{k:v for k,v in row.items() if k!='previous_source'})):
            data,notes=outcome(mapping,body)
            self.assertIn(body,data); self.assertEqual(notes,[('RULE CONFLICT','T.md','demo')])
        with self.assertRaises(ValueError): outcome(dict(row,previous_source='../old.md'),b'OLD\n')
    def test_all_mapping_tampering_and_outside_bytes(self):
        root=self.p/'rules'; home=self.p/'home'; root.mkdir();home.mkdir()
        mapping=d.contract(ROOT); (root/'sync-contract.json').write_text(json.dumps(mapping))
        for source in ({r['source'] for r in mapping['blocks']} | set(d.DERIVED_RULES.values())):
            (root/source).write_bytes(b'NEW '+source.encode()+b'\n')
        (root/'global-rules.md').write_bytes(b''.join(f'<!-- BEGIN:global-rules-{section} -->\n'.encode()+(root/source).read_bytes()+f'<!-- END:global-rules-{section} -->\n'.encode() for section,source in d.DERIVED_RULES.items())+b'<!-- BEGIN:global-rules-cursor -->\nNever use Cursor cloud agents.\n<!-- END:global-rules-cursor -->\n')
        for dest,src in d.DERIVED_COPIES.items():
            (root/dest).write_bytes(d.compose_cursor_user_rules((root/src).read_bytes(), (root/'global-rules.md').read_bytes()) if dest=='cursor-user-rules.txt' else (root/src).read_bytes())
        for row in mapping['blocks']:
            target=home/row['target'];target.parent.mkdir(parents=True,exist_ok=True)
            previous=target.read_bytes() if target.exists() else b'OUTSIDE\r\n'
            target.write_bytes(previous+d.marker(row['name'],row['source'])+b'\r\n'+(root/row['source']).read_bytes().replace(b'\n',b'\r\n')+f"<!-- END:{row['name']} -->\r\n".encode())
        for row in mapping['blocks']:
            target=home/row['target']; original=target.read_bytes(); name=row['name']
            lines,a,b=d.span(original,f'<!-- BEGIN:{name} '.encode(),f'<!-- END:{name} -->'.encode(),True)
            target.write_bytes(b''.join(lines[:a+1])+b'TAMPER\r\n'+b''.join(lines[b:]))
            sources,items,_n=d.plan(root,home,'all')
            changed=[(p,old,new) for p,old,new in items if old!=new]
            self.assertEqual(len(changed),1,row); self.assertEqual(changed[0][0],target)
            self.assertEqual(changed[0][2],original)
            target.write_bytes(original)
        # Mutually changing both curated source and targets cannot hide master derivation drift.
        (root/'curated-supermemory-saving.md').write_bytes(b'INCONSISTENT\n')
        _,items,_n=d.plan(root,home,'all')
        self.assertTrue(any(p==root/'curated-supermemory-saving.md' and old!=new for p,old,new in items))
    def test_optional_target_skips_when_file_missing_but_not_when_unmarked(self):
        root=self.p/'rules2'; home=self.p/'home2'; root.mkdir();home.mkdir()
        mapping={'version':1,'expected_block_count':2,'blocks':[
            {'name':'josh-rules-core','source':'core.md','target':'req/AGENTS.md'},
            {'name':'josh-rules-core','source':'core.md','target':'opt/AGENTS.md','optional':True}]}
        (root/'sync-contract.json').write_text(json.dumps(mapping)); (root/'core.md').write_bytes(b'CORE\n')
        for f in d.DERIVED_RULES.values():
            if f!='core.md': (root/f).write_bytes(b'X\n')
        (root/'global-rules.md').write_bytes(b''.join(f'<!-- BEGIN:global-rules-{k} -->\n'.encode()+(root/f).read_bytes()+f'<!-- END:global-rules-{k} -->\n'.encode() for k,f in d.DERIVED_RULES.items())+b'<!-- BEGIN:global-rules-cursor -->\nNever use Cursor cloud agents.\n<!-- END:global-rules-cursor -->\n')
        for dest,src in d.DERIVED_COPIES.items():
            (root/dest).write_bytes(d.compose_cursor_user_rules((root/src).read_bytes(), (root/'global-rules.md').read_bytes()) if dest=='cursor-user-rules.txt' else (root/src).read_bytes())
        (home/'req').mkdir()
        (home/'req/AGENTS.md').write_bytes(d.marker('josh-rules-core','core.md')+b'\nOLD\n<!-- END:josh-rules-core -->\n')
        _,items,notes=d.plan(root,home,'all')
        self.assertIn(('SKIPPED','opt/AGENTS.md','josh-rules-core'),notes)
        self.assertFalse((home/'opt').exists()); self.assertIn(home/'req/AGENTS.md',[p for p,_,_ in items]); self.assertNotIn(home/'opt/AGENTS.md',[p for p,_,_ in items])
        # A present optional file without markers is still an error.
        (home/'opt').mkdir(); (home/'opt/AGENTS.md').write_bytes(b'no markers\n')
        with self.assertRaisesRegex(ValueError,'MARKERS INVALID'): d.plan(root,home,'all')
        # A present optional file with markers is updated like any other row.
        (home/'opt/AGENTS.md').write_bytes(d.marker('josh-rules-core','core.md')+b'\nOLD\n<!-- END:josh-rules-core -->\n')
        _,items,notes=d.plan(root,home,'all')
        self.assertFalse(notes); self.assertIn(home/'opt/AGENTS.md',[p for p,o,n in items if o!=n])
        # A non-optional missing file still fails closed.
        mapping['blocks'][1].pop('optional'); (root/'sync-contract.json').write_text(json.dumps(mapping))
        (home/'opt/AGENTS.md').unlink()
        with self.assertRaises(FileNotFoundError): d.plan(root,home,'all')
        mapping['blocks'][1]['optional']='yes'; (root/'sync-contract.json').write_text(json.dumps(mapping))
        with self.assertRaises(ValueError): d.contract(root)
    def test_absent_target_fails_closed(self):
        root=self.p/'rules';home=self.p/'home';root.mkdir();home.mkdir()
        (root/'sync-contract.json').write_bytes((ROOT/'sync-contract.json').read_bytes())
        (root/'codex-subagent-rule.md').write_bytes(b'NEW POLICY\n')
        with self.assertRaises(FileNotFoundError): d.plan(root,home,'codex-subagents')
        self.assertFalse((home/'.codex/AGENTS.md').exists())
    def test_effective_inventory_padding_import_dedup_cycle(self):
        spec=importlib.util.spec_from_file_location('inventory',ROOT/'inspect-rule-context.py'); inv=importlib.util.module_from_spec(spec);spec.loader.exec_module(inv)
        imported=self.p/'import.md'; imported.write_bytes(b'IMPORTED')
        main=self.p/'main.md';main.write_bytes(b'@import.md\n@import.md\n')
        allowed={main.resolve(),imported.resolve()}
        initial,_=inv.expand(main,allowed);self.assertEqual(initial,len(main.read_bytes())+len(imported.read_bytes()))
        main.write_bytes(main.read_bytes()+b'OUTSIDE PADDING')
        padded,_=inv.expand(main,allowed);self.assertEqual(padded-initial,len(b'OUTSIDE PADDING'))
        imported.write_bytes(b'@main.md\n')
        with self.assertRaisesRegex(ValueError,'cycle'): inv.expand(main,allowed)
    def test_contract_parses_exact_expected_bytes(self):
        from unittest.mock import patch
        original=(ROOT/'sync-contract.json').read_bytes()
        # An explicit expected snapshot must be parsed without any second read.
        with patch.object(Path,'read_bytes',side_effect=AssertionError('second read')):
            self.assertEqual(d.contract(ROOT,original)['expected_block_count'],29)
    def test_windows_reparse_flag_on_ancestor_refused(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        original=Path.lstat
        def lstat(p):
            if p==self.p:return SimpleNamespace(st_mode=0o40755,st_file_attributes=0x400)
            return original(p)
        with patch.object(Path,'lstat',lstat):
            with self.assertRaisesRegex(ValueError,'reparse'): d.safe_path(self.a)
            with self.assertRaisesRegex(ValueError,'reparse'): d.temporary(self.a,b'NEW')
        self.assertEqual(self.a.read_bytes(),b'old a')
    def test_local_and_all_share_source_lock(self):
        from unittest.mock import patch
        # Real held source lock refuses either mutating scope before planning.
        with d.lock(self.p/'.rules-sync-lock'):
            with patch.object(d,'plan',side_effect=AssertionError('planned before lock')):
                for scope in ('local','all','codex-subagents'):
                    with self.assertRaisesRegex(ValueError,'lock busy'): d.run(self.p,self.p,scope)
    def test_reparse_introduced_before_replace_refused(self):
        from unittest.mock import patch
        real=d.safe_path
        calls=0
        def check(p):
            nonlocal calls
            if p==self.a:
                calls+=1
                if calls>=3:raise ValueError('fixture reparse introduced')
            real(p)
        with patch.object(d,'safe_path',check):
            with self.assertRaisesRegex(ValueError,'reparse'):d.apply({self.a:b'old a',self.b:b'old b'},self.items())
        self.assertEqual(self.a.read_bytes(),b'old a')
    def test_lifecycle_argument_table_without_hook_replay(self):
        import subprocess
        source=(ROOT/'test-agent-setup-e2e.mjs').read_text()
        expression=next(line for line in source.splitlines() if line.startswith('const OFFLINE ='))
        script="const vm=require('node:vm');const expression="+json.dumps(expression)+";const cases=[[[],true],[['--offline'],true],[['--replay-local-lifecycle'],false],[['--offline','--replay-local-lifecycle'],true],[['--unknown'],true]];for(const [args,want] of cases){const actual=vm.runInNewContext(expression+';OFFLINE',{process:{argv:['node','fixture',...args]}});if(actual!==want)process.exit(1);}"
        result=subprocess.run(['node','-e',script],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

NL=bytes([10])
class SkillsDelivery(unittest.TestCase):
    def setUp(self):
        self.p=isolated_fixture(self); self.root=self.p/'rules'; self.home=self.p/'home'
        (self.root/'skills/x').mkdir(parents=True); self.home.mkdir()
        self.src=self.root/'skills/x/SKILL.md'; self.src.write_bytes(b'v2'+NL)
        self.t1=self.home/'a/skills/x/SKILL.md'; self.t2=self.home/'b/skills/x/SKILL.md'
        for t in (self.t1,self.t2): t.parent.mkdir(parents=True)
        self.contract={'version':1,'skills':[{'name':'x','source':'skills/x/SKILL.md','targets':['a/skills/x/SKILL.md','b/skills/x/SKILL.md','c/skills/x/SKILL.md'],'known_previous_sha256':[d.sha(b'v1'+NL)]}]}
        (self.root/'skills-contract.json').write_text(json.dumps(self.contract))
    def run_skills(self): return d.run(self.root,self.home,'skills')
    def test_known_previous_is_updated_unknown_is_conflict_absent_skipped(self):
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'agents own newer improvement'+NL)
        self.assertEqual(self.run_skills(),1)
        self.assertEqual(self.t1.read_bytes(),b'v2'+NL)
        self.assertEqual(self.t2.read_bytes(),b'agents own newer improvement'+NL)
        self.assertFalse((self.home/'c').exists())
    def test_a_skipped_skill_is_left_alone_and_an_unknown_name_is_refused(self):
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'v1'+NL); self.addCleanup(setattr,d,'SKIP_SKILLS',d.SKIP_SKILLS)
        d.SKIP_SKILLS=frozenset({'x'}); self.assertEqual(self.run_skills(),0)
        self.assertEqual((self.t1.read_bytes(),self.t2.read_bytes()),(b'v1'+NL,)*2)
        d.SKIP_SKILLS=frozenset({'y'})
        with self.assertRaises(ValueError): self.run_skills()
        import subprocess, sys
        got=subprocess.run([sys.executable,'-B',d.__file__,'--check','--scope','local','--skip-skill','x'],capture_output=True,text=True)
        self.assertEqual(got.returncode,2); self.assertIn('--skip-skill needs',got.stderr)
    def test_last_delivered_updates_then_later_edit_is_a_conflict(self):
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'v2'+NL)
        self.run_skills()
        self.src.write_bytes(b'v3'+NL); self.run_skills()
        self.assertEqual(self.t1.read_bytes(),b'v3'+NL); self.assertEqual(self.t2.read_bytes(),b'v3'+NL)
        self.t1.write_bytes(b'agent edit after delivery'+NL); self.src.write_bytes(b'v4'+NL); self.run_skills()
        self.assertEqual(self.t1.read_bytes(),b'agent edit after delivery'+NL); self.assertEqual(self.t2.read_bytes(),b'v4'+NL)
    def test_install_recorded_under_a_legacy_entry_name_is_an_upgrade_not_a_conflict(self):
        # Synthetic record: the entry was once delivered as 'x-old'; its recorded hash is not in known_previous_sha256.
        self.contract['skills'][0]['legacy_names']=['x-old']; (self.root/'skills-contract.json').write_text(json.dumps(self.contract))
        old=b'old unified-away copy'+NL
        self.t1.write_bytes(old)
        (self.root/'skills-delivery-state.json').write_text(json.dumps({'x-old|a/skills/x/SKILL.md':d.sha(old)}))
        self.t2.write_bytes(b'unrecorded local edit'+NL)
        notes=[n for n in d.skills_plan(self.root,self.home,lambda p:p.read_bytes(),lambda p:p.read_bytes(),{}) if n[2] in ('a/skills/x/SKILL.md','b/skills/x/SKILL.md')]
        self.assertEqual([(n[0],n[2]) for n in notes],[('deliver','a/skills/x/SKILL.md'),('CONFLICT','b/skills/x/SKILL.md')])
        self.assertEqual(self.run_skills(),1)
        self.assertEqual(self.t1.read_bytes(),b'v2'+NL)
    def test_without_legacy_names_the_old_key_is_a_conflict(self):
        old=b'old unified-away copy'+NL; self.t1.write_bytes(old)
        (self.root/'skills-delivery-state.json').write_text(json.dumps({'x-old|a/skills/x/SKILL.md':d.sha(old)}))
        n=[n for n in d.skills_plan(self.root,self.home,lambda p:p.read_bytes(),lambda p:p.read_bytes(),{}) if n[2]=='a/skills/x/SKILL.md']
        self.assertEqual(n[0][0],'CONFLICT')
    def test_check_writes_nothing(self):
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'other'+NL)
        d.run(self.root,self.home,'skills',True)
        self.assertEqual(self.t1.read_bytes(),b'v1'+NL); self.assertFalse((self.root/'skills-delivery-state.json').exists())
    def test_unsafe_path_refused(self):
        self.contract['skills'][0]['targets']=['../evil/SKILL.md']; (self.root/'skills-contract.json').write_text(json.dumps(self.contract))
        with self.assertRaisesRegex(ValueError,'unsafe'): self.run_skills()
    def test_rooted_and_drive_paths_refused_and_duplicates_refused(self):
        for bad in ('/abs/SKILL.md','C:/x/SKILL.md','a/../../x/SKILL.md'):
            self.contract['skills'][0]['targets']=[bad]; (self.root/'skills-contract.json').write_text(json.dumps(self.contract))
            with self.assertRaisesRegex(ValueError,'unsafe'): self.run_skills()
        self.contract['skills'][0]['targets']=['a/skills/x/SKILL.md','a/skills/x/SKILL.md']; (self.root/'skills-contract.json').write_text(json.dumps(self.contract))
        with self.assertRaisesRegex(ValueError,'duplicate'): self.run_skills()
    def test_conflict_makes_check_and_sync_exit_nonzero_but_still_updates_the_rest(self):
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'agents own newer improvement'+NL)
        self.assertEqual(d.run(self.root,self.home,'skills',True),1)
        self.assertEqual(self.t1.read_bytes(),b'v1'+NL)
        self.assertEqual(self.run_skills(),1)
        self.assertEqual(self.t1.read_bytes(),b'v2'+NL); self.assertEqual(self.t2.read_bytes(),b'agents own newer improvement'+NL)
    def test_crlf_target_keeps_crlf(self):
        self.t1.write_bytes(b'v1'+bytes([13,10])); self.t2.write_bytes(b'v2'+NL)
        self.assertEqual(self.run_skills(),0)
        self.assertEqual(self.t1.read_bytes(),b'v2'+bytes([13,10]))
    def test_failed_apply_records_no_state(self):
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'v1'+NL)
        calls=[]
        real=d.apply
        def failing(sources,items): raise OSError('late failure')
        d.apply=failing
        try:
            with self.assertRaises(OSError): self.run_skills()
        finally: d.apply=real
        self.assertFalse((self.root/'skills-delivery-state.json').exists())
        self.assertEqual(self.t1.read_bytes(),b'v1'+NL)
    def test_install_missing_flag_creates_target_and_records_state(self):
        c_path=self.home/'c/skills/x/SKILL.md'
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'v2'+NL)
        self.assertEqual(d.run(self.root,self.home,'skills',check=True,install_missing=True),1)
        self.assertFalse(c_path.exists())
        self.assertFalse((self.root/'skills-delivery-state.json').exists())
        self.assertEqual(d.run(self.root,self.home,'skills',install_missing=True),0)
        self.assertEqual(c_path.read_bytes(),b'v2'+NL)
        state=json.loads((self.root/'skills-delivery-state.json').read_text())
        self.assertEqual(state['x|c/skills/x/SKILL.md'],d.sha(b'v2'+NL))
    def test_declarative_install_if_missing_only_creates_declared_entries(self):
        (self.root/'skills/y').mkdir(parents=True)
        (self.root/'skills/y/SKILL.md').write_bytes(b'y1'+NL)
        self.contract['skills']=[
            {'name':'x','source':'skills/x/SKILL.md','targets':['c/skills/x/SKILL.md'],'known_previous_sha256':[]},
            {'name':'y','source':'skills/y/SKILL.md','targets':['d/skills/y/SKILL.md'],'install_if_missing':True,'known_previous_sha256':[]},
        ]
        (self.root/'skills-contract.json').write_text(json.dumps(self.contract))
        self.assertEqual(d.run(self.root,self.home,'skills',check=True),1)
        self.assertFalse((self.home/'d/skills/y/SKILL.md').exists())
        self.assertEqual(self.run_skills(),0)
        self.assertFalse((self.home/'c/skills/x/SKILL.md').exists())
        self.assertEqual((self.home/'d/skills/y/SKILL.md').read_bytes(),b'y1'+NL)
    def test_install_missing_refuses_peer_creation_at_publish(self):
        from unittest.mock import patch
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'v2'+NL)
        c_path=self.home/'c/skills/x/SKILL.md'
        sources,items,_=d.plan(self.root,self.home,'skills',install_missing=True)
        real_link=os.link
        def peer_creates_target(src,dst):
            self.assertEqual(dst,c_path)
            self.assertEqual(self.t1.read_bytes(),b'v2'+NL)
            with dst.open('xb') as handle: handle.write(b'peer bytes')
            real_link(src,dst)
        with patch.object(d.os,'link',side_effect=peer_creates_target):
            with self.assertRaises(FileExistsError): d.apply(sources,items)
        self.assertEqual(c_path.read_bytes(),b'peer bytes')
        self.assertEqual(self.t1.read_bytes(),b'v1'+NL)
        self.assertEqual(list(self.home.rglob('.rules-sync-*')),[])

    def test_install_missing_rollback_removes_newly_created_target(self):
        self.t1.write_bytes(b'v1'+NL); self.t2.write_bytes(b'v1'+NL)
        c_path=self.home/'c/skills/x/SKILL.md'
        real_replace=os.replace
        def fail_on_t2(src,dst):
            if dst==self.t2:
                self.assertEqual(c_path.read_bytes(),b'v2'+NL)
                raise OSError('late install failure')
            real_replace(src,dst)
        sources,items,_=d.plan(self.root,self.home,'skills',install_missing=True)
        with self.assertRaisesRegex(OSError,'late install failure'):
            d.apply(sources,reversed(items),replace=fail_on_t2)
        self.assertFalse(c_path.exists())
        self.assertEqual(self.t1.read_bytes(),b'v1'+NL)
        self.assertEqual(self.t2.read_bytes(),b'v1'+NL)

class DeliveredHashesTests(unittest.TestCase):
    def setUp(self):
        self.p=isolated_fixture(self); self.root=self.p/'rules'; self.home=self.p/'home'
        self.root.mkdir(); self.home.mkdir()
        mapping=d.contract(ROOT); (self.root/'sync-contract.json').write_text(json.dumps(mapping))
        for source in ({r['source'] for r in mapping['blocks']} | set(d.DERIVED_RULES.values())):
            (self.root/source).write_bytes(b'CONTENT '+source.encode()+NL)
        (self.root/'global-rules.md').write_bytes(b''.join(
            f'<!-- BEGIN:global-rules-{sec} -->\n{sec.upper()}\n<!-- END:global-rules-{sec} -->\n'.encode()
            for sec in d.DERIVED_RULES)+b'<!-- BEGIN:global-rules-cursor -->\nNever use Cursor cloud agents.\n<!-- END:global-rules-cursor -->\n')
        for dest,src in d.DERIVED_COPIES.items():
            (self.root/dest).write_bytes(d.compose_cursor_user_rules((self.root/src).read_bytes(), (self.root/'global-rules.md').read_bytes()) if dest=='cursor-user-rules.txt' else (self.root/src).read_bytes())
        for row in mapping['blocks']:
            target=self.home/row['target']; target.parent.mkdir(parents=True,exist_ok=True)
            prev=target.read_bytes() if target.exists() else b''
            target.write_bytes(prev+d.marker(row['name'],row['source'])+NL+b'OLD'+NL+f"<!-- END:{row['name']} -->".encode()+NL)
    def test_delivered_hashes_ring_buffer_recorded_and_capped_at_50(self):
        dh=self.p/'delivered-hashes.json'
        dh.write_text(json.dumps({'core.md':[f'{i:064x}' for i in range(50)]}))
        prev=os.environ.get('RULES_DELIVERED_HASHES')
        os.environ['RULES_DELIVERED_HASHES']=str(dh)
        try:
            self.assertEqual(d.run(self.root,self.home,'all'),0)
        finally:
            if prev is None: os.environ.pop('RULES_DELIVERED_HASHES',None)
            else: os.environ['RULES_DELIVERED_HASHES']=prev
        recorded=json.loads(dh.read_text())
        self.assertEqual(len(recorded['core.md']),50)
        self.assertEqual(recorded['core.md'][-1],d.sha((self.root/'core.md').read_bytes()))
        self.assertNotIn(f'{0:064x}',recorded['core.md'])
    def test_delivered_hashes_empty_or_unwritable_skips_silently(self):
        prev=os.environ.get('RULES_DELIVERED_HASHES')
        try:
            os.environ['RULES_DELIVERED_HASHES']=''
            self.assertEqual(d.run(self.root,self.home,'all'),0)
            os.environ['RULES_DELIVERED_HASHES']=str(self.p)
            self.assertEqual(d.run(self.root,self.home,'all'),0)
        finally:
            if prev is None: os.environ.pop('RULES_DELIVERED_HASHES',None)
            else: os.environ['RULES_DELIVERED_HASHES']=prev

class HardLinesCompositionTests(unittest.TestCase):
    def write_master(self, overrides=None, omit=()):
        sections = {sec: f'{sec.upper()}\n'.encode() for sec in d.DERIVED_RULES}
        sections['hard-lines'] = b'## Authority & hard lines\n- Hard rule.\n'
        sections['core'] = b'# Core\n\n<!-- INCLUDE:hard-lines.md -->\n\n## Ops\n- Op.\n'
        sections['cursor'] = b'## Cursor\n- Never use Cursor cloud agents.\n'
        if overrides:
            sections.update(overrides)
        parts = []
        for sec, body in sections.items():
            if sec in omit:
                continue
            parts.append(f'<!-- BEGIN:global-rules-{sec} -->\n'.encode() + body + f'<!-- END:global-rules-{sec} -->\n'.encode())
        (self.root / 'global-rules.md').write_bytes(b''.join(parts))

    def setUp(self):
        self.p=isolated_fixture(self); self.root=self.p/'rules'; self.home=self.p/'home'
        self.root.mkdir(); self.home.mkdir()
        self.write_master()
        for name in (*d.DERIVED_RULES.values(), *d.DERIVED_COPIES.keys()):
            (self.root/name).write_bytes(b'OLD\n')

    def test_single_source_generates_hard_lines_core_and_every_rule_copy(self):
        self.assertEqual(d.run(self.root,self.home,'local'),0)
        expected_core = b'# Core\n\n## Authority & hard lines\n- Hard rule.\n\n## Ops\n- Op.\n'
        self.assertEqual((self.root/'hard-lines.md').read_bytes(),b'## Authority & hard lines\n- Hard rule.\n')
        self.assertEqual((self.root/'core.md').read_bytes(),expected_core)
        self.assertEqual((self.root/'cursor-user-rules.txt').read_bytes(),
                         d.compose_cursor_user_rules(expected_core, (self.root/'global-rules.md').read_bytes()))
        self.assertIn(b'Never use Cursor cloud agents.', (self.root/'cursor-user-rules.txt').read_bytes())
        for sec, fname in d.DERIVED_RULES.items():
            if sec not in ('hard-lines', 'core'):
                self.assertEqual((self.root/fname).read_bytes(), f'{sec.upper()}\n'.encode())
        self.assertEqual(d.run(self.root,self.home,'local',check=True),0)

        # Updating hard-lines in global-rules.md alone updates hard-lines.md, core.md and cursor-user-rules.txt.
        self.write_master({'hard-lines': b'## Authority & hard lines\n- Updated hard rule.\n'})
        self.assertEqual(d.run(self.root,self.home,'local',check=True),1)
        self.assertEqual(d.run(self.root,self.home,'local'),0)
        self.assertIn(b'Updated hard rule.',(self.root/'hard-lines.md').read_bytes())
        self.assertIn(b'Updated hard rule.',(self.root/'core.md').read_bytes())
        self.assertIn(b'Updated hard rule.',(self.root/'cursor-user-rules.txt').read_bytes())

        # Hand-editing any generated copy is caught by --check and restored by local sync.
        for fname in (*d.DERIVED_RULES.values(), *d.DERIVED_COPIES.keys()):
            orig = (self.root/fname).read_bytes()
            (self.root/fname).write_bytes(b'TAMPERED\n')
            self.assertEqual(d.run(self.root,self.home,'local',check=True),1,fname)
            self.assertEqual(d.run(self.root,self.home,'local'),0,fname)
            self.assertEqual((self.root/fname).read_bytes(),orig,fname)

    def test_empty_or_missing_derived_sections_fail_closed(self):
        self.write_master({'hard-lines': b'   \n'})
        with self.assertRaisesRegex(ValueError,'HARD LINES EMPTY'):
            d.plan(self.root,self.home,'local')
        self.write_master(omit=('hard-lines',))
        with self.assertRaisesRegex(ValueError,'MARKERS INVALID'):
            d.plan(self.root,self.home,'local')
        self.write_master(omit=('core-facts',))
        with self.assertRaisesRegex(ValueError,'MARKERS INVALID'):
            d.plan(self.root,self.home,'local')

    def test_repeated_include_marker_rejected(self):
        self.write_master({'core': b'<!-- INCLUDE:hard-lines.md -->\n<!-- INCLUDE:hard-lines.md -->\n'})
        with self.assertRaisesRegex(ValueError,'REPEATED'):
            d.plan(self.root,self.home,'local')

if __name__=='__main__': unittest.main()
