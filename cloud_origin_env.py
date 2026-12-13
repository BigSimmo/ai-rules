"""cloud_origin_env.py: Python launchers' wrapper around `node cloud-intake.mjs --origin-env`.

Spec: docs/hermes-cloud-pc-shell-approval-spec.md, "Other routes in". A Python step that starts a PC agent on a task
(Crosswalk pick-up, hand-off receiver, Paperclip worker) calls start_env() and passes the result as the child's env, or
skips the start when it says so. The rules live once, in cloud-intake.mjs; this module only asks it. Any failure
(node missing, bad output, timeout) counts as Hermes Cloud's work: the child is still marked, never left unmarked.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
INTAKE = HERE / "cloud-intake.mjs"
CLOUD = {"PC_TASK_ORIGIN": "hermes-cloud"}
ORIGIN_KEYS = ("PC_TASK_ORIGIN", "PC_TASK_VIA")


def check(task, *, board: str | None, via: str, target: str = "", node: str | None = None) -> dict:
    """Returns {"start": bool, "cloud": bool, "env": {...vars to add}, "reason": str}. Fails closed."""
    node = node or shutil.which("node") or "node"
    args = [node, str(INTAKE), "--origin-env", "--board", board or "none", "--via", via]
    if target:
        args += ["--target", target]
    try:
        payload = json.dumps(task if task is not None else {}, default=str)
        out = subprocess.run(args, input=payload, capture_output=True, text=True, timeout=20, encoding="utf-8")
        result = json.loads(out.stdout.strip().splitlines()[-1])
        if not isinstance(result, dict) or "start" not in result:
            raise ValueError("unexpected answer")
        result.setdefault("env", {})
        return result
    except Exception as exc:  # fail closed
        no_card = target.strip().lower().startswith("openclaw")
        return {"start": not no_card, "cloud": True, "env": {**CLOUD, "PC_TASK_VIA": via},
                "reason": f"origin check failed ({type(exc).__name__}); treated as Hermes Cloud's work"}


def start_env(task, *, board: str | None, via: str, target: str = "", base_env: dict | None = None) -> dict | None:
    """Full environment for the child, or None when the child must not be started (Cloud work on OpenClaw).

    An origin marker the parent already carries is kept; a Cloud task never inherits PC_TASK_APPROVED_ID."""
    env = dict(os.environ if base_env is None else base_env)
    result = check(task, board=board, via=via, target=target)
    parent_cloud = bool(str(env.get("PC_TASK_ORIGIN", "")).strip() or str(env.get("HERMES_TASK_ORIGIN", "")).strip())
    if parent_cloud and target.strip().lower().startswith("openclaw") and str(env.get("PC_TASK_ORIGIN", "")).strip().lower() not in ("josh", "owner"):
        return None
    if not result.get("start"):
        return None
    add = {k: v for k, v in (result.get("env") or {}).items() if k in ORIGIN_KEYS}
    if add:
        env.pop("PC_TASK_APPROVED_ID", None)
        if parent_cloud:
            env.setdefault("PC_TASK_VIA", add.get("PC_TASK_VIA", via))
            if not str(env.get("PC_TASK_ORIGIN", "")).strip():
                env["PC_TASK_ORIGIN"] = "hermes-cloud"
        else:
            env.update(add)
    return env
