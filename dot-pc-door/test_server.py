"""Tests for the Dot PC door server (stdlib unittest; runs on Linux and Windows)."""
from __future__ import annotations

import json
import os
import pathlib
import platform
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server  # noqa: E402

TOKEN = "t" * 48
POSIX = platform.system() != "Windows"


class DoorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = pathlib.Path(self.tmp.name) / "state"
        self.door = server.Door(TOKEN, self.state, estop_path=str(pathlib.Path(self.tmp.name) / "no-estop.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, name, args):
        return self.door.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})["result"]

    def test_rejects_short_token(self):
        with self.assertRaises(ValueError):
            server.Door("short", self.state)

    def test_token_check(self):
        self.assertTrue(self.door.token_ok("Bearer " + TOKEN))
        self.assertFalse(self.door.token_ok("Bearer " + "x" * 48))
        self.assertFalse(self.door.token_ok(None))
        self.assertFalse(self.door.token_ok(TOKEN))

    def test_tools_list(self):
        res = self.door.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in res["result"]["tools"]}
        self.assertEqual(names, {"pc_status", "run_command", "list_dir", "read_file", "write_file"})

    def test_notification_gets_no_reply(self):
        self.assertIsNone(self.door.handle_rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    @unittest.skipUnless(POSIX, "uses /bin/sh")
    def test_run_command_runs(self):
        res = self.call("run_command", {"command": "echo hello"})
        self.assertFalse(res["isError"])
        self.assertIn("hello", res["content"][0]["text"])
        self.assertIn("exit code: 0", res["content"][0]["text"])

    def test_fence_blocks_force_push(self):
        res = self.call("run_command", {"command": "git push --force origin main"})
        self.assertTrue(res["isError"])
        self.assertIn("BLOCKED", res["content"][0]["text"])

    def test_estop_blocks(self):
        estop = pathlib.Path(self.tmp.name) / "estop.json"
        estop.write_text("{not json", encoding="utf-8")  # unreadable ESTOP fails closed for actions
        door = server.Door(TOKEN, self.state, estop_path=str(estop))
        res = door.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "write_file", "arguments": {"path": str(pathlib.Path(self.tmp.name) / "x.txt"), "content": "x"}}})["result"]
        self.assertTrue(res["isError"])

    @unittest.skipUnless(POSIX, "uses /bin/sh")
    def test_patient_data_redacted_from_output(self):
        res = self.call("run_command", {"command": "echo 'Patient John Smith UMRN A1234567'"})
        text = res["content"][0]["text"]
        self.assertNotIn("A1234567", text)
        self.assertIn("[PATIENT_REDACTED]", text)

    def test_file_round_trip_and_list(self):
        p = pathlib.Path(self.tmp.name) / "work" / "note.txt"
        self.assertFalse(self.call("write_file", {"path": str(p), "content": "draft text"})["isError"])
        self.assertEqual(self.call("read_file", {"path": str(p)})["content"][0]["text"], "draft text")
        self.assertIn("note.txt", self.call("list_dir", {"path": str(p.parent)})["content"][0]["text"])

    def test_off_switch(self):
        (self.state / "DISABLED").write_text("", encoding="utf-8")
        res = self.call("pc_status", {})
        self.assertTrue(res["isError"])
        self.assertIn("switched off", res["content"][0]["text"])

    def test_audit_is_content_free(self):
        if POSIX:
            self.call("run_command", {"command": "echo secretish-marker"})
        p = pathlib.Path(self.tmp.name) / "a.txt"
        self.call("write_file", {"path": str(p), "content": "content-marker"})
        audit = (self.state / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("secretish-marker", audit)
        self.assertNotIn("content-marker", audit)
        self.assertNotIn(str(p), audit)

    def test_stale_mirror_heartbeat_shuts_door(self):
        hb = pathlib.Path(self.tmp.name) / "heartbeat"
        door = server.Door(TOKEN, self.state, estop_path=str(pathlib.Path(self.tmp.name) / "no-estop.json"), heartbeat_path=str(hb))
        call = lambda: door.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_dir", "arguments": {"path": self.tmp.name}}})["result"]
        self.assertTrue(call()["isError"])  # missing heartbeat
        hb.write_text("ok")
        self.assertFalse(call()["isError"])  # fresh heartbeat
        old = hb.stat().st_mtime - 600
        os.utime(hb, (old, old))
        res = call()
        self.assertTrue(res["isError"])
        self.assertIn("ESTOP_MIRROR_STALE", res["content"][0]["text"])

    def test_unknown_tool(self):
        self.assertTrue(self.call("format_disk", {})["isError"])


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        door = server.Door(TOKEN, pathlib.Path(cls.tmp.name), estop_path=str(pathlib.Path(cls.tmp.name) / "none.json"))
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(door))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.tmp.cleanup()

    def post(self, body, token=TOKEN, path="/mcp"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_requires_token(self):
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=None)[0], 401)
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token="y" * 48)[0], 401)

    def test_initialize_and_list(self):
        code, body = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(code, 200)
        self.assertEqual(body["result"]["serverInfo"]["name"], "dot-pc-door")
        code, body = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(len(body["result"]["tools"]), 5)

    def test_wrong_path(self):
        self.assertEqual(self.post({}, path="/other")[0], 404)
        self.assertEqual(self.post({}, path="/pc-door/other")[0], 404)

    def test_tunnel_path(self):
        code, body = self.post({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, path="/pc-door/mcp")
        self.assertEqual(code, 200)
        self.assertEqual(len(body["result"]["tools"]), 5)
        self.assertEqual(self.post({}, token="wrong", path="/pc-door/mcp")[0], 401)


class SecretFenceTests(unittest.TestCase):
    """Josh 12 Dec 2026: everyday profile folders open, sign-ins, keys and credential stores never."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.profile = root / "Users" / "josh"
        (self.profile / "Documents").mkdir(parents=True)
        (self.profile / "AppData" / "Local").mkdir(parents=True)
        (self.profile / ".ssh").mkdir()
        (self.profile / "Documents" / "notes.txt").write_text("hello", encoding="utf-8")
        (self.profile / "Documents" / "server.pem").write_text("x", encoding="utf-8")
        self.door = server.Door(TOKEN, root / "state", estop_path=str(root / "none.json"), owner_profile=str(self.profile))

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, name, args):
        return self.door.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})["result"]

    def test_everyday_folder_open(self):
        res = self.call("read_file", {"path": str(self.profile / "Documents" / "notes.txt")})
        self.assertFalse(res["isError"], res)
        self.assertIn("hello", res["content"][0]["text"])
        res = self.call("list_dir", {"path": str(self.profile)})
        self.assertFalse(res["isError"], res)

    def test_profile_secret_folders_refused(self):
        for rel in ("AppData", "AppData/Local", ".ssh", ".ssh/id_ed25519", ".claude/credentials.json", ".git-credentials"):
            res = self.call("list_dir" if "." not in rel.split("/")[-1][1:] else "read_file", {"path": str(self.profile / rel)})
            self.assertTrue(res["isError"], rel)
            self.assertIn("SECRET_PATH", res["content"][0]["text"], rel)

    def test_key_files_refused_anywhere(self):
        res = self.call("read_file", {"path": str(self.profile / "Documents" / "server.pem")})
        self.assertIn("SECRET_PATH", res["content"][0]["text"])
        res = self.call("write_file", {"path": str(self.profile / "Documents" / ".env"), "content": "A=1"})
        self.assertIn("SECRET_PATH", res["content"][0]["text"])

    def test_browser_and_credential_paths_refused(self):
        for p in (r"C:\Users\x\AppData\Local\Google\Chrome\User Data\Default\Login Data",
                  r"C:\Users\x\AppData\Roaming\Microsoft\Credentials\abc"):
            self.assertTrue(self.door.secret_path(p.replace("\\", os.sep)), p)

    def test_secret_commands_refused(self):
        for cmd in ("cmdkey /list", "op read op://Private/x/password", "Get-StoredCredential -Target x",
                    "type $HOME\\.ssh\\id_rsa", f"Get-ChildItem '{self.profile}{os.sep}AppData'",
                    "Copy-Item 'C:/Users/x/AppData/Local/Google/Chrome/User Data/Default/Cookies' ."):
            res = self.call("run_command", {"command": cmd})
            self.assertTrue(res["isError"], cmd)
            self.assertIn("SECRET_PATH", res["content"][0]["text"], cmd)

    def test_clinical_folders_refused_where_windows_cannot_lock(self):
        for p in (r"G:\\My Drive\\Health WA\\notes.docx", "/mnt/g/My Drive/Patient letters/a.txt", "/x/WAHealth"):
            self.assertTrue(self.door.secret_path(p), p)
        res = self.call("run_command", {"command": "Get-ChildItem 'G:\\My Drive\\Health WA'"})
        self.assertIn("SECRET_PATH", res["content"][0]["text"])
        self.assertFalse(self.door.secret_path(str(self.profile / "Documents" / "healthy-recipes.txt")))

    @unittest.skipUnless(POSIX, "uses /bin/sh")
    def test_ordinary_command_allowed(self):
        res = self.call("run_command", {"command": f"ls '{self.profile / 'Documents'}'"})
        self.assertFalse(res["isError"], res)
        self.assertIn("notes.txt", res["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
