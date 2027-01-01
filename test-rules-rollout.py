from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from runpy import run_path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

rollout = run_path(str(Path(__file__).with_name("rules-rollout.py")))


class RolloutTests(TestCase):
    def test_chat_text_carries_its_date(self):
        text = Path(__file__).with_name("chat-preferences.md").read_text(encoding="utf-8")
        body = re.search(r"^```\n(.*?)\n```$", text, re.S | re.M).group(1)
        rules, stamp = body.rsplit("\n\n", 1)
        self.assertRegex(stamp, r"^Rules copy date: \d{1,2} [A-Z][a-z]{2} \d{4}\. ")
        recorded = re.search(r"chat-text-sha256: ([0-9a-f]{64})", text).group(1)
        self.assertEqual(hashlib.sha256(rules.encode("utf-8")).hexdigest(), recorded,
                         "The chat text changed: update its date in the last line and this fingerprint.")
        self.assertLess(len(body), 5000)  # paid ChatGPT plans were reported to allow 5,000 characters in Jan 2027

    def test_shared_core_fits_the_standing_budget(self):
        core = Path(__file__).with_name("core.md").read_text(encoding="utf-8")
        self.assertLess(len(core), 6500)

    def test_every_loaded_copy_carries_the_reply_style(self):
        root = Path(__file__).parent
        # Some agents load only one of these files, so each must carry the essentials itself.
        for name in ("core.md", "cursor-user-rules.txt", "chat-preferences.md", "hermes-profile.md"):
            text = (root / name).read_text(encoding="utf-8")
            for phrase in ("five seconds", "plain summary", "✅ Done", "🔴 Problems", "👉 You need to", "⏳ Still working on"):
                self.assertIn(phrase, text, f"{name} lost: {phrase}")
        # A serious risk must reach the first line, not sit below "Done".
        self.assertIn("summary naming any risk", (root / "core.md").read_text(encoding="utf-8"))
        for name in ("chat-preferences.md", "hermes-profile.md"):
            self.assertIn("any urgent, unsafe or unconfirmed item", (root / name).read_text(encoding="utf-8"), name)
        detail = (root / "working-rules.md").read_text(encoding="utf-8")
        for phrase in ("**Replying to Josh", "How you do it is yours to choose", "It covers replies to Josh only",
                       "Never drop a risk to be brief", "Name any safety risk", "🔴 **Problems**", "👉 **You need to**", "⏳ **Still working on**", "do every part you can first"):
            self.assertIn(phrase, detail)
        # The paste-ready box and the core stand alone, so each needs its own fixed-format exception.
        self.assertIn("tool-read text keeps its format", (root / "core.md").read_text(encoding="utf-8"))
        self.assertIn("keep any fixed format a tool reads", (root / "chat-preferences.md").read_text(encoding="utf-8"))

    def test_short_privacy_rule_reports_suspected_leaks(self):
        root = Path(__file__).parent
        for name in ("core.md", "hard-lines.md", "cursor-user-rules.txt"):
            self.assertIn("real or suspected leak", (root / name).read_text(encoding="utf-8"), name)

    def test_report_refuses_a_core_changed_during_probes(self):
        collect = rollout["collect"]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            core = root / "core.md"
            core.write_text("Before\n", encoding="utf-8")

            def change_during_probe(*_):
                core.write_text("After\n", encoding="utf-8")
                return CompletedProcess([], 3, "", "")

            with patch.dict(collect.__globals__, {"RULES": root, "command": change_during_probe,
                                                  "codex_loaded": lambda _: False,
                                                  "openclaw_cloud_sha256": lambda: None}):
                with self.assertRaisesRegex(RuntimeError, "Core changed during the rollout scan"):
                    collect()

    def test_matching_file_and_current_runtime_are_distinct(self):
        row = rollout["local_row"]("Codex", {"matches_managed_source": True, "marker_matches": True})
        self.assertEqual(row[1:], ("Matches core", "Unverified", "Managed file check"))

    def test_invalid_and_drifted_copies_are_visible(self):
        self.assertEqual(rollout["local_row"]("Claude", None)[1], "Unknown")
        self.assertEqual(rollout["local_row"]("Claude", {"matches_managed_source": False, "marker_matches": True})[1], "Differs")
        self.assertEqual(rollout["local_row"]("Claude", {"matches_managed_source": True, "marker_matches": None})[1], "Unknown")

    def test_cloud_status_does_not_claim_runtime_or_other_agent(self):
        self.assertEqual(rollout["cloud_rows"](1, "PARTIAL  Hermes Cloud reports the current rules (read today)")[0][1:3], ("Matches core", "Unverified"))
        self.assertEqual(rollout["cloud_rows"](0, "MATCH    Hermes Cloud and OpenClaw Cloud both report the current rules")[0][1:3], ("Matches core", "Unverified"))
        self.assertEqual(rollout["cloud_rows"](0, "MATCH    Hermes Cloud and OpenClaw Cloud both report the current rules")[1][1:3], ("Matches core", "Unverified"))
        openclaw_differs = rollout["cloud_rows"](1, "DIFFERS  Hermes Cloud reports current rules (read today), OpenClaw Cloud reports deadbeef vs cafebabe")
        self.assertEqual(openclaw_differs[0][1:3], ("Matches core", "Unverified"))
        self.assertEqual(openclaw_differs[1][1:3], ("Differs", "Unverified"))
        self.assertEqual(rollout["cloud_rows"](3, "UNKNOWN  Hermes Cloud rules copy")[0][1], "Unknown")
        self.assertEqual(rollout["cloud_rows"](0, "Unexpected report")[1][1], "Unknown")

    def test_cloud_proofs_are_independent_current_and_revision_bound(self):
        check = rollout["native_cloud_rows"]
        rows = rollout["cloud_rows"](3, "UNKNOWN  Hermes Cloud rules copy")
        now = datetime(2026, 11, 27, 1, tzinfo=timezone.utc)
        revision, digest = "a" * 40, "b" * 64
        hermes = {
            "platform": "Hermes Cloud", "source_runtime": "hermes-cloud",
            "native_run_id": "run_2026-11-27_01", "revision": revision,
            "observed_at": "2026-11-27T00:45:00Z",
            "installed_core_sha256": digest, "loaded_core_sha256": digest,
        }
        openclaw = dict(hermes, platform="OpenClaw Cloud", source_runtime="openclaw-cloud", native_run_id="run_2")

        def states(*proofs, expected_revision=revision, snapshot_extra=None, cloud_code=None, cloud_output=""):
            snapshot = {"time": {"utc": "2026-11-27T00:50:00Z"}, "rules_rollout_receipts": list(proofs)}
            if snapshot_extra:
                snapshot.update(snapshot_extra)
            return [row[2] for row in check(rows, snapshot, expected_revision, digest, now,
                                             cloud_code=cloud_code, cloud_output=cloud_output)]

        matched, unknown = "Native prompt match", "Unverified"
        self.assertEqual(states(hermes, openclaw), [matched, matched])
        self.assertEqual(states(hermes), [matched, unknown])
        self.assertEqual(states(hermes, hermes, openclaw), [unknown, matched])
        mislabeled_hermes = dict(hermes, platform="OpenClaw Cloud")
        mislabeled_openclaw = dict(openclaw, platform="Hermes Cloud")
        with self.subTest("wrong-runtime receipts cannot prove another platform loaded the rules"):
            self.assertEqual(states(mislabeled_hermes, mislabeled_openclaw), [unknown, unknown])
        with self.subTest("wrong-runtime receipts do not hide valid receipts"):
            self.assertEqual(states(hermes, openclaw, mislabeled_hermes, mislabeled_openclaw), [matched, matched])
        self.assertEqual(states(hermes, expected_revision=None), [unknown, unknown])
        for patch_item in (
            {"revision": "c" * 40}, {"installed_core_sha256": "c" * 64},
            {"loaded_core_sha256": "c" * 64}, {"native_run_id": ""},
            {"native_run_id": "a" * 32}, {"native_run_id": "run-" + ("x" * 65)},
            {"source_runtime": ""}, {"source_runtime": "local-pc"},
            {"observed_at": "2026-11-26T23:55:00Z"},
            {"observed_at": "2026-11-27T01:00:01Z"},
            {"observed_at": "2026-11-27T00:30:00"}, {"observed_at": None},
        ):
            with self.subTest(patch=patch_item):
                self.assertEqual(states(hermes, dict(openclaw, **patch_item)), [matched, unknown])

    def test_native_receipts_reject_stale_multiple_blocks_and_corrupt_cloud(self):
        check = rollout["native_cloud_rows"]
        rows = rollout["cloud_rows"](3, "UNKNOWN  Hermes Cloud rules copy")
        now = datetime(2026, 11, 27, 1, tzinfo=timezone.utc)
        revision, digest = "a" * 40, "b" * 64
        receipt = {
            "platform": "Hermes Cloud", "source_runtime": "hermes-cloud",
            "native_run_id": "run_ok-1", "revision": revision,
            "observed_at": "2026-11-27T00:45:00Z",
            "installed_core_sha256": digest, "loaded_core_sha256": digest,
        }
        base_snap = {"time": {"utc": "2026-11-27T00:50:00Z"}, "rules_rollout_receipts": [receipt]}

        # Stale (> 60 min), missing, naive, or invalid top-level time.utc
        for bad_time in (
            {}, {"utc": ""}, {"utc": "not-a-time"},
            {"utc": "2026-11-27T00:50:00"},
            {"utc": "2026-11-26T23:49:00Z"},
            {"utc": "2026-11-27T01:06:00Z"},
        ):
            snap = dict(base_snap, time=bad_time)
            self.assertEqual(check(rows, snap, revision, digest, now), rows)

        # Missing time key completely
        self.assertEqual(check(rows, {"rules_rollout_receipts": [receipt]}, revision, digest, now), rows)

        # MULTIPLE_BLOCKS anywhere in snapshot
        self.assertEqual(
            check(rows, dict(base_snap, HERMES_SHA256="MULTIPLE_BLOCKS"), revision, digest, now),
            rows,
        )
        self.assertEqual(
            check(rows, dict(base_snap, MULTIPLE_BLOCKS=True), revision, digest, now),
            rows,
        )

        # cloud.returncode == 3 with expired/corrupt status
        self.assertEqual(
            check(rows, base_snap, revision, digest, now,
                  cloud_code=3, cloud_output="UNKNOWN  Hermes Cloud rules copy: the last status snapshot is 75 min old"),
            rows,
        )
        self.assertEqual(
            check(rows, base_snap, revision, digest, now,
                  cloud_code=3, cloud_output="UNKNOWN  Hermes Cloud rules copy: the status snapshot cannot be read"),
            rows,
        )

        # Missing source_runtime and opaque 32-char run ID rejected
        missing_rt = dict(receipt)
        del missing_rt["source_runtime"]
        self.assertEqual(
            check(rows, dict(base_snap, rules_rollout_receipts=[missing_rt]), revision, digest, now),
            rows,
        )
        opaque_id = dict(receipt, native_run_id="AbCdEf1234567890AbCdEf1234567890")
        self.assertEqual(
            check(rows, dict(base_snap, rules_rollout_receipts=[opaque_id]), revision, digest, now),
            rows,
        )

    def test_optional_audit_and_ledger_summaries(self):
        collect = rollout["collect"]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "core.md").write_text("Shared core\n", encoding="utf-8")

            def fake_cmd(argv, cwd):
                if any("audit-permissions.py" in part for part in argv):
                    return CompletedProcess(argv, 0, json.dumps({
                        "status": "ok", "matrix_valid": True, "matrix_entries": 13,
                        "permissions_md": {"draft_only_confirmed": True}, "errors": [],
                    }), "")
                if any("rule_ledger.py" in part for part in argv):
                    return CompletedProcess(argv, 0, json.dumps({
                        "status": "ok", "entries": 6, "errors": [],
                    }), "")
                return CompletedProcess(argv, 3, "", "")

            with patch.dict(collect.__globals__, {"RULES": root, "command": fake_cmd,
                                                  "codex_loaded": lambda _: False,
                                                  "openclaw_cloud_sha256": lambda: None,
                                                  "CLOUD_STATUS": root / "missing.json"}):
                absent = collect()
                self.assertIsNone(absent["permissions_audit"])
                self.assertIsNone(absent["ledger_status"])

                (root / "audit-permissions.py").write_text("# stub\n", encoding="utf-8")
                (root / "rule_ledger.py").write_text("# stub\n", encoding="utf-8")
                present = collect()
                self.assertEqual(present["permissions_audit"]["status"], "ok")
                self.assertEqual(present["permissions_audit"]["matrix_entries"], 13)
                self.assertTrue(present["permissions_audit"]["draft_only_confirmed"])
                self.assertEqual(present["ledger_status"]["status"], "ok")
                self.assertEqual(present["ledger_status"]["entries"], 6)

    def test_offline_prompt_requires_an_exact_managed_block(self):
        check = rollout["contains_core"]
        text = "<!-- BEGIN:josh-rules-core -->\nCurrent rules\n<!-- END:josh-rules-core -->"
        prompt = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
        self.assertTrue(check([prompt], "Current rules\n"))
        self.assertFalse(check([prompt], "Different rules"))
        self.assertFalse(check([{"metadata": text}], "Current rules"))
        clone = dict(prompt, content=[{"type": "input_text", "text": text.replace("Current", "Old")}])
        self.assertFalse(check([prompt, clone], "Current rules"))
        self.assertFalse(check([{"type": "message", "role": "user", "content": None}], "Current rules\n"))
        indented = dict(prompt, content=[{"type": "input_text", "text": text.replace("Current", " Current")}])
        self.assertFalse(check([indented], "Current rules\n"))
        self.assertFalse(check(["Current rules"], "Current rules"))

    def test_notion_refuses_manual_or_nested_pages(self):
        check = rollout["generated_page"]
        self.assertFalse(check({"text": "<content>Manual prose</content>"}))
        self.assertFalse(check({"text": "<content>Generated by the shared rules rollout checker.\n<database /></content>"}))
        self.assertFalse(check({"text": "<content>Generated by the shared rules rollout checker.\n## Manual notes\n</content>"}))
        self.assertTrue(check({"text": "<content>Generated by the shared rules rollout checker.\n\nThe first live check is pending.</content>"}))

    def test_readback_must_match_the_actual_receipt(self):
        check = rollout["matching_receipt"]
        report = {
            "checked_utc": "2026-11-27T00:00:00+00:00", "core_sha256": "b" * 64,
            "freshness": "blocked", "generated_copies_match": True,
            "targets": [("Hermes Cloud", "Matches core", "Native prompt match", "Exact release in fresh run"),
                        ("OpenClaw Cloud", "Unknown", "Unverified", "No separate receipt")],
        }
        receipt, markdown = rollout["render"](report)
        self.assertFalse(check({"text": receipt + "\n<content>Generated by the shared rules rollout checker.\n</content>"}, receipt))
        self.assertTrue(check({"text": "<content>\n" + markdown.replace(":", "\\:") + "\n</content>"}, receipt))
        self.assertFalse(rollout["generated_page"]({"text": "<content>\n" + markdown + "\n\nManual note\n</content>"}))

    def test_openclaw_probe_outlives_gateway_handshake_limit(self):
        probe = rollout["openclaw_cloud_sha256"]
        digest = "a" * 64

        def report(_argv, _cwd, *, timeout_sec):
            self.assertGreater(timeout_sec, 20)
            return CompletedProcess([], 0, json.dumps({"ok": True, "sha256": digest}), "")

        present = Path(__file__).resolve()
        with patch.dict(probe.__globals__, {"OPENCLAW_NODE": present, "OPENCLAW_HOSTED_HEALTH": present,
                                             "command": report}):
            self.assertEqual(probe(), digest)

    def test_openclaw_cloud_probe_preserves_truth_and_notion_format(self):
        apply_probe = rollout["apply_openclaw_cloud_probe"]
        native_rows = rollout["native_cloud_rows"]
        base_rows = rollout["cloud_rows"](1, "PARTIAL  Hermes Cloud reports the current rules (read today)")
        fingerprint = "a" * 64
        other = "c" * 64
        revision = "d" * 40
        now = datetime(2026, 11, 28, 14, 30, tzinfo=timezone.utc)
        snap = {
            "time": {"utc": "2026-11-28T14:25:00Z"},
            "rules_rollout_receipts": [{
                "platform": "OpenClaw Cloud", "source_runtime": "openclaw-cloud",
                "native_run_id": "run_oc_1", "revision": revision,
                "observed_at": "2026-11-28T14:20:00Z",
                "installed_core_sha256": fingerprint, "loaded_core_sha256": fingerprint,
            }],
        }
        after_native = native_rows(base_rows, snap, revision, fingerprint, now)

        # 1. Matching probe without receipt -> Matches core / Unverified
        matched_no_receipt = apply_probe(base_rows, fingerprint, fingerprint)
        self.assertEqual(matched_no_receipt[0], base_rows[0])
        self.assertEqual(
            matched_no_receipt[1],
            ("OpenClaw Cloud", "Matches core", "Unverified", "Read-only OpenClaw gateway SOUL.md check"),
        )

        # 2. Matching probe with valid matching receipt -> preserves Native prompt match
        matched_with_receipt = apply_probe(after_native, fingerprint, fingerprint)
        self.assertEqual(
            matched_with_receipt[1],
            ("OpenClaw Cloud", "Matches core", "Native prompt match", f"Exact release {revision[:12]} in fresh run run_oc_1"),
        )

        # 3. Differing probe with valid matching receipt -> Differs / Unverified overrides cached receipt
        differs = apply_probe(after_native, other, fingerprint)
        self.assertEqual(
            differs[1],
            ("OpenClaw Cloud", "Differs", "Unverified", "OpenClaw gateway reports cccccccc, expected aaaaaaaa"),
        )

        # 4. Live MULTIPLE_BLOCKS with valid matching receipt -> Unknown overrides cached receipt
        multi = apply_probe(after_native, "MULTIPLE_BLOCKS", fingerprint)
        self.assertEqual(
            multi[1],
            ("OpenClaw Cloud", "Unknown", "Unverified", "Multiple rules blocks in OpenClaw Cloud SOUL.md"),
        )

        # 5. Unavailable/malformed probe -> preserves prior state (including Native prompt match)
        for bad in (None, "", "not-a-sha", "A" * 64, "a" * 63):
            with self.subTest(probe=bad):
                self.assertEqual(apply_probe(base_rows, bad, fingerprint), base_rows)
                self.assertEqual(apply_probe(after_native, bad, fingerprint), after_native)

        report = {
            "checked_utc": "2026-11-28T14:30:00+00:00",
            "core_sha256": fingerprint,
            "freshness": "equal-with-explicit-loading-gaps",
            "generated_copies_match": True,
            "targets": matched_no_receipt,
        }
        receipt, markdown = rollout["render"](report)
        self.assertTrue(rollout["matching_receipt"]({"text": "<content>\n" + markdown + "\n</content>"}, receipt))

    def test_notion_autolinked_filenames_normalize_on_readback(self):
        report = {
            "checked_utc": "2026-11-29T07:42:09+00:00",
            "core_sha256": "a" * 64,
            "core_characters": 5460,
            "last_fetched_main_matches": True,
            "freshness": "equal-with-explicit-loading-gaps",
            "generated_copies_match": True,
            "targets": [
                ("Hermes Cloud", "Matches core", "Unverified", "Matched at scan time"),
                ("OpenClaw Cloud", "Matches core", "Unverified", "Read-only OpenClaw gateway SOUL.md check"),
            ],
        }
        receipt, markdown = rollout["render"](report)
        for autolink in ("[SOUL.md](http://SOUL.md)", "[SOUL.md](http://soul.md)", "[SOUL.md](https://SOUL.md)"):
            page = {"text": "<content>\n" + markdown.replace("SOUL.md", autolink).replace(":", "\\:") + "\n</content>"}
            with self.subTest(autolink=autolink):
                self.assertTrue(rollout["generated_page"](page))
                self.assertTrue(rollout["matching_receipt"](page, receipt))
                body = rollout["_normalize_notion_body"](markdown.replace("SOUL.md", autolink).replace(":", "\\:"))
                self.assertEqual(body, markdown)

        tampered = {"text": "<content>\n" + markdown.replace("SOUL.md", "[SOUL.md](https://evil.example)").replace(":", "\\:") + "\n</content>"}
        self.assertFalse(rollout["generated_page"](tampered))
        self.assertFalse(rollout["matching_receipt"](tampered, receipt))
        self.assertEqual(
            rollout["_normalize_notion_body"]("See [docs](https://example.com) and [SOUL.md](http://SOUL.md) at 12\\:30"),
            "See [docs](https://example.com) and SOUL.md at 12:30",
        )

    def test_freshness_command_uses_30s_timeout_and_surfaces_timeout_state(self):
        import subprocess
        cmd_fn = rollout["command"]
        seen_timeouts = []

        def fake_run(argv, **kwargs):
            seen_timeouts.append((argv, kwargs.get("timeout")))
            return CompletedProcess(argv, 0, "", "")

        with patch.object(subprocess, "run", side_effect=fake_run):
            cmd_fn(["python", "-B", "C:/fixture/check-rules-freshness.py"], Path("."))
            cmd_fn(["powershell.exe", "-NoProfile", "-File", "C:/fixture/sync-cloud-rules.ps1", "-Check"], Path("."))
            cmd_fn(["git", "status"], Path("."))

        self.assertEqual(seen_timeouts[0][1], 30)
        self.assertEqual(seen_timeouts[1][1], 30)
        self.assertEqual(seen_timeouts[2][1], 8)

        collect = rollout["collect"]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "core.md").write_text("Shared core\n", encoding="utf-8")

            def timeout_cmd(argv, cwd):
                if any("check-rules-freshness.py" in str(part) for part in argv):
                    raise subprocess.TimeoutExpired(argv, 30)
                return CompletedProcess(argv, 3, "", "")

            with patch.dict(collect.__globals__, {"RULES": root, "command": timeout_cmd,
                                                  "codex_loaded": lambda _: False,
                                                  "openclaw_cloud_sha256": lambda: None,
                                                  "CLOUD_STATUS": root / "missing.json"}):
                report = collect()

        self.assertEqual(report["freshness"], "timeout")
        local_rows = [r for r in report["targets"] if r[0] in rollout["LOCAL_TARGETS"].values()]
        self.assertTrue(local_rows)
        for row in local_rows:
            self.assertEqual(row[1], "Unknown")
            self.assertEqual(row[3], "Freshness check timed out")
        _, markdown = rollout["render"](report)
        self.assertIn("- Wider freshness check: timeout.", markdown)
        self.assertTrue(rollout["generated_page"]({"text": f"<content>\n{markdown}\n</content>"}))

    def test_hermes_snapshot_fallback_handles_match_diff_and_stale(self):
        import hashlib
        import subprocess
        from datetime import timedelta

        fallback = rollout["apply_hermes_snapshot_fallback"]
        base_rows = rollout["cloud_rows"](4, "")
        expected = "a" * 64
        other = "b" * 64
        now = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
        fresh_utc = (now - timedelta(minutes=10)).isoformat()
        stale_utc = (now - timedelta(minutes=65)).isoformat()

        # 1. Fresh match -> Matches core
        matched = fallback(base_rows, {"time": {"utc": fresh_utc}, "HERMES_SHA256": expected.upper()}, expected, now)
        self.assertEqual(matched[0][0:3], ("Hermes Cloud", "Matches core", "Unverified"))
        self.assertIn("HERMES_SHA256", matched[0][3])

        # 2. Fresh diff -> Differs
        differs = fallback(base_rows, {"time": {"utc": fresh_utc}, "HERMES_SHA256": other}, expected, now)
        self.assertEqual(differs[0][0:3], ("Hermes Cloud", "Differs", "Unverified"))
        self.assertIn(other[:8], differs[0][3])
        self.assertIn(expected[:8], differs[0][3])

        # 3. Stale (>=60 min), naive timestamp, or MULTIPLE_BLOCKS -> ignored (stays Unknown)
        for bad_snap in (
            {"time": {"utc": stale_utc}, "HERMES_SHA256": expected},
            {"time": {"utc": "2026-12-09T05:50:00"}, "HERMES_SHA256": expected},
            {"time": {"utc": fresh_utc}, "HERMES_SHA256": "MULTIPLE_BLOCKS"},
            {"time": {"utc": fresh_utc}, "HERMES_SHA256": expected, "MULTIPLE_BLOCKS": True},
            {"time": {"utc": fresh_utc}, "HERMES_SHA256": expected, "note": "MULTIPLE_BLOCKS"},
            {"time": {"utc": fresh_utc}, "HERMES_SHA256": "not-hex"},
            None,
        ):
            with self.subTest(bad_snap=bad_snap):
                self.assertEqual(fallback(base_rows, bad_snap, expected, now), base_rows)

        # 4. Already resolved Hermes status is not overwritten
        known_rows = rollout["cloud_rows"](1, "PARTIAL  Hermes Cloud reports the current rules (read today)")
        self.assertEqual(fallback(known_rows, {"time": {"utc": fresh_utc}, "HERMES_SHA256": other}, expected, now), known_rows)

        # 5. End-to-end collect() uses fallback when sync-cloud-rules.ps1 -Check times out
        collect = rollout["collect"]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            core_text = "Shared core\n"
            (root / "core.md").write_text(core_text, encoding="utf-8")
            core_sha = hashlib.sha256(core_text.encode("utf-8")).hexdigest()
            snap_path = root / "cloud-snapshot.json"
            now_utc = datetime.now(timezone.utc)
            snap_path.write_text(json.dumps({
                "time": {"utc": (now_utc - timedelta(minutes=5)).isoformat()},
                "HERMES_SHA256": "0" * 64,
            }), encoding="utf-8")

            def timeout_cloud(argv, cwd):
                if any("sync-cloud-rules.ps1" in str(part) for part in argv):
                    raise subprocess.TimeoutExpired(argv, 30)
                return CompletedProcess(argv, 3, "", "")

            with patch.dict(collect.__globals__, {
                "RULES": root,
                "CLOUD_STATUS": snap_path,
                "command": timeout_cloud,
                "codex_loaded": lambda _: False,
                "openclaw_cloud_sha256": lambda: None,
            }):
                report = collect()

        hermes_row = next(r for r in report["targets"] if r[0] == "Hermes Cloud")
        self.assertEqual(hermes_row[1], "Differs")
        self.assertIn("00000000", hermes_row[3])
        self.assertIn(core_sha[:8], hermes_row[3])


if __name__ == "__main__":
    main()
