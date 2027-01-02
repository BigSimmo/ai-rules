#!/usr/bin/env python3
"""Offline dry-run tests for scripts/agent_approved_merge.py (sha, path and decision logic)."""
import datetime
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("aam", ROOT / "scripts" / "agent_approved_merge.py")
aam = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aam)

SHA = "0123456789abcdef0123456789abcdef01234567"
REPO = {"full_name": "o/r"}


def pr(**kw):
    base = {"user": {"login": "BigSimmo"}, "body": "", "state": "open", "number": 9, "draft": False, "labels": [], "head": {"sha": SHA, "repo": REPO}, "base": {"repo": REPO}}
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
        # trailing text after the sha is allowed only as an allow-listed note; a name in it must be the declared REVIEWER
        self.assertEqual(aam.parse_approval(
            f"REVIEWER: APPROVE {SHA[:8]} (claude-duet, all findings fixed)\nREVIEWER: claude-duet"), SHA[:8])
        self.assertEqual(aam.parse_approval(f"REVIEW: APPROVE {SHA}\t(claude-duet)\nREVIEWER: claude-duet"), SHA)
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA} (claude-duet)\nREVIEWER: codex"))
        self.assertEqual(aam.parse_approval(f"REVIEW: APPROVE {SHA}   \t"), SHA)
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA} \u2014 notes"))
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA}\u00a0(claude-duet)"))
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA})"))
        self.assertIsNone(aam.parse_approval(f"REVIEW: APPROVE {SHA}0000000000"))
        self.assertTrue(aam.approved_for_head([comment(f"REVIEWER: APPROVE {SHA[:8]} (verified)")], SHA, "BigSimmo"))
        self.assertFalse(aam.approved_for_head([comment(f"REVIEWER: APPROVE {SHA[:8]} (claude-duet, ok)")], SHA, "BigSimmo"))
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
        # Round-2 review: deny-list misses. Every one is now a hold that blocks, even beside another clean approval.
        clean = comment(f"REVIEW: APPROVE {SHA}", login="second-reviewer")
        for note in ("(lgtm, please fix the test first)", "(approve iff CI passes)", "(lgtm, contingent on the test fix)",
                     "(lgtm; requires #123 merged first)", "(approve, gated on JOSA-1200)", "(lgtm modulo the failing test)",
                     "(lgtm, fix the test then merge)", "(lgtm, merge after #12)", "(LGTM w/ test fix)", "(retracted)",
                     "(withdrawn, wrong PR)", "(ignore, superseded)", "(lgtm, do NOT merge yet)", "(lgtm, dependent on #9)",
                     "(ok, on condition tests are fixed)", "(lgtm, un\u200bless CI fails)", "(lgtm, \u043ence fixed)",
                     "(approve, as long as the test is fixed)", "(approve, so long as CI passes)",
                     "(approve; tests still failing)", "(approve, test to be fixed in follow-up)", "(approve - blocked on CI)",
                     "(approve, nit: must-fix test)", "(beautiful work)", "(verified ifdef handling)", "(x)",
                     "(verified)\u200b", "(\uff56erified)", "(all\u00a0findings fixed)",
                     "(verified, retracted)", "(round 0)", "(round 100)", "(verified,)"):
            with self.subTest(note=note):
                body = f"REVIEW: APPROVE {SHA} {note}"
                self.assertIsNone(aam.parse_approval(body))
                self.assertEqual(aam.review_state([clean, comment(body)], SHA, "BigSimmo"), "changes")
        # Allow-listed notes still approve.
        for note in ("(all findings fixed)", "(re-review, round 2)", "(after-the-fact)", "(verified)",
                     "(Independent Reviewer, all findings fixed)", "(claude-duet, all findings fixed, round 3)"):
            with self.subTest(note=note):
                body = f"REVIEW: APPROVE {SHA} {note}\nREVIEWER: claude-duet"
                self.assertEqual(aam.parse_approval(body), SHA)
                self.assertTrue(aam.approved_for_head([comment(body)], SHA, "BigSimmo"))
        # A condition written on the next line is prose, not part of the verdict line (documented convention).
        self.assertTrue(aam.approved_for_head(
            [comment(f"REVIEW: APPROVE {SHA}\nOnce the test is fixed this is good.")], SHA, "BigSimmo"))

    def test_bare_verdict_is_not_a_reviewer_name(self):
        """Finding 2: `REVIEWER: APPROVE` with no sha is a verdict word, not a reviewer called `approve`."""
        self.assertIsNone(aam.declared_reviewer("REVIEWER: APPROVE"))
        self.assertIsNone(aam.declared_reviewer("REVIEWER: changes"))
        self.assertEqual(aam.declared_reviewer("REVIEWER: APPROVE\nREVIEWER: claude"), "claude")
        own = lambda body: [comment(body, login="BigSimmo")]
        p = pr(body="AUTHOR-AGENT: codex")
        d = lambda c: aam.decide(p, ["core.md"], c, GREEN, {})[0]
        self.assertEqual(d(own(f"REVIEW: APPROVE {SHA}\nREVIEWER: APPROVE")), "skip")
        self.assertEqual(d(own(f"REVIEW: APPROVE {SHA}\nREVIEWER: CHANGES")), "skip")
        self.assertEqual(d(own(f"REVIEW: APPROVE {SHA}\nREVIEWER: APPROVE\nREVIEWER: claude")), "merge")
        # Round 2: no word that reads as a verdict or a retraction is a name, whatever its case or punctuation.
        for name in ("APPROVED", "LGTM", "approve.", "Approval", "CHANGES_REQUESTED", "changes-requested", "ok", "Yes",
                     "request_changes", "l.g.t.m", "retracted", "1agent", "_approve_"):
            with self.subTest(name=name):
                self.assertIsNone(aam.declared_reviewer(f"REVIEWER: {name}"))
                self.assertEqual(d(own(f"REVIEW: APPROVE {SHA}\nREVIEWER: {name}")), "skip")
        self.assertEqual(aam.declared_reviewer("REVIEWER: claude-duet-gate-reviewer"), "claude-duet-gate-reviewer")
        # Trailing text after the reviewer name is ignored; the line still declares the name and does not block.
        self.assertEqual(aam.declared_reviewer("REVIEWER: claude-duet (independent; did not author this PR)"),
                         "claude-duet")
        self.assertEqual(d([comment(f"REVIEW: APPROVE {SHA}\nREVIEWER: claude-duet (independent)",
                                    login="second-reviewer")]), "merge")

    def test_changes_blocks_earlier_approval(self):
        """Finding 3: a CHANGES verdict for the head blocks unless that same reviewer later approves it."""
        d = lambda c, p=None: aam.decide(p or pr(), ["core.md"], c, GREEN, {})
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
        # Round 2, finding 1: an ignored self-approval never overwrites a CHANGES with the same key.
        p2 = pr(body="AUTHOR-AGENT: author-agent")
        unnamed_ch = own(f"REVIEW: CHANGES {SHA}\nthe test is broken")
        self.assertEqual(d([unnamed_ch, own(f"REVIEW: APPROVE {SHA}"), own(f"REVIEW: APPROVE {SHA}\nREVIEWER: z")], p2)[0],
                         "skip")
        named_ch = own(f"REVIEW: CHANGES {SHA}\nREVIEWER: a")
        self.assertEqual(d([named_ch, own(f"REVIEW: APPROVE {SHA}\nREVIEWER: author-agent"),
                            own(f"REVIEW: APPROVE {SHA}\nREVIEWER: z")], p2)[0], "skip")
        # ...and CHANGES counts whoever posts it, the PR author's own login and name included.
        self.assertEqual(d([own(f"REVIEW: APPROVE {SHA}\nREVIEWER: z"),
                            own(f"REVIEW: CHANGES {SHA}\nREVIEWER: author-agent")], p2)[0], "skip")
        self.assertEqual(d([named_ch, own(f"REVIEW: APPROVE {SHA}\nREVIEWER: a")], p2)[0], "merge")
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
        # Quoting or indenting someone's approval neither approves nor blocks.
        self.assertEqual(aam.review_state([comment(f"> REVIEW: APPROVE {SHA}\n> REVIEWER: x")], SHA, "BigSimmo"), "none")
        self.assertEqual(aam.review_state([comment(f"REVIEW: APPROVE {SHA}", login="r2"),
                                           comment(f"> REVIEW: APPROVE {SHA}\n  REVIEW: APPROVE {SHA}")],
                                          SHA, "BigSimmo"), "approved")

    def test_changes_near_misses_block(self):
        """Round 2, finding 3: anything that reads as CHANGES for the head blocks (fail closed)."""
        approve = comment(f"REVIEW: APPROVE {SHA}", login="second-reviewer")
        for body in ("REVIEW: CHANGES", f"review: changes {SHA}", f"REVIEW: Changes {SHA}",
                     f"REVIEW: REQUEST CHANGES {SHA}", f"REVIEW:  CHANGES {SHA}", f"**REVIEW: CHANGES {SHA}**",
                     f" REVIEW: CHANGES {SHA}", f"REVIEW: CHANGES {SHA[:6]}", f"REVIEW: CHANGES\u00a0{SHA}",
                     f"> REVIEW: CHANGES {SHA}", f"- REVIEW: CHANGES {SHA}", f"__REVIEW: CHANGES__ {SHA}",
                     f"REVIEW:\u200b CHANGES {SHA}", f"\uff32\uff25\uff36\uff29\uff25\uff37: CHANGES {SHA}",
                     f"R\u0415VIEW: CHANGES {SHA}", f"REVIEWER: CHANGES {SHA}", f"REVIEW: CHANGES REQUESTED {SHA}",
                     "Request changes: the test is broken", "Changes requested", f"Verdict: REVIEW: CHANGES {SHA}",
                     "REVIEW: hold until CI is green", f"REVIEW: APPROVE {SHA} once CI is green", "REVIEW: APPROVE",
                     f"REVIEW: APPROVE {SHA}\u200b", f"REVIEWER: APPROVE {SHA} (lgtm)", f"REVIEW: APPROVED {SHA}",
                     f"R\u0415VIEW: APPROVE {SHA}", f"REVIEW: APPROVE {SHA} {SHA}",
                     # fences GitHub does not treat as fences
                     f"    ```\nREVIEW: CHANGES {SHA}", f"\t```\nREVIEW: CHANGES {SHA}",
                     f"```inline``` remark\nREVIEW: CHANGES {SHA}",
                     # unclosed or indented fences and HTML comments never hide a hold
                     f"```\nREVIEW: CHANGES {SHA}", f"  ```\nREVIEW: CHANGES {SHA}\n  ```",
                     f"<!--\nREVIEW: CHANGES {SHA}\n-->"):
            with self.subTest(body=body):
                self.assertTrue(aam.holds_for_head(body, SHA))
                self.assertEqual(aam.review_state([approve, comment(body + "\nREVIEWER: y")], SHA, "BigSimmo"), "changes")
        # Not holds for this head: a CHANGES naming another head, a closed column-0 fence, plain prose.
        for body in ("REVIEW: CHANGES " + "e" * 40, "REVIEW: CHANGES 9876543", f"```\nREVIEW: CHANGES {SHA}\n```",
                     "Looks good to me.", "Review notes are below.", "REVIEWER: claude-duet (independent)",
                     "REVIEWER: APPROVE", "the changes requested earlier are fixed"):
            with self.subTest(body=body):
                self.assertFalse(aam.holds_for_head(body, SHA))
                self.assertEqual(aam.review_state([approve, comment(body)], SHA, "BigSimmo"), "approved")

    def test_fences_and_html_comments_follow_commonmark(self):
        """Round 2, findings 3 and 5: real fences hide approvals; non-fences and HTML comments are handled closed."""
        for body in (f"<!--\nREVIEW: APPROVE {SHA}\nREVIEWER: x\n-->", f"<!--\nREVIEW: APPROVE {SHA}",
                     f"text <!-- start\nREVIEW: APPROVE {SHA}\n-->", f"<pre>\nREVIEW: APPROVE {SHA}\n</pre>",
                     f"<script>\nREVIEW: APPROVE {SHA}\n</script>"):
            with self.subTest(body=body):
                self.assertIsNone(aam.parse_approval(body))
                self.assertEqual(aam.review_state([comment(body)], SHA, "BigSimmo"), "none")
        # An indented ``` and an inline ```code``` line are not fences, so an approval below them is visible.
        for body in (f"    ```\nREVIEW: APPROVE {SHA}", f"```inline``` remark\nREVIEW: APPROVE {SHA}",
                     f"<!-- note -->\nREVIEW: APPROVE {SHA}"):
            with self.subTest(body=body):
                self.assertEqual(aam.parse_approval(body), SHA)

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
        d = lambda **k: aam.decide(k.get("pr", pr()), k.get("files", ["core.md"]), k.get("comments", OKC),
                                   k.get("runs", GREEN), k.get("st", {}))[0]
        self.assertEqual(d(), "merge")
        self.assertEqual(d(pr=pr(draft=True)), "skip")
        for name in ("josh-merge", "hold", "Hold", "hold: claude-code"):
            self.assertEqual(d(pr=pr(labels=[{"name": "docs"}, {"name": name}])), "skip", name)
        for name in ("on hold list", "holdout", "threshold"):  # only the hold labels themselves stop it
            self.assertEqual(d(pr=pr(labels=[{"name": name}])), "merge", name)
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
        d = lambda p, c: aam.decide(p, ["core.md"], c, GREEN, {})[0]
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

    def test_risk_based_review(self):
        """Josh, 21 Dec 2026: only high-risk PRs need an independent reviewer; low-risk ones need a self-review."""
        ap = pr(body="AUTHOR-AGENT: claude-cli\nsummary")
        sr = lambda body, assoc="COLLABORATOR", login="BigSimmo": comment(body, assoc, login)
        selfc = [sr(f"SELF-REVIEW: PASS {SHA}\nREVIEWER: claude-cli")]
        d = lambda files, c, p=None: aam.decide(p or ap, files, c, GREEN, {})
        # Low risk (item 23): green checks merge with no SELF-REVIEW line, with or without one or an approval.
        low = ("merge", "LOW-RISK: green checks")
        self.assertEqual(d(["docs/a.md", "scripts/foo.py", "skills/x/SKILL.md"], []), low)
        self.assertEqual(d(["docs/a.md"], selfc), low)
        self.assertEqual(d(["docs/a.md"], OKC), low)
        self.assertEqual(d(["docs/a.md"], [], pr()), low)
        # Ordinary words are not high risk any more (item 22): deploy docs, tokens, send, policy, gateway, hooks docs.
        for f in ("docs/deploy-steps.md", "token-habits.md", "scripts/rotate-token.mjs", "docs/send-to-local.md",
                  "docs/policy-notes.md", "docs/gateway-setup.md", "scripts/check-scope.py", "SKILL-INSTALLATION.md",
                  "curated-memory/runtime/memory_ops.py", "docs/authoring.md", "docs/release-notes.md"):
            self.assertEqual(aam.high_risk_paths([f]), [], f)
            self.assertEqual(d(["docs/a.md", f], []), low, f)
        # A standing CHANGES blocks low-risk PRs; only whole path tokens count (guards, not "safeguarding").
        self.assertEqual(aam.high_risk_paths(["docs/safeguarding.md", "docs/tokenizer.md"]), [])
        self.assertEqual(aam.high_risk_paths(["docs/guards.md"]), [])  # 22 Dec 2026: documents need no review
        # A standing CHANGES still blocks a self-reviewed low-risk PR.
        self.assertEqual(d(["docs/a.md"], selfc + [comment(f"REVIEW: CHANGES {SHA}")])[0], "skip")
        # High risk: self-review is not enough; an independent approval is, and the merge records that verdict.
        for f in ("hard-lines.md", "core.md", "working-rules.md", "AGENT-CONTRACT.md", "patient-filter.mjs",
                  "scripts/agent_approved_merge.py", ".github/workflows/a.yml", "scripts/phi-notes.py",
                  "clinical/x.md", "skills/secret-scan/SKILL.md", "approval_record.py", "scripts/guard-notes.py",
                  "pc/keys/a.json", "scripts/estop.mjs", "mail-guard.mjs", "scripts/privacy.py",
                  ".githooks/pre-commit",
                  "pc-shell-gate.mjs", "agent-contract.md"):
            self.assertEqual(d(["docs/a.md", f], selfc)[0], "skip", f)
            self.assertEqual(d(["docs/a.md", f], OKC), ("merge", "REVIEW: APPROVE"), f)
        # Words inside other words do not make a key file.
        self.assertEqual(aam.high_risk_paths(["docs/monkey-keyboard.md"]), [])
        # RISK: high (PR body or any trusted comment, column 0) raises a low-risk PR to high risk.
        hp = pr(body="AUTHOR-AGENT: claude-cli\nRISK: high\n")
        self.assertEqual(d(["docs/a.md"], selfc, hp)[0], "skip")
        self.assertEqual(d(["docs/a.md"], OKC, hp), ("merge", "REVIEW: APPROVE"))
        self.assertEqual(d(["docs/a.md"], selfc + [comment("RISK: high")])[0], "skip")
        self.assertEqual(d(["docs/a.md"], selfc + [comment("RISK: high", "NONE")])[0], "merge")
        self.assertEqual(d(["docs/a.md"], selfc + [comment("> RISK: high")])[0], "merge")

    def test_two_levels(self):
        """Josh, 21 Dec 2026 18:02 AWST: middle-level high-risk PRs may pass on a clean automatic Codex review."""
        import json as _j
        ap = pr(body="AUTHOR-AGENT: claude-cli\nsummary")
        selfc = [comment(f"SELF-REVIEW: PASS {SHA}\nREVIEWER: claude-cli", login="BigSimmo")]
        def bot(commit=SHA, unresolved=False, status="completed", login="chatgpt-codex-connector[bot]", typ="Bot",
                sec=None, when="2026-12-21T10:00:00Z"):
            st = {"code_review": {"commit_sha": commit, "has_any_findings": unresolved,
                                  "has_unresolved_findings": unresolved, "status": status},
                  "security_review": sec or {"commit_sha": None, "has_any_findings": None,
                                             "has_unresolved_findings": None, "status": None}}
            return {"body": f"<!-- codex-pull-request-review-summary -->\n<!-- codex-review-state:v1 {_j.dumps(st)} -->\n",
                    "author_association": "NONE", "user": {"login": login, "type": typ}, "updated_at": when}
        d = lambda files, c, p=None: aam.decide(p or ap, files, c, GREEN, {})
        mid = ["docs/a.md", ".github/workflows/a.yml", "core.md"]
        # Middle level: clean bot review of the head + self-review merges; either alone does not.
        self.assertEqual(d(mid, selfc + [bot()]), ("merge", "CODEX-REVIEW: CLEAN + SELF-REVIEW: PASS"))
        self.assertEqual(d(mid, [bot()])[0], "skip")
        self.assertEqual(d(mid, selfc)[0], "skip")
        # Stale head, findings, still running, impostor login or non-Bot, unresolved security review: no.
        for c in (bot(commit="e" * 40), bot(unresolved=True), bot(status="running"),
                  bot(login="chatgpt-codex-connector"), bot(typ="User"),
                  bot(sec={"commit_sha": SHA, "has_unresolved_findings": True, "status": "completed"})):
            self.assertEqual(d(mid, selfc + [c])[0], "skip", c["body"][-120:])
        # The latest state comment wins: a later state with findings overrides an earlier clean one.
        later = bot(unresolved=True, when="2026-12-21T11:00:00Z")
        self.assertEqual(d(mid, selfc + [bot(), later])[0], "skip")
        # A standing CHANGES still blocks.
        self.assertEqual(d(mid, selfc + [bot(), comment(f"REVIEW: CHANGES {SHA}")])[0], "skip")
        # Top level never passes on the bot; an agent approval still does (any non-author agent).
        for f in ("scripts/estop.mjs", "patient-filter.mjs", "skills/secret-scan/SKILL.md",
                  "pc/keys/a.json", "hard-lines.md", "scripts/patient-filter.py", "scripts/redact.py"):
            self.assertEqual(d(["docs/a.md", f], selfc + [bot()])[0], "skip", f)
            self.assertEqual(d(["docs/a.md", f], OKC)[0], "merge", f)
        # RISK: top lifts a middle PR to the top level.
        tp = pr(body="AUTHOR-AGENT: claude-cli\nRISK: top\n")
        self.assertEqual(d(mid, selfc + [bot()], tp)[0], "skip")
        self.assertEqual(aam.top_risk_paths(["core.md", ".github/workflows/a.yml", "docs/guard-notes.md"]), [])
        self.assertEqual(aam.top_risk_paths(["sensitive-patterns.json"]), ["sensitive-patterns.json"])
        self.assertEqual(aam.top_risk_paths(["pc-monitor/protected.json"]), ["pc-monitor/protected.json"])
        self.assertTrue(aam.high_risk_paths(["pc-monitor/protected.json"]))
        for f in ("pc-monitor/approve.mjs", "hermes-pc-control/approve-cloud.ps1"):
            self.assertEqual(aam.top_risk_paths([f]), [f])
            self.assertEqual(aam.high_risk_paths([f]), [f])
        # RISK: top on an otherwise low-risk PR, and a top path that is not a high-risk path, both need an approval.
        self.assertEqual(d(["docs/a.md"], selfc, tp)[0], "skip")
        self.assertEqual(d(["docs/a.md"], OKC, tp)[0], "merge")
        for f in ("pc/owner-approval.mjs", "vm/guard-proxy.mjs", "certs/a.pem",
                  "hermes-pc-control/owner_approval.py", "emergency_stop_holds.py", "hooks/hardstops.mjs",
                  "pc-shell-gate.mjs", "shared-guard-adapter.mjs", "cloud-origin-shell-guard.mjs"):
            self.assertEqual(d([f], selfc + [bot()])[0], "skip", f)
        # A security review still running on the head holds the PR; malformed bot JSON never counts as clean.
        self.assertEqual(d(mid, selfc + [bot(sec={"commit_sha": SHA, "has_unresolved_findings": False,
                                                  "status": "running"})])[0], "skip")
        bad = bot(); bad["body"] = '<!-- codex-review-state:v1 {"code_review": "x"} -->'
        self.assertEqual(d(mid, selfc + [bad])[0], "skip")
        # Only the last marker in a bot comment counts (an earlier quoted clean marker does not).
        two = bot(unresolved=True); two["body"] = bot()["body"] + two["body"]
        self.assertEqual(d(mid, selfc + [two])[0], "skip")
        # A newer unreadable state beats an older clean one; approval enforcement modules are top level.
        newer = bot(when="2026-12-21T11:00:00Z"); newer["body"] = "<!-- codex-review-state:v1 {not json} -->"
        self.assertEqual(d(mid, selfc + [bot(), newer])[0], "skip")
        broken = bot(when="2026-12-21T12:00:00Z"); broken["body"] = '<!-- codex-review-state:v1 {"code_review": -->'
        self.assertEqual(d(mid, selfc + [bot(), broken])[0], "skip")
        for f in ("approval_record.py", "hermes-pc-control/_approve-cloud.py", "protect-ward-flow.mjs", "memory-guard.mjs",
                  ".githooks/pre-commit", ".githooks/pre-push", "cloud-intake.mjs", "precompact-capsule.mjs", "HOOKS.md",
                  "hooks-src/prompt-perfector.mjs", "browser-secret-guard.mjs"):
            self.assertEqual(d([f], selfc + [bot()])[0], "skip", f)
        # A truncated newest marker (no closing delimiter) fails closed, in its own comment or after a clean one.
        cut = bot(when="2026-12-21T13:00:00Z"); cut["body"] = '<!-- codex-review-state:v1 {"code_review": {"commit_sha"'
        self.assertEqual(d(mid, selfc + [bot(), cut])[0], "skip")
        tail = bot(); tail["body"] = bot()["body"] + '\n<!-- codex-review-state:v1 {"code_review"'
        self.assertEqual(d(mid, selfc + [tail])[0], "skip")
        self.assertNotEqual(d(mid, selfc + [bot()])[0], "skip")
    def test_review_rounds_counts_verdicts_and_codex_commits(self):
        comments = [comment(f"REVIEW: CHANGES {SHA}"), comment("REVIEW: APPROVE " + SHA + "\nREVIEWER: grokbot"),
                    comment("looks fine, REVIEW: APPROVE later"), comment("SELF-REVIEW: PASS " + SHA),
                    comment(aam.REVIEW_CAP_MARKER + "\nREVIEW: CHANGES quoted")]
        codex = {"login": aam.CODEX_BOT, "type": "Bot"}
        reviews = [{"user": codex, "commit_id": "a" * 40}, {"user": codex, "commit_id": "a" * 40},
                   {"user": codex, "commit_id": "b" * 40}, {"user": {"login": "someone"}, "commit_id": "c" * 40}]
        self.assertEqual(aam.review_rounds(comments, reviews), 4)
        self.assertEqual(aam.review_rounds([], []), 0)
        self.assertEqual(aam.review_rounds([comment(f"review: approve {SHA}")], []), 1)

    def test_marker_case_and_trailing_text(self):
        """JOSA-1589 #1: lowercase markers and trailing text on the marker line must still parse."""
        own = lambda body: comment(body, login="BigSimmo")
        # AUTHOR-AGENT / REVIEWER: any case, trailing text after the name.
        self.assertEqual(aam.declared_agent("author-agent: GrokBot (opened this PR)", aam.AUTHOR_AGENT_RE), "grokbot")
        self.assertEqual(aam.declared_agent("Author-Agent: claude-cli", aam.AUTHOR_AGENT_RE), "claude-cli")
        self.assertEqual(aam.declared_reviewer("reviewer: Claude-Duet (independent)"), "claude-duet")
        self.assertEqual(aam.declared_reviewer("REVIEWER: claude-duet extra remarks"), "claude-duet")
        self.assertIsNone(aam.declared_reviewer("reviewer: approve"))
        # Shared login: lowercase declarations still prove an independent reviewer.
        p = pr(body="author-agent: codex (author)")
        self.assertEqual(aam.decide(p, ["core.md"],
                                    [own(f"review: approve {SHA}\nreviewer: claude (gate)")], GREEN, {})[0], "merge")
        self.assertEqual(aam.decide(p, ["core.md"],
                                    [own(f"REVIEW: APPROVE {SHA}\nREVIEWER: codex (same agent)")], GREEN, {})[0], "skip")
        # RISK: high / RISK: top: already case-insensitive; trailing text must still raise the level.
        self.assertTrue(aam.declared_high_risk("risk: high - merge gate change", []))
        self.assertTrue(aam.declared_high_risk("Risk: High (declared)", []))
        self.assertFalse(aam.declared_high_risk("RISK: highlight this", []))
        self.assertTrue(aam.declared_top_risk("risk: top because ESTOP", []))
        ap = pr(body="AUTHOR-AGENT: claude-cli\nrisk: high (merge gate)\n")
        selfc = [own(f"self-review: pass {SHA} (verified)\nreviewer: claude-cli")]
        self.assertEqual(aam.decide(ap, ["docs/a.md"], selfc, GREEN, {})[0], "skip")
        self.assertEqual(aam.decide(ap, ["docs/a.md"], OKC, GREEN, {}), ("merge", "REVIEW: APPROVE"))
        tp = pr(body="author-agent: claude-cli\nRISK: top (estop)\n")
        self.assertEqual(aam.decide(tp, ["docs/a.md"], selfc, GREEN, {})[0], "skip")
        # SELF-REVIEW: case-insensitive; allow-listed notes count; any other suffix does not.
        # Low-risk PRs no longer need a self-review (item 23), so these checks call the parser directly.
        self.assertTrue(aam.self_reviewed_for_head(
            [own(f"Self-Review: Pass {SHA} (verified)\nReviewer: claude-cli")], SHA, "BigSimmo", "claude-cli"))
        for suffix in (" once CI is green", " (but fix the failing test first)", " (do not merge)",
                       " checked by author", " if ok"):
            with self.subTest(suffix=suffix):
                self.assertFalse(aam.self_reviewed_for_head(
                    [own(f"SELF-REVIEW: PASS {SHA}{suffix}\nREVIEWER: claude-cli")], SHA, "BigSimmo", "claude-cli"))
        # REVIEW: APPROVE / CHANGES: case-insensitive. Allow-listed notes still approve; conditions and CHANGES hold.
        self.assertEqual(aam.parse_approval(f"review: approve {SHA}"), SHA)
        self.assertEqual(aam.parse_approval(f"Review: Approve {SHA} (Verified)"), SHA)
        self.assertIsNone(aam.parse_approval(f"review: approve {SHA} once CI is green"))
        self.assertTrue(aam.holds_for_head(f"review: approve {SHA} once CI is green", SHA))
        self.assertTrue(aam.holds_for_head(f"review: changes {SHA} see notes", SHA))
        approve = comment(f"REVIEW: APPROVE {SHA}", login="second-reviewer")
        self.assertEqual(aam.review_state([approve, comment(f"review: changes {SHA}")], SHA, "BigSimmo"), "changes")
        self.assertEqual(aam.decide(pr(), ["core.md"],
                                    [comment(f"review: approve {SHA} once CI is green", login="second-reviewer")],
                                    GREEN, {})[0], "skip")
        self.assertEqual(aam.decide(pr(), ["core.md"],
                                    [comment(f"review: approve {SHA}", login="second-reviewer")],
                                    GREEN, {})[0], "merge")
        # Trailing text on a REVIEWER line still declares the name, but must not hide a CHANGES verdict
        # or a conditional approval.
        hold = f"REVIEWER: claude REVIEW: CHANGES {SHA}"
        self.assertEqual(aam.declared_reviewer(hold), "claude")
        self.assertTrue(aam.holds_for_head(hold, SHA))
        self.assertEqual(aam.review_state([approve, comment(hold)], SHA, "BigSimmo"), "changes")
        cond = f"REVIEW: APPROVE {SHA}\nREVIEWER: claude REVIEW: APPROVE {SHA} once CI is green"
        self.assertEqual(aam.declared_reviewer(cond), "claude")
        self.assertTrue(aam.holds_for_head(cond, SHA))
        self.assertEqual(aam.decide(pr(body="AUTHOR-AGENT: codex"), ["core.md"],
                                    [comment(cond, login="BigSimmo")], GREEN, {})[0], "skip")

    def test_josh_words_may_link_his_chat_message(self):
        """Item 27: JOSH-WORDS carries an AWST time or a claude.ai link to his message."""
        body = "AUTHOR-AGENT: claude-cli"
        me = dict(assoc="OWNER", login="BigSimmo")
        selfrev = comment(f"SELF-REVIEW: PASS {SHA}\nREVIEWER: claude-cli", **me)
        def ok(tail):
            over = comment(f'OWNER-OVERRIDE: {SHA}\nJOSH-WORDS: "override the review on PR 9" ({tail})', **me)
            return aam.decide(pr(body=body), ["scripts/estop.mjs"], [over, selfrev], GREEN, {})[0]
        self.assertEqual(ok("https://claude.ai/chat/abc-123"), "merge")
        self.assertEqual(ok("21 Dec 2026 20:40 AWST"), "merge")
        self.assertEqual(ok("https://evil.example/x"), "skip")
        self.assertEqual(ok("yesterday"), "skip")

    def test_agents_app_bot_review_counts(self):
        """Trust fix: bigsimmo-agents[bot] (CONTRIBUTOR) is a trusted non-author reviewer; look-alikes are not."""
        files = ["scripts/estop.mjs"]
        def bot(login="bigsimmo-agents[bot]", typ="Bot", assoc="CONTRIBUTOR", body=None):
            return {"body": body or f"REVIEW: APPROVE {SHA}\nREVIEWER: codex",
                    "author_association": assoc, "user": {"login": login, "type": typ}}
        d = lambda c, p=None: aam.decide(p or pr(body="AUTHOR-AGENT: claude-cli"), files, c, GREEN, {})
        self.assertEqual(d([bot()]), ("merge", "REVIEW: APPROVE"))
        for bad in (bot(login="bigsimmo-agents"), bot(typ="User"), bot(assoc="NONE"), bot(login="evil[bot]"),
                    bot(login="bigsimmo-agents[bot]x")):
            self.assertEqual(d([bad])[0], "skip", bad["user"])
        # Never the PR's own agent: the bot's approval of a PR authored by codex is a self-approval.
        self.assertEqual(d([bot()], pr(body="AUTHOR-AGENT: codex"))[0], "skip")
        # The shared App must name a REVIEWER: a bare approval could be the author agent itself.
        self.assertEqual(d([bot(body=f"REVIEW: APPROVE {SHA}")], pr(body="AUTHOR-AGENT: codex"))[0], "skip")
        self.assertEqual(d([bot(body=f"REVIEW: APPROVE {SHA}")])[0], "skip")
        # No AUTHOR-AGENT on the PR: the App cannot prove it is not the author agent.
        self.assertEqual(d([bot()], pr(body=""))[0], "skip")
        # A bot CHANGES hold still blocks.
        self.assertEqual(d([bot(), bot(body=f"REVIEW: CHANGES {SHA}\nREVIEWER: codex")])[0], "skip")
        # It cannot declare risk, self-review or override.
        self.assertTrue(aam.trusted_commenter(bot()))
        self.assertFalse(aam.declared_high_risk("", [bot(body="RISK: high")]))

    def test_review_cap_note_never_changes_decision(self):
        note = aam.review_cap_note(5)
        self.assertTrue(note.startswith(aam.REVIEW_CAP_MARKER))
        self.assertNotRegex(note, r"(?m)^REVIEW(ER)?: ")
        many = [comment(f"REVIEW: APPROVE {SHA}") for _ in range(6)] + [comment(note)]
        files = ["docs/a.md"]
        self.assertEqual(aam.decide(pr(), files, many, GREEN, {"statuses": []})[0],
                         aam.decide(pr(), files, many[:1], GREEN, {"statuses": []})[0])

    def test_owner_override_replaces_agent_review_only(self):
        body = "AUTHOR-AGENT: claude-cli"
        files = ["scripts/estop.mjs"]  # top level
        me = dict(assoc="OWNER", login="BigSimmo")
        selfrev = comment(f"SELF-REVIEW: PASS {SHA}\nREVIEWER: claude-cli", **me)
        over = comment(f'OWNER-OVERRIDE: {SHA}\nJOSH-WORDS: "override the agent review on PR 9" (21 Dec 2026 20:40 AWST)', **me)
        st = {"statuses": []}
        self.assertEqual(aam.decide(pr(body=body), files, [selfrev], GREEN, st)[0], "skip")
        self.assertEqual(aam.decide(pr(body=body), files, [over, selfrev], GREEN, st),
                         ("merge", "OWNER-OVERRIDE + SELF-REVIEW: PASS"))
        # needs the self-review too, Josh's words, the exact head, the author's login and green checks
        self.assertEqual(aam.decide(pr(body=body), files, [over], GREEN, st)[0], "skip")
        bare = comment(f"OWNER-OVERRIDE: {SHA}", **me)
        self.assertEqual(aam.decide(pr(body=body), files, [bare, selfrev], GREEN, st)[0], "skip")
        old = comment(f'OWNER-OVERRIDE: {"1" * 40}\nJOSH-WORDS: "skip it" (21 Dec 2026 20:40 AWST)', **me)
        self.assertEqual(aam.decide(pr(body=body), files, [old, selfrev], GREEN, st)[0], "skip")
        other = comment(over["body"], assoc="COLLABORATOR", login="someone-else")
        self.assertEqual(aam.decide(pr(body=body), files, [other, selfrev], GREEN, st)[0], "skip")
        red = [{"name": "root-budget", "status": "completed", "conclusion": "failure"}]
        self.assertEqual(aam.decide(pr(body=body), files, [over, selfrev], red, st)[0], "skip")
        # a standing changes verdict still blocks
        hold = comment(f"REVIEW: CHANGES {SHA}")
        self.assertEqual(aam.decide(pr(body=body), files, [over, selfrev, hold], GREEN, st)[0], "skip")


    def test_carry_over_same_diff_heads(self):
        new = "e" * 40
        p = pr(head={"sha": new, "repo": REPO})
        d = lambda c, same=(): aam.decide(p, ["core.md"], c, GREEN, {}, same)[0]
        self.assertEqual(d(OKC), "skip")                       # old approval, no carry-over
        self.assertEqual(d(OKC, [SHA]), "merge")               # same diff: approval carries over
        self.assertEqual(d(OKC, ["f" * 40]), "skip")           # a different same-diff sha does not help
        self.assertEqual(d(OKC, ["nothex"]), "skip")
        hold = comment(f"REVIEW: CHANGES {SHA}", login="other-bot")
        self.assertEqual(d(OKC + [hold], [SHA]), "skip")       # a hold on the same-diff head carries over too
        low = pr(head={"sha": new, "repo": REPO}, body="AUTHOR-AGENT: claude-thread")
        selfc = comment(f"SELF-REVIEW: PASS {SHA}\nREVIEWER: claude-thread", login="BigSimmo")
        dl = lambda same: aam.decide(low, ["docs/x.md"], [selfc], GREEN, {}, same)[0]
        self.assertEqual(dl(()), "merge")  # low risk needs no self-review any more (item 23)
        self.assertEqual(dl([SHA]), "merge")
        # A clean Codex state for an earlier same-diff head never counts (security review is per head).
        codex = {"body": '<!-- codex-review-state:v1 {"code_review":{"commit_sha":"%s","status":"completed",'
                 '"has_unresolved_findings":false},"security_review":{"commit_sha":"%s","status":"running"}} -->' % (SHA, new),
                 "author_association": "NONE", "user": {"login": aam.CODEX_BOT, "type": "Bot"}}
        mid = lambda c: aam.decide(low, ["skills-contract.json"], [selfc, c], GREEN, {}, [SHA])[0]
        self.assertEqual(mid(codex), "skip")
        codex_new = dict(codex, body=codex["body"].replace(SHA, new, 1).replace('"status":"running"', '"status":"completed","has_unresolved_findings":false'))
        self.assertEqual(mid(codex_new), "merge")              # exact-head Codex + carried self-review is fine

    def test_diff_signature_and_same_diff_heads(self):
        a = {"filename": "a.py", "status": "modified", "sha": "1", "patch": "@@ -1 +1 @@\n-x\n+y"}
        b = {"filename": "b.md", "status": "added", "sha": "2", "patch": "@@ +1 @@\n+z"}
        sig = aam.diff_signature
        self.assertEqual(sig([a, b]), sig([b, a]))
        self.assertNotEqual(sig([a]), sig([dict(a, patch="@@ -1 +1 @@\n-x\n+w")]))
        self.assertNotEqual(sig([a]), sig([dict(a, patch="@@ -2 +2 @@\n-x\n+y")]))  # a repeated block changed elsewhere
        self.assertIsNone(sig([{"filename": "x.png", "status": "modified", "sha": "4"}]))
        self.assertIsNone(sig([dict(a, filename=f"f{i}") for i in range(300)]))
        self.assertIsNone(sig(None))
        head, old, other = "e" * 40, SHA, "c" * 40
        table = {head: [a], old: [a], other: [dict(a, patch="@@ -1 +1 @@\n-x\n+v")]}
        def compare(sha):
            if sha not in table:
                raise RuntimeError("404")
            return table[sha]
        cited = aam.cited_shas([comment(f"REVIEW: APPROVE {old}"), comment(f"REVIEW: CHANGES {other}"),
                                comment(f"REVIEW: APPROVE {'d' * 40}"),
                                comment(f"REVIEW: APPROVE {'b' * 40}", assoc="NONE")],
                               [{"author_association": "MEMBER", "commit_id": old}])
        self.assertEqual(sorted(cited), sorted([old, other, "d" * 40]))
        self.assertEqual(aam.same_diff_heads(head, "base", [old, other], compare), [old])
        self.assertEqual(aam.same_diff_heads(head, "", cited, compare), [])
        # An inconclusive compare for any cited sha (here "d"*40 raises) disables carry-over, it never drops a hold.
        self.assertEqual(aam.same_diff_heads(head, "base", [old, "d" * 40], compare), [])

    def test_review_cap_only_reviewer_safety_blocks(self):
        """JOSA-1658: from round 3, only a reviewer's safety mark blocks. Exact-head approval still required."""
        body = "AUTHOR-AGENT: claude-cli"
        files = ["core.md"]
        follow = comment("FOLLOW-UP: JOSA-1658", login="BigSimmo")
        prior = comment(f"REVIEW: CHANGES {SHA}\nREVIEWER: codex", login="round-one")
        second = comment(f"REVIEW: CHANGES {SHA}\nwording\nREVIEWER: codex", login="round-one")
        nit = comment(f"REVIEW: CHANGES {SHA}\nnaming\nREVIEWER: grokbot", login="reviewer-bot")
        approve = comment(f"REVIEW: APPROVE {SHA}\nREVIEWER: claude-duet", login="approver")
        st = {"statuses": []}

        def decision(comments, files=files, head=None, same=(), reviews=(), checks=GREEN, body=body):
            this = pr(body=body) if head is None else pr(body=body, head={"sha": head, "repo": REPO})
            return aam.decide(this, files, comments, checks, st, same, reviews)

        # Still inside two rounds: a non-safety finding blocks even with an approval and a follow-up.
        self.assertEqual(decision([nit, approve, follow])[0], "skip")

        capped = [prior, second, nit, approve, follow]
        self.assertEqual(decision(capped), ("merge", "REVIEW: APPROVE"))
        missing_follow, why = decision([prior, second, nit, approve])
        self.assertEqual(missing_follow, "skip")
        self.assertIn("FOLLOW-UP", why)
        # The author must record it. A reviewer's line, on either login, does not.
        self.assertEqual(decision([prior, second, nit, approve,
                                   comment("FOLLOW-UP: JOSA-1658\nREVIEWER: grokbot", login="reviewer-bot")])[0], "skip")
        self.assertEqual(decision([prior, second, nit, approve,
                                   comment("FOLLOW-UP: JOSA-1658\nREVIEWER: grokbot", login="BigSimmo")])[0], "skip")
        self.assertEqual(decision([prior, second, nit, approve, comment("FOLLOW-UP: tomorrow", login="BigSimmo")])[0], "skip")
        linked = body + "\nFOLLOW-UP: https://github.com/BigSimmo/ai-rules/issues/774\n"
        self.assertEqual(decision([prior, second, nit, approve], body=linked)[0], "merge")
        # No exact-head approval: the finding does not merge on the follow-up alone.
        self.assertIn("exact head", decision([prior, second, nit, follow])[1])

        # A reviewer-marked safety hole stays blocked. The author's own label does not.
        for mark in ("SAFETY: estop", "SAFETY: phi", "SAFETY: patient", "SAFETY: secret", "SAFETY: key",
                     "SAFETY: approval", "SAFETY: identity", "SAFETY: top", "SAFETY: typo", "RISK: top"):
            marked = comment(f"REVIEW: CHANGES {SHA}\n{mark}\nREVIEWER: grokbot", login="reviewer-bot")
            blocked, why = decision([prior, second, marked, approve, follow])
            self.assertEqual(blocked, "skip", mark)
            self.assertIn("safety hole", why, mark)
        author_safety = comment(
            f"REVIEW: CHANGES {SHA}\nSAFETY: estop\nSAFETY: phi\nRISK: top\nREVIEWER: claude-cli",
            login="BigSimmo")
        cleared = comment(f"REVIEW: APPROVE {SHA}\nREVIEWER: codex", login="round-one")
        self.assertEqual(decision([prior, cleared, author_safety, follow]), ("merge", "REVIEW: APPROVE"))
        # Mentioning the word in prose is not a mark, and a SAFETY line on a different comment is not either.
        prose = comment(f"REVIEW: CHANGES {SHA}\nI would not call this SAFETY: estop\nREVIEWER: grokbot",
                        login="reviewer-bot")
        aside = comment("SAFETY: estop\nREVIEWER: grokbot", login="reviewer-bot")
        self.assertEqual(decision([prior, second, prose, aside, approve, follow])[0], "merge")
        # A later unmarked changes verdict from the same reviewer preserves a standing safety hold.
        safety = comment(f"REVIEW: CHANGES {SHA}\nSAFETY: estop\nREVIEWER: grokbot", login="reviewer-bot")
        later_unmarked = comment(f"REVIEW: CHANGES {SHA}\nminor wording\nREVIEWER: grokbot", login="reviewer-bot")
        self.assertEqual(decision([prior, cleared, safety, later_unmarked, approve, follow])[0], "skip")
        self.assertIn("safety hole", decision([prior, cleared, safety, later_unmarked, approve, follow])[1])
        # The reviewer approving the same head later clears their own safety hold.
        later = comment(f"REVIEW: APPROVE {SHA}\nREVIEWER: grokbot", login="reviewer-bot")
        self.assertEqual(decision([prior, cleared, safety, later_unmarked, later])[0], "merge")

        # A new commit after round 2 still needs an approval of that head. The old approval does not carry the waiver.
        new = "a" * 40
        new_nit = comment(f"REVIEW: CHANGES {new}\nnaming\nREVIEWER: grokbot", login="reviewer-bot")
        new_ok = comment(f"REVIEW: APPROVE {new}\nREVIEWER: claude-duet", login="approver")
        self.assertEqual(decision([prior, second, new_nit, approve, follow], head=new)[0], "skip")
        self.assertIn("exact head", decision([prior, second, new_nit, approve, follow], head=new, same=[SHA])[1])
        self.assertEqual(decision([prior, second, new_nit, new_ok, follow], head=new), ("merge", "REVIEW: APPROVE"))
        # A safety hold on the previous head still blocks when that diff carries over AND across a changed diff.
        self.assertEqual(decision([prior, second, safety, new_ok, follow], head=new, same=[SHA])[0], "skip")
        self.assertEqual(decision([prior, second, safety, new_ok, follow], head=new, same=())[0], "skip")
        self.assertIn("safety hole", decision([prior, second, safety, new_ok, follow], head=new, same=())[1])
        # Explicit approval of the new head from the holding reviewer resolves it.
        grok_new = comment(f"REVIEW: APPROVE {new}\nREVIEWER: grokbot", login="reviewer-bot")
        self.assertEqual(decision([prior, second, safety, grok_new, follow], head=new, same=())[0], "merge")
        # Low-risk changed code after round 2 with no current-head verdict cannot pass on green checks alone.
        low_files = ["notes.txt"]
        self.assertEqual(decision([prior, second, approve, follow], files=low_files, head=new, same=())[0], "skip")
        self.assertIn("exact head", decision([prior, second, approve, follow], files=low_files, head=new, same=())[1])
        self.assertEqual(decision([prior, second, approve, new_ok, follow], files=low_files, head=new, same=())[0], "merge")

        # These paths stay as strict as before.
        red = [{"name": "root-budget", "status": "completed", "conclusion": "failure"}]
        estop = ["scripts/estop.mjs", "patient-filter.mjs"]
        self.assertEqual(decision(capped, files=estop), ("merge", "REVIEW: APPROVE"))
        self.assertEqual(decision([prior, second, safety, approve, follow], files=estop)[0], "skip")
        self.assertEqual(decision(capped, files=estop, checks=red)[0], "skip")
        self.assertEqual(decision([prior, second, nit, comment(
            f"REVIEW: APPROVE {SHA} once CI is green\nREVIEWER: claude-duet", login="approver"), follow])[0], "skip")
        self.assertEqual(decision([prior, second, nit, comment(
            f"REVIEW: APPROVE {SHA}\nREVIEWER: claude-cli", login="BigSimmo"), follow])[0], "skip")
        me = dict(assoc="OWNER", login="BigSimmo")
        over = comment(f'OWNER-OVERRIDE: {SHA}\nJOSH-WORDS: "override the agent review on PR 9" (21 Dec 2026 20:40 AWST)', **me)
        selfrev = comment(f"SELF-REVIEW: PASS {SHA}\nREVIEWER: claude-cli", **me)
        self.assertEqual(decision([prior, second, nit, over, selfrev], files=estop)[0], "skip")
        # A Codex review on its own commit counts as a round. Two verdicts plus one Codex review crosses the cap.
        one = comment(f"REVIEW: CHANGES {SHA}\nnaming\nREVIEWER: grokbot", login="reviewer-bot")
        codex = [{"user": {"login": aam.CODEX_BOT, "type": "Bot"}, "commit_id": "1" * 40}]
        self.assertEqual(decision([one, approve, follow])[0], "skip")
        self.assertEqual(decision([one, approve, follow], reviews=codex), ("merge", "REVIEW: APPROVE"))
        # An outsider's verdict is not a round, so it cannot open the waiver.
        outsider = comment(f"REVIEW: APPROVE {SHA}\nREVIEWER: stranger", assoc="NONE", login="stranger")
        self.assertEqual(aam.review_rounds([nit, approve, outsider], []), 2)
        self.assertEqual(decision([nit, approve, follow, outsider])[0], "skip")
        drive_by = comment(f"REVIEW: CHANGES {SHA}", assoc="NONE", login="drive-by")
        self.assertEqual(decision([nit, approve, follow, drive_by])[0], "skip")


class TwoRounds(unittest.TestCase):
    """Josh, 22 Dec 2026 22:36 AWST: judge what a change does, two rounds at most."""
    A, B = "a" * 40, "b" * 40
    BODY = "AUTHOR-AGENT: agent-one\n"

    def say(self, *lines):
        return comment("\n".join(lines), "OWNER", "BigSimmo")

    def verdict(self, word, sha, who="agent-two"):
        return self.say(f"REVIEW: {word} {sha}", f"REVIEWER: {who}")

    def closed(self, sha=SHA, test="TEST: 12 of 12 passed", who="agent-one"):
        return self.say(f"MUST-FIX-CLOSED: {sha}", test, f"REVIEWER: {who}")

    def action(self, comments, files=("pc/owner-approval.mjs",), checks=GREEN, **kw):
        kw = {"pr_commits": [self.A, self.B, SHA], "changed_since": [self.A, self.B], **kw}
        return aam.decide(pr(body=self.BODY), list(files), comments, checks, {}, **kw)[0]

    def test_closing_needs_two_rounds_a_test_and_the_author(self):
        two = [self.verdict("CHANGES", self.A), self.verdict("CHANGES", self.B)]
        self.assertEqual(self.action(two), "skip")
        self.assertEqual(self.action([*two, self.closed()]), "merge")
        safety = self.say(f"REVIEW: CHANGES {self.B}", "SAFETY: approval", "REVIEWER: agent-two")
        self.assertEqual(self.action([two[0], two[0], safety, self.closed()]), "merge")
        for why, comments in {
            "one round": [two[0], self.closed()],
            "same commit twice": [two[0], self.verdict("CHANGES", self.A, "agent-three"), self.closed()],
            "author's own verdict": [self.verdict("CHANGES", self.A, "agent-one"), two[1], self.closed()],
            "closed too early": [two[0], self.closed(), two[1]],
            "later fault": [*two, self.closed(), self.verdict("CHANGES", SHA)],
            "older commit": [*two, self.closed(self.B)],
            "no test": [*two, self.closed(test="done")],
            "wrong agent": [*two, self.closed(who="agent-two")],
            "untrusted": [*two, dict(self.closed(), author_association="NONE")],
            "approved, then new code": [two[0], self.verdict("APPROVE", self.B), self.closed()],
            "no commit named": [self.say("REVIEW: CHANGES", "REVIEWER: agent-two"), two[1], self.closed()],
        }.items():
            with self.subTest(why):
                self.assertEqual(self.action(comments), "skip")
        red = [{"name": "root-budget", "status": "completed", "conclusion": "failure"}]
        self.assertEqual(self.action([*two, self.closed()], checks=red), "skip")
        for why, kw in {"a round on another PR's commit": {"pr_commits": [self.B, SHA]}, "no commit list": {"pr_commits": []},
                        "reviewed code not proven to have changed": {"changed_since": [self.A]}}.items():
            with self.subTest(why):
                self.assertEqual(self.action([*two, self.closed()], **kw), "skip")
        self.assertEqual(self.action([two[0], self.verdict("CHANGES", SHA), self.closed()]), "skip")  # sent back, unchanged

    def test_owner_words_must_name_this_pr(self):
        selfc = self.say(f"SELF-REVIEW: PASS {SHA}", "REVIEWER: agent-one")
        for words, want in {"override review on PR 9": "merge", "yes to all": "skip", "override PR 99": "skip", "PR 19 too": "skip",
                            "go ahead with 9": "skip", "don't override PR 9": "skip", "never skip the review on PR 9": "skip",
                            "should I override PR 9?": "skip", "override PR 9 when it is green": "skip",
                            "Yes, override and merge PRs 8 and 9": "merge", "override PR 8, leave PR 9": "skip", "Skip PR 9": "skip",
                            "skip the review on PR 9": "skip", "waive PR 9": "skip",
                            "I give explicit permission to merge PR 9": "merge", "approve PR 9": "merge",
                            "I approve PR 9": "merge", "yes, merge PR 9": "merge",
                            "override the blocker and merge PR 9": "merge",
                            "you have my explicit permission to merge PR 9": "merge",
                            "I approve": "skip", "you have my explicit permission": "skip",
                            "Josh said: approve PR 9": "skip", '"approve PR 9"': "skip",
                            "> I give explicit permission to merge PR 9": "skip",
                            "I approve merging PR 9": "merge",
                            "I give explicit permission to override the blocker on PR 9": "merge",
                            "I give you full permission for PR 9": "merge"}.items():
            with self.subTest(words):
                over = self.say(f"OWNER-OVERRIDE: {SHA}", f'JOSH-WORDS: "{words}" (22 Dec 2026 23:00 AWST)')
                self.assertEqual(self.action([over, selfc]), want)

    def test_a_yes_with_a_condition_counts_only_when_seen_and_recorded(self):
        """Josh, 31 Dec 2026 22:04 AWST: "my yes with a condition counts once that condition is met"."""
        selfc = self.say(f"SELF-REVIEW: PASS {SHA}", "REVIEWER: agent-one")

        def go(words, met=None, sha=SHA, **kw):
            over = self.say(f"OWNER-OVERRIDE: {SHA}", f'JOSH-WORDS: "{words}" (22 Dec 2026 23:00 AWST)')
            line = [self.say(f"CONDITION-MET: {met} | all 12 checks passed | {sha}")] if met else []
            return self.action([over, selfc, *line], **kw)
        self.assertEqual(go("yes, merge PR 9 when green", "when green"), "merge")
        self.assertEqual(go("merge PR 9 once the checks pass", "once the checks pass"), "merge")
        for words, met in (("yes, merge PR 9 when green", None), ("yes, merge PR 9 when green", "when red"),
                           ("merge PR 9 after review", "after review"), ("merge PR 9 when green and after review", "when green and after review"),
                           ("merge PR 9 when PR 8 is merged", "when PR 8 is merged"), ("merge PR 9 unless green", "unless green"),
                           ("merge PR 9 when green and tomorrow", "when green and tomorrow"), ("merge PR 8 when green", "when green")):
            self.assertEqual(go(words, met), "skip", (words, met))
        self.assertEqual(go("yes, merge PR 9 when green", "when green", self.A), "skip")
        self.assertEqual(aam.conditional_grant("merge PR 9 when green and after review", 9), ("when green and after review", {"checks", "review"}))
        self.assertIsNone(aam.conditional_grant("no, merge PR 9 when green", 9))
        self.assertIsNone(aam.conditional_grant("should I merge PR 9 when green?", 9))
        over = [self.say(f"OWNER-OVERRIDE: {SHA}", 'JOSH-WORDS: "merge PR 9 when green" (22 Dec 2026 23:00 AWST)')]
        seen = []
        met = [self.say(f"CONDITION-MET: when green | all passed | {SHA}")]
        author = over[0]["user"]["login"]
        self.assertFalse(aam.owner_override_for_head(over + met, SHA, author, 9, SHA, set(), seen), "the checks were not seen to pass")
        self.assertEqual(seen, ["when green"])
        self.assertTrue(aam.owner_override_for_head(over + met, SHA, author, 9, SHA, {"checks"}))

    def test_compare_heads_says_same_or_changed(self):
        def f(new):
            return [{"filename": "a.py", "status": "modified", "sha": new, "patch": f"@@ -1 +1 @@\n-x\n+{new}"}]
        table = {SHA: f("y"), self.A: f("y"), self.B: f("z")}
        self.assertEqual(aam.compare_heads(SHA, "base", [self.A, self.B], table.__getitem__), ([self.A], [self.B]))
        self.assertEqual(aam.compare_heads(SHA, "base", [self.A, self.B, "c" * 40], table.__getitem__), ([], []))

    def test_a_mode_change_ends_an_approval(self):
        files = [{"filename": "a.py", "status": "modified", "sha": "y", "patch": "@@ -1 +1 @@\n-x\n+y"}]
        def tree(mode="100644", **over):
            return {"truncated": False, "tree": [{"path": "a.py", "mode": mode}], **over}
        def go(other):
            trees = {SHA: tree(), self.A: other}
            return aam.compare_heads(SHA, "base", [self.A], lambda sha: aam.with_modes(files, trees[sha]))
        self.assertEqual(go(tree()), ([self.A], []))
        self.assertEqual(go(tree("100755")), ([], [self.A]))
        for unreadable in (tree(truncated=True), tree(tree=[]), {}):
            self.assertEqual(go(unreadable), ([], []))

    def test_documents_and_tests_need_no_review_but_rules_do(self):
        for f in ("docs/estop-notes.md", "docs/clinical-guide.md", "tests/test_phi.py", "openclaw/guard.test.mjs"):
            with self.subTest(f):
                self.assertEqual((aam.high_risk_paths([f]), aam.top_risk_paths([f])), ([], []))
        for f in ("core.md", "global-rules.md", "hard-lines.md", "rules/new.md", "working-rules.md",
                  "HOOKS.md", ".github/workflows/test-x.yml", "test-agent-approved-merge.py", "hooks-src/memory-guard.mjs",
                  "openclaw/estop-guard-plugin/estop-core.test.mjs", "hooks-src/test-memory-guard.mjs",
                  "rules/test-x.py", "sensitive-patterns.json", "tests/estop-helper.mjs", "fixtures/patient-filter.json"):
            with self.subTest(f):
                self.assertTrue(aam.high_risk_paths([f]) or aam.top_risk_paths([f]))
        with mock.patch.object(aam, "registered_hook_names", return_value={"test-live-hook.mjs"}):
            self.assertTrue(aam.top_risk_paths(["tools/test-live-hook.mjs"]))

    def test_a_mode_change_on_a_test_ends_an_approval_but_an_edit_does_not(self):
        code = {"filename": "a.py", "status": "modified", "patch": "@@ -1 +1 @@\n-x\n+y", "mode": "100644"}
        def sig(mode, patch="@@ -1 +1 @@\n-a\n+b", name="tests/test_x.py"):
            return aam.diff_signature([code, {"filename": name, "status": "modified", "patch": patch, "mode": mode}])
        self.assertNotEqual(sig("100644"), sig("100755"))
        self.assertEqual(sig("100755"), sig("100755", "@@ -1 +1 @@\n-a\n+c"))
        self.assertNotEqual(sig("120000", name="docs/a.md"), sig("120000", "@@ -1 +1 @@\n-a\n+c", "docs/a.md"))

    def test_every_open_hold_must_be_this_prs_own_and_changed(self):
        a, b = self.verdict("CHANGES", self.A), self.verdict("CHANGES", self.B)
        foreign = self.verdict("CHANGES", "f" * 40)
        self.assertEqual(self.action([a, b, foreign, self.closed()], changed_since=[self.A, self.B, "f" * 40]), "skip")
        other = self.verdict("CHANGES", self.A, "agent-three")
        self.assertEqual(self.action([other, b, self.closed()], changed_since=[self.B]), "skip")
        self.assertEqual(self.action([other, b, self.closed()]), "merge")
        self.assertEqual(self.action([other, self.verdict("APPROVE", "f" * 40, "agent-three"), b, self.closed()],
                                     changed_since=[self.B]), "skip")
        self.assertEqual(self.action([other, self.verdict("APPROVE", SHA, "agent-three"), b, self.closed()],
                                     changed_since=[self.B]), "merge")
        mixed = self.say(f"REVIEW: CHANGES {self.B}", "REVIEW: CHANGES", "REVIEWER: agent-two")
        self.assertEqual(self.action([a, mixed, self.closed()]), "skip")

    def test_holds_survive_the_app_short_shas_and_a_failed_compare(self):
        def app(line, who="agent-three"):
            return dict(comment(f"{line}\nREVIEWER: {who}", "CONTRIBUTOR", "bigsimmo-agents[bot]"),
                        user={"login": "bigsimmo-agents[bot]", "type": "Bot"})
        old = "b1" * 20
        hold = app(f"REVIEW: CHANGES {old}")
        self.assertEqual(aam.cited_shas([self.verdict("APPROVE", self.A), hold]), [self.A, old])
        self.assertEqual(aam.cited_shas([hold], [], []), [old])
        short = app(f"REVIEW: CHANGES {old[:9]}")
        self.assertEqual(aam.cited_shas([short], [], [self.A, old]), [old])
        self.assertEqual(aam.cited_shas([dict(hold, user={"login": "x[bot]", "type": "Bot"})]), [])
        over = self.say(f"OWNER-OVERRIDE: {SHA}", 'JOSH-WORDS: "override PR 9" (22 Dec 2026 23:00 AWST)')
        selfc = self.say(f"SELF-REVIEW: PASS {SHA}", "REVIEWER: agent-one")
        for files in (["pc/owner-approval.mjs"], ["docs/a.md"]):
            for h in (hold, short):
                self.assertEqual(self.action([h, over, selfc], files), "merge")  # proven to be older code
                self.assertEqual(self.action([h, over, selfc], files, unproven=[old]), "skip")
        stale = [hold, app(f"REVIEW: APPROVE {'c1' * 20}"), self.verdict("APPROVE", SHA)]
        self.assertEqual(self.action(stale, unproven=[old, "c1" * 20]), "skip")  # an unproven approval clears no hold
        done = app(f"REVIEW: APPROVE {SHA}")
        self.assertEqual(self.action([hold, done], unproven=[old]), "merge")
        self.assertEqual(self.action([self.verdict("APPROVE", self.A)], unproven=[self.A]), "skip")

    def test_process_hands_uncompared_commits_to_decide(self):
        api = {"pulls/9": pr(), "status": {}}
        def call(method, path, token, body=None):
            if "/compare/" in path:
                raise ValueError("boom")
            return api["status"] if path.endswith("/status") else api["pulls/9"]
        def paged(path, token, key=None):
            return ([self.verdict("CHANGES", self.B)] if path.endswith("/comments") else
                    [{"sha": self.B}, {"sha": SHA}] if path.endswith("/commits") else
                    [{"filename": "docs/a.md"}] if path.endswith("/files") else GREEN if key else [])
        with mock.patch.object(aam, "_call", call), mock.patch.object(aam, "_paged", paged):
            self.assertEqual(aam.process("o/r", 9, "t", True), "skip")

    def test_installed_instructions_are_not_ordinary_documents(self):
        root = Path(aam.ROOT)
        sources = {b["source"] for b in json.loads((root / "sync-contract.json").read_text(encoding="utf-8"))["blocks"]}
        self.assertIn("codex-subagent-rule.md", sources)
        for f in sorted(sources) + ["public/shared-working-rules.md", "skills/remember/references/hosts.md", "chat-preferences.md",
                                    "skills/x/README.md", "docs/approval-records.md", "docs/agent-pause.md"]:
            self.assertFalse(aam.never_reviewed(f), f)
            edit = lambda text: {"filename": f, "status": "modified", "patch": f"@@ -1 +1 @@\n-a\n+{text}"}  # noqa: B023
            self.assertNotEqual(aam.diff_signature([edit("b")]), aam.diff_signature([edit("c")]), f)
        self.assertEqual(aam.top_risk_paths(["clinical-rag-agent-keys.md"]), ["clinical-rag-agent-keys.md"])
        for f in ("tools/x/README.md", "docs/notes.md", "archive/x/core-notes.md"):
            self.assertTrue(aam.never_reviewed(f), f)

    def test_approval_survives_base_updates_and_document_edits(self):
        code = {"filename": "a.py", "status": "modified", "patch": "@@ -1,2 +1,2 @@ f\n-x\n+y\n z"}
        doc = {"filename": "docs/a.md", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b"}
        sig = aam.diff_signature
        self.assertEqual(sig([code]), sig([doc, code]))
        self.assertTrue(sig([doc]))
        self.assertEqual(sig([doc]), sig([dict(doc, patch="@@ -1 +1 @@\n-a\n+c")]))
        self.assertNotEqual(sig([code]), sig([code, dict(doc, filename="core.md")]))
        self.assertNotEqual(sig([code]), sig([dict(code, patch="@@ -1,2 +1,2 @@ f\n-x\n+y\n q")]))
        self.assertIsNone(sig([{"filename": "a.py", "status": "renamed", "previous_filename": "b.py", "changes": 3}]))

    def test_a_replaced_cancelled_check_does_not_block(self):
        run = lambda i, conclusion, status="completed", name="test", app=1: {  # noqa: E731
            "id": i, "name": name, "status": status, "conclusion": conclusion, "app": {"id": app}}
        green = lambda *runs: aam.checks_green(list(runs), {})[0]  # noqa: E731
        self.assertTrue(green(run(1, "cancelled"), run(2, "success")))
        self.assertTrue(green(run(2, "success"), run(1, "stale")))
        self.assertFalse(green(run(1, "cancelled"), run(2, None, "in_progress")))
        self.assertFalse(green(run(1, "cancelled"), run(2, "failure")))
        self.assertFalse(green(run(1, "cancelled"), run(2, "skipped")), "a skipped run proves nothing")
        self.assertFalse(green(run(1, "success"), run(2, "cancelled")))
        self.assertFalse(green(run(1, "failure"), run(2, "success")), "a failure always counts")
        self.assertFalse(green(run(1, "cancelled"), run(2, "success", name="other")))
        self.assertFalse(green(run(1, "cancelled"), run(2, "success", app=2)))
        self.assertFalse(green(run(1, "cancelled"), run(1, "cancelled")))

    def test_formal_reviews_count_like_comments(self):
        def formal(state, body="", at="2026-12-24T02:00:00Z", assoc="COLLABORATOR", login="reviewer-bot", sha=SHA):
            return {"state": state, "body": body, "submitted_at": at, "commit_id": sha, "author_association": assoc,
                    "user": {"login": login, "type": "User"}}
        early = dict(OKC[0], created_at="2026-12-24T01:00:00Z")
        late = dict(OKC[0], created_at="2026-12-24T03:00:00Z")
        state = lambda comments, *reviews: aam.review_state(aam.with_formal_reviews(comments, reviews), SHA, "BigSimmo")  # noqa: E731
        self.assertEqual(state([], formal("COMMENTED", f"REVIEW: APPROVE {SHA}")), "approved")
        self.assertEqual(state([], formal("APPROVED")), "none", "no verdict line")
        self.assertEqual(state([early], formal("CHANGES_REQUESTED")), "changes")
        self.assertEqual(state([late], formal("CHANGES_REQUESTED")), "approved", "the same reviewer cleared it later")
        self.assertEqual(state([early], formal("DISMISSED", f"REVIEW: CHANGES {SHA}")), "approved")
        self.assertEqual(state([early], formal("CHANGES_REQUESTED", assoc="NONE", login="stranger")), "approved")
        self.assertEqual(state([], formal("COMMENTED", f"REVIEW: APPROVE {SHA}", login="BigSimmo")), "none", "own approval")
        edited_hold = dict(early, body=f"REVIEW: CHANGES {SHA}", updated_at="2026-12-24T03:00:00Z")
        self.assertEqual(state([edited_hold], formal("APPROVED", f"REVIEW: APPROVE {SHA}")), "changes")
        self.assertEqual(state([edited_hold, dict(early, created_at="2026-12-24T02:00:00Z")]), "changes")
        # An edit never helps an approval: it keeps its first-posted place, and its approval lines no longer count.
        hold_later = dict(early, body=f"REVIEW: CHANGES {SHA}", created_at="2026-12-24T02:00:00Z")
        reedited = dict(early, updated_at="2026-12-24T03:00:00Z")
        self.assertEqual(state([reedited, hold_later]), "changes", "an old approval edited after a later hold")
        self.assertEqual(state([reedited]), "none", "an edited comment does not approve, e.g. one re-pointed at a new head")
        self.assertEqual(state([dict(early, updated_at=early["created_at"])]), "approved", "unedited")
        order = aam.with_formal_reviews([reedited, hold_later], [])
        self.assertEqual([c["created_at"] for c in order], ["2026-12-24T01:00:00Z", "2026-12-24T02:00:00Z"])
        self.assertIn("REVIEW: CHANGES", aam.with_formal_reviews([edited_hold], [])[0]["body"])
        # A formal review approves only the commit it was submitted on.
        self.assertEqual(state([], formal("COMMENTED", f"REVIEW: APPROVE {SHA}", sha="f" * 40)), "none")
        self.assertEqual(state([], formal("APPROVED", f"REVIEW: APPROVE {SHA}", sha=None)), "none")
        self.assertEqual(state([], formal("APPROVED", f"REVIEW: APPROVE {SHA}")), "approved")
        # Timezone offsets, fractional seconds, and malformed/non-string/naive/backward timestamps fail closed.
        tz_ok = dict(OKC[0], created_at="2026-12-24T09:30:00+08:00")
        tz_hold = dict(OKC[0], body=f"REVIEW: CHANGES {SHA}", created_at="2026-12-24T02:00:00Z")
        self.assertEqual(state([tz_ok, tz_hold]), "changes", "01:30Z (+08:00) must not jump past 02:00Z hold")
        frac_hold = dict(OKC[0], body=f"REVIEW: CHANGES {SHA}", created_at="2026-12-24T01:00:00.500Z")
        frac_ok = dict(OKC[0], created_at="2026-12-24T01:00:00Z")
        self.assertEqual(state([frac_hold, frac_ok]), "changes", "01:00:00.500Z hold beats 01:00:00Z approval")
        same_tie_hold = dict(OKC[0], body=f"REVIEW: CHANGES {SHA}", created_at="2026-12-24T01:00:00Z")
        self.assertEqual(state([same_tie_hold, frac_ok]), "changes", "exact-second tie fails closed to hold")
        same_instant = dict(early, updated_at="2026-12-24T01:00:00+00:00")
        self.assertEqual(state([same_instant]), "approved", "equal instant in another offset is unedited")
        benign_edit = dict(OKC[0], body="Looking into this PR", created_at="2026-12-24T01:00:00Z", updated_at="2026-12-24T04:00:00Z")
        self.assertEqual(state([benign_edit, dict(early, created_at="2026-12-24T02:00:00Z")]), "approved", "benign edit causes no friction")
        for bad in (
            dict(early, updated_at="not-a-timestamp"),
            dict(early, created_at=None, updated_at="2026-12-24T03:00:00Z"),
            dict(early, created_at="2026-12-24T02:00:00Z", updated_at="2026-12-24T01:00:00Z"),
            dict(early, created_at="2026-12-24T01:00:00", updated_at="2026-12-24T03:00:00Z"),
            dict(early, updated_at=12345),
        ):
            self.assertEqual(state([bad]), "none", f"bad edit timestamp must not approve: {bad}")
        self.assertEqual(state([dict(early, created_at="not-a-timestamp"), hold_later]), "changes")
        self.assertEqual(state([dict(early, body=f"REVIEW: CHANGES {SHA}", updated_at="not-a-timestamp"), late]), "changes")
        self.assertEqual(state([hold_later], formal("APPROVED", f"REVIEW: APPROVE {SHA}", at="not-a-timestamp")), "changes")
        # A hold whose edit time is earlier than its post time keeps its place after an approval posted in between.
        back_hold = dict(OKC[0], body=f"REVIEW: CHANGES {SHA}", created_at="2026-12-24T03:00:00Z", updated_at="2026-12-24T01:00:00Z")
        mid_ok = dict(OKC[0], created_at="2026-12-24T02:00:00Z", updated_at="2026-12-24T02:00:00Z")
        self.assertEqual(state([back_hold, mid_ok]), "changes", "a backward edit time must not move a hold before an approval")
        self.assertEqual(state([dict(back_hold, created_at="not-a-timestamp"), mid_ok]), "changes", "unreadable post time keeps the hold last")

    def test_codex_state_timestamps_compare_utc_and_fail_closed(self):
        import json as _j
        def bot(unresolved, when):
            st = {"code_review": {"commit_sha": SHA, "has_any_findings": unresolved,
                                  "has_unresolved_findings": unresolved, "status": "completed"},
                  "security_review": {"commit_sha": None, "has_any_findings": None,
                                      "has_unresolved_findings": None, "status": None}}
            return {"body": f"<!-- codex-review-state:v1 {_j.dumps(st)} -->",
                    "author_association": "NONE",
                    "user": {"login": "chatgpt-codex-connector[bot]", "type": "Bot"},
                    "updated_at": when}
        self.assertFalse(aam.codex_clean_for_head([bot(False, "2026-12-21T18:00:00+08:00"), bot(True, "2026-12-21T10:30:00Z")], SHA))
        self.assertFalse(aam.codex_clean_for_head([bot(True, "2026-12-21T10:00:00.500Z"), bot(False, "2026-12-21T10:00:00Z")], SHA))
        self.assertFalse(aam.codex_clean_for_head([bot(False, "2026-12-21T10:00:00Z"), bot(False, "not-a-timestamp")], SHA))

    def test_paged_refuses_silent_truncation_except_files(self):
        full = [{"id": i} for i in range(100)]
        with mock.patch.object(aam, "_call", return_value=full):
            with self.assertRaisesRegex(RuntimeError, "pagination limit reached"):
                aam._paged("/repos/o/r/issues/1/comments", "tok")
            self.assertEqual(len(aam._paged("/repos/o/r/pulls/1/files", "tok")), 3000)

    def test_a_dropped_approval_still_counts_as_a_review_round(self):
        """Dropping an edited or wrong-commit approval takes away the approval, never a round of the review cap.

        Otherwise a third round falls back to two and a low-risk PR merges new code with no approval of its head."""
        a, b = "a" * 40, "b" * 40
        at = lambda body, t, u=None: dict(comment(body), created_at=t, updated_at=u or t)  # noqa: E731
        hold = at(f"REVIEW: CHANGES {a}", "2026-12-24T01:00:00Z")
        approve = at(f"REVIEW: APPROVE {b}", "2026-12-24T02:00:00Z")
        edited = at(f"REVIEW: APPROVE {b}", "2026-12-24T03:00:00Z", "2026-12-24T03:05:00Z")
        other_commit = {"state": "COMMENTED", "body": f"REVIEW: APPROVE {b}", "commit_id": a,
                        "submitted_at": "2026-12-24T03:00:00Z", "author_association": "COLLABORATOR",
                        "user": {"login": "reviewer-two", "type": "User"}}
        cap = ("skip", "review cap: new code after round 2 needs an independent REVIEW: APPROVE of the exact head")
        for label, comments, reviews in (("edited approval", [hold, approve, edited], []),
                                         ("formal review on another commit", [hold, approve], [other_commit])):
            with self.subTest(label):
                merged = aam.with_formal_reviews(comments, reviews)
                self.assertEqual(aam.review_rounds(merged, reviews), 3)
                self.assertEqual(aam.decide(pr(), ["docs/x.md"], merged, GREEN, {}), cap)
                self.assertEqual(aam.review_state(merged, [b], "BigSimmo", None), "approved",
                                 "the unedited approval of b still counts")
                self.assertEqual(aam.review_state(merged, [SHA], "BigSimmo", None), "none",
                                 "the dropped approval still does not approve")
        # A formal "Approve" with no verdict line is still not a round, and a blanked review keeps no approval.
        self.assertEqual(aam.review_rounds(aam.with_formal_reviews([], [dict(other_commit, body="")]), []), 0)
        self.assertNotIn("APPROVE", aam.with_formal_reviews([], [other_commit])[0]["body"])

    def test_the_reviews_only_app_is_trusted_by_account_number(self):
        def by(**user):
            return {"body": f"REVIEW: APPROVE {SHA}\nREVIEWER: agent-two", "author_association": "NONE",
                    "user": {"login": "bigsimmo-reviewer[bot]", "type": "Bot", "id": 4242, **user}}
        self.assertFalse(aam.trusted_commenter(by()), "the right name with another number")
        self.assertTrue(aam.trusted_commenter(by(id=371360510)))
        self.assertFalse(aam.trusted_commenter(by(id=None)))
        with mock.patch.dict(aam.REVIEW_APP, {"id": 4242}):
            self.assertEqual(aam.review_state([by()], SHA, "BigSimmo", "agent-one"), "approved")
            self.assertEqual(aam.review_state([by()], SHA, "BigSimmo", "agent-two"), "none", "the author's own agent")
            self.assertEqual(aam.review_state([by()], SHA, "BigSimmo", None), "none", "no author declared")
            for bad in (by(id=4243), by(type="User"), dict(by(id=7), author_association="CONTRIBUTOR")):
                self.assertFalse(aam.trusted_commenter(bad))

    def _repo(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                                   "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

        def save(**files):
            for name, changes in files.items():
                (root / f"{name}.py").write_text("".join(f"{changes.get(i, f'line {i}')}\n" for i in range(30)), encoding="utf-8")
            git("add", "-A")
            git("commit", "-qm", "x")
            return git("rev-parse", "HEAD")
        git("init", "-q", "-b", "main")
        git("config", "uploadpack.allowAnySHA1InWant", "true")
        return root, git, save

    def test_a_clean_base_update_keeps_the_approval_and_a_hand_edit_does_not(self):
        root, git, save = self._repo()
        save(a={}, b={})
        git("checkout", "-qb", "pr")
        reviewed = save(a={25: "fixed"})
        git("checkout", "-q", "main")
        base = save(a={1: "new\nlines"}, b={3: "base"})
        git("checkout", "-q", "pr")
        git("merge", "-q", "--no-edit", "main")
        clean = git("rev-parse", "HEAD")
        go = lambda head, keep=(): aam.clean_merge_heads("o/r", "", base, head, ["d" * 40, reviewed], list(keep), url=str(root))[0]  # noqa: E731
        self.assertEqual(go(clean), [reviewed])
        self.assertEqual(go(clean, ["a.py"]), [], "a protected file must be byte-for-byte the same")
        self.assertEqual(aam.clean_merge_heads("o/r", "", "main", clean, [reviewed], ["a.py"], url=str(root)), ([], [reviewed]))
        self.assertEqual(go(save(c={})), [], "a commit after the merge")
        git("reset", "-q", "--hard", clean)
        save(a={1: "new\nlines", 25: "fixed", 29: "slipped in"})
        git("commit", "-q", "--amend", "--no-edit")
        self.assertEqual(go(git("rev-parse", "HEAD")), [], "an edit hidden in the merge")
        with self.assertRaises(subprocess.SubprocessError):
            aam.clean_merge_heads("o/r", "", "e" * 40, clean, [reviewed], [], url=str(root))

    def test_a_merge_with_a_conflict_needs_a_fresh_verdict(self):
        root, git, save = self._repo()
        save(a={})
        git("checkout", "-qb", "pr")
        reviewed = save(a={5: "mine"})
        git("checkout", "-q", "main")
        base = save(a={5: "theirs"})
        git("checkout", "-q", "pr")
        git("merge", "-q", "--no-edit", "-X", "ours", "main")
        self.assertEqual(aam.clean_merge_heads("o/r", "", base, git("rev-parse", "HEAD"), [reviewed], [], url=str(root)), ([], []))

    def test_history_that_would_undo_base_work_is_refused(self):
        root, git, save = self._repo()
        good = save(a={}, b={}, c={})
        save(a={1: "weak"})
        git("checkout", "-qb", "pr")
        reviewed = save(b={25: "fixed"})
        files = git("rev-parse", "HEAD^{tree}")
        git("checkout", "-q", "main")
        start = save(a={})
        go = lambda head: aam.clean_merge_heads("o/r", "", "main", head, [reviewed], [], url=str(root))[0]  # noqa: E731
        self.assertEqual(go(git("commit-tree", files, "-p", good, "-m", "x")), [], "moved to an older start")
        git("checkout", "-qb", "one", start)
        one = save(a={9: "one"})
        git("checkout", "-qb", "two", start)
        two = save(c={9: "two"})
        git("checkout", "-q", "main")
        git("merge", "-q", "--no-ff", "--no-edit", "one")
        git("merge", "-q", "--no-ff", "--no-edit", "two")
        git("checkout", "-q", "pr")
        git("merge", "-q", "--no-edit", one)
        self.assertEqual(go(git("rev-parse", "HEAD")), [reviewed])
        git("merge", "-q", "--no-edit", "-s", "ours", two)
        head = git("rev-parse", "HEAD")
        self.assertEqual(aam.clean_merge_heads("o/r", "", "main", head, [reviewed], [], url=str(root)), ([], [reviewed]),
                         "two common points: no approval carries over, and a hold still blocks")
        git("reset", "-q", "--hard", "HEAD^")
        git("merge", "-q", "--no-edit", "-s", "ours", "main")
        self.assertEqual(go(git("rev-parse", "HEAD")), [], "the base branch taken in name only")

    def test_a_base_that_later_drops_the_same_edit_needs_a_fresh_verdict(self):
        root, git, save = self._repo()
        save(a={}, b={})
        git("checkout", "-qb", "pr")
        reviewed = save(a={5: "check"}, b={5: "feature"})
        git("checkout", "-q", "main")
        save(a={5: "check"})
        git("checkout", "-q", "pr")
        git("merge", "-q", "--no-edit", "main")
        head = git("rev-parse", "HEAD")
        go = lambda: aam.clean_merge_heads("o/r", "", "main", head, [reviewed], [], url=str(root))  # noqa: E731
        self.assertEqual(go(), ([reviewed], []))
        git("checkout", "-q", "main")
        save(a={})
        self.assertEqual(go(), ([], [reviewed]))

    def test_a_git_failure_never_drops_a_hold(self):
        api = pr(base={"repo": REPO, "sha": "c" * 40})
        def paged(path, token, key=None):
            return ([self.verdict("CHANGES", self.B)] if path.endswith("/comments") else
                    [{"sha": self.B}, {"sha": SHA}] if path.endswith("/commits") else
                    [{"filename": "tools/a.py"}] if path.endswith("/files") else GREEN if key else [])
        with mock.patch.object(aam, "_call", lambda m, path, *a: {} if path.endswith("/status") else api if "/pulls/" in path else {"files": []}), \
                mock.patch.object(aam, "_paged", paged), \
                mock.patch.object(aam, "compare_heads", return_value=([], [self.B])), \
                mock.patch.object(aam, "clean_merge_heads", side_effect=subprocess.TimeoutExpired("git", 1)), \
                mock.patch.object(aam, "decide", return_value=("skip", "x")) as decide:
            aam.process("o/r", 9, "t", True)
        self.assertEqual(decide.call_args.args[8:10], ([], [self.B]))

    def test_process_uses_a_proven_clean_merge_and_holds_on_failure(self):
        api = pr(base={"repo": REPO, "sha": "c" * 40})
        def run(verdict, merged):
            def paged(path, token, key=None):
                return ([self.verdict(verdict, self.B)] if path.endswith("/comments") else
                        [{"sha": self.B}, {"sha": SHA}] if path.endswith("/commits") else
                        [{"filename": "tools/a.py"}] if path.endswith("/files") else GREEN if key else [])
            def call(method, path, token, body=None):
                if "/compare/" in path:
                    raise ValueError("boom")
                return {} if path.endswith("/status") else api
            with mock.patch.object(aam, "_call", call), mock.patch.object(aam, "_paged", paged), \
                    mock.patch.object(aam, "clean_merge_heads", side_effect=merged), \
                    mock.patch.object(aam, "decide", return_value=("skip", "x")) as decide:
                aam.process("o/r", 9, "t", True)
            args = decide.call_args.args
            return args[5], args[9]
        for verdict in ("APPROVE", "CHANGES"):
            self.assertEqual(run(verdict, [([self.B], [])]), ([self.B], []))
            self.assertEqual(run(verdict, [([], [self.B])]), ([], [self.B]))
            self.assertEqual(run(verdict, OSError("no git")), ([], [self.B]))

    def test_a_refused_merge_is_held_and_the_scan_goes_on(self):
        def run(code, refuse=("PUT",)):
            tried = []
            def call(method, path, token, body=None):
                if method in refuse and not (method == "PUT" and "/pulls/2/" in path):
                    tried.append(path)
                    raise urllib.error.HTTPError(path, code, "refused", {}, None)
                if method == "POST":
                    return {"id": 9}
                return {"files": []} if "/compare/" in path else {} if path.endswith("/status") else pr()
            def paged(path, token, key=None):
                if path.endswith("state=open"):
                    return [{"number": 1, "head": {"sha": SHA}}, {"number": 2, "head": {"sha": SHA}}]
                return [{"filename": "a.py"}] if path.endswith("/files") else []
            with tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r",
                                                   "GITHUB_STEP_SUMMARY": str(Path(tmp) / "s")}), \
                    mock.patch.object(aam, "_call", call), mock.patch.object(aam, "_paged", paged), \
                    mock.patch.object(aam, "decide", return_value=("merge", "REVIEW: APPROVE")), \
                    mock.patch.object(aam, "record_pr_decision") as record:
                status = aam.main(["--scan"])
                summary = Path(tmp, "s").read_text(encoding="utf-8") if Path(tmp, "s").exists() else ""
            self.assertEqual([c.kwargs["number"] for c in record.call_args_list], [2] if status == 0 else [],
                             "a refused merge is never recorded as merged")
            return status, len(tried), summary.count("held")
        self.assertEqual(run(405), (0, 1, 1))
        self.assertEqual(run(403), (1, 1, 0))
        self.assertEqual(run(409), (1, 1, 0))
        self.assertEqual(run(405, refuse=("GET",)), (1, 1, 0))

    def test_a_lasting_refusal_is_loud_once_a_day_per_head(self):
        start = datetime.datetime(2026, 12, 24, tzinfo=datetime.timezone.utc)
        bot = {"login": "github-actions[bot]", "type": "Bot"}
        comments, writes, clock = {1: [], 2: []}, [], {}
        raw = "@josh Merge commits\n<b>are</b> `not` allowed. " + "x" * 400
        def call(method, path, token, body=None):
            number = int(path.split("/")[5]) if path.split("/")[5].isdigit() else 1
            if method == "PUT":
                if number in clock["refused"]:
                    raise urllib.error.HTTPError(path, 405, "x", {}, io.BytesIO(json.dumps({"message": raw}).encode()))
                return {}
            if method == "POST":
                writes.append(method)
                comments[number].append({"id": number, "user": bot, "author_association": "NONE", "body": body["body"],
                                         "created_at": clock["now"].isoformat()})
                return comments[number][-1]
            if method == "PATCH":
                writes.append(method)
                comments[int(path.rsplit("/", 1)[1])][-1]["body"] = body["body"]
                return {}
            if "/compare/" in path:
                return {"files": []}
            return {} if path.endswith("/status") else pr(head={**pr()["head"], "sha": clock["head"]})
        def paged(path, token, key=None):
            if path.endswith("state=open"):
                return [{"number": n, "head": {"sha": clock["head"]}} for n in (1, 2)]
            if path.endswith("/comments"):
                return list(comments[int(path.split("/")[5])])
            return [{"filename": "a.py"}] if path.endswith("/files") else []
        def run(hours, *argv, refused=(1,), head=SHA):
            clock.update(now=start + datetime.timedelta(hours=hours), refused=refused, head=head)
            writes.clear()
            with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "GITHUB_STEP_SUMMARY": ""}), \
                    mock.patch.object(aam, "_call", call), mock.patch.object(aam, "_paged", paged), \
                    mock.patch.object(aam, "_now", lambda: clock["now"]), \
                    mock.patch.object(aam, "decide", return_value=("merge", "REVIEW: APPROVE")), \
                    mock.patch.object(aam, "record_pr_decision"):
                return aam.main(list(argv) or ["--scan"]), list(writes)
        self.assertEqual(run(0), (0, ["POST"]), "first refusal: one comment, green")
        body = comments[1][0]["body"]
        self.assertIn("josh Merge commits b are /b not allowed. xxx", body)
        self.assertNotIn("@", body)
        self.assertLess(len(body), 500)
        self.assertEqual(run(1.9), (0, []))
        self.assertEqual(run(2), (1, ["PATCH"]), "still refused after two hours: loud")
        self.assertEqual(run(2.25), (0, []), "not again fifteen minutes later")
        self.assertEqual(run(3, "--pr", "1"), (0, []), "the limit holds across run types")
        self.assertEqual(run(25.9), (0, []))
        self.assertEqual(run(26), (1, ["PATCH"]), "loud again a day later")
        self.assertEqual(len(comments[1]), 1)
        self.assertEqual(run(27, head="b" * 40), (0, ["POST"]), "a new head starts again")
        # A marker from a stranger is not a record: the workflow writes its own.
        comments[1] = [{**comments[1][0], "user": {"login": "x", "type": "User"}}]
        self.assertEqual(run(28), (0, ["POST"]))
        # Everything refused in a scan looks like a settings fault: loud at once, then once a day.
        comments.update({1: [], 2: []})
        self.assertEqual(run(0, "--pr", "1", refused=(1, 2)), (0, ["POST"]), "one PR alone proves nothing about the rest")
        self.assertEqual(run(0.25, refused=(1, 2)), (1, ["POST", "PATCH", "PATCH"]))
        self.assertEqual(run(0.5, refused=(1, 2)), (0, []))
        self.assertEqual(run(24.25, refused=(1, 2)), (1, ["PATCH", "PATCH"]))


class EmergencyStop(unittest.TestCase):
    def test_a_stop_that_comes_during_a_scan_holds_the_next_merge(self):
        merged = []
        def call(method, path, token, body=None):
            if method == "PUT":
                merged.append(path)
            return {"files": []} if "/compare/" in path else {} if method == "PUT" or path.endswith("/status") else pr()
        def paged(path, token, key=None):
            if path.endswith("state=open"):
                return [{"number": n, "head": {"sha": SHA}} for n in (1, 2, 3)]
            return [{"filename": "a.py"}] if path.endswith("/files") else []
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "GITHUB_STEP_SUMMARY": ""}), \
                mock.patch.object(aam, "_call", call), mock.patch.object(aam, "_paged", paged), \
                mock.patch.object(aam, "stop_holds", side_effect=[False, True, True]), \
                mock.patch.object(aam, "decide", return_value=("merge", "REVIEW: APPROVE")), \
                mock.patch.object(aam, "record_pr_decision"):
            self.assertEqual(aam.main(["--scan"]), 0)
        self.assertEqual(merged, ["/repos/o/r/pulls/1/merge"])

    def test_only_a_clear_stop_page_lets_a_merge_through(self):
        for answer, holds in ((0, False), (10, True), (3, True), (OSError("no node"), True), (subprocess.TimeoutExpired("node", 30), True)):
            got = {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": mock.Mock(returncode=answer)}
            with mock.patch.object(subprocess, "run", **got):
                self.assertIs(STOP_HOLDS(), holds)


STOP_HOLDS = aam.stop_holds


def setUpModule():
    aam.stop_holds = lambda: False  # no test reads the real stop page


if __name__ == "__main__":
    unittest.main()
