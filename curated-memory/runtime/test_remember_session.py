import os
import unittest
from unittest.mock import patch

import remember_session as mode


class RememberSessionTest(unittest.TestCase):
    thread_id = "11111111-2222-3333-4444-555555555555"

    def test_accepts_exact_thread_with_explicit_regular_mode_and_no_turns(self):
        self.assertEqual(mode.metadata_mode({
            "id": self.thread_id, "ephemeral": False, "turns": [],
        }, self.thread_id), "regular")

    def test_explicit_private_mode_takes_precedence(self):
        self.assertEqual(mode.metadata_mode({
            "id": self.thread_id, "ephemeral": True, "turns": [],
        }, self.thread_id), "private")
        with patch.dict(os.environ, {"CODEX_THREAD_ID": self.thread_id, "CODEX_TEMPORARY": "1"}, clear=True):
            with patch.object(mode, "desktop_executable") as native:
                self.assertEqual(mode.session_mode(), "private")
                native.assert_not_called()

    def test_missing_mismatched_or_overbroad_metadata_returns_unknown(self):
        records = (
            None,
            {"id": self.thread_id, "turns": []},
            {"id": self.thread_id, "ephemeral": 0, "turns": []},
            {"id": "another-thread", "ephemeral": False, "turns": []},
            {"id": self.thread_id, "ephemeral": False, "turns": [{"id": "synthetic"}]},
        )
        for record in records:
            with self.subTest(record=record):
                self.assertEqual(mode.metadata_mode(record, self.thread_id), "unknown")

    def test_missing_thread_binding_does_not_contact_native_server(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(mode, "desktop_executable") as native:
            self.assertEqual(mode.session_mode(), "unknown")
            native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
