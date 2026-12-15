import json
import unittest

from compare import base_prefix_intact, compare_target, git_show_environment, read_snapshot, same_record


def record(row_id, summary, status="verified", supersedes_id=None):
    return {
        "id": row_id,
        "summary": summary,
        "status": status,
        "supersedes_id": supersedes_id,
    }


class ComparisonTests(unittest.TestCase):
    def test_prefix_order_and_insertions(self):
        a, b, c = [record(key, key) for key in "abc"]
        base = {"a": a, "b": b}
        self.assertTrue(base_prefix_intact(base, {**base, "c": c}))
        self.assertFalse(base_prefix_intact(base, {"b": b, "a": a}))
        self.assertFalse(base_prefix_intact(base, {"a": a, "c": c, "b": b}))
        self.assertFalse(base_prefix_intact(base, {"a": a}))

    def test_comparison(self):
        base = {
            "baseline_change": record("baseline_change", "Publish November metrics"),
            "baseline_missing": record("baseline_missing", "Baseline entry"),
        }
        additions = {
            "exact": record("exact", "Audit the calendar"),
            "collision": record("collision", "Repair Friday sync"),
            "missing": record("missing", "Regenerate December lookup tables", "applied"),
            "rekeyed": record("rekeyed", "Rebuild REPORT archive"),
            "similar": record("similar", "Refresh service inventory for staging 2026",
                              supersedes_id="rekeyed"),
        }
        target = {
            "baseline_change": record("baseline_change", "Publish November statistics"),
            "exact": additions["exact"],
            "collision": record("collision", "Prepare catering order"),
            "other": record("other", "rebuild report archive!", supersedes_id="missing"),
            "near": record("near", "Refresh service inventory for staging 2025",
                           supersedes_id="already_present"),
        }
        result = compare_target(base, {**base, **additions}, additions, target)
        self.assertEqual(result["additions_exact_duplicates"], 1)
        self.assertEqual(result["additions_id_collisions"], 1)
        self.assertEqual(result["additions_missing"], 3)
        self.assertEqual(result["base_missing"], 1)
        self.assertEqual(result["base_modified"], 1)
        self.assertEqual(result["missing_superseded_in_target"], 1)
        self.assertEqual(result["missing_superseded_only_in_rescue"], 1)
        self.assertEqual(result["missing_applied"], 1)
        self.assertEqual(result["missing_verified"], 2)
        self.assertEqual(result["target_only_ids"], 2)
        self.assertEqual(result["overlap_target_additions"], {
            "exact_summary": 1, "similar_summary_80": 1,
            "summary_match_with_identical_metadata": 0,
        })

    def test_different_id_and_summary_can_have_identical_metadata(self):
        original = {"old": record("old", "Publish staging inventory for release 2025")}
        rescued = {"new": record("new", "Publish staging inventory for release 2026")}
        result = compare_target(original, {**original, **rescued}, rescued, original)
        self.assertEqual(result["overlap_all_target"]["summary_match_with_identical_metadata"], 1)
        self.assertEqual(result["overlap_target_additions"]["summary_match_with_identical_metadata"], 0)

    def test_repeated_id_is_counted(self):
        one = json.dumps(record("a", "First entry"))
        two = json.dumps(record("a", "Conflicting entry"))
        rows, duplicate_rows = read_snapshot(f"{one}\r\n\r\n{two}".encode("utf-8-sig"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(duplicate_rows, 1)

    def test_invalid_line_does_not_expose_content(self):
        for line in (
            b"do not echo me",
            b'{"id":"first","id":"second","summary":"duplicate field"}',
            b'{"id":"a","summary":"invalid constant","flag":NaN}',
        ):
            with self.subTest(line=line):
                with self.assertRaisesRegex(ValueError, "^Malformed JSON on line 1$"):
                    read_snapshot(line)

    def test_equality_preserves_json_types_and_ignores_key_order(self):
        self.assertTrue(same_record({"a": True, "b": 2}, {"b": 2, "a": True}))
        self.assertFalse(same_record({"a": True}, {"a": 1}))

    def test_git_orphan_config_recovery_is_scoped_to_child(self):
        config = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_VALUE_0": "unused", "KEEP": "1"}
        self.assertEqual(git_show_environment(config), {"KEEP": "1", "GIT_NO_LAZY_FETCH": "1"})
        self.assertEqual(config["GIT_CONFIG_COUNT"], "2")
        self.assertIn("GIT_CONFIG_VALUE_0", config)

    def test_partial_git_config_is_rejected_and_complete_config_survives(self):
        complete = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.quotePath",
                    "GIT_CONFIG_VALUE_0": ""}
        self.assertEqual(git_show_environment(complete), {**complete, "GIT_NO_LAZY_FETCH": "1"})
        with self.assertRaisesRegex(ValueError, "^Incomplete inherited Git configuration$"):
            git_show_environment({**complete, "GIT_CONFIG_COUNT": "2"})


if __name__ == "__main__":
    unittest.main()
