"""Offline integration checks for the exact commissioned-ledger receipt inspector."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("inspect-archive-receipt.py")
CONTENT = "Confirmed archive workflow decision; source is the selected task."
BODY_HASH = hashlib.sha256(("Topic key: release-note\n" + CONTENT).encode()).hexdigest()


class ReceiptInspectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.adapter = self.base / "adapter"
        (self.adapter / "runtime").mkdir(parents=True)
        (self.adapter / "approved-policy.json").write_text(json.dumps({"ledger_id": "fixture-ledger"}))
        (self.adapter / "runtime/guard.py").write_text('''import hashlib, unicodedata
def candidate(note):
    if set(note) != {'namespace', 'topic_key', 'content', 'checked_nonclinical'}:
        raise ValueError('unexpected candidate fields')
    if note['checked_nonclinical'] is not True:
        raise ValueError('nonclinical check missing')
    if 'PRIVATE_ERROR_SENTINEL' in note['content']:
        raise ValueError('sensitive rejected content: ' + note['content'])
    namespace=note['namespace']
    if namespace not in ('codex_continuity', 'wardflow_design'):
        raise ValueError('unsupported namespace: ' + namespace)
    topic=unicodedata.normalize('NFC', note['topic_key']).strip().lower()
    body='Topic key: ' + topic + '\\n' + unicodedata.normalize('NFC', note['content'])
    if not topic or len(body.encode('utf-8')) > 4096:
        raise ValueError('invalid topic/body: ' + body)
    return namespace, topic, body, hashlib.sha256(body.encode('utf-8')).hexdigest()
''')
        # No inspector import may launch the save service or credential loader.
        for name in ("credentials", "server", "backend"):
            (self.adapter / "runtime" / (name + ".py")).write_text(
                "raise RuntimeError('FORBIDDEN_IMPORT_SENTINEL')\n"
            )
        self.database = self.adapter / "budget.sqlite"
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript('''
CREATE TABLE budget_identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1),ledger_id TEXT NOT NULL);
CREATE TABLE reservations(id TEXT PRIMARY KEY,utc_day TEXT NOT NULL,utc_month TEXT NOT NULL,
namespace TEXT NOT NULL,topic TEXT NOT NULL,body_hash TEXT NOT NULL,
reserved_micro_usd INTEGER NOT NULL CHECK(reserved_micro_usd=50000),
state TEXT NOT NULL,source_id TEXT,result_state TEXT);
INSERT INTO budget_identity VALUES(1,'fixture-ledger');
''')
        self.receipt = self.base / "selected-batch.json"
        self.payload = {
            "namespace": "codex_continuity", "content": CONTENT,
            "attempt_id": "archive-attempt", "fingerprint": "selected-fingerprint",
            "writer": "fixture sole writer", "state": "attempting", "source_id": None,
            "selected_payload": {"project": "dot", "namespace": "codex_continuity",
                                 "facts": [{"topic_key": "release-note"}], "tasks": [],
                                 "note": {"topic_key": "release-note", "content": CONTENT}},
        }
        self.write_receipt()

    def write_receipt(self, refresh_fingerprint=True):
        if refresh_fingerprint:
            # These fixtures are ASCII/LF; independently compute their compact
            # canonical selected-payload hash, never call an inspector helper.
            canonical = json.dumps(self.payload["selected_payload"], ensure_ascii=False,
                                   sort_keys=True, separators=(",", ":"))
            self.payload["fingerprint"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self.receipt.write_text(json.dumps(self.payload))

    def reserve(self, *, reservation_id="reservation-1", namespace="codex_continuity",
                topic="release-note", body_hash=BODY_HASH, state="verified_source",
                source_id="source-accepted", result_state="done"):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (reservation_id, "2026-11-03", "2026-11", namespace, topic,
                        body_hash, 50000, state, source_id, result_state))

    def inspect(self):
        run = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--receipt", str(self.receipt),
             "--adapter-root", str(self.adapter)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertTrue(run.stdout.strip(), "Inspector must emit a safe JSON result")
        self.assertEqual(run.stderr, "", "Inspector must not leak exceptions or paths")
        result = json.loads(run.stdout)
        self.assertIs(result["automatic_retry"], False)
        self.assertNotIn(CONTENT, run.stdout)
        self.assertNotIn(str(self.base), run.stdout)
        self.assertNotIn("PRIVATE_ERROR_SENTINEL", run.stdout)
        self.assertNotIn("FORBIDDEN_IMPORT_SENTINEL", run.stdout)
        return run, result

    def test_exact_recorded_acceptance_preserves_source_day_and_verification(self):
        self.reserve()
        run, result = self.inspect()
        self.assertEqual(run.returncode, 0)
        self.assertEqual(result["status"], "recorded_acceptance")
        self.assertEqual(result["source_id"], "source-accepted")
        self.assertEqual(result["reservations"][0]["utc_day"], "2026-11-03")
        self.assertEqual(result["reservations"][0]["state"], "verified_source")
        self.assertEqual(result["reservations"][0]["result_state"], "done")

    def test_equivalent_normalized_fact_topics_are_one_exact_topic(self):
        self.reserve()
        self.payload["selected_payload"]["facts"] = [
            {"topic_key": " Release-Note "}, {"topic_key": "release-note"}]
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "recorded_acceptance")

    def test_explicit_batch_topic_supports_multiple_facts_and_task_only_batches(self):
        self.reserve()
        self.payload["topic_key"] = "release-note"
        for facts in ([{"topic_key": "first-topic"}, {"topic_key": "second-topic"}], []):
            with self.subTest(facts=facts):
                self.payload["selected_payload"]["facts"] = facts
                self.write_receipt()
                _, result = self.inspect()
                self.assertEqual(result["status"], "recorded_acceptance")

    def test_ledger_identifiers_that_contain_paths_are_redacted(self):
        self.reserve(reservation_id=str(self.base / "private-path"))
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")

    def test_no_exact_reservation_is_only_not_admitted(self):
        run, result = self.inspect()
        self.assertEqual(run.returncode, 0)
        self.assertEqual(result["status"], "not_admitted")
        self.assertNotIn("source_id", result)

    def test_mismatching_fingerprint_blocks_before_ledger_inspection(self):
        self.reserve()
        self.payload["fingerprint"] = "f" * 64
        self.write_receipt(refresh_fingerprint=False)
        self.database.unlink()
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "fingerprint_mismatch")

    def test_mutated_selected_payload_cannot_reuse_an_earlier_fingerprint(self):
        self.reserve()
        self.payload["selected_payload"]["tasks"] = [{"title": "Changed selected task"}]
        self.write_receipt(refresh_fingerprint=False)
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "fingerprint_mismatch")

    def test_swapped_top_note_cannot_resolve_another_fingerprinted_batch(self):
        self.reserve()
        batch_b_content = "A different confirmed curated decision in batch B."
        self.payload["content"] = batch_b_content
        self.payload["selected_payload"]["note"]["content"] = batch_b_content
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "not_admitted")
        # Change only the un-hashed top body to the body accepted for batch A.
        self.payload["content"] = CONTENT
        self.write_receipt(refresh_fingerprint=False)
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "note_binding_mismatch")

    def test_fingerprinted_note_topic_must_match_native_top_note_topic(self):
        self.reserve()
        self.payload["selected_payload"]["note"]["topic_key"] = "another-note-topic"
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "note_binding_mismatch")

    def test_legacy_receipt_without_fingerprinted_final_note_stays_unbound(self):
        self.reserve()
        del self.payload["selected_payload"]["note"]
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unbound_receipt")

    def test_missing_or_malformed_fingerprint_is_blocked(self):
        for fingerprint in (None, "selected-fingerprint", "0" * 63):
            with self.subTest(fingerprint=fingerprint):
                self.payload["fingerprint"] = fingerprint
                self.write_receipt(refresh_fingerprint=False)
                _, result = self.inspect()
                self.assertEqual(result["status"], "blocked")

    def test_fingerprint_uses_nfc_lf_but_preserves_selected_array_order(self):
        self.reserve()
        self.payload["selected_payload"]["tasks"] = [
            {"title": "cafe\u0301\r\nfirst"}, {"title": "second\rline"}]
        # Hand-normalised fixture: precomposed NFC, CRLF/CR -> LF, array order intact.
        normalized = {"project": "dot", "namespace": "codex_continuity",
                      "facts": [{"topic_key": "release-note"}],
                      "tasks": [{"title": "café\nfirst"}, {"title": "second\nline"}],
                      "note": {"topic_key": "release-note", "content": CONTENT}}
        encoded = json.dumps(normalized, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")
        self.payload["fingerprint"] = hashlib.sha256(encoded).hexdigest()
        self.write_receipt(refresh_fingerprint=False)
        _, result = self.inspect()
        self.assertEqual(result["status"], "recorded_acceptance")
        self.payload["selected_payload"]["tasks"].reverse()
        self.write_receipt(refresh_fingerprint=False)
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "fingerprint_mismatch")

    def test_help_exits_zero_without_inspecting_any_receipt(self):
        run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--help"],
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stderr, "")
        self.assertIn("--receipt", run.stdout)
        self.assertNotIn('"status": "blocked"', run.stdout)

    def test_invalid_arguments_emit_only_redacted_json(self):
        run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--receipt", str(self.receipt)],
                             capture_output=True, text=True, timeout=10)
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(run.stderr, "")
        self.assertNotIn(str(self.base), run.stdout)
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], "blocked")
        self.assertIs(result["automatic_retry"], False)

    def test_unknown_and_reserved_states_are_never_acceptance(self):
        for state in ("delivery_unknown", "reserved"):
            with self.subTest(state=state):
                with closing(sqlite3.connect(self.database)) as db, db:
                    db.execute("DELETE FROM reservations")
                self.reserve(state=state, source_id=None, result_state=None)
                _, result = self.inspect()
                self.assertEqual(result["status"], "unresolved")

    def test_wrong_namespace_topic_or_body_cannot_match(self):
        self.reserve(reservation_id="wrong-namespace", namespace="wardflow_design")
        self.reserve(reservation_id="wrong-body", body_hash="0" * 64)
        self.reserve(reservation_id="wrong-topic", topic="different-topic")
        _, result = self.inspect()
        self.assertEqual(result["status"], "not_admitted")

    def test_ledger_identity_mismatch_blocks_inspection(self):
        self.reserve()
        (self.adapter / "approved-policy.json").write_text(json.dumps({"ledger_id": "other-ledger"}))
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")

    def test_distinct_sources_or_existing_source_mismatch_are_conflicts(self):
        self.reserve()
        self.reserve(reservation_id="reservation-2", source_id="different-source")
        _, result = self.inspect()
        self.assertEqual(result["status"], "conflict")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DELETE FROM reservations WHERE id='reservation-2'")
        self.payload["source_id"] = "receipt-has-another-source"
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "conflict")

    def test_ingestion_failure_with_source_is_distinct_from_storage_success(self):
        self.reserve(state="ingestion_failed", result_state="failed")
        _, result = self.inspect()
        self.assertEqual(result["status"], "accepted_ingestion_failed")
        self.assertEqual(result["source_id"], "source-accepted")

    def test_accepted_label_without_source_remains_unresolved(self):
        self.reserve(source_id=None)
        _, result = self.inspect()
        self.assertEqual(result["status"], "unresolved")

    def test_mixed_accepted_rows_cannot_hide_a_missing_source_id(self):
        for state, result_state in (("verified_source", "done"),
                                    ("acknowledged_queued", "queued"),
                                    ("accepted_unverified", None),
                                    ("ingestion_failed", "failed")):
            with self.subTest(state=state):
                with closing(sqlite3.connect(self.database)) as db, db:
                    db.execute("DELETE FROM reservations")
                self.reserve(state=state, result_state=result_state)
                self.reserve(reservation_id="missing-source", state=state,
                             result_state=result_state, source_id=None)
                _, result = self.inspect()
                self.assertIn(result["status"], {"unresolved", "conflict"})
                self.assertNotIn("source_id", result)

    def test_namespace_and_single_topic_conflicts_block(self):
        self.payload["selected_payload"]["namespace"] = "wardflow_design"
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.payload["selected_payload"]["namespace"] = "codex_continuity"
        self.payload["topic_key"] = "a-conflicting-topic"
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")

    def test_guard_validation_error_is_redacted_and_does_not_call_other_modules(self):
        self.payload["content"] = "PRIVATE_ERROR_SENTINEL: confidential rejected fixture"
        self.write_receipt()
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")

    def test_inspection_changes_no_receipt_policy_guard_or_ledger_files(self):
        self.reserve()
        before = {p.relative_to(self.base).as_posix(): p.read_bytes()
                  for p in self.base.rglob("*") if p.is_file()}
        self.inspect()
        after = {p.relative_to(self.base).as_posix(): p.read_bytes()
                 for p in self.base.rglob("*") if p.is_file()}
        self.assertEqual(after, before)

    def test_missing_ledger_is_not_created(self):
        self.database.unlink()
        _, result = self.inspect()
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(self.database.exists())

    def test_real_wal_without_shm_is_not_opened_or_modified(self):
        connection = sqlite3.connect(self.database)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?,?,?)",
                           ("wal-reservation", "2026-11-03", "2026-11", "codex_continuity",
                            "release-note", BODY_HASH, 50000, "verified_source", "source-accepted", "done"))
        connection.commit()
        main_bytes = self.database.read_bytes()
        wal = Path(str(self.database) + "-wal")
        wal_bytes = wal.read_bytes()
        connection.close()
        # A real consistent main/WAL snapshot with no SHM. A normal mode=ro
        # connection would create the missing shared-memory coordination file.
        self.database.write_bytes(main_bytes)
        wal.write_bytes(wal_bytes)
        Path(str(self.database) + "-shm").unlink(missing_ok=True)
        before = {p.name: p.read_bytes() for p in self.adapter.iterdir() if p.is_file()}
        _, result = self.inspect()
        after = {p.name: p.read_bytes() for p in self.adapter.iterdir() if p.is_file()}
        self.assertEqual(set(after), set(before))
        self.assertEqual(after, before)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "ledger_sidecars_present")

    def test_any_existing_journal_or_shm_is_left_untouched(self):
        for suffix in ("-journal", "-shm"):
            with self.subTest(suffix=suffix):
                sidecar = Path(str(self.database) + suffix)
                sidecar.write_bytes(b"synthetic pre-existing coordination bytes")
                try:
                    before = {p.name: p.read_bytes() for p in self.adapter.iterdir() if p.is_file()}
                    _, result = self.inspect()
                    after = {p.name: p.read_bytes() for p in self.adapter.iterdir() if p.is_file()}
                    self.assertEqual(after, before)
                    self.assertEqual(result["status"], "blocked")
                    self.assertEqual(result["reason"], "ledger_sidecars_present")
                finally:
                    sidecar.unlink(missing_ok=True)

    def test_sidecar_free_results_explicitly_describe_a_snapshot_not_a_live_lock(self):
        self.reserve()
        _, result = self.inspect()
        self.assertEqual(result["status"], "recorded_acceptance")
        self.assertIn("not atomically excluded", result.get("snapshot_caveat", ""))


if __name__ == "__main__":
    unittest.main()
