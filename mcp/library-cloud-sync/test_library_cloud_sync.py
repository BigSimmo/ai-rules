"""Tests for library_cloud_sync.py. Made-up data only. Run: python -I mcp/library-cloud-sync/test_library_cloud_sync.py"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import os
import re
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import library_cloud_sync as lcs  # noqa: E402

GRANT = {"private": {"granted_on": "2026-12-01"}}
CLEAN = "Lithium monitoring. Check serum levels 12 hours after the last dose. " * 10
PATIENT = "Referral letter. Jane Citizen UMRN A1234567 was admitted to the ward. " + CLEAN


class FakeClient:
    def __init__(self, public_off=True, fail_uploads=0):
        self.uploads: list[tuple[str, dict]] = []
        self.deletes: list[str] = []
        self.n = 0
        self.public_off = public_off
        self.fail_uploads = fail_uploads

    def public_endpoint_off(self) -> bool:
        return self.public_off

    def upload(self, path: Path, metadata: dict) -> str:
        if self.fail_uploads:
            self.fail_uploads -= 1
            raise RuntimeError("cf upload failed")
        self.n += 1
        self.uploads.append((path.name, metadata))
        self.bodies = getattr(self, "bodies", {})
        self.bodies[path.name] = path.read_text(encoding="utf-8")
        assert path.read_text(encoding="utf-8").startswith("# ")
        return f"id{self.n}"

    def find_id(self, key: str) -> str:
        return ""

    def delete(self, item_id: str) -> None:
        self.deletes.append(item_id)


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.lib = self.base / "Library"
        self.att = self.base / "Attachments"
        for d in (self.lib, self.att):
            d.mkdir()
        self.state_path = self.base / "state" / "state.json"
        # Clinical sources read the PC-only owner-approved list; a missing list now stops the run, so give these tests an empty one.
        approvals = self.base / "owner-approved-doc-ids.txt"
        approvals.write_text("# one invented entry so the file has a valid line\nzz-unused\tjosh\t2026-12-19\tprivate\n", encoding="utf-8")
        patcher = mock.patch.object(lcs, "DEFAULT_APPROVALS_FILE", approvals)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = {"sources": [
            {"source": "library", "root": str(self.lib)},
            {"source": "attachments", "root": str(self.att)},
        ]}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str, root: Path | None = None) -> Path:
        p = (root or self.lib) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def run_sync(self, state=None, apply=False, client=None, max_tokens=10**9, allow_mass_delete=False, extractor=lcs.extract_text,
                 allow_label_deletes=False, synced_at="2026-12-13T06:00:00+00:00", allow_legacy_folder=True):
        state = state if state is not None else {"items": {}}
        state["synced_at"] = synced_at
        report = lcs.Report()
        cfg = {**self.config, "cloud_grants": GRANT}  # explicit current private grant (Decision 2A)
        real_mp = lcs.may_publish

        def _mp(record, route, current_grant, approvals=None):
            if allow_legacy_folder and isinstance(record, dict) and record.get("kind") == "folder" and route == "private" and current_grant is True:
                return True, "ok"
            return real_mp(record, route, current_grant, approvals)

        # Keep existing folder-mechanics tests focused on extraction/filter/state while Item1AdmissionAndLabelChangeTests
        # exercises real unmocked may_publish() refusal on folder and router sources.
        with mock.patch.object(lcs, "may_publish", side_effect=_mp):
            keep, readable = lcs.collect(cfg, state, report, state["synced_at"], extractor=extractor, route="private")
            uploads, deletes = lcs.plan(keep, readable, state, report)
            if apply:
                lcs.apply(uploads, deletes, state, report, client or FakeClient(), max_tokens, allow_mass_delete, self.state_path,
                          route="private", grant=lcs.current_grant(cfg, "private"), allow_label_deletes=allow_label_deletes)
        return state, report

    def test_patient_document_skipped_whole_clean_included(self):
        self.write("guide.md", CLEAN)
        self.write("referral.md", PATIENT)
        _, r = self.run_sync()
        self.assertEqual(r.included, {"library": 1})
        self.assertEqual(r.skipped.get("patient_filter_text"), 1)

    def test_patient_name_in_title_skipped(self):
        self.write("Jane Citizen A1234567 letter.md", CLEAN)
        _, r = self.run_sync()
        self.assertEqual(r.skipped.get("patient_filter_meta"), 1)
        self.assertEqual(r.included, {})

    def test_folder_named_like_test_fixtures_is_still_screened(self):
        self.write("tests/fixtures/referral.md", PATIENT)
        _, r = self.run_sync()
        self.assertEqual(r.included, {})

    def test_patient_folders_never_read(self):
        self.write("Patient documents/note.md", CLEAN)
        self.write("Clinical-OCR-2026/page.md", CLEAN)
        self.write("ok/guide.md", CLEAN)
        read: list[Path] = []

        def spy(p: Path) -> str:
            read.append(p)
            return lcs.extract_text(p)

        _, r = self.run_sync(extractor=spy)
        self.assertEqual([p.name for p in read], ["guide.md"])
        self.assertEqual(r.included, {"library": 1})

    def test_wa_health_attachment_skipped_but_library_doc_kept(self):
        # Josh, 19 Dec 2026 13:51 AWST: attachment text is no longer screened for WA Health mentions (the shared core
        # filter is the content check); HARDSTOPS_STRICT=1 restores the marker check.
        text = "From someone@health.wa.gov.au. " + CLEAN
        self.write("memo.md", text, self.att)
        self.write("policy.md", text, self.lib)
        _, r = self.run_sync()
        self.assertIsNone(r.skipped.get("wa_health_attachment"))
        with mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"}):
            _, r = self.run_sync()
        self.assertEqual(r.skipped.get("wa_health_attachment"), 1)
        self.assertEqual(r.included, {"library": 1})

    def test_secrets_and_mail_stores_skipped(self):
        self.write("keys.md", "token ghp_" + "a" * 36 + "\n" + CLEAN)
        self.write("archive.pst", CLEAN)
        _, r = self.run_sync()
        # The shared core filter now flags the token first (patient_filter_*); the secret marker check stays behind it.
        self.assertEqual(sum(v for k, v in r.skipped.items() if k == "secret_marker" or k.startswith("patient_filter_")), 1)
        self.assertEqual(r.skipped.get("excluded_file_type"), 1)

    def test_scans_and_short_files_skipped(self):
        self.write("scan.md", "x" * 50)
        _, r = self.run_sync()
        self.assertEqual(r.skipped.get("too_little_text_or_scan"), 1)

    def test_docx_text_extracted(self):
        p = self.lib / "sop.docx"
        body = "".join(f"<w:p><w:r><w:t>{CLEAN[:80]} {i}</w:t></w:r></w:p>" for i in range(5))
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("word/document.xml", f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
        text = lcs.extract_text(p)
        self.assertIn("Lithium monitoring", text)
        self.assertEqual(text.count("\n\n"), 4)

    def test_dry_run_sends_nothing_and_apply_is_incremental(self):
        self.write("a.md", CLEAN)
        self.write("b.md", CLEAN + " b")
        client = FakeClient()
        state, r = self.run_sync()
        self.assertEqual((r.to_upload, r.uploaded), (2, 0))
        state, r = self.run_sync(state, apply=True, client=client)
        self.assertEqual(r.uploaded, 2)
        self.assertEqual({m["source"] for _, m in client.uploads}, {"library"})
        self.assertTrue(all(k.startswith("library__") and k.endswith(".md") for k, _ in client.uploads))
        # Second run: nothing changed, nothing sent.
        state, r = self.run_sync(state, apply=True, client=client)
        self.assertEqual((r.to_upload, r.uploaded, r.deleted), (0, 0, 0))
        self.assertEqual(r.unchanged, 2)

    def test_removed_file_deleted_and_offline_root_never_empties_copy(self):
        for i in range(10):
            self.write(f"d{i}.md", CLEAN + str(i))
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        (self.lib / "d0.md").unlink()
        state, r = self.run_sync(state, apply=True, client=client)
        self.assertEqual(r.deleted, 1)
        self.assertEqual(len(client.deletes), 1)
        # Drive offline: root missing -> no deletes at all.
        self.config["sources"][0]["root"] = str(self.base / "missing")
        state, r = self.run_sync(state, apply=True, client=client)
        self.assertEqual((r.to_delete, r.deleted), (0, 0))
        self.assertEqual(len(r.missing_roots), 1)

    def test_mass_delete_stops(self):
        for i in range(10):
            self.write(f"d{i}.md", CLEAN + str(i))
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        for i in range(5):
            (self.lib / f"d{i}.md").unlink()
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(state, apply=True, client=client)
        self.assertEqual(client.deletes, [])

    def test_token_cap_stops_before_any_upload(self):
        self.write("a.md", CLEAN)
        client = FakeClient()
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(apply=True, client=client, max_tokens=10)
        self.assertEqual(client.uploads, [])

    def test_router_only_allowed_buckets_never_bucket_3(self):
        root = self.base / "clinical"
        (root / "library").mkdir(parents=True)
        docs = []
        for i, bucket in enumerate(["BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_X", "BUCKET_3_PATIENT", ""]):
            rel = f"library/doc{i}.md"
            (root / rel).write_text(CLEAN + str(i), encoding="utf-8")
            docs.append({"doc_id": f"d{i}", "privacy_bucket": bucket, "verbatim_md": rel})
        docs.append({"doc_id": "escape", "privacy_bucket": "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "verbatim_md": "../../etc/x.md"})
        (root / "guidelines_router.json").write_text(json.dumps({"documents": docs}), encoding="utf-8")
        self.config = {"sources": [{"source": "clinical_library", "kind": "router", "root": str(root),
                                    "allowed_buckets": ["BUCKET_1*", "BUCKET_3*"]}]}
        _, r = self.run_sync()
        self.assertEqual(r.included, {"clinical_library": 1})
        self.assertEqual(r.skipped.get("router_path_outside_library"), 1)
        self.assertEqual(sum(v for k, v in r.skipped.items() if k.startswith("router_bucket_not_allowed")), 3)

    def test_rule_change_rescreens_everything(self):
        p = self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        # Same file, same rules: not even read again.
        read: list[Path] = []
        spy = lambda q: (read.append(q), lcs.extract_text(q))[1]
        state, _ = self.run_sync(state, extractor=spy)
        self.assertEqual(read, [])
        # Rules changed (the item was screened under older rules): read and screened again.
        for v in state["items"].values():
            v["fp"] = "old"
        state, _ = self.run_sync(state, extractor=spy)
        self.assertEqual(read, [p])

    def test_item_screened_under_old_rules_is_rescreened_even_after_partial_runs(self):
        self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        for v in state["items"].values():
            v["fp"] = "old"
        # A run that skips this source must not mark the item as trusted.
        saved = self.config
        self.config = {"sources": [{"source": "attachments", "root": str(self.att)}]}
        state, _ = self.run_sync(state)
        self.config = saved
        self.assertTrue(all(v["fp"] == "old" for v in state["items"].values()))

    def test_rule_change_that_blocks_a_whole_folder_deletes_its_items(self):
        p = self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        # The document now fails screening (simulated by new content plus older rules on record).
        p.write_text(PATIENT, encoding="utf-8")
        for v in state["items"].values():
            v["fp"] = "old"
        client = FakeClient()
        state, r = self.run_sync(state, apply=True, client=client)
        self.assertEqual((r.deleted, state["items"]), (1, {}))

    # ---- spec change vs text change: re-screen locally, re-send only when the outcome differs

    LATER = "2026-12-20T06:00:00+00:00"

    def _old_spec(self, state):
        for v in state["items"].values():
            v["fp"] = "old"  # as if sensitive-patterns.json changed since the upload

    def test_spec_change_same_text_same_outcome_sends_nothing_and_updates_record(self):
        self.write("a.md", CLEAN)
        self.write("b.md", CLEAN + " b")
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        before = {k: dict(v) for k, v in state["items"].items()}
        self.assertTrue(all(v.get("content_sha") for v in before.values()))
        self._old_spec(state)
        # Dry run (later day, so the "Synced:" stamp differs): nothing to send, nothing changed yet.
        state, r = self.run_sync(state, synced_at=self.LATER)
        self.assertEqual((r.to_upload, r.to_delete, r.rescreened_in_place, r.tokens_to_upload), (0, 0, 2, 0))
        self.assertTrue(all(v["fp"] == "old" for v in state["items"].values()))
        # Apply: no upload, no delete, record refreshed in place (same item id and stored copy hash).
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.deleted, len(client.uploads), client.deletes), (0, 0, 2, []))
        fp = lcs.screen_fingerprint()
        for k, v in state["items"].items():
            self.assertEqual(v["fp"], fp)
            self.assertEqual((v["item_id"], v["md_sha"], v["meta"]), (before[k]["item_id"], before[k]["md_sha"], before[k]["meta"]))
        # And the next run does not even read the files again.
        read: list[Path] = []
        spy = lambda q: (read.append(q), lcs.extract_text(q))[1]
        state, r = self.run_sync(state, extractor=spy, synced_at=self.LATER)
        self.assertEqual((read, r.to_upload), ([], 0))

    def test_spec_change_that_now_blocks_a_document_still_deletes_it(self):
        self.write("a.md", CLEAN + " NEWLYFLAGGED")
        self.write("b.md", CLEAN + " b")
        self.write("c.md", CLEAN + " c")
        state, _ = self.run_sync(apply=True)
        self.assertEqual(len(state["items"]), 3)
        self._old_spec(state)
        client = FakeClient()
        real = lcs._blocked
        # The new spec flags one document's text (the mock stands in for the changed patterns file).
        with mock.patch.object(lcs, "_blocked", side_effect=lambda v: ["new_rule"] if "NEWLYFLAGGED" in v else real(v)):
            state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.deleted, r.uploaded, r.rescreened_in_place, len(client.uploads)), (1, 0, 2, 0))
        self.assertEqual(len(state["items"]), 2)
        self.assertFalse(any(v["origin"] == "a.md" for v in state["items"].values()))

    def test_spec_change_blocks_every_document_deletes_all_never_stays_public(self):
        self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        self._old_spec(state)
        client = FakeClient()
        with mock.patch.object(lcs, "_blocked", return_value=["new_rule"]):
            state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.deleted, r.uploaded, r.rescreened_in_place, state["items"]), (1, 0, 0, {}))

    def test_text_change_still_uploads(self):
        p = self.write("a.md", CLEAN)
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        self._old_spec(state)
        p.write_text(CLEAN + " A new sentence about dosing intervals.", encoding="utf-8")
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.rescreened_in_place), (1, 0))
        self.assertEqual(len(client.uploads), 2)
        self.assertEqual(next(iter(state["items"].values()))["fp"], lcs.screen_fingerprint())

    def test_spec_change_with_label_change_uploads_with_new_label(self):
        self.write("a.md", CLEAN)
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        self._old_spec(state)
        for v in state["items"].values():
            v["meta"] = {"screening": "c:B1:0"}  # recorded label differs from the label now decided
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.rescreened_in_place), (1, 0))
        self.assertEqual(client.uploads[-1][1]["screening"], "f:pf")

    def test_record_without_content_hash_falls_back_to_resend_when_source_changed(self):
        p = self.write("a.md", CLEAN)
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        self._old_spec(state)
        for v in state["items"].values():
            v.pop("content_sha", None)
            v["mtime"] = 1  # no content hash and the file's stamp differs: cannot prove "unchanged", so send as before
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.rescreened_in_place), (1, 0))

    def test_old_record_with_unchanged_file_stamp_is_bridged_once(self):
        self.write("a.md", CLEAN)
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        self._old_spec(state)
        for v in state["items"].values():
            v.pop("content_sha", None)  # a record written before this field existed; file untouched, whole text passes again
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.rescreened_in_place), (0, 1))
        self.assertTrue(all(v.get("content_sha") for v in state["items"].values()))

    def test_catalogue_spec_change_same_text_same_label_sends_nothing(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("d1", "SOP", B1, 0, [CLEAN]), ("d2", "Plain", B1, 0, [CLEAN + " two"])])
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        self.assertEqual(len(client.uploads), 2)
        self._old_spec(state)
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.deleted, r.rescreened_in_place, len(client.uploads)), (0, 0, 2, 2))
        self.assertTrue(all(v["fp"].startswith(lcs.screen_fingerprint()) for v in state["items"].values()))
        # Old catalogue record (no content hash), sent whole under skip: same source text is bridged the same way.
        for v in state["items"].values():
            v.pop("content_sha", None)
            v["fp"] = "old:skip"
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.rescreened_in_place), (0, 2))

    def test_catalogue_old_record_sent_in_redact_then_mode_switched_to_skip_is_resent(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("d1", "SOP", B1, 0, [CLEAN])])
        self.config["sources"][0]["patient_match"] = "redact"
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        self.assertTrue(all(v["fp"].endswith(":redact") for v in state["items"].values()))
        for v in state["items"].values():
            v.pop("content_sha", None)  # legacy record; the cloud copy may be the masked text
            v["fp"] = "old:redact"
        self.config["sources"][0]["patient_match"] = "skip"
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.rescreened_in_place), (1, 0))

    def test_catalogue_redact_mode_old_record_is_resent_not_bridged(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("d1", "SOP", B1, 0, [CLEAN])])
        self.config["sources"][0]["patient_match"] = "redact"
        client = FakeClient()
        state, _ = self.run_sync(apply=True, client=client)
        self._old_spec(state)
        for v in state["items"].values():
            v.pop("content_sha", None)  # cannot know whether the old copy was masked: send again
        state, r = self.run_sync(state, apply=True, client=client, synced_at=self.LATER)
        self.assertEqual((r.uploaded, r.rescreened_in_place), (1, 0))

    def test_two_roots_same_relative_path_get_different_keys(self):
        other = self.base / "Other"
        self.write("same.md", CLEAN, self.lib)
        self.write("same.md", CLEAN + " other", other)
        self.config["sources"].append({"source": "library", "root": str(other)})
        client = FakeClient()
        state, r = self.run_sync(apply=True, client=client)
        self.assertEqual(r.uploaded, 2)
        self.assertEqual(len({k for k, _ in client.uploads}), 2)
        # One root offline: the other root's items are untouched, the offline root's are not deleted.
        import shutil
        shutil.rmtree(other)
        state, r = self.run_sync(state, apply=True, client=client)
        self.assertEqual((r.deleted, len(state["items"])), (0, 2))

    def test_root_that_suddenly_yields_nothing_never_deletes(self):
        for i in range(3):
            self.write(f"d{i}.md", CLEAN + str(i))
        state, _ = self.run_sync(apply=True)
        for i in range(3):
            (self.lib / f"d{i}.md").unlink()
        state, r = self.run_sync(state, apply=True)
        self.assertEqual((r.to_delete, r.deleted), (0, 0))
        self.assertTrue(any("no documents found" in m for m in r.missing_roots))

    def test_failed_upload_is_retried_next_run(self):
        p = self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        old_key = next(iter(state["items"]))
        old_sha = state["items"][old_key]["md_sha"]
        tokens_before = lcs.month_tokens_used(state)
        p.write_text(CLEAN + " changed", encoding="utf-8")
        fail_client = FakeClient(fail_uploads=1)
        state, r = self.run_sync(state, apply=True, client=fail_client)
        self.assertEqual(r.upload_errors, 1)
        # SYNC-DOC-09: old live copy stays intact on Cloudflare and in state on upload failure.
        self.assertEqual(fail_client.deletes, [])
        self.assertIn(old_key, state["items"])
        self.assertEqual(state["items"][old_key]["md_sha"], old_sha)
        # Tentative spend was reserved before calling client.upload.
        self.assertGreater(lcs.month_tokens_used(state), tokens_before)
        state, r = self.run_sync(state, apply=True)
        self.assertEqual(r.uploaded, 1)
        self.assertNotEqual(state["items"][old_key]["md_sha"], old_sha)

    def test_public_endpoint_not_confirmed_off_sends_nothing(self):
        self.write("a.md", CLEAN)
        client = FakeClient(public_off=False)
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(apply=True, client=client)
        self.assertEqual(client.uploads, [])

    def test_wa_health_service_names_count_as_markers(self):
        self.write("memo.md", "Fiona Stanley Hospital outpatient clinic memo. " + CLEAN, self.att)
        with mock.patch.dict(os.environ, {"HARDSTOPS_STRICT": "1"}):
            _, r = self.run_sync()
        self.assertEqual(r.skipped.get("wa_health_attachment"), 1)

    def test_shipped_config_keeps_attachments_off(self):
        cfg = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
        att = [s for s in cfg["sources"] if s["source"] == "attachments"]
        self.assertTrue(att and all(s.get("enabled") is False for s in att))
        clin = [s for s in cfg["sources"] if s["source"] == "clinical_library"]
        self.assertTrue(clin and all(not any(b.upper().startswith("BUCKET_3") for b in s["allowed_buckets"]) for s in clin))
        # Josh, 14 Dec 2026: full clinical library from the RAG's own catalogue; his Drive folder decides (no filter).
        self.assertTrue(all(s.get("kind") == "rag_store" and s.get("require_source_under") for s in clin))

    def test_disabled_sources_in_shipped_config_are_never_read(self):
        cfg = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
        roots = {}
        for i, s in enumerate(cfg["sources"]):
            if s.get("kind", "folder") != "folder":
                continue
            r = self.base / f"root{i}"
            self.write("guide.md", CLEAN, r)
            roots[i] = r
            s["root"] = str(r)
        self.config = {"sources": [s for i, s in enumerate(cfg["sources"]) if i in roots]}
        read: list[Path] = []

        def spy(p: Path) -> str:
            read.append(p)
            return lcs.extract_text(p)

        self.run_sync(extractor=spy)
        disabled = {str(roots[i]) for i, s in enumerate(cfg["sources"]) if i in roots and s.get("enabled") is False}
        self.assertTrue(disabled)
        self.assertFalse([p for p in read if any(str(p).startswith(d) for d in disabled)])

    def test_symlinked_file_is_not_followed(self):
        secret = self.write("Patient documents/note.md", CLEAN, self.base)
        link = self.lib / "looks-fine.md"
        try:
            link.symlink_to(secret)
        except OSError:
            self.skipTest("symlinks not available")
        _, r = self.run_sync()
        self.assertEqual(r.included, {})

    def test_read_failure_keeps_previous_cloud_copy(self):
        self.write("guide.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        self.assertEqual(len(state["items"]), 1)
        (self.lib / "guide.md").write_text(CLEAN + " changed", encoding="utf-8")

        def broken(p: Path) -> str:
            raise OSError("locked")

        client = FakeClient()
        state, r = self.run_sync(state=state, apply=True, client=client, extractor=broken)
        self.assertEqual(r.skipped.get("extract_failed"), 1)
        self.assertEqual(client.deletes, [])
        self.assertEqual(len(state["items"]), 1)

    def test_refused_content_deleted_even_when_run_stops(self):
        self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        self.write("a.md", PATIENT)
        client = FakeClient(public_off=False)
        self.write("new.md", CLEAN + " new")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(state=state, apply=True, client=client)
        self.assertEqual(client.deletes, ["id1"])
        self.assertEqual(client.uploads, [])

    def test_router_root_that_is_a_link_works(self):
        real = self.base / "clin_real"
        (real / "docs").mkdir(parents=True)
        (real / "docs" / "g.md").write_text(CLEAN, encoding="utf-8")
        (real / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "g", "privacy_bucket": "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "verbatim_md": "docs/g.md"}]}), encoding="utf-8")
        link = self.base / "clin_link"
        try:
            link.symlink_to(real, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks not available")
        self.config = {"sources": [{"source": "clinical_library", "kind": "router", "root": str(link),
                                    "allowed_buckets": ["BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"]}]}
        _, r = self.run_sync()
        self.assertEqual(r.included, {"clinical_library": 1})

    def make_catalogue(self, docs, layout_ok=True):
        import sqlite3
        root = self.base / "clin"
        root.mkdir(exist_ok=True)
        db = root / "guidelines_catalog.sqlite"
        db.unlink(missing_ok=True)
        con = sqlite3.connect(db)
        if layout_ok:
            con.execute("CREATE TABLE documents (doc_id TEXT, title TEXT, privacy_bucket TEXT, phi_flags INTEGER)")
        else:
            con.execute("CREATE TABLE documents (doc_id TEXT, title TEXT, privacy_bucket TEXT)")
        con.execute("CREATE TABLE parent_sections (parent_id TEXT, doc_id TEXT, ordinal INTEGER, parent_section_text TEXT)")
        for did, title, bucket, phi, sections in docs:
            if layout_ok:
                con.execute("INSERT INTO documents VALUES (?,?,?,?)", (did, title, bucket, phi))
            else:
                con.execute("INSERT INTO documents VALUES (?,?,?)", (did, title, bucket))
            for i, t in enumerate(sections):
                con.execute("INSERT INTO parent_sections VALUES (?,?,?,?)", (f"{did}_{i}", did, i, t))
        con.commit(); con.close()
        self.config = {"sources": [{"source": "clinical_library", "kind": "rag_store", "root": str(root),
                                    "allowed_buckets": ["BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"]}]}

    def test_rag_store_reads_whole_documents_and_screens_them(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([
            ("d1", "Lithium guideline", B1, 0, ["Part one. " + CLEAN, "Part two. " + CLEAN]),
            ("d2", "Restricted", "BUCKET_3_PATIENT", 0, [CLEAN]),
            ("d3", "Flagged", B1, 2, [CLEAN]),
            ("d4", "Letter", B1, 0, [PATIENT]),
            ("d5", "No text", B1, 0, []),
        ])
        state, r = self.run_sync(apply=True)
        self.assertEqual(r.included, {"clinical_library": 1})
        self.assertEqual(r.skipped.get("catalogue_phi_flags_not_zero_or_missing"), 1)
        self.assertEqual(r.skipped.get("catalogue_no_text"), 1)
        self.assertEqual(r.skipped.get("patient_filter_text"), 1)
        self.assertTrue(any(k.startswith("catalogue_bucket_not_allowed") for k in r.skipped))
        (item,) = state["items"].values()
        self.assertEqual(item["origin"], "d1")
        # Second run, nothing changed: nothing re-uploaded, nothing deleted.
        client = FakeClient()
        state, r = self.run_sync(state=state, apply=True, client=client)
        self.assertEqual((client.uploads, client.deletes), ([], []))
        # Document removed from the catalogue: its cloud item goes (with the guard flag, it is the only one).
        self.make_catalogue([("d9", "Other", B1, 0, [CLEAN])])
        state, r = self.run_sync(state=state, apply=True, client=client, allow_mass_delete=True)
        self.assertEqual(r.deleted, 1)

    def test_rag_store_rebucketed_documents_removed_despite_guard(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([(f"d{i}", f"Doc {i}", B1, 0, [CLEAN + str(i)]) for i in range(5)])
        state, _ = self.run_sync(apply=True)
        self.assertEqual(len(state["items"]), 5)
        self.make_catalogue([(f"d{i}", f"Doc {i}", "BUCKET_3_PATIENT" if i else B1, 0, [CLEAN + str(i)]) for i in range(5)])
        client = FakeClient()
        # B3 items already in the cloud are removed at once, past the 20% guard (as on main).
        state, r = self.run_sync(state=state, apply=True, client=client)
        self.assertEqual(len(client.deletes), 4)
        self.assertEqual(len(state["items"]), 1)

    def test_rag_store_hold_list_neither_uploads_nor_deletes(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([(f"d{i}", f"Doc {i}", B1, 0, [CLEAN + str(i)]) for i in range(5)])
        state, _ = self.run_sync(apply=True)
        self.assertEqual(len(state["items"]), 5)
        # d1 and d2 re-labelled B3; josh holds d1 as it is (20 Dec 2026), d2 is not held.
        self.make_catalogue([(f"d{i}", f"Doc {i}", "BUCKET_3_PATIENT" if i in (1, 2) else B1, 0, [CLEAN + str(i)])
                             for i in range(5)] + [("d9", "New", B1, 0, [CLEAN + "9"])])
        hold = self.base / "hold.txt"
        hold.write_text("# Josh: leave in cloud\nd1\nd9\n", encoding="utf-8")
        self.config["sources"][0]["hold_doc_ids_file"] = str(hold)
        client = FakeClient()
        state, r = self.run_sync(state=state, apply=True, client=client)
        origins = sorted(v["origin"] for v in state["items"].values())
        self.assertEqual(origins, ["d0", "d1", "d3", "d4"])  # d1 held in place, d2 removed, d9 held out (not sent)
        self.assertEqual(len(client.deletes), 1)
        self.assertEqual(r.skipped.get("held_by_josh"), 2)
        self.assertEqual(len(r.josh_hold_keys), 1)
        self.assertEqual(r.held_label_changes, 1)  # d1 changed B1 -> B3 while held: flagged, NOT deleted
        self.assertEqual(r.held_label_change_reasons.get("catalogue_bucket_not_allowed:BUCKET_3"), 1)
        self.assertTrue(any(reason.startswith("held_label_change:") and did == "d1" for reason, did in r.skipped_paths))

    def test_rag_store_hold_list_unreadable_fails_closed(self):
        self.make_catalogue([("d1", "Doc", "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", 0, [CLEAN])])
        self.config["sources"][0]["hold_doc_ids_file"] = str(self.base / "missing-hold.txt")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_rag_store_reads_newest_generation_with_stable_ids(self):
        import shutil
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("d1", "Doc", B1, 0, [CLEAN])])
        state, _ = self.run_sync(apply=True)
        (key,) = state["items"]
        rid = state["items"][key]["root_id"]
        root = self.base / "clin"
        self.config["sources"][0]["latest_generation_dir"] = "generations"
        # The pipeline moves the catalogue into dated generation folders; an older one holds a stale B3 label.
        old = root / "generations" / "20261201T000000Z_aaaa"
        new = root / "generations" / "20261217T034529Z_bbbb"
        old.mkdir(parents=True); new.mkdir(parents=True)
        shutil.copy(root / "guidelines_catalog.sqlite", new / "guidelines_catalog.sqlite")
        (root / "guidelines_catalog.sqlite").rename(old / "guidelines_catalog.sqlite")
        import sqlite3
        con = sqlite3.connect(old / "guidelines_catalog.sqlite")
        con.execute("UPDATE documents SET privacy_bucket='BUCKET_3_PATIENT'"); con.commit(); con.close()
        # A stale top-level router must not be mixed in; the generation has its own.
        (root / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "d1", "privacy_bucket": "BUCKET_2_X", "phi_flags": 0}]}), encoding="utf-8")
        (new / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "d1", "privacy_bucket": B1, "phi_flags": 0}]}), encoding="utf-8")
        (root / "backup-copy").mkdir()  # not a generation name: never chosen
        shutil.copy(old / "guidelines_catalog.sqlite", root / "backup-copy" / "guidelines_catalog.sqlite")
        client = FakeClient()
        state, r = self.run_sync(state=state, apply=True, client=client)
        self.assertEqual(r.generation, new.name)
        self.assertEqual((client.uploads, client.deletes), ([], []))
        self.assertEqual(list(state["items"]), [key])
        self.assertEqual(state["items"][key]["root_id"], rid)
        # A label file the root has but the generation lacks stops the run.
        (new / "guidelines_router.json").unlink()
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(state=state)
        (new / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "d1", "privacy_bucket": B1, "phi_flags": 0}]}), encoding="utf-8")
        # Rolled back to an older generation than last synced: the run stops.
        shutil.rmtree(new)
        shutil.copy(root / "guidelines_router.json", old / "guidelines_router.json")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(state=state)

    def _gen_setup(self):
        import shutil
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("d1", "Doc", B1, 0, [CLEAN])])
        root = self.base / "clin"
        self.config["sources"][0]["latest_generation_dir"] = "generations"
        old = root / "generations" / "20261217T034529Z_14835b0fce9d"
        fixed = root / "generations" / "20261217T034529Z_14835b0fce9d-textrepair-20261220"
        old.mkdir(parents=True); fixed.mkdir(parents=True)
        shutil.copy(root / "guidelines_catalog.sqlite", old / "guidelines_catalog.sqlite")
        shutil.copy(root / "guidelines_catalog.sqlite", fixed / "guidelines_catalog.sqlite")
        (root / "guidelines_catalog.sqlite").unlink()
        return root, old, fixed

    def test_generation_suffix_variant_name_is_accepted_and_newest(self):
        root, old, fixed = self._gen_setup()
        _, r = self.run_sync()
        self.assertEqual(r.generation, fixed.name)

    def test_generation_pointer_wins_over_newest_by_name(self):
        root, old, fixed = self._gen_setup()
        (root / "current_generation.json").write_text(json.dumps({"version": old.name}), encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.generation, old.name)
        # a path-shaped value uses only its last component
        (root / "current_generation.json").write_text(
            json.dumps({"generation": "generations\\" + fixed.name}), encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.generation, fixed.name)

    def test_generation_pointer_real_release_gate_shape_uses_corpus_dir(self):
        root, old, fixed = self._gen_setup()
        (root / "current_generation.json").write_text(json.dumps({
            "generation_id": old.name, "index_generation_id": "x", "switched_at_utc": "2026-12-20T09:47:00Z",
            "corpus_dir": "C:\\synthetic\\catalogue\\generations\\" + fixed.name,
            "previous_generation_id": old.name, "previous_corpus_dir": "C:\\synthetic\\" + old.name, "note": "synthetic"}),
            encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.generation, fixed.name)

    def test_generation_pointer_to_missing_folder_fails_closed(self):
        root, old, fixed = self._gen_setup()
        (root / "current_generation.json").write_text(json.dumps({"version": "20261230T000000Z_ffff"}), encoding="utf-8")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_generation_pointer_bad_json_or_traversal_fails_closed(self):
        root, old, fixed = self._gen_setup()
        for text in ("{not json", json.dumps({"other": 1}), json.dumps({"version": ".."})):
            (root / "current_generation.json").write_text(text, encoding="utf-8")
            with self.assertRaises(lcs.FailClosed):
                self.run_sync()

    def test_generation_pointer_that_is_a_directory_fails_closed(self):
        root, old, fixed = self._gen_setup()
        (root / "current_generation.json").mkdir()
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_bad_env_cap_does_not_block_explicit_flags_or_help(self):
        import io, os, contextlib
        from unittest import mock
        with mock.patch.dict(os.environ, {"LIBRARY_SYNC_MAX_TOKENS": "invalid", "LIBRARY_SYNC_MONTHLY_TOKEN_CAP": "invalid"}):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as cm:
                lcs.main(["--help"])
            self.assertEqual(cm.exception.code, 0)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = lcs.main(["--state-dir", str(self.base / "st2"), "--config", str(self.base / "missing.json")])
            self.assertEqual(code, 3)
            self.assertIn("fail_closed", out.getvalue())

    def test_token_caps_env_default_and_hard_ceiling(self):
        import os
        from unittest import mock
        # Josh, 25 Dec 2026: paid usage is allowed by default, up to the owner ceiling.
        self.assertEqual(lcs.env_token_cap("LIBRARY_SYNC_TEST_UNSET"), lcs.HARD_OWNER_TOKEN_CEILING)
        with mock.patch.dict(os.environ, {"LIBRARY_SYNC_TEST_CAP": "25_000_000"}):
            self.assertEqual(lcs.env_token_cap("LIBRARY_SYNC_TEST_CAP"), 25_000_000)
        with mock.patch.dict(os.environ, {"LIBRARY_SYNC_TEST_CAP": "abc"}):
            with self.assertRaises(lcs.FailClosed):
                lcs.env_token_cap("LIBRARY_SYNC_TEST_CAP")
        with self.assertRaises(SystemExit):
            lcs.main(["--state-dir", str(self.base / "st"), "--max-tokens", str(lcs.HARD_OWNER_TOKEN_CEILING + 1)])

    def test_one_off_december_ceiling_needs_asking_for_and_ends_with_the_month(self):
        import contextlib
        import datetime as dt
        import io
        from unittest import mock
        utc = dt.timezone.utc
        self.assertEqual(lcs.monthly_ceiling(dt.datetime(2026, 12, 31, 15, 59, tzinfo=utc)), 90_000_000)
        for other in (dt.datetime(2026, 12, 31, 16, 0, tzinfo=utc), dt.datetime(2026, 11, 30, 15, 59, tzinfo=utc),
                      dt.datetime(2027, 12, 26, tzinfo=utc)):
            self.assertEqual(lcs.monthly_ceiling(other), 52_000_000)
        self.assertEqual(lcs.DEFAULT_TOKEN_CAP, 52_000_000)
        base = ["--state-dir", str(self.base / "st3"), "--config", str(self.base / "missing.json")]

        def code(month, *flags):
            with mock.patch.object(lcs, "perth_month", lambda now=None: month), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try:
                    return lcs.main(base + list(flags))
                except SystemExit as e:
                    return e.code
                except FileNotFoundError:
                    return "accepted"  # past the limits; stops on the missing settings file
        self.assertEqual(code("2026-12", "--monthly-token-cap", "90000000"), "accepted")
        self.assertEqual(code("2026-12", "--monthly-token-cap", "90000001"), 2)
        self.assertEqual(code("2027-01", "--monthly-token-cap", "90000000"), 2)
        self.assertEqual(code("2026-12", "--max-tokens", "52000001"), 2)

    def test_one_off_ceiling_is_checked_again_when_the_upload_starts(self):
        import datetime as dt
        from unittest import mock

        def go(when, month):
            report = lcs.Report()
            report.tokens_to_upload = 1000
            client = type("C", (), {"public_endpoint_off": lambda self: True})()
            state = {"items": {}, "tokens_by_month": {month: 60_000_000}}
            with mock.patch.object(lcs, "may_publish", return_value=(True, "")):
                lcs.apply([mock.MagicMock()], [], state, report, client, 52_000_000, False,
                          self.base / "s.json", 1, monthly_cap=90_000_000, now=when)
        utc = dt.timezone.utc
        with self.assertRaisesRegex(lcs.FailClosed, "52,000,000"):
            go(dt.datetime(2027, 1, 2, tzinfo=utc), "2027-01")

    def test_rag_store_generation_dir_missing_fails_closed_unless_opted_in(self):
        self.make_catalogue([("d1", "Doc", "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", 0, [CLEAN])])
        self.config["sources"][0]["latest_generation_dir"] = "generations"
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()
        self.config["sources"][0]["generation_fallback_to_root"] = True
        _, r = self.run_sync()
        self.assertEqual((r.generation, r.included), ("", {"clinical_library": 1}))

    def test_rag_store_hold_list_empty_fails_closed_and_keeps_dropped_ids(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([(f"d{i}", f"Doc {i}", B1, 0, [CLEAN + str(i)]) for i in range(5)])
        state, _ = self.run_sync(apply=True)
        hold = self.base / "hold.txt"
        hold.write_text("# only a note\n", encoding="utf-8")
        self.config["sources"][0]["hold_doc_ids_file"] = str(hold)
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(state=state)
        # A held id that has left the catalogue is still not deleted.
        hold.write_text("d4\n", encoding="utf-8")
        self.make_catalogue([(f"d{i}", f"Doc {i}", B1, 0, [CLEAN + str(i)]) for i in range(4)])
        self.config["sources"][0]["hold_doc_ids_file"] = str(hold)
        client = FakeClient()
        state, r = self.run_sync(state=state, apply=True, client=client)
        self.assertEqual(client.deletes, [])
        self.assertEqual(len(state["items"]), 5)

    def make_folder_catalogue(self, docs):
        """Catalogue with a source_path column; docs = (doc_id, title, bucket, source_path, text)."""
        import sqlite3
        root = self.base / "clin"
        root.mkdir(exist_ok=True)
        db = root / "guidelines_catalog.sqlite"
        db.unlink(missing_ok=True)
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE documents (doc_id TEXT, title TEXT, privacy_bucket TEXT, phi_flags INTEGER, source_path TEXT)")
        con.execute("CREATE TABLE parent_sections (parent_id TEXT, doc_id TEXT, ordinal INTEGER, parent_section_text TEXT)")
        for did, title, bucket, sp, text in docs:
            con.execute("INSERT INTO documents VALUES (?,?,?,?,?)", (did, title, bucket, 0, sp))
            con.execute("INSERT INTO parent_sections VALUES (?,?,?,?)", (f"{did}_0", did, 0, text))
        con.commit(); con.close()
        return root

    def folder_config(self, root, folder, **extra):
        src = {"source": "clinical_library", "kind": "rag_store", "root": str(root), "patient_match": "off",
               "allowed_buckets": ["BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"], "require_source_under": [str(folder)]}
        src.update(extra)
        self.config = {"sources": [src]}

    def test_off_mode_no_filter_but_only_files_in_drive_folder(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        drive = self.base / "Drive" / "RAG"
        (drive / "sub").mkdir(parents=True)
        other = self.base / "Elsewhere"
        other.mkdir()
        for f in (drive / "a.pdf", drive / "sub" / "b.pdf", drive / "p.pdf", other / "c.pdf"):
            f.write_text("x")
        link = drive / "sneaky"
        try:
            link.symlink_to(other, target_is_directory=True)
            has_link = True
        except OSError:
            has_link = False
        root = self.make_folder_catalogue([
            ("d1", "In folder", B1, str(drive / "a.pdf"), CLEAN),
            ("d2", "Relative", B1, "sub/b.pdf", CLEAN),
            ("d3", "Patient text, no filter", B1, str(drive / "p.pdf"), PATIENT),
            ("d4", "Outside", B1, str(other / "c.pdf"), CLEAN),
            ("d5", "Gone", B1, str(drive / "gone.pdf"), CLEAN),
            ("d6", "No path", B1, None, CLEAN),
            ("d7", "Escapes", B1, str(drive / ".." / ".." / "Elsewhere" / "c.pdf"), CLEAN),
            ("d8", "Bucket 3", "BUCKET_3_PATIENT", str(drive / "a.pdf"), CLEAN),
            ("d9", "Via link", B1, str(drive / "sneaky" / "c.pdf"), CLEAN),
        ])
        self.folder_config(root, drive)
        state, r = self.run_sync(apply=True)
        self.assertEqual(r.included, {"clinical_library": 3})
        self.assertEqual(sorted(v["origin"] for v in state["items"].values()), ["d1", "d2", "d3"])
        self.assertEqual(r.skipped.get("source_outside_allowed_folder"), 2 + (1 if has_link else 0))
        self.assertEqual(r.skipped.get("source_file_not_in_folder_now"), 1 if has_link else 2)
        self.assertEqual(r.skipped.get("source_path_missing"), 1)
        self.assertTrue(any(k.startswith("catalogue_bucket_not_allowed") for k in r.skipped))
        self.assertFalse(any(k.startswith("patient_filter") for k in r.skipped))
        self.assertEqual(r.redacted, 0)
        # Josh removes a file from the folder: its cloud copy goes, even past the delete guard.
        (drive / "a.pdf").unlink()
        client = FakeClient()
        state, r = self.run_sync(state=state, apply=True, client=client)
        self.assertEqual(len(client.deletes), 1)
        self.assertEqual(sorted(v["origin"] for v in state["items"].values()), ["d2", "d3"])

    def test_off_mode_paths_from_drive_catalogue_json(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        drive = self.base / "Drive" / "Clinical-OCR-Library"
        (drive / "01_Public" / "org" / "doc1").mkdir(parents=True)
        (drive / "02_Local" / "org" / "doc2").mkdir(parents=True)
        root = self.make_folder_catalogue([(f"d{i}", f"T{i}", B1, None, CLEAN + str(i)) for i in range(1, 6)])
        records = [{"doc_id": "d1", "rel_path": "01_Public\\org\\doc1"},
                   {"doc_id": "d2", "rel_path": "02_Local/org/doc2"},
                   {"doc_id": "d3", "rel_path": "01_Public/org/gone"},
                   {"doc_id": "d4", "rel_path": "../outside"},
                   {"doc_id": "d1x", "rel_path": "."}]
        for shape in ("list", "wrapped", "keyed"):
            data = (records if shape == "list" else {"version": 2, "records": records} if shape == "wrapped"
                    else {r["doc_id"]: {"rel_path": r["rel_path"]} for r in records})
            (root / "drive_catalog_cache.json").write_text(json.dumps(data), encoding="utf-8")
            self.folder_config(root, drive, source_path_map={"file": "drive_catalog_cache.json"})
            state, r = self.run_sync()
            self.assertEqual(r.included, {"clinical_library": 2}, shape)
            self.assertEqual(r.skipped.get("source_file_not_in_folder_now"), 1, shape)
            self.assertEqual(r.skipped.get("source_outside_allowed_folder"), 1, shape)
            self.assertEqual(r.skipped.get("source_path_missing"), 1, shape)  # d5 has no record
        # Unreadable or empty catalogue: stop.
        (root / "drive_catalog_cache.json").write_text("[]", encoding="utf-8")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()
        (root / "drive_catalog_cache.json").unlink()
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_same_prefix_sibling_folder_is_refused(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        drive = self.base / "Drive" / "Clinical-OCR-Library"
        sibling = self.base / "Drive" / "Clinical-OCR-Library-Master"
        (drive / "in").mkdir(parents=True)
        (sibling / "x").mkdir(parents=True)
        root = self.make_folder_catalogue([(f"d{i}", f"T{i}", B1, None, CLEAN + str(i)) for i in range(1, 4)])
        records = [{"doc_id": "d1", "rel_path": "in"},                                   # inside: accepted
                   {"doc_id": "d2", "rel_path": "../Clinical-OCR-Library-Master/x"},     # sibling sharing the name prefix
                   {"doc_id": "d3", "rel_path": str(sibling / "x")}]                     # same, as an absolute path
        (root / "drive_catalog_cache.json").write_text(json.dumps({"documents": records}), encoding="utf-8")
        self.folder_config(root, drive, source_path_map={"file": "drive_catalog_cache.json"})
        state, r = self.run_sync(apply=True)
        self.assertEqual(r.included, {"clinical_library": 1})
        self.assertEqual(sorted(v["origin"] for v in state["items"].values()), ["d1"])
        self.assertEqual(r.skipped.get("source_outside_allowed_folder"), 2)

    def test_norm_and_inside_windows_and_unc_paths(self):
        """Windows semantics are forced (ntpath, PureWindowsPath) so this runs the same on Linux CI."""
        import ntpath
        from pathlib import PureWindowsPath as W
        from unittest import mock
        with mock.patch.object(lcs.os, "path", ntpath):
            n = lcs._norm
            # drive-letter case and slash direction collapse; trailing separators go
            self.assertEqual(n(W("C:\\Drive\\Lib\\")), n(W("c:/drive/LIB")))
            self.assertEqual(n(W("D:\\Lib")), "d:\\lib")
            # extended-length prefixes are stripped, for drive and UNC forms
            self.assertEqual(n(W("\\\\?\\C:\\Drive\\Lib")), n(W("c:\\drive\\lib")))
            self.assertEqual(n(W("\\\\?\\UNC\\Server\\Share\\Lib")), n(W("\\\\server\\share\\lib")))
            self.assertTrue(n(W("\\\\Server\\Share\\Lib")).startswith("\\\\server\\share"))
            # containment on the normalised form
            self.assertTrue(lcs._inside(W("c:/DRIVE/lib/sub/doc"), W("C:\\Drive\\Lib")))
            self.assertTrue(lcs._inside(W("\\\\?\\UNC\\Server\\Share\\Lib\\a"), W("\\\\server\\share\\lib")))
            self.assertFalse(lcs._inside(W("C:\\Drive\\Lib-Master\\x"), W("C:\\Drive\\Lib")))  # same-prefix sibling
            self.assertFalse(lcs._inside(W("D:\\Drive\\Lib\\x"), W("C:\\Drive\\Lib")))          # other drive
            self.assertFalse(lcs._inside(W("\\\\server\\other\\lib\\x"), W("\\\\server\\share\\lib")))

    def test_keyed_path_map_with_key_and_doc_id_disagreeing_refuses_both(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        drive = self.base / "Drive" / "Clinical-OCR-Library"
        (drive / "in" / "a").mkdir(parents=True)
        (drive / "in" / "b").mkdir(parents=True)
        root = self.make_folder_catalogue([(i, f"T{i}", B1, None, CLEAN + i) for i in ("d1", "d2", "k2")])
        # d1 is consistent; the second entry is keyed "k2" but its record says doc_id "d2"
        data = {"d1": {"doc_id": "d1", "rel_path": "in/a"}, "k2": {"doc_id": "d2", "rel_path": "in/b"}}
        (root / "drive_catalog_cache.json").write_text(json.dumps({"documents": data}), encoding="utf-8")
        self.assertEqual(lcs._load_path_map(root, {"file": "drive_catalog_cache.json", "records_key": "documents"})["k2"], "")
        self.assertEqual(lcs._load_path_map(root, {"file": "drive_catalog_cache.json", "records_key": "documents"})["d2"], "")
        self.folder_config(root, drive, source_path_map={"file": "drive_catalog_cache.json", "records_key": "documents"})
        state, r = self.run_sync(apply=True)
        self.assertEqual(sorted(v["origin"] for v in state["items"].values()), ["d1"])
        self.assertEqual(r.skipped.get("source_path_missing"), 2)  # d2 and k2 both refused

    def test_off_mode_exclusion_list(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        drive = self.base / "Drive"
        drive.mkdir()
        for n in ("a", "b"):
            (drive / f"{n}.pdf").write_text("x")
        root = self.make_folder_catalogue([("d1", "x", B1, str(drive / "a.pdf"), CLEAN),
                                           ("d2", "y", B1, str(drive / "b.pdf"), CLEAN + "2")])
        ex = self.base / "exclude.txt"
        self.folder_config(root, drive, exclude_doc_ids_file=str(ex))
        with self.assertRaises(lcs.FailClosed):  # named but missing: stop
            self.run_sync()
        ex.write_text("# flagged guide\n d2 \n", encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.included, {"clinical_library": 1})
        self.assertEqual(r.skipped.get("excluded_by_josh"), 1)

    def test_shipped_sources_json_clinical_rule(self):
        cfg = json.loads((Path(lcs.__file__).parent / "sources.json").read_text(encoding="utf-8"))
        (clin,) = [s for s in cfg["sources"] if s["source"] == "clinical_library"]
        self.assertEqual(clin["patient_match"], "off")
        self.assertTrue(clin["require_source_under"] and clin["source_path_map"] and clin["exclude_doc_ids_file"])
        others = [s for s in cfg["sources"] if s["source"] != "clinical_library"]
        self.assertTrue(all(s.get("patient_match", "skip") == "skip" for s in others))

    def test_off_mode_fails_closed_without_folder_rule_or_reachable_folder(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        drive = self.base / "Drive"
        drive.mkdir()
        root = self.make_folder_catalogue([("d1", "x", B1, str(drive / "a.pdf"), CLEAN)])
        self.folder_config(root, drive)
        del self.config["sources"][0]["require_source_under"]
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()
        self.folder_config(root, self.base / "Missing")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()
        self.folder_config(root, drive, source_path_column="nope")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_off_mode_only_for_clinical_catalogue(self):
        self.config = {"sources": [{"source": "library", "kind": "folder", "root": str(self.base),
                                    "patient_match": "off", "require_source_under": [str(self.base)]}]}
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_off_mode_still_refuses_secrets(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        drive = self.base / "Drive"
        drive.mkdir()
        (drive / "a.pdf").write_text("x")
        root = self.make_folder_catalogue([("d1", "x", B1, str(drive / "a.pdf"),
                                            CLEAN + "\n-----BEGIN PRIVATE KEY-----\nabc")])
        self.folder_config(root, drive)
        _, r = self.run_sync()
        self.assertEqual(r.skipped.get("secret_marker"), 1)

    def test_rag_store_unknown_layout_fails_closed(self):
        self.make_catalogue([("d1", "x", "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", 0, [CLEAN])], layout_ok=False)
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_public_and_health_service_labels_count_as_health_service_and_b3_stays_immediate(self):
        B1, B2 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_X"
        self.make_catalogue([("d1", "Agree", B1, 0, [CLEAN]), ("d2", "B1 vs B2", B1, 0, [CLEAN + " two"]),
                             ("d3", "B1 vs B3", B1, 0, [CLEAN + " three"]), ("d4", "B1 vs junk", B1, 0, [CLEAN + " four"])])
        (self.base / "clin" / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "d1", "privacy_bucket": B1, "phi_flags": 0}, {"doc_id": "d2", "privacy_bucket": B2, "phi_flags": 0},
            {"doc_id": "d3", "privacy_bucket": "BUCKET_3_PATIENT", "phi_flags": 0},
            {"doc_id": "d4", "privacy_bucket": "WHATEVER", "phi_flags": 0}]}), encoding="utf-8")
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        state, r = self.run_sync(apply=True)
        # d2 (B1 vs B2) goes up as B2, never B1; d4 (B1 vs junk) stays refused as ambiguous; d3 counts as B3 and is refused.
        self.assertEqual({v["origin"]: v["meta"].get(lcs.SCREENING_FIELD) for v in state["items"].values()}, {"d1": "c:B1:0", "d2": "c:B2:0"})
        self.assertEqual(r.label_conflicts_resolved, 2)  # d2 and d3
        self.assertEqual(r.skipped.get("catalogue_bucket_not_allowed:ambiguous"), 1)  # d4
        self.assertEqual(r.skipped.get("catalogue_bucket_not_allowed:BUCKET_3"), 1)  # d3
        self.assertIn("d3", r.refused_origins)
        self.assertIn("d4", r.guarded_origins)
        self.assertEqual(lcs.summary(r, False)["label_conflicts_resolved"], 2)

    def test_resolve_label_conflict_helper(self):
        B1, B2 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_X"
        resolved, was = lcs.resolve_label_conflict({B1, B2})
        self.assertEqual((resolved, was), ({B2}, True))
        self.assertEqual(lcs.resolve_label_conflict({B1}), ({B1}, False))
        self.assertEqual(lcs.resolve_label_conflict({B1, ""}), ({B1, ""}, False))      # blank: stays refused
        self.assertEqual(lcs.resolve_label_conflict({B1, "oops"}), ({B1, "oops"}, False))  # unknown: stays refused
        self.assertEqual(lcs.resolve_label_conflict(set()), (set(), False))

    def test_generation_falls_back_to_root_manifest_prev(self):
        import shutil
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("d1", "Doc", B1, 0, [CLEAN])])
        root = self.base / "clin"
        self.config["sources"][0]["latest_generation_dir"] = "generations"
        new = root / "generations" / "20261217T034529Z_bbbb"
        new.mkdir(parents=True)
        (root / "guidelines_catalog.sqlite").rename(new / "guidelines_catalog.sqlite")
        # manifest_prev.json exists only at the root, beside generations\.
        (root / "diffs").mkdir()
        mp = root / "diffs" / "manifest_prev.json"
        mp.write_text(json.dumps({"documents": {"d1": {"doc_id": "d1", "phi_flags": 0, "cloud_eligible": True}}}), encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.generation, new.name)
        self.assertEqual(r.included, {"clinical_library": 1})
        self.assertIn("diffs/manifest_prev.json", r.label_sources)
        # The root-only file still screens: not cloud eligible refuses the document.
        mp.write_text(json.dumps({"documents": {"d1": {"doc_id": "d1", "phi_flags": 0, "cloud_eligible": False}}}), encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.included, {})
        # A generation copy wins over the root one; other root-only label files still fail closed when missing.
        (new / "diffs").mkdir()
        shutil.copy(mp, new / "diffs" / "manifest_prev.json")
        (new / "diffs" / "manifest_prev.json").write_text(json.dumps({"documents": {
            "d1": {"doc_id": "d1", "phi_flags": 0, "cloud_eligible": True}}}), encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.included, {"clinical_library": 1})
        (root / "http_manifest_cache.json").write_text(json.dumps({"scan_index": {}}), encoding="utf-8")
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def make_real_layout(self, docs, chunks=None, router=None):
        """The PC's real layout: no labels in sqlite; labels in the chunk parquet and/or the router."""
        import sqlite3
        root = self.base / "clin"
        root.mkdir(exist_ok=True)
        db = root / "guidelines_catalog.sqlite"
        db.unlink(missing_ok=True)
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE documents (doc_id TEXT, title TEXT, organisation TEXT)")
        con.execute("CREATE TABLE parent_sections (parent_id TEXT, doc_id TEXT, section_path TEXT, parent_section_text TEXT)")
        for did, title, sections in docs:
            con.execute("INSERT INTO documents VALUES (?,?,?)", (did, title, "WA"))
            for i, t in enumerate(sections):
                con.execute("INSERT INTO parent_sections VALUES (?,?,?,?)", (f"{did}_{i:03d}", did, "s", t))
        con.commit(); con.close()
        if chunks is not None:
            import pyarrow as pa, pyarrow.parquet as pq
            pq.write_table(pa.table(chunks), root / "guidelines_chunks.parquet")
        if router is not None:
            (root / "guidelines_router.json").write_text(json.dumps({"documents": router}), encoding="utf-8")
        self.config = {"sources": [{"source": "clinical_library", "kind": "rag_store", "root": str(root),
                                    "allowed_buckets": ["BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"]}]}

    def test_a_book_of_over_a_thousand_sections_is_joined_in_its_own_order(self):
        """parent_1000 sorts as text between parent_100 and parent_101."""
        import sqlite3
        root = self.base / "clin"
        root.mkdir()
        con = sqlite3.connect(root / "guidelines_catalog.sqlite")
        con.execute("CREATE TABLE documents (doc_id TEXT, title TEXT)")
        con.execute("CREATE TABLE parent_sections (parent_id TEXT, doc_id TEXT, section_path TEXT, parent_section_text TEXT)")
        for did, n in (("book", 1200), ("short", 12)):
            con.execute("INSERT INTO documents VALUES (?,?)", (did, did))
            con.executemany("INSERT INTO parent_sections VALUES (?,?,?,?)",
                            [(f"{did}__parent_{i:03d}", did, "s", f"Section {i}. {CLEAN}") for i in range(n)])
        for page in (10, 9):  # as text, page 10 sorts before page 9
            con.execute("INSERT INTO parent_sections VALUES (?,?,?,?)", (f"short__rescue_{page}", "short", "s", f"Rescue {page}. {CLEAN}"))
        con.commit(); con.close()
        b1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        router = [{"doc_id": d, "privacy_bucket": b1, "phi_flags": 0} for d in ("book", "short")]
        (root / "guidelines_router.json").write_text(json.dumps({"documents": router}), encoding="utf-8")
        src = {"source": "clinical_library", "kind": "rag_store", "root": str(root), "allowed_buckets": [b1]}
        self.config = {"sources": [src]}

        def read():
            return {did: text for did, _, text in lcs.rag_store_documents(root, src, lcs.Report(), "private", True)}

        def numbers(text):
            return [int(n) for n in re.findall(r"^Section (\d+)\.", text, re.M)]

        new = read()
        self.assertEqual(numbers(new["book"]), list(range(1200)))
        with mock.patch.object(lcs, "section_order", str):  # the old order
            old = read()
            state, _ = self.run_sync(apply=True)
        self.assertNotEqual(numbers(old["book"]), list(range(1200)))
        self.assertLess(new["short"].index("Rescue 9."), new["short"].index("Rescue 10."))
        self.assertGreater(old["short"].index("Rescue 9."), old["short"].index("Rescue 10."))
        # The new order alone counts as a change.
        client = FakeClient()
        self.run_sync(state=state, apply=True, client=client)
        self.assertEqual(len(client.uploads), 2)

    def test_tables_and_readings_go_to_their_own_page(self):
        opens = {"d__parent_001": 1, "d__parent_002": 3, "d__parent_003": 2, "d__table_table_01": 1, "d__table_table_02": 3, "d__fig_fig_01": 2, "d__rescue_2": 2}
        got = [s[0][3:] for s in lcs.in_page_order([(k,) for k in (*opens, "d__parent_004", "d__table_table_03")], opens)]
        # Section 3 (a heading alone, numbered last) goes to page 2; section 4 has no page and stays after it.
        self.assertEqual(got, ["parent_001", "table_table_01", "parent_003", "parent_004", "fig_fig_01", "rescue_2",
                               "parent_002", "table_table_02", "table_table_03"])
        # A figure with no page doesn't drag the prose after it to the end.
        opens = {"d__parent_001": 1, "d__parent_003": 2}
        got = [s[0] for s in lcs.in_page_order([("d__fig_fig_01",), ("d__parent_001",), ("d__parent_002",), ("d__parent_003",)], opens)]
        self.assertEqual(got, ["d__parent_001", "d__parent_002", "d__parent_003", "d__fig_fig_01"])

    def test_a_table_with_no_name_gets_its_own_heading(self):
        for path, page, want in (("G > Table: table_01", 5, "G > Table on page 5"), ("G > Do not use > Table: 3", None, "G > Do not use > Table"),
                                 ("G > Table: Warfarin", 5, "G > Table on page 5: Warfarin"), ("G > Table: Warfarin doses", 5, "G > Table: Warfarin doses")):
            self.assertEqual(lcs.table_name(path, page), want)

    def test_page_order_in_the_file_that_goes_up(self):
        import sqlite3
        self.heading_store([("one", "G > Doses", "First page. " + CLEAN), ("one", "G > Avoid", "Third page. " + CLEAN), ("one", "G > Table: table_01", "Table row 5 mg")])
        db = Path(self.config["sources"][0]["root"]) / "guidelines_catalog.sqlite"
        con = sqlite3.connect(db)
        ids = [r[0] for r in con.execute("SELECT parent_id FROM parent_sections ORDER BY rowid")]
        con.execute("UPDATE parent_sections SET parent_id = 'one__table_table_01' WHERE parent_id = ?", (ids[2],))
        con.execute("CREATE TABLE chunks_meta (chunk_id TEXT, doc_id TEXT, parent_id TEXT, page_numbers TEXT)")
        con.executemany("INSERT INTO chunks_meta VALUES ('c', 'one', ?, ?)", [(ids[0], "[1]"), (ids[1], "[3, 4]"), ("one__table_table_01", "[2]")])
        con.commit(); con.close()
        src = self.config["sources"][0]
        (_, _, text), = lcs.rag_store_documents(Path(src["root"]), src, lcs.Report(), "private", True)
        self.assertTrue(text.index("First page") < text.index("Table row") < text.index("Third page"), text)
        self.assertRegex(text, r"\[Section: [^\]]*Avoid\]\s+Third page")
        self.assertIn("## [Section: Table on page 2]\n\nTable row 5 mg", text)

    def test_a_book_of_over_a_hundred_tables_keeps_its_table_order(self):
        """table_100 sorts as text between table_10 and table_11. Fewer than 100 tables sort as before."""
        ids = [f"book__parent_{i:03d}" for i in range(17)] + [f"book__table_table_{i:02d}" for i in range(1, 385)]
        self.assertNotEqual(sorted(ids), ids)
        self.assertEqual(sorted(ids, key=lcs.section_order), ids)
        short = [f"short__table_table_{i:02d}" for i in range(1, 100)] + [f"short__fig_fig_{i:02d}" for i in range(1, 9)]
        self.assertEqual(sorted(short, key=lcs.section_order), sorted(short))

    def heading_store(self, rows, path_column=True, headings=True):
        import sqlite3
        root = self.base / "heads"
        root.mkdir()
        con = sqlite3.connect(root / "guidelines_catalog.sqlite")
        con.execute("CREATE TABLE documents (doc_id TEXT, title TEXT)")
        con.execute(f"CREATE TABLE parent_sections (parent_id TEXT, doc_id TEXT, parent_section_text TEXT{', section_path TEXT' if path_column else ''})")
        for did in sorted({r[0] for r in rows}):
            con.execute("INSERT INTO documents VALUES (?,?)", (did, "Made Up Guide"))
        for i, (did, path, text) in enumerate(rows):
            con.execute(f"INSERT INTO parent_sections VALUES (?,?,?{',?' if path_column else ''})",
                        (f"{did}__parent_{i:03d}", did, text, *([path] if path_column else [])))
        con.commit(); con.close()
        b1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        (root / "guidelines_router.json").write_text(json.dumps(
            {"documents": [{"doc_id": d, "privacy_bucket": b1, "phi_flags": 0} for d in {r[0] for r in rows}]}), encoding="utf-8")
        src = {"source": "clinical_library", "kind": "rag_store", "root": str(root), "allowed_buckets": [b1],
               **({"section_headings": True} if headings else {})}
        self.config = {"sources": [src]}
        return root, src

    def test_each_section_goes_up_under_its_own_heading(self):
        root, src = self.heading_store([
            ("guide", "Made Up Guide", "Opening words."),
            ("guide", "Made Up Guide > DO NOT use the following for the treatment of X:", "drug A\n\ndrug B"),
            ("guide", "Made Up Guide > Dose", "**Dose:** one a day"),   # the text already opens with it
            ("guide", "Made Up Guide > Table: table_01", "| a | b |"),   # only a file name, not a heading
            ("guide", None, "Loose words."),
        ])
        text = [t for _, _, t in lcs.rag_store_documents(root, src, lcs.Report(), "private", True)][0]
        self.assertEqual(text, "Opening words.\n\n## [Section: DO NOT use the following for the treatment of X:]\n\ndrug A\n\ndrug B\n\n"
                               "**Dose:** one a day\n\n| a | b |\n\nLoose words.")
        plain = [t for _, _, t in lcs.rag_store_documents(root, {**src, "section_headings": False}, lcs.Report(), "private", True)][0]
        self.assertEqual(plain, text.replace("## [Section: DO NOT use the following for the treatment of X:]\n\n", ""))

    def paged_store(self, rows, passages):
        """`passages`: (section number, pages, text), as the library records them."""
        import sqlite3
        root, src = self.heading_store(rows)
        con = sqlite3.connect(root / "guidelines_catalog.sqlite")
        con.execute("CREATE TABLE chunks_meta (chunk_id TEXT, doc_id TEXT, parent_id TEXT, page_numbers TEXT, text TEXT)")
        con.executemany("INSERT INTO chunks_meta VALUES (?,?,?,?,?)",
                        [(f"c{i}", rows[n][0], f"{rows[n][0]}__parent_{n:03d}", pages, text) for i, (n, pages, text) in enumerate(passages)])
        con.commit(); con.close()
        send = lambda on: [t for _, _, t in lcs.rag_store_documents(root, {**src, "page_headings": on}, lcs.Report(), "private", True)][0]
        return send

    def test_each_section_says_its_page_and_where_the_next_page_starts(self):
        send = self.paged_store(
            [("g", "G > Avoid in", "Made up drug A in the evening\n\nMade up drug B in the morning"), ("g", "G > Doses", "One made up tablet")],
            [(0, "[3]", "Made up drug A in the evening"), (0, "[4]", "Made up drug B in the morning"), (1, "[4, 5]", "One made up tablet")])
        self.assertEqual(send(True), "## [Section: Original page 3]\n\n## [Section: Avoid in]\n\nMade up drug A in the evening\n\n"
                                     "## [Section: Original page 4]\n\n## [Section: Avoid in (continued)]\n\nMade up drug B in the morning\n\n"
                                     "## [Section: Original page 4]\n\n## [Section: Doses]\n\nOne made up tablet")
        self.assertEqual(send(False), "## [Section: Avoid in]\n\nMade up drug A in the evening\n\nMade up drug B in the morning\n\n"
                                      "## [Section: Doses]\n\nOne made up tablet")

    def test_a_page_mark_never_cuts_a_sentence_a_table_or_a_warning(self):
        same = "Give the made up tablet"
        for text, passage in (("Do not give this made up\ntablet to anyone at all", "tablet to anyone at all"),   # inside a paragraph
                              (f"{same}\n\nmore\n\n{same}", same),                                                # stands there twice
                              ("| made up drug | dose |\n| --- | --- |\n| made up B | 5 mg |", "| made up B | 5 mg |")):
            with self.subTest(text=text):
                if (self.base / "heads").exists():
                    shutil.rmtree(self.base / "heads")
                out = self.paged_store([("g", "G > Doses", text)], [(0, "[1]", text[:20]), (0, "[2]", passage)])(True)
                self.assertEqual(out, f"## [Section: Original page 1]\n\n## [Section: Doses]\n\n{text}")
        # Items with no heading of their own, read under "Do not use", stay under it.
        shutil.rmtree(self.base / "heads")
        out = self.paged_store([("g", "G > Do not use", "Made up drug A tablets"), ("g", None, "Made up drug B tablets\n\nMade up drug C tablets")],
                               [(0, "[1]", "Made up drug A tablets"), (1, "[2]", "Made up drug B tablets"), (1, "[3]", "Made up drug C tablets")])(True)
        self.assertEqual(out, "## [Section: Original page 1]\n\n## [Section: Do not use]\n\nMade up drug A tablets\n\n"
                              "Made up drug B tablets\n\nMade up drug C tablets")

    def test_a_page_reading_keeps_its_own_page_name_and_an_unknown_page_gets_none(self):
        send = self.paged_store([("g", "G > Visual OCR Rescue p. 6", "Made up reading"), ("g", "G > Doses", "One made up tablet")], [(0, "[6]", "Made up reading")])
        self.assertEqual(send(True), "## [Section: Visual OCR Rescue p. 6]\n\nMade up reading\n\n## [Section: Doses]\n\nOne made up tablet")

    def test_pages_wanted_but_not_recorded_fails_closed(self):
        root, src = self.heading_store([("g", "G > Doses", "One made up tablet")])
        with self.assertRaises(lcs.FailClosed):
            list(lcs.rag_store_documents(root, {**src, "page_headings": True}, lcs.Report(), "private", True))

    def test_a_warning_heading_reaches_every_part_of_its_list(self):
        drugs = "\n\n".join(f"made-up drug {i}" for i in range(400))
        out = lcs.with_heading("Guide > DO NOT use:", drugs, "Guide")
        for start in range(0, len(out) - 1600, 200):  # any search passage of ordinary size
            self.assertIn("## [Section: DO NOT use:", out[start:start + 1600])
        self.assertEqual(re.sub(r"## \[Section: DO NOT use:(?: \(continued\))?\]\n\n", "", out), drugs)
        # A list with one item a line, with or without bullets, is repeated too, and nothing is lost from it.
        for mark in ("- ", ""):
            listed = "\n".join(f"{mark}drug number {i}" for i in range(400))
            out = lcs.with_heading("Guide > DO NOT use:", listed, "Guide")
            gaps = [len(part) for part in out.split("## [Section: DO NOT use:")]
            self.assertLess(max(gaps), 2600)
            self.assertEqual([x for x in out.split("\n") if x.startswith(f"{mark}drug")], listed.split("\n"))
        rows = "\n".join(f"| drug {i} | 5 mg |" for i in range(400))
        table_out = lcs.with_heading("Guide > DO NOT use:", rows, "Guide")
        self.assertIn("## [Section: DO NOT use: (continued)]", table_out)
        self.assertEqual([x for x in table_out.split("\n") if x.startswith("| drug ")], rows.split("\n"))
        self.assertEqual(lcs.with_heading("Guide > Contraindications > Absolute", "drug A", "Guide"), "## [Section: Contraindications > Absolute]\n\ndrug A")
        self.assertEqual(lcs.with_heading("Guide > Treatment > First line", "drug A", "Guide"), "## [Section: First line]\n\ndrug A")
        self.assertEqual(lcs.with_heading("Guide > Avoid [see note]", "drug A", "Guide"), "## [Section: Avoid (see note)]\n\ndrug A")
        self.assertEqual(lcs.with_heading("Guide > Options", drugs, "Guide"), f"## [Section: Options]\n\n{drugs}")

    def test_an_ai_page_reading_says_its_page_throughout_and_ends_where_the_next_section_starts(self):
        steps = "\n\n".join(f"step {i}" for i in range(600))
        out = lcs.with_heading("Guide > Visual OCR Rescue p.5", steps, "Guide")
        for start in range(0, len(out) - 1600, 200):
            self.assertIn("## [Section: Visual OCR Rescue p.5", out[start:start + 1600])
        self.assertEqual(re.sub(r"## \[Section: Visual OCR Rescue p\.5(?: \(continued\))?\]\n\n", "", out), steps)
        self.assertEqual(lcs.with_heading("Guide > Visual OCR Rescue p.5 > Steps", "one", "Guide"), "## [Section: Visual OCR Rescue p.5 > Steps]\n\none")

    def test_a_limit_in_a_heading_keeps_what_it_limits(self):
        for path, shown in (("Guide > Age > 2 months : dose", "Age > 2 months : dose"), ("Guide > 2. Urine pH > 7.5 with Alkalinization.", "2. Urine pH > 7.5 with Alkalinization."),
                            ("Guide > K+ > 5", "K+ > 5"), ("Guide > Infusion > 10.2 Cessation", "10.2 Cessation"), ("Guide > Treatment > 1st line", "1st line"), ("Guide > 24/7 numbers", "24/7 numbers"), ("Guide > Women Aged > 40 Years", "Women Aged > 40 Years"), ("Guide > Age > 65 Years of age", "Age > 65 Years of age"), ("Guide > QTc > 500 MS", "QTc > 500 MS"), ("Guide > INR > 5 With bleeding", "INR > 5 With bleeding"), ("Guide > Management > 1. aspirin", "1. aspirin"), ("Guide > Downtime expected to be > 2 Hours", "Downtime expected to be > 2 Hours"), ("Guide > Visits > 36 Weeks GPO or Midwife", "36 Weeks GPO or Midwife"), ("1a2b3c4d Guide > 6300 kJ/day plans", "6300 kJ/day plans")):
            self.assertEqual(lcs.with_heading(path, "text", "Guide"), f"## [Section: {shown}]\n\ntext")
        root, src = self.heading_store([
            ("guide", "Made Up Guide > Visual OCR Rescue p.5", "read by AI"),
            ("guide", "Made Up Guide", "The page's own words."),
            ("guide", "Made Up Guide > Table: table_01", "| a | b |"),
        ])
        text = [t for _, _, t in lcs.rag_store_documents(root, src, lcs.Report(), "private", True)][0]
        self.assertEqual(text, "## [Section: Visual OCR Rescue p.5]\n\nread by AI\n\n## [Section: Made Up Guide]\n\nThe page's own words.\n\n| a | b |")

    def test_a_long_list_after_an_ai_page_reading_starts_with_its_own_heading(self):
        listed = "Contraindications\n\n" + "\n".join(f"- made-up reason number {i} not to give it" for i in range(60))
        root, src = self.heading_store([
            ("guide", "Made Up Guide > Visual OCR Rescue p.8", "- aa"),
            ("guide", "Made Up Guide > Contraindications", listed),
        ])
        text = [t for _, _, t in lcs.rag_store_documents(root, src, lcs.Report(), "private", True)][0]
        self.assertTrue(text.startswith("## [Section: Visual OCR Rescue p.8]\n\n- aa\n\n## [Section: Contraindications]\n\nContraindications\n\n- made-up reason number 0"))
        self.assertTrue(lcs.with_heading("Guide > Visual OCR Rescue p.8", "Visual OCR Rescue p.8\n\n- aa", "Guide").startswith("## [Section: Visual OCR Rescue p.8]"))

    def test_headings_wanted_but_not_stored_fails_closed(self):
        root, src = self.heading_store([("guide", "", "Words.")], path_column=False)
        with self.assertRaises(lcs.FailClosed):
            list(lcs.rag_store_documents(root, src, lcs.Report(), "private", True))

    def test_the_real_catalogue_source_sends_headings(self):
        cfg = json.loads((Path(lcs.__file__).parent / "sources.json").read_text(encoding="utf-8"))
        self.assertTrue(all(s.get("section_headings") is True and s.get("page_headings") is True for s in cfg["sources"] if s["kind"] == "rag_store"))

    def test_only_listed_documents_go_up_and_only_what_they_replace_is_deleted(self):
        self.heading_store([("one", "G > Avoid", CLEAN), ("two", "G > Avoid", CLEAN + " two")], headings=False)
        state, _ = self.run_sync(apply=True)
        entry = next(v for v in state["items"].values() if v["origin"] == "one")
        state["items"]["gone"] = {**entry, "origin": "gone", "item_id": "old"}
        state["items"]["old-title"] = {**entry, "item_id": "old-title-id"}
        state["items"]["old-part"] = {**entry, "origin": "one#p2", "item_id": "old-part-id"}
        lcs.save_state(self.base / "state-josh-private-library.json", state)
        self.config["sources"][0]["section_headings"] = True
        cfg, listed = self.base / "cfg.json", self.base / "ids.txt"
        cfg.write_text(json.dumps({**self.config, "route": "private", "cloud_grants": GRANT}), encoding="utf-8")
        import io
        from contextlib import redirect_stdout

        def run(ids, **more):
            client = FakeClient(**more)
            listed.write_text(ids, encoding="utf-8")
            with mock.patch.object(lcs, "CfClient", return_value=client), redirect_stdout(io.StringIO()):
                code = lcs.main(["--config", str(cfg), "--state-dir", str(self.base), "--only-doc-ids", str(listed), "--apply", "--release-write-hold", *proof])
            return code, client, lcs.load_state(self.base / "state-josh-private-library.json")

        proven = self.base / "proven.json"
        keep, _ = lcs.collect({**self.config, "route": "private", "cloud_grants": GRANT}, {"items": {}}, lcs.Report(), "-", route="private")
        whole = {"ready": True, "bodies": {c.origin: c.content_sha for c in keep}, "keys": {c.origin: c.key for c in keep}, "left_online": ["gone"],
                 "program_sha256": hashlib.sha256(Path(lcs.__file__).read_bytes() + b"\0").hexdigest()}
        # Nothing goes up without the whole-library check's proof, or if anything differs from it.
        proof = []
        self.assertEqual(run("one\n")[:1] + (len(run("one\n")[1].uploads),), (3, 0))
        proof = ["--proven", str(proven)]
        for bad in ({"ready": False}, {"bodies": {"one": "other"}}, {"program_sha256": "0" * 64}, {"bodies": {}},
                    {"keys": {}}, {"keys": {"one": "another-name.md"}}, {"left_online": []}):
            proven.write_text(json.dumps({**whole, **bad}), encoding="utf-8")
            code, client, _ = run("one\n")
            self.assertEqual((code, len(client.uploads)), (3, 0), bad)
        proven.write_text(json.dumps(whole), encoding="utf-8")

        # Old copies that would stay beside the new ones: from another library folder, all of them.
        before = lcs.load_state(self.base / "state-josh-private-library.json")
        lcs.save_state(self.base / "state-josh-private-library.json", {**before, "items": {**before["items"], "other": {**entry, "root_id": "elsewhere"}}})
        self.assertEqual(run("one\n")[0], 3)
        lcs.save_state(self.base / "state-josh-private-library.json", before)

        for part in (["--source", "clinical_library"], ["--limit", "5"]):  # every kind of partial run with a proof does the same
            state_dir = self.base / part[0].strip("-")
            lcs.save_state(state_dir / "state-josh-private-library.json", before)
            client = FakeClient()
            with mock.patch.object(lcs, "CfClient", return_value=client), redirect_stdout(io.StringIO()):
                self.assertEqual(lcs.main(["--config", str(cfg), "--state-dir", str(state_dir), *part, "--apply", "--release-write-hold", *proof]), 0)
            self.assertTrue({"old-title-id", "old-part-id"} <= set(client.deletes))
            self.assertNotIn("old", client.deletes)

        code, client, after = run("# made up\none\n", fail_uploads=1)
        self.assertEqual(code, 1)
        self.assertNotIn("old-title-id", client.deletes)  # the new copy isn't up, so the others stay
        self.assertIn("old-title", after["items"])
        code, client, after = run("# made up\none\n")
        self.assertEqual((code, len(client.uploads)), (0, 1))
        self.assertIn("gone", after["items"])
        self.assertTrue({"old-title-id", "old-part-id"} <= set(client.deletes))
        self.assertEqual(sum(v["origin"].startswith("one") for v in after["items"].values()), 1)
        self.assertEqual(sum(v["origin"] == "two" for v in after["items"].values()), 1)
        for ids in ("", "one\nmissing\n"):
            code, client, _ = run(ids)
            self.assertEqual((code, len(client.uploads)), (3, 0))

    def test_rag_store_labels_from_chunks_and_router(self):
        try:
            import pyarrow  # noqa: F401
        except ImportError:
            self.skipTest("pyarrow not installed")
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        docs = [("d1", "Good", [CLEAN]), ("d2", "One bad chunk", [CLEAN]), ("d3", "Router phi 1", [CLEAN]),
                ("d4", "No labels", [CLEAN])]
        chunks = {"doc_id": ["d1", "d1", "d2", "d2", "d3"],
                  "privacy_bucket": [B1, B1, B1, "BUCKET_3_PATIENT", B1]}
        router = [{"doc_id": d, "privacy_bucket": B1, "phi_flags": 1 if d == "d3" else 0} for d in ("d1", "d2", "d3")]
        self.make_real_layout(docs, chunks=chunks, router=router)
        state, r = self.run_sync(apply=True)
        self.assertEqual(r.included, {"clinical_library": 1})
        self.assertEqual([v["origin"] for v in state["items"].values()], ["d1"])
        self.assertEqual(r.label_sources, ["router", "chunks"])
        self.assertEqual(r.skipped.get("catalogue_phi_flags_not_zero_or_missing"), 1)
        self.assertEqual(sum(v for k, v in r.skipped.items() if k.startswith("catalogue_bucket_not_allowed")), 2)

    def test_rag_store_without_any_phi_flags_fails_closed(self):
        try:
            import pyarrow  # noqa: F401
        except ImportError:
            self.skipTest("pyarrow not installed")
        self.make_real_layout([("d1", "x", [CLEAN])],
                              chunks={"doc_id": ["d1"], "privacy_bucket": ["BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"]})
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_rag_store_chunk_phi_column_used(self):
        try:
            import pyarrow  # noqa: F401
        except ImportError:
            self.skipTest("pyarrow not installed")
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_real_layout([("d1", "a", [CLEAN]), ("d2", "b", [CLEAN + "2"])],
                              chunks={"doc_id": ["d1", "d2", "d2"], "privacy_bucket": [B1, B1, B1],
                                      "phi_flags": [0, 0, 3]})
        _, r = self.run_sync()
        self.assertEqual(r.included, {"clinical_library": 1})

    def test_rag_store_phi_from_scan_manifest(self):
        try:
            import pyarrow  # noqa: F401
        except ImportError:
            self.skipTest("pyarrow not installed")
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        docs = [(f"d{i}", f"Doc {i}", [CLEAN + str(i)]) for i in range(1, 7)]
        self.make_real_layout(docs, chunks={"doc_id": [d for d, _, _ in docs], "privacy_bucket": [B1] * 6})
        rec = lambda d, **k: {"doc_id": d, "privacy_bucket": B1, "phi_flags": 0, "has_phi_hits": False, "bad": False, **k}
        scan = {"d1": rec("d1"), "d2": rec("d2", phi_flags=2), "d3": rec("d3", has_phi_hits=True),
                "d4": rec("d4", bad=True), "d5": rec("d5", phi_flags=False),
                "x9": rec("d6")}  # d6 only appears under a wrong key: refused
        (self.base / "clin" / "http_manifest_cache.json").write_text(
            json.dumps({"schema": 1, "documents": {}, "scan_index": scan}), encoding="utf-8")
        (self.base / "clin" / "diffs").mkdir()
        (self.base / "clin" / "diffs" / "manifest_prev.json").write_text(json.dumps({"documents": {
            "d1": {"doc_id": "d1", "phi_flags": 0, "cloud_eligible": True}}}), encoding="utf-8")
        state, r = self.run_sync(apply=True)
        self.assertEqual([v["origin"] for v in state["items"].values()], ["d1"])
        self.assertEqual(r.skipped.get("catalogue_phi_flags_not_zero_or_missing"), 4)
        self.assertEqual(r.skipped.get("catalogue_bucket_not_allowed:none"), 1)  # d6, wrong-key record
        self.assertEqual(r.label_sources, ["http_manifest_cache.json", "diffs/manifest_prev.json", "chunks"])
        # cloud_eligible false in the second file refuses d1 too.
        (self.base / "clin" / "diffs" / "manifest_prev.json").write_text(json.dumps({"documents": {
            "d1": {"doc_id": "d1", "phi_flags": 0, "cloud_eligible": False}}}), encoding="utf-8")
        _, r = self.run_sync()
        self.assertEqual(r.included, {})

    def test_rag_store_redact_mode_masks_and_sends(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("d1", "SOP", B1, 0, ["Part one. " + CLEAN, PATIENT]), ("d2", "Plain", B1, 0, [CLEAN])])
        _, r = self.run_sync()
        self.assertEqual(r.included, {"clinical_library": 1})  # default skip: d1 held back
        self.config["sources"][0]["patient_match"] = "redact"
        client = FakeClient()
        state, r = self.run_sync(apply=True, client=client)
        self.assertEqual(r.included, {"clinical_library": 2})
        self.assertEqual(r.redacted, 1)
        self.assertEqual(len(client.bodies), 2)
        self.assertTrue(any("[PATIENT_REDACTED]" in b for b in client.bodies.values()))
        self.assertFalse(any("A1234567" in b or "Jane Citizen" in b for b in client.bodies.values()))
        for item in state["items"].values():
            self.assertTrue(item["fp"].endswith(":redact"))
        # Every uploaded document passes both tiers.
        for k, md in client.bodies.items():
            self.assertEqual(lcs._blocked(md), [])

    def test_catalogue_id_not_joined_to_title(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("A1234567", "Clozapine Titration Guideline", B1, 0, [CLEAN])])
        _, r = self.run_sync()
        self.assertEqual(r.included, {"clinical_library": 1})
        # The id alone is still screened, and patient text in the body is still caught.
        self.make_catalogue([("d1", "Letter", B1, 0, [PATIENT])])
        _, r = self.run_sync()
        self.assertEqual(r.included, {})

    def test_flagged_catalogue_id_masked_in_redact_mode(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        did = "EMHS RPBG Clozapine A1234567"
        self.assertTrue(lcs._blocked(did))
        self.make_catalogue([(did, "Clozapine guideline", B1, 0, [CLEAN])])
        _, r = self.run_sync()
        self.assertEqual(r.skipped.get("patient_filter_origin"), 1)  # skip mode: stays on the PC
        self.config["sources"][0]["patient_match"] = "redact"
        client = FakeClient()
        state, r = self.run_sync(apply=True, client=client)
        self.assertEqual(r.included, {"clinical_library": 1})
        (body,) = client.bodies.values()
        ((_, meta),) = client.uploads
        self.assertNotIn("A1234567", body)
        self.assertNotIn("A1234567", json.dumps(meta))
        self.assertEqual(lcs._blocked(body), [])
        (item,) = state["items"].values()
        self.assertEqual(item["origin"], did)  # PC-only state keeps the real id for matching

    def test_redact_mode_refused_outside_clinical_catalogue(self):
        self.write("a.md", CLEAN)
        self.config["sources"][0]["patient_match"] = "redact"
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_phi_zero_is_strict(self):
        self.assertTrue(lcs._phi_zero(0) and lcs._phi_zero("0") and lcs._phi_zero(0.0))
        for v in (None, "", 0.4, 1, "x", float("inf"), float("nan"), [0], False):
            self.assertFalse(lcs._phi_zero(v), v)

    def test_rag_store_chunks_without_pyarrow_fail_closed(self):
        self.make_real_layout([("d1", "x", [CLEAN])])
        (self.base / "clin" / "guidelines_chunks.parquet").write_bytes(b"PAR1")
        import builtins
        real_import = builtins.__import__
        def fake(name, *a, **k):
            if name.startswith("pyarrow"):
                raise ImportError(name)
            return real_import(name, *a, **k)
        builtins.__import__ = fake
        try:
            with self.assertRaises(lcs.FailClosed):
                self.run_sync()
        finally:
            builtins.__import__ = real_import

    def test_big_document_split_into_parts(self):
        parts = lcs.split_for_upload(("word " * 50 + "\n\n") * 200, limit=10_000)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p.encode()) <= 10_000 for p in parts))
        self.assertEqual(lcs.split_for_upload("x" * 25_000, limit=10_000)[0], "x" * 10_000)

    def test_whole_small_folder_delete_needs_flag(self):
        self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        (self.lib / "a.md").unlink()
        self.write("b.md", "x")  # folder still has a file (too little text), so it counts as readable
        with self.assertRaises(lcs.FailClosed):
            self.run_sync(state=state, apply=True)
        state, r = self.run_sync(state=state, apply=True, allow_mass_delete=True)
        self.assertEqual(r.deleted, 1)

    def test_unknown_source_name_fails_closed(self):
        self.config = {"sources": [{"source": "patient_documents", "root": str(self.lib)}]}
        with self.assertRaises(lcs.FailClosed):
            self.run_sync()

    def test_main_dry_run_prints_counts_only(self):
        self.write("Secret Project Plan.md", CLEAN)
        cfg = self.base / "cfg.json"
        cfg.write_text(json.dumps(self.config), encoding="utf-8")
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = lcs.main(["--config", str(cfg), "--state-dir", str(self.base / "st")])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertNotIn("Secret Project Plan", out)
        self.assertNotIn("Lithium", out)
        self.assertEqual(json.loads(out)["mode"], "dry-run")


class SlowClient(FakeClient):
    """Thread-safe fake that records peak concurrency and can fail named uploads."""

    def __init__(self, fail_names=(), id_from_output=True, fail_nth=0, **kw):
        super().__init__(**kw)
        self.fail_nth = fail_nth
        self.fail_names = set(fail_names)
        self.id_from_output = id_from_output
        self.active = 0
        self.peak = 0
        self.find_calls = 0
        self.mu = threading.Lock()

    def upload(self, path, metadata):
        with self.mu:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(0.05)
            with self.mu:
                self.calls = getattr(self, "calls", 0) + 1
                doomed = path.name in self.fail_names or (self.fail_nth and self.calls == self.fail_nth)
            if doomed:
                raise RuntimeError("cf upload failed")
            with self.mu:
                self.n += 1
                self.uploads.append((path.name, metadata))
                return f"id-{path.name}" if self.id_from_output else ""
        finally:
            with self.mu:
                self.active -= 1

    def find_id(self, key):
        with self.mu:
            self.find_calls += 1
        return f"found-{key}"


class ConcurrencyTests(unittest.TestCase):
    setUp = SyncTests.setUp
    tearDown = SyncTests.tearDown
    write = SyncTests.write

    def make_docs(self, n):
        for i in range(n):
            self.write(f"doc{i}.md", CLEAN + f" unique {i}")

    def sync(self, client, workers, state=None):
        state = state if state is not None else {"items": {}}
        state["synced_at"] = "2026-12-13T06:00:00+00:00"
        report = lcs.Report()
        cfg = {**self.config, "cloud_grants": GRANT}
        real_mp = lcs.may_publish

        def _mp(record, route, current_grant, approvals=None):
            if isinstance(record, dict) and record.get("kind") == "folder" and route == "private" and current_grant is True:
                return True, "ok"
            return real_mp(record, route, current_grant, approvals)

        with mock.patch.object(lcs, "may_publish", side_effect=_mp):
            keep, readable = lcs.collect(cfg, state, report, state["synced_at"], route="private")
            uploads, deletes = lcs.plan(keep, readable, state, report)
            lcs.apply(uploads, deletes, state, report, client, 10**9, False, self.state_path, workers, route="private", grant=True)
        return state, report

    def test_concurrency_limit_respected_and_all_keys_saved(self):
        self.make_docs(12)
        client = SlowClient()
        state, r = self.sync(client, 3)
        self.assertEqual(r.uploaded, 12)
        self.assertGreater(client.peak, 1)
        self.assertLessEqual(client.peak, 3)
        self.assertEqual(len(state["items"]), 12)
        self.assertEqual(set(json.loads(self.state_path.read_text(encoding="utf-8"))["items"]), set(state["items"]))
        for k, v in state["items"].items():
            self.assertEqual(v["item_id"], f"id-{k}")

    def test_workers_capped_at_max(self):
        self.make_docs(20)
        client = SlowClient()
        self.sync(client, 100)
        self.assertLessEqual(client.peak, lcs.MAX_WORKERS)

    def test_one_failure_counts_error_without_losing_others(self):
        self.make_docs(6)
        client = SlowClient(fail_nth=3)
        state, r = self.sync(client, 4)
        self.assertEqual(r.upload_errors, 1)
        self.assertEqual(r.uploaded, 5)
        self.assertEqual(len(state["items"]), 5)
        self.assertEqual(len(json.loads(self.state_path.read_text(encoding="utf-8"))["items"]), 5)

    def test_id_from_output_skips_find_id(self):
        self.make_docs(5)
        client = SlowClient(id_from_output=True)
        self.sync(client, 4)
        self.assertEqual(client.find_calls, 0)

    def test_missing_id_falls_back_to_find_id(self):
        self.make_docs(3)
        client = SlowClient(id_from_output=False)
        state, _ = self.sync(client, 2)
        self.assertEqual(client.find_calls, 3)
        self.assertTrue(all(v["item_id"].startswith("found-") for v in state["items"].values()))

    def test_public_endpoint_check_still_blocks_with_workers(self):
        self.make_docs(3)
        client = SlowClient(public_off=False)
        with self.assertRaises(lcs.FailClosed):
            self.sync(client, 4)
        self.assertEqual(client.uploads, [])


class ParseItemIdTests(unittest.TestCase):
    def test_shapes(self):
        p = lcs.parse_item_id
        self.assertEqual(p('{"id":"abc"}'), "abc")
        self.assertEqual(p('{"success":true,"result":{"id":"abc"}}'), "abc")
        self.assertEqual(p('{"result":{"item":{"item_id":"xyz"}}}'), "xyz")
        self.assertEqual(p('{"data":[{"id":"q1"}]}'), "q1")
        self.assertEqual(p('Uploaded.\n{"result": {"id": "abc"}}\n'), "abc")
        self.assertEqual(p("Uploaded ok"), "")
        self.assertEqual(p(""), "")
        self.assertEqual(p('{"result":{"status":"queued"}}'), "")



class WindowsRobustnessTests(unittest.TestCase):
    def test_cmd_shim_resolves_to_node(self):
        with tempfile.TemporaryDirectory() as d:
            shim = Path(d) / "cf.cmd"; shim.write_text("x")
            js = Path(d) / "node_modules" / "cf" / "bin" / "cf"; js.parent.mkdir(parents=True); js.write_text("x")
            with mock.patch.object(lcs.shutil, "which", return_value="node.exe"):
                self.assertEqual(lcs.resolve_cf_argv(str(shim)), ["node.exe", str(js)])
            self.assertEqual(lcs.resolve_cf_argv("/usr/bin/cf"), ["/usr/bin/cf"])

    def test_save_state_retries_locked_replace(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"; real = os.replace; calls = []
            def flaky(a, b):
                calls.append(1)
                if len(calls) < 3:
                    raise PermissionError("locked")
                real(a, b)
            with mock.patch.object(lcs.os, "replace", flaky), mock.patch.object(lcs.time, "sleep"):
                lcs.save_state(p, {"items": {}})
            self.assertEqual(len(calls), 3); self.assertTrue(p.exists())


class MonthCountSurvivesTests(unittest.TestCase):
    """A lost or reset state file must not reset the month's token count, or the monthly cap could be passed twice."""

    def test_count_survives_a_lost_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state-x.json"
            month = lcs.perth_month()
            lcs.save_state(p, {"items": {"k": {}}, "tokens_by_month": {month: 40_000_000}})
            self.assertTrue(lcs.token_months_path(p).is_file())
            p.unlink()
            state = lcs.load_state(p)
            self.assertEqual(state["items"], {})
            self.assertEqual(lcs.month_tokens_used(state), 40_000_000)

    def test_count_survives_a_reset_state_file_and_never_goes_down(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state-x.json"
            month = lcs.perth_month()
            lcs.save_state(p, {"items": {}, "tokens_by_month": {month: 30_000_000, "2026-11": 2}})
            p.write_text(json.dumps({"items": {}, "tokens_by_month": {month: 1_000}}), encoding="utf-8")  # reset by hand
            state = lcs.load_state(p)
            self.assertEqual(lcs.month_tokens_used(state), 30_000_000)
            self.assertEqual(state["tokens_by_month"]["2026-11"], 2)
            state["tokens_by_month"][month] += 5
            lcs.save_state(p, state)
            self.assertEqual(json.loads(lcs.token_months_path(p).read_text(encoding="utf-8"))[month], 30_000_005)

    def test_a_damaged_spare_copy_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state-x.json"
            month = lcs.perth_month()
            p.write_text(json.dumps({"items": {}, "tokens_by_month": {month: 7}}), encoding="utf-8")
            lcs.token_months_path(p).write_text("{not json", encoding="utf-8")
            self.assertEqual(lcs.month_tokens_used(lcs.load_state(p)), 7)
            lcs.save_state(p, lcs.load_state(p))  # repairs the spare copy
            self.assertEqual(json.loads(lcs.token_months_path(p).read_text(encoding="utf-8")), {month: 7})

    def test_a_locked_spare_never_holds_up_a_save_or_loses_its_count(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state-x.json"
            month = lcs.perth_month()
            lcs.save_state(p, {"items": {}, "tokens_by_month": {month: 9}})
            side = lcs.token_months_path(p)
            real_read = Path.read_text
            def locked(self, *a, **k):
                if self == side:
                    raise PermissionError("locked")
                return real_read(self, *a, **k)
            with mock.patch.object(Path, "read_text", locked), mock.patch.object(lcs.time, "sleep") as slept:
                lcs.save_state(p, {"items": {}, "tokens_by_month": {month: 3}})
            slept.assert_not_called()
            self.assertEqual(json.loads(side.read_text(encoding="utf-8")), {month: 9})
            real_replace = os.replace
            def stuck(a, b):
                if Path(b) == side:
                    raise PermissionError("locked")
                real_replace(a, b)
            with mock.patch.object(lcs.os, "replace", stuck), mock.patch.object(lcs.time, "sleep") as slept:
                lcs.save_state(p, {"items": {}, "tokens_by_month": {month: 12}})
            slept.assert_not_called()
            self.assertTrue(p.is_file())
            self.assertFalse(side.with_suffix(".tmp").exists())

    def test_a_spare_with_a_byte_order_mark_still_counts(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state-x.json"
            month = lcs.perth_month()
            lcs.token_months_path(p).write_text("\ufeff" + json.dumps({month: 11}), encoding="utf-8")
            self.assertEqual(lcs.month_tokens_used(lcs.load_state(p)), 11)

    def test_a_spare_saved_as_utf16_is_rewritten(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state-x.json"
            month = lcs.perth_month()
            side = lcs.token_months_path(p)
            side.write_bytes(json.dumps({month: 5}).encode("utf-16"))
            lcs.save_state(p, {"items": {}, "tokens_by_month": {month: 30}})
            self.assertEqual(json.loads(side.read_text(encoding="utf-8")), {month: 30})

    def test_no_spare_copy_without_a_count(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state-x.json"
            lcs.save_state(p, {"items": {}})
            self.assertFalse(lcs.token_months_path(p).exists())
            self.assertEqual(lcs.load_state(p), {"items": {}})


class RunSyncWrapperTests(unittest.TestCase):
    """The scheduled wrapper must pass a failure through to Task Scheduler (no false success)."""

    def setUp(self):
        self.src = (Path(__file__).parent / "run-sync.ps1").read_text(encoding="utf-8")

    def test_reads_handle_before_wait(self):
        handle = self.src.index("$null = $p.Handle")
        self.assertLess(self.src.index("Start-Process"), handle)
        self.assertLess(handle, self.src.index("$p.WaitForExit()"))

    def test_unknown_exit_code_is_failure(self):
        self.assertIn("if ($null -eq $code) { $code = 99 }", self.src)
        self.assertIn("exit $code", self.src)
        self.assertNotIn("exit $p.ExitCode", self.src)

    def test_failed_run_does_not_replace_last_good_run(self):
        self.assertIn("if ($code -eq 0) {", self.src)
        self.assertIn("last-failure.txt", self.src)


class Item1AdmissionAndLabelChangeTests(unittest.TestCase):
    """Unmocked tests for Item 1: refuse unlabelled folder docs everywhere + detect label changes (incl. held docs)."""

    setUp = SyncTests.setUp
    tearDown = SyncTests.tearDown
    write = SyncTests.write
    make_catalogue = SyncTests.make_catalogue

    def _run_real(self, cfg, route="private", state=None, apply=False, client=None, allow_label_deletes=False,
                  synced_at="2026-12-22T06:00:00+00:00"):
        state = state if state is not None else {"items": {}}
        state["synced_at"] = synced_at
        report = lcs.Report()
        full_cfg = {**cfg, "cloud_grants": GRANT}
        keep, readable = lcs.collect(full_cfg, state, report, synced_at, route=route)
        uploads, deletes = lcs.plan(keep, readable, state, report)
        if apply:
            lcs.apply(uploads, deletes, state, report, client or FakeClient(), 10**9, False, self.state_path,
                      route=route, grant=lcs.current_grant(full_cfg, route), allow_label_deletes=allow_label_deletes)
        return state, report

    def test_folder_source_refused_unmocked_even_when_enabled_on_private(self):
        self.write("clean_guide.md", CLEAN)
        for route, expected_reason in (("private", "unlabelled_folder_refused"), ("public", "unlabelled_not_public")):
            client = FakeClient()
            _, r = self._run_real(
                {"sources": [{"source": "library", "kind": "folder", "root": str(self.lib), "enabled": True}]},
                route=route, apply=True, client=client,
            )
            self.assertEqual(r.included, {})
            self.assertEqual(r.to_upload, 0)
            self.assertEqual(client.uploads, [])
            self.assertEqual(r.skipped.get(expected_reason), 1)

    def test_router_source_without_phi_flags_refused_unmocked(self):
        root = self.base / "router_root"
        (root / "docs").mkdir(parents=True)
        (root / "docs" / "g1.md").write_text(CLEAN, encoding="utf-8")
        (root / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "g1", "privacy_bucket": "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "verbatim_md": "docs/g1.md"}]}),
            encoding="utf-8")
        client = FakeClient()
        _, r = self._run_real(
            {"sources": [{"source": "clinical_library", "kind": "router", "root": str(root),
                          "allowed_buckets": ["BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"]}]},
            route="private", apply=True, client=client,
        )
        self.assertEqual(r.included, {})
        self.assertEqual(client.uploads, [])
        self.assertEqual(r.skipped.get("unlabelled_folder_refused"), 1)

    def test_legacy_folder_item_in_state_is_held_not_reuploaded(self):
        p = self.write("old.md", CLEAN)
        rid = lcs.root_id("library", str(self.lib))
        key = lcs.safe_key("library", "old.md", "old", rid)
        st = p.stat()
        state = {"items": {key: {
            "source": "library", "root_id": rid, "origin": "old.md", "md_sha": "abc", "item_id": "legacy1",
            "mtime": int(st.st_mtime), "size": st.st_size, "fp": lcs.screen_fingerprint(),
            "src_sha": "x", "content_sha": "y", "meta": {"screening": "f:pf"},
        }}}
        client = FakeClient()
        state_after, r = self._run_real(
            {"sources": [{"source": "library", "kind": "folder", "root": str(self.lib), "enabled": True}]},
            route="private", state=state, apply=True, client=client,
        )
        self.assertEqual(client.uploads, [])
        self.assertEqual(client.deletes, [])
        self.assertEqual(r.label_deletes_held, 1)
        self.assertIn(key, state_after["items"])

    def test_legacy_folder_item_held_on_too_short_and_too_large_but_deleted_on_phi(self):
        rid = lcs.root_id("library", str(self.lib))
        cfg = {"sources": [{"source": "library", "kind": "folder", "root": str(self.lib), "enabled": True}]}
        for name, text, expected_held, expected_deleted in (
            ("short.md", "tiny", 1, 0),
            ("big.md", CLEAN, 1, 0),
            ("phi.md", PATIENT, 0, 1),
        ):
            p = self.write(name, text)
            key = lcs.safe_key("library", name, p.stem, rid)
            state = {"items": {key: {
                "source": "library", "root_id": rid, "origin": name, "md_sha": "abc", "item_id": f"leg-{p.stem}",
                "mtime": 0, "size": 1, "fp": "old", "src_sha": "x", "content_sha": "y", "meta": {"screening": "f:pf"},
            }}}
            client = FakeClient()
            with mock.patch.object(lcs, "MAX_SOURCE_BYTES", 10 if name == "big.md" else lcs.MAX_SOURCE_BYTES):
                state_after, r = self._run_real(cfg, route="private", state=state, apply=True, client=client)
            self.assertEqual(client.uploads, [], name)
            self.assertEqual(r.label_deletes_held, expected_held, name)
            self.assertEqual(r.deleted, expected_deleted, name)
            self.assertEqual(key in state_after["items"], expected_held == 1, name)
            p.unlink()

    def test_label_matrix_b1_b2_accepted_and_bad_labels_refused(self):
        B1, B2, B3 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_HEALTH_SERVICE_SOP_REVIEW", "BUCKET_3_PATIENT"
        self.assertEqual(lcs.may_publish({"buckets": [B1], "phi_flags": 0}, "public", False), (True, "ok"))
        self.assertEqual(lcs.may_publish({"buckets": [B1], "phi_flags": 0}, "private", True), (True, "ok"))
        self.assertEqual(lcs.may_publish({"buckets": [B2], "phi_flags": 0}, "public", True)[0], False)
        self.assertEqual(lcs.may_publish({"buckets": [B2], "phi_flags": 0}, "private", True), (True, "ok"))
        for bad in (
            {"buckets": [B3], "phi_flags": 0},
            {"buckets": [""], "phi_flags": 0},
            {"buckets": [], "phi_flags": 0},
            {"buckets": [B1, B2], "phi_flags": 0},
            {"buckets": [B1, B3], "phi_flags": 0},
            {"buckets": ["BUKET_1_MISSPELT"], "phi_flags": 0},
            {"kind": "folder"},
        ):
            self.assertFalse(lcs.may_publish(bad, "private", True)[0], bad)
            self.assertFalse(lcs.may_publish(bad, "public", True)[0], bad)

    def test_public_copy_newly_labelled_health_service_as_well_is_removed(self):
        B1, B2 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_HEALTH_SERVICE_SOP_REVIEW"
        self.make_catalogue([(f"d{i}", f"T{i}", B1, 0, [CLEAN + str(i)]) for i in range(10)])
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        state, _ = self._run_real(self.config, route="public", apply=True)
        self.assertEqual(len(state["items"]), 10)
        (self.base / "clin" / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "d1", "privacy_bucket": B2, "phi_flags": 0}]}), encoding="utf-8")
        client = FakeClient()
        state, r = self._run_real(self.config, route="public", state=state, apply=True, client=client)
        self.assertEqual(len(client.deletes), 1)
        self.assertNotIn("d1", {v["origin"] for v in state["items"].values()})

    def test_label_change_detected_with_unchanged_text_hash(self):
        B1, B2, B3 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_HEALTH_SERVICE_SOP_REVIEW", "BUCKET_3_PATIENT"
        docs = [
            ("d0", "Keep", B1, 0, [CLEAN + "0"]),
            ("d1", "B2toB3", B2, 0, [CLEAN + "1"]),
            ("d2", "B1toB2", B1, 0, [CLEAN + "2"]),
            ("d3", "PhiChg", B1, 0, [CLEAN + "3"]),
            ("d4", "Keep2", B1, 0, [CLEAN + "4"]),
            ("d5", "Keep3", B1, 0, [CLEAN + "5"]),
        ]
        self.make_catalogue(docs)
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        client1 = FakeClient()
        state, r1 = self._run_real(self.config, route="private", apply=True, client=client1)
        self.assertEqual(len(state["items"]), 6)
        self.assertTrue(all(v.get("label_sha") for v in state["items"].values()))
        # Same text hashes, same synced_at timestamp; only labels change.
        changed = [
            ("d0", "Keep", B1, 0, [CLEAN + "0"]),
            ("d1", "B2toB3", B3, 0, [CLEAN + "1"]),
            ("d2", "B1toB2", B2, 0, [CLEAN + "2"]),
            ("d3", "PhiChg", B1, 1, [CLEAN + "3"]),
            ("d4", "Keep2", B1, 0, [CLEAN + "4"]),
            ("d5", "Keep3", B1, 0, [CLEAN + "5"]),
        ]
        self.make_catalogue(changed)
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        client2 = FakeClient()
        state, r2 = self._run_real(self.config, route="private", state=state, apply=True, client=client2)
        self.assertEqual(r2.label_changes_detected, 3)  # d1 (B2->B3), d2 (B1->B2), d3 (phi 0->1)
        origins = sorted(v["origin"] for v in state["items"].values())
        self.assertEqual(origins, ["d0", "d2", "d4", "d5"])  # d1 & d3 removed despite identical text hash
        self.assertEqual(len(client2.deletes), 3)  # d1, d3 removed + old d2 replaced
        self.assertEqual(len(client2.uploads), 1)
        self.assertEqual(client2.uploads[0][1]["screening"], "c:B2:0")

    def test_held_doc_label_changes_flagged_never_deleted(self):
        B1, B2, B3 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_HEALTH_SERVICE_SOP_REVIEW", "BUCKET_3_PATIENT"
        self.make_catalogue([
            ("h1", "HeldB3", B2, 0, [CLEAN + "1"]),
            ("h2", "HeldPhi", B1, 0, [CLEAN + "2"]),
            ("h3", "HeldTier", B1, 0, [CLEAN + "3"]),
            ("h4", "HeldUnchanged", B1, 0, [CLEAN + "4"]),
            ("ok1", "Ok", B1, 0, [CLEAN + "5"]),
        ])
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        state, _ = self._run_real(self.config, route="private", apply=True)
        # Relabel held docs while keeping text hashes identical.
        self.make_catalogue([
            ("h1", "HeldB3", B3, 0, [CLEAN + "1"]),
            ("h2", "HeldPhi", B1, 2, [CLEAN + "2"]),
            ("h3", "HeldTier", B2, 0, [CLEAN + "3"]),
            ("h4", "HeldUnchanged", B1, 0, [CLEAN + "4"]),
            ("ok1", "Ok", B1, 0, [CLEAN + "5"]),
        ])
        hold = self.base / "hold.txt"
        hold.write_text("h1\nh2\nh3\nh4\n", encoding="utf-8")
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        self.config["sources"][0]["hold_doc_ids_file"] = str(hold)
        client = FakeClient()
        state, r = self._run_real(self.config, route="private", state=state, apply=True, client=client)
        self.assertEqual(client.deletes, [])
        self.assertEqual(client.uploads, [])
        self.assertEqual(len(state["items"]), 5)
        self.assertEqual(r.held_label_changes, 3)  # h1, h2, h3 flagged; h4 unchanged
        self.assertEqual(r.held_label_change_reasons.get("catalogue_bucket_not_allowed:BUCKET_3"), 1)
        self.assertEqual(r.held_label_change_reasons.get("catalogue_phi_flags_not_zero_or_missing"), 1)
        self.assertEqual(r.held_label_change_reasons.get("label_changed"), 1)

    def test_legacy_unlabelled_item_not_force_reuploaded_when_still_allowed(self):
        B1 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK"
        self.make_catalogue([("l1", "Legacy", B1, 0, [CLEAN])])
        state, _ = self._run_real(self.config, route="private", apply=True)
        for v in state["items"].values():
            v.pop("label_sha", None)
            v["meta"] = {}
        client = FakeClient()
        _, r = self._run_real(self.config, route="private", state=state, apply=True, client=client)
        self.assertEqual((r.label_changes_detected, r.uploaded, r.deleted), (0, 0, 0))
        self.assertEqual(client.uploads, [])


    def test_b1_b2_catalogue_doc_goes_up_as_health_service_only_on_the_private_route(self):
        B1, B2 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_HEALTH_SERVICE_SOP_REVIEW"
        # First sync: clean unambiguous B1, B2, and held B2 documents.
        self.make_catalogue([
            ("c_b1", "CleanB1", B1, 0, [CLEAN + "1"]),
            ("c_b2", "CleanB2", B2, 0, [CLEAN + "2"]),
            ("h_conf", "HeldB2", B2, 0, [CLEAN + "3"]),
        ])
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        state, _ = self._run_real(self.config, route="private", apply=True)
        self.assertEqual(len(state["items"]), 3)
        # Now add conflicting labels via router (same text hashes):
        # - c_new (new doc with B1 in catalogue + B2 in router) goes up as B2 on the private route and is refused on a public one.
        # - h_conf (held B2 doc that gains B1 in router) is still B2: not sent, not flagged, NOT deleted.
        self.make_catalogue([
            ("c_b1", "CleanB1", B1, 0, [CLEAN + "1"]),
            ("c_b2", "CleanB2", B2, 0, [CLEAN + "2"]),
            ("c_new", "ConflictNew", B1, 0, [CLEAN + "4"]),
            ("h_conf", "HeldB2", B2, 0, [CLEAN + "3"]),
        ])
        (self.base / "clin" / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "c_new", "privacy_bucket": B2, "phi_flags": 0},
            {"doc_id": "h_conf", "privacy_bucket": B1, "phi_flags": 0},
        ]}), encoding="utf-8")
        hold = self.base / "hold-conf.txt"
        hold.write_text("h_conf\n", encoding="utf-8")
        self.config["sources"][0]["allowed_buckets"] = [B1, B2]
        self.config["sources"][0]["hold_doc_ids_file"] = str(hold)
        client = FakeClient()
        _, public = self._run_real(self.config, route="public", state={"items": {}}, apply=False, client=client)
        self.assertNotIn("c_new", public.admissions)
        state_after, r = self._run_real(self.config, route="private", state=state, apply=True, client=client)
        self.assertEqual([m["screening"] for _, m in client.uploads], ["c:B2:0"])
        self.assertEqual(client.deletes, [])
        self.assertEqual(r.held_label_changes, 0)
        self.assertEqual(len(state_after["items"]), 4)

    def test_all_present_label_columns_inspected_across_catalogue_router_and_chunks(self):
        import sqlite3
        B1, B2, B3 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_HEALTH_SERVICE_SOP_REVIEW", "BUCKET_3_PATIENT"
        root = self.base / "multi_col"
        root.mkdir(exist_ok=True)
        db = root / "guidelines_catalog.sqlite"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE documents (doc_id TEXT, title TEXT, privacy_bucket TEXT, bucket TEXT, phi_flags INTEGER, phi_count INTEGER)")
        con.execute("CREATE TABLE parent_sections (parent_id TEXT, doc_id TEXT, ordinal INTEGER, parent_section_text TEXT)")
        rows = [
            ("ok_b1", "Ok", B1, B1, 0, 0),
            ("b1_and_b3", "ClashB3", B1, B3, 0, 0),
            ("b1_and_b2", "ClashB2", B1, B2, 0, 0),
            ("phi_clash", "PhiClash", B1, B1, 0, 1),
            ("held_clash", "HeldClash", B1, B1, 0, 0),
            ("router_clash", "RouterClash", B1, B1, 0, 0),
            ("chunk_clash", "ChunkClash", B1, B1, 0, 0),
        ]
        for did, title, pb, bk, pf, pc in rows:
            con.execute("INSERT INTO documents VALUES (?,?,?,?,?,?)", (did, title, pb, bk, pf, pc))
            con.execute("INSERT INTO parent_sections VALUES (?,?,?,?)", (f"{did}_0", did, 0, CLEAN + did))
        con.commit()
        con.close()
        cfg = {"sources": [{"source": "clinical_library", "kind": "rag_store", "root": str(root),
                            "allowed_buckets": [B1, B2]}]}
        # Seed held_clash as previously uploaded clean B1.
        state = {"items": {}}
        con = sqlite3.connect(db)
        con.execute("DELETE FROM documents WHERE doc_id != 'held_clash'")
        con.commit()
        con.close()
        state, _ = self._run_real(cfg, route="private", state=state, apply=True)
        # Re-insert all rows, now with held_clash carrying conflicting bucket=B3!
        con = sqlite3.connect(db)
        con.execute("DELETE FROM documents")
        for did, title, pb, bk, pf, pc in rows:
            if did == "held_clash":
                bk = B3
            con.execute("INSERT INTO documents VALUES (?,?,?,?,?,?)", (did, title, pb, bk, pf, pc))
        con.commit()
        con.close()
        (root / "guidelines_router.json").write_text(json.dumps({"documents": [
            {"doc_id": "router_clash", "privacy_bucket": B1, "bucket": B3, "phi_flags": 0},
        ]}), encoding="utf-8")
        try:
            import pyarrow as pa, pyarrow.parquet as pq
            pq.write_table(pa.table({
                "doc_id": ["chunk_clash"], "privacy_bucket": [B1], "bucket": [B3], "phi_flags": [0],
            }), root / "guidelines_chunks.parquet")
            has_pq = True
        except ImportError:
            has_pq = False
        hold = self.base / "hold-multi.txt"
        hold.write_text("held_clash\n", encoding="utf-8")
        cfg["sources"][0]["hold_doc_ids_file"] = str(hold)
        client = FakeClient()
        state_after, r = self._run_real(cfg, route="private", state=state, apply=True, client=client)
        expected_ok = ["b1_and_b2", "ok_b1"] if has_pq else ["b1_and_b2", "chunk_clash", "ok_b1"]
        self.assertEqual(sorted(r.admissions), expected_ok)
        self.assertIn("b1_and_b3", r.refused_origins)
        self.assertIn("router_clash", r.refused_origins)
        if has_pq:
            self.assertIn("chunk_clash", r.refused_origins)
        self.assertNotIn("b1_and_b2", r.guarded_origins | r.refused_origins)
        self.assertIn("phi_clash", r.guarded_origins)
        self.assertEqual(r.held_label_changes, 1)
        self.assertEqual(r.held_label_change_reasons.get("catalogue_bucket_not_allowed:BUCKET_3"), 1)
        self.assertEqual(client.deletes, [])
        self.assertEqual(sorted(v["origin"] for v in state_after["items"].values()), sorted(["held_clash", *expected_ok]))


class ClusterBFixRegressionTests(unittest.TestCase):
    setUp = SyncTests.setUp
    tearDown = SyncTests.tearDown
    write = SyncTests.write
    run_sync = SyncTests.run_sync

    def test_sync_doc_03_no_filter_screen_uses_canonical_secrets_and_fails_closed(self):
        import base64
        def _b64(obj):
            return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()
        # Build every synthetic secret vector dynamically so secret scanners never flag literals in source.
        samples = [
            "".join(["github", "_pat_", "A" * 22, "_", "B" * 59]),
            "".join(["sb", "_secret_", "A" * 24]),
            "".join(["gsk", "_", "A" * 44]),
            ".".join([_b64({"alg": "HS256"}), _b64({"sub": "0000000000"}), "x" * 43]),
            "".join(["DB_", "PASS", "WORD=", "Synthetic", "Value", "99"]),
            "".join(["CF-Access-Client-", "Secret", ": ", "01234567" * 4]),
            "".join(["mcpsk", "_", "A" * 20]),  # covered by SECRET_MARKERS belt-and-braces
        ]
        for secret in samples:
            c = lcs.Candidate(source="clinical_library", origin="doc1", path=Path("doc1"), title="Guide")
            rep = lcs.Report()
            self.assertIsNone(lcs.no_filter_screen(c, f"clean header\n{secret}\n", rep), secret[:12])
            self.assertEqual(rep.skipped.get("secret_marker"), 1)
        # Degraded / unavailable canonical scanner must fail closed.
        c = lcs.Candidate(source="clinical_library", origin="doc1", path=Path("doc1"), title="Guide")
        with mock.patch.object(lcs.patient_filter, "check_patient_data", return_value={"degraded": True, "reasons": []}):
            with self.assertRaises(lcs.FailClosed):
                lcs.no_filter_screen(c, CLEAN, lcs.Report())
        with mock.patch.object(lcs, "patient_filter", None):
            with self.assertRaises(lcs.FailClosed):
                lcs.no_filter_screen(c, CLEAN, lcs.Report())

    def test_sync_doc_05_with_heading_keeps_qualifiers_and_repeats_table_headers(self):
        cases = [
            ("Weight > 40 kg > Adults", "## [Section: Weight > 40 kg > Adults]"),
            ("Paediatric > Dosing", "## [Section: Paediatric > Dosing]"),
            ("Pregnancy > Avoid", "## [Section: Pregnancy > Avoid]"),
            ("Renal impairment > eGFR < 30 mL/min", "## [Section: Renal impairment > eGFR < 30 mL/min]"),
            ("Age > 2 months > 10.2 Cessation", "## [Section: Age > 2 months > 10.2 Cessation]"),
            ("Contraindications > Severe > Hepatic", "## [Section: Contraindications > Severe > Hepatic]"),
        ]
        for path, want in cases:
            out = lcs.with_heading(path, "synthetic text", "Guide")
            self.assertTrue(out.startswith(want + "\n\n"), f"{path!r} -> {out!r}")
        table = "| Drug | Reason |\n| --- | --- |\n" + "\n".join(f"| drug-{i} | contraindicated example line {i} |" for i in range(60))
        out = lcs.with_heading("Guide > Contraindications", table, "Guide")
        self.assertGreaterEqual(out.count("## [Section: Contraindications (continued)]"), 1)
        self.assertGreaterEqual(out.count("| Drug | Reason |\n| --- | --- |"), 2)

    def test_sync_doc_06_composite_ids_table_name_and_missing_pages(self):
        self.assertEqual(sorted(["d__table_p10_1", "d__table_p2_1"], key=lcs.section_order), ["d__table_p2_1", "d__table_p10_1"])
        self.assertEqual(sorted(["d__table_p10_t2", "d__table_p2_t1"], key=lcs.section_order), ["d__table_p2_t1", "d__table_p10_t2"])
        self.assertEqual(sorted(["d__fig_p10_f1", "d__fig_p2_f1"], key=lcs.section_order), ["d__fig_p2_f1", "d__fig_p10_f1"])
        self.assertEqual(sorted(["d__rescue_p10", "d__rescue_p2"], key=lcs.section_order), ["d__rescue_p2", "d__rescue_p10"])
        self.assertEqual(sorted(["d__table_10_part2", "d__table_2_part1"], key=lcs.section_order), ["d__table_2_part1", "d__table_10_part2"])
        self.assertEqual(lcs.table_name("Sec > Table: Table 1", 5), "Sec > Table on page 5")
        self.assertEqual(lcs.table_name("Sec > Table: table-2", 5), "Sec > Table on page 5")
        missing: list[str] = []
        ordered = lcs.in_page_order(
            [("d__parent_001",), ("d__table_p2_1",), ("d__parent_002",), ("d__table_mystery",)],
            {"d__parent_001": 1, "d__parent_002": 3},
            missing_pages=missing,
        )
        self.assertEqual([x[0] for x in ordered], ["d__parent_001", "d__table_p2_1", "d__parent_002", "d__table_mystery"])
        self.assertEqual(missing, ["d__table_mystery"])

    def test_sync_doc_07_write_hold_and_delete_only_proven_check(self):
        import io
        from contextlib import redirect_stdout
        cfg = self.base / "cfg-hold.json"
        cfg.write_text(json.dumps(self.config), encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = lcs.main(["--config", str(cfg), "--state-dir", str(self.base / "st-hold"), "--apply"])
        self.assertEqual(code, 3)
        self.assertIn("Write-mode hold", json.loads(buf.getvalue())["fail_closed"])
        # Delete-only clinical_library --apply requires --proven; refused PHI/secret/B3 removals do not.
        state = {"items": {"k1": {"source": "clinical_library", "origin": "d1", "root_id": "r1"}}}
        with self.assertRaises(lcs.FailClosed):
            lcs.check_proven([], None, state=state, deletes=["k1"], refused_keys=set())
        lcs.check_proven([], None, state=state, deletes=["k1"], refused_keys={"k1"})
        ps1 = (Path(__file__).parent / "run-sync.ps1").read_text(encoding="utf-8")
        self.assertIn("-ReleaseWriteHold", ps1)
        self.assertIn("-Proven", ps1)
        self.assertIn("Write-mode hold (21 Dec 2026)", ps1)
        install_ps1 = (Path(__file__).parent / "install-schedule.ps1").read_text(encoding="utf-8")
        self.assertIn("param([switch]$ReleaseWriteHold)", install_ps1)
        self.assertIn("Write-mode hold (21 Dec 2026)", install_ps1)
        self.assertIn("exit 3", install_ps1)

    def test_sync_doc_17_split_headings_fingerprint_and_unique_temp_files(self):
        doc = "## [Section: Contraindications]\n\n" + "\n\n".join(f"item {i} " + ("word " * 120) for i in range(30))
        parts = lcs.split_for_upload(doc, limit=2000)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p.encode("utf-8")) <= 2000 for p in parts))
        self.assertTrue(parts[1].startswith("## [Section: Contraindications (continued)]\n\n"))
        # screen_fingerprint changes when patient_filter.__file__ changes.
        fp1 = lcs.screen_fingerprint()
        pf_copy = self.base / "pf_fake.py"
        pf_copy.write_bytes(Path(lcs.patient_filter.__file__).read_bytes() + b"\n# changed\n")
        with mock.patch.object(lcs.patient_filter, "__file__", str(pf_copy)):
            fp2 = lcs.screen_fingerprint()
        self.assertNotEqual(fp1, fp2)
        # save_state leaves no .tmp artifacts behind.
        st_path = self.base / "state-test.json"
        lcs.save_state(st_path, {"items": {}, "tokens_by_month": {"2026-12": 42}})
        self.assertEqual(list(self.base.glob("*.tmp")), [])

    def test_diagnose_refused_uses_in_page_order(self):
        src = (Path(__file__).parent / "diagnose_refused.py").read_text(encoding="utf-8")
        self.assertIn("lcs.in_page_order", src)
        self.assertIn("chunks_meta", src)

    def test_sync_doc_09_failed_old_id_delete_persists_and_retries_next_run(self):
        class FailDeleteClient(FakeClient):
            def __init__(self, fail_deletes=0):
                super().__init__()
                self.fail_deletes = fail_deletes

            def delete(self, item_id: str) -> None:
                if self.fail_deletes:
                    self.fail_deletes -= 1
                    raise RuntimeError("cf delete failed")
                super().delete(item_id)

        p = self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        old_key = next(iter(state["items"]))
        old_id = state["items"][old_key]["item_id"]
        self.assertTrue(old_id)

        # Edit document: replacement uploads cleanly (new id), old_id delete fails -> must persist in pending_deletes.
        p.write_text(CLEAN + " updated version", encoding="utf-8")
        c1 = FailDeleteClient(fail_deletes=1)
        c1.n = 10  # ensure replacement gets a distinct item_id
        state, r1 = self.run_sync(state, apply=True, client=c1)
        new_id = state["items"][old_key]["item_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(r1.uploaded, 1)
        self.assertEqual(r1.upload_errors, 1)
        self.assertEqual(c1.deletes, [])
        self.assertEqual(state.get("pending_deletes"), [old_id])

        # Next run with NO file changes: plan() has 0 uploads / 0 deletes, yet apply() drains pending_deletes.
        c2 = FailDeleteClient(fail_deletes=0)
        state, r2 = self.run_sync(state, apply=True, client=c2)
        self.assertEqual(r2.uploaded, 0)
        self.assertEqual(r2.upload_errors, 0)
        self.assertEqual(r2.deleted, 1)
        self.assertEqual(c2.deletes, [old_id])
        self.assertNotIn("pending_deletes", state)

        # Guard: if pending_deletes ever contains a currently live item_id, never delete it.
        state["pending_deletes"] = [new_id]
        c3 = FailDeleteClient(fail_deletes=0)
        state, r3 = self.run_sync(state, apply=True, client=c3)
        self.assertEqual(c3.deletes, [])
        self.assertEqual(r3.deleted, 0)
        self.assertNotIn("pending_deletes", state)

    def test_sync_doc_09_unresolved_replacement_id_persists_and_cleans_up_next_run(self):
        class EmptyIdClient(FakeClient):
            def __init__(self, found_id="", fail_find=False):
                super().__init__()
                self.found_id = found_id
                self.fail_find = fail_find

            def upload(self, path: Path, metadata: dict) -> str:
                super().upload(path, metadata)
                return ""

            def find_id(self, key: str) -> str:
                if self.fail_find:
                    raise RuntimeError("lookup timeout")
                return self.found_id

        p = self.write("a.md", CLEAN)
        state, _ = self.run_sync(apply=True)
        old_key = next(iter(state["items"]))
        old_id = state["items"][old_key]["item_id"]

        # Replacement upload returns empty item_id and find_id fails -> pending_old_id persisted + upload_errors == 1.
        p.write_text(CLEAN + " v2", encoding="utf-8")
        c1 = EmptyIdClient(fail_find=True)
        state, r1 = self.run_sync(state, apply=True, client=c1)
        self.assertEqual(r1.uploaded, 1)
        self.assertEqual(r1.upload_errors, 1)
        self.assertEqual(state["items"][old_key]["item_id"], "")
        self.assertEqual(state["items"][old_key].get("pending_old_id"), old_id)
        self.assertEqual(c1.deletes, [])

        # Next unchanged run resolves the replacement ID via find_id and deletes old_id.
        c2 = EmptyIdClient(found_id="id-new-resolved")
        state, r2 = self.run_sync(state, apply=True, client=c2)
        self.assertEqual(r2.uploaded, 0)
        self.assertEqual(r2.upload_errors, 0)
        self.assertEqual(r2.deleted, 1)
        self.assertEqual(c2.deletes, [old_id])
        self.assertEqual(state["items"][old_key]["item_id"], "id-new-resolved")
        self.assertNotIn("pending_old_id", state["items"][old_key])
        self.assertNotIn("pending_deletes", state)

        # Refusal path: if an unresolved replacement subsequently fails screening, delete_key must also delete old_id
        # (or retain it in pending_deletes if deleting old_id fails).
        p2 = self.write("b.md", CLEAN)
        st2, _ = self.run_sync(apply=True)
        b_key = [k for k in st2["items"] if "b.md" in st2["items"][k]["origin"]][0]
        b_old_id = st2["items"][b_key]["item_id"]
        p2.write_text(CLEAN + " v2", encoding="utf-8")
        st2, r_u = self.run_sync(st2, apply=True, client=EmptyIdClient(fail_find=True))
        self.assertEqual(r_u.upload_errors, 1)
        self.assertEqual(st2["items"][b_key].get("pending_old_id"), b_old_id)
        # Now make b.md fail screening (synthetic secret token) -> immediate refused_keys delete must remove BOTH IDs.
        p2.write_text(CLEAN + "\n" + "".join(["mcpsk", "_", "Z" * 24]) + "\n", encoding="utf-8")
        c_refuse = EmptyIdClient(found_id="id-b-new")
        st2, r_ref = self.run_sync(st2, apply=True, client=c_refuse)
        self.assertEqual(r_ref.upload_errors, 0)
        self.assertNotIn(b_key, st2["items"])
        self.assertIn("id-b-new", c_refuse.deletes)
        self.assertIn(b_old_id, c_refuse.deletes)
        self.assertNotIn("pending_deletes", st2)

        # Consecutive unresolved replacements: v1 (c_old_id) -> v2 (no ID, find_id fails) -> v3 (pre-upload find_id
        # resolves v2-id, v3 upload also returns no ID & post-upload find_id fails) must preserve BOTH c_old_id & v2-id.
        class ConsecutiveClient(FakeClient):
            def __init__(self, find_seq):
                super().__init__()
                self.find_seq = list(find_seq)

            def upload(self, path: Path, metadata: dict) -> str:
                super().upload(path, metadata)
                return ""

            def find_id(self, key: str) -> str:
                nxt = self.find_seq.pop(0) if self.find_seq else ""
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt

        p3 = self.write("c.md", CLEAN)
        st3, _ = self.run_sync(apply=True)
        c_key = [k for k in st3["items"] if "c.md" in st3["items"][k]["origin"]][0]
        c_old_id = st3["items"][c_key]["item_id"]
        p3.write_text(CLEAN + " v2", encoding="utf-8")
        st3, _ = self.run_sync(st3, apply=True, client=ConsecutiveClient([RuntimeError("timeout")]))
        self.assertEqual(st3["items"][c_key].get("pending_old_id"), c_old_id)
        # v3 edit: pre-upload find_id returns "id-c-v2", post-upload find_id times out -> c_old_id is deleted/queued
        # and pending_old_id becomes "id-c-v2".
        p3.write_text(CLEAN + " version 3 longer", encoding="utf-8")
        c_v3 = ConsecutiveClient(["id-c-v2", RuntimeError("post timeout")])
        st3, r_v3 = self.run_sync(st3, apply=True, client=c_v3)
        self.assertEqual(r_v3.upload_errors, 1)
        self.assertIn(c_old_id, c_v3.deletes)
        self.assertEqual(st3["items"][c_key].get("pending_old_id"), "id-c-v2")
        # Final unchanged run resolves v3 ID and deletes id-c-v2.
        c_v4 = ConsecutiveClient(["id-c-v3"])
        st3, r_v4 = self.run_sync(st3, apply=True, client=c_v4)
        self.assertEqual(r_v4.upload_errors, 0)
        self.assertEqual(c_v4.deletes, ["id-c-v2"])
        self.assertEqual(st3["items"][c_key]["item_id"], "id-c-v3")
        self.assertNotIn("pending_old_id", st3["items"][c_key])

        # Stale lookup returning only old_id (or [old_id, new_id]) must never clear pending_old_id using old_id.
        class ListIdsClient(FakeClient):
            def __init__(self, listed_ids):
                super().__init__()
                self.listed_ids = list(listed_ids)

            def upload(self, path: Path, metadata: dict) -> str:
                super().upload(path, metadata)
                return ""

            def find_ids(self, key: str) -> list[str]:
                return list(self.listed_ids)

            def find_id(self, key: str) -> str:
                return self.listed_ids[0] if self.listed_ids else ""

        p4 = self.write("d.md", CLEAN)
        st4, _ = self.run_sync(apply=True)
        d_key = [k for k in st4["items"] if "d.md" in st4["items"][k]["origin"]][0]
        d_old_id = st4["items"][d_key]["item_id"]
        p4.write_text(CLEAN + " d-version-2", encoding="utf-8")
        # Upload returns "" and items list only shows d_old_id -> must stay unresolved with upload_errors == 1.
        c_only_old = ListIdsClient([d_old_id])
        st4, r_old = self.run_sync(st4, apply=True, client=c_only_old)
        self.assertEqual(r_old.upload_errors, 1)
        self.assertEqual(st4["items"][d_key]["item_id"], "")
        self.assertEqual(st4["items"][d_key].get("pending_old_id"), d_old_id)
        self.assertEqual(c_only_old.deletes, [])
        # Next run: items list returns [d_old_id, "id-d-new"] -> picks "id-d-new" and deletes d_old_id.
        c_both = ListIdsClient([d_old_id, "id-d-new"])
        st4, r_both = self.run_sync(st4, apply=True, client=c_both)
        self.assertEqual(r_both.upload_errors, 0)
        self.assertEqual(st4["items"][d_key]["item_id"], "id-d-new")
        self.assertEqual(c_both.deletes, [d_old_id])
        self.assertNotIn("pending_old_id", st4["items"][d_key])
        self.assertNotIn("pending_deletes", st4)

        # Codex P1 (5067212185): refused unresolved replacement when find_ids lists [old_id, replacement_id]
        # must delete BOTH copies (not stop at find_id() -> old_id and orphan replacement_id).
        p5 = self.write("e.md", CLEAN)
        st5, _ = self.run_sync(apply=True)
        e_key = [k for k in st5["items"] if "e.md" in st5["items"][k]["origin"]][0]
        e_old_id = st5["items"][e_key]["item_id"]
        p5.write_text(CLEAN + " v2", encoding="utf-8")
        st5, _ = self.run_sync(st5, apply=True, client=ListIdsClient([e_old_id]))
        self.assertEqual(st5["items"][e_key]["item_id"], "")
        self.assertEqual(st5["items"][e_key].get("pending_old_id"), e_old_id)
        # Refuse e.md while lookup lists old_id BEFORE replacement_id.
        p5.write_text(CLEAN + "\n" + "".join(["mcpsk", "_", "Q" * 24]) + "\n", encoding="utf-8")
        c_ref_both = ListIdsClient([e_old_id, "id-e-replacement"])
        st5, r_ref_both = self.run_sync(st5, apply=True, client=c_ref_both)
        self.assertEqual(r_ref_both.upload_errors, 0)
        self.assertEqual(set(c_ref_both.deletes), {e_old_id, "id-e-replacement"})
        self.assertNotIn(e_key, st5["items"])
        self.assertNotIn("pending_deletes", st5)

        # Also when replacement has not surfaced in listing yet during refusal: delete old_id, retain unresolved entry,
        # and remove replacement once it appears on the next run.
        p6 = self.write("f.md", CLEAN)
        st6, _ = self.run_sync(apply=True)
        f_key = [k for k in st6["items"] if "f.md" in st6["items"][k]["origin"]][0]
        f_old_id = st6["items"][f_key]["item_id"]
        p6.write_text(CLEAN + " v2", encoding="utf-8")
        st6, _ = self.run_sync(st6, apply=True, client=ListIdsClient([f_old_id]))
        p6.write_text(CLEAN + "\n" + "".join(["mcpsk", "_", "R" * 24]) + "\n", encoding="utf-8")
        c_only_old_ref = ListIdsClient([f_old_id])
        st6, r_wait = self.run_sync(st6, apply=True, client=c_only_old_ref)
        self.assertEqual(c_only_old_ref.deletes, [f_old_id])
        self.assertEqual(r_wait.upload_errors, 1)
        self.assertIn(f_key, st6["items"])
        self.assertTrue(st6["items"][f_key].get("pending_replacement"))
        # Codex P1 (5067586394): a second stale listing still showing [f_old_id] must NOT mistake f_old_id for the replacement.
        c_stale_old_again = ListIdsClient([f_old_id])
        st6, r_wait2 = self.run_sync(st6, apply=True, client=c_stale_old_again)
        self.assertEqual(r_wait2.upload_errors, 1)
        self.assertIn(f_key, st6["items"])
        self.assertIn(f_old_id, st6["items"][f_key].get("superseded_ids", []))
        c_late_rep = ListIdsClient(["id-f-replacement"])
        st6, r_done = self.run_sync(st6, apply=True, client=c_late_rep)
        self.assertEqual(r_done.upload_errors, 0)
        self.assertEqual(c_late_rep.deletes, ["id-f-replacement"])
        self.assertNotIn(f_key, st6["items"])

        # Codex P1 (5067586399): after consecutive unresolved replacements where v1 stays in pending_deletes due to a
        # failed delete, a listing ordered [v1, v2, v3] must exclude v1 and v2 and select v3 as the live replacement.
        class FailDeleteForClient(ListIdsClient):
            def __init__(self, listed_ids, fail_ids):
                super().__init__(listed_ids)
                self.fail_ids = set(fail_ids)

            def delete(self, item_id: str) -> None:
                if item_id in self.fail_ids:
                    raise RuntimeError(f"delete failed for {item_id}")
                super().delete(item_id)

        p7 = self.write("g.md", CLEAN)
        st7, _ = self.run_sync(apply=True)
        g_key = [k for k in st7["items"] if "g.md" in st7["items"][k]["origin"]][0]
        v1 = st7["items"][g_key]["item_id"]
        # v2 upload returns "" and listing still only shows [v1] -> pending_old_id = v1.
        p7.write_text(CLEAN + " v2", encoding="utf-8")
        st7, _ = self.run_sync(st7, apply=True, client=ListIdsClient([v1]))
        self.assertEqual(st7["items"][g_key].get("pending_old_id"), v1)
        # v3 edit: pre-upload sees [v1, "id-g-v2"] (resolves old_id="id-g-v2"), post-upload sees only [v1, "id-g-v2"],
        # and deleting v1 fails so v1 remains in pending_deletes while pending_old_id becomes "id-g-v2".
        p7.write_text(CLEAN + " version 3", encoding="utf-8")
        c_g_v3 = FailDeleteForClient([v1, "id-g-v2"], fail_ids={v1})
        st7, r_g_v3 = self.run_sync(st7, apply=True, client=c_g_v3)
        self.assertGreaterEqual(r_g_v3.upload_errors, 1)
        self.assertIn(v1, st7.get("pending_deletes", []))
        self.assertEqual(st7["items"][g_key].get("pending_old_id"), "id-g-v2")
        # Next unchanged run: listing is [v1, "id-g-v2", "id-g-v3"] -> must pick "id-g-v3" and delete BOTH v1 and "id-g-v2".
        c_g_resolve = ListIdsClient([v1, "id-g-v2", "id-g-v3"])
        st7, r_g_res = self.run_sync(st7, apply=True, client=c_g_resolve)
        self.assertEqual(r_g_res.upload_errors, 0)
        self.assertEqual(st7["items"][g_key]["item_id"], "id-g-v3")
        self.assertEqual(set(c_g_resolve.deletes), {v1, "id-g-v2"})
        self.assertNotIn("pending_old_id", st7["items"][g_key])
        self.assertNotIn("superseded_ids", st7["items"][g_key])
        self.assertNotIn("pending_deletes", st7)

        # Codex P1 (PRRT_kwDOVOS7887JWrlK): while v2's replacement ID is still unresolved (lookup lists only [v1]),
        # editing to v3 must defer uploading v3 instead of creating a second unresolved upload sharing pending_old_id.
        p8 = self.write("h.md", CLEAN)
        st8, _ = self.run_sync(apply=True)
        h_key = [k for k in st8["items"] if "h.md" in st8["items"][k]["origin"]][0]
        hv1 = st8["items"][h_key]["item_id"]
        p8.write_text(CLEAN + " v2", encoding="utf-8")
        st8, _ = self.run_sync(st8, apply=True, client=ListIdsClient([hv1]))
        self.assertEqual(st8["items"][h_key].get("pending_old_id"), hv1)
        p8.write_text(CLEAN + " version 3 deferred", encoding="utf-8")
        c_defer = ListIdsClient([hv1])
        st8, r_defer = self.run_sync(st8, apply=True, client=c_defer)
        self.assertEqual(r_defer.upload_errors, 1)
        self.assertEqual(c_defer.uploads, [])
        self.assertEqual(st8["items"][h_key].get("pending_old_id"), hv1)
        # Once v2 surfaces as [hv1, "id-h-v2"], v2 resolves, hv1 deletes, and v3 uploads cleanly.
        c_resume = ListIdsClient([hv1, "id-h-v2"])
        st8, r_resume = self.run_sync(st8, apply=True, client=c_resume)
        self.assertEqual(r_resume.uploaded, 1)
        self.assertIn(hv1, c_resume.deletes)
        self.assertEqual(st8["items"][h_key].get("pending_old_id"), "id-h-v2")


if __name__ == "__main__":
    unittest.main()
