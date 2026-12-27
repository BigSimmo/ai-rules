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

    def run_it(self, **env_overrides):
        env = dict(os.environ, AI_RULES=str(self.rules), ESTATE=str(self.est), DOC_MAP_ROOTS=str(self.roots))
        env.update(env_overrides)
        p = subprocess.run([sys.executable, "-I", str(self.rules / "alignment-doc-links.py")], env=env, capture_output=True, text=True, timeout=120)
        area = json.loads((self.est / "alignment" / "areas" / "doc_links.json").read_text(encoding="utf-8"))
        path = self.est / "docs" / "review-digest.md"
        digest = path.read_text(encoding="utf-8") if path.is_file() else ""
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

    def test_review_check_with_legacy_codepage_and_unicode_temp_dir(self):
        temp_dir = Path(self.tmp.name) / "temp-\u6587"
        temp_dir.mkdir()
        t = time.time() - 400 * 86400
        os.utime(self.good, (t, t))
        code, area, digest = self.run_it(
            PYTHONIOENCODING="cp1252:strict",
            TMPDIR=str(temp_dir), TEMP=str(temp_dir), TMP=str(temp_dir),
        )
        self.assertEqual((code, area["state"]), (1, "amber"), area)
        self.assertIn("1 document(s) past review-by", area["line"])
        self.assertIn("good.md", digest)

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
        self.assertFalse((self.est / 'docs' / 'review-digest.md').exists())

    def test_failed_full_does_not_clear_overdue_or_certify_a_cached_clean_scan(self):
        for overdue in (False, True):
            with self.subTest(overdue=overdue):
                t = time.time() - (400 * 86400 if overdue else 0)
                os.utime(self.good, (t, t))
                _, _, before = self.run_it()
                digest = self.est / 'docs' / 'review-digest.md'
                stamp = digest.stat().st_mtime_ns
                _, area, after = self.run_it(DOC_MAP_ROOTS=str(self.rules / 'missing.json'))
                self.assertIn('did not run', area['line'])
                self.assertEqual((after, digest.stat().st_mtime_ns), (before, stamp))
                env = dict(os.environ, AI_RULES=str(self.rules), ESTATE=str(self.est), DOC_MAP_ROOTS=str(self.roots))
                for _ in range(2):
                    p = subprocess.run([sys.executable, str(self.rules / 'alignment-doc-links.py'), '--fast'],
                                       env=env, capture_output=True, text=True, timeout=60)
                    self.assertEqual(p.returncode, 1, p.stdout)
                    self.assertIn('did not run', p.stdout)
                self.assertNotIn('did not run', self.run_it()[1]['line'])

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

    def test_unreadable_referenced_path_stays_explicit_without_crashing_doc_map(self):
        restricted = "~/restricted-door/app"
        self.good.write_text(f"Protected path: `{restricted}`.\n", encoding="utf-8")
        checker = self.rules / "check-doc-links.py"
        original = checker.read_text(encoding="utf-8")
        # Inject a deterministic PermissionError on the restricted marker without altering OS ACLs.
        hook = (
            "def _check_path_state(q, *, file_only=False):\n"
            "    if 'restricted-door' in str(q):\n"
            "        return 'unreadable'\n"
        )
        checker.write_text(original.replace("def _check_path_state(q, *, file_only=False):\n", hook, 1), encoding="utf-8")
        code, area, digest = self.run_it(USERPROFILE=str(self.tmp.name), HOME=str(self.tmp.name))
        self.assertEqual((code, area["state"]), (0, "green"), area)
        self.assertNotIn("did not run", area["line"])
        self.assertIn("1 unreadable path(s)", area["line"])
        self.assertIn("None", digest)

    def test_unreadable_doc_map_root_folder_stays_explicit_without_crashing(self):
        restricted_root = Path(self.tmp.name) / "locked-root"
        roots = json.loads(self.roots.read_text(encoding="utf-8"))
        roots.append({"path": str(restricted_root), "depth": 1, "owner": "test", "prune": []})
        self.roots.write_text(json.dumps(roots), encoding="utf-8")
        mapper = self.rules / "doc-map.py"
        original = mapper.read_text(encoding="utf-8")
        hook = (
            "    try:\n"
            "        if root.name == 'locked-root':\n"
            "            raise PermissionError(13, 'Access is denied', str(root))\n"
            "        root_is_dir = root.is_dir()\n"
        )
        mapper.write_text(original.replace("    try:\n        root_is_dir = root.is_dir()\n", hook, 1), encoding="utf-8")
        code, area, digest = self.run_it(USERPROFILE=str(self.tmp.name), HOME=str(self.tmp.name))
        self.assertEqual((code, area["state"]), (0, "green"), area)
        self.assertNotIn("did not run", area["line"])
        self.assertIn("1 unreadable path(s)", area["line"])
        self.assertIn("None", digest)

    def test_unreadable_paths_deduplicate_across_tilde_and_slash_spellings(self):
        import importlib.util
        from unittest.mock import patch

        spec = importlib.util.spec_from_file_location("adl", self.rules / "alignment-doc-links.py")
        adl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adl)
        with patch.dict(os.environ, {"USERPROFILE": str(self.tmp.name), "HOME": str(self.tmp.name)}):
            variants = {
                adl._norm_unreadable("~/locked-root"),
                adl._norm_unreadable(r"~\locked-root"),
                adl._norm_unreadable("~/locked-root/"),
                adl._norm_unreadable(str(Path(self.tmp.name) / "locked-root")),
                adl._norm_unreadable(str(Path(self.tmp.name)).replace("\\", "/") + "/locked-root/"),
            }
            self.assertEqual(len(variants), 1, variants)
            mapped_rules = {
                adl._norm_unreadable(r"C:\Users\joshs\ai-rules\locked-dir"),
                adl._norm_unreadable("c:/users/joshs/ai-rules/locked-dir/"),
                adl._norm_unreadable(str(adl.RULES / "locked-dir")),
            }
            self.assertEqual(len(mapped_rules), 1, mapped_rules)
            mapped_psych = {
                adl._norm_unreadable(r"D:\Repos\PsychSift\locked-dir"),
                adl._norm_unreadable("d:/repos/psychsift/locked-dir/"),
                adl._norm_unreadable("D:/Repos/Database/locked-dir"),
            }
            self.assertEqual(len(mapped_psych), 1, mapped_psych)
            self.assertEqual(adl._norm_unreadable(""), "")
            self.assertEqual(adl._norm_unreadable("   "), "")

        restricted_root = Path(self.tmp.name) / "locked-root"
        self.good.write_text("Refs: `~/locked-root` and `~\\locked-root`.\n", encoding="utf-8")
        checker = self.rules / "check-doc-links.py"
        checker_orig = checker.read_text(encoding="utf-8")
        checker_hook = (
            "def _check_path_state(q, *, file_only=False):\n"
            "    if 'locked-root' in str(q):\n"
            "        return 'unreadable'\n"
        )
        checker.write_text(checker_orig.replace("def _check_path_state(q, *, file_only=False):\n", checker_hook, 1), encoding="utf-8")
        roots = json.loads(self.roots.read_text(encoding="utf-8"))
        roots.append({"path": str(restricted_root), "depth": 1, "owner": "test", "prune": []})
        self.roots.write_text(json.dumps(roots), encoding="utf-8")
        mapper = self.rules / "doc-map.py"
        mapper_orig = mapper.read_text(encoding="utf-8")
        mapper_hook = (
            "    try:\n"
            "        if root.name == 'locked-root':\n"
            "            raise PermissionError(13, 'Access is denied', str(root))\n"
            "        root_is_dir = root.is_dir()\n"
        )
        mapper.write_text(mapper_orig.replace("    try:\n        root_is_dir = root.is_dir()\n", mapper_hook, 1), encoding="utf-8")
        code, area, digest = self.run_it(USERPROFILE=str(self.tmp.name), HOME=str(self.tmp.name))
        self.assertEqual((code, area["state"]), (0, "green"), area)
        self.assertNotIn("did not run", area["line"])
        self.assertIn("1 unreadable path(s)", area["line"])
        self.assertIn("None", digest)

    def test_unreadable_doc_map_file_stays_explicit_without_crashing(self):
        locked_file = self.docs / "locked-doc.md"
        locked_file.write_text("Secret.\n", encoding="utf-8")
        mapper = self.rules / "doc-map.py"
        original = mapper.read_text(encoding="utf-8")
        hook = (
            "    try:\n"
            "        if p.name == 'locked-doc.md':\n"
            "            raise PermissionError(13, 'Access is denied', str(p))\n"
            "        st = p.stat()\n"
        )
        mapper.write_text(original.replace("    try:\n        st = p.stat()\n", hook, 1), encoding="utf-8")
        code, area, digest = self.run_it(USERPROFILE=str(self.tmp.name), HOME=str(self.tmp.name))
        self.assertEqual((code, area["state"]), (0, "green"), area)
        self.assertNotIn("did not run", area["line"])
        self.assertIn("1 unreadable path(s)", area["line"])
        self.assertIn("None", digest)


if __name__ == "__main__":
    unittest.main()
