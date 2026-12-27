import tempfile
import unittest
from pathlib import Path

from sources import _split_draft, _strip_sources_block, render_sources, verify_draft


class CitationVerificationTests(unittest.TestCase):
    def test_fenced_header_does_not_cut_off_prose(self):
        for marker in ('```', '~~~~'):
            draft = f"Intro.\n{marker}md\n## Sources\n{marker}\nClosing."
            self.assertEqual(_strip_sources_block(draft), draft)
            self.assertEqual(_split_draft(draft), ("Intro.\nClosing.", {}))

    def verify(self, prose, url="https://example.com/reference"):
        ledger = [{"id": 1, "url": url, "title": "Reference"}]
        with tempfile.TemporaryDirectory() as temp:
            draft = Path(temp) / "draft.md"
            draft.write_text(f"{prose}\n\n{render_sources(ledger)}\n", encoding="utf-8")
            return verify_draft(draft, ledger, min_coverage=1)

    def test_rendered_urls_round_trip(self):
        for url in (
            "https://example.com/reference",
            "https://example.com/reference_(edition)",
            "https://example.com/search?term=(one)&page=[2]",
        ):
            with self.subTest(url=url):
                code, errors, _ = self.verify("A claim with a source.[1]", url)
                self.assertEqual((code, errors), (0, []))

    def test_post_punctuation_marker_covers_only_preceding_sentence(self):
        for suffix in ("[1]", "[1] [1]", " [1]", "[1][unverified]", "[unverified] [1]"):
            with self.subTest(suffix=suffix):
                code, errors, _ = self.verify(f"Claim.{suffix} Another claim.")
                self.assertEqual(code, 1)
                self.assertIn("1/2 sentences", errors[0])

    def test_following_sentence_keeps_its_marker(self):
        code, errors, _ = self.verify("One claim.[1] Another claim.[unverified]")
        self.assertEqual((code, errors), (0, []))

    def test_numeric_markdown_link_does_not_count_as_a_citation(self):
        code, errors, _ = self.verify("One claim. [1](https://example.com) Another claim.[1]")
        self.assertEqual(code, 1)
        self.assertIn("1/2 sentences", errors[0])


if __name__ == "__main__":
    unittest.main()
