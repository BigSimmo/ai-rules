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

    def test_every_core_host_gets_core_facts(self):
        blocks = json.loads((ROOT / 'sync-contract.json').read_text('utf8'))['blocks']
        core_targets = {b['target'] for b in blocks if b['source'] in ('core.md', 'claude-core-import.md')}
        facts_targets = {b['target'] for b in blocks if b['source'] == 'core-facts.md'}
        self.assertTrue(core_targets)
        self.assertEqual(core_targets - facts_targets, set())

    def test_core_says_read_facts_first(self):
        self.assertIn('read first', (ROOT / 'core-facts.md').read_text('utf8').splitlines()[0])


if __name__ == '__main__':
    unittest.main()
