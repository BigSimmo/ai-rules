#!/usr/bin/env python3
"""Dry-run Supermemory space hygiene. Never deletes a space or document.

  python scripts/supermemory_space_hygiene.py --inventory spaces.json
  python scripts/supermemory_space_hygiene.py --from-api   # read-only list, needs SUPERMEMORY_API_KEY

Josh must approve any later deletion. This script refuses --delete.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from supermemory_container_tags import CANONICAL_SPACES, classify

API = "https://api.supermemory.ai"


def load_inventory(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        spaces = data.get("spaces") or data.get("containerTags") or data.get("items") or []
    else:
        spaces = data
    if not isinstance(spaces, list):
        raise ValueError("inventory must be a list of spaces")
    rows = []
    for item in spaces:
        if isinstance(item, str):
            rows.append({"tag": item})
        elif isinstance(item, dict):
            tag = item.get("tag") or item.get("containerTag") or item.get("name") or item.get("id")
            rows.append({**item, "tag": tag})
        else:
            raise ValueError("inventory entries must be strings or objects")
    return rows


def list_spaces_readonly(api_key: str) -> list[dict]:
    request = urllib.request.Request(
        f"{API}/v3/container-tags/list",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"read-only list failed: HTTP {exc.code}") from exc
    if isinstance(payload, list):
        return load_inventory_from_obj(payload)
    return load_inventory_from_obj(payload)


def load_inventory_from_obj(payload) -> list[dict]:
    if isinstance(payload, dict):
        spaces = payload.get("spaces") or payload.get("containerTags") or payload.get("items") or []
    else:
        spaces = payload
    if not isinstance(spaces, list):
        raise ValueError("API list must be a list of spaces")
    rows = []
    for item in spaces:
        if isinstance(item, str):
            rows.append({"tag": item})
        elif isinstance(item, dict):
            tag = item.get("tag") or item.get("containerTag") or item.get("name") or item.get("id")
            rows.append({**item, "tag": tag})
        else:
            raise ValueError("inventory entries must be strings or objects")
    return rows


def plan(rows: list[dict]) -> dict:
    classified = []
    prune_candidates = []
    empty_docs = []
    keep = []
    for row in rows:
        tag = str(row.get("tag") or "")
        info = classify(tag)
        memories = row.get("memoryCount", row.get("memories"))
        documents = row.get("documentCount", row.get("documents"))
        extracted = row.get("extractedMemories", memories)
        record = {
            **info,
            "documentCount": documents,
            "memoryCount": memories,
            "extractedMemories": extracted,
        }
        classified.append(record)
        isolated = info["kind"] in {"generated_isolated", "keep"} and (
            info.get("domain") in {
                "isolated_project",
                "isolated_unknown",
                "psychsift_engineering",
                "wardflow_design",
                "caring_contacts_engineering",
                "communication_engineering",
                "clinical_notes",
                "healthwa_documents",
                "wa_health",
            }
            or info.get("canonical") in {
                "psychsift_engineering",
                "wardflow_design",
                "caring_contacts_engineering",
                "communication_engineering",
                "clinical_notes",
                "healthwa_documents",
                "wa_health",
            }
        )
        if info["kind"] == "ephemeral" and not isolated:
            prune_candidates.append(record)
        else:
            keep.append(record)
        if documents not in (None, 0) and extracted in (0, "0"):
            empty_docs.append(record)
    return {
        "dry_run": True,
        "deletes_performed": False,
        "space_count": len(classified),
        "canonical_domains": CANONICAL_SPACES,
        "keep": keep,
        "prune_candidates_awaiting_josh": prune_candidates,
        "documents_with_zero_extracted_memories": empty_docs,
        "spaces": classified,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, help="JSON list of spaces from a previous export")
    parser.add_argument("--from-api", action="store_true", help="read-only list using SUPERMEMORY_API_KEY")
    parser.add_argument("--delete", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.delete:
        print("Refusing to delete. Josh must approve deletions separately.", file=sys.stderr)
        return 2
    if args.inventory:
        rows = load_inventory(args.inventory)
    elif args.from_api:
        key = os.environ.get("SUPERMEMORY_API_KEY", "").strip()
        if not key:
            print("SUPERMEMORY_API_KEY is not set; pass --inventory instead.", file=sys.stderr)
            return 2
        rows = list_spaces_readonly(key)
    else:
        parser.error("pass --inventory or --from-api")
    print(json.dumps(plan(rows), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
