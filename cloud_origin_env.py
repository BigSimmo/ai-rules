"""cloud_origin_env.py: Python launchers' wrapper around `node cloud-intake.mjs --origin-env`.

Spec: docs/hermes-cloud-pc-shell-approval-spec.md, "Other routes in". A Python step that starts a PC agent on a task
(Crosswalk pick-up, hand-off receiver, Paperclip worker) calls start_env() and passes the result as the child's env, or
skips the start when it says so. The rules live once, in cloud-intake.mjs; this module only asks it. Any failure
(node missing, bad output, timeout) counts as Hermes Cloud's work: the child is still marked, never left unmarked.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
INTAKE = HERE / "cloud-intake.mjs"
CLOUD = {"PC_TASK_ORIGIN": "hermes-cloud"}
ORIGIN_KEYS = ("PC_TASK_ORIGIN", "PC_TASK_VIA")
# Same rules as cloud-intake.mjs: OWNER_RE and NO_CARD_TARGET_RE.
OWNER_RE = re.compile(r"^(?:josh|owner|joshsimpson|josh simpson|dr joshua simpson)$", re.I)
NO_CARD_TARGET_RE = re.compile(r"^(?:openclaw|claw$)", re.I)


def no_card_target(target: str) -> bool:
    return bool(NO_CARD_TARGET_RE.match(str(target or "").strip()))


def env_is_cloud(env) -> bool:
    """True when any non-empty origin marker is not the owner (as cloudOriginFromEnv in cloud-intake.mjs)."""
    markers = [str(env.get(k) or "").strip() for k in ("PC_TASK_ORIGIN", "HERMES_TASK_ORIGIN")]
    return any(m and not OWNER_RE.match(m) for m in markers)


def check(task, *, board: str | None, via: str, target: str = "", node: str | None = None, env: dict | None = None) -> dict:
    """Returns {"start": bool, "cloud": bool, "env": {...vars to add}, "reason": str}. Fails closed."""
    node = node or shutil.which("node") or "node"
    args = [node, str(INTAKE), "--origin-env", "--board", board or "none", "--via", via]
    if target:
        args += ["--target", target]
    try:
        payload = json.dumps(task if task is not None else {}, default=str)
        out = subprocess.run(args, input=payload, capture_output=True, text=True, timeout=20, encoding="utf-8", env=env)
        result = json.loads(out.stdout.strip().splitlines()[-1])
        if not isinstance(result, dict) or "start" not in result:
            raise ValueError("unexpected answer")
        result.setdefault("env", {})
        return result
    except Exception as exc:  # fail closed
        return {"start": not no_card_target(target), "cloud": True, "env": {**CLOUD, "PC_TASK_VIA": via},
                "reason": f"origin check failed ({type(exc).__name__}); treated as Hermes Cloud's work"}


def start_env(task, *, board: str | None, via: str, target: str = "", base_env: dict | None = None) -> dict | None:
    """Full environment for the child, or None when the child must not be started (vital-set Cloud work on OpenClaw).

    An origin marker the parent already carries is kept; no Cloud child keeps PC_TASK_APPROVED_ID."""
    env = dict(os.environ if base_env is None else base_env)
    parent_cloud = env_is_cloud(env)
    result = check(task, board=board, via=via, target=target, env=env)
    # cloud-intake.mjs --origin-env currently passes baseEnv: {} (line 355), so forwarding env=env alone
    # does not trigger its parentCloud branch. Re-check with board="handoff" so cloud-intake.mjs runs its
    # own vital-set refusal for parent_cloud work targeting OpenClaw while preserving initial `via` validation.
    if parent_cloud and no_card_target(target) and result.get("start") and not result.get("cloud"):
        result = check(task, board="handoff", via=via, target=target, env=env)
    if not result.get("start"):
        return None
    add = {k: v for k, v in (result.get("env") or {}).items() if k in ORIGIN_KEYS}
    if add or parent_cloud:
        env.pop("PC_TASK_APPROVED_ID", None)  # Josh approved one command, not a new task
        if not parent_cloud:
            env.update(add)
        elif not str(env.get("PC_TASK_VIA") or "").strip():
            env["PC_TASK_VIA"] = add.get("PC_TASK_VIA", via)
        if not str(env.get("PC_TASK_ORIGIN") or "").strip() or OWNER_RE.match(str(env.get("PC_TASK_ORIGIN")).strip()):
            env["PC_TASK_ORIGIN"] = "hermes-cloud"
    return env
