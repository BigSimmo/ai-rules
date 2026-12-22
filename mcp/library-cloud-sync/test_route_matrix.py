"""Decision 2A admission matrix for library_cloud_sync.may_publish and the upload sink (invented rows only)."""
from __future__ import annotations

import datetime as dt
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

    def test_folder_documents_always_refused(self):
        # Josh, 22 Dec 2026 (privacy list #1): unlabelled folder documents are refused on both public and private routes.
        for route in ("public", "private"):
            for grant in (True, False):
                self.assertEqual(lcs.may_publish({"kind": "folder"}, route, grant), (False, "unlabelled_folder_refused"))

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
               "require_source_under": [str(self.drive)], "owner_approvals_optional": True}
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

    def test_folder_sources_always_refused(self):
        lib = self.base / "Library"
        lib.mkdir()
        (lib / "guide.md").write_text(TEXT, encoding="utf-8")
        cfg = {"sources": [{"source": "library", "root": str(lib)}], "cloud_grants": GRANT}
        for route, grant, why in (("public", True, "unlabelled_folder_refused"), ("private", False, "unlabelled_folder_refused"), (None, True, "route_unknown"), ("private", True, "unlabelled_folder_refused")):
            sink = RecordingSink()
            _, rep = self.run_sync(cfg, route, sink, grant=grant)
            self.assertEqual(len(sink.uploads), 0, (route, grant))
            self.assertEqual(rep.skipped.get(why), 1, (route, grant))


AP = {"zq1": {"private": "2026-12-19"}}   # invented ids only


class OwnerApprovalGate(unittest.TestCase):
    def test_exception_matrix(self):
        ok = lambda r, route, g=True, ap=AP: lcs.may_publish(r, route, g, ap)
        base = {"buckets": [B1], "phi_flags": [2], "doc_id": "zq1"}
        self.assertEqual(ok(base, "private"), (True, "owner_approved"))
        self.assertEqual(ok({**base, "buckets": [B2]}, "private"), (True, "owner_approved"))
        self.assertFalse(ok(base, "public")[0])                                    # never public
        self.assertFalse(ok({**base, "buckets": [B3]}, "private")[0])              # never B3
        self.assertFalse(ok({**base, "doc_id": "zq2"}, "private")[0])              # not listed
        self.assertFalse(ok({k: v for k, v in base.items() if k != "doc_id"}, "private")[0])
        self.assertFalse(ok(base, "private", ap=None)[0])                          # no list = no exceptions
        self.assertFalse(ok(base, "private", ap={"zq1": {}})[0])                   # listed without a date/route
        self.assertFalse(ok(base, "private", ap={"zq1": {"public": "2026-12-19"}})[0])
        self.assertFalse(ok(base, "private", g=False)[0])                          # still needs the grant
        for bad in (None, "2", True, 2.0, [], [2, None], [2, "0"]):                # missing / not a real integer
            self.assertFalse(ok({**base, "phi_flags": bad}, "private")[0], bad)
        self.assertFalse(ok({k: v for k, v in base.items() if k != "phi_flags"}, "private")[0])
        # zero stays admitted without any exception, and the exception does not change that
        self.assertEqual(lcs.may_publish({"buckets": [B1], "phi_flags": [0], "doc_id": "zq9"}, "private", True, {}), (True, "ok"))

    def test_loader(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "owner-approved-doc-ids.txt"
            src = {"owner_approved_doc_ids_file": str(f)}
            with self.assertRaises(lcs.FailClosed):                                # missing file stops the run
                lcs.load_owner_approvals(src)
            self.assertEqual(lcs.load_owner_approvals({**src, "owner_approvals_optional": True}), {})
            today = dt.date(2026, 12, 19)
            f.write_text("# note\n\nzq1\tjosh\t2026-12-19\tprivate\n", encoding="utf-8")
            self.assertEqual(lcs.load_owner_approvals(src, today), {"zq1": {"private": "2026-12-19"}})
            bad = ["zq2\tjosh\t2026-12-19\tpublic", "zq3\tjosh\t2099-01-01\tprivate", "zq4\tjosh\tnot-a-date\tprivate",
                   "zq5\t\t2026-12-19\tprivate", "zq6\tjosh\t2026-12-19", "zq7", "zq8 josh 2026-12-19 private",
                   "zq1\tjosh\t2026-12-19\tprivate\tx"]
            for line in bad:                                                       # one bad line stops the run, even beside good ones
                f.write_text("zq1\tjosh\t2026-12-19\tprivate\n" + line + "\n", encoding="utf-8")
                with self.assertRaises(lcs.FailClosed, msg=line):
                    lcs.load_owner_approvals(src, today)
                with self.assertRaises(lcs.FailClosed, msg=line):                  # opt-out does not excuse a malformed line
                    lcs.load_owner_approvals({**src, "owner_approvals_optional": True}, today)
            for text in ("", "# only notes\n\n"):                                  # no valid entry
                f.write_text(text, encoding="utf-8")
                with self.assertRaises(lcs.FailClosed):
                    lcs.load_owner_approvals(src, today)
                self.assertEqual(lcs.load_owner_approvals({**src, "owner_approvals_optional": True}, today), {})

    def test_default_path_is_pc_only_state_dir(self):
        self.assertEqual(lcs.DEFAULT_APPROVALS_FILE.name, "owner-approved-doc-ids.txt")
        self.assertEqual(lcs.DEFAULT_APPROVALS_FILE.parent, lcs.DEFAULT_STATE_DIR)


class ApprovalSyncTests(unittest.TestCase):
    setUp, tearDown, catalogue = SinkTests.setUp, SinkTests.tearDown, SinkTests.catalogue

    def cfg(self, root, approvals_lines=None):
        f = self.base / "owner-approved-doc-ids.txt"
        f.unlink(missing_ok=True)
        # None = a present file that lists no exceptions (a MISSING file stops the run: see test_missing_approvals_file_*)
        f.write_text("\n".join(approvals_lines if approvals_lines is not None else ["# no exceptions"]) + "\n", encoding="utf-8")
        src = {"source": "clinical_library", "kind": "rag_store", "root": str(root), "patient_match": "skip",
               "allowed_buckets": ["BUCKET_1_*", "BUCKET_2_*"], "owner_approved_doc_ids_file": str(f)}
        if approvals_lines is None:
            src["owner_approvals_optional"] = True   # a file with no valid entry stops the run unless the source opts out
        return {"sources": [src], "cloud_grants": GRANT}

    def go(self, cfg, route, sink, state=None, apply=True, **kw):
        state = state if state is not None else {"items": {}}
        state["synced_at"] = "2026-12-19T00:00:00+00:00"
        report = lcs.Report()
        refresh, cap = kw.pop("refresh_metadata", 0), kw.pop("max_tokens", 10**9)
        keep, readable = lcs.collect(cfg, state, report, state["synced_at"], route=route, refresh_metadata=refresh)
        uploads, deletes = lcs.plan(keep, readable, state, report, cap)
        if apply:
            lcs.apply(uploads, deletes, state, report, sink, cap, kw.pop("mass", False), self.state_path,
                      route=route, grant=lcs.current_grant(cfg, route), **kw)
        return state, report

    ROWS = [("a1", B1, 0), ("a2", B1, 3), ("a3", B1, 4), ("a4", B3, 5), ("a5", B2, 0), ("a6", B1, None)]
    LINES = ["a2\tjosh\t2026-12-19\tprivate", "a4\tjosh\t2026-12-19\tprivate", "a6\tjosh\t2026-12-19\tprivate"]

    def test_only_listed_nonzero_item_goes_private_with_metadata_and_never_public(self):
        root = self.catalogue(self.ROWS)
        sink = RecordingSink()
        self.go(self.cfg(root, self.LINES), "private", sink)
        got = {t: m for t, m in sink.uploads}
        self.assertEqual(sorted(got), ["T-a1", "T-a2", "T-a5"])    # a3 unlisted, a4 B3, a6 missing phi: never
        for m in got.values():                                     # all admission data rides in the ONE 5th field (5-field limit)
            self.assertEqual(set(m) - {"title", "source", "origin", "synced_at"}, {"screening"})
        self.assertEqual(got["T-a1"]["screening"], "c:B1:0")
        self.assertEqual(got["T-a2"]["screening"], "c:B1:3:owner")
        self.assertEqual(got["T-a5"]["screening"].split(":")[:2], ["c", "B2"])
        pub = RecordingSink()
        self.go(self.cfg(root, self.LINES), "public", pub)
        self.assertEqual(sorted(t for t, _ in pub.uploads), ["T-a1"])
        none = RecordingSink()
        self.go(self.cfg(root, None), "private", none)               # a present file with no exceptions listed
        self.assertEqual(sorted(t for t, _ in none.uploads), ["T-a1", "T-a5"])

    def in_cloud(self, root, lines):
        """State as an earlier run left it: every row uploaded and recorded (with metadata)."""
        st = {"items": {}}
        self.go(self.cfg(root, lines), "private", RecordingSink(), state=st)
        return st

    def origins(self, st):
        return {v["origin"] for v in st["items"].values()}

    def test_default_run_with_metadata_present_or_absent_reuploads_nothing(self):
        root = self.catalogue([(f"u{i}", B1, 0) for i in range(6)])
        st = self.in_cloud(root, None)
        for v in st["items"].values():
            v.pop("meta", None)                                   # items uploaded before metadata existed
        sink = RecordingSink()
        st, rep = self.go(self.cfg(root, None), "private", sink, state=st)
        self.assertEqual((sink.uploads, sink.deletes, rep.deleted, rep.uploaded), ([], [], 0, 0))

    def test_refresh_metadata_resends_at_most_n_upload_first_and_respects_max_tokens(self):
        root = self.catalogue([(f"r{i}", B1, 0) for i in range(6)])
        st = self.in_cloud(root, None)
        for v in st["items"].values():
            v.pop("meta", None)
            v["item_id"] = "old-" + v["origin"]
        order = []

        class Seq(RecordingSink):
            def upload(self, path, metadata):
                order.append(("up", metadata["title"]))
                return super().upload(path, metadata)

            def delete(self, item_id):
                order.append(("del", item_id))
                super().delete(item_id)
        sink = Seq()
        st, rep = self.go(self.cfg(root, None), "private", sink, state=st, refresh_metadata=2)
        self.assertEqual((len(sink.uploads), rep.refreshed, len(st["items"])), (2, 2, 6))
        for n in (0, 2, 4):                                          # new copy up before the old one goes
            self.assertEqual((order[n][0], order[n + 1][0]), ("up", "del")) if n < len(order) - 1 else None
        self.assertEqual(order[0][0], "up")
        self.assertEqual(sum(1 for o in st["items"].values() if str(o.get("meta", {}).get("screening", "")).startswith("c:B1:")), 2)
        # a second run continues with the next two; a token cap too small for any item re-sends none
        st, rep = self.go(self.cfg(root, None), "private", RecordingSink(), state=st, refresh_metadata=2)
        self.assertEqual(rep.refreshed, 2)
        st, rep = self.go(self.cfg(root, None), "private", RecordingSink(), state=st, refresh_metadata=5, max_tokens=1)
        self.assertEqual((rep.refreshed, rep.uploaded), (0, 0))

    def test_hard_label_refusals_already_in_cloud_are_deleted_at_once(self):
        # A1: B3, missing phi_flags, non-integer phi, an unlisted non-zero, an exclusion: each removed immediately.
        rows = [("k0", B1, 0), ("k1", B3, 0), ("k2", B1, None), ("k3", B1, "0"), ("k4", B1, 6), ("k5", B1, 0), ("k6", B1, 0),
                ("k7", B1, 0), ("k8", B1, 0), ("k9", B1, 0)]
        root = self.catalogue([(d, B1, 0) for d, _, _ in rows])
        st = self.in_cloud(root, None)
        self.assertEqual(len(st["items"]), 10)
        root = self.catalogue(rows)
        st, rep = self.go(self.cfg(root, None), "private", RecordingSink(), state=st, mass=True)
        self.assertEqual(self.origins(st), {"k0", "k5", "k6", "k7", "k8", "k9"})
        self.assertEqual((rep.deleted, rep.label_deletes_held), (4, 0))
        # an exclusion listed by josh
        ex = self.base / "excl.txt"
        ex.write_text("k0\n", encoding="utf-8")
        cfg = self.cfg(root, None)
        cfg["sources"][0]["exclude_doc_ids_file"] = str(ex)
        st, rep = self.go(cfg, "private", RecordingSink(), state=st, mass=True)
        self.assertNotIn("k0", self.origins(st))

    def test_owner_approved_items_are_neither_deleted_nor_refused(self):
        rows = [(f"o{i}", B1, 0) for i in range(8)] + [("p1", B1, 3), ("p2", B1, 9)]
        root = self.catalogue(rows)
        lines = ["p1\tjosh\t2026-12-19\tprivate", "p2\tjosh\t2026-12-19\tprivate"]
        st = self.in_cloud(root, lines)
        sink = RecordingSink()
        for flag in (False, True):
            st, rep = self.go(self.cfg(root, lines), "private", sink, state=st, allow_label_deletes=flag)
            self.assertTrue({"p1", "p2"} <= self.origins(st))
            self.assertEqual((rep.deleted, rep.admission_refused), (0, 0))
        self.assertEqual(sink.deletes, [])

    def test_tier_tightening_is_held_but_hard_refusals_are_not(self):
        root = self.catalogue([("t0", B1, 0), ("t1", B2, 0), ("t2", B2, 0), ("t3", B1, 0), ("t4", B1, 0), ("t5", B1, 0)])
        st = self.in_cloud(root, None)                               # private copy holds B2 items legitimately
        st, rep = self.go(self.cfg(root, None), "public", RecordingSink(), state=st)   # same items judged on the public route
        self.assertEqual((rep.label_deletes_held, rep.deleted), (2, 0))

    def test_no_grant_or_unknown_route_deletes_nothing_with_populated_state(self):
        rows = [(f"g{i}", B1, 0) for i in range(6)]
        root = self.catalogue(rows)
        st = self.in_cloud(root, None)
        before = set(st["items"])
        root = self.catalogue(rows[:2])                              # four documents gone from the catalogue
        for route, grant in ((None, True), ("private", False)):
            cfg = self.cfg(root, None)
            if route == "private":
                cfg["cloud_grants"] = {}
            sink = RecordingSink()
            st, rep = self.go(cfg, route, sink, state=st, mass=True)
            self.assertEqual((sink.deletes, sink.uploads, set(st["items"])), ([], [], before), (route, grant))
            self.assertEqual(rep.deletes_suppressed, 6)   # 4 gone from the catalogue + 2 not admitted without a grant

    def test_screening_refused_still_deleted_without_a_grant(self):
        root = self.catalogue([(f"s{i}", B1, 0) for i in range(5)])
        st = self.in_cloud(root, None)
        k = next(iter(st["items"]))
        cfg = {**self.cfg(root, None), "cloud_grants": {}}
        rep = lcs.Report()
        rep.refused_keys.add(k)
        keep, readable = lcs.collect(cfg, st, lcs.Report(), "2026-12-19T00:00:00+00:00", route="private")
        uploads, deletes = lcs.plan(keep, readable, st, rep)
        sink = RecordingSink()
        lcs.apply(uploads, deletes, st, rep, sink, 10**9, True, self.state_path, route="private", grant=False)
        self.assertNotIn(k, st["items"])
        self.assertEqual(len(st["items"]), 4)

    def test_missing_approvals_file_stops_the_run_with_populated_state(self):
        # Review 1: a missing/unreadable owner-approved list must NOT mean "no exceptions" (the 10 approved docs would be deleted).
        rows = [(f"m{i}", B1, 0) for i in range(8)] + [("p1", B1, 3), ("p2", B1, 9)]
        root = self.catalogue(rows)
        lines = ["p1\tjosh\t2026-12-19\tprivate", "p2\tjosh\t2026-12-19\tprivate"]
        st = self.in_cloud(root, lines)
        before = set(st["items"])
        cfg = self.cfg(root, lines)
        Path(cfg["sources"][0]["owner_approved_doc_ids_file"]).unlink()
        for route in ("private", None):                              # also on the default no-route run
            sink = RecordingSink()
            with self.assertRaises(lcs.FailClosed):
                self.go(cfg, route, sink, state=st, mass=True)
            self.assertEqual((sink.deletes, sink.uploads, set(st["items"])), ([], [], before))
        cfg["sources"][0]["owner_approvals_optional"] = True         # explicit opt-out: runs, no exceptions
        self.go(cfg, "private", RecordingSink(), state=st, mass=True)

    def test_bad_approvals_file_stops_the_run_and_deletes_nothing_with_populated_state(self):
        # Review-3 finding 1: empty file, spaces for TABs, future date, missing field: no run, no deletes, even with no route.
        rows = [(f"e{i}", B1, 0) for i in range(8)] + [("p1", B1, 3), ("p2", B1, 9)]
        root = self.catalogue(rows)
        good = ["p1\tjosh\t2026-12-19\tprivate", "p2\tjosh\t2026-12-19\tprivate"]
        st = self.in_cloud(root, good)
        before = set(st["items"])
        f = Path(self.cfg(root, good)["sources"][0]["owner_approved_doc_ids_file"])
        for text in ("", "# nothing yet\n", "p1 josh 2026-12-19 private\np2 josh 2026-12-19 private\n",
                     "p1\tjosh\t2099-01-01\tprivate\np2\tjosh\t2099-01-01\tprivate\n", "p1\tjosh\t2026-12-19\np2\tjosh\t2026-12-19\n",
                     good[0] + "\np2\tjosh\t2026-12-19\tpublic\n"):
            cfg = self.cfg(root, good)
            f.write_text(text, encoding="utf-8")
            for route in ("private", None):
                sink = RecordingSink()
                with self.assertRaises(lcs.FailClosed, msg=text):
                    self.go(cfg, route, sink, state=st, mass=True)
                self.assertEqual((sink.deletes, sink.uploads, set(st["items"])), ([], [], before), (text, route))

    def test_owner_item_dropped_from_the_list_is_held_not_deleted(self):
        rows = [(f"d{i}", B1, 0) for i in range(8)] + [("p1", B1, 3), ("p2", B1, 9)]
        root = self.catalogue(rows)
        both = ["p1\tjosh\t2026-12-19\tprivate", "p2\tjosh\t2026-12-19\tprivate"]
        st = self.in_cloud(root, both)
        for route in ("private", None):
            sink = RecordingSink()
            st2 = {**st, "items": dict(st["items"])}
            st2, rep = self.go(self.cfg(root, both[:1]), route, sink, state=st2)      # p2 dropped off the list
            self.assertIn("p2", self.origins(st2), route)
            self.assertEqual((sink.deletes, rep.deleted, rep.owner_holds), ([], 0, 1), route)
        sink = RecordingSink()
        st2, rep = self.go(self.cfg(root, both[:1]), "private", sink, state={**st, "items": dict(st["items"])}, allow_label_deletes=True)
        self.assertNotIn("p2", self.origins(st2))                                      # released only with the flag
        self.assertIn("p1", self.origins(st2))

    def test_monthly_token_cap_refuses_uploads_and_counts_by_perth_month(self):
        root = self.catalogue([(f"c{i}", B1, 0) for i in range(3)])
        fixed = dt.datetime(2026, 12, 31, 17, 0, tzinfo=dt.timezone.utc)               # 01:00 on 1 Jan in Perth
        self.assertEqual(lcs.perth_month(fixed), "2027-01")
        st = {"items": {}, "tokens_by_month": {"2027-01": 4_999_990, "2026-12": 1}}
        sink = RecordingSink()
        with self.assertRaises(lcs.FailClosed):
            self.go(self.cfg(root, None), "private", sink, state=st, now=fixed)
        self.assertEqual((sink.uploads, st["items"]), ([], {}))
        st = {"items": {}, "tokens_by_month": {"2026-12": 4_999_990}}                  # last month's total does not count
        st, rep = self.go(self.cfg(root, None), "private", RecordingSink(), state=st, now=fixed)
        self.assertEqual(rep.uploaded, 3)
        self.assertGreater(st["tokens_by_month"]["2027-01"], 0)
        self.assertEqual(st["tokens_by_month"]["2026-12"], 4_999_990)
        st["tokens_by_month"]["2027-01"] = 5_000_000
        st["items"] = {}
        with self.assertRaises(lcs.FailClosed):
            self.go(self.cfg(root, None), "private", RecordingSink(), state=st, now=fixed)
        st2, rep = self.go(self.cfg(root, None), "private", RecordingSink(), state={"items": {}, "tokens_by_month": {"2027-01": 5_000_000}},
                           now=fixed, monthly_cap=10**9)
        self.assertEqual(rep.uploaded, 3)

    def test_guarded_hard_refusals_stop_above_20_percent_and_run_after_checks(self):
        rows = [(f"q{i}", B1, 0) for i in range(10)]
        root = self.catalogue(rows)
        st = self.in_cloud(root, None)
        before = set(st["items"])
        root = self.catalogue([(d, B1, None) for d, _, _ in rows])    # partial label loss: every phi_flags unreadable
        sink = RecordingSink()
        with self.assertRaises(lcs.FailClosed):
            self.go(self.cfg(root, None), "private", sink, state=st)
        self.assertEqual((sink.deletes, set(st["items"])), ([], before))
        out = lcs.summary(self.go(self.cfg(root, None), "private", sink, state=st, apply=False)[1], False)
        self.assertEqual(out["hard_label_deletes_guarded"], 10)
        st, rep = self.go(self.cfg(root, None), "private", sink, state=st, mass=True)   # --allow-mass-delete
        self.assertEqual(st["items"], {})
        # the same loss with a few items (<=20%) goes through; explicit B3 is never guarded
        rows = [(f"r{i}", B1, 0) for i in range(10)]
        st = self.in_cloud(self.catalogue(rows), None)
        root = self.catalogue([("r0", B3, 0), ("r1", B3, 0), ("r2", B3, 0), ("r3", B3, 0)] + rows[4:])
        st, rep = self.go(self.cfg(root, None), "private", RecordingSink(), state=st)
        self.assertEqual(self.origins(st), {f"r{i}" for i in range(4, 10)})

    def test_allowed_buckets_applies_in_the_hard_check_with_no_route(self):
        rows = [(f"b{i}", B1, 0) for i in range(9)] + [("b9", B2, 0)]
        root = self.catalogue(rows)
        st = self.in_cloud(root, None)                               # B2 legitimately in the private copy
        cfg = self.cfg(root, None)
        cfg["sources"][0]["allowed_buckets"] = ["BUCKET_1_*"]
        for route in (None, "private"):                              # same outcome with and without a route
            sink = RecordingSink()
            st2 = {"items": dict(st["items"])}
            self.go(cfg, route, sink, state=st2)
            self.assertNotIn("b9", self.origins(st2), route)
            self.assertEqual(len(st2["items"]), 9)

    def test_dry_run_prints_label_delete_counts_first(self):
        root = self.catalogue([("a1", B2, 0), ("a2", B2, 0), ("a3", B1, 0)])
        st = self.in_cloud(root, None)
        st, rep = self.go(self.cfg(root, None), "public", RecordingSink(), state=st, apply=False)
        out = lcs.summary(rep, False)
        self.assertEqual((out["mode"], out["label_refused_deletes_would_remove"], out["owner_approved_exceptions_loaded"]), ("dry-run", 2, 0))
        self.assertEqual(len(st["items"]), 3)                          # a dry run changes nothing


class ScreeningEncodingTests(unittest.TestCase):
    def test_encoding(self):
        enc = lcs.encode_screening
        self.assertEqual(enc({"buckets": [B1], "phi_flags": [0]}), "c:B1:0")
        self.assertEqual(enc({"buckets": [B2], "phi_flags": [0, 0]}), "c:B2:0")
        self.assertEqual(enc({"buckets": [B1], "phi_flags": [3], "owner_approved": True}), "c:B1:3:owner")
        self.assertEqual(enc({"kind": "folder"}), "f:pf")
        self.assertEqual(enc({"buckets": [B1, B2], "phi_flags": [0]}), "")      # ambiguous: unlabelled
        self.assertEqual(enc(None), "")
        self.assertEqual(lcs.admission_metadata({"buckets": [B1], "phi_flags": [0]}), {"screening": "c:B1:0"})


class MaxTokensDefaultTests(unittest.TestCase):
    def test_default_is_the_free_monthly_allowance(self):
        self.assertEqual(lcs.FREE_MONTHLY_TOKENS, 5_000_000)
        src = Path(lcs.__file__).read_text(encoding="utf-8")
        self.assertIn('args.max_tokens = env_token_cap("LIBRARY_SYNC_MAX_TOKENS")', src)
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LIBRARY_SYNC_TEST_UNSET2", None)
            self.assertEqual(lcs.env_token_cap("LIBRARY_SYNC_TEST_UNSET2"), 5_000_000)


class RouteConfigTests(unittest.TestCase):
    def test_explicit_route_key_decides(self):
        self.assertEqual(lcs.resolve_route({"route": "private"}, "josh-private-library")[0], "private")
        self.assertEqual(lcs.resolve_route({"instances": {"x": {"route": "public"}}, "route": "private"}, "x")[0], "public")
        self.assertEqual(lcs.resolve_route({"route": "public"}, "anything")[0], "public")

    def test_name_alone_is_only_a_warning_and_a_contradiction_refuses(self):
        r, w = lcs.resolve_route({}, "josh-private-library")
        self.assertIsNone(r)
        self.assertTrue(w)
        for cfg in ({"route": "weird"}, {"route": None}, {"instances": {"x": {"route": "nope"}}}):
            self.assertIsNone(lcs.resolve_route(cfg, "x")[0])
        r, w = lcs.resolve_route({"route": "public"}, "josh-private-library")
        self.assertIsNone(r)
        self.assertTrue(w)


class FolderSourceRuleTests(unittest.TestCase):
    def test_folder_items_refused_on_all_routes(self):
        self.assertEqual(lcs.admission_metadata({"kind": "folder"}), {"screening": "f:pf"})
        for route in ("public", "private"):
            for grant in (True, False):
                self.assertEqual(lcs.may_publish({"kind": "folder"}, route, grant), (False, "unlabelled_folder_refused"))


class GroupDItem1Tests(unittest.TestCase):
    """Privacy list #1 (22 Dec 2026): clear B1/B2 only; refuse B3/blank/ambiguous/misspelt/folder; propagate label changes."""
    setUp, tearDown, catalogue = SinkTests.setUp, SinkTests.tearDown, SinkTests.catalogue

    def test_misspelt_and_ambiguous_buckets_and_folder_refused(self):
        for route in ("public", "private"):
            for bad in (B3, "", " ", "BUKET_1_PUBLIC", "B1", "BUCKET_0_X", "BUCKET_10_X", [B1, B2], [B1, B3], [B2, ""]):
                buckets = bad if isinstance(bad, list) else [bad]
                self.assertFalse(lcs.may_publish({"buckets": buckets, "phi_flags": 0}, route, True)[0], (route, bad))
            self.assertEqual(lcs.may_publish({"kind": "folder"}, route, True), (False, "unlabelled_folder_refused"))
        self.assertEqual(lcs.may_publish({"buckets": [B1], "phi_flags": 0}, "private", True), (True, "ok"))
        self.assertEqual(lcs.may_publish({"buckets": [B2], "phi_flags": 0}, "private", True), (True, "ok"))
        self.assertEqual(lcs.may_publish({"buckets": [B1], "phi_flags": 0}, "public", True), (True, "ok"))
        self.assertFalse(lcs.may_publish({"buckets": [B2], "phi_flags": 0}, "public", True)[0])

    def _cfg(self, root, hold_file=None):
        src = {"source": "clinical_library", "kind": "rag_store", "root": str(root), "patient_match": "off",
               "allowed_buckets": ["BUCKET_1_*", "BUCKET_2_*"], "require_source_under": [str(self.drive)],
               "owner_approvals_optional": True}
        if hold_file is not None:
            src["hold_doc_ids_file"] = str(hold_file)
        return {"sources": [src], "cloud_grants": GRANT}

    def _run(self, cfg, state, sink):
        state["synced_at"] = "2026-12-22T00:00:00+00:00"
        rep = lcs.Report()
        keep, readable = lcs.collect(cfg, state, rep, state["synced_at"], route="private")
        uploads, deletes = lcs.plan(keep, readable, state, rep)
        lcs.apply(uploads, deletes, state, rep, sink, 10**9, True, self.state_path, route="private", grant=True)
        return state, rep

    def test_b2_to_b3_same_text_removes_unheld_and_flags_held_without_deleting(self):
        root = self.catalogue([("h1", B2, 0), ("u1", B2, 0), ("k1", B1, 0)])
        st = {"items": {}}
        self._run(self._cfg(root), st, RecordingSink())
        self.assertEqual(len(st["items"]), 3)
        hold = self.base / "hold.txt"
        hold.write_text("h1\n", encoding="utf-8")
        # Both h1 (held) and u1 (unheld) move B2 -> B3 with IDENTICAL text.
        root = self.catalogue([("h1", B3, 0), ("u1", B3, 0), ("k1", B1, 0)])
        sink = RecordingSink()
        st, rep = self._run(self._cfg(root, hold_file=hold), st, sink)
        origins = {v["origin"] for v in st["items"].values()}
        self.assertIn("h1", origins)
        self.assertNotIn("u1", origins)
        self.assertIn("k1", origins)
        self.assertIn("h1", rep.held_label_flagged)
        self.assertEqual(lcs.summary(rep, False)["held_label_changed_flagged"], 1)
        self.assertEqual(rep.skipped.get("held_by_josh_label_flagged"), 1)

    def test_b1_to_b2_same_text_propagates_new_screening_label(self):
        root = self.catalogue([("m1", B1, 0)])
        st = {"items": {}}
        self._run(self._cfg(root), st, RecordingSink())
        self.assertEqual(next(iter(st["items"].values()))["meta"], {"screening": "c:B1:0"})
        # Text unchanged, bucket moves B1 -> B2.
        root = self.catalogue([("m1", B2, 0)])
        sink = RecordingSink()
        st, rep = self._run(self._cfg(root), st, sink)
        self.assertEqual(len(sink.uploads), 1)
        self.assertEqual(sink.uploads[0][1]["screening"], "c:B2:0")
        self.assertEqual(next(iter(st["items"].values()))["meta"], {"screening": "c:B2:0"})


if __name__ == "__main__":
    unittest.main()
