"""Canonical tag mapping and dry-run hygiene never delete spaces."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
from supermemory_container_tags import canonical_tag, classify  # noqa: E402

SCRIPT = ROOT / "scripts" / "supermemory_space_hygiene.py"


class TagMappingTests(unittest.TestCase):
    def test_worktree_josa_space_maps_to_estate_ops(self):
        info = classify("repo_josa_722_tmp__0123456789abcdef")
        self.assertEqual(info["kind"], "ephemeral")
        self.assertEqual(info["canonical"], "codex_continuity")
        self.assertEqual(
            classify("repo_josa_722_ai_rules__0123456789abcdef")["canonical"],
            "repo_ai_rules",
        )

    def test_scratch_and_probe_and_canary_are_ephemeral(self):
        for tag in (
            "repo_scratch__aaaaaaaaaaaaaaaa",
            "repo_approval_probe__bbbbbbbbbbbbbbbb",
            "josa885_canary",
        ):
            self.assertEqual(classify(tag)["kind"], "ephemeral", tag)

    def test_isolated_projects_stay_separate(self):
        self.assertEqual(canonical_tag("psychsift_engineering"), "psychsift_engineering")
        self.assertEqual(canonical_tag("wardflow_design"), "wardflow_design")
        self.assertEqual(canonical_tag("caring_contacts_engineering"), "caring_contacts_engineering")
        self.assertEqual(
            classify("repo_psychsift__cccccccccccccccc")["canonical"],
            "psychsift_engineering",
        )
        self.assertEqual(
            classify("repo_ward_flow__dddddddddddddddd")["canonical"],
            "wardflow_design",
        )
        self.assertEqual(
            classify("repo_caring_contacts__eeeeeeeeeeeeeeee")["canonical"],
            "caring_contacts_engineering",
        )

    def test_ai_rules_generated_tag_drops_hash(self):
        self.assertEqual(canonical_tag("repo_ai_rules__ffffffffffffffff"), "repo_ai_rules")

    def test_josa_worktree_of_isolated_project_stays_isolated(self):
        self.assertEqual(
            classify("repo_josa_722_psychsift__0123456789abcdef")["canonical"],
            "psychsift_engineering",
        )
        self.assertEqual(
            classify("repo_josa_722_ward_flow__0123456789abcdef")["canonical"],
            "wardflow_design",
        )
        self.assertEqual(
            classify("repo_josa_722_caring_contacts__0123456789abcdef")["canonical"],
            "caring_contacts_engineering",
        )

    def test_uuid_worktree_keeps_isolated_project(self):
        self.assertEqual(
            classify("repo_psychsift_12345678-1234-1234-1234-123456789abc__0123456789abcdef")[
                "canonical"
            ],
            "psychsift_engineering",
        )

    def test_clinical_communication_and_wa_health_worktrees_stay_isolated(self):
        cases = {
            "repo_josa_722_clinical_notes__ffffffffffffffff": "clinical_notes",
            "repo_josa_722_wa_health__ffffffffffffffff": "wa_health",
            "repo_josa_722_communication__ffffffffffffffff": "communication_engineering",
            "repo_josa_722_healthwa_documents__ffffffffffffffff": "healthwa_documents",
            "repo_clinical_notes_12345678-1234-1234-1234-123456789abc__0123456789abcdef": "clinical_notes",
            "repo_communication_12345678-1234-1234-1234-123456789abc__0123456789abcdef": "communication_engineering",
            "repo_wa_health_12345678-1234-1234-1234-123456789abc__0123456789abcdef": "wa_health",
        }
        for tag, canonical in cases.items():
            info = classify(tag)
            self.assertEqual(info["canonical"], canonical, tag)
            self.assertNotEqual(info["kind"], "ephemeral", tag)
            self.assertNotEqual(info["canonical"], "codex_continuity", tag)

    def test_unknown_and_sensitive_names_stay_isolated(self):
        unknown = classify("repo_josa_722_mystery_project__0123456789abcdef")
        self.assertNotEqual(unknown["canonical"], "codex_continuity")
        self.assertNotEqual(unknown["kind"], "ephemeral")
        sensitive = classify("repo_josa_722_patient_notes__0123456789abcdef")
        self.assertEqual(sensitive["kind"], "generated_isolated")
        self.assertNotEqual(sensitive["canonical"], "codex_continuity")
        self.assertNotEqual(
            classify("repo_database_tools__0123456789abcdef")["canonical"],
            "psychsift_engineering",
        )


class DryRunTests(unittest.TestCase):
    def test_dry_run_lists_candidates_and_refuses_delete(self):
        inventory = [
            {"tag": "josh_preferences", "documentCount": 2, "extractedMemories": 2},
            {"tag": "repo_josa_722_tmp__0123456789abcdef", "documentCount": 1, "extractedMemories": 0},
            {"tag": "psychsift_engineering", "documentCount": 4, "extractedMemories": 3},
            {"tag": "repo_josa_722_clinical_notes__ffffffffffffffff", "documentCount": 2, "extractedMemories": 1},
            {"tag": "repo_josa_722_communication__ffffffffffffffff", "documentCount": 1, "extractedMemories": 1},
            {"tag": "repo_josa_722_wa_health__ffffffffffffffff", "documentCount": 1, "extractedMemories": 1},
        ]
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "spaces.json"
            path.write_text(json.dumps(inventory), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), "--inventory", str(path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertTrue(payload["dry_run"])
            self.assertFalse(payload["deletes_performed"])
            self.assertEqual(len(payload["prune_candidates_awaiting_josh"]), 1)
            prune_tags = {row["tag"] for row in payload["prune_candidates_awaiting_josh"]}
            self.assertEqual(prune_tags, {"repo_josa_722_tmp__0123456789abcdef"})
            self.assertEqual(len(payload["documents_with_zero_extracted_memories"]), 1)
        refused = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--inventory", str(SCRIPT), "--delete"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(refused.returncode, 2)
        self.assertIn("Refusing to delete", refused.stderr)


if __name__ == "__main__":
    unittest.main()
