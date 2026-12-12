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


if __name__ == "__main__":
    unittest.main()
