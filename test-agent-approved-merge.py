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
        # trailing text after the sha is allowed only as one short unconditional parenthesised note
        self.assertEqual(aam.parse_approval(f"REVIEWER: APPROVE {SHA[:8]} (claude-duet, all findings fixed)"), SHA[:8])
        self.assertEqual(aam.parse_approval(f"REVIEW: APPROVE {SHA}\t(claude-duet)"), SHA)
        self.assertEqual(aam.parse_approval(f"REVIEW: APPROVE {SHA}   \t"), SHA)
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA} \u2014 notes"))
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA}\u00a0(claude-duet)"))
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA})"))
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA}0000000000"))
        self.assertTrue(aam.approved_for_head([comment(f"REVIEWER: APPROVE {SHA[:8]} (claude-duet, ok)")], SHA, "BigSimmo"))
        self.assertFalse(aam.approved_for_head([comment("REVIEW: APPROVE " + "f" * 40 + " looks fine")], SHA, "BigSimmo"))
        self.assertTrue(aam.sha_matches(SHA[:7], SHA))
        self.assertTrue(aam.sha_matches(SHA, SHA))
        self.assertFalse(aam.sha_matches("0123457", SHA))
        self.assertFalse(aam.sha_matches(None, SHA))

    def test_conditional_approval_refused(self):
        """Finding 1: an approval with a condition, a retraction or another verdict after the sha never counts."""
        trailing = (
            "once the test is fixed", "-- actually REVIEW: CHANGES", "(once the test is fixed)",
            "(after CI passes)", "(if the docs are updated)", "(pending owner sign-off)", "(but fix the typo)",
            "(provided tests pass)", "(assuming CI is green)", "(subject to Josh's review)", "(conditional)",
            "(UNTIL tomorrow)", "(except the workflow change)", "(when green)", "(do not merge)", "(don't merge)",
            "(REVIEW: CHANGES)", "(reviewer: codex)", "(requested changes)", "(ok) extra", "((nested))",
            "(" + "x" * 121 + ")", "()", "\u2014 looks good", "lgtm",
        )
        for tail in trailing:
            with self.subTest(tail=tail):
                body = f"REVIEW: APPROVE {SHA} {tail}"
                self.assertIsNone(aam.parse_approval(body))
                self.assertFalse(aam.approved_for_head([comment(body)], SHA, "BigSimmo"))
        # Word boundaries: harmless words that merely contain a condition word still pass.
        for note in ("(claude-duet, all findings fixed)", "(beautiful work)", "(verified ifdef handling)", "(x)"):
            with self.subTest(note=note):
                self.assertTrue(aam.approved_for_head([comment(f"REVIEW: APPROVE {SHA} {note}")], SHA, "BigSimmo"))

    def test_bare_verdict_is_not_a_reviewer_name(self):
        """Finding 2: `REVIEWER: APPROVE` with no sha is a verdict word, not a reviewer called `approve`."""
        self.assertIsNone(aam.declared_reviewer("REVIEWER: APPROVE"))
        self.assertIsNone(aam.declared_reviewer("REVIEWER: changes"))
        self.assertEqual(aam.declared_reviewer("REVIEWER: APPROVE\nREVIEWER: claude"), "claude")
        own = lambda body: [comment(body, login="BigSimmo")]
        p = pr(body="AUTHOR-AGENT: codex")
        d = lambda c: aam.decide(p, ["docs/a.md"], c, GREEN, {})[0]
        self.assertEqual(d(own(f"REVIEW: APPROVE {SHA}\nREVIEWER: APPROVE")), "skip")
        self.assertEqual(d(own(f"REVIEW: APPROVE {SHA}\nREVIEWER: CHANGES")), "skip")
        self.assertEqual(d(own(f"REVIEW: APPROVE {SHA}\nREVIEWER: APPROVE\nREVIEWER: claude")), "merge")

    def test_changes_blocks_earlier_approval(self):
        """Finding 3: a CHANGES verdict for the head blocks unless that same reviewer later approves it."""
        d = lambda c, p=None: aam.decide(p or pr(), ["docs/a.md"], c, GREEN, {})
        approve, changes = comment(f"REVIEW: APPROVE {SHA}"), comment(f"REVIEW: CHANGES {SHA}")
        self.assertEqual(d([approve, changes])[0], "skip")
        self.assertIn("CHANGES", d([approve, changes])[1])
        # Same reviewer approves again afterwards: latest verdict wins.
        self.assertEqual(d([changes, approve])[0], "merge")
        # Short-prefix CHANGES and REVIEWER: CHANGES block too.
        self.assertEqual(d([approve, comment(f"REVIEW: CHANGES {SHA[:7]}")])[0], "skip")
        self.assertEqual(d([approve, comment(f"REVIEWER: CHANGES {SHA[:10]} see notes")])[0], "skip")
        # A different reviewer's CHANGES blocks, and another reviewer's approval does not clear it.
        other = lambda body: comment(body, login="second-reviewer")
        self.assertEqual(d([approve, other(f"REVIEW: CHANGES {SHA}")])[0], "skip")
        self.assertEqual(d([other(f"REVIEW: CHANGES {SHA}"), approve])[0], "skip")
        self.assertEqual(d([other(f"REVIEW: CHANGES {SHA}"), approve, other(f"REVIEW: APPROVE {SHA}")])[0], "merge")
        # On the shared login, the reviewer is login plus REVIEWER name: only the same name clears its own CHANGES.
        p = pr(body="AUTHOR-AGENT: codex")
        own = lambda body: comment(body, login="BigSimmo")
        ch = own(f"REVIEW: CHANGES {SHA}\nREVIEWER: claude")
        self.assertEqual(d([ch, own(f"REVIEW: APPROVE {SHA}\nREVIEWER: claude")], p)[0], "merge")
        self.assertEqual(d([ch, own(f"REVIEW: APPROVE {SHA}\nREVIEWER: gemini")], p)[0], "skip")
        self.assertEqual(d([ch, own(f"REVIEW: APPROVE {SHA}")], p)[0], "skip")
        # CHANGES and APPROVE for the head in one comment: CHANGES wins.
        self.assertEqual(d([comment(f"REVIEW: APPROVE {SHA}\nREVIEW: CHANGES {SHA}")])[0], "skip")
        # A conditional approval is a hold: it replaces the same reviewer's earlier clean approval.
        self.assertEqual(d([approve, comment(f"REVIEW: APPROVE {SHA} once CI is green")])[0], "skip")
        # CHANGES for an older head does not block the current head; untrusted CHANGES is ignored like untrusted approvals.
        self.assertEqual(d([comment("REVIEW: CHANGES " + "e" * 40), approve])[0], "merge")
        self.assertEqual(d([approve, comment(f"REVIEW: CHANGES {SHA}", "NONE")])[0], "merge")

    def test_indented_quoted_and_fenced_lines_ignored(self):
        """Finding 4: only column-0 lines outside fenced code blocks are verdicts."""
        for body in (f"    REVIEW: APPROVE {SHA}", f" REVIEW: APPROVE {SHA}", f"\tREVIEW: APPROVE {SHA}",
                     f"> REVIEW: APPROVE {SHA}", f"```\nREVIEW: APPROVE {SHA}\n```",
                     f"~~~text\nREVIEW: APPROVE {SHA}\n~~~", f"````\n```\nREVIEW: APPROVE {SHA}\n````",
                     f"```\nREVIEW: APPROVE {SHA}", f"```\n    ```\nREVIEW: APPROVE {SHA}\n```",
                     f"~~~\n```\nREVIEW: APPROVE {SHA}\n~~~"):
            with self.subTest(body=body):
                self.assertIsNone(aam.parse_approval(body))
                self.assertFalse(aam.approved_for_head([comment(body)], SHA, "BigSimmo"))
        # After a closed fence, a real approval line counts; trailing spaces are fine.
        self.assertEqual(aam.parse_approval(f"```\nexample\n```\nREVIEW: APPROVE {SHA}  \r"), SHA)
        # A fenced CHANGES example does not block, and a fenced REVIEWER line does not declare a name.
        self.assertTrue(aam.approved_for_head([comment(f"REVIEW: APPROVE {SHA}\n```\nREVIEW: CHANGES {SHA}\n```")],
                                              SHA, "BigSimmo"))
        self.assertIsNone(aam.declared_reviewer("```\nREVIEWER: claude\n```"))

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
        """F35 gate: made-up PR, author approves own head under every disguise; only an independent party merges."""
        d = lambda p, c: aam.decide(p, ["docs/a.md"], c, GREEN, {})[0]
        own = lambda body: [comment(body, login="BigSimmo")]
        approve = f"REVIEW: APPROVE {SHA}"
        # Same login, no declarations: self-approval.
        self.assertEqual(d(pr(), own(approve)), "skip")
        # Same login, reviewer declared but PR declares no author agent.
        self.assertEqual(d(pr(), own(approve + "\nREVIEWER: codex")), "skip")
        # Same login, same agent name on both sides (case-insensitive).
        self.assertEqual(d(pr(body="AUTHOR-AGENT: Codex"), own(approve + "\nREVIEWER: codex")), "skip")
        # Same login, author declared but reviewer not.
        self.assertEqual(d(pr(body="AUTHOR-AGENT: codex"), own(approve)), "skip")
        # Same login, two different agents: independent.
        self.assertEqual(d(pr(body="AUTHOR-AGENT: codex"), own(approve + "\nREVIEWER: claude")), "merge")
        # Different login (second reviewer identity): independent without declarations.
        self.assertEqual(d(pr(), [comment(approve, login="second-reviewer")]), "merge")
        # Name on the next line is not a declaration.
        self.assertEqual(d(pr(body="AUTHOR-AGENT:\ncodex"), own(approve + "\nREVIEWER: claude")), "skip")
        # Author unknown: fail closed.
        self.assertEqual(d(pr(user=None), [comment(approve)]), "skip")
        # github-actions[bot] comments never count.
        bot = {"body": approve, "author_association": "COLLABORATOR", "user": {"login": "github-actions[bot]", "type": "Bot"}}
        self.assertEqual(d(pr(), [bot]), "skip")


if __name__ == "__main__":
    unittest.main()
