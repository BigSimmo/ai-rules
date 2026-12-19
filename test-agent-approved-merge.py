#!/usr/bin/env python3
"""Offline dry-run tests for scripts/agent_approved_merge.py (sha, path and decision logic)."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("aam", ROOT / "scripts" / "agent_approved_merge.py")
aam = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aam)

SHA = "0123456789abcdef0123456789abcdef01234567"
REPO = {"full_name": "o/r"}


def pr(**kw):
    base = {"state": "open", "draft": False, "labels": [], "head": {"sha": SHA, "repo": REPO}, "base": {"repo": REPO}}
    base.update(kw)
    return base


def comment(body, assoc="COLLABORATOR"):
    return {"body": body, "author_association": assoc, "user": {"login": "x", "type": "User"}}


GREEN = [{"name": "root-budget", "status": "completed", "conclusion": "success"}]
OKC = [comment(f"REVIEW: APPROVE {SHA}")]


class Tests(unittest.TestCase):
    def test_parse_and_sha(self):
        self.assertEqual(aam.parse_approval(f"looks good\nREVIEW: APPROVE {SHA.upper()}\n"), SHA)
        self.assertIsNone(aam.parse_approval(f"please REVIEW: APPROVE {SHA}"))
        self.assertIsNone(aam.parse_approval("REVIEW: APPROVE abc12"))
        self.assertTrue(aam.sha_matches(SHA[:7], SHA))
        self.assertTrue(aam.sha_matches(SHA, SHA))
        self.assertFalse(aam.sha_matches("0123457", SHA))
        self.assertFalse(aam.sha_matches(None, SHA))

    def test_stale_or_untrusted_approval(self):
        self.assertFalse(aam.approved_for_head([comment("REVIEW: APPROVE " + "f" * 40)], SHA))
        self.assertFalse(aam.approved_for_head([comment(f"REVIEW: APPROVE {SHA}", "NONE")], SHA))

    def test_protected_paths(self):
        p = aam.protected_paths
        self.assertEqual(p(["docs/x.md", "scripts/foo.py"]), [])
        for f in ("global-rules.md", "core.md", ".github/workflows/a.yml", "hardstops.py", "hooks-src/a.mjs",
                  "skills-contract.json", ".github/CODEOWNERS", "scripts/estop.mjs", "x/vital-set.json",
                  "mail-guard.mjs", "permissions-matrix.json"):
            self.assertEqual(p(["docs/x.md", f]), [f], f)

    def test_decisions(self):
        d = lambda **k: aam.decide(k.get("pr", pr()), k.get("files", ["docs/a.md"]), k.get("comments", OKC),
                                   k.get("runs", GREEN), k.get("st", {}))[0]
        self.assertEqual(d(), "merge")
        self.assertEqual(d(pr=pr(draft=True)), "skip")
        self.assertEqual(d(pr=pr(labels=[{"name": "josh-merge"}])), "skip")
        self.assertEqual(d(comments=[]), "skip")
        # Josh, 19 Dec 2026: rule-text and guard PRs merge like any other once reviewed and green.
        self.assertEqual(d(files=["global-rules.md"]), "merge")
        self.assertEqual(d(files=["hardstops.mjs", ".github/workflows/a.yml"]), "merge")
        self.assertEqual(d(files=[]), "skip")
        self.assertEqual(d(runs=[]), "skip")
        self.assertEqual(d(runs=[{"name": "a", "status": "completed", "conclusion": "failure"}]), "skip")
        self.assertEqual(d(runs=[{"name": "a", "status": "in_progress", "conclusion": None}]), "skip")
        self.assertEqual(d(st={"statuses": [1], "state": "pending"}), "skip")
        self.assertEqual(d(pr=pr(head={"sha": SHA, "repo": {"full_name": "fork/r"}})), "skip")
        # Approval for an older head no longer counts after a new push.
        self.assertEqual(d(pr=pr(head={"sha": "e" * 40, "repo": REPO})), "skip")


if __name__ == "__main__":
    unittest.main()
