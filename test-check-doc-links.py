#!/usr/bin/env python3
"""Offline test for check-doc-links.py. Run: python test-check-doc-links.py"""
import importlib.util, io, contextlib, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('cdl', Path(__file__).with_name('check-doc-links.py'))
cdl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cdl)


def run(args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cdl.main(args)
    return code, out.getvalue()


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'scripts').mkdir()
        (self.root / 'scripts' / 'ok.py').write_text('print(1)')
        (self.root / 'other.md').write_text('hi')

    def tearDown(self):
        self.tmp.cleanup()

    def doc(self, text):
        p = self.root / 'doc.md'
        p.write_text(text, encoding='utf-8')
        return str(p)

    def test_clean_doc_passes(self):
        d = self.doc(f"See [other](other.md) and `python scripts/ok.py` and `{self.root}`.\n")
        code, out = run([d])
        self.assertEqual(code, 0, out)

    def test_dead_link_path_and_command(self):
        d = self.doc("[x](gone.md)\nRun `python scripts/missing.py`.\nSee C:\\no\\such\\folder\\file.txt now.\n")
        code, out = run([d, '--json'])
        self.assertEqual(code, 1)
        kinds = sorted(r['kind'] for r in __import__('json').loads(out))
        self.assertEqual(kinds, ['dead-command', 'dead-link', 'dead-path'])

    def test_checkout_links_fail_only_for_missing_in_checkout_links(self):
        doc = self.doc(
            "Service is currently healthy.\n"
            "[existing](with%20space.md) [outside](../external.md)\n"
            "The old [target](missing.md) was removed.\n"
            "Run `python scripts/missing.py`.\n"
        )
        (self.root / 'with space.md').touch()
        with patch.object(cdl, 'RULES_CHECKOUT', str(self.root)), contextlib.redirect_stderr(io.StringIO()) as stderr:
            code, out = run([doc, str(self.root / '..' / 'installed.md'), '--checkout-links', '--status'])
            self.assertEqual(code, 1, out)
            self.assertIn('dead-link: missing.md', out)
            self.assertIn('warn-outside-checkout: ../external.md', out)
            self.assertIn('warn-status-claim:', out)
            self.assertIn('skipped scan target', stderr.getvalue())
            self.assertNotIn('with%20space.md', out)
            self.assertNotIn('scripts/missing.py', out)
            (self.root / 'missing.md').touch()
            self.assertEqual(run([doc, '--checkout-links', '--status'])[0], 0)

    def test_placeholders_and_history_skipped(self):
        d = self.doc("Save to C:\\Backups\\claude-work\\<task>\\x.md and C:\\logs\\*.log\n"
                     "The old path C:\\gone\\before.txt was removed.\n")
        self.assertEqual(run([d])[0], 0)

    def test_onedrive_instruction_flagged_but_negation_ok(self):
        d = self.doc("Save working files to OneDrive.\nNever write working files to OneDrive.\nRead-only OneDrive mirror; inspect OneDrive logs.\n")
        code, out = run([d, '--onedrive', '--json'])
        res = __import__('json').loads(out)
        self.assertEqual([r['line'] for r in res], [1])

    def test_appdata_home_relative_path_resolves(self):
        import os
        rel = next((p for p in (Path.home() / 'AppData').rglob('*.json') if p.is_file()), None)
        if rel is None:
            self.skipTest('no json file under ~/AppData')
        d = self.doc(f"Config: `{rel.relative_to(Path.home()).as_posix()}`.\n")
        self.assertEqual(run([d])[0], 0)

    def test_allowlist(self):
        d = self.doc("See C:\\gone\\x.txt\n")
        a = self.root / 'allow.txt'
        a.write_text('C:\\gone\\x.txt\n')
        self.assertEqual(run([d, '--allow', str(a)])[0], 0)

    def test_no_args_is_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cdl.main([]), 2)

    def test_history_words_like_archive_no_longer_hide_dead_links(self):
        d = self.doc("See [r](archive/nope.md) until later and `python scripts/gone.py`.\nThe old file C:\\gone\\was.txt was removed.\n")
        code, out = run([d, '--json'])
        kinds = sorted(r['kind'] for r in __import__('json').loads(out))
        self.assertEqual(kinds, ['dead-command', 'dead-link'])

    def test_missing_list_or_allow_file_is_usage_error(self):
        d = self.doc('x')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cdl.main([d, '--allow', str(self.root / 'nope.txt')]), 2)
            self.assertEqual(cdl.main(['--list', str(self.root / 'nope.txt')]), 2)

    def test_folder_named_like_a_document_is_ignored(self):
        (self.root / 'sub').mkdir()
        (self.root / 'sub' / 'x.md').mkdir()
        (self.root / 'sub' / 'ok.md').write_text('fine')
        self.assertEqual(run([str(self.root / 'sub')])[0], 0)

    def test_scoped_allow_applies_to_one_document_only(self):
        a = self.root / 'a.md'
        b = self.root / 'b.md'
        a.write_text('See C:\\gone\\x.txt\n')
        b.write_text('See C:\\gone\\x.txt\n')
        al = self.root / 'allow.txt'
        al.write_text('# comment\na.md::C:\\gone\\x.txt\n')
        code, out = run([str(a), str(b), '--allow', str(al), '--json'])
        docs = [Path(r['doc']).name for r in __import__('json').loads(out)]
        self.assertEqual(docs, ['b.md'])

    def test_path_with_spaces(self):
        (self.root / 'Program Files').mkdir()
        d = self.doc(f"Tool at {self.root}{chr(92)}Program Files is here.\n")
        self.assertEqual(run([d])[0], 0)

    def test_delimited_windows_paths_use_the_whole_literal(self):
        present = self.root / 'My Drive' / 'a folder with several words'
        present.mkdir(parents=True)
        ref = r'G:\My Drive\a folder with several words'
        for delimiter in ('`', "'", '"'):
            with self.subTest(delimiter=delimiter):
                doc = self.doc(f'Open {delimiter}{ref}{delimiter} for details.\n')
                code, out = run([doc, '--map', f'G:/={self.root}', '--json'])
                self.assertEqual(code, 0, out)

    def test_delimited_missing_path_is_not_hidden_by_existing_prefix(self):
        (self.root / 'My').mkdir()
        missing = r'G:\My Drive\missing folder'
        doc = self.doc(f'Open `{missing}` or "G:\\other missing".\n')
        code, out = run([doc, '--map', f'G:/={self.root}', '--json'])
        self.assertEqual(code, 1, out)
        self.assertEqual([r['ref'] for r in __import__('json').loads(out)],
                         [missing, r'G:\other missing'])

    def test_nested_markdown_links_do_not_use_the_scan_base(self):
        (self.root / 'other.md').touch()
        nested = self.root / 'docs'
        nested.mkdir()
        doc = nested / 'guide.md'
        doc.write_text('[missing](other.md) [present](../other.md)', encoding='utf-8')
        code, out = run([str(doc), '--base', str(self.root), '--json'])
        self.assertEqual(code, 1, out)
        self.assertEqual([(r['kind'], r['ref']) for r in __import__('json').loads(out)],
                         [('dead-link', 'other.md')])

    def test_home_markdown_link_resolves_from_home(self):
        (self.root / 'notes').mkdir()
        (self.root / 'notes' / 'present.md').touch()
        with patch.object(Path, 'home', return_value=self.root), patch.dict('os.environ', {'HOME': str(self.root), 'USERPROFILE': str(self.root)}):
            doc = self.doc('[present](~/notes/present.md) [missing](~/notes/missing.md)')
            code, out = run([doc, '--json'])
        self.assertEqual(code, 1, out)
        found = [(r['kind'], r['ref']) for r in __import__('json').loads(out)]
        self.assertEqual(sorted(found), [('dead-link', '~/notes/missing.md'), ('dead-path', '~/notes/missing.md')])

    def test_relative_tilde_filename_link_resolves_from_doc_dir(self):
        nested = self.root / 'docs'
        nested.mkdir()
        (nested / '~backup.md').touch()
        doc = nested / 'guide.md'
        doc.write_text('[local](~backup.md) [missing](~missing.md)', encoding='utf-8')
        home = self.root / 'home'
        home.mkdir()
        with patch.object(Path, 'home', return_value=home), patch.dict('os.environ', {'HOME': str(home), 'USERPROFILE': str(home)}):
            code, out = run([str(doc), '--base', str(home), '--json'])
        self.assertEqual(code, 1, out)
        self.assertEqual([(r['kind'], r['ref']) for r in __import__('json').loads(out)],
                         [('dead-link', '~missing.md')])

    def test_delimited_home_path_does_not_stop_at_existing_directory(self):
        (self.root / 'work').mkdir()
        (self.root / 'work files').mkdir()
        (self.root / 'work files' / 'present.txt').touch()
        with patch.object(Path, 'home', return_value=self.root), patch.dict('os.environ', {'HOME': str(self.root), 'USERPROFILE': str(self.root)}):
            doc = self.doc('Read `~/work files/missing.txt` or "~/work files/present.txt".')
            code, out = run([doc, '--json'])
        self.assertEqual(code, 1, out)
        self.assertEqual([r['ref'] for r in __import__('json').loads(out)], ['~/work files/missing.txt'])

    def test_backticked_windows_script_can_have_flags(self):
        script = self.root / 'script tools' / 'check.ps1'
        script.parent.mkdir()
        script.touch()
        doc = self.doc(r'Run `G:\script tools\check.ps1 -CheckOnly`.' + '\n')
        code, out = run([doc, '--map', f'G:/={self.root}', '--json'])
        self.assertEqual(code, 0, out)

    def test_backticked_windows_script_can_have_positional_arguments(self):
        (self.root / 'tool.exe').touch()
        for operand in ('input.txt', r'folder\input.ps1'):
            with self.subTest(operand=operand):
                doc = self.doc(f'Run `G:\\tool.exe {operand}`.\n')
                code, out = run([doc, '--map', f'G:/={self.root}', '--json'])
                self.assertEqual(code, 0, out)

    def test_backticked_windows_script_checks_absolute_arguments(self):
        (self.root / 'tool.exe').touch()
        doc = self.doc(r'Run `G:\tool.exe --config "G:\missing folder\config.json" G:\missing.txt`.' + '\n')
        code, out = run([doc, '--map', f'G:/={self.root}', '--json'])
        self.assertEqual(code, 1, out)
        self.assertEqual([r['ref'] for r in __import__('json').loads(out)],
                         [r'G:\missing folder\config.json', r'G:\missing.txt'])

    def test_backticked_windows_command_chain_checks_each_script(self):
        scripts = self.root / 'scripts'
        scripts.mkdir(exist_ok=True)
        for name in ('first.ps1', 'second.ps1'):
            (scripts / name).touch()
        doc = self.doc(r'Run `G:\scripts\first.ps1; G:\scripts\second.ps1`.' + '\n')
        args = [doc, '--map', f'G:/={self.root}', '--json']
        code, out = run(args)
        self.assertEqual(code, 0, out)
        (scripts / 'second.ps1').unlink()
        code, out = run(args)
        self.assertEqual(code, 1, out)
        self.assertEqual([r['ref'] for r in __import__('json').loads(out)],
                         [r'G:\scripts\second.ps1'])

    def test_backticked_windows_com_executable_can_have_arguments(self):
        tools = self.root / 'tools'
        tools.mkdir()
        (tools / 'chcp.com').touch()
        doc = self.doc(r'Run `G:\tools\chcp.com 65001`.' + '\n')
        code, out = run([doc, '--map', f'G:/={self.root}', '--json'])
        self.assertEqual(code, 0, out)

    def test_backticked_windows_command_does_not_stop_at_a_directory_extension(self):
        (self.root / 'Example.com').mkdir()
        folder = self.root / 'Example.com tools'
        folder.mkdir()
        script = folder / 'verify.ps1'
        script.touch()
        ref = r'G:\Example.com tools\verify.ps1'
        doc = self.doc(f'Run `{ref} -CheckOnly`.\n')
        args = [doc, '--map', f'G:/={self.root}', '--json']
        code, out = run(args)
        self.assertEqual(code, 0, out)
        script.unlink()
        code, out = run(args)
        self.assertEqual(code, 1, out)
        self.assertEqual([r['ref'] for r in __import__('json').loads(out)], [ref])

    def test_missing_windows_literal_without_extension_preserves_directory_names(self):
        ref = r'G:\Example.com tools\README'
        doc = self.doc(f'Open `{ref}`.\n')
        code, out = run([doc, '--map', f'G:/={self.root}', '--json'])
        self.assertEqual(code, 1, out)
        self.assertEqual([r['ref'] for r in __import__('json').loads(out)], [ref])

    def test_result_does_not_depend_on_current_folder(self):
        import os
        d = self.doc('See [x](scripts/ok.py)\n')  # resolves from the document's folder, not from cwd
        old = os.getcwd()
        os.chdir(tempfile.gettempdir())
        try:
            self.assertEqual(run([d])[0], 0)
        finally:
            os.chdir(old)
    def test_status_claim_warns_but_does_not_fail(self):
        d = self.doc('The relay is running and currently healthy.\n')
        code, out = run([d, '--status', '--json'])
        self.assertEqual(code, 0)
        self.assertEqual([r['kind'] for r in __import__('json').loads(out)], ['warn-status-claim'])
        d2 = self.doc('Live status: run status.ps1.\nThe relay is running.\n')
        self.assertEqual(__import__('json').loads(run([d2, '--status', '--json'])[1]), [])

    def test_conditional_is_down_does_not_warn_as_status_claim(self):
        d = self.doc(
            'If Paperclip is down, finish current work.\n'
            'Rule text (note: when the relay is down, retry).\n'
            'Check if the gateway is down before escalating.\n'
            'Unless the tunnel is down, use the PC listener.\n'
            'Paperclip is down right now.\n'
            'If the check fails, Paperclip is down.\n'
            'If Paperclip is down and currently unreachable, wait.\n'
            'While Paperclip is down, use fallback.\n'
        )
        code, out = run([d, '--status', '--json'])
        self.assertEqual(code, 0)
        res = __import__('json').loads(out)
        self.assertEqual([r['line'] for r in res], [5, 6, 7, 8])

    def test_map_lets_windows_paths_resolve_elsewhere(self):
        d = self.doc('See C:\\Users\\nobody\\scripts\\ok.py now.\n')
        self.assertEqual(run([d])[0], 1)
        try:
            code, out = run([d, '--map', 'C:/Users/nobody=' + str(self.root)])
        finally:
            cdl.MAPS.clear()
        self.assertEqual(code, 0, out)

    def test_psychsift_targets_and_refs_use_physical_repo(self):
        physical = self.root / 'Database'
        physical.mkdir()
        (physical / 'present.md').touch()
        (physical / 'AGENTS.md').write_text(
            'See `d:/repos/PSYCHSIFT/present.md` and `D:\\Repos\\PsychSift\\missing.md`.\n',
            encoding='utf-8',
        )
        targets = self.root / 'targets.txt'
        targets.write_text('D:\\Repos\\PsychSift\\AGENTS.md\n', encoding='utf-8')
        stat = Path.stat

        class JunctionError(OSError):
            winerror = 448

        def ssh_stat(path, *args, **kwargs):
            if str(path).replace('\\', '/').lower().startswith('d:/repos/psychsift/'):
                raise JunctionError('cannot traverse junction over SSH')
            return stat(path, *args, **kwargs)

        with patch.object(cdl, 'PSYCHSIFT_ROOT', str(physical)), patch.object(Path, 'stat', ssh_stat):
            code, out = run(['--list', str(targets), '--json'])
        self.assertEqual(code, 1, out)
        self.assertEqual([(r['doc'], r['kind'], r['ref']) for r in __import__('json').loads(out)],
                         [(str(physical / 'AGENTS.md'), 'dead-path', r'D:\Repos\PsychSift\missing.md')])

    def test_bad_map_is_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cdl.main([self.doc('x'), '--map', 'nonsense']), 2)

    def test_skills_mode(self):
        for root, body in (('a', 'old'), ('b', 'new')):
            (self.root / root / 'pr').mkdir(parents=True)
            (self.root / root / 'pr' / 'SKILL.md').write_text(f'---\nname: pr\ndescription: Use it\n---\n{body}\n')
        (self.root / 'a' / 'shell').mkdir()
        (self.root / 'a' / 'synced' / 'x').mkdir(parents=True)
        (self.root / 'a' / 'synced' / 'x' / 'SKILL.md').write_text('no front matter')
        code, out = run(['--skills', str(self.root / 'a'), str(self.root / 'b'), '--json'])
        self.assertEqual(code, 1)
        self.assertEqual(sorted(r['kind'] for r in __import__('json').loads(out)), ['collision-different-bytes', 'no-skill-md'])
    def test_map_requires_folder_boundary(self):
        d = self.doc('See C:\\Users\\joshs\\scripts\\ok.py now.\n')
        try:
            code, _ = run([d, '--map', 'C:/Users/jo=' + str(self.root)])
        finally:
            cdl.MAPS.clear()
        self.assertEqual(code, 1)  # 'jo' must not match 'joshs'

    def test_maps_do_not_leak_between_calls(self):
        d = self.doc('See C:\\Users\\nobody\\scripts\\ok.py now.\n')
        self.assertEqual(run([d, '--map', 'C:/Users/nobody=' + str(self.root)])[0], 0)
        self.assertEqual(run([d])[0], 1)

    def test_skills_front_matter_nested_and_kind_specific_allow(self):
        r = self.root / 'k'
        (r / 'cat' / 'vllm').mkdir(parents=True)
        (r / 'cat' / 'vllm' / 'SKILL.md').write_text('---\nname: serving-llms\ndescription: Use it\n---\n')
        (r / 'nofm').mkdir()
        (r / 'nofm' / 'SKILL.md').write_text('plain')
        code, out = run(['--skills', str(r), '--json'])
        self.assertEqual(sorted(x['kind'] for x in __import__('json').loads(out)), ['name-differs-from-folder', 'no-front-matter'])
        al = self.root / 'al.txt'
        al.write_text('skill::vllm::name-differs-from-folder\nskill::nofm::no-description\n')
        code, out = run(['--skills', str(r), '--allow', str(al), '--json'])
        self.assertEqual([x['kind'] for x in __import__('json').loads(out)], ['no-front-matter'])  # only the named kind is hidden

    def test_junction_alias_is_one_skill_not_a_collision(self):
        import os, subprocess
        real = self.root / 'real'
        (real / 'pr').mkdir(parents=True)
        (real / 'pr' / 'SKILL.md').write_text('---\nname: pr\ndescription: Use it\n---\nbody\n')
        alias = self.root / 'alias'
        try:
            if os.name == 'nt':
                subprocess.run(['cmd', '/c', 'mklink', '/J', str(alias), str(real)], check=True, capture_output=True)
            else:
                os.symlink(real, alias)
        except Exception:
            self.skipTest('cannot create a junction or symlink here')
        (real / 'pr' / 'SKILL.md').write_text('---\nname: pr\ndescription: Use it\n---\nbody\n')
        self.assertEqual(run(['--skills', str(real), str(alias)])[0], 0)
    def test_stale_wording_warns_and_history_lines_are_skipped(self):
        sw = self.root / 'stale.txt'
        sw.write_text('# comment\nexcluded work account => v9 D7\nbadline without arrow\n => empty phrase\n', encoding='utf-8')
        d = self.doc('The Excluded Work Account is untouched.\nThe excluded work account was retired in v9.\n')
        code, out = run([d, '--stale', str(sw), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0)  # warn-only
        self.assertEqual([(r['kind'], r['line']) for r in res], [('warn-stale-wording', 1)])
        self.assertEqual(res[0]['context'], 'v9 D7')

    def test_missing_stale_file_is_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cdl.main([self.doc('x'), '--stale', str(self.root / 'nope.txt')]), 2)

    def test_skill_that_ships_an_installer_is_a_warning_not_a_failure(self):
        r = self.root / 'ins'
        (r / 'tidy' / 'scripts').mkdir(parents=True)
        (r / 'tidy' / 'SKILL.md').write_text('---\nname: tidy\ndescription: Use it\n---\n')
        (r / 'tidy' / 'scripts' / 'deploy-everywhere.ps1').write_text('x')
        (r / 'tidy' / 'scripts' / 'helper.py').write_text('x')
        code, out = run(['--skills', str(r), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0)  # warn-only
        self.assertEqual([(x['kind'], x['ref']) for x in res], [('warn-skill-ships-installer', 'scripts/deploy-everywhere.ps1')])
        al = self.root / 'al2.txt'
        al.write_text('skill::tidy::warn-skill-ships-installer\n')
        self.assertEqual(__import__('json').loads(run(['--skills', str(r), '--allow', str(al), '--json'])[1]), [])

    def test_permission_error_path_is_explicit_warning_not_crash_or_dead(self):
        restricted = '~/restricted-door/app'
        d = self.doc(f"Service root: `{restricted}`.\n")
        orig_exists = Path.exists

        def fake_exists(path_obj, *args, **kwargs):
            if 'restricted-door' in str(path_obj):
                raise PermissionError(13, 'Access is denied', str(path_obj))
            return orig_exists(path_obj, *args, **kwargs)

        with patch.object(Path, 'exists', autospec=True, side_effect=fake_exists):
            code, out = run([d, '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(r['kind'], r['ref']) for r in res], [('warn-unreadable-path', restricted)])

    def test_scan_skills_permission_error_is_explicit_warning_not_crash(self):
        restricted = Path(self.tmp.name) / 'restricted-skills'
        orig_is_dir = Path.is_dir

        def fake_is_dir(path_obj, *args, **kwargs):
            if path_obj == restricted:
                raise PermissionError(13, 'Access is denied', str(path_obj))
            return orig_is_dir(path_obj, *args, **kwargs)

        with patch.object(Path, 'is_dir', autospec=True, side_effect=fake_is_dir):
            code, out = run(['--skills', str(restricted), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(r['kind'], r['doc']) for r in res], [('warn-unreadable-path', str(restricted))])

    def test_directory_scan_preserves_unreadable_markdown_for_warning(self):
        scan_dir = self.root / 'scan-dir'
        scan_dir.mkdir()
        (scan_dir / 'ok.md').write_text('Fine.\n', encoding='utf-8')
        (scan_dir / 'folder.md').mkdir()
        locked = scan_dir / 'locked.md'
        locked.write_text('Secret.\n', encoding='utf-8')
        orig_is_file = Path.is_file

        def fake_is_file(path_obj, *args, **kwargs):
            if path_obj == locked:
                raise PermissionError(13, 'Access is denied', str(path_obj))
            return orig_is_file(path_obj, *args, **kwargs)

        with patch.object(Path, 'is_file', autospec=True, side_effect=fake_is_file):
            code, out = run([str(scan_dir), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(r['kind'], r['doc'], r['ref']) for r in res],
                         [('warn-unreadable-path', str(locked), str(locked))])

    def test_unreadable_file_permission_error_warns_while_missing_file_fails(self):
        missing = self.root / 'does-not-exist.md'
        code, out = run([str(missing), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 1, out)
        self.assertEqual([(r['kind'], r['doc']) for r in res], [('unreadable', str(missing))])

        locked = self.root / 'locked-read.md'
        locked.write_text('Hidden.\n', encoding='utf-8')
        orig_read_text = Path.read_text

        def fake_read_text(path_obj, *args, **kwargs):
            if path_obj == locked:
                raise PermissionError(13, 'Access is denied', str(path_obj))
            return orig_read_text(path_obj, *args, **kwargs)

        with patch.object(Path, 'read_text', autospec=True, side_effect=fake_read_text):
            code, out = run([str(locked), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(r['kind'], r['doc'], r['ref']) for r in res],
                         [('warn-unreadable-path', str(locked), str(locked))])

    def test_checkout_links_target_resolve_permission_error_warns(self):
        locked = self.root / 'locked-target.md'
        locked.write_text('Hidden.\n', encoding='utf-8')
        orig_resolve = Path.resolve

        def fake_resolve(path_obj, *args, **kwargs):
            if path_obj.name == 'locked-target.md':
                raise PermissionError(13, 'Access is denied', str(path_obj))
            return orig_resolve(path_obj, *args, **kwargs)

        with patch.object(cdl, 'RULES_CHECKOUT', str(self.root)), \
             patch.object(Path, 'resolve', autospec=True, side_effect=fake_resolve):
            code, out = run(['--checkout-links', str(locked), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(r['kind'], r['doc'], r['ref']) for r in res],
                         [('warn-unreadable-path', str(locked), str(locked))])

    def test_directory_scan_reports_unreadable_subdirectory(self):
        import os
        scan_dir = self.root / 'scan-walk'
        scan_dir.mkdir()
        (scan_dir / 'ok.md').write_text('Fine.\n', encoding='utf-8')
        locked_sub = scan_dir / 'locked-sub'
        locked_sub.mkdir()
        orig_scandir = os.scandir

        def fake_scandir(path='.'):
            if Path(path) == locked_sub:
                raise PermissionError(13, 'Access is denied', str(path))
            return orig_scandir(path)

        with patch('os.scandir', side_effect=fake_scandir):
            code, out = run([str(scan_dir), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(r['kind'], r['doc'], r['ref']) for r in res],
                         [('warn-unreadable-path', str(locked_sub), str(locked_sub))])

    def test_scan_skills_unreadable_skill_md_warns(self):
        r = self.root / 'skills-locked'
        (r / 'my-skill').mkdir(parents=True)
        sk = r / 'my-skill' / 'SKILL.md'
        sk.write_text('---\nname: my-skill\ndescription: hi\n---\n', encoding='utf-8')
        orig_read_bytes = Path.read_bytes

        def fake_read_bytes(path_obj, *args, **kwargs):
            if path_obj == sk:
                raise PermissionError(13, 'Access is denied', str(path_obj))
            return orig_read_bytes(path_obj, *args, **kwargs)

        with patch.object(Path, 'read_bytes', autospec=True, side_effect=fake_read_bytes):
            code, out = run(['--skills', str(r), '--json'])
        res = __import__('json').loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual([(r['kind'], r['doc']) for r in res],
                         [('warn-unreadable-path', str(sk))])


if __name__ == '__main__':
    unittest.main()
