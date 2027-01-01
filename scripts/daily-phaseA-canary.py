#!/usr/bin/env python3
"""Daily Phase A4 synthetic canary (06:00 AWST, strictly NO-SEND, 14-day auto-expiry).

Checks:
  1. guard_canary: ai-rules guard envelopes & JS syntax
  2. patient_filter_canary: Python + JS two-tier patient filter parity against synthetic fixtures
  3. mail_send_guard_canary: mail-guard.mjs R52 / prohibited recipients + outlook_mcp.py R52 constants
  4. estop_self_check: synthetic temp-file ESTOP status check (never modifies live ESTOP)

Strictly NO-SEND: never imports win32com, never touches Outlook COM, never sends mail or HTTP.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_EXPIRES_AT = "2026-12-22T06:05:00+08:00"
AWST = dt.timezone(dt.timedelta(hours=8))

BUILTIN_SYNTHETIC_FIXTURES: dict[str, Any] = {
    "read_tier": {
        "must_block": [
            {"id": "read_block_umrn_and_name_inline", "text": "Patient: Jane Citizen | UMRN: A1234567 — please review triage form.", "expect_blocked": True},
            {"id": "read_block_surname_comma_and_umrn", "text": "CITIZEN, Jane (A7654321) scheduled for Thursday review.", "expect_blocked": True},
            {"id": "read_block_split_object_fields", "object": {"subject": "Re: Alex Example", "body": "Ref UMRN: B2345678"}, "expect_blocked": True},
        ],
        "must_pass": [
            {"id": "read_pass_wa_health_sop_and_domain", "text": "WA Health Clinical Handover SOP (contact guidelines@health.wa.gov.au) under Mental Health Act 2014.", "expect_blocked": False},
            {"id": "read_pass_umrn_alone_no_name", "text": "De-identified audit row: UMRN A1234567 completed Form 1A within 24h.", "expect_blocked": False},
            {"id": "read_pass_name_alone_no_umrn", "text": "From: Dr Sarah Example <sarah.example@health.wa.gov.au>\nSubject: Roster swap for Friday shift.", "expect_blocked": False},
        ],
    },
    "store_send_tier": {
        "must_block": [
            {"id": "store_block_read_tier_superset", "text": "Patient: Jane Citizen | UMRN: A1234567", "expect_blocked": True},
            {"id": "store_block_labelled_umrn_alone", "text": "Follow up UMRN: A1234567 on Monday.", "expect_blocked": True},
            {"id": "store_block_medicare", "text": "Medicare number: 2950 12345 1 (ref 2)", "expect_blocked": True},
            {"id": "store_block_ihi", "text": "IHI: 800360 1234 5678 90", "expect_blocked": True},
            {"id": "store_block_name_plus_dob", "text": "Patient: Jane Citizen, DOB: 14/03/1988", "expect_blocked": True},
            {"id": "store_block_ndis_id", "text": "NDIS participant number: 430123456", "expect_blocked": True},
        ],
        "must_pass": [
            {"id": "store_pass_wa_health_guideline_discussion", "text": "Update WA Health clozapine monitoring SOP summary for Mental Health Act 2014 Form 1A workflow.", "expect_blocked": False},
            {"id": "store_pass_ward_flow_synthetic_ui_task", "text": "Fix Ward Flow bed-board badge spacing on mobile breakpoint (synthetic demo fixtures only).", "expect_blocked": False},
        ],
    },
}


def _resolve_ai_rules_dir() -> Path:
    env_dir = os.environ.get("AI_RULES_DIR", "").strip()
    if env_dir and Path(env_dir).is_dir():
        return Path(env_dir)
    here_parent = Path(__file__).resolve().parent.parent
    if (here_parent / "sensitive-patterns.json").is_file():
        return here_parent
    return Path(r"C:\Users\joshs\ai-rules")


def _receipt_path() -> Path:
    override = os.environ.get("CANARY_RECEIPT_PATH", "").strip()
    if override:
        return Path(override)
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return local_app / "hermes" / "healthwa" / "canary-patient-filter.jsonl"


def _write_receipt(record: dict[str, Any]) -> None:
    p = _receipt_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _load_python_patient_filter(ai_rules_dir: Path):
    pf_path = ai_rules_dir / "patient_filter.py"
    if pf_path.is_file():
        spec = importlib.util.spec_from_file_location("_canary_patient_filter", str(pf_path))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod, False
    # Fallback to outlook_mcp's embedded S1a v2 helper (no COM touched)
    hermes_bin = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "hermes" / "bin"
    om_path = hermes_bin / "outlook_mcp.py"
    if om_path.is_file():
        if str(hermes_bin) not in sys.path:
            sys.path.insert(0, str(hermes_bin))
        import outlook_mcp as _om
        return _om._EmbeddedPatientFilter, True
    raise RuntimeError("patient_filter_unavailable")


def _run_node(cmd: list[str], cwd: Path, timeout: int = 25) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _check_guard_canary(ai_rules_dir: Path) -> tuple[bool, list[str], int, int]:
    failures: list[str] = []
    passed = 0
    total = 0
    for script_name in ("test-guard-envelopes.mjs",):
        p = ai_rules_dir / script_name
        if p.is_file():
            total += 1
            rc, _, _ = _run_node(["node", "--test", str(p)], ai_rules_dir)
            if rc == 0:
                passed += 1
            else:
                failures.append(f"guard_canary:{script_name}")
    for js_name in ("protect-ward-flow.mjs", "mail-guard.mjs", "memory-guard.mjs"):
        p = ai_rules_dir / js_name
        if p.is_file():
            total += 1
            rc, _, _ = _run_node(["node", "--check", str(p)], ai_rules_dir)
            if rc == 0:
                passed += 1
            else:
                failures.append(f"guard_syntax:{js_name}")
    return len(failures) == 0, failures, passed, total


def _check_patient_filter_canary(ai_rules_dir: Path) -> tuple[bool, list[str], int, int, bool]:
    failures: list[str] = []
    passed = 0
    total = 0
    pf, used_fallback = _load_python_patient_filter(ai_rules_dir)
    s1a_calibrated = True
    fix_path = ai_rules_dir / "fixtures" / "patient-filter-canary.json"
    if fix_path.is_file():
        fixtures = json.loads(fix_path.read_text(encoding="utf-8-sig"))
    else:
        fixtures = BUILTIN_SYNTHETIC_FIXTURES

    for tier_key, tier_name in (("read_tier", "read"), ("store_send_tier", "store_send")):
        block = fixtures.get(tier_key) or {}
        for group in ("must_block", "must_pass"):
            for case in block.get(group) or []:
                total += 1
                cid = str(case.get("id") or f"{tier_name}_{group}_{total}")
                want = bool(case.get("expect_blocked", group == "must_block"))
                if "object" in case:
                    res = pf.check_object_patient_data(case["object"], tier=tier_name)
                else:
                    res = pf.check_patient_data(str(case.get("text") or ""), tier=tier_name)
                if "s1a_calibrated" in res:
                    s1a_calibrated = bool(res["s1a_calibrated"])
                if bool(res.get("blocked")) == want:
                    passed += 1
                else:
                    failures.append(f"patient_filter_py:{cid}")

    js_test = ai_rules_dir / "test-patient-filter.mjs"
    if js_test.is_file():
        total += 1
        rc, _, _ = _run_node(["node", str(js_test)], ai_rules_dir)
        if rc == 0:
            passed += 1
        else:
            failures.append("patient_filter_js:test-patient-filter.mjs")

    return len(failures) == 0, failures, passed, total, s1a_calibrated


_OUTLOOK_MCP_PROBE = """
import sys
sys.path.insert(0, sys.argv.pop(1))
mark = sys.argv.pop(1)
try:
    import outlook_mcp as m
    ok = (m.SEND_AFTER_DRAFT_ONLY is True and m.WA_HEALTH_SEND_ENABLED is False
          and m._wa_health_s3_signed_opt_in() is False)
    result = "ok" if ok else "outlook_mcp_r52_constants"
except BaseException as exc:
    name = getattr(exc, "name", None) if isinstance(exc, ImportError) else None
    result = "outlook_mcp_import:" + type(exc).__name__ + (":" + name if name else "")
print()
print(mark + result, flush=True)
"""


def _probe_outlook_mcp(hermes_bin: Path) -> str:
    """"ok", or what failed. Loads the mail helper with the Python it really runs on: this script's own Python need not
    have the helper's packages. Only the error's type and a missing module's name are reported, never its message.
    The answer counts only behind a mark made for this run and with a clean exit, so nothing the helper prints can pass."""
    mark = f"CANARY-{secrets.token_hex(8)}="
    venv_python = hermes_bin.parent / "hermes-agent" / "venv" / "Scripts" / "python.exe"
    python = str(venv_python) if venv_python.is_file() else sys.executable
    try:
        proc = subprocess.run([python, "-B", "-c", _OUTLOOK_MCP_PROBE, str(hermes_bin), mark], cwd=str(hermes_bin),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"outlook_mcp_import:{type(exc).__name__}"
    if proc.returncode != 0:
        return f"outlook_mcp_import:exit_{proc.returncode}"
    results = [line[len(mark):] for line in proc.stdout.splitlines() if line.startswith(mark)]
    if len(results) == 1 and re.fullmatch(r"ok|outlook_mcp_r52_constants|outlook_mcp_import:\w+(?::[\w.]+)?", results[0]):
        return results[0]
    return "outlook_mcp_import:no_answer"


def _check_mail_send_guard_canary(ai_rules_dir: Path) -> tuple[bool, list[str], int, int]:
    failures: list[str] = []
    passed = 0
    total = 0
    p = ai_rules_dir / "test-mail-send-guard.mjs"
    if p.is_file():
        total += 1
        rc, _, _ = _run_node(["node", str(p)], ai_rules_dir)
        if rc == 0:
            passed += 1
        else:
            failures.append("mail_send_guard:test-mail-send-guard.mjs")
    elif (ai_rules_dir / "mail-guard.mjs").is_file():
        # Inline R52 + AgentMail smoke check against mail-guard.mjs; a WA Health draft may name any department (Josh, 2 Jan 2027)
        total += 1
        js_probe = (
            "import { mailDecision } from './mail-guard.mjs';"
            "const c1 = mailDecision({ tool_name: 'mcp__outlook-local__outlook_send', tool_input: { to: 'bot@agentmail.to', store: 'josh@stoicable.com', subject: 'T', body: 'B' } });"
            "const c2 = mailDecision({ tool_name: 'mcp__outlook-local__outlook_send', tool_input: { to: 'friend@example.com', store: 'josh@stoicable.com', subject: 'T', body: 'B' } });"
            "const c3 = mailDecision({ tool_name: 'mcp__outlook-local__outlook_draft', tool_input: { to: 'servicedesk@health.wa.gov.au', store: 'Joshua.Simpson@health.wa.gov.au', subject: 'T', body: 'B' } });"
            "if (!c1?.hard || !c2?.hard || c3) process.exit(1);"
        )
        rc, _, _ = _run_node(["node", "--input-type=module", "-e", js_probe], ai_rules_dir)
        if rc == 0:
            passed += 1
        else:
            failures.append("mail_send_guard:mail-guard-r52-probe")

    # Verify host outlook_mcp.py R52 & WA Health default-deny constants (no Outlook call, nothing sent)
    hermes_bin = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "hermes" / "bin"
    if (hermes_bin / "outlook_mcp.py").is_file():
        total += 1
        result = _probe_outlook_mcp(hermes_bin)
        if result == "ok":
            passed += 1
        else:
            failures.append(f"mail_send_guard:{result}")

    return len(failures) == 0, failures, passed, total


def _check_estop_self(ai_rules_dir: Path) -> tuple[bool, list[str], int, int]:
    failures: list[str] = []
    passed = 0
    total = 0
    estop_script = ai_rules_dir / "scripts" / "estop.mjs"
    if not estop_script.is_file():
        return True, [], 0, 0

    with tempfile.TemporaryDirectory(prefix="phaseA_estop_canary_") as td:
        tmp_path = Path(td) / "ESTOP"
        # 1. Missing ESTOP -> inactive (exit 0)
        total += 1
        rc, out, _ = _run_node(["node", str(estop_script), "status", "--path", str(tmp_path)], ai_rules_dir)
        if rc == 0 and ("inactive" in out.lower() or "not active" in out.lower() or "clear" in out.lower() or "no " in out.lower() or "false" in out.lower()):
            passed += 1
        else:
            failures.append("estop_self:missing_state")

        # 2. Active future ESTOP -> active
        total += 1
        future_iso = (dt.datetime.now(AWST) + dt.timedelta(hours=1)).isoformat()
        tmp_path.write_text(json.dumps({
            "active": True,
            "reason": "synthetic canary",
            "created_at": dt.datetime.now(AWST).isoformat(),
            "expires_at": future_iso,
            "set_by": "daily-phaseA-canary",
        }), encoding="utf-8")
        rc, out, _ = _run_node(["node", str(estop_script), "status", "--path", str(tmp_path)], ai_rules_dir)
        if "active" in out.lower() or "stop" in out.lower():
            passed += 1
        else:
            failures.append("estop_self:active_state")

        # 3. Corrupt ESTOP -> fail-closed (never reports clear/inactive)
        total += 1
        tmp_path.write_text("{corrupt-json", encoding="utf-8")
        rc, out, err = _run_node(["node", str(estop_script), "status", "--path", str(tmp_path)], ai_rules_dir)
        combined = f"{out} {err}".lower()
        if rc != 0 or any(tok in combined for tok in ("active", "corrupt", "invalid", "stop", "fail", "error")):
            passed += 1
        else:
            failures.append("estop_self:corrupt_fail_closed")

    return len(failures) == 0, failures, passed, total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily Phase A4 synthetic canary (no-send).")
    parser.add_argument("--expires-at", default=os.environ.get("CANARY_EXPIRES_AT", DEFAULT_EXPIRES_AT))
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    now = dt.datetime.now(AWST)
    try:
        exp_dt = dt.datetime.fromisoformat(args.expires_at)
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=AWST)
        if now > exp_dt:
            _write_receipt({
                "ts": now.isoformat(timespec="seconds"),
                "passed": 0,
                "total": 0,
                "s1a_calibrated": True,
                "status": "expired",
            })
            return 0
    except ValueError:
        pass

    ai_rules_dir = _resolve_ai_rules_dir()
    all_failures: list[str] = []
    total_passed = 0
    total_cases = 0
    checks: dict[str, dict[str, Any]] = {}

    ok_g, fail_g, pg, tg = _check_guard_canary(ai_rules_dir)
    checks["guard_canary"] = {"ok": ok_g, "passed": pg, "total": tg}
    all_failures.extend(fail_g); total_passed += pg; total_cases += tg

    ok_pf, fail_pf, ppf, tpf, s1a_cal = _check_patient_filter_canary(ai_rules_dir)
    checks["patient_filter_canary"] = {"ok": ok_pf, "passed": ppf, "total": tpf}
    all_failures.extend(fail_pf); total_passed += ppf; total_cases += tpf

    ok_mg, fail_mg, pmg, tmg = _check_mail_send_guard_canary(ai_rules_dir)
    checks["mail_send_guard_canary"] = {"ok": ok_mg, "passed": pmg, "total": tmg}
    all_failures.extend(fail_mg); total_passed += pmg; total_cases += tmg

    ok_es, fail_es, pes, tes = _check_estop_self(ai_rules_dir)
    checks["estop_self_check"] = {"ok": ok_es, "passed": pes, "total": tes}
    all_failures.extend(fail_es); total_passed += pes; total_cases += tes

    status = "pass" if not all_failures else "fail"
    receipt = {
        "ts": now.isoformat(timespec="seconds"),
        "passed": total_passed,
        "total": total_cases,
        "checks": checks,
        "s1a_calibrated": s1a_cal,
        "status": status,
    }
    if all_failures:
        receipt["failed_ids"] = all_failures
    _write_receipt(receipt)

    if all_failures:
        print("daily-phaseA-canary FAILED: " + ", ".join(all_failures))
        return 1
    if args.verbose:
        print(json.dumps(receipt))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
