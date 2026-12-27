#!/usr/bin/env python3
"""core-facts.md: small, dated, sourced, secret-free, and delivered wherever core.md is."""
import json, re, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FACTS = ROOT / 'core-facts.md'
SECRET = re.compile(
    r'(?:sk-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.'
    r'|(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S{8,}|[a-z]+://[^/\s:@]+:[^/\s@]+@)', re.I)


class CoreFacts(unittest.TestCase):
    def test_exists_and_small(self):
        self.assertTrue(FACTS.is_file())
        self.assertLessEqual(len(FACTS.read_bytes()), 2500)

    def test_dated_and_points_to_source(self):
        text = FACTS.read_text('utf8')
        self.assertRegex(text, r'(?m)^.*Last checked: \d{4}-\d{2}-\d{2}')
        self.assertIn('docs/STANDING-DECISIONS.md', text)
        self.assertTrue((ROOT / 'docs/STANDING-DECISIONS.md').is_file())

    def test_no_secrets(self):
        self.assertIsNone(SECRET.search(FACTS.read_text('utf8')))

    def test_unanswered_questions_default_keeps_hard_line_exception(self):
        self.assertIn('Hard lines wait for Josh.', FACTS.read_text('utf8'))

    def test_seed_inserts_block_sync_can_read(self):
        import importlib.util, tempfile, sys
        sys.path.insert(0, str(ROOT))
        spec = importlib.util.spec_from_file_location('seed', ROOT / 'scripts' / 'seed_core_facts_markers.py')
        seed = importlib.util.module_from_spec(spec); spec.loader.exec_module(seed)
        import sync_delivery as d
        with tempfile.TemporaryDirectory() as home:
            p = Path(home) / '.codex' / 'AGENTS.md'; p.parent.mkdir(parents=True)
            p.write_bytes(b'existing rules\r\n')
            self.assertIn(('.codex/AGENTS.md', 'would-insert'), seed.seed(home))
            self.assertEqual(p.read_bytes(), b'existing rules\r\n')
            self.assertIn(('.codex/AGENTS.md', 'inserted'), seed.seed(home, write=True))
            self.assertIn(('.codex/AGENTS.md', 'present'), seed.seed(home, write=True))
            data = p.read_bytes()
            self.assertTrue(data.startswith(b'existing rules\r\n'))
            lines, a, b = d.span(data, b'<!-- BEGIN:josh-core-facts ', b'<!-- END:josh-core-facts -->', True)
            body = b''.join(lines[a + 1:b]).replace(b'\r\n', b'\n')
            self.assertEqual(body, d.normal((ROOT / 'core-facts.md').read_bytes()) + b'\n')
            self.assertEqual(lines[a].rstrip(b'\r\n'), d.marker('josh-core-facts', 'core-facts.md'))
            self.assertTrue((Path(home) / '.codex' / 'AGENTS.md.bak-b14').is_file())
            outside = Path(home) / 'outside'; outside.mkdir()
            (outside / 'GEMINI.md').write_bytes(b'x\n')
            (Path(home) / '.gemini').symlink_to(outside, target_is_directory=True)
            self.assertIn(('.gemini/GEMINI.md', 'refused-symlink'), seed.seed(home, write=True))
            self.assertEqual((outside / 'GEMINI.md').read_bytes(), b'x\n')

    def test_every_core_host_gets_core_facts(self):
        blocks = json.loads((ROOT / 'sync-contract.json').read_text('utf8'))['blocks']
        core_targets = {b['target'] for b in blocks if b['source'] in ('core.md', 'claude-core-import.md')}
        fact_targets = {b['target'] for b in blocks if b['source'] == 'core-facts.md'}
        # OpenClaw Local's workspace file carries the core block only (optional row, seeded separately).
        core_targets -= {b['target'] for b in blocks if b.get('optional')}
        self.assertTrue(core_targets)
        self.assertEqual(core_targets - fact_targets, set())

    def test_core_says_read_facts_first(self):
        self.assertIn('read first', (ROOT / 'core-facts.md').read_text('utf8').splitlines()[0])


if __name__ == '__main__':
    unittest.main()
