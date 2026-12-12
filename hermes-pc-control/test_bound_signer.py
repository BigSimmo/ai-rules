"""Tests for the bound approval proof. Throwaway keys only; no SSH, no real key, no network."""

import argparse
import contextlib
import copy
import datetime as dt
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bound_signer as bs  # noqa: E402

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402


def load_client():
    spec = importlib.util.spec_from_file_location("approve_cloud_client", HERE / "_approve-cloud.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def keypair():
    priv = Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption())
    pub_pem = priv.public_key().public_bytes(serialization.Encoding.PEM,
                                             serialization.PublicFormat.SubjectPublicKeyInfo)
    return priv_pem, pub_pem


NOW = dt.datetime(2026, 12, 12, 10, 30, tzinfo=bs.PERTH_TZ).timestamp()
FILES = [
    {"path": "scripts/preflight_rollback.py", "sha256": "a" * 64},
    {"path": "config.yaml", "sha256": "b" * 64},
]
EXPECTED = {"plan_id": "PLAN-HERMES-NO-TELEGRAM-20261212-1003", "run_id": "run_123",
            "request_id": "req_1", "generation": 4, "files": copy.deepcopy(FILES)}


def make_payload(**over):
    kw = dict(plan_id=EXPECTED["plan_id"], run_id="run_123", request_id="req_1", generation=4,
              files=copy.deepcopy(FILES), words="Yes, install the no-Telegram bundle",
              said_in="Claude app (AI System project)", said_at="2026-12-12T10:25:00+08:00",
              relayed_by="claude-code", now=NOW)
    kw.update(over)
    return bs.build_payload(**kw)


class BoundProofTests(unittest.TestCase):
    def setUp(self):
        self.priv, self.pub = keypair()

    def verify(self, proof, now=NOW + 60, expected=None, store=None):
        return bs.verify_bound(proof, self.pub, expected or copy.deepcopy(EXPECTED), store or bs.NonceStore(), now=now)

    def test_full_proof_verifies(self):
        proof = bs.sign_bound(make_payload(), self.priv)
        self.assertEqual(self.verify(proof), (True, "ok"))
        p = proof["payload"]
        self.assertEqual([f["path"] for f in p["files"]], ["config.yaml", "scripts/preflight_rollback.py"])
        self.assertEqual(p["bundle_sha256"], bs.bundle_sha256(FILES))
        self.assertLessEqual(p["expires_at"] - p["issued_at"], bs.MAX_TTL_SEC)

    def test_any_signed_field_changed_fails(self):
        proof = bs.sign_bound(make_payload(), self.priv)
        changes = {
            "operator_words": "Yes, install everything", "said_in": "Telegram", "said_at": "2026-12-12T10:26:00+08:00",
            "relayed_by": "hermes-cloud", "plan_id": "PLAN-OTHER", "run_id": "run_999", "request_id": "req_2",
            "generation": 5, "nonce": "0" * 32, "expires_at": NOW + 7000, "issued_at": NOW - 10,
            "bundle_sha256": "c" * 64, "files": [{"path": "config.yaml", "sha256": "c" * 64}], "v": 1,
            "action": "apply-guard",
        }
        self.assertEqual(set(changes), set(bs.REQUIRED_FIELDS))
        for key, value in changes.items():
            with self.subTest(field=key):
                bad = copy.deepcopy(proof)
                bad["payload"][key] = value
                ok, reason = self.verify(bad)
                self.assertFalse(ok)
                self.assertEqual(reason, "bad signature")

    def test_mismatched_change_context_fails(self):
        for key, value in (("run_id", "run_999"), ("request_id", "req_2"), ("plan_id", "PLAN-X"),
                           ("generation", 5), ("files", [{"path": "config.yaml", "sha256": "b" * 64}])):
            with self.subTest(expected=key):
                exp = copy.deepcopy(EXPECTED)
                exp[key] = value
                ok, reason = self.verify(bs.sign_bound(make_payload(), self.priv), expected=exp)
                self.assertFalse(ok, reason)
        ok, reason = self.verify(bs.sign_bound(make_payload(), self.priv),
                                 expected={**copy.deepcopy(EXPECTED), "generation": 5})
        self.assertEqual(reason, "generation does not match (stale approval)")

    def test_other_key_fails(self):
        other_priv, _ = keypair()
        ok, reason = self.verify(bs.sign_bound(make_payload(), other_priv))
        self.assertEqual((ok, reason), (False, "bad signature"))

    def test_replayed_nonce_fails(self):
        store = bs.NonceStore()
        proof = bs.sign_bound(make_payload(), self.priv)
        self.assertEqual(self.verify(proof, store=store), (True, "ok"))
        self.assertEqual(self.verify(proof, store=store), (False, "nonce already used (replay)"))

    def test_nonce_store_persists(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "nonces.json"
            proof = bs.sign_bound(make_payload(), self.priv)
            self.assertTrue(self.verify(proof, store=bs.NonceStore(path))[0])
            self.assertEqual(self.verify(proof, store=bs.NonceStore(path)), (False, "nonce already used (replay)"))

    def test_failed_check_does_not_burn_nonce(self):
        store = bs.NonceStore()
        proof = bs.sign_bound(make_payload(), self.priv)
        self.assertFalse(self.verify(proof, store=store, expected={**copy.deepcopy(EXPECTED), "generation": 9})[0])
        self.assertEqual(self.verify(proof, store=store), (True, "ok"))

    def test_expired_fails(self):
        proof = bs.sign_bound(make_payload(ttl_sec=600), self.priv)
        self.assertEqual(self.verify(proof, now=NOW + 601), (False, "expired"))
        self.assertTrue(self.verify(proof, now=NOW + 599)[0])

    def test_expiry_over_two_hours_refused(self):
        with self.assertRaises(bs.ProofError):
            make_payload(ttl_sec=bs.MAX_TTL_SEC + 1)

    def test_partial_or_empty_fields_refused(self):
        for field, value in (("words", ""), ("words", "   "), ("said_in", ""), ("said_at", ""),
                             ("said_at", "2026-12-12T10:25:00"), ("said_at", "2026-12-12T02:25:00+00:00"),
                             ("said_at", "2026-12-12T07:00:00+08:00"), ("said_at", "2026-12-12T11:00:00+08:00"),
                             ("run_id", ""), ("request_id", ""), ("plan_id", ""), ("generation", ""),
                             ("generation", -1), ("relayed_by", ""), ("files", []),
                             ("files", [{"path": "x", "sha256": "short"}]),
                             ("files", [{"path": "../etc/passwd", "sha256": "a" * 64}])):
            with self.subTest(field=field, value=value):
                with self.assertRaises(bs.ProofError):
                    make_payload(**{field: value})

    def test_sensitive_words_refused(self):
        client = load_client()
        for words in ("Yes, UMRN 1234567 is fine", "approve with sk-ant-" + "x" * 24, "Medicare 2 is ok"):
            with self.subTest(words=words):
                with self.assertRaises(bs.ProofError):
                    make_payload(words=words, sensitive_check=client.check_sensitive)


class ClientModeTests(unittest.TestCase):
    def setUp(self):
        self.client = load_client()
        self.client.append_audit = lambda entry: None
        self.td = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.td.name)
        priv_pem, self.pub = keypair()
        self.key = self.dir / "test.ed25519"
        self.key.write_bytes(priv_pem)
        self.manifest = self.dir / "files.json"
        self.manifest.write_text(json.dumps({"files": FILES}), "utf-8")

    def tearDown(self):
        self.td.cleanup()

    def args(self, **over):
        now = dt.datetime.now(bs.PERTH_TZ).replace(microsecond=0)
        a = dict(approve_change=EXPECTED["plan_id"], run_id="run_123", request_id="req_1", generation=4,
                 manifest=str(self.manifest), bundle_dir="", words="Yes, install it", said_in="Claude app",
                 said_at=(now - dt.timedelta(minutes=2)).isoformat(), sender="claude-code", ttl_min=120)
        a.update(over)
        return argparse.Namespace(**a)

    def run_mode(self, args, env=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = self.client.approve_change(args, priv_path=self.key, env=env or {})
        return rc, json.loads(out.getvalue().strip().splitlines()[-1])

    def test_mints_verifiable_proof(self):
        rc, out = self.run_mode(self.args())
        self.assertEqual(rc, 0, out)
        ok, reason = bs.verify_bound(out["operator_proof"], self.pub, copy.deepcopy(EXPECTED), bs.NonceStore())
        self.assertEqual((ok, reason), (True, "ok"))

    def test_bundle_dir_hashing(self):
        bundle = self.dir / "bundle"
        (bundle / "scripts").mkdir(parents=True)
        (bundle / "scripts" / "guard.py").write_text("print('x')\n", "utf-8")
        (bundle / "config.yaml").write_text("a: 1\n", "utf-8")
        rc, out = self.run_mode(self.args(manifest="", bundle_dir=str(bundle)))
        self.assertEqual(rc, 0, out)
        self.assertEqual([f["path"] for f in out["operator_proof"]["payload"]["files"]],
                         ["config.yaml", "scripts/guard.py"])

    def test_refuses_incoming_ssh_session(self):
        rc, out = self.run_mode(self.args(), env={"SSH_CONNECTION": "100.1.2.3 1 100.4.5.6 22"})
        self.assertEqual(rc, 2)
        self.assertEqual(out["error"], "refused_incoming_ssh_session")

    def test_refuses_partial_fields(self):
        for over in ({"words": ""}, {"run_id": ""}, {"generation": None}, {"said_in": ""},
                     {"manifest": ""}, {"bundle_dir": str(self.dir)}):
            with self.subTest(over=over):
                rc, out = self.run_mode(self.args(**over))
                self.assertEqual(rc, 2, out)
                self.assertFalse(out["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
