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
    base = {"user": {"login": "BigSimmo"}, "body": "", "state": "open", "draft": False, "labels": [], "head": {"sha": SHA, "repo": REPO}, "base": {"repo": REPO}}
    base.update(kw)
    return base


def comment(body, assoc="COLLABORATOR", login="reviewer-bot"):
    return {"body": body, "author_association": assoc, "user": {"login": login, "type": "User"}}


GREEN = [{"name": "root-budget", "status": "completed", "conclusion": "success"}]
OKC = [comment(f"REVIEW: APPROVE {SHA}")]


class Tests(unittest.TestCase):
    def test_advisory_check_conclusions(self):
        cases = (
            ("cubic", "completed", "neutral", True),
            ("Cubic \u00b7 AI code reviewer", "completed", "neutral", True),
            ("GitGuardian Security Checks", "completed", "neutral", False),
            ("cubic-lookalike", "completed", "neutral", False),
            ("cubic", "completed", "failure", False),
            ("cubic", "completed", "cancelled", False),
            ("cubic", "completed", "timed_out", False),
            ("cubic", "completed", "action_required", False),
            ("cubic", "in_progress", "neutral", False),
        )
        for name, status, conclusion, expected in cases:
            with self.subTest(name=name, status=status, conclusion=conclusion):
                run = {"name": name, "status": status, "conclusion": conclusion}
                self.assertEqual(aam.checks_green([*GREEN, run], {})[0], expected)

    def test_parse_and_sha(self):
        self.assertEqual(aam.parse_approval(f"looks good\nREVIEW: APPROVE {SHA.upper()}\n"), SHA)
        self.assertIsNone(aam.parse_approval(f"please REVIEW: APPROVE {SHA}"))
        self.assertIsNone(aam.parse_approval("REVIEW: APPROVE abc12"))
        self.assertTrue(aam.sha_matches(SHA[:7], SHA))
        self.assertTrue(aam.sha_matches(SHA, SHA))
        self.assertFalse(aam.sha_matches("0123457", SHA))
        self.assertFalse(aam.sha_matches(None, SHA))

    def test_stale_or_untrusted_approval(self):
        self.assertFalse(aam.approved_for_head([comment("REVIEW: APPROVE " + "f" * 40)], SHA, "BigSimmo"))
        self.assertFalse(aam.approved_for_head([comment(f"REVIEW: APPROVE {SHA}", "NONE")], SHA, "BigSimmo"))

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

    def test_author_cannot_approve_own_pr(self):
        """JOSA-935: the reviewer's GitHub identity must differ from the author's."""
        d = lambda p, c: aam.decide(p, ["docs/a.md"], c, GREEN, {})[0]
        approve = f"REVIEW: APPROVE {SHA}\nREVIEWER: claude"
        agents, reviewer = "bigsimmo-agents[bot]", "bigsimmo-reviewer[bot]"
        bot = lambda login, **kw: {**comment(approve, "NONE", login), "user": {"login": login, "type": "Bot"}, **kw}
        by_agents = pr(user={"login": agents}, body="AUTHOR-AGENT: codex")
        by_josh = pr(body="AUTHOR-AGENT: codex")
        # The author's own login never counts, whatever names it declares.
        self.assertEqual(d(pr(body="AUTHOR-AGENT: codex"), [comment(approve, login="bigsimmo")]), "skip")
        self.assertEqual(d(by_agents, [bot(agents)]), "skip")
        # The reviewer App counts for PRs by the agents App or by josh, but not for its own PR.
        self.assertEqual(d(by_agents, [bot(reviewer)]), "merge")
        self.assertEqual(d(by_josh, [bot(reviewer)]), "merge")
        self.assertEqual(d(pr(user={"login": reviewer}), [bot(reviewer)]), "skip")
        # A different trusted person counts. Other bots never do, even with a trusted association.
        self.assertEqual(d(by_agents, [comment(approve, "OWNER", "BigSimmo")]), "merge")
        for other in (agents, "github-actions[bot]", "cubic-dev-ai[bot]"):
            self.assertEqual(d(pr(), [bot(other, author_association="COLLABORATOR")]), "skip", other)
        # A person cannot pass as the App by name alone.
        self.assertEqual(d(pr(), [comment(approve, "NONE", reviewer)]), "skip")
        # PR reviews: must be on the current head and not dismissed or asking for changes.
        self.assertEqual(d(by_agents, [bot(reviewer, state="COMMENTED", commit_id=SHA)]), "merge")
        self.assertEqual(d(by_agents, [bot(reviewer, state="APPROVED", commit_id="e" * 40)]), "skip")
        for state in ("DISMISSED", "CHANGES_REQUESTED", "PENDING"):
            self.assertEqual(d(by_agents, [bot(reviewer, state=state, commit_id=SHA)]), "skip", state)
        # Any agent can use the reviewer App, so it must name a reviewer agent that is not the author agent.
        says = lambda who: bot(reviewer, body=f"REVIEW: APPROVE {SHA}\n{who}")
        self.assertEqual(d(by_agents, [says("REVIEWER: hermes-local\r\n")]), "merge")
        for who in ("", "REVIEWER:", "REVIEWER: codex", "REVIEWER: Codex ", "REVIEWER: claude\nREVIEWER: codex",
                    "by REVIEWER: claude"):
            self.assertEqual(d(by_agents, [says(who)]), "skip", who)
        for body in ("", None, "AUTHOR-AGENT:", "AUTHOR-AGENT: codex\nAUTHOR-AGENT: gemini"):
            self.assertEqual(d(pr(user={"login": agents}, body=body), [bot(reviewer)]), "skip", body)
        # Author unknown: fail closed.
        self.assertEqual(d(pr(user=None), [bot(reviewer)]), "skip")


if __name__ == "__main__":
    unittest.main()
