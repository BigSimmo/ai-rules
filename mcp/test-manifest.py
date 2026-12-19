#!/usr/bin/env python3
"""Validation suite for L1.1 MCP manifest, fn-ledger, and L1.14 exceptions register.

Checks:
  1. Schema & referential integrity across all 8 clients and tool catalog.
  2. Zero secrets/tokens/keys across all files in mcp/.
  3. Q258 immutable keep-list intact (never pruned or turned off on PC CLI clients).
  4. Single Supermemory writer invariant (1 target writer per client; Grok dual writer flagged for L7.8).
  5. Deterministic fn-ledger.json freshness (generate-fn-ledger.py --check).
  6. L1.14 EXCEPTIONS-AND-LATER.md covers all required exception IDs.
"""
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = MCP_DIR / "manifest.json"
LEDGER_PATH = MCP_DIR / "fn-ledger.json"
EXCEPTIONS_PATH = MCP_DIR / "EXCEPTIONS-AND-LATER.md"
GENERATOR_PATH = MCP_DIR / "generate-fn-ledger.py"
DRIFT_PATH = MCP_DIR / "check-mcp-drift.py"

EXPECTED_CLIENTS = {
    "claude_code",
    "codex",
    "antigravity",
    "grok",
    "hermes_local",
    "hermes_cloud",
    "openclaw",
    "dot",
}

PC_CLIENTS = {"claude_code", "codex", "antigravity", "grok", "hermes_local"}

Q258_KEEP_LIST = [
    "clinical-rag",
    "outlook-local",
    "paperclip",
    "chrome-devtools-mcp",
    "colab-mcp",
]

REQUIRED_L1_14_IDS = [
    "T13",
    "T19",
    "Q79",
    "T33",
    "T34",
    "T36",
    "T53",
    "T11",
    "T28",
    "T29",
    "S26",
]

# Secret patterns constructed dynamically to avoid self-matching.
SECRET_PATTERNS = [
    ("OpenAI/Anthropic key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("GitHub PAT", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("Bearer literal", re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}")),
    ("JWT token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Notion secret", re.compile(r"\b(?:secret|ntn)_[A-Za-z0-9]{24,}\b")),
]


class TestMcpManifest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cls.ledger = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))

    def test_schema_and_expected_clients(self):
        self.assertEqual(set(self.manifest["clients"].keys()), EXPECTED_CLIENTS)
        self.assertEqual(set(self.ledger["clients"].keys()), EXPECTED_CLIENTS)
        self.assertEqual(self.ledger["client_count"], len(EXPECTED_CLIENTS))
        self.assertEqual(set(self.manifest["retired_clients"]), {"gemini_cli", "copilot_cli"})
        self.assertTrue(self.manifest["invariants"]["zero_secrets_policy"])
        self.assertTrue(self.manifest["invariants"]["antigravity_config_json_no_hand_edit"])
        self.assertEqual(self.manifest["invariants"]["wa_health_mailbox_mode"], "draft-only")

    def test_write_methods_are_honest_not_manifest_generator(self):
        for cid, cmeta in self.manifest["clients"].items():
            self.assertNotEqual(
                cmeta.get("write_method"),
                "manifest-generator",
                f"{cid} still claims non-existent manifest-generator write_method",
            )

    def test_all_client_tier_tools_exist_and_are_disjoint(self):
        catalog = set(self.manifest["tools"].keys())
        for cid, cmeta in self.manifest["clients"].items():
            tiers = cmeta["tiers"]
            core = set(tiers["core"])
            on_demand = set(tiers["on_demand"])
            off = set(tiers["off"])
            all_ref = core | on_demand | off
            unknown = all_ref - catalog
            self.assertEqual(unknown, set(), f"{cid} references unknown tools: {unknown}")
            self.assertEqual(core & on_demand, set(), f"{cid} overlaps core & on_demand")
            self.assertEqual(core & off, set(), f"{cid} overlaps core & off")
            self.assertEqual(on_demand & off, set(), f"{cid} overlaps on_demand & off")

    def test_q258_keep_list_intact(self):
        self.assertEqual(self.manifest["invariants"]["keep_list_q258"], Q258_KEEP_LIST)
        for tid in Q258_KEEP_LIST:
            self.assertIn(tid, self.manifest["tools"], f"Q258 tool missing from catalog: {tid}")
            self.assertTrue(self.manifest["tools"][tid]["keep_list_q258"], f"Q258 flag false for {tid}")

        for cid in PC_CLIENTS:
            cmeta = self.manifest["clients"][cid]
            active_or_ondemand = set(cmeta["tiers"]["core"]) | set(cmeta["tiers"]["on_demand"])
            off = set(cmeta["tiers"]["off"])
            for tid in Q258_KEEP_LIST:
                self.assertIn(tid, active_or_ondemand, f"PC client {cid} missing Q258 tool {tid} in core/on_demand")
                self.assertNotIn(tid, off, f"PC client {cid} puts Q258 tool {tid} in off tier")
            for prune in cmeta.get("duplicates_and_prune", []):
                for tid in Q258_KEEP_LIST:
                    self.assertNotIn(
                        f"mcp:{tid}",
                        prune["item"],
                        f"PC client {cid} attempts to prune Q258 tool {tid}",
                    )

    def test_single_supermemory_writer_compliant(self):
        self.assertEqual(self.manifest["invariants"]["max_target_supermemory_writers_per_client"], 1)
        for cid, cmeta in self.manifest["clients"].items():
            sm = cmeta["supermemory_writer"]
            self.assertTrue(sm["target_writer"], f"{cid} missing target_writer")
            self.assertIsInstance(sm["target_writer"], str)
            self.assertLessEqual(sm["active_count"], 1, f"{cid} still has >1 active Supermemory writer")
            self.assertFalse(sm["dual_writer_violation"], f"{cid} still flagged dual_writer_violation")

        self.assertEqual(self.ledger.get("dual_writer_alerts", []), [])

    def test_zero_secrets_across_mcp_files(self):
        for path in sorted(MCP_DIR.iterdir()):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for label, pat in SECRET_PATTERNS:
                match = pat.search(text)
                self.assertIsNone(match, f"Potential secret ({label}) detected in {path.name}")

    def test_fn_ledger_freshness(self):
        proc = subprocess.run(
            [sys.executable, str(GENERATOR_PATH), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"fn-ledger check failed: {proc.stdout}\n{proc.stderr}")

    def test_exceptions_register_complete(self):
        self.assertTrue(EXCEPTIONS_PATH.is_file(), "mcp/EXCEPTIONS-AND-LATER.md missing")
        text = EXCEPTIONS_PATH.read_text(encoding="utf-8")
        for item_id in REQUIRED_L1_14_IDS:
            self.assertIn(item_id, text, f"L1.14 register missing {item_id}")
        self.assertIn("fill-only", text.lower())


class TestCheckMcpDrift(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("check_mcp_drift", DRIFT_PATH)
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)
        cls.drift = mod

    def _manifest(self, home: Path) -> Path:
        path = home / "synthetic-baseline.json"
        clients = {
            cid: {"live_mcp_servers": {"enabled": ["example"], "disabled": ["inactive"]}}
            for cid in self.drift.CLIENT_LOADERS
        }
        tools = {"example": {"cloud_endpoint": "https://secret.example.invalid"}}
        path.write_text(json.dumps({"clients": clients, "tools": tools}), encoding="utf-8")
        return path

    def _write_synthetic_home(self, home: Path, manifest: dict, url_val: str = "") -> None:
        secret_tok = "sk-" + "synthetic-test-" + "0" * 16
        bearer_prefix = "Bear" + "er "

        def json_servers(cmeta: dict) -> dict:
            out = {}
            for s in cmeta["live_mcp_servers"]["enabled"]:
                out[s] = {"url": url_val, "headers": {"Authorization": f"{bearer_prefix}{secret_tok}"}}
            for s in cmeta["live_mcp_servers"]["disabled"]:
                out[s] = {"disabled": True, "url": url_val}
            return out

        def write_json(rel: str, payload: dict) -> None:
            p = home / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(payload), encoding="utf-8")

        def write_toml(rel: str, cmeta: dict) -> None:
            p = home / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            lines = []
            for s in cmeta["live_mcp_servers"]["enabled"]:
                lines.append(f'[mcp_servers."{s}"]\nurl = "{url_val}"\nbearer = "{secret_tok}"\n')
            for s in cmeta["live_mcp_servers"]["disabled"]:
                lines.append(f'[mcp_servers."{s}"]\nenabled = false\nurl = "{url_val}"\n')
            p.write_text("\n".join(lines), encoding="utf-8")

        write_json(".claude.json", {"mcpServers": json_servers(manifest["clients"]["claude_code"])})
        write_toml(".codex/config.toml", manifest["clients"]["codex"])
        write_json(".gemini/config/mcp_config.json", {"mcpServers": json_servers(manifest["clients"]["antigravity"])})
        write_toml(".grok/config.toml", manifest["clients"]["grok"])
        write_json(".gemini/settings.json", {"mcpServers": json_servers(manifest.get("retired_clients", manifest["clients"])["gemini_cli"])})
        write_json(".copilot/mcp-config.json", {"mcpServers": json_servers(manifest.get("retired_clients", manifest["clients"])["copilot_cli"])})

        hermes_p = home / "AppData/Local/hermes/config.yaml"
        hermes_p.parent.mkdir(parents=True, exist_ok=True)
        h_lines = ["mcp_servers:"]
        for s in manifest["clients"]["hermes_local"]["live_mcp_servers"]["enabled"]:
            h_lines.append(f'  {s}:\n    url: "{url_val}"\n    api_key: "{secret_tok}"')
        for s in manifest["clients"]["hermes_local"]["live_mcp_servers"]["disabled"]:
            h_lines.append(f'  {s}:\n    enabled: false\n    url: "{url_val}"')
        hermes_p.write_text("\n".join(h_lines) + "\n", encoding="utf-8")

    def test_checked_in_registration_names_match_without_endpoint_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            self._write_synthetic_home(home, json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
            report = self.drift.audit_mcp_drift(home, MANIFEST_PATH, require_present=True)
            self.assertTrue(report["ok"])
            for entry in report["clients"]:
                if entry["client"] in self.drift.CLIENT_LOADERS:
                    self.assertEqual(entry["metadata_checked"], {"endpoint_host": 0, "tool_count": 0})

    def test_exact_match_and_zero_secret_leakage(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            baseline = self._manifest(home)
            self._write_synthetic_home(home, json.loads(baseline.read_text(encoding="utf-8")),
                                       "https://secret.example.invalid/mcp?token=abc")
            report = self.drift.audit_mcp_drift(home, baseline, require_present=True)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["drift_count"], 0)
            serialized = json.dumps(report)
            self.assertNotIn("synthetic-test-", serialized)
            self.assertNotIn("secret.example.invalid", serialized)
            self.assertNotIn("Bearer", serialized)

    def test_metadata_drift_is_redacted_and_counted_once_per_client(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            baseline = self._manifest(home)
            manifest = json.loads(baseline.read_text(encoding="utf-8"))
            manifest["clients"]["codex"]["live_mcp_servers"]["metadata"] = {
                "example": {"endpoint": "https://expected.invalid", "tool_count": 1}
            }
            baseline.write_text(json.dumps(manifest), encoding="utf-8")
            config = home / ".codex/config.toml"
            config.parent.mkdir()
            # Even a catalog host cannot override a client-specific declaration.
            config.write_text('[mcp_servers.example]\nurl = "https://user:marker@secret.example.invalid/private"\n'
                              'tool_count = 0\n[mcp_servers.inactive]\nenabled = false\n', encoding="utf-8")
            for flags, code in (([], 1), (["--json"], 1), (["--report-only"], 0)):
                proc = subprocess.run(
                    [sys.executable, "-B", str(DRIFT_PATH), "--home", td, "--manifest", str(baseline), *flags],
                    capture_output=True, text=True,
                )
                self.assertEqual(proc.returncode, code)
                self.assertEqual(proc.stderr, "")
                for marker in (td, "synthetic-baseline", "config.toml", "marker", ".invalid", "private"):
                    self.assertNotIn(marker, proc.stdout)
                for field in ("endpoint_host", "tool_count"):
                    self.assertIn(field, proc.stdout)
                if "--json" in flags:
                    report = json.loads(proc.stdout)
                    self.assertEqual(report["drift_count"], 1)
                    entry = next(c for c in report["clients"] if c["client"] == "codex")
                    for field in ("endpoint_host", "tool_count"):
                        self.assertEqual(entry["diff"][field], ["example"])
                        self.assertEqual(entry["metadata_checked"][field], 1)

    def test_only_explicit_comparable_metadata_counts(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            baseline = self._manifest(home)
            manifest = json.loads(baseline.read_text(encoding="utf-8"))
            manifest["tools"]["example"].update(tool_count=0)
            manifest["tools"]["inactive"] = {"local_endpoint": "https://other.invalid", "tool_count": 1}
            baseline.write_text(json.dumps(manifest), encoding="utf-8")
            config = home / ".claude.json"
            for url, count, coverage in (
                ("https://SECRET.example.invalid.:8443/different", 0, 1),
                ("https://[broken", False, 0),
                ("https://example.invalid:bad", -1, 0),
                ("https://${HOST}", None, 0),
            ):
                servers = {
                    "example": {"httpUrl": url, "tool_count": count},
                    "inactive": {"disabled": True, "command": "ignored", "tools": ["*"], "enabled_tools": []},
                }
                config.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
                report = self.drift.audit_mcp_drift(home, baseline)
                self.assertTrue(report["ok"])
                entry = next(c for c in report["clients"] if c["client"] == "claude_code")
                self.assertEqual(entry["metadata_checked"], {"endpoint_host": coverage, "tool_count": coverage})
                self.assertEqual(entry["metadata_total"], 2)

    def test_catalog_host_drift_and_ambiguous_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            baseline = self._manifest(home)
            config = home / ".claude.json"
            config.write_text(json.dumps({"mcpServers": {
                "example": {"serverUrl": "https://different.invalid"}, "inactive": False,
            }}), encoding="utf-8")
            report = self.drift.audit_mcp_drift(home, baseline)
            self.assertEqual(report["drift_count"], 1)
            manifest = json.loads(baseline.read_text(encoding="utf-8"))
            manifest["tools"]["example"].update(local_endpoint="https://local.invalid", host_binding="hybrid")
            baseline.write_text(json.dumps(manifest), encoding="utf-8")
            report = self.drift.audit_mcp_drift(home, baseline)
            self.assertTrue(report["ok"])
            entry = next(c for c in report["clients"] if c["client"] == "claude_code")
            self.assertEqual(entry["metadata_checked"]["endpoint_host"], 0)

    def test_missing_manifest_does_not_echo_paths(self):
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(
                [sys.executable, "-B", str(DRIFT_PATH), "--home", td,
                 "--manifest", str(Path(td) / "private-name.json"), "--json"],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "")
            self.assertNotIn(td, proc.stdout)
            self.assertNotIn("private-name", proc.stdout)
            self.assertFalse(json.loads(proc.stdout)["ok"])

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "requires PyYAML")
    def test_malformed_hermes_yaml_reports_type_without_source(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            baseline = self._manifest(home)
            config = home / "AppData/Local/hermes/config.yaml"
            config.parent.mkdir(parents=True)
            marker = "synthetic-yaml-marker"
            config.write_text(f"mcp_servers:\n  example:\n    label: @{marker}\n", encoding="utf-8")

            for mode in ([], ["--json"]):
                with self.subTest(mode=mode):
                    proc = subprocess.run(
                        [sys.executable, "-B", str(DRIFT_PATH), "--home", str(home),
                         "--manifest", str(baseline), *mode],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(proc.returncode, 1)
                    self.assertFalse(marker in proc.stdout or marker in proc.stderr,
                                     "YAML source escaped into diagnostics")
                    self.assertEqual(proc.stderr, "")
                    error = "unreadable config (ScannerError)"
                    if mode:
                        report = json.loads(proc.stdout)
                        self.assertEqual(report["drift_count"], 1)
                        entry = next(c for c in report["clients"] if c["client"] == "hermes_local")
                        self.assertEqual((entry["status"], entry["error"]), ("ERROR", error))
                    else:
                        self.assertIn(f"ERROR ({error})", proc.stdout)

    def test_detects_extra_missing_and_disabled_flip_without_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            baseline = self._manifest(home)
            self._write_synthetic_home(home, json.loads(baseline.read_text(encoding="utf-8")),
                                       "https://secret.example.invalid/mcp?token=abc")
            # Mutate ~/.claude.json: add rogue server, disable example
            cj = home / ".claude.json"
            data = json.loads(cj.read_text(encoding="utf-8"))
            rogue_tok = "sk-" + "rogue-test-" + "9" * 16
            data["mcpServers"]["rogue-mcp"] = {"url": "https://rogue.example.invalid", "token": rogue_tok}
            data["mcpServers"]["example"]["disabled"] = True
            data["mcpServers"]["https://rogue.example.invalid/path"] = {}
            cj.write_text(json.dumps(data), encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, "-B", str(DRIFT_PATH), "--home", str(home), "--manifest", str(baseline), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            out = json.loads(proc.stdout)
            self.assertFalse(out["ok"])
            claude_entry = next(c for c in out["clients"] if c["client"] == "claude_code")
            self.assertEqual(claude_entry["status"], "DRIFT")
            self.assertIn("rogue-mcp", claude_entry["diff"]["extra_enabled"])
            self.assertIn("[redacted]", claude_entry["diff"]["extra_enabled"])
            self.assertIn("example", claude_entry["diff"]["missing_enabled"])
            self.assertIn("example", claude_entry["diff"]["extra_disabled"])
            self.assertNotIn("rogue-test-", proc.stdout + proc.stderr)
            self.assertNotIn("rogue.example.invalid", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
