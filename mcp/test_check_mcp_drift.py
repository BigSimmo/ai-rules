#!/usr/bin/env python3
"""Unit tests for deprecated connector enforcement in mcp/check-mcp-drift.py."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = MCP_DIR / "manifest.json"
DRIFT_PATH = MCP_DIR / "check-mcp-drift.py"


def _load_drift_module():
    spec = importlib.util.spec_from_file_location("check_mcp_drift_unit", DRIFT_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestDeprecatedConnectorDrift(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.drift = _load_drift_module()
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    def _write_synthetic_manifest(self, root: Path, *, enabled: list[str], disabled: list[str] | None = None) -> Path:
        manifest_file = root / "manifest.json"
        paperclip = self.manifest["tools"]["paperclip"]
        data = {
            "tools": {
                "paperclip": {
                    "canonical_connector": paperclip["canonical_connector"],
                    "deprecated_aliases": list(paperclip["deprecated_aliases"]),
                }
            },
            "clients": {
                "claude_code": {
                    "live_mcp_servers": {
                        "enabled": enabled,
                        "disabled": disabled or [],
                    }
                }
            },
        }
        manifest_file.write_text(json.dumps(data), encoding="utf-8")
        return manifest_file

    def _write_claude_config(self, home: Path, servers: dict) -> None:
        (home / ".claude.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")

    def test_checked_in_manifest_defines_canonical_paperclip_and_no_deprecated_clients(self):
        paperclip = self.manifest["tools"]["paperclip"]
        self.assertEqual(paperclip["canonical_connector"], "user-Paperclip-hub")
        self.assertEqual(paperclip["deprecated_aliases"], ["user-Paperclip-xai", "user-Paperclip"])
        deprecated_norm = {self.drift._norm(a) for a in paperclip["deprecated_aliases"]}
        for cid, cmeta in self.manifest["clients"].items():
            live = cmeta.get("live_mcp_servers", {})
            for state in ("enabled", "disabled"):
                for name in live.get(state, []):
                    self.assertNotIn(
                        self.drift._norm(name),
                        deprecated_norm,
                        f"{cid} lists deprecated Paperclip alias {name!r} in {state}",
                    )
            for name in cmeta.get("external_servers", []):
                self.assertNotIn(
                    self.drift._norm(name),
                    deprecated_norm,
                    f"{cid} lists deprecated Paperclip alias {name!r} in external_servers",
                )

    def test_clean_canonical_and_paperclip_pass(self):
        for expected in (["paperclip"], ["user-Paperclip-hub"], ["paperclip", "user-Paperclip-hub"]):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as td:
                home = Path(td)
                manifest_file = self._write_synthetic_manifest(home, enabled=expected)
                self._write_claude_config(home, {name: {} for name in expected})
                report = self.drift.audit_mcp_drift(home, manifest_file, require_present=True)
                self.assertTrue(report["ok"], report)
                self.assertEqual(report["drift_count"], 0)
                entry = report["clients"][0]
                self.assertEqual(entry["status"], "MATCH")
                self.assertEqual(entry["diff"]["deprecated_present"], [])

    def test_deprecated_paperclip_aliases_detected_enabled_and_disabled(self):
        cases = (
            ("user-Paperclip-xai", False, "enabled"),
            ("user-Paperclip-xai", True, "disabled"),
            ("user-Paperclip", False, "enabled"),
            ("user-Paperclip", True, "disabled"),
            ("user_paperclip_xai", False, "enabled"),
            ("USER-PAPERCLIP", True, "disabled"),
        )
        for alias, disabled, state in cases:
            with self.subTest(alias=alias, state=state), tempfile.TemporaryDirectory() as td:
                home = Path(td)
                manifest_file = self._write_synthetic_manifest(home, enabled=["paperclip"])
                self._write_claude_config(
                    home,
                    {
                        "paperclip": {},
                        alias: {"disabled": True} if disabled else {},
                    },
                )
                report = self.drift.audit_mcp_drift(home, manifest_file, require_present=True)
                self.assertFalse(report["ok"], report)
                self.assertEqual(report["drift_count"], 1)
                entry = report["clients"][0]
                self.assertEqual(entry["status"], "DRIFT")
                self.assertEqual(
                    entry["diff"]["deprecated_present"],
                    [
                        {
                            "id": alias,
                            "state": state,
                            "tool": "paperclip",
                            "canonical_connector": "user-Paperclip-hub",
                        }
                    ],
                )

    def test_deprecated_alias_fails_even_if_listed_in_manifest_expected(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            manifest_file = self._write_synthetic_manifest(
                home, enabled=["user-Paperclip-xai"], disabled=["user-Paperclip"]
            )
            self._write_claude_config(
                home,
                {"user-Paperclip-xai": {}, "user-Paperclip": {"disabled": True}},
            )
            report = self.drift.audit_mcp_drift(home, manifest_file, require_present=True)
            self.assertFalse(report["ok"])
            self.assertEqual(report["drift_count"], 1)
            entry = report["clients"][0]
            self.assertEqual(entry["status"], "DRIFT")
            self.assertEqual(entry["diff"]["extra_enabled"], [])
            self.assertEqual(entry["diff"]["extra_disabled"], [])
            self.assertEqual(
                entry["diff"]["deprecated_present"],
                [
                    {
                        "id": "user-Paperclip-xai",
                        "state": "enabled",
                        "tool": "paperclip",
                        "canonical_connector": "user-Paperclip-hub",
                    },
                    {
                        "id": "user-Paperclip",
                        "state": "disabled",
                        "tool": "paperclip",
                        "canonical_connector": "user-Paperclip-hub",
                    },
                ],
            )

    def test_json_and_text_cli_output_report_deprecated_connectors(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            manifest_file = self._write_synthetic_manifest(home, enabled=["paperclip"])
            self._write_claude_config(
                home,
                {
                    "paperclip": {},
                    "user-Paperclip-xai": {},
                    "user-Paperclip": {"disabled": True},
                },
            )
            json_proc = subprocess.run(
                [sys.executable, "-B", str(DRIFT_PATH), "--home", str(home), "--manifest", str(manifest_file), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(json_proc.returncode, 1)
            self.assertEqual(json_proc.stderr, "")
            parsed = json.loads(json_proc.stdout)
            self.assertFalse(parsed["ok"])
            self.assertEqual(parsed["drift_count"], 1)
            self.assertEqual(
                parsed["clients"][0]["diff"]["deprecated_present"],
                [
                    {
                        "id": "user-Paperclip-xai",
                        "state": "enabled",
                        "tool": "paperclip",
                        "canonical_connector": "user-Paperclip-hub",
                    },
                    {
                        "id": "user-Paperclip",
                        "state": "disabled",
                        "tool": "paperclip",
                        "canonical_connector": "user-Paperclip-hub",
                    },
                ],
            )

            text_proc = subprocess.run(
                [sys.executable, "-B", str(DRIFT_PATH), "--home", str(home), "--manifest", str(manifest_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(text_proc.returncode, 1)
            self.assertEqual(text_proc.stderr, "")
            self.assertIn("DRIFT", text_proc.stdout)
            self.assertIn("DEPRECATED:", text_proc.stdout)
            self.assertIn("user-Paperclip-xai (enabled, use user-Paperclip-hub)", text_proc.stdout)
            self.assertIn("user-Paperclip (disabled, use user-Paperclip-hub)", text_proc.stdout)
            self.assertIn("DRIFT GATE: FAIL (drift_count=1)", text_proc.stdout)

    def test_deprecated_alias_not_hidden_by_external_servers(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            manifest_file = root_manifest = home / "manifest.json"
            root_manifest.write_text(
                json.dumps(
                    {
                        "tools": {
                            "paperclip": {
                                "canonical_connector": "user-Paperclip-hub",
                                "deprecated_aliases": ["user-Paperclip-xai", "user-Paperclip"],
                            }
                        },
                        "clients": {
                            "claude_code": {
                                "live_mcp_servers": {"enabled": ["paperclip"], "disabled": []},
                                "external_servers": ["user-Paperclip-xai"],
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            self._write_claude_config(home, {"paperclip": {}, "user-Paperclip-xai": {}})
            report = self.drift.audit_mcp_drift(home, manifest_file, require_present=True)
            self.assertFalse(report["ok"])
            self.assertEqual(report["drift_count"], 1)
            self.assertEqual(report["clients"][0]["diff"]["extra_enabled"], [])
            self.assertEqual(len(report["clients"][0]["diff"]["deprecated_present"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
