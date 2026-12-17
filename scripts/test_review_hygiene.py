import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import review_hygiene

from review_hygiene import changes, findings


class ReviewTests(unittest.TestCase):
    def test_endings(self):
        for before, after, expected in [
            (b"", b"a\r\nb\n", 1), (b"a\r\n", b"a\n", 1),
            (b"a\n", b"b\r\n", 1), (b"a\n", b"a\nb", 0),
            (b"a\r\nb\n", b"a\nb\n", 0), (b"", b"a\0\r\nb\n", 0),
            (b"a\nb\r\n", b"a\nc\r\n", 0),
        ]:
            with self.subTest(after=after):
                self.assertEqual(len(list(findings("file", before, after))), expected)

    def test_rule_lines(self):
        short = ("é" * 400).encode()
        long = short + b"x"
        self.assertFalse(list(findings("core.md", b"", short + b"\r\n")))
        self.assertFalse(list(findings("other.md", b"", long)))
        self.assertFalse(list(findings("core.md", long, b"intro\n" + long)))
        for after in (long + b"\n" + long, long + b"y"):
            self.assertEqual(len(list(findings("core.md", long, after))), 1)

    def test_new_ledger_overlap_is_order_independent_and_private(self):
        first = dict(id="EE-20261201-090000ab", machine="pc", status="applied",
                     date_awst="2026-12-01T09:00:00+08:00", files_touched=["hidden.txt", "b"],
                     actor="one", summary="private fixture")
        second = dict(first, id="EE-20261201-091000cd", actor="two", status="verified",
                      date_awst="2026-12-01T01:10:00Z", files_touched=["b", "./hidden.txt"])
        for before, rows in [([], [first, second]), ([first], [second, first]), ([second], [second, first])]:
            self.assertEqual(self.ledger(before, rows), ["Possible duplicate ledger entries on lines 1 and 2"])
        self.assertFalse(self.ledger([first, second], [second, first]))
        self.assertFalse(self.ledger([first], [first, dict(second, supersedes_id=first["id"])]))
        for update in [dict(date_awst="2026-12-01T01:10:01Z"), dict(machine="cloud"),
                       dict(files_touched=["hidden.txt"]), dict(status="rolled_back"),
                       dict(date_awst="2026-12-01"), dict(event_ref="separate-event")]:
            self.assertFalse(self.ledger([first], [first, dict(second, **update)]))

    def test_ledger_ignores_retired_rows_and_reports_bad_input_without_content(self):
        row = dict(id="a", machine="pc", status="verified", date_awst="2026-12-01T00:00:00+08:00",
                   files_touched=["a"])
        replacement = dict(row, id="b", supersedes_id="a", files_touched=["b"])
        self.assertFalse(self.ledger([row], [row, replacement, dict(row, id="c")]))
        self.assertFalse(self.ledger([], [dict(row, files_touched=[]), dict(row, id="b", files_touched=[])]))
        self.assertEqual(list(findings("ledger/estate-edits.jsonl", b"", b"private fixture")),
                         ["Unable to compare ledger entries"])

    @staticmethod
    def ledger(before, after):
        def encode(rows):
            return "".join(json.dumps(r) + "\n" for r in rows).encode()
        return list(findings("ledger/estate-edits.jsonl", encode(before), encode(after)))

    def test_committed_bytes_only(self):
        with tempfile.TemporaryDirectory() as directory:
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=directory).strip().decode()

            def commit():
                git("add", "-A")
                git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                    "commit", "--no-gpg-sign", "-qm", "fixture")
                return git("rev-parse", "HEAD")

            git("init", "-q")
            git("config", "core.autocrlf", "false")
            path = Path(directory, "core.md")
            path.write_bytes(b"short\n")
            ledger = Path(directory, "ledger/estate-edits.jsonl")
            ledger.parent.mkdir()
            row = dict(id="a", machine="pc", status="verified", files_touched=["hidden.txt"],
                       date_awst="2026-12-01T00:00:00+08:00")
            ledger.write_text(json.dumps(row) + "\n")
            base = commit()
            with ledger.open("a") as stream:
                stream.write(json.dumps(dict(row, id="b")) + "\n")
            path.write_bytes(b"hidden" * 80 + b"\r\n")
            Path(directory, "##[warning]file").write_bytes(b"a\r\nb\n")
            head = commit()
            path.write_bytes(b"short\n")
            ledger.unlink()
            run = review_hygiene.git
            with patch.object(review_hygiene, "git", lambda *args: run("-C", directory, *args)):
                messages = list(changes(base, head))
                self.assertEqual(len(messages), 4)
                self.assertIn("Possible duplicate ledger entries on lines 1 and 2", str(messages))
                self.assertNotIn("##[", str(messages))
                self.assertNotIn("hidden", str(messages))
                with self.assertRaises(ValueError):
                    list(changes("HEAD", head))


if __name__ == "__main__":
    unittest.main()
