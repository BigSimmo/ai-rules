"""Read-only lookup for the twelve-record Supermemory pilot; never accepts chat text.
Call only from an approved Windows backend client after its native privacy gate.
"""

import argparse
import json
import os
import subprocess
import re
from pathlib import Path
import sys

sys.dont_write_bytecode = True
RUNTIME = Path(__file__).resolve().parent
SESSION_ROOT = Path("C:/Users/joshs/.codex/sessions")
PRIVACY_POLICY = Path("C:/Users/joshs/.codex/supermemory/pilot-privacy-policy.cjs")
sys.path.insert(0, str(RUNTIME))
from api_backend import ApiBackend
from credential_store import load_api_key

PILOT = {
    "openclaw-repair-archive-index": (
        "reference",
        "current",
        "Where is the current index for unfinished OpenClaw repair work before archiving?",
        {"current": ["mYDb3L9vJWL4pR2P64iTVu"], "superseded": ["MrrACAFQpfkKkVwB6QWqWc"]},
    ),
    "cross-agent-workflow-pilot": (
        "decision",
        "approved",
        "Which tools did Josh approve for the cross-agent workflow pilot?",
        {"approved": ["hv5CQVSUq6cBy75JsxQkFG"]},
    ),
    "grok-curated-save-connectivity": (
        "test",
        "verified",
        "What did the Grok cloud curated save connectivity test verify?",
        {"verified": ["4A2xkMj5F4odKdxsY5Wod5"]},
    ),
    "hermes-prompt-library-selection": (
        "preference",
        "current",
        "What reusable prompts should Hermes keep in the prompt library?",
        {"current": ["DrTYdqrV5H7QJbDjjgRJHs"]},
    ),
    "communication-models": (
        "reference",
        "catalogued",
        "What listening and rapport models are in the communication reference catalogue?",
        {
            "catalogued": [
                "PF3FPYb45c4qzjGhzeJVez",
                "dSYYZAsHMVZpdhnjHBsspd",
                "vwj3UDbZGu1sNCL7EHe1FQ",
                "9YuJTfbRBwy1nA6CP2wV3P",
                "u2Uc1hxKDT7nMU3Xcm5SkZ",
            ]
        },
    ),
    "disagreement-framework": (
        "reference",
        "historical",
        "What are the eight diagnostic domains for disagreement?",
        {"historical": ["zwDnQjP7tY8Zxcv7EQZVkn", "6pfvGewftg5k5ULUt8Un9M"]},
    ),
}


def build_request(topic, state=None, mode="memories"):
    kind, default, query, states = PILOT[topic]
    state = state or default
    if state not in states or mode not in ("memories", "chunks"):
        raise ValueError("Unapproved pilot state or mode")
    labels = dict(topic=topic, kind=kind, state=state)
    return (
        labels,
        set(states[state]),
        {
            "query": query,
            "searchMode": mode,
            "limit": 10,
            "include": {"documents": True},
            "filter": {
                "operator": "and",
                "operands": [{"field": k, "operator": "eq", "value": v} for k, v in labels.items()],
            },
        },
    )


def lookup(api, topic, state=None, mode="memories"):
    labels, allowed, payload = build_request(topic, state, mode)
    rows = api.request("POST", "/ns/josh_preferences/search", payload)["results"]
    output = []
    for row in rows:
        ids = {
            row.get("documentId"),
            (row.get("document") or {}).get("id"),
            ((row.get("included") or {}).get("document") or {}).get("id"),
        }
        ids.update(d.get("id") for d in row.get("documents") or [])
        ids.discard(None)
        if (
            not ids
            or not ids <= allowed
            or not all((row.get("metadata") or {}).get(k) == v for k, v in labels.items())
        ):
            continue
        output.append(
            {
                "id": row.get("id"),
                "source_ids": sorted(ids),
                "text": row.get("memory")
                or row.get("content")
                or row.get("chunk")
                or row.get("text"),
                "labels": labels,
            }
        )
    return {"namespace": "josh_preferences", "filters": labels, "mode": mode, "results": output}


def privacy_gate(session_mode):
    if session_mode != "normal":
        raise PermissionError("Regular session confirmation required; no request sent")
    thread_id = os.environ.get("CODEX_THREAD_ID", "")
    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", thread_id):
        raise PermissionError("Current Codex thread identity required")
    paths = list(SESSION_ROOT.glob("**/*" + thread_id + ".jsonl"))
    if len(paths) != 1:
        raise PermissionError("Current Codex transcript unavailable or ambiguous")
    transcript = str(paths[0])
    with paths[0].open(encoding="utf-8") as stream:
        first = json.loads(stream.readline())
    if first.get("type") != "session_meta" or first.get("payload", {}).get("id") != thread_id:
        raise PermissionError("Codex transcript identity mismatch")
    gate = (
        "const p=require(process.argv[1]); "
        "if(p.privateTranscript(process.argv[2])) process.exit(11); "
        "process.exit(p.isPrivateSession({}) ? 12 : 0)"
    )
    checked = subprocess.run(
        ["node", "-e", gate, str(PRIVACY_POLICY), transcript],
        capture_output=True,
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if checked.returncode == 11:
        raise PermissionError("Current Codex transcript is private or opted out")
    if checked.returncode:
        raise PermissionError("Native Codex privacy context unavailable or private")
    flags = (
        "CODEX_EPHEMERAL",
        "CODEX_TEMPORARY",
        "TEMPORARY_CHAT",
        "INCOGNITO",
        "PRIVATE_MODE",
        "SUPERMEMORY_DISABLED",
    )
    if any(os.environ.get(k, "").lower() not in ("", "0", "false", "no") for k in flags):
        raise PermissionError("Private session signal; no request sent")
    if any(
        x in sys.orig_argv
        for x in ("--ephemeral", "--no-session-persistence", "--incognito", "--temporary")
    ):
        raise PermissionError("Private invocation; no request sent")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", choices=sorted(PILOT), required=True)
    parser.add_argument("--state")
    parser.add_argument("--mode", choices=("memories", "chunks"), default="memories")
    parser.add_argument("--session-mode", choices=("normal", "private", "unknown"), required=True)
    args = parser.parse_args()
    try:
        privacy_gate(args.session_mode)
        build_request(args.topic, args.state, args.mode)
        result = lookup(ApiBackend(credential=load_api_key()), args.topic, args.state, args.mode)
        print(json.dumps(result, ensure_ascii=True))
    except Exception as error:
        print(
            json.dumps(
                {
                    "error": type(error).__name__,
                    "detail": "Pilot lookup unavailable; no fallback or retry.",
                }
            )
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
