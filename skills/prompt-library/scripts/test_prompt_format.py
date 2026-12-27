"""Offline checks for the Prompt Vault Markdown examples and index card formats."""

from pathlib import Path
import json
import re
import unittest


SKILL = Path(__file__).resolve().parents[1]


class PromptFormatTests(unittest.TestCase):
    def test_template_keeps_copy_box_and_toggles_inside_one_example(self):
        guide = (SKILL / "references/notion-schema-and-format.md").read_text(encoding="utf-8")
        template = guide.split("### Exact Body Template\n", 1)[1]
        opening = re.search(r"^(`{3,})markdown$", template, re.MULTILINE)
        self.assertIsNotNone(opening)
        fence = opening.group(1)
        body = re.split(rf"^`{{{len(fence)},}} *$", template[opening.end():], maxsplit=1,
                        flags=re.MULTILINE)[0]
        self.assertIn("{{SANITIZED_PERFECTED_PROMPT_TEXT}}", body)
        self.assertEqual(body.count('<toggle color="gray">'), 3)
        self.assertIn("**Hermes JSON Mirror**", body)
        self.assertIn('```json\n{', body)

    def test_positive_case_is_synthetic_benign_and_authorisation_gated(self):
        suite = json.loads((SKILL / "evals/evals.json").read_text(encoding="utf-8"))
        case, = [item for item in suite["evals"] if item["id"] == 1]
        blob = " ".join([case["prompt"], case["expected_output"], *case["expectations"]])
        self.assertIn("{{MEETING_NOTES}}", case["prompt"])
        self.assertIn("{{MEETING_NOTES}}", case["expected_output"])
        self.assertIn("Australian English", blob)
        self.assertIn("zero-semicolons", blob)
        self.assertNotIn(";", blob)
        for excluded in ("psychiatric", "discharge summary", "patient", "umrn", "scgh",
                         "medicare", "api key", "fixture_key", "sk-"):
            self.assertNotIn(excluded, blob.lower())
        checks = " ".join(case["expectations"])
        self.assertIn("Category='Writing & Communication'", checks)
        self.assertIn("Pattern='Structured Output'", checks)
        self.assertIn("before creating a page", checks)
        self.assertIn("existing authorisation", checks)
        self.assertIn("skips the card", checks)

    def test_refusal_case_has_concrete_synthetic_inputs(self):
        suite = json.loads((SKILL / "evals/evals.json").read_text(encoding="utf-8"))
        case, = [item for item in suite["evals"] if item["id"] == 6]
        checks = " ".join(case["expectations"])
        for fixture in ("FIXTURE_NAME_QZ", "FIXTURE_ID_X9", "FIXTURE_KEY_Z8"):
            self.assertIn(fixture, case["prompt"])
            self.assertNotIn(fixture, case["expected_output"])
            self.assertNotIn(fixture, checks)
        self.assertIn("Does not echo", checks)
        self.assertIn("zero Notion and Supermemory writes", checks)

    def test_grounding_keeps_source_limits(self):
        rubric = (SKILL / "references/perfection-rubric.md").read_text(encoding="utf-8")
        rule = next(line for line in rubric.splitlines() if "RULES & GUARDRAILS" in line)
        for phrase in ("provided input only", "already authorised", "[Not provided]",
                       "Stricter domain limits still apply"):
            self.assertIn(phrase, rule)

    def test_copy_box_rule_is_consistent(self):
        for name in ("SKILL.md", "references/notion-schema-and-format.md"):
            guide = (SKILL / name).read_text(encoding="utf-8")
            self.assertIn("three backticks or one more than the longest backtick run", guide)
        workflow = (SKILL / "workflows/store-prompt.md").read_text(encoding="utf-8")
        self.assertIn("matching fences longer than any backtick run", workflow)

    def test_new_and_replacement_cards_start_with_current_date(self):
        guide = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        cards = re.findall(r"^[ \t]+`(YYYY-MM-DD\. .*?)`$", guide, re.MULTILINE)
        self.assertEqual(len(cards), 2)
        new, replacement = cards
        self.assertTrue(new.startswith("YYYY-MM-DD. Prompt: "))
        self.assertTrue(replacement.startswith("YYYY-MM-DD. Supersedes <previous ISO date> note. Prompt: "))
        self.assertEqual(replacement.split("Prompt: ", 1)[1], new.split("Prompt: ", 1)[1])


if __name__ == "__main__":
    unittest.main()
