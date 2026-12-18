"""Synthetic metadata only. No connector, page content or write operations."""
import sys
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills/hermes/josh-ops/notion-task-ledger"


class Guidance(unittest.TestCase):
    def test_identity_before_write(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        before = text.split("## Write\n", 1)[0]
        self.assertTrue("Never select a row by title" in before)
        self.assertTrue("scripts/legacy_match.py" in before)
        self.assertFalse("then by normalised title" in text)
        self.assertTrue("has_more: true" in before)
        self.assertTrue("RETIRED for new tasks" in before)


sys.path.insert(0, str(SKILL / "scripts"))
from legacy_match import unique_page


class Selection(unittest.TestCase):
    row = dict(page_id="one", project="sample", key="conv:example")

    def select(self, rows, complete=True):
        return unique_page(rows, project="sample", key="conv:example", complete=complete)

    def test_same_page_across_searches(self):
        self.assertEqual(self.select([self.row, self.row.copy()]), "one")

    def test_second_page_with_same_conversation(self):
        other = dict(self.row, page_id="two")
        for rows in ([self.row, other], [other, self.row]):
            self.assertIsNone(self.select(iter(rows)))

    def test_absent_or_incomplete(self):
        self.assertIsNone(self.select([]))
        for status in (False, None, "true", 1):
            self.assertIsNone(self.select([self.row], status))

    def test_conflicting_or_malformed_metadata(self):
        for change in (dict(project="other"), dict(project=["sample", "other"]),
                       dict(key="conv:other"), dict(page_id=" "), dict(page_id=None)):
            self.assertIsNone(self.select([self.row, dict(self.row, **change)]))
        self.assertIsNone(self.select([self.row, {}]))


if __name__ == "__main__":
    unittest.main()
