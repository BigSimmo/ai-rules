"""Exact scope and worktree reads; isolate pure resolver, never execute checker."""
import ast,pathlib,tempfile,unittest
from pathlib import Path
source=Path(__file__).with_name('check-rules-freshness.py')
tree=ast.parse(source.read_text('utf8'))
node=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='selected_checkout_path')
env={'Path':Path,'LIVE_RULES':Path('C:/Users/joshs/ai-rules')}
exec(compile(ast.Module(body=[node],type_ignores=[]),str(source),'exec'),env)
resolve=env['selected_checkout_path']

class Paths(unittest.TestCase):
    def test_selected_worktree_content_not_live_content(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout=Path(directory)/'isolated';checkout.mkdir()
            candidate=checkout/'README.md';candidate.write_text('reviewed candidate')
            selected=resolve('C:/Users/joshs/ai-rules/README.md',checkout)
            self.assertEqual(selected.read_text(),'reviewed candidate')
    def test_external_adapter_is_not_redirected(self):
        path=Path('C:/Users/joshs/.codex/AGENTS.md')
        self.assertEqual(resolve(path,Path('C:/isolated')),path)
    def test_neighbour_prefix_is_not_rules_source(self):
        path=Path('C:/Users/joshs/ai-rules-other/README.md')
        self.assertEqual(resolve(path,Path('C:/isolated')),path)
    def test_native_settings_do_not_become_allowed_rule_paths(self):
        path=Path('C:/Users/joshs/.codex/config.toml')
        self.assertEqual(resolve(path,Path('C:/isolated')),path)

if __name__=='__main__':unittest.main()
