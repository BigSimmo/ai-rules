#!/usr/bin/env python3
"""Deterministic generator for mcp/fn-ledger.json from mcp/manifest.json.

Produces the flat, machine-readable function/tool capability ledger published
to Edge Hub (L1.1; Crosswalk publishing retired 2026-12-19). Zero secrets; deterministic output.

Usage:
  python mcp/generate-fn-ledger.py          # write mcp/fn-ledger.json
  python mcp/generate-fn-ledger.py --check  # exit 0 iff mcp/fn-ledger.json is up-to-date
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = MCP_DIR / "manifest.json"
LEDGER_PATH = MCP_DIR / "fn-ledger.json"


def build_ledger(manifest: dict, manifest_sha256: str) -> dict:
    tools = manifest["tools"]
    clients = manifest["clients"]
    invariants = manifest["invariants"]
    keep_list = list(invariants["keep_list_q258"])

    by_client = {}
    by_tool = {
        tid: {
            "t_ref": tmeta["t_ref"],
            "category": tmeta["category"],
            "default_tier": tmeta["default_tier"],
            "keep_list_q258": bool(tmeta["keep_list_q258"]),
            "host_binding": tmeta["host_binding"],
            "core_clients": [],
            "on_demand_clients": [],
            "off_clients": [],
        }
        for tid, tmeta in sorted(tools.items())
    }

    dual_writer_alerts = []

    for cid, cmeta in sorted(clients.items()):
        tiers = cmeta["tiers"]
        core = sorted(tiers.get("core", []))
        on_demand = sorted(tiers.get("on_demand", []))
        off = sorted(tiers.get("off", []))

        for tid in core:
            if tid in by_tool:
                by_tool[tid]["core_clients"].append(cid)
        for tid in on_demand:
            if tid in by_tool:
                by_tool[tid]["on_demand_clients"].append(cid)
        for tid in off:
            if tid in by_tool:
                by_tool[tid]["off_clients"].append(cid)

        sm = cmeta["supermemory_writer"]
        if sm.get("dual_writer_violation"):
            dual_writer_alerts.append({
                "client_id": cid,
                "configured_writers": list(sm.get("configured_writers", [])),
                "target_writer": sm.get("target_writer"),
                "remediation": sm.get("remediation"),
            })

        by_client[cid] = {
            "display_name": cmeta["display_name"],
            "host_type": cmeta["host_type"],
            "write_method": cmeta["write_method"],
            "core_tools": core,
            "on_demand_tools": on_demand,
            "off_tools": off,
            "supermemory_writer_target": sm["target_writer"],
            "supermemory_dual_writer_violation": bool(sm["dual_writer_violation"]),
            "keep_list_q258_coverage": cmeta["keep_list_coverage"],
            "pending_prune_count": len(cmeta.get("duplicates_and_prune", [])),
        }

    return {
        "schema_version": manifest["schema_version"],
        "audit_date": manifest["audit_date"],
        "manifest_sha256": manifest_sha256,
        "publish_targets": list(manifest["drift_governance"]["publish_targets"]),
        "keep_list_q258": keep_list,
        "client_count": len(by_client),
        "tool_count": len(by_tool),
        "dual_writer_alerts": dual_writer_alerts,
        "clients": by_client,
        "by_tool": by_tool,
    }


def render_json(data: dict) -> str:
    return json.dumps(data, indent=2, sort_keys=False) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="Verify fn-ledger.json matches manifest.json without writing.")
    args = ap.parse_args(argv)

    raw_manifest = MANIFEST_PATH.read_bytes()
    manifest_sha256 = hashlib.sha256(raw_manifest).hexdigest()
    manifest = json.loads(raw_manifest.decode("utf-8"))
    rendered = render_json(build_ledger(manifest, manifest_sha256))

    if args.check:
        if not LEDGER_PATH.is_file():
            print(f"FAIL: {LEDGER_PATH} does not exist; run python mcp/generate-fn-ledger.py", file=sys.stderr)
            return 1
        current = LEDGER_PATH.read_text(encoding="utf-8")
        if current != rendered:
            print(f"FAIL: {LEDGER_PATH} is out of date with {MANIFEST_PATH}; run python mcp/generate-fn-ledger.py", file=sys.stderr)
            return 1
        print(f"OK: {LEDGER_PATH.name} matches {MANIFEST_PATH.name} ({manifest_sha256[:12]})")
        return 0

    LEDGER_PATH.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"Wrote {LEDGER_PATH} ({len(rendered)} bytes, manifest {manifest_sha256[:12]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
