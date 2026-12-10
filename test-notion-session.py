#!/usr/bin/env python3
"""Offline tests for scripts/notion_session.py (mocked network; no Notion access)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("notion_session", ROOT / "scripts" / "notion_session.py")
ns = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(ns)


class _Resp:
    def __init__(self, raw: str):
        self._raw = raw.encode("utf-8")
        self.headers = {"Mcp-Session-Id": "sid-1"}

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(ns.NOTION_MCP_URL, code, "err", {}, io.BytesIO(b""))


class NotionSessionTests(unittest.TestCase):
    def setUp(self):
        self.sleep = mock.patch.object(ns.time, "sleep", lambda *_: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()

    def test_tool_call_not_replayed_on_503(self):
        calls = []

        def fake(req, timeout=0):
            calls.append(req)
            raise _http_error(503)

        with mock.patch.object(ns.urllib.request, "urlopen", fake):
            with self.assertRaises(urllib.error.HTTPError):
                ns.notion_call_tool("t", "sid", 7, "notion-update-page", {})
        self.assertEqual(len(calls), 1)

    def test_tool_call_retried_on_429(self):
        seq = [_http_error(429), _Resp(json.dumps({"jsonrpc": "2.0", "id": 7, "result": {"content": []}}))]

        def fake(req, timeout=0):
            item = seq.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with mock.patch.object(ns.urllib.request, "urlopen", fake):
            res, _ = ns.notion_rpc("t", {"jsonrpc": "2.0", "id": 7, "method": "tools/call"}, "sid", retry_ambiguous=False)
        self.assertEqual(res["id"], 7)

    def test_handshake_retried_on_503(self):
        seq = [_http_error(503), _Resp(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}))]

        def fake(req, timeout=0):
            item = seq.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with mock.patch.object(ns.urllib.request, "urlopen", fake):
            res, sid = ns.notion_rpc("t", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(res["id"], 1)
        self.assertEqual(sid, "sid-1")

    def test_sse_returns_matching_response_not_notification(self):
        raw = (
            'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
            'event: message\ndata: {"jsonrpc":"2.0","id":3,"result":{"ok":true}}\n\n'
        )
        with mock.patch.object(ns.urllib.request, "urlopen", lambda req, timeout=0: _Resp(raw)):
            res, _ = ns.notion_rpc("t", {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, "sid")
        self.assertEqual(res, {"jsonrpc": "2.0", "id": 3, "result": {"ok": True}})

    def test_windows_token_path_uses_localappdata(self):
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "hermes" / "mcp-tokens" / "notion.json"
            token.parent.mkdir(parents=True)
            token.write_text("{}", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "HERMES_HOME"}
            env["LOCALAPPDATA"] = tmp
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(ns.sys, "platform", "win32"):
                self.assertEqual(ns._notion_token_file(), token)

    def test_hermes_home_wins(self):
        with mock.patch.dict(os.environ, {"HERMES_HOME": "/x/hh"}):
            self.assertEqual(ns._notion_token_file(), Path("/x/hh") / "mcp-tokens" / "notion.json")


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
