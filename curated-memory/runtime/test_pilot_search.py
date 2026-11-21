"""Offline entrypoint and native privacy checks; no provider traffic."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import pilot_search as pilot

THREAD = "00000000-0000-0000-0000-000000000001"
TOPIC = "openclaw-repair-archive-index"
ARGS = ["pilot_search", "--topic", TOPIC, "--session-mode", "normal"]


class PilotSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.transcript = self.root / ("rollout-" + THREAD + ".jsonl")
        self.write_transcript()
        self.env = patch.dict(os.environ, {"CODEX_THREAD_ID": THREAD})
        self.env.start()
        self.addCleanup(self.env.stop)
        root_patch = patch.object(pilot, "SESSION_ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def write_transcript(self, private=False, user_message=None):
        rows = [{"type": "session_meta", "payload": {"id": THREAD, "ephemeral": private}}]
        if user_message:
            rows.append(
                {"type": "event_msg", "payload": {"type": "user_message", "message": user_message}}
            )
        self.transcript.write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")

    def run_main(self):
        output = io.StringIO()
        with patch("sys.argv", ARGS), contextlib.redirect_stdout(output):
            status = pilot.main()
        return status, json.loads(output.getvalue())

    def test_exact_filters_and_twelve_source_ids(self):
        labels, _, body = pilot.build_request(TOPIC)
        self.assertEqual(labels, {"topic": TOPIC, "kind": "reference", "state": "current"})
        self.assertEqual(
            body["filter"],
            {
                "operator": "and",
                "operands": [
                    {"field": key, "operator": "eq", "value": value}
                    for key, value in labels.items()
                ],
            },
        )
        all_ids = [
            source
            for record in pilot.PILOT.values()
            for sources in record[3].values()
            for source in sources
        ]
        self.assertEqual(len(set(all_ids)), 12)
        self.assertEqual(pilot.build_request(TOPIC, "superseded")[1], {"MrrACAFQpfkKkVwB6QWqWc"})

    def test_unapproved_topic_state_and_mode(self):
        for args in [("unknown",), (TOPIC, "approved"), (TOPIC, None, "hybrid")]:
            with self.subTest(args=args), self.assertRaises((KeyError, ValueError)):
                pilot.build_request(*args)

    def test_native_private_transcript_before_credentials_or_transport(self):
        for private, message in [(True, None), (False, "Do not remember this chat")]:
            with self.subTest(private=private, message=message):
                self.write_transcript(private, message)
                # Real Node/native-policy invocation. Exact error proves the current
                # fixture transcript caused rejection before the ancestry check.
                with self.assertRaisesRegex(PermissionError, "transcript is private or opted out"):
                    pilot.privacy_gate("normal")
                with (
                    patch.object(pilot, "load_api_key") as credential,
                    patch.object(pilot, "ApiBackend") as backend,
                ):
                    status, result = self.run_main()
                    self.assertEqual((status, result["error"]), (1, "PermissionError"))
                    credential.assert_not_called()
                    backend.assert_not_called()

    def test_absent_ambiguous_and_mismatched_identity(self):
        cases = [("absent", ""), ("ambiguous", THREAD), ("mismatch", THREAD)]
        original = self.transcript.read_text()
        for case, thread in cases:
            with self.subTest(case=case), patch.dict(os.environ, {"CODEX_THREAD_ID": thread}):
                self.transcript.write_text(original)
                duplicate = self.root / ("duplicate-" + THREAD + ".jsonl")
                if case == "ambiguous":
                    duplicate.write_text(original)
                elif case == "mismatch":
                    self.transcript.write_text(
                        json.dumps({"type": "session_meta", "payload": {"id": "other"}})
                    )
                try:
                    with (
                        patch.object(pilot, "load_api_key") as credential,
                        patch.object(pilot, "ApiBackend") as backend,
                    ):
                        status, result = self.run_main()
                        self.assertEqual((status, result["error"]), (1, "PermissionError"))
                        credential.assert_not_called()
                        backend.assert_not_called()
                finally:
                    duplicate.unlink(missing_ok=True)

    def test_positive_entrypoint_and_output_allowlist(self):
        labels, allowed, payload = pilot.build_request(TOPIC)
        source = next(iter(allowed))
        good = {
            "id": "memory",
            "memory": "synthetic fixture",
            "metadata": labels,
            "included": {"document": {"id": source}},
        }
        foreign = dict(good, id="foreign", included={"document": {"id": "outside"}})
        wrong_labels = dict(good, id="wrong-label", metadata=dict(labels, state="superseded"))
        backend = Mock()
        backend.request.return_value = {"results": [good, foreign, wrong_labels]}
        # Mock only the native process and provider boundary; main still resolves
        # the current transcript identity and executes its real privacy gate.
        with (
            patch.object(pilot.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)),
            patch.object(pilot, "load_api_key", return_value="synthetic-placeholder"),
            patch.object(pilot, "ApiBackend", return_value=backend),
        ):
            status, result = self.run_main()
        self.assertEqual(status, 0)
        self.assertEqual([row["id"] for row in result["results"]], ["memory"])
        backend.request.assert_called_once_with("POST", "/ns/josh_preferences/search", payload)


if __name__ == "__main__":
    unittest.main()
