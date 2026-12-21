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


AGENTS = "bigsimmo-agents[bot]"
REVIEWER_APP = "bigsimmo-reviewer[bot]"


def app(body, login=REVIEWER_APP, **kw):
    """A comment or review from a bot account (the reviewer App by default)."""
    return {**comment(body, "NONE", login), "user": {"login": login, "type": "Bot"}, **kw}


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
        own = lambda body: [app(body)]
        p = pr(user={"login": AGENTS}, body="AUTHOR-AGENT: codex")
        d = lambda c: aam.decide(p, ["docs/a.md"], c, GREEN, {})[0]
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
        # A REVIEWER line with free text after the name declares nothing, and does not block either.
        self.assertIsNone(aam.declared_reviewer("REVIEWER: claude-duet (independent; did not author this PR)"))
        self.assertEqual(d([comment(f"REVIEW: APPROVE {SHA}\nREVIEWER: claude-duet (independent)",
                                    login="second-reviewer")]), "merge")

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
        # On the reviewer App, the reviewer is login plus REVIEWER name: only the same name clears its own CHANGES.
        p = pr(user={"login": AGENTS}, body="AUTHOR-AGENT: codex")
        own = lambda body: app(body)
        ch = own(f"REVIEW: CHANGES {SHA}\nREVIEWER: claude")
        self.assertEqual(d([ch, own(f"REVIEW: APPROVE {SHA}\nREVIEWER: claude")], p)[0], "merge")
        self.assertEqual(d([ch, own(f"REVIEW: APPROVE {SHA}\nREVIEWER: gemini")], p)[0], "skip")
        self.assertEqual(d([ch, own(f"REVIEW: APPROVE {SHA}")], p)[0], "skip")
        # CHANGES and APPROVE for the head in one comment: CHANGES wins.
        self.assertEqual(d([comment(f"REVIEW: APPROVE {SHA}\nREVIEW: CHANGES {SHA}")])[0], "skip")
        # A conditional approval is a hold: it replaces the same reviewer's earlier clean approval.
        self.assertEqual(d([approve, comment(f"REVIEW: APPROVE {SHA} once CI is green")])[0], "skip")
        # Round 2, finding 1: an ignored self-approval never overwrites a CHANGES with the same key.
        p2 = pr(user={"login": AGENTS}, body="AUTHOR-AGENT: author-agent")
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
        """JOSA-935 / JOSA-1556: an approval counts only from a different GitHub login than the PR author."""
        d = lambda p, c: aam.decide(p, ["docs/a.md"], c, GREEN, {})[0]
        approve = f"REVIEW: APPROVE {SHA}"
        by_agents = pr(user={"login": AGENTS}, body="AUTHOR-AGENT: codex")
        # The same login never counts, whatever REVIEWER name it declares (this used to merge on the shared login).
        for body in (approve, approve + "\nREVIEWER: claude", approve + "\nREVIEWER: codex"):
            self.assertEqual(d(pr(body="AUTHOR-AGENT: codex"), [comment(body, login="BigSimmo")]), "skip", body)
            self.assertEqual(d(pr(body="AUTHOR-AGENT: codex"), [comment(body, login="bigsimmo")]), "skip", body)
            self.assertEqual(d(by_agents, [app(body, login=AGENTS)]), "skip", body)
        # A reviewer literally named "approve" on the author's own login does not count.
        self.assertEqual(d(pr(), [comment(approve + "\nREVIEWER: approve", login="BigSimmo")]), "skip")
        self.assertEqual(d(pr(user={"login": "approve"}), [comment(approve, login="approve")]), "skip")
        # A different login counts without declarations, for a person...
        self.assertEqual(d(pr(), [comment(approve, login="second-reviewer")]), "merge")
        # ...and for the reviewer App, which must also name a different reviewer agent than the PR's author agent.
        self.assertEqual(d(by_agents, [app(approve + "\nREVIEWER: claude")]), "merge")
        for who in ("", "REVIEWER: codex", "REVIEWER: Codex", "REVIEWER: approve"):
            self.assertEqual(d(by_agents, [app(approve + "\n" + who)]), "skip", who)
        for body in ("", None, "AUTHOR-AGENT:\ncodex"):
            self.assertEqual(d(pr(user={"login": AGENTS}, body=body), [app(approve + "\nREVIEWER: claude")]), "skip", body)
        # The App cannot approve its own PR; other bots never count, even with a trusted association.
        self.assertEqual(d(pr(user={"login": REVIEWER_APP}), [app(approve + "\nREVIEWER: claude")]), "skip")
        for other in (AGENTS, "github-actions[bot]", "cubic-dev-ai[bot]"):
            self.assertEqual(d(pr(), [app(approve, login=other, author_association="COLLABORATOR")]), "skip", other)
        # A person cannot pass as the App by name alone.
        self.assertEqual(d(by_agents, [comment(approve + "\nREVIEWER: claude", "NONE", REVIEWER_APP)]), "skip")
        # PR reviews: on the current head, not dismissed or pending; CHANGES_REQUESTED blocks.
        r = lambda **kw: app(approve + "\nREVIEWER: claude", **kw)
        self.assertEqual(d(by_agents, [r(state="COMMENTED", commit_id=SHA)]), "merge")
        self.assertEqual(d(by_agents, [r(state="APPROVED", commit_id="e" * 40)]), "skip")
        for state in ("DISMISSED", "PENDING"):
            self.assertEqual(d(by_agents, [r(state=state, commit_id=SHA)]), "skip", state)
        self.assertEqual(d(by_agents, [app("needs work", state="CHANGES_REQUESTED", commit_id=SHA), r()]), "skip")
        self.assertEqual(d(by_agents, [app("needs work", state="CHANGES_REQUESTED", commit_id="e" * 40), r()]), "merge")
        self.assertEqual(d(by_agents, [app("needs work", state="CHANGES_REQUESTED", commit_id=SHA),
                                       app("ok", state="DISMISSED", commit_id=SHA), r()]), "skip")
        # Author unknown: fail closed.
        self.assertEqual(d(pr(user=None), [app(approve + "\nREVIEWER: claude")]), "skip")

    def test_comments_and_reviews_are_ordered_by_time(self):
        """Codex P1 on #746: a PR review and an issue comment from one reviewer are judged oldest first."""
        by_agents = pr(user={"login": AGENTS}, body="AUTHOR-AGENT: codex")
        approve_body = f"REVIEW: APPROVE {SHA}\nREVIEWER: claude"
        changes_body = f"REVIEW: CHANGES {SHA}\nREVIEWER: claude"
        review = app(approve_body, state="COMMENTED", commit_id=SHA, submitted_at="2026-12-21T01:00:00Z")
        hold = app(changes_body, created_at="2026-12-21T02:00:00Z")
        d = lambda items: aam.decide(by_agents, ["docs/a.md"], items, GREEN, {})[0]
        # API order is comments then reviews, which is the wrong way round here: the later CHANGES comment must win.
        self.assertEqual(d(aam.chronological([hold], [review])), "skip")
        self.assertEqual(d([hold, review]), "merge")  # what plain concatenation used to give: stale approval wins
        # Reverse: CHANGES first, then a later approving review from the same reviewer clears it.
        hold_early = app(changes_body, created_at="2026-12-21T00:30:00Z")
        self.assertEqual(d(aam.chronological([hold_early], [review])), "merge")
        # Mixed list is sorted by time whichever kind comes first, and ties keep comments before reviews.
        later_review = app(changes_body, state="COMMENTED", commit_id=SHA, submitted_at="2026-12-21T03:00:00Z")
        approve_c = app(approve_body, created_at="2026-12-21T02:30:00Z")
        self.assertEqual(d(aam.chronological([approve_c], [later_review])), "skip")
        order = aam.chronological([approve_c, hold], [review, later_review])
        self.assertEqual([o["body"] for o in order], [approve_body, changes_body, approve_body, changes_body])


if __name__ == "__main__":
    unittest.main()
