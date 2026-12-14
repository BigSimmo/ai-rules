"""Tests for check-guard-parity.py. File reads are stubbed, so the tests never touch the real guards
(agents run them in place) and don't depend on this machine's installed hook copies."""
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("parity", HERE / "check-guard-parity.py")
parity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parity)

INSTALLED_COPY = Path("/nonexistent/installed/supermemory_hook.py")


class ParityTest(unittest.TestCase):
    def run_with(self, files, ref_files, installed=()):
        """files: path -> bytes on disk; ref_files: repo-relative name -> bytes at the ref (missing = absent)."""
        def file_hash(path):
            data = files.get(Path(path))
            return None if data is None else parity.sha(data)

        def ref_hash(ref, rel):
            data = ref_files.get(rel)
            return None if data is None else parity.sha(data)

        with mock.patch.object(parity, "file_hash", file_hash), \
             mock.patch.object(parity, "ref_hash", ref_hash), \
             mock.patch.object(parity, "INSTALLED", list(installed)), \
             mock.patch.object(parity, "UNTRACKED", []):
            return parity.main(["--ref", "HEAD", "--json"])

    def same_everywhere(self):
        ref = {rel: f"// {rel}\n".encode() for rel in parity.GUARDS}
        return {parity.REPO / rel: data for rel, data in ref.items()}, ref

    def test_matching_guards_pass(self):
        files, ref = self.same_everywhere()
        self.assertEqual(self.run_with(files, ref), 0)

    def test_edited_guard_is_reported(self):
        files, ref = self.same_everywhere()
        files[parity.REPO / "mail-guard.mjs"] += b"// drift\n"
        self.assertEqual(self.run_with(files, ref), 1)

    def test_guard_missing_on_ref_fails(self):
        files, ref = self.same_everywhere()
        del ref["mail-guard.mjs"]
        self.assertEqual(self.run_with(files, ref), 1)

    def test_drifted_installed_copy_fails(self):
        files, ref = self.same_everywhere()
        rel = "hooks-src/supermemory_hook.py"
        ref[rel] = files[parity.REPO / rel] = b"canonical\n"
        files[INSTALLED_COPY] = b"old copy\n"
        self.assertEqual(self.run_with(files, ref, [("test install", INSTALLED_COPY, rel)]), 1)
        files[INSTALLED_COPY] = b"canonical\r\n"
        self.assertEqual(self.run_with(files, ref, [("test install", INSTALLED_COPY, rel)]), 0)

    def test_estop_coverage_files_are_guarded(self):
        for rel in ("scripts/hooks-estop-coverage.mjs", "hooks-samples/shared-guard-all-tools.hooks.json"):
            self.assertIn(rel, parity.GUARDS)
        files, ref = self.same_everywhere()
        files[parity.REPO / "scripts/hooks-estop-coverage.mjs"] += b"// drift\n"
        self.assertEqual(self.run_with(files, ref), 1)

    def test_crlf_counts_as_same(self):
        self.assertEqual(parity.sha(b"a\r\nb\r\n"), parity.sha(b"a\nb\n"))

    def test_unknown_ref_is_usage_error(self):
        self.assertEqual(parity.main(["--ref", "no-such-ref-xyz"]), 2)


if __name__ == "__main__":
    unittest.main()
