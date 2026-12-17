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
            base = commit()
            path.write_bytes(b"hidden" * 80 + b"\r\n")
            Path(directory, "##[warning]file").write_bytes(b"a\r\nb\n")
            head = commit()
            path.write_bytes(b"short\n")
            run = review_hygiene.git
            with patch.object(review_hygiene, "git", lambda *args: run("-C", directory, *args)):
                messages = list(changes(base, head))
                self.assertEqual(len(messages), 3)
                self.assertNotIn("##[", str(messages))
                self.assertNotIn("hidden", str(messages))
                with self.assertRaises(ValueError):
                    list(changes("HEAD", head))


if __name__ == "__main__":
    unittest.main()
