#!/usr/bin/env python3
"""Offline test for check-doc-links.py. Run: python test-check-doc-links.py"""
import importlib.util, io, contextlib, tempfile, unittest
from pathlib import Path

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

    def test_placeholders_and_history_skipped(self):
        d = self.doc("Save to C:\\Backups\\claude-work\\<task>\\x.md and C:\\logs\\*.log\n"
                     "The old path C:\\gone\\before.txt was removed.\n")
        self.assertEqual(run([d])[0], 0)

    def test_onedrive_instruction_flagged_but_negation_ok(self):
        d = self.doc("Save working files to OneDrive.\nNever write working files to OneDrive.\n")
        code, out = run([d, '--onedrive', '--json'])
        res = __import__('json').loads(out)
        self.assertEqual([r['line'] for r in res], [1])

    def test_allowlist(self):
        d = self.doc("See C:\\gone\\x.txt\n")
        a = self.root / 'allow.txt'
        a.write_text('C:\\gone\\x.txt\n')
        self.assertEqual(run([d, '--allow', str(a)])[0], 0)

    def test_no_args_is_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cdl.main([]), 2)


if __name__ == '__main__':
    unittest.main()
