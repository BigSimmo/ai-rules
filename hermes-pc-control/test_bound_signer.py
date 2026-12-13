"""Tests for v2 bound approval proofs. Throwaway keys only; no SSH, no real key, no network.

Run: python -B test_bound_signer.py            (all tests)
     python -B test_bound_signer.py --write-vectors   (regenerate test_vectors.json; review the diff)
"""

import argparse
import concurrent.futures
import contextlib
import copy
import datetime as dt
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import threading
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bound_signer as bs  # noqa: E402

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

VECTORS = HERE / "test_vectors.json"


def load_client():
    spec = importlib.util.spec_from_file_location("approve_cloud_client", HERE / "_approve-cloud.py")
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def pems(priv):
    return (priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                               serialization.NoEncryption()),
            priv.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo))


def keypair():
    return pems(Ed25519PrivateKey.generate())


NOW = dt.datetime(2026, 12, 12, 10, 30, tzinfo=bs.PERTH_TZ).timestamp()
INTENT = [
    {"path": "scripts/preflight_rollback.py", "before": "a" * 64, "after": "b" * 64},
    {"path": "config.yaml", "before": "c" * 64, "after": "d" * 64},
    {"path": "scripts/new_helper.py", "before": None, "after": "e" * 64},
]
PENDING = {"plan_id": "PLAN-HERMES-NO-TELEGRAM-R1", "run_id": "run_123", "request_id": "req_1",
           "generation": 4, "intent": copy.deepcopy(INTENT), "expires_at": NOW + 3 * 3600,
           "created_at": NOW - 600}
TXN = {"plan_id": "PLAN-HERMES-NO-TELEGRAM-R1", "transaction_id": "txn_1", "applied_sha256": "f" * 64,
       "challenge": "chal_7f3a", "challenge_issued_at": NOW - 60}
SAY = dict(words="Yes, install the no-Telegram bundle", said_in="Claude app (AI System project)",
           said_at="2026-12-12T10:25:00+08:00", source_message="cmsg_013jGhBw2NdNqoc71PKFCxPPexample",
           relayed_by="claude-code", now=NOW)


def approve_payload(**over):
    kw = dict(plan_id=PENDING["plan_id"], run_id="run_123", request_id="req_1", generation=4,
              intent=copy.deepcopy(INTENT), **SAY)
    kw.update(over)
    return bs.build_approve(**kw)


CONFIRM_SAY = {**SAY, "said_at": "2026-12-12T10:29:30+08:00"}  # after the 10:29 challenge


def confirm_payload(**over):
    kw = dict(plan_id=TXN["plan_id"], transaction_id="txn_1", applied_sha256="f" * 64,
              challenge="chal_7f3a", **CONFIRM_SAY)
    kw.update(over)
    return bs.build_confirm(**kw)


class ApproveTests(unittest.TestCase):
    def setUp(self):
        self.priv, self.pub = keypair()

    def verify(self, proof, now=NOW + 60, pending=None, audience=bs.DEFAULT_AUDIENCE):
        return bs.verify_approve(proof, self.pub, pending or copy.deepcopy(PENDING), audience=audience, now=now)

    def test_full_proof_verifies(self):
        proof = bs.sign(approve_payload(), self.priv)
        self.assertEqual(self.verify(proof), (True, "ok"))
        p = proof["payload"]
        self.assertEqual([e["path"] for e in p["intent"]], [e["path"] for e in INTENT], "intent order kept")
        self.assertEqual([f["path"] for f in p["files"]],
                         ["config.yaml", "scripts/new_helper.py", "scripts/preflight_rollback.py"])
        self.assertEqual(p["intent_sha256"], bs.sha256_of(INTENT))

    def test_every_signed_field_is_covered(self):
        proof = bs.sign(approve_payload(), self.priv)
        changes = {
            "v": 1, "action": "confirm-change", "audience": "other:/x", "plan_id": "PLAN-X",
            "operator_words": "Yes, everything", "said_in": "Telegram", "said_at": "2026-12-12T10:26:00+08:00",
            "source_message": "cmsg_other", "relayed_by": "hermes-cloud", "issued_at": NOW - 10,
            "expires_at": NOW + 100, "nonce": "0" * 32, "run_id": "run_9", "request_id": "req_9",
            "generation": 5, "intent": list(reversed(INTENT)), "intent_sha256": "0" * 64,
            "files": [], "bundle_sha256": "0" * 64,
        }
        self.assertEqual(set(changes), set(bs.APPROVE_FIELDS))
        for key, value in changes.items():
            with self.subTest(field=key):
                bad = copy.deepcopy(proof)
                bad["payload"][key] = value
                ok, reason = self.verify(bad)
                self.assertFalse(ok)
                self.assertIn(reason, ("bad signature", "payload fields missing or unexpected (or wrong action)"))

    def test_extra_or_missing_field_refused(self):
        proof = bs.sign(approve_payload(), self.priv)
        extra = copy.deepcopy(proof)
        extra["payload"]["confirm"] = True
        self.assertFalse(self.verify(extra)[0])
        missing = copy.deepcopy(proof)
        del missing["payload"]["source_message"]
        self.assertFalse(self.verify(missing)[0])

    def test_must_match_authoritative_pending_request(self):
        proof = bs.sign(approve_payload(), self.priv)
        for key, value in (("run_id", "run_9"), ("request_id", "req_9"), ("plan_id", "PLAN-X"),
                           ("generation", 5), ("intent", list(reversed(INTENT))),
                           ("intent", INTENT[:2])):
            with self.subTest(pending=key):
                pending = copy.deepcopy(PENDING)
                pending[key] = value
                self.assertFalse(self.verify(proof, pending=pending)[0])
        pending = copy.deepcopy(PENDING)
        pending["generation"] = 5
        self.assertEqual(self.verify(proof, pending=pending), (False, "generation does not match (stale approval)"))

    def test_generation_comes_from_cloud_record_not_proof(self):
        # A proof claiming generation 5 cannot pass when the cloud's own record says 4.
        proof = bs.sign(approve_payload(generation=5), self.priv)
        self.assertEqual(self.verify(proof), (False, "generation does not match (stale approval)"))

    def test_audience_bound(self):
        proof = bs.sign(approve_payload(audience="hermes-staging:/opt/data"), self.priv)
        self.assertEqual(self.verify(proof), (False, "proof is for a different audience"))

    def test_other_key_and_domain_separation(self):
        other_priv, _ = keypair()
        self.assertEqual(self.verify(bs.sign(approve_payload(), other_priv)), (False, "bad signature"))
        # A signature over the bare canonical JSON (no domain prefix) must not verify.
        payload = approve_payload()
        raw = Ed25519PrivateKey.generate()
        priv_pem, pub_pem = pems(raw)
        import base64
        bare = {"payload": payload, "sig": base64.b64encode(raw.sign(bs.canonical_bytes(payload))).decode()}
        self.assertEqual(bs.verify_approve(bare, pub_pem, copy.deepcopy(PENDING), now=NOW + 60), (False, "bad signature"))

    def test_expired_and_window(self):
        proof = bs.sign(approve_payload(ttl_sec=600), self.priv)
        self.assertEqual(self.verify(proof, now=NOW + 601), (False, "expired"))
        self.assertTrue(self.verify(proof, now=NOW + 599)[0])
        with self.assertRaises(bs.ProofError):
            approve_payload(ttl_sec=bs.MAX_TTL_SEC + 1)

    def test_pending_request_expired(self):
        pending = copy.deepcopy(PENDING)
        pending["expires_at"] = NOW + 30
        self.assertEqual(self.verify(bs.sign(approve_payload(), self.priv), pending=pending),
                         (False, "pending request has expired"))

    def test_decision_before_prompt_refused(self):
        pending = copy.deepcopy(PENDING)
        pending["created_at"] = NOW + 60  # prompt issued 10:31, beyond skew after Josh's 10:25 words
        self.assertEqual(self.verify(bs.sign(approve_payload(), self.priv), pending=pending),
                         (False, "decision predates the approval prompt"))

    def test_paths_must_be_relative_posix_under_opt_data(self):
        for path in ("/opt/data/config.yaml", "C:\\x\\y", "scripts\\a.py", "../etc/passwd", "a/../b", "./a",
                     "a//b", "a/", "", "a/./b", "a b/c"):
            with self.subTest(path=path):
                with self.assertRaises(bs.ProofError):
                    approve_payload(intent=[{"path": path, "before": None, "after": "a" * 64}])

    def test_bad_intent_refused(self):
        for intent in ([], [{"path": "a", "before": None}],
                       [{"path": "a", "before": None, "after": "A" * 64}],
                       [{"path": "a", "before": "short", "after": "a" * 64}],
                       [{"path": "a", "before": None, "after": "a" * 64, "source": "x"}],
                       [{"path": "a", "before": None, "after": "a" * 64}] * 2):
            with self.subTest(intent=intent):
                with self.assertRaises(bs.ProofError):
                    approve_payload(intent=intent)

    def test_partial_or_empty_fields_refused(self):
        for field, value in (("words", ""), ("words", "  "), ("said_in", ""), ("said_at", ""),
                             ("said_at", "2026-12-12T10:25:00"), ("said_at", "2026-12-12T02:25:00+00:00"),
                             ("said_at", "2026-12-12T07:00:00+08:00"), ("said_at", "2026-12-12T11:00:00+08:00"),
                             ("source_message", ""), ("run_id", ""), ("request_id", ""), ("plan_id", ""),
                             ("generation", ""), ("generation", -1), ("generation", True), ("relayed_by", ""),
                             ("audience", ""), ("audience", "hermes-cloud")):
            with self.subTest(field=field, value=value):
                with self.assertRaises(bs.ProofError):
                    approve_payload(**{field: value})

    def test_sensitive_words_refused(self):
        client = load_client()
        for words in ("Yes, UMRN 1234567 is fine", "approve with sk-ant-" + "x" * 24, "Yes for Patient Jane Citizen MRN 1234567"):  # Josh, 13 Dec 2026 (batch A): a bare Medicare mention is no longer refused
            with self.subTest(words=words):
                with self.assertRaises(bs.ProofError):
                    approve_payload(words=words, sensitive_check=client.check_sensitive)

    def test_duplicate_json_keys_refused(self):
        with self.assertRaises(bs.ProofError):
            bs.loads_strict('{"path": "a", "path": "b"}')


class LockTests(unittest.TestCase):
    def setUp(self):
        self.priv, self.pub = keypair()
        self.disk = {e["path"]: e["before"] for e in INTENT}
        self.lock = bs.new_lock()
        self.writes = 0

    def gate(self, proof, store, pending=None, now=NOW + 60):
        def apply(intent):
            # Proves the write happens while the gate still holds the lock.
            self.assertTrue(self.lock.locked())
            self.writes += 1
        return bs.authorize_under_lock(
            proof, self.pub, lock=self.lock, load_pending=lambda: copy.deepcopy(pending or PENDING),
            current_hashes=lambda paths: {p: self.disk.get(p) for p in paths}, nonces=store, apply=apply, now=now)

    def test_apply_gate_ok_then_replay_refused(self):
        store = bs.NonceStore()
        proof = bs.sign(approve_payload(), self.priv)
        self.assertEqual(self.gate(proof, store), (True, "ok"))
        self.assertEqual(self.gate(proof, store), (False, "nonce already used (replay)"))
        self.assertEqual(self.writes, 1, "write runs once, inside the lock")

    def test_drift_refused_and_nonce_kept(self):
        store = bs.NonceStore()
        proof = bs.sign(approve_payload(), self.priv)
        self.disk["config.yaml"] = "9" * 64
        self.assertEqual(self.gate(proof, store), (False, "config.yaml changed since approval (drift)"))
        self.disk["config.yaml"] = "c" * 64
        self.assertEqual(self.gate(proof, store), (True, "ok"))

    def test_new_file_must_be_absent(self):
        self.disk["scripts/new_helper.py"] = "1" * 64
        self.assertFalse(self.gate(bs.sign(approve_payload(), self.priv), bs.NonceStore())[0])

    def test_generation_rechecked_inside_lock(self):
        proof = bs.sign(approve_payload(), self.priv)
        moved = copy.deepcopy(PENDING)
        moved["generation"] = 5
        self.assertEqual(self.gate(proof, bs.NonceStore(), pending=moved),
                         (False, "generation does not match (stale approval)"))

    def test_concurrent_submissions_authorise_once(self):
        store = bs.NonceStore()
        proof = bs.sign(approve_payload(), self.priv)
        barrier = threading.Barrier(8)

        def submit(_):
            barrier.wait()
            return self.gate(copy.deepcopy(proof), store)[0]

        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            results = list(pool.map(submit, range(8)))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(self.writes, 1)

    def test_nonce_store_persists_across_restart(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "nonces.json"
            proof = bs.sign(approve_payload(), self.priv)
            self.assertTrue(self.gate(proof, bs.NonceStore(path))[0])
            self.assertEqual(self.gate(proof, bs.NonceStore(path)), (False, "nonce already used (replay)"))


class ConfirmTests(unittest.TestCase):
    def setUp(self):
        self.priv, self.pub = keypair()
        self.lock = bs.new_lock()

    def gate(self, proof, store, txn=None, now=NOW + 60):
        def keep(t):
            self.assertTrue(self.lock.locked())
        return bs.confirm_under_lock(proof, self.pub, lock=self.lock, load_txn=lambda: copy.deepcopy(txn or TXN),
                                     nonces=store, keep=keep, now=now)

    def test_confirm_ok_once(self):
        store = bs.NonceStore()
        self.assertEqual(self.gate(bs.sign(confirm_payload(), self.priv), store), (True, "ok"))
        again = bs.sign(confirm_payload(), self.priv)  # fresh nonce, same challenge
        self.assertEqual(self.gate(again, store), (False, "challenge already answered"))

    def test_confirm_bound_to_transaction(self):
        proof = bs.sign(confirm_payload(), self.priv)
        for key, value in (("transaction_id", "txn_2"), ("applied_sha256", "0" * 64), ("challenge", "chal_new"),
                           ("plan_id", "PLAN-X")):
            with self.subTest(txn=key):
                txn = copy.deepcopy(TXN)
                txn[key] = value
                self.assertFalse(self.gate(proof, bs.NonceStore(), txn=txn)[0])

    def test_approve_proof_cannot_confirm_and_vice_versa(self):
        approve = bs.sign(approve_payload(), self.priv)
        self.assertFalse(self.gate(approve, bs.NonceStore())[0])
        confirm = bs.sign(confirm_payload(), self.priv)
        self.assertFalse(bs.verify_approve(confirm, self.pub, copy.deepcopy(PENDING), now=NOW + 60)[0])

    def test_decision_before_challenge_refused_even_if_signed_after(self):
        # Hermes's finding: words said at 10:25, challenge issued 10:29, signed 10:30. Must be refused.
        early = bs.sign(confirm_payload(said_at="2026-12-12T10:25:00+08:00"), self.priv)
        self.assertEqual(self.gate(early, bs.NonceStore()), (False, "confirmation predates the challenge"))

    def test_confirm_before_challenge_refused(self):
        txn = copy.deepcopy(TXN)
        txn["challenge_issued_at"] = NOW + 3600
        self.assertEqual(self.gate(bs.sign(confirm_payload(), self.priv), bs.NonceStore(), txn=txn, now=NOW + 3700),
                         (False, "confirmation predates the challenge"))


class VectorTests(unittest.TestCase):
    """Fixed key, nonce and time: the cloud verifier must reproduce these bytes and digests exactly."""

    @staticmethod
    def build():
        priv = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
        priv_pem, pub_pem = pems(priv)
        approve = bs.sign(approve_payload(nonce="0123456789abcdef0123456789abcdef"), priv_pem)
        confirm = bs.sign(confirm_payload(nonce="fedcba9876543210fedcba9876543210"), priv_pem)
        return {
            "note": "Test-only key (seed bytes 0..31). Never trust this public key outside tests.",
            "signing_domain": bs.SIGNING_DOMAIN.decode("ascii").rstrip("\x00") + "\\x00",
            "public_key_pem": pub_pem.decode("ascii"),
            "verify_at": NOW + 60,
            "pending": PENDING,
            "transaction": TXN,
            "approve": approve,
            "approve_signing_bytes_sha256": __import__("hashlib").sha256(bs.signing_bytes(approve["payload"])).hexdigest(),
            "confirm": confirm,
        }

    def test_vectors_match(self):
        expected = json.loads(VECTORS.read_text("utf-8"))
        self.assertEqual(self.build(), expected)
        pub = expected["public_key_pem"].encode()
        self.assertEqual(bs.verify_approve(expected["approve"], pub, expected["pending"], now=expected["verify_at"]),
                         (True, "ok"))
        self.assertEqual(bs.verify_confirm(expected["confirm"], pub, expected["transaction"], now=expected["verify_at"]),
                         (True, "ok"))


class ClientModeTests(unittest.TestCase):
    def setUp(self):
        self.client = load_client()
        self.client.append_audit = lambda entry: None  # type: ignore[attr-defined]
        self.td = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.td.name)
        priv_pem, self.pub = keypair()
        self.key = self.dir / "test.ed25519"
        self.key.write_bytes(priv_pem)
        self.intent = self.dir / "intent.json"
        self.intent.write_text(json.dumps({"intent": INTENT}), "utf-8")
        self.now = dt.datetime.now(bs.PERTH_TZ).replace(microsecond=0)

    def tearDown(self):
        self.td.cleanup()

    def args(self, **over):
        a = dict(approve_change=PENDING["plan_id"], confirm_change="", run_id="run_123", request_id="req_1",
                 generation=4, intent=str(self.intent), transaction_id="", applied_sha="", challenge="",
                 words="Yes, install it", said_in="Claude app", source_message="cmsg_example123",
                 said_at=(self.now - dt.timedelta(minutes=2)).isoformat(), sender="claude-code",
                 audience=bs.DEFAULT_AUDIENCE, ttl_min=120)
        a.update(over)
        return argparse.Namespace(**a)

    def run_mode(self, args, env=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = self.client.approve_change(args, priv_path=self.key, env=env or {})
        return rc, json.loads(out.getvalue().strip().splitlines()[-1])

    def test_mints_verifiable_approve(self):
        rc, out = self.run_mode(self.args())
        self.assertEqual(rc, 0, out)
        pending = {**copy.deepcopy(PENDING), "expires_at": self.now.timestamp() + 3600,
                   "created_at": self.now.timestamp() - 600}
        self.assertEqual(bs.verify_approve(out["operator_proof"], self.pub, pending), (True, "ok"))

    def test_mints_verifiable_confirm(self):
        rc, out = self.run_mode(self.args(approve_change="", confirm_change=TXN["plan_id"], transaction_id="txn_1",
                                          applied_sha="f" * 64, challenge="chal_7f3a"))
        self.assertEqual(rc, 0, out)
        txn = {**copy.deepcopy(TXN), "challenge_issued_at": self.now.timestamp() - 180}  # challenge, then Josh at -120
        self.assertEqual(bs.verify_confirm(out["operator_proof"], self.pub, txn), (True, "ok"))

    def test_refuses_incoming_ssh_session(self):
        rc, out = self.run_mode(self.args(), env={"SSH_CONNECTION": "100.1.2.3 1 100.4.5.6 22"})
        self.assertEqual((rc, out["error"]), (2, "refused_incoming_ssh_session"))

    def test_refuses_partial_fields(self):
        for over in ({"words": ""}, {"run_id": ""}, {"generation": None}, {"said_in": ""}, {"intent": ""},
                     {"source_message": ""}):
            with self.subTest(over=over):
                rc, out = self.run_mode(self.args(**over))
                self.assertEqual(rc, 2, out)
                self.assertFalse(out["ok"])


if __name__ == "__main__":
    if "--write-vectors" in sys.argv:
        VECTORS.write_text(json.dumps(VectorTests.build(), indent=2, sort_keys=True) + "\n", "utf-8")
        print(f"wrote {VECTORS}")
        sys.exit(0)
    unittest.main(verbosity=1)
