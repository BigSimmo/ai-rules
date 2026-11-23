"""published_read in check-rules-freshness.py: isolated with a fake git, never runs the checker."""
import ast, types, unittest
from pathlib import Path

source = Path(__file__).with_name('check-rules-freshness.py')
tree = ast.parse(source.read_text('utf8'))
node = next(x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == 'published_read')
calls = []


def fake_run(cmd, **kw):
    calls.append(cmd)
    ok = cmd[-1] == 'origin/main:AGENTS.md'
    return types.SimpleNamespace(returncode=0 if ok else 128, stdout=b'published' if ok else b'')


env = {'REPOSITORIES': ('D:/Repos/Database', 'D:/Repos/Ward-Flow'),
       'subprocess': types.SimpleNamespace(run=fake_run)}
exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), env)
published_read = env['published_read']


class PublishedRead(unittest.TestCase):
    def setUp(self):
        calls.clear()
        self.fallbacks = set()
        self.read = published_read(lambda p: b'working', fallbacks=self.fallbacks)

    def test_backslash_mixed_case_path_reads_origin_main(self):
        self.assertEqual(self.read(r'd:\repos\DATABASE\AGENTS.md'), b'published')
        self.assertEqual(calls[0][:3], ['git', '-C', 'D:/Repos/Database'])
        self.assertEqual(self.fallbacks, set())

    def test_missing_at_origin_main_falls_back_and_is_recorded(self):
        path = r'D:\Repos\Ward-Flow\docs\agents\shared-context-and-memory.md'
        self.assertEqual(self.read(path), b'working')
        self.assertEqual(self.fallbacks, {path})

    def test_neighbour_prefix_and_other_paths_are_not_git_reads(self):
        self.assertEqual(self.read('D:/Repos/Database-x/AGENTS.md'), b'working')
        self.assertEqual(self.read('C:/Users/joshs/.codex/AGENTS.md'), b'working')
        self.assertEqual(calls, [])
        self.assertEqual(self.fallbacks, set())


if __name__ == '__main__':
    unittest.main()
