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
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = MCP_DIR / "manifest.json"
LEDGER_PATH = MCP_DIR / "fn-ledger.json"
EXCEPTIONS_PATH = MCP_DIR / "EXCEPTIONS-AND-LATER.md"
GENERATOR_PATH = MCP_DIR / "generate-fn-ledger.py"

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

    def test_schema_and_eight_clients(self):
        self.assertEqual(set(self.manifest["clients"].keys()), EXPECTED_CLIENTS)
        self.assertEqual(set(self.ledger["clients"].keys()), EXPECTED_CLIENTS)
        self.assertEqual(self.ledger["client_count"], 8)
        self.assertTrue(self.manifest["invariants"]["zero_secrets_policy"])
        self.assertTrue(self.manifest["invariants"]["antigravity_config_json_no_hand_edit"])
        self.assertEqual(self.manifest["invariants"]["wa_health_mailbox_mode"], "draft-only")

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

    def test_single_supermemory_writer_and_grok_flagged(self):
        self.assertEqual(self.manifest["invariants"]["max_target_supermemory_writers_per_client"], 1)
        for cid, cmeta in self.manifest["clients"].items():
            sm = cmeta["supermemory_writer"]
            self.assertTrue(sm["target_writer"], f"{cid} missing target_writer")
            self.assertIsInstance(sm["target_writer"], str)
            if sm["active_count"] > 1:
                self.assertTrue(sm["dual_writer_violation"], f"{cid} has >1 active writers without violation flag")
                self.assertTrue(sm["remediation"], f"{cid} dual writer missing remediation")
            else:
                self.assertFalse(sm["dual_writer_violation"], f"{cid} flagged violation with <=1 writer")

        grok_sm = self.manifest["clients"]["grok"]["supermemory_writer"]
        self.assertTrue(grok_sm["dual_writer_violation"], "Grok dual Supermemory writer (L7.8) must be flagged")
        self.assertIn("plugin:cursor-supermemory", grok_sm["configured_writers"])
        self.assertIn("L7.8", grok_sm["remediation"])

        alert_clients = {a["client_id"] for a in self.ledger["dual_writer_alerts"]}
        self.assertIn("grok", alert_clients)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
