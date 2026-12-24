"""Offline tests for protected_sweep.py: made-up folders, and a stand-in for icacls."""
import contextlib
import io
import json
import os
import pathlib
import shutil
import struct
import subprocess
import tempfile
import tracemalloc
import unittest
from unittest import mock

import protected_sweep as ps

SID = "S-1-5-21-1-2-3-1001"


class SweepTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.docs, self.work, self.drive = (self.root / n for n in ("Documents", "Worktrees", "drive"))
        self.state = self.root / "sweep"
        for folder in (self.docs, self.work, self.drive, self.state):
            folder.mkdir()
        self.beat = self.root / "beat"
        self.calls, self.refuse, self.now = [], set(), 1_000_000.0

    def make(self, base, *paths):
        for rel in paths:
            path = base / rel
            if rel.endswith("/"):
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("made up")

    def icacls(self, args):
        self.calls.append(args)
        return args[0] not in self.refuse

    def sweep(self):
        self.calls = []
        return ps.sweep([str(self.docs), str(self.work)], [str(self.work)], [str(self.drive)], SID, self.state, self.beat,
                        run=self.icacls, now=lambda: self.now)

    def denied(self):
        return sorted(os.path.relpath(args[0], self.root).replace(os.sep, "/") for args in self.calls)

    def test_locks_private_names_at_any_depth_and_nothing_else(self):
        self.make(self.docs, "a/b/c/d/e/Clinic letters/x/y.txt", "a/b/c/d/Vault/", "a/b/c/d/e/key.pem", "a/ok/notes.txt", "a/Passwords.xlsx")
        self.make(self.drive, "one/two/three/Patients/list.txt", "Windows/secret/", "one/Windows/secret/")
        result = self.sweep()
        self.assertEqual(self.denied(), sorted([
            "Documents/a/b/c/d/e/Clinic letters", "Documents/a/b/c/d/Vault", "Documents/a/b/c/d/e/key.pem",
            "Documents/a/Passwords.xlsx", "drive/one/two/three/Patients", "drive/one/Windows/secret"]))
        rights = {os.path.basename(args[0]): args[1:] for args in self.calls}
        self.assertEqual(rights["Vault"], ["/deny", f"*{SID}:(OI)(CI)F"])
        self.assertEqual(rights["key.pem"], ["/deny", f"*{SID}:F"])
        self.assertTrue(result["complete"])
        self.assertTrue(self.beat.exists())

    def track(self, checkout, *names, version=2, git=".git", mode=0o100644):
        """Write a minimal Git index listing `names`."""
        body = struct.pack(">4sLL", b"DIRC", version, len(names))
        for name in names:
            raw = b"\0" * 24 + struct.pack(">L", mode) + b"\0" * 32 + struct.pack(">H", len(name)) + name.encode()
            body += raw + b"\0" * (8 - len(raw) % 8)
        path = self.work / checkout / git / "index"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def test_private_folder_dropped_into_a_checkout_is_locked(self):
        self.make(self.work, "app/src/clinical-view/a.ts", "app/Patients made up/a.txt", "loose/.git/", "loose/secrets/a.txt",
                  "Clinic/.git/", "Clinic/a.txt", "new/.git/", "new/vault/a.txt")
        self.track("app", "README.md", "src/clinical-view/a.ts")
        self.track("new", "vault/a.txt", version=4)  # a layout this cannot read counts as untracked
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/Clinic", "Worktrees/app/Patients made up", "Worktrees/loose/secrets", "Worktrees/new/vault"])

    def test_linked_worktree_is_read_but_a_network_one_is_not(self):
        self.make(self.work, "main/.git/", "wt/vault/a.py", "far/vault/a.py")
        self.track("main", "vault/a.py", git=".git/worktrees/wt")
        (self.work / "wt" / ".git").write_text(f"gitdir: {self.work / 'main' / '.git' / 'worktrees' / 'wt'}\n")
        for target in ("//host/share", "\\\\host\\share", "/\\host\\share", "\\/host/share"):
            (self.work / "far" / ".git").write_text(f"gitdir: {target}\n")
            with mock.patch.object(ps.protected_names.os, "stat", wraps=os.stat) as looked:
                self.assertEqual(ps.protected_names.tracked_paths(str(self.work / "far")), frozenset(), target)
            self.assertFalse([call for call in looked.call_args_list if "host" in str(call)], target)
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/far/vault"])

    def test_forged_index_is_refused_cheaply(self):
        self.make(self.work, "app/vault/")
        for name in ("a/" * 500_000, "x" * 5000, "a/" * 65 + "vault"):
            path = self.work / "app" / ".git" / "index"
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(struct.pack(">4sLL", b"DIRC", 2, 1) + b"\0" * 62 + name.encode() + b"\0" * 9)
            self.assertEqual(ps.protected_names.tracked_paths(str(self.work / "app")), frozenset())

    def test_untracked_items_in_a_tracked_private_folder_are_locked(self):
        self.make(self.work, "app/src/patients/.gitkeep", "app/src/patients/list.csv", "app/src/patients/ui/a.ts",
                  "app/src/patients/ui/notes.txt", "app/src/patients/new/b.txt", "app/src/plain/c.txt",
                  "app/src/patients/node_modules/x/a.js")
        self.track("app", "src/patients/.gitkeep", "src/patients/ui/a.ts")
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/app/src/patients/list.csv", "Worktrees/app/src/patients/new",
                                         "Worktrees/app/src/patients/ui/notes.txt"])

    def test_a_planted_git_folder_does_not_reopen_a_private_folder(self):
        self.make(self.work, "app/src/patients/a.ts", "app/src/patients/list.csv", "app/src/patients/ui/b.ts", "app/src/patients/ui/c.csv")
        self.track("app", "src/patients/a.ts", "src/patients/ui/b.ts")
        expected = ["Worktrees/app/src/patients/list.csv", "Worktrees/app/src/patients/ui/c.csv"]
        self.make(self.work, "app/src/patients/.git/", "app/src/patients/ui/.git/")
        self.track("app/src/patients", "list.csv")
        self.sweep()
        self.assertEqual(self.denied(), sorted([*expected, "Worktrees/app/src/patients/.git", "Worktrees/app/src/patients/ui/.git"]))

    def test_a_submodule_with_a_private_name_keeps_working(self):
        self.make(self.work, "app/libs/vault/.git/", "app/libs/vault/main.py", "app/libs/vault/secrets/a.txt")
        self.track("app", "libs/vault", mode=0o160000)
        self.track("app/libs/vault", "main.py")
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/app/libs/vault/secrets"])

    def test_a_submodule_entry_without_a_checkout_earns_nothing(self):
        self.make(self.work, "app/libs/vault/notes.csv", "app/more/vault/.git/", "app/more/vault/notes.csv")
        self.track("app", "libs/vault", "more/vault", mode=0o160000)
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/app/libs/vault/notes.csv", "Worktrees/app/more/vault/.git", "Worktrees/app/more/vault/notes.csv"])

    def test_a_private_checkout_opens_only_what_its_own_list_names(self):
        self.make(self.work, "app/libs/vault/list.csv", "app/libs/vault/x", "Patients/list.csv", "Patients/x", "Patients/new/a.txt",
                  "Patients/sub/b.py", "Patients/sub/c.csv", "Patients/node_modules/x/a.js")
        self.track("app", "libs/vault", mode=0o160000)
        self.track("app/libs/vault", "x")
        self.track("Patients", "x", "sub/b.py")
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/Patients/list.csv", "Worktrees/Patients/new", "Worktrees/Patients/sub/c.csv",
                                         "Worktrees/app/libs/vault/list.csv"])

    def test_a_private_named_worktree_keeps_its_git_file(self):
        self.make(self.work, "main/.git/", "vault/a.py", "vault/list.csv")
        self.track("main", "a.py", git=".git/worktrees/v")
        (self.work / "vault" / ".git").write_text(f"gitdir: {self.work / 'main' / '.git' / 'worktrees' / 'v'}\n")
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/vault/list.csv"])

    def test_a_lock_that_hangs_counts_as_not_locked(self):
        with mock.patch.object(ps.subprocess, "run", side_effect=subprocess.TimeoutExpired("icacls", 1)):
            self.assertFalse(ps._icacls(["x"]))

    def test_forged_index_cannot_use_much_memory(self):
        names = [f"{n:05d}\U0001F600" + "b" * 3900 + "/a" * 64 for n in range(2000)]
        self.make(self.work, "app/vault/")
        body = struct.pack(">4sLL", b"DIRC", 2, len(names))
        for name in names:
            raw = b"\0" * 62 + name.encode()
            body += raw + b"\0" * (8 - len(raw) % 8)
        index = self.work / "app" / ".git" / "index"
        index.parent.mkdir()
        index.write_bytes(body)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.assertEqual(ps.protected_names.tracked_paths(str(self.work / "app")), frozenset())
        self.assertLess(tracemalloc.get_traced_memory()[1], 100 * 1024 * 1024)

    def test_reads_an_index_written_by_git(self):
        if not shutil.which("git"):
            self.skipTest("no git")
        self.make(self.work, "app/src/password-reset/a.ts", "app/src/a.ts", "app/.npmrc", "app/vault/x.txt", "app/deep/secret/one/two.md")
        git = lambda *args: subprocess.run(["git", "-C", str(self.work / "app"), *args], check=True, capture_output=True)
        git("init", "-q")
        git("-c", "index.version=2", "add", "src", ".npmrc", "deep")
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/app/vault"])

    def test_code_in_a_work_checkout_keeps_working_but_its_keys_are_locked(self):
        self.make(self.work, "app/.git/", "app/src/password-reset/a.ts", "app/.env", "app/.env.example", "app/node_modules/x/k.pem", "app/.venv/secret/",
                  "agentvault/.git/HEAD", "agentvault/main.py", "loose/secrets/a.txt")
        self.make(self.docs, ".git/", "Vault/a.txt", "tool/secrets.py", "tool/cacert.pem", "tool/site-packages/credentials/a.py")
        self.track("app", "src/password-reset/a.ts")
        self.track("agentvault", "main.py")
        self.sweep()
        self.assertEqual(self.denied(), ["Documents/Vault", "Worktrees/app/.env", "Worktrees/loose/secrets"])

    def test_does_not_follow_links(self):
        self.make(self.root, "elsewhere/Vault/")
        try:
            os.symlink(self.root / "elsewhere", self.docs / "link", target_is_directory=True)
        except OSError:
            self.skipTest("this account cannot make links")
        os.symlink(self.docs, self.docs / "loop", target_is_directory=True)
        self.assertTrue(self.sweep()["complete"])
        self.assertEqual(self.denied(), [])

    def test_repeats_only_for_new_replaced_or_day_old_locks(self):
        self.make(self.docs, "x/Vault/")
        self.assertEqual(self.sweep()["new"], 1)
        self.sweep()
        self.assertEqual(self.calls, [])
        (self.docs / "x" / "Vault").rename(self.docs / "x" / "moved")
        self.make(self.docs, "x/Vault/")
        self.sweep()
        self.assertEqual(self.denied(), ["Documents/x/Vault"])
        self.now += ps.REAPPLY_S
        self.sweep()
        self.assertEqual(self.denied(), ["Documents/x/Vault"])

    def test_a_lock_that_fails_leaves_no_heartbeat_and_is_retried(self):
        self.make(self.docs, "Vault/")
        self.refuse = {str(self.docs / "Vault")}
        result = self.sweep()
        self.assertEqual((result["complete"], result["not_locked"]), (False, 1))
        self.assertFalse(self.beat.exists())
        self.refuse = set()
        self.assertTrue(self.sweep()["complete"])
        self.assertEqual(len(self.calls), 1)

    def test_an_unreadable_folder_leaves_no_heartbeat(self):
        self.make(self.docs, "shut/")
        real = os.scandir

        def scandir(path):
            if str(path).endswith("shut"):
                raise PermissionError(13, "made up")
            return real(path)

        with mock.patch.object(ps.os, "scandir", scandir):
            self.assertEqual(self.sweep()["unreadable"], 1)
        self.assertFalse(self.beat.exists())

    def test_undo_removes_only_what_the_sweep_added(self):
        self.make(self.docs, "Vault/", "Clinic/")
        self.sweep()
        self.calls = []
        self.assertEqual(ps.undo(SID, self.state, keep=[str(self.docs / "Clinic")], run=self.icacls), {"removed": 1, "failed": 0})
        self.assertEqual(self.calls, [[str(self.docs / "Vault"), "/remove:d", f"*{SID}"]])

    def test_damaged_record_is_kept_and_locks_are_reapplied(self):
        self.make(self.docs, "Vault/")
        (self.state / "denied.json").write_text("{broken")
        self.assertTrue(self.sweep()["complete"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(list(self.state.glob("denied.damaged-*"))), 1)

    def test_command_line_prints_counts_not_names_and_needs_a_real_account(self):
        self.make(self.docs, "Patients made up/")
        record = self.root / "record.json"
        args = ["--record", str(record), "--state-dir", str(self.state), "--heartbeat", str(self.beat)]
        for sid, code in (("S-1-5-32-544", 2), ("", 2), (SID, 0)):
            record.write_text("\ufeff" + json.dumps({"account_sid": sid, "profile_folders": [str(self.docs)], "work_folders": []}), encoding="utf-8")
            out = io.StringIO()
            with mock.patch.object(ps.subprocess, "run", return_value=mock.Mock(returncode=0)), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ps.main(args), code)
            self.assertNotIn("Patients", out.getvalue())


if __name__ == "__main__":
    unittest.main()
