"""Offline tests for protected_sweep.py: made-up folders, and a stand-in for icacls."""
import contextlib
import ctypes
import io
import json
import os
import pathlib
import secrets
import shutil
import struct
import subprocess
import tempfile
import tracemalloc
import unittest
from unittest import mock

import protected_sweep as ps

SID = "S-1-5-21-1-2-3-1001"
JOSH = "S-1-5-21-1-2-3-1000"


class SweepTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name).resolve()  # Windows may give a short name such as RUNNER~1
        self.docs, self.work, self.drive = (self.root / n for n in ("Documents", "Worktrees", "drive"))
        self.state = self.root / "sweep"
        for folder in (self.docs, self.work, self.drive, self.state):
            folder.mkdir()
        self.beat = self.root / "beat"
        self.calls, self.refuse, self.now = [], set(), 1_000_000.0
        self.owner, self.locks = {}, {}  # stand-ins for what Windows holds: path to owner, path to Deny
        self.apart = set()  # items that do not take on the Deny of the folder they are in

    def make(self, base, *paths):
        for rel in paths:
            path = base / rel
            if rel.endswith("/"):
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("made up")

    def icacls(self, args):
        args = [args[0].removeprefix("\\\\?\\"), *args[1:]]
        self.calls.append(args)
        if args[0] in self.refuse:
            return False
        if args[1] == "/setowner":
            self.owner[args[0]] = args[2].lstrip("*")
        elif args[1] == "/deny":
            self.locks[args[0]] = "(D;OICI;FA;;;" if "(OI)(CI)" in args[2] else "(D;;FA;;;"
        else:
            self.locks.pop(args[0], None)
        return True

    def security(self, path):
        lock = self.locks.get(path)
        if not lock and path not in self.apart and any(
                self.locks.get(str(folder)) == "(D;OICI;FA;;;" for folder in pathlib.Path(path).parents):
            lock = "(D;OICIID;FA;;;" if os.path.isdir(path) else "(D;ID;FA;;;"
        return f"O:{self.owner.get(path, JOSH)}D:AI{lock + SID + ')' if lock else ''}(A;ID;FA;;;SY)"

    def sweep(self):
        self.calls = []
        return ps.sweep([str(self.docs), str(self.work)], [str(self.work)], [str(self.drive)], SID, self.state, self.beat,
                        run=self.icacls, now=lambda: self.now, read=self.security)

    def denied(self):
        return sorted(os.path.relpath(args[0], self.root).replace(os.sep, "/") for args in self.calls if args[1] == "/deny")

    def test_locks_private_names_at_any_depth_and_nothing_else(self):
        self.make(self.docs, "a/b/c/d/e/Clinic letters/x/y.txt", "a/b/c/d/Vault/", "a/b/c/d/e/key.pem", "a/ok/notes.txt", "a/Passwords.xlsx")
        self.make(self.drive, "one/two/three/Patients/list.txt", "Windows/secret/", "one/Windows/secret/")
        result = self.sweep()
        self.assertEqual(self.denied(), sorted([
            "Documents/a/b/c/d/e/Clinic letters", "Documents/a/b/c/d/Vault", "Documents/a/b/c/d/e/key.pem",
            "Documents/a/Passwords.xlsx", "drive/one/two/three/Patients", "drive/one/Windows/secret"]))
        rights = {os.path.basename(args[0]): args[1:] for args in self.calls}
        self.assertEqual(rights["Vault"], ["/deny", f"*{SID}:(OI)(CI)F", "/L"])
        self.assertEqual(rights["key.pem"], ["/deny", f"*{SID}:F", "/L"])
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
        self.make(self.work, "app/libs/vault/list.csv", "app/libs/vault/x.py", "Patients/list.csv", "Patients/x.py", "Patients/new/a.txt",
                  "Patients/sub/b.py", "Patients/sub/c.csv", "Patients/node_modules/x/a.js")
        self.track("app", "libs/vault", mode=0o160000)
        self.track("app/libs/vault", "x.py")
        self.track("Patients", "x.py", "sub/b.py")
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
        self.assertEqual(ps.undo(SID, self.state, keep=[str(self.docs / "Clinic")], run=self.icacls),
                         {"removed": 1, "failed": 0, "not_found": 0})
        remove = [str(self.docs / "Vault"), "/remove:d", f"*{SID}"]
        self.assertEqual(self.calls, [[*remove, "/T", "/C", "/L"], [*remove, "/T", "/L"]])

    def test_undo_finds_renamed_folders_and_survives_a_damaged_record(self):
        self.make(self.docs, "Vault/", "Clinic/")
        self.sweep()
        (self.docs / "Vault").rename(self.docs / "Old vault")
        find = lambda: ps.find_protected([str(self.docs)])[0]
        self.calls = []
        self.assertEqual(ps.undo(SID, self.state, run=self.icacls, find=find), {"removed": 2, "failed": 0, "not_found": 1})
        self.assertIn(str(self.docs / "Old vault"), [args[0] for args in self.calls])
        for damage in ("{broken", "[]", '{"x": 1}'):
            (self.state / "denied.json").write_text(damage)
            self.assertEqual(ps.undo(SID, self.state, run=self.icacls, find=find), {"removed": 2, "failed": 0, "not_found": 0})

    def test_a_lock_that_was_taken_off_is_put_back_on_the_next_pass(self):
        self.make(self.docs, "Vault/")
        self.sweep()
        vault = str(self.docs / "Vault")
        for lock in (None, "(A;;FA;;;WD)(D;OICI;FA;;;", "(D;OICI;FR;;;", "(D;;FA;;;"):
            self.locks[vault] = lock
            self.assertTrue(self.sweep()["complete"], lock)
            self.assertEqual(self.denied(), ["Documents/Vault"], lock)

    def test_items_dot_owns_change_hands(self):
        self.make(self.docs, "Vault/in/a.txt", "Vault/b.txt")
        vault, inner = str(self.docs / "Vault"), str(self.docs / "Vault" / "in")
        self.owner = {vault: SID, inner: SID}
        self.assertTrue(self.sweep()["complete"])
        self.assertEqual(self.owner, {vault: ps.ADMINISTRATORS, inner: ps.ADMINISTRATORS})
        self.assertEqual(self.denied(), ["Documents/Vault", "Documents/Vault/in"])
        self.owner[vault] = SID
        self.sweep()
        self.assertEqual(self.owner[vault], ps.ADMINISTRATORS)

    def test_an_open_item_in_a_locked_folder_is_locked_on_the_next_pass(self):
        self.make(self.docs, "Vault/in/a.txt", "Vault/in/b.txt")
        self.sweep()
        self.make(self.docs, "Vault/moved/c.txt", "Vault/in/d.txt")
        moved, single = str(self.docs / "Vault" / "moved"), str(self.docs / "Vault" / "in" / "d.txt")
        self.apart = {moved, single}
        self.owner[single] = SID
        self.assertTrue(self.sweep()["complete"])
        self.assertEqual(self.denied(), ["Documents/Vault/in/d.txt", "Documents/Vault/moved"])
        self.assertEqual(self.owner[single], ps.ADMINISTRATORS)
        self.sweep()
        self.assertEqual(self.calls, [])

    def test_one_item_that_cannot_be_locked_does_not_stop_the_others(self):
        self.make(self.docs, "Vault/a.txt", "Vault/b.txt", "Vault/c.txt")
        paths = [str(self.docs / "Vault" / name) for name in ("a.txt", "b.txt", "c.txt")]
        for first in (True, False):  # when the folder is first locked, and on a later pass
            self.apart, self.refuse = set(paths), {paths[1]}
            self.beat.unlink(missing_ok=True)
            result = self.sweep()
            self.assertEqual((result["complete"], result["not_locked"]), (False, 1), first)
            self.assertFalse(self.beat.exists())
            self.assertEqual([self.locks.get(path) for path in paths], ["(D;;FA;;;", None, "(D;;FA;;;"], first)
            self.refuse = set()
            self.assertTrue(self.sweep()["complete"])
            for path in paths:
                self.locks.pop(path)

    def test_what_counts_as_shut(self):
        for sddl, shut in ((f"(D;ID;FA;;;{SID})(A;ID;FA;;;SY)", True), (f"(D;;FA;;;{SID})", True), (f"(D;OICIIOID;FA;;;{SID})(A;;FA;;;WD)", False),
                           (f"(A;;FR;;;WD)(D;ID;FA;;;{SID})", False), (f"(D;;FR;;;{SID})(A;;FA;;;WD)", False), ("(A;;FA;;;WD)", False), ("", False)):
            self.assertEqual(ps._shut(f"O:{JOSH}D:AI{sddl}", SID), shut, sddl)
        self.assertFalse(ps._shut(f"O:{SID}D:(D;;FA;;;{SID})", SID))

    def cloning(self, checkout):
        """What a clone looks like before Git has written its list."""
        self.make(self.work, f"{checkout}/.git/HEAD", f"{checkout}/.git/index.lock")

    def test_a_clone_in_progress_is_not_locked_but_its_private_files_are(self):
        self.make(self.work, "app/src/credentials/index.ts", "app/src/patients/list.csv", "app/.env", "vault/a.py", "vault/notes.csv")
        self.cloning("app")
        self.cloning("vault")
        locked = ["Worktrees/app/.env", "Worktrees/app/src/patients/list.csv", "Worktrees/vault/notes.csv"]
        result = self.sweep()
        self.assertEqual((self.denied(), result["waiting"], result["complete"]), (locked, 2, True))
        for checkout, names in (("app", ["src/credentials/index.ts"]), ("vault", ["a.py"])):
            (self.work / checkout / ".git" / "index.lock").unlink()
            self.track(checkout, *names)
        self.assertEqual(self.sweep()["waiting"], 0)
        self.assertEqual(self.denied(), ["Worktrees/app/src/patients"])

    def test_waiting_for_git_ends_after_an_hour(self):
        self.make(self.work, "app/vault/a.py")
        self.cloning("app")
        self.sweep()
        self.now += ps.GIT_WAIT_S - 1
        self.assertEqual((self.sweep()["waiting"], self.denied()), (1, []))
        self.now += 1
        self.assertEqual((self.sweep()["waiting"], self.denied()), (0, ["Worktrees/app/vault"]))
        self.sweep()
        self.make(self.work, "app/secrets/a.py")
        self.sweep()
        self.assertEqual(self.denied(), ["Worktrees/app/secrets"])  # still the same wait, so no second hour

    def test_a_folder_git_adds_during_the_look_is_left_for_the_next_pass(self):
        self.make(self.work, "app/.git/HEAD", "app/vault/a.py", "app/patients/list.csv")
        self.track("app", "README.md", "patients/a.py")
        real = ps.find_protected

        def then_git_finishes(*args):
            found = real(*args)
            self.track("app", "README.md", "patients/a.py", "vault/a.py")
            return found

        with mock.patch.object(ps, "find_protected", then_git_finishes):
            self.assertEqual(self.sweep()["waiting"], 1)
        self.assertEqual(self.denied(), ["Worktrees/app/patients/list.csv"])
        self.sweep()
        self.assertEqual(self.denied(), [])

    def test_a_damaged_wait_record_starts_again(self):
        self.make(self.work, "app/vault/a.py")
        self.cloning("app")
        for damage in ("{broken", "[]", json.dumps({str(self.work / "app"): {"since": "x"}}), json.dumps({str(self.work / "app"): {"since": 9e9}})):
            (self.state / "waiting.json").write_text(damage)
            self.assertEqual(self.sweep()["waiting"], 1, damage)

    def release(self, path, keep=()):
        self.calls = []
        return ps.release(str(path), SID, self.state, keep=[str(item) for item in keep], run=self.icacls,
                          find=lambda: ps.find_protected([str(self.docs), str(self.work)], [str(self.work)]))

    def test_release_unlocks_only_what_is_no_longer_private(self):
        self.make(self.work, "app/.git/", "app/vault/a.py", "app/secrets/b.py")
        self.sweep()
        vault = self.work / "app" / "vault"
        self.assertEqual(self.release(vault), "it still counts as private")
        self.assertEqual(self.release(vault / "a.py"), "it still counts as private")
        self.assertEqual(self.calls, [])
        self.track("app", "vault/a.py")
        for keep in (vault, vault / "a.py", self.work):
            self.assertEqual(self.release(vault, [keep]), "the installer protects it")
        self.refuse = {str(vault)}
        self.assertEqual(self.release(vault), "Windows did not remove every lock")
        self.assertIn(str(vault), json.loads((self.state / "denied.json").read_text()))
        self.refuse = set()
        self.assertEqual(self.release(vault), "")
        self.assertEqual(list(json.loads((self.state / "denied.json").read_text())), [str(self.work / "app" / "secrets")])
        self.assertEqual(self.release(self.work / "gone"), "not found")
        self.sweep()
        self.assertEqual(self.denied(), [])

    def test_credential_data_files_are_never_project_files(self):
        for name in ("credentials.json", "secrets.yml", "client_secret_1.json", "service-account-dev.json", "token.json", "gcp-credentials.json",
                     "passwords.json", "vault.yml", "private-key.json", "clientsecret.json", "credentials.production.json"):
            self.assertFalse(ps.protected_names.project_file(name), name)
        for name in ("package.json", "design-tokens.json.ts", "tsconfig.json", "secrets.py", "README.md"):
            self.assertTrue(ps.protected_names.project_file(name), name)

    def test_a_lock_windows_does_not_show_leaves_no_heartbeat(self):
        self.make(self.docs, "Vault/")
        self.security = lambda path: f"O:{JOSH}D:(A;;FA;;;SY)"
        self.assertEqual(self.sweep()["not_locked"], 1)
        self.assertFalse(self.beat.exists())

    def test_git_tracking_never_opens_a_key_or_a_document(self):
        self.make(self.work, "app/Patients/list.csv", "app/Patients/a.pdf", "app/Patients/a.py", "app/Patients/a.md", "app/.env", "app/id_rsa")
        self.track("app", "Patients/list.csv", "Patients/list.csv/x", "Patients/a.pdf", "Patients/a.py", "Patients/a.md", ".env", "id_rsa")
        self.sweep()
        self.assertEqual(self.denied(), [f"Worktrees/app/{name}" for name in (".env", "Patients/a.pdf", "Patients/list.csv", "id_rsa")])
        for name, closed in (("Patients/list.csv", True), ("Patients/a.pdf", True), (".env", True), ("Patients/a.py", False), ("Patients", False)):
            self.assertEqual(ps.protected_names.protected_path(str(self.work / "app" / name), [str(self.work)]), closed, name)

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
            shown = f"O:{JOSH}D:(D;OICI;FA;;;{sid})"
            with mock.patch.object(ps.subprocess, "run", return_value=mock.Mock(returncode=0)), \
                    mock.patch.object(ps, "_security", return_value=shown), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ps.main(args), code)
            self.assertNotIn("Patients", out.getvalue())


@unittest.skipUnless(os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true",
                     "makes a Windows account, so it runs only on a throwaway GitHub machine")
class RealWindowsTests(unittest.TestCase):
    """The same sweep against real permissions, looked at through a real second account."""

    def setUp(self):
        self.name, password = "dot-sweep-test", "aA1!" + secrets.token_urlsafe(6)  # net asks a question above 14
        subprocess.run(["net", "user", self.name, password, "/add"], check=True, capture_output=True)
        self.addCleanup(subprocess.run, ["net", "user", self.name, "/delete"], capture_output=True)
        self.sid = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-LocalUser {self.name}).SID.Value"],
                                  check=True, capture_output=True, text=True).stdout.strip()
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.token = ctypes.c_void_p()
        self.assertTrue(self.advapi.LogonUserW(self.name, ".", password, 3, 0, ctypes.byref(self.token)), ctypes.get_last_error())
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="dot-sweep-", dir="C:\\"))
        self.addCleanup(shutil.rmtree, "\\\\?\\" + str(self.root), ignore_errors=True)
        self.work, self.state = self.root / "Work", self.root / "state"
        self.work.mkdir()
        self.state.mkdir()
        self.assertTrue(ps._icacls([str(self.work), "/grant", f"*{self.sid}:(OI)(CI)M"]))

    @contextlib.contextmanager
    def as_dot(self):
        self.assertTrue(self.advapi.ImpersonateLoggedOnUser(self.token))
        try:
            yield
        finally:
            self.advapi.RevertToSelf()

    def reopen(self, path):
        """Try what an owner may do: replace the permission list. 0 means it worked, 5 means refused."""
        with self.as_dot():
            return self.advapi.SetNamedSecurityInfoW(ctypes.c_wchar_p(str(path)), 1, 4, None, None, None, None)

    def closed(self, path):
        with self.as_dot():
            try:
                os.listdir(path) if os.path.isdir(path) else open(path).close()
            except PermissionError:
                return True
            return False

    def sweep(self):
        return ps.sweep([str(self.work)], [], [], self.sid, self.state, self.root / "beat")

    def test_a_real_account_is_shut_out_and_let_back_in(self):
        vault, odd, plain = self.work / "Vault", "\\\\?\\" + str(self.work / "Patients."), self.work / "plain"
        with self.as_dot():  # so the other account owns these
            for folder in (vault, vault / "in", plain):
                folder.mkdir()
            (vault / "in" / "a.txt").write_text("made up")
        (vault / "b.txt").write_text("made up")
        (self.work / "key.pem").write_text("made up")
        os.mkdir(odd)
        items = (vault, vault / "in", vault / "in" / "a.txt", vault / "b.txt", self.work / "key.pem", odd)
        self.assertFalse([str(path) for path in items if self.closed(path)])
        self.assertEqual(self.reopen(plain), 0)  # shows that an owner can, so the refusals below mean something

        self.assertTrue(self.sweep()["complete"], (self.state / "last-problems.json").read_text())
        self.assertFalse([str(path) for path in items if not self.closed(path)])
        self.assertEqual([self.reopen(path) for path in (vault, vault / "in", vault / "in" / "a.txt")], [5, 5, 5])
        self.assertFalse(self.closed(plain))

        self.assertTrue(ps._icacls([str(vault), "/remove:d", f"*{self.sid}"]))
        self.assertFalse(self.closed(vault))
        self.assertTrue(self.sweep()["complete"])
        self.assertTrue(self.closed(vault))

        self.assertEqual(ps.undo(self.sid, self.state)["failed"], 0)
        self.assertFalse([str(path) for path in items if self.closed(path)])

    def test_a_file_moved_into_a_locked_folder_is_locked(self):
        vault, loose = self.work / "Vault", self.work / "loose.txt"
        vault.mkdir()
        self.assertTrue(self.sweep()["complete"])
        loose.write_text("made up")
        self.assertTrue(ps._icacls([str(loose), "/inheritance:r", "/grant:r", f"*{self.sid}:F", f"*{ps.ADMINISTRATORS}:F", "*S-1-5-18:F"]))
        moved = vault / "loose.txt"
        loose.rename(moved)
        self.assertFalse(self.closed(moved))  # the folder's own Deny does not reach it
        self.assertTrue(self.sweep()["complete"], (self.state / "last-problems.json").read_text())
        self.assertTrue(self.closed(moved))

    def test_release_opens_a_real_folder(self):
        vault = self.work / "Vault"
        vault.mkdir()
        (vault / "a.txt").write_text("made up")
        self.assertTrue(self.sweep()["complete"])
        find = lambda: ps.find_protected([str(self.work)])
        self.assertEqual(ps.release(str(vault), self.sid, self.state, find=find), "it still counts as private")
        plain = self.work / "plain"
        vault.rename(plain)
        self.assertTrue(self.closed(plain))
        self.assertEqual(ps.release(str(plain), self.sid, self.state, find=find), "")
        self.assertFalse(self.closed(plain) or self.closed(plain / "a.txt"))

    def test_undo_reports_a_file_it_could_not_change(self):
        vault = self.work / "Vault"
        vault.mkdir()
        held = vault / "held.txt"
        held.write_text("made up")
        self.assertTrue(self.sweep()["complete"])
        self.assertTrue(ps._icacls([str(held), "/setowner", "*S-1-5-18"]))
        self.assertTrue(ps._icacls([str(held), "/inheritance:r", "/grant:r", "*S-1-5-18:F"]))  # now only SYSTEM may change it
        self.assertEqual(ps.undo(self.sid, self.state), {"removed": 0, "failed": 1, "not_found": 0})


if __name__ == "__main__":
    unittest.main()
