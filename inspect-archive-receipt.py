#!/usr/bin/env python3
"""Inspect one curated batch against its exact commissioned local ledger; never save/retry."""

import argparse
from contextlib import closing, redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata


sys.dont_write_bytecode = True
ACCEPTED = {"verified_source", "acknowledged_queued", "accepted_unverified"}
UNRESOLVED = {"delivery_unknown", "reserved"}
STATES = ACCEPTED | UNRESOLVED | {"ingestion_failed"}


class Blocked(Exception):
    """Carries only a fixed reason code, never a source exception or content."""


def text(value):
    return isinstance(value, str) and bool(value.strip())


def metadata_token(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value)


def read_json(path):
    with path.open("rb") as stream:
        raw = stream.read(1048577)
    if len(raw) > 1048576:
        raise Blocked("invalid_input")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise Blocked("invalid_input")
    return value


def validate_fingerprint(receipt):
    fingerprint = receipt.get("fingerprint")
    payload = receipt.get("selected_payload")
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise Blocked("invalid_fingerprint")
    if not isinstance(payload, dict):
        raise Blocked("invalid_receipt")

    def normalized(value):
        if isinstance(value, str):
            return unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
        if isinstance(value, list):
            return [normalized(item) for item in value]
        if isinstance(value, dict):
            return {normalized(key): normalized(item) for key, item in value.items()}
        return value

    canonical = json.dumps(normalized(payload), sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"), allow_nan=False).encode("utf-8")
    if hashlib.sha256(canonical).hexdigest() != fingerprint:
        raise Blocked("fingerprint_mismatch")


def candidate(receipt, adapter):
    namespace = receipt.get("namespace")
    payload = receipt.get("selected_payload")
    if not text(namespace) or not text(receipt.get("content")) or not isinstance(payload, dict):
        raise Blocked("invalid_receipt")
    if payload.get("namespace") != namespace or not isinstance(payload.get("facts", []), list):
        raise Blocked("conflicting_scope")
    binding = payload.get("note")
    if (not isinstance(binding, dict) or set(binding) != {"topic_key", "content"}
            or not text(binding.get("topic_key")) or not text(binding.get("content"))):
        # An older fingerprint over task/fact selection alone does not bind
        # the final native body; never retrofit acceptance onto that identity.
        raise Blocked("unbound_receipt")
    topics = set()
    for fact in payload.get("facts", []):
        if not isinstance(fact, dict):
            raise Blocked("invalid_receipt")
        if "topic_key" in fact:
            if not text(fact["topic_key"]):
                raise Blocked("invalid_topic")
            topics.add(fact["topic_key"])
    explicit = receipt.get("topic_key")
    if explicit is not None and not text(explicit):
        raise Blocked("invalid_topic")
    if explicit is None and not topics:
        raise Blocked("ambiguous_topic")

    # Import only the explicitly selected trusted guard, not its service,
    # credential loader, backend or adapter entry point. No sys.path expansion.
    spec = importlib.util.spec_from_file_location("archive_receipt_guard", adapter / "runtime/guard.py")
    if spec is None or spec.loader is None:
        raise Blocked("guard_unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    def validated(raw_topic, content):
        normalized = module.candidate({"namespace": namespace, "topic_key": raw_topic,
                                       "content": content, "checked_nonclinical": True})
        if not isinstance(normalized, tuple) or len(normalized) != 4:
            raise Blocked("invalid_guard_result")
        scoped, topic, body, body_hash = normalized
        if (scoped != namespace or not metadata_token(scoped)
                or not isinstance(topic, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", topic)
                or not isinstance(body, str) or not isinstance(body_hash, str)
                or hashlib.sha256(body.encode("utf-8")).hexdigest() != body_hash):
            raise Blocked("invalid_guard_result")
        return scoped, topic, body_hash

    derived = {validated(raw_topic, receipt["content"]) for raw_topic in topics}
    if explicit is None:
        if len(derived) != 1:
            raise Blocked("ambiguous_topic")
        chosen = next(iter(derived))
    else:
        chosen = validated(explicit, receipt["content"])
        if len(derived) == 1 and next(iter(derived)) != chosen:
            raise Blocked("conflicting_topic")
    if validated(binding["topic_key"], binding["content"]) != chosen:
        raise Blocked("note_binding_mismatch")
    return chosen


def ledger_snapshot(database):
    for suffix in ("-wal", "-journal", "-shm"):
        sidecar = Path(str(database) + suffix)
        if sidecar.exists() or sidecar.is_symlink():
            raise Blocked("ledger_sidecars_present")
    stat = database.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def query(adapter, namespace, topic, body_hash):
    policy = read_json(adapter / "approved-policy.json")
    ledger_id = policy.get("ledger_id")
    if not text(ledger_id):
        raise Blocked("invalid_ledger_identity")
    database = (adapter / "budget.sqlite").resolve(strict=True)
    before = ledger_snapshot(database)
    # A normal mode=ro WAL reader can create SHM. Refuse all sidecars first,
    # then use immutable solely for this sidecar-free, checked snapshot.
    uri = database.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("BEGIN")
        identity = connection.execute(
            "SELECT ledger_id FROM budget_identity WHERE singleton=1"
        ).fetchall()
        if identity != [(ledger_id,)]:
            raise Blocked("ledger_identity_mismatch")
        rows = connection.execute(
            "SELECT id,state,source_id,result_state,utc_day FROM reservations "
            "WHERE namespace=? AND topic=? AND body_hash=? ORDER BY utc_day,id",
            (namespace, topic, body_hash),
        ).fetchall()
    if ledger_snapshot(database) != before:
        raise Blocked("ledger_changed_during_inspection")
    return [dict(zip(("id", "state", "source_id", "result_state", "utc_day"), row)) for row in rows]


def classify(receipt, namespace, topic, rows):
    result = {"namespace": namespace, "topic_key": topic,
              "automatic_retry": False, "reservations": rows,
              "snapshot_caveat": "Sidecar-free read snapshot; concurrent changes are not atomically excluded."}
    expected = receipt.get("source_id")
    if expected is not None and not metadata_token(expected):
        raise Blocked("invalid_receipt_source")
    sources = set()
    for row in rows:
        if (row["state"] not in STATES or row["result_state"] not in {None, "done", "queued", "failed"}
                or not metadata_token(row["id"]) or not isinstance(row["utc_day"], str)
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["utc_day"])):
            raise Blocked("unsupported_ledger_metadata")
        source = row["source_id"]
        if source is not None:
            if not metadata_token(source):
                raise Blocked("unsupported_ledger_metadata")
            sources.add(source)
    if len(sources) > 1 or (expected is not None and sources != {expected}):
        result.update(status="conflict", reason="source_identity_conflict")
    elif not rows:
        result["status"] = "not_admitted"
    else:
        groups = {"accepted" if row["state"] in ACCEPTED else
                  "failed" if row["state"] == "ingestion_failed" else "unknown" for row in rows}
        contradictory = (len(groups) > 1
                         or any(row["state"] in ACCEPTED and row["result_state"] == "failed" for row in rows)
                         or any(row["state"] == "ingestion_failed" and row["result_state"] in {"done", "queued"}
                                for row in rows))
        if contradictory:
            result.update(status="conflict", reason="contradictory_delivery_records")
        elif not sources or groups == {"unknown"} or any(row["source_id"] is None for row in rows):
            result["status"] = "unresolved"
        else:
            result["status"] = "accepted_ingestion_failed" if groups == {"failed"} else "recorded_acceptance"
            result["source_id"] = next(iter(sources))
    return result


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise Blocked("invalid_arguments")


def main(argv=None):
    parser = Arguments(prog="inspect-archive-receipt", description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--adapter-root", type=Path, required=True)
    try:
        try:
            arguments = parser.parse_args(argv)
        except SystemExit as help_exit:
            return help_exit.code
        # A trusted guard's validation errors can contain the private body.
        # Suppress all imported-module output; never emit exception text.
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            receipt = read_json(arguments.receipt)
            validate_fingerprint(receipt)
            namespace, topic, body_hash = candidate(receipt, arguments.adapter_root)
            rows = query(arguments.adapter_root, namespace, topic, body_hash)
            result = classify(receipt, namespace, topic, rows)
    except Blocked as error:
        result = {"status": "blocked", "reason": error.args[0], "automatic_retry": False}
    except (Exception, SystemExit):
        result = {"status": "blocked", "reason": "inspection_unavailable", "automatic_retry": False}
    print(json.dumps(result, sort_keys=True))
    return 1 if result["status"] in {"blocked", "conflict"} else 0


if __name__ == "__main__":
    sys.exit(main())
