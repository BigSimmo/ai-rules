"""Run with python -B tests/test_direct_approval_docs.py from the repo root."""
from pathlib import Path
import unittest


class DirectApprovalDocs(unittest.TestCase):
    def test_no_default_reviewer(self):
        for name in ("global-rules.md", "working-rules.md", "cursor-user-rules.txt",
                     "templates/pr-receipt.md", "skills/paperclip-handoff/SKILL.md",
                     "skills/adversarial-review/SKILL.md"):
            with self.subTest(name=name):
                content = Path(name).read_text(encoding="utf-8")
                self.assertNotRegex(content, r"(?i)independent commit approval|give every agent-assigned task an agent reviewer|including (?:approval of the exact commit|exact-commit approval)|required before an agent merge")
        self.assertIn("Do not add a reviewer", Path("skills/paperclip-handoff/SKILL.md").read_text(encoding="utf-8"))

    def test_staging_is_not_approval(self):
        text = Path("sync-cloud-rules.ps1").read_text(encoding="utf-8")
        prompt = text.split('$task = @"', 1)[1].split('\n"@', 1)[0]
        self.assertIn("Stage only in this job.", prompt)
        self.assertIn("Do not arm a guard or write a live file in this job.", prompt)
        self.assertIn("originating chat", prompt)
        self.assertIn("STAGED_SHA256", prompt)
        self.assertIn("Do not arm a guard", prompt)
        self.assertNotRegex(prompt, r"(?i)Claude chat|Claude app|send to .* for approval")
        handbook = Path("docs/AGENT-HANDBOOK.md").read_text(encoding="utf-8")
        self.assertNotIn("Josh answers only in his Claude", handbook)
        self.assertIn("originating chat", handbook)

    def test_child_brief(self):
        text = Path("skills/hermes/josh-ops/delegation/SKILL.md").read_text(encoding="utf-8")
        for part in ("every child brief", "Do not ask any agent for permission", "originating chat", "ESTOP"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()

