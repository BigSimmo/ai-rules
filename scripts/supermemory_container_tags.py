"""Canonical Supermemory container tags for Josh's agents.

Third-party plugins currently mint one space per checkout name:
  repo_<folder>__<16 hex>
That filled the 50-space account with worktree, scratch and probe spaces.

This module maps those generated tags onto about six durable domains.
PsychSift, Ward Flow and Caring Contacts stay in their own isolated spaces.
Nothing here talks to the network or deletes data.
"""
from __future__ import annotations

import re

ISOLATED = {
    "psychsift": "psychsift_engineering",
    "psychsift_engineering": "psychsift_engineering",
    "database": "psychsift_engineering",
    "ward_flow": "wardflow_design",
    "wardflow": "wardflow_design",
    "wardflow_design": "wardflow_design",
    "caring_contacts": "caring_contacts_engineering",
    "caring_contacts_engineering": "caring_contacts_engineering",
}

CANONICAL_SPACES = {
    "preferences": "josh_preferences",
    "estate_ops": "codex_continuity",
    "clinical_knowledge": "clinical_notes",
    "per_repo_ai_rules": "repo_ai_rules",
    "agent_episodic": "codex_continuity",
    "psychsift": "psychsift_engineering",
    "ward_flow": "wardflow_design",
    "caring_contacts": "caring_contacts_engineering",
}

KEEP_EXACT = frozenset(
    {
        "josh_preferences",
        "codex_continuity",
        "hermes",
        "grok_bot",
        "openclaw_josh",
        "repo_antigravity_personal",
        "psychsift_engineering",
        "wardflow_design",
        "caring_contacts_engineering",
        "communication_engineering",
        "clinical_notes",
        "healthwa_documents",
        "wa_health",
        "repo_ai_rules",
    }
)

EPHEMERAL_PREFIXES = (
    "repo_josa",
    "repo_scratch",
    "repo_approval_probe",
    "josa885_canary",
)

GENERATED_REPO = re.compile(r"^repo_(?P<name>.+)__(?P<hash>[0-9a-f]{16})$", re.I)
UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.I,
)
WORKTREE_HASH = re.compile(
    r"(?:^|_)(?:[0-9a-f]{8}(?:_[0-9a-f]{4}){3}_[0-9a-f]{12}|[0-9a-f]{7,40})(?:_|$)",
    re.I,
)


def _slug(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")
    return text or "unknown"


def strip_worktree_noise(name: str) -> str:
    """Drop worktree UUIDs, JOSA ids and trailing hashes from a generated repo slug."""
    without_uuid = UUID_RE.sub("_", name)
    slug = _slug(without_uuid)
    slug = re.sub(r"^josa_?\d+_?", "", slug)
    slug = WORKTREE_HASH.sub("_", slug)
    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug or "unknown"


def isolated_canonical(name: str) -> str | None:
    if name in ISOLATED:
        return ISOLATED[name]
    padded = f"_{name}_"
    for key, canonical in ISOLATED.items():
        if f"_{key}_" in padded:
            return canonical
    return None


def classify(tag: str) -> dict[str, str]:
    raw = (tag or "").strip()
    lowered = raw.lower()
    if not raw:
        return {"tag": raw, "kind": "invalid", "canonical": "", "domain": ""}
    if lowered in KEEP_EXACT:
        domain = "isolated_project" if lowered in {
            "psychsift_engineering",
            "wardflow_design",
            "caring_contacts_engineering",
        } else "canonical"
        return {"tag": raw, "kind": "keep", "canonical": raw, "domain": domain}
    match = GENERATED_REPO.match(raw)
    if match:
        name = strip_worktree_noise(match.group("name"))
        isolated = isolated_canonical(name)
        if isolated:
            return {
                "tag": raw,
                "kind": "generated_isolated",
                "canonical": isolated,
                "domain": isolated,
            }
        if name in {"ai_rules", "airules"}:
            return {
                "tag": raw,
                "kind": "generated_repo",
                "canonical": CANONICAL_SPACES["per_repo_ai_rules"],
                "domain": "per_repo",
            }
        if (
            any(lowered == prefix or lowered.startswith(prefix) for prefix in EPHEMERAL_PREFIXES)
            or name.startswith("josa")
            or name in {"scratch", "approval_probe", "tmp", "temp", "unknown"}
        ):
            return {
                "tag": raw,
                "kind": "ephemeral",
                "canonical": CANONICAL_SPACES["estate_ops"],
                "domain": "estate_ops",
            }
        return {
            "tag": raw,
            "kind": "generated_repo",
            "canonical": f"repo_{name}",
            "domain": "per_repo",
        }
    if any(lowered == prefix or lowered.startswith(prefix) for prefix in EPHEMERAL_PREFIXES):
        isolated = isolated_canonical(strip_worktree_noise(lowered[5:] if lowered.startswith("repo_") else lowered))
        if isolated:
            return {
                "tag": raw,
                "kind": "generated_isolated",
                "canonical": isolated,
                "domain": isolated,
            }
        return {
            "tag": raw,
            "kind": "ephemeral",
            "canonical": CANONICAL_SPACES["estate_ops"],
            "domain": "estate_ops",
        }
    if lowered.startswith("repo_"):
        name = strip_worktree_noise(lowered[5:])
        isolated = isolated_canonical(name)
        if isolated:
            return {
                "tag": raw,
                "kind": "generated_isolated",
                "canonical": isolated,
                "domain": isolated,
            }
        return {
            "tag": raw,
            "kind": "generated_repo",
            "canonical": f"repo_{name}",
            "domain": "per_repo",
        }
    return {"tag": raw, "kind": "other", "canonical": raw, "domain": "unmapped"}


def canonical_tag(tag: str) -> str:
    return classify(tag)["canonical"] or tag
