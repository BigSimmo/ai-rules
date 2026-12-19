"""Decision 2A admission matrix for library_cloud_sync.may_publish and the upload sink (invented rows only)."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import library_cloud_sync as lcs  # noqa: E402

B1, B2, B3 = "BUCKET_1_PUBLIC_LITERATURE_COLAB_OK", "BUCKET_2_ZORBEL_PRIVATE_NOTES", "BUCKET_3_PATIENT"
TEXT = "Zorbel clinic Form Z: check the widget level twelve hours after the last dose. " * 10
GRANT = {"private": {"granted_on": "2026-12-01"}}
MISSING = object()  # key absent altogether

# (bucket, phi_flags) -> (allowed on public, allowed on private with grant). Written out by hand, not derived.
MATRIX = {
    (B1, 0): (True, True), (B1, 1): (False, False), (B1, MISSING): (False, False), (B1, "0"): (False, False),
    (B1, None): (False, False),
    (B2, 0): (False, True), (B2, 1): (False, False), (B2, MISSING): (False, False), (B2, "0"): (False, False),
    (B2, None): (False, False),
    (B3, 0): (False, False), (B3, 1): (False, False), (B3, MISSING): (False, False), (B3, "0"): (False, False),
    (B3, None): (False, False),
    (None, 0): (False, False), ("", 0): (False, False), (MISSING, 0): (False, False),
}


def rec(bucket, phi):
    r = {}
    if bucket is not MISSING:
        r["buckets"] = [] if bucket is None else [bucket]
    if phi is not MISSING:
        r["phi_flags"] = phi
    return r


class RecordingSink:
    """Stands in for the Cloudflare client: records what would leave the PC, sends nothing."""
    def __init__(self):
        self.uploads: list[tuple[str, dict]] = []
        self.deletes: list[str] = []

    def public_endpoint_off(self):
        return True

    def upload(self, path, metadata):
        self.uploads.append((metadata["title"], metadata))
        return f"id{len(self.uploads)}"

    def find_id(self, key):
        return ""

    def delete(self, item_id):
        self.deletes.append(item_id)


class MayPublishMatrix(unittest.TestCase):
    def test_exact_matrix(self):
        for (bucket, phi), (pub, priv) in MATRIX.items():
            r = rec(bucket, phi)
            with self.subTest(bucket=bucket, phi=phi):
                self.assertEqual(lcs.may_publish(r, "public", True)[0], pub)
                self.assertEqual(lcs.may_publish(r, "private", True)[0], priv)

    def test_unknown_routes_refuse_everything(self):
        for route in ("", None, "internal", "PRIVATE", "both", 1):
            for (bucket, phi) in MATRIX:
                self.assertFalse(lcs.may_publish(rec(bucket, phi), route, True)[0], (route, bucket, phi))
            self.assertFalse(lcs.may_publish({"kind": "folder"}, route, True)[0])

    def test_private_needs_explicit_current_grant(self):
        for grant in (False, None, "yes", 1, 0):
            self.assertFalse(lcs.may_publish(rec(B1, 0), "private", grant)[0], grant)
            self.assertFalse(lcs.may_publish(rec(B2, 0), "private", grant)[0], grant)
        self.assertTrue(lcs.may_publish(rec(B1, 0), "public", False)[0])  # public does not use the grant

    def test_phi_must_be_integer_zero_everywhere(self):
        for bad in (0.0, True, False, "0", " 0", "", None, -0.5, 2, [0, 1], [0, None], [0, "0"], []):
            self.assertFalse(lcs.may_publish(rec(B1, bad), "private", True)[0], repr(bad))
        self.assertTrue(lcs.may_publish(rec(B1, [0, 0]), "private", True)[0])

    def test_buckets_must_be_one_clear_tier(self):
        for buckets in ([], [""], [B1, B3], [B1, B2], [B1, ""], ["BUCKET_4_X"], ["bucket_x"], [None], "nonsense"):
            self.assertFalse(lcs.may_publish({"buckets": buckets, "phi_flags": 0}, "private", True)[0], buckets)
        self.assertTrue(lcs.may_publish({"buckets": [B1, B1], "phi_flags": [0]}, "private", True)[0])
        self.assertTrue(lcs.may_publish({"buckets": B2, "phi_flags": [0]}, "private", True)[0])

    def test_garbage_records_refused(self):
        for r in (None, [], "x", 3, {}, {"kind": "other"}):
            self.assertFalse(lcs.may_publish(r, "private", True)[0], r)

    def test_folder_documents_never_public(self):
        self.assertFalse(lcs.may_publish({"kind": "folder"}, "public", True)[0])
        self.assertFalse(lcs.may_publish({"kind": "folder"}, "private", False)[0])
        self.assertTrue(lcs.may_publish({"kind": "folder"}, "private", True)[0])

    def test_grant_dates(self):
        import datetime as dt
        today = dt.date(2026, 12, 19)
        f = lambda g: lcs.current_grant({"cloud_grants": {"private": g}}, "private", today)
        self.assertTrue(f({"granted_on": "2026-12-19"}))
        self.assertTrue(f({"granted_on": "2026-12-01", "expires_on": "2026-12-19"}))
        self.assertFalse(f({"granted_on": "2026-12-20"}))
        self.assertFalse(f({"granted_on": "2026-12-01", "expires_on": "2026-12-18"}))
        self.assertFalse(f({"granted_on": "nope"}))
        self.assertFalse(f({}))
        self.assertFalse(f(True))
        self.assertFalse(lcs.current_grant({}, "private", today))
        self.assertFalse(lcs.current_grant({"cloud_grants": GRANT}, "internal", today))

    def test_route_for_instance(self):
        self.assertEqual(lcs.route_for_instance("josh-private-library"), "private")
        self.assertEqual(lcs.route_for_instance("josh-public-library"), "public")
        for n in ("", "library", "private-public", "x"):
            self.assertIsNone(lcs.route_for_instance(n))


class SinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.drive = self.base / "Drive"
        self.drive.mkdir()
        self.state_path = self.base / "state.json"

    def tearDown(self):
        self.tmp.cleanup()

    def catalogue(self, rows, with_phi_column=True):
        """rows: (doc_id, bucket, phi). phi_flags has no column affinity so "0" stays text and None stays NULL."""
        root = self.base / "clin"
        root.mkdir(exist_ok=True)
        db = root / "guidelines_catalog.sqlite"
        db.unlink(missing_ok=True)
        con = sqlite3.connect(db)
        phi_col = ", phi_flags" if with_phi_column else ""
        con.execute(f"CREATE TABLE documents (doc_id TEXT, title TEXT, privacy_bucket TEXT{phi_col}, source_path TEXT)")
        con.execute("CREATE TABLE parent_sections (parent_id TEXT, doc_id TEXT, ordinal INTEGER, parent_section_text TEXT)")
        for did, bucket, phi in rows:
            f = self.drive / f"{did}.pdf"
            f.write_text("x")
            vals = (did, f"T-{did}", bucket) + ((phi,) if with_phi_column else ()) + (str(f),)
            con.execute(f"INSERT INTO documents VALUES ({','.join('?' * len(vals))})", vals)
            con.execute("INSERT INTO parent_sections VALUES (?,?,?,?)", (f"{did}_0", did, 0, TEXT + did))
        con.commit()
        con.close()
        return root

    def config(self, root, patient_match="off"):
        src = {"source": "clinical_library", "kind": "rag_store", "root": str(root), "patient_match": patient_match,
               "allowed_buckets": ["BUCKET_1_*", "BUCKET_2_*", "BUCKET_3_*"],
               "require_source_under": [str(self.drive)]}
        if patient_match != "off":
            del src["require_source_under"]
        return {"sources": [src], "cloud_grants": GRANT}

    def run_sync(self, config, route, sink, grant=None):
        state = {"items": {}, "synced_at": "2026-12-19T00:00:00+00:00"}
        report = lcs.Report()
        keep, readable = lcs.collect(config, state, report, state["synced_at"], route=route)
        uploads, deletes = lcs.plan(keep, readable, state, report)
        lcs.apply(uploads, deletes, state, report, sink, 10**9, False, self.state_path,
                  route=route, grant=lcs.current_grant(config, route) if grant is None else grant)
        return state, report

    def rows(self):
        out, n = [], 0
        for (bucket, phi) in MATRIX:
            if bucket is MISSING or phi is MISSING:
                continue  # an absent key only exists per-record (covered above); a SQL row always has a value
            n += 1
            out.append((f"d{n}", bucket, phi))
        return out

    def expected(self, rows, route):
        idx = 0 if route == "public" else 1
        return sorted(f"T-{d}" for d, b, p in rows if MATRIX[(b, p)][idx])

    def test_only_matrix_allowed_rows_reach_the_sink(self):
        rows = self.rows()
        for patient_match in ("off", "skip"):
            for route in ("public", "private"):
                with self.subTest(patient_match=patient_match, route=route):
                    sink = RecordingSink()
                    root = self.catalogue(rows)
                    self.run_sync(self.config(root, patient_match), route, sink)
                    self.assertEqual(sorted(t for t, _ in sink.uploads), self.expected(rows, route))

    def test_unknown_route_or_no_grant_sends_nothing_and_deletes_nothing(self):
        root = self.catalogue(self.rows())
        for route, grant in ((None, True), ("internal", True), ("private", False)):
            sink = RecordingSink()
            cfg = self.config(root)
            if route == "private":
                cfg = {**cfg, "cloud_grants": {}}
            _, rep = self.run_sync(cfg, route, sink, grant=grant)
            self.assertEqual((sink.uploads, sink.deletes), ([], []), route)

    def test_rejected_rows_make_zero_outbound_calls(self):
        sink = RecordingSink()
        root = self.catalogue([("d1", B3, 0), ("d2", B2, 1), ("d3", None, 0), ("d4", B1, None), ("d5", B1, "0")])
        self.run_sync(self.config(root), "private", sink)
        self.assertEqual(sink.uploads, [])
        self.assertEqual(sink.deletes, [])

    def test_regression_patient_match_off_no_longer_bypasses_bucket_and_phi(self):
        # Before the fix: patient_match "off" skipped the bucket allowlist and phi_flags checks, so a B2 document,
        # a document with no bucket and a document with non-zero phi_flags all reached the sink.
        sink = RecordingSink()
        root = self.catalogue([("d1", B1, 0), ("d2", B2, 0), ("d3", None, 0), ("d4", B1, 3), ("d5", B1, None)])
        cfg = self.config(root)
        cfg["sources"][0]["allowed_buckets"] = ["BUCKET_1_*"]  # the shipped sources.json allowlist
        self.run_sync(cfg, "private", sink)
        self.assertEqual([t for t, _ in sink.uploads], ["T-d1"])

    def test_candidate_without_admission_is_refused_at_the_sink(self):
        state = {"items": {}, "synced_at": "2026-12-19T00:00:00+00:00"}
        report = lcs.Report()
        c = lcs.Candidate(source="library", origin="a.md", path=Path("a.md"), title="a", root_id="r")
        c.markdown, c.md_sha, c.key = "# a\n\nbody\n", "sha", "k"
        sink = RecordingSink()
        lcs.apply([c], [], state, report, sink, 10**9, False, self.state_path, route="private", grant=True)
        self.assertEqual(sink.uploads, [])
        self.assertEqual(report.admission_refused, 1)

    def test_missing_phi_column_refuses_every_row_with_count(self):
        root = self.catalogue([("d1", B1, 0), ("d2", B1, 0), ("d3", B2, 0)], with_phi_column=False)
        for route in ("public", "private"):
            sink = RecordingSink()
            with self.assertRaises(lcs.FailClosed) as cm:
                self.run_sync(self.config(root), route, sink)
            self.assertIn("all 3 rows refused", str(cm.exception))
            self.assertEqual((sink.uploads, sink.deletes), ([], []))

    def test_missing_bucket_labels_everywhere_refuses_every_row_with_count(self):
        root = self.catalogue([("d1", None, 0), ("d2", "", 0)])
        sink = RecordingSink()
        with self.assertRaises(lcs.FailClosed) as cm:
            self.run_sync(self.config(root), "private", sink)
        self.assertIn("all 2 rows refused", str(cm.exception))
        self.assertEqual(sink.uploads, [])

    def test_folder_sources_never_go_public_and_need_the_grant(self):
        lib = self.base / "Library"
        lib.mkdir()
        (lib / "guide.md").write_text(TEXT, encoding="utf-8")
        cfg = {"sources": [{"source": "library", "root": str(lib)}], "cloud_grants": GRANT}
        for route, grant, n in (("public", True, 0), ("private", False, 0), (None, True, 0), ("private", True, 1)):
            sink = RecordingSink()
            self.run_sync(cfg, route, sink, grant=grant)
            self.assertEqual(len(sink.uploads), n, (route, grant))


if __name__ == "__main__":
    unittest.main()
