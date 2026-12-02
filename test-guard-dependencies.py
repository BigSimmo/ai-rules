#!/usr/bin/env python3
import importlib.util
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_guard_dependencies", HERE / "check-guard-dependencies.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class GuardDependencies(unittest.TestCase):
    def write(self, text):
        d = tempfile.mkdtemp()
        p = Path(d) / "req.txt"
        p.write_text(text, encoding="utf-8")
        return p

    def test_repo_file_pins_pyyaml(self):
        pins = dict(mod.read_pins(HERE / "requirements-guards.txt"))
        self.assertIn("PyYAML", pins)

    def test_missing_package_reported(self):
        self.assertEqual(mod.main(["x", str(self.write("definitely-not-a-real-package-xyz==1.0\n"))]), 1)

    def test_version_mismatch_reported(self):
        self.assertEqual(mod.main(["x", str(self.write("pip==0.0.1\n"))]), 1)

    def test_unpinned_line_is_unusable(self):
        self.assertEqual(mod.main(["x", str(self.write("PyYAML>=6\n"))]), 2)

    def test_comments_and_blank_lines_ignored(self):
        self.assertEqual(mod.read_pins(self.write("# c\n\nfoo==1.0  # trailing\n")), [("foo", "1.0")])


if __name__ == "__main__":
    unittest.main()
