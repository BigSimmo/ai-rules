"""Offline fixtures for journal watch selection and attribution."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

SOURCE = Path(__file__).resolve().parents[1] / "skills/hermes/josh-ops/change-journal/journal.py"
spec = importlib.util.spec_from_file_location("journal", SOURCE)
journal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(journal)


class JournalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.cfg = {"hermes_home": str(self.home), "watch": [], "state_dir": str(self.base)}

    def test_large_same_size_edit_changes_signature(self):
        file = self.home / "large.md"
        file.write_bytes(b"x" * 5_000_001)
        before = journal.file_sig(file)["h"]
        with file.open("r+b") as stream:
            stream.seek(-1, 2)
            stream.write(b"y")
        self.assertNotEqual(journal.file_sig(file)["h"], before)

    def _watch_once(self, config):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            journal.run(SimpleNamespace(config=str(config), since=None, watch_once=True,
                                        json=True, no_save=False, all=False))
        return [e["what"] for e in json.loads(output.getvalue())["events"]]

    def test_legacy_size_signature_migrates_without_false_edit(self):
        large = self.home / "large.md"
        large.write_bytes(b"x" * 5_000_001)
        moved = self.home / "moved.md"
        moved.write_bytes(b"x" * 5_000_001)
        self.cfg["watch"] = ["large.md", "moved.md"]
        config = self.base / "cfg.json"
        config.write_text(json.dumps(self.cfg))
        index = self.base / "index.json"
        index.write_text(json.dumps({
            "large.md": {"h": "size:5000001", "m": large.stat().st_mtime},
            "moved.md": {"h": "size:5000001", "m": moved.stat().st_mtime - 10},
        }))
        self.assertEqual(self._watch_once(config), ["modified: moved.md"])
        self.assertFalse(json.loads(index.read_text())["large.md"]["h"].startswith("size:"))
        self.assertEqual(self._watch_once(config), [])

    def test_legacy_size_signature_rejects_small_bool_non_dict_and_symlink(self):
        at_limit = self.home / "at_limit.md"
        at_limit.write_bytes(b"x" * 5_000_000)
        small = self.home / "small.md"
        small.write_bytes(b"hello")
        large = self.home / "large.md"
        large.write_bytes(b"x" * 5_000_001)
        corrupt = self.home / "corrupt.md"
        corrupt.write_text("ok")

        self.assertFalse(journal.legacy_unchanged(
            {"h": "size:5000000", "m": at_limit.stat().st_mtime},
            {"h": "new", "m": at_limit.stat().st_mtime},
            at_limit,
        ))
        self.assertFalse(journal.legacy_unchanged(
            {"h": "size:5", "m": small.stat().st_mtime},
            {"h": "new", "m": small.stat().st_mtime},
            small,
        ))
        self.assertFalse(journal.legacy_unchanged(
            {"h": "size:5000001", "m": True}, {"h": "new", "m": 1.0}, large
        ))
        self.assertFalse(journal.legacy_unchanged(
            {"h": "size:5000001", "m": False}, {"h": "new", "m": 0.0}, large
        ))
        for bad in ("size:5000001", 123, ["size:5000001"], None):
            self.assertFalse(journal.legacy_unchanged(
                bad, {"h": "new", "m": large.stat().st_mtime}, large
            ))
        try:
            link = self.home / "large_link.md"
            link.symlink_to(large)
        except OSError:
            pass
        else:
            self.assertFalse(journal.legacy_unchanged(
                {"h": "size:5000001", "m": large.stat().st_mtime},
                {"h": "new", "m": large.stat().st_mtime},
                link,
            ))

        self.cfg["watch"] = ["at_limit.md", "corrupt.md"]
        config = self.base / "cfg.json"
        config.write_text(json.dumps(self.cfg))
        index = self.base / "index.json"
        index.write_text(json.dumps({
            "at_limit.md": {"h": "size:5000000", "m": at_limit.stat().st_mtime},
            "corrupt.md": "not-a-dict",
        }))
        self.assertEqual(
            set(self._watch_once(config)),
            {"modified: at_limit.md", "modified: corrupt.md"},
        )

    def test_invalid_existing_index_aborts_before_scan_and_preserves_bytes(self):
        note = self.home / "note.md"
        note.write_text("hello")
        self.cfg["watch"] = ["note.md"]
        config = self.base / "cfg.json"
        config.write_text(json.dumps(self.cfg))
        index = self.base / "index.json"
        cases = [
            ("null", b"  null  \n", "got null"),
            ("list", b"[1, 2]", "got list"),
            ("int", b"42", "got int"),
            ("float", b"3.14", "got float"),
            ("string", b'"text"', "got str"),
            ("true", b"true", "got bool"),
            ("false", b"false", "got bool"),
            ("malformed_json", b"{not-json", "invalid index"),
            ("empty_file", b"", "invalid index"),
            ("trailing_garbage", b"{} extra", "Extra data"),
            ("invalid_utf8", b"\xff\xfe", "invalid index"),
        ]
        for label, raw, expected in cases:
            with self.subTest(case=label):
                index.write_bytes(raw)
                args = SimpleNamespace(config=str(config), since=None, watch_once=True,
                                       json=True, no_save=False, all=False)
                with mock.patch.object(journal, "scan", side_effect=AssertionError("scan called")):
                    with self.assertRaises(SystemExit) as ctx:
                        journal.run(args)
                msg = str(ctx.exception)
                self.assertIn("invalid index", msg)
                self.assertIn(expected, msg)
                self.assertIn("rebuild", msg)
                self.assertEqual(index.read_bytes(), raw)

    def test_broken_symlink_index_aborts_before_scan(self):
        config = self.base / "cfg.json"
        config.write_text(json.dumps(self.cfg))
        target = self.base / "missing-target.json"
        index = self.base / "index.json"
        try:
            index.symlink_to(target)
        except OSError:
            self.skipTest("cannot create symlinks")
        args = SimpleNamespace(config=str(config), since=None, watch_once=True,
                               json=True, no_save=False, all=False)
        with mock.patch.object(journal, "scan", side_effect=AssertionError("scan called")):
            with self.assertRaises(SystemExit) as ctx:
                journal.run(args)
        self.assertIn("broken link", str(ctx.exception))
        self.assertTrue(index.is_symlink())
        self.assertFalse(target.exists())

    def test_absent_index_creates_baseline(self):
        note = self.home / "note.md"
        note.write_text("hello")
        self.cfg["watch"] = ["note.md"]
        config = self.base / "cfg.json"
        config.write_text(json.dumps(self.cfg))
        index = self.base / "index.json"
        self.assertFalse(index.exists())
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            journal.run(SimpleNamespace(config=str(config), since=None, watch_once=True,
                                        json=True, no_save=False, all=False))
        payload = json.loads(output.getvalue())
        self.assertTrue(payload["baseline_created"])
        self.assertEqual(payload["events"], [])
        self.assertIn("note.md", json.loads(index.read_text(encoding="utf-8")))

    def test_watch_selection(self):
        for name in ["normal.md", ".env.example", "a/one.key", "vault/a.md",
                     "a/normal.md", "../outside.md"]:
            path = self.home / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("fixture")
            self.cfg["watch"].append(name)
        self.cfg["watch"].extend(["a", str(self.base / "outside.md")])
        self.assertEqual(set(journal.scan(self.cfg)), {"normal.md", "a/normal.md"})

    def test_no_link_traversal(self):
        (self.home / "a").mkdir()
        (self.home / ".env").write_text("fixture")
        try:
            (self.home / "a/ref").symlink_to(self.home / ".env")
            (self.home / "alias").symlink_to(self.home, target_is_directory=True)
        except OSError:
            self.skipTest("cannot create symlinks")
        (self.home / "normal.md").write_text("fixture")
        self.cfg["watch"] = ["a", "alias/normal.md", "a/ref"]
        self.assertEqual(journal.scan(self.cfg), {})

    def test_old_index(self):
        config = self.base / "cfg.json"
        config.write_text(json.dumps(self.cfg))
        index = self.base / "index.json"
        index.write_text(json.dumps({".env": {}, "vault/a.md": {}, "normal.md": {}}))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            journal.run(SimpleNamespace(config=str(config), since=None, watch_once=True,
                                        json=True, no_save=False, all=False))
        events = json.loads(output.getvalue())["events"]
        self.assertEqual([e["what"] for e in events], ["deleted: normal.md"])
        self.assertEqual(json.loads(index.read_text()), {})

    def test_punctuated_path(self):
        row = dict(id="2", ts=100, lane="test")
        for text in ['Updated "config.yaml"', "config.yaml: changed", 'edit "a/config.yaml": done']:
            rel = "a/config.yaml" if "a/" in text else "config.yaml"
            self.assertEqual(journal.ledger_agent([dict(row, change=text)], rel, 110), "test (2)")
        for text in ['"b/config.yaml"', 'config.yaml.old:', 'config.yaml:stream']:
            self.assertIsNone(journal.ledger_agent([dict(row, change=text)], "config.yaml", 110))

    def test_quoted_paths_are_atomic(self):
        for quote in ('"', "'", chr(96)):
            row = dict(id="3", ts=100, lane="test", change=f"edit {quote}other a/config.yaml{quote}: done")
            self.assertIsNone(journal.ledger_agent([row], "a/config.yaml", 110))
            self.assertEqual(journal.ledger_agent([row], "other a/config.yaml", 110), "test (3)")

    def test_quoted_fragments_do_not_outrank_a_complete_path(self):
        valid = dict(id="1", ts=90, lane="older", change=r'edit "a\config.yaml": done')
        for text in ['"a/config.yaml":stream', 'x/"a/config.yaml"', 'x"a/config.yaml"',
                     '"a/config.yaml"~', '"prefix"a/config.yaml', 'a/config.yaml"suffix"',
                     'x/"other a/config.yaml"']:
            with self.subTest(text=text):
                newer = dict(id="2", ts=100, lane="newer", change="edit " + text)
                self.assertEqual(journal.ledger_agent([valid, newer], "a/config.yaml", 110),
                                 "older (1)")

    def test_second_path_after_quoted_name(self):
        row = dict(id="3", ts=100, lane="test", change="owner's 'my a/config.yaml', ./a/item.py.")
        for path in ["my a/config.yaml", "a/item.py"]:
            self.assertEqual(journal.ledger_agent([row], path, 110), "test (3)")
        self.assertIsNone(journal.ledger_agent([row], "a/config.yaml", 110))

    def test_exact_path(self):
        row = dict(id="1", ts=100, lane="test")
        for text in ["b/name.py", "name.py", "x/a/name.py", "a/name.py.old", "aa/name.py"]:
            self.assertIsNone(journal.ledger_agent([dict(row, change=text)], "a/name.py", 110))
        match = dict(row, change=r"edit `a\name.py`")
        self.assertEqual(journal.ledger_agent([match], "a/name.py", 110), "test (1)")
        self.assertIsNone(journal.ledger_agent([match], "name.py", 110))


if __name__ == "__main__":
    unittest.main()
