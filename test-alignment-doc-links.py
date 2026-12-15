#!/usr/bin/env python3
"""Offline test for alignment-doc-links.py. Run: python test-alignment-doc-links.py"""
import json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path

HERE = Path(__file__).parent


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = Path(self.tmp.name)
        self.rules, self.est, self.docs = r / "ai-rules-sync", r / "estate", r / "docs"
        for p in (self.rules, self.est, self.docs):
            p.mkdir()
        for n in ("check-doc-links.py", "doc-map.py", "alignment-doc-links.py"):
            shutil.copy(HERE / n, self.rules / n)
        (self.rules / "doc-link-allow.txt").write_text("", encoding="utf-8")
        (self.rules / "stale-wording.txt").write_text("excluded work account => v9 D7\n", encoding="utf-8")
        self.good = self.docs / "good.md"
        self.good.write_text("Fine document with no references.\n", encoding="utf-8")
        (self.rules / "doc-link-targets.txt").write_text(str(self.good) + "\n", encoding="utf-8")
        roots = [{"path": str(self.docs), "depth": 0, "owner": "test", "prune": []}]
        self.roots = r / "roots.json"
        self.roots.write_text(json.dumps(roots), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self):
        env = dict(os.environ, AI_RULES=str(self.rules), ESTATE=str(self.est), DOC_MAP_ROOTS=str(self.roots))
        p = subprocess.run([sys.executable, str(self.rules / "alignment-doc-links.py")], env=env, capture_output=True, text=True, timeout=120)
        area = json.loads((self.est / "alignment" / "areas" / "doc_links.json").read_text(encoding="utf-8"))
        digest = (self.est / "docs" / "review-digest.md").read_text(encoding="utf-8")
        return p.returncode, area, digest

    def test_green(self):
        code, area, digest = self.run_it()
        self.assertEqual((code, area["state"]), (0, "green"), area)
        self.assertIn("None", digest)
        self.assertEqual(set(area), {"state", "line", "updated_at", "source"})
        self.assertLess(len(area["line"]), 160)

    def test_canonical_rules_paths_use_active_checkout_for_targets_refs_and_map(self):
        canonical = r"C:\Users\joshs\ai-rules"
        doc = self.rules / "active.md"
        doc.write_text(f"See `{canonical}\\check-doc-links.py`.\n", encoding="utf-8")
        (self.rules / "doc-link-targets.txt").write_text(f"{canonical}\\active.md\n", encoding="utf-8")
        self.roots.write_text(json.dumps([{
            "path": canonical, "depth": 0, "owner": "test", "prune": [],
        }]), encoding="utf-8")
        code, area, _ = self.run_it()
        self.assertEqual((code, area["state"]), (0, "green"), area)
        old = time.time() - 400 * 86400
        os.utime(doc, (old, old))
        code, area, digest = self.run_it()
        self.assertEqual((code, area["state"]), (1, "amber"), area)
        self.assertIn(str(doc), digest)

    def test_amber_for_a_document_past_review_by(self):
        old = self.docs / "old.md"
        old.write_text("An old hand-written document.\n", encoding="utf-8")
        t = time.time() - 400 * 86400
        os.utime(old, (t, t))
        code, area, digest = self.run_it()
        self.assertEqual((code, area["state"]), (1, "amber"), area)
        self.assertIn("past review-by", area["line"])
        self.assertIn("old.md", digest)

    def test_amber_for_stale_wording(self):
        self.good.write_text("The excluded work account is untouched.\n", encoding="utf-8")
        code, area, _ = self.run_it()
        self.assertEqual((code, area["state"]), (1, "amber"), area)
        self.assertIn("stale wording", area["line"])

    def test_red_for_a_dead_reference(self):
        self.good.write_text("See [x](gone.md) and `python scripts/missing.py`.\n", encoding="utf-8")
        code, area, _ = self.run_it()
        self.assertEqual((code, area["state"]), (2, "red"), area)
        self.assertIn("dead reference", area["line"])

    def test_missing_checker_is_amber_not_a_crash(self):
        (self.rules / "check-doc-links.py").unlink()
        code, area, _ = self.run_it()
        self.assertEqual((code, area["state"]), (1, "amber"))

    def test_failed_review_check_is_amber_not_green(self):
        self.roots.write_text("not json", encoding="utf-8")
        code, area, _ = self.run_it()
        self.assertEqual((code, area["state"]), (1, "amber"), area)
        self.assertIn("did not run", area["line"])

    def test_fast_preserves_overdue_review_by_and_requires_prior_scan(self):
        env = dict(os.environ, AI_RULES=str(self.rules), ESTATE=str(self.est), DOC_MAP_ROOTS=str(self.roots))
        # Consecutive --fast runs without a fresh full scan must BOTH stay amber (never false green)
        p0 = subprocess.run([sys.executable, str(self.rules / "alignment-doc-links.py"), "--fast"], env=env, capture_output=True, text=True, timeout=60)
        area0 = json.loads((self.est / "alignment" / "areas" / "doc_links.json").read_text(encoding="utf-8"))
        self.assertEqual((p0.returncode, area0["state"]), (1, "amber"), area0)
        p0b = subprocess.run([sys.executable, str(self.rules / "alignment-doc-links.py"), "--fast"], env=env, capture_output=True, text=True, timeout=60)
        area0b = json.loads((self.est / "alignment" / "areas" / "doc_links.json").read_text(encoding="utf-8"))
        self.assertEqual((p0b.returncode, area0b["state"]), (1, "amber"), area0b)
        # After a full scan finds an overdue doc, --fast preserves amber
        old = self.docs / "old.md"
        old.write_text("Old doc.\n", encoding="utf-8")
        t = time.time() - 400 * 86400
        os.utime(old, (t, t))
        self.run_it()
        p1 = subprocess.run([sys.executable, str(self.rules / "alignment-doc-links.py"), "--fast"], env=env, capture_output=True, text=True, timeout=60)
        area1 = json.loads((self.est / "alignment" / "areas" / "doc_links.json").read_text(encoding="utf-8"))
        self.assertEqual((p1.returncode, area1["state"]), (1, "amber"), area1)
        self.assertIn("past review-by", area1["line"])


if __name__ == "__main__":
    unittest.main()
