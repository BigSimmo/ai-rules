#!/usr/bin/env python3
"""The remember skills for each host share one text; only the host-notes block may differ."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VARIANTS = ["skills/remember/SKILL.md", "skills/remember-codex/SKILL.md", "skills/remember-hermes-openclaw/SKILL.md"]
BLOCK = re.compile(r"<!-- host-notes:start -->\n.*?<!-- host-notes:end -->\n", re.S)


class RememberConsistency(unittest.TestCase):
    def test_shared_text_identical(self):
        texts = {v: (ROOT / v).read_text(encoding="utf-8") for v in VARIANTS}
        for v, t in texts.items():
            self.assertEqual(len(BLOCK.findall(t)), 1, f"{v} needs exactly one host-notes block")
        shared = {v: BLOCK.sub("", t) for v, t in texts.items()}
        base = shared[VARIANTS[0]]
        for v in VARIANTS[1:]:
            self.assertEqual(shared[v], base, f"{v} drifted from {VARIANTS[0]} outside its host-notes block")

    def test_host_references_installed_everywhere(self):
        import json
        contract = json.loads((ROOT / "skills-contract.json").read_text(encoding="utf-8"))
        hosts = next(s for s in contract["skills"] if s["name"] == "remember-hosts")
        self.assertTrue(hosts.get("install_if_missing"))
        skill_dirs = {t.rsplit("/SKILL.md", 1)[0] for s in contract["skills"] if s["name"] in ("remember", "remember-codex", "remember-openclaw") for t in s["targets"]}
        host_dirs = {t.rsplit("/references/hosts.md", 1)[0] for t in hosts["targets"]}
        self.assertEqual(skill_dirs - host_dirs, set(), "every remember install needs references/hosts.md")


if __name__ == "__main__":
    unittest.main()
