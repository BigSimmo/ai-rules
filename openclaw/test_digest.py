import datetime as dt
import contextlib
import io
import json
import unittest
from unittest.mock import patch
import digest

NOW = dt.datetime(2026, 11, 10, tzinfo=dt.timezone.utc)

def fixture():
    checks = [{"databaseId": n, "status": status, "conclusion": conclusion, "completedAt": "2026-11-09T00:00:00Z", "detailsUrl": "https://example.invalid/check"} for n, (status, conclusion) in enumerate([("COMPLETED", "FAILURE"), ("IN_PROGRESS", None), ("COMPLETED", "SKIPPED"), ("COMPLETED", "CANCELLED"), ("COMPLETED", "NEUTRAL"), ("COMPLETED", "SUCCESS")], 1)]
    pr = {"number": 1, "url": "https://example.invalid/pr", "headRefOid": "synthetic-head", "updatedAt": "2026-11-01T00:00:00Z", "commits": {"nodes": [{"commit": {"oid": "synthetic-head", "statusCheckRollup": {"contexts": {"nodes": checks + checks[:1], "pageInfo": {"hasNextPage": True}}}}}]}}
    return {"BigSimmo/PsychSift": {"pulls": {"nodes": [pr, pr], "pageInfo": {"hasNextPage": True}}, "summaryIssues": [{"number": 2, "state": "OPEN", "updatedAt": "2026-11-09T00:00:00Z", "url": "https://example.invalid/issue"}]}, "BigSimmo/Communication": {"pulls": {"nodes": []}, "summaryIssues": [], "summaryError": "metadata_unavailable"}, "BigSimmo/caring-contacts": {"error": "metadata_unavailable"}}

class DigestTests(unittest.TestCase):
    def test_gh_uses_utf8_and_refuses_undecodable_metadata(self):
        with patch("digest.subprocess.run") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stdout = '{"label":"caf\u00e9"}'
            self.assertEqual(digest.gh(["api"]), ({"label": "caf\u00e9"}, None))
            self.assertEqual(runner.call_args.kwargs.get("encoding"), "utf-8")
        with patch("digest.subprocess.run", side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")):
            self.assertEqual(digest.gh(["api"]), (None, "metadata_unavailable"))

    def test_main_preserves_partial_report_and_marks_summary_failure(self):
        empty = {"pulls": {"nodes": []}, "summaryIssues": []}
        failed_summary = {**empty, "summaryError": "metadata_unavailable"}
        output = io.StringIO()
        with patch("sys.argv", ["digest.py", "--format", "json"]), patch("digest.read_repo", side_effect=[empty, failed_summary, empty]) as reader, contextlib.redirect_stdout(output):
            code = digest.main()
        self.assertEqual(code, 2)
        report = json.loads(output.getvalue())
        self.assertTrue(all(p["state"] == "observed" for p in report["projects"][:3]))
        self.assertEqual(report["projects"][1]["summaryState"], "unknown")
        self.assertEqual(report["projects"][0]["summaryState"], "observed")
        self.assertEqual(report["projects"][0]["pullRequests"], [])
        self.assertEqual(reader.call_count, 3)

    def test_main_complete_empty_metadata_succeeds(self):
        empty = {"pulls": {"nodes": []}, "summaryIssues": []}
        output = io.StringIO()
        with patch("sys.argv", ["digest.py", "--format", "json"]), patch("digest.read_repo", return_value=empty), contextlib.redirect_stdout(output):
            self.assertEqual(digest.main(), 0)
        report = json.loads(output.getvalue())
        self.assertTrue(all(p["summaryState"] == "observed" for p in report["projects"][:3]))
        self.assertEqual(report["projects"][3]["state"], "inaccessible")

    def test_fixture_states_bounds_and_deduplication(self):
        report = digest.summarize(fixture(), NOW)
        project = report["projects"][0]
        self.assertTrue(project["truncated"])
        self.assertEqual(len(project["pullRequests"]), 1)
        pr = project["pullRequests"][0]
        self.assertEqual(pr["states"], ["cancelled", "failure", "pending", "skipped", "success", "unknown"])
        self.assertEqual(len(pr["checks"]), 6)
        self.assertTrue(pr["stale"])
        self.assertTrue(pr["checksTruncated"])
        self.assertTrue(pr["headVerified"])
        self.assertFalse(project["summaryIssues"][0]["stale"])
        self.assertEqual(report["projects"][1]["summaryState"], "unknown")
        self.assertEqual(report["projects"][2]["state"], "unknown")
        self.assertEqual(report["projects"][3]["state"], "inaccessible")
        self.assertEqual(report, digest.summarize(fixture(), NOW))

    def test_head_mismatch_and_no_checks_are_unknown(self):
        raw = fixture()
        pr = raw["BigSimmo/PsychSift"]["pulls"]["nodes"][0]
        pr["commits"]["nodes"][0]["commit"]["oid"] = "old-head"
        report = digest.summarize(raw, NOW)
        item = report["projects"][0]["pullRequests"][0]
        self.assertEqual(item["states"], ["unknown"])
        self.assertFalse(item["headVerified"])
        self.assertFalse(item["checksTruncated"])
        self.assertEqual(item["checks"], [])
        self.assertNotIn("Check 1:", digest.markdown(report))
        pr["commits"] = {"nodes": []}
        pr["updatedAt"] = None
        item = digest.summarize(raw, NOW)["projects"][0]["pullRequests"][0]
        self.assertEqual(item["states"], ["unknown"])
        self.assertIsNone(item["stale"])

    def test_requests_only_metadata_and_errors_do_not_leak_stderr(self):
        with patch("digest.gh", side_effect=[({"data": {"repository": {"pullRequests": {"nodes": []}}}}, None), ([], None)]) as mocked:
            self.assertIn("pulls", digest.read_repo("BigSimmo/PsychSift"))
            calls = str(mocked.call_args_list)
            self.assertNotIn("body", calls)
            self.assertNotIn("title", calls)
            self.assertNotIn("Ward", calls)
        with patch("digest.subprocess.run") as mocked:
            mocked.return_value.returncode = 1
            mocked.return_value.stderr = "must-not-leak"
            self.assertEqual(digest.gh(["api"]), (None, "metadata_unavailable"))

if __name__ == "__main__":
    unittest.main()
