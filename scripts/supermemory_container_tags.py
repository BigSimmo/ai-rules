"""Canonical Supermemory container tags for Josh's agents.

Third-party plugins currently mint one space per checkout name:
  repo_<folder>__<16 hex>
That filled the 50-space account with worktree, scratch and probe spaces.

This module maps those generated tags onto durable domains.
PsychSift, Ward Flow, Caring Contacts, Communication and clinical spaces stay
isolated. Unknown or sensitive-looking names stay isolated too. Only clearly
scratch, probe, canary or temporary names are prune candidates.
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
    "communication": "communication_engineering",
    "communication_engineering": "communication_engineering",
    "clinical": "clinical_notes",
    "clinical_notes": "clinical_notes",
    "healthwa": "healthwa_documents",
    "healthwa_documents": "healthwa_documents",
    "health_wa": "wa_health",
    "wa_health": "wa_health",
    "wahealth": "wa_health",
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
    "communication": "communication_engineering",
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

ISOLATED_KEEP = frozenset(
    {
        "psychsift_engineering",
        "wardflow_design",
        "caring_contacts_engineering",
        "communication_engineering",
        "clinical_notes",
        "healthwa_documents",
        "wa_health",
    }
)

EPHEMERAL_EXACT = frozenset(
    {
        "josa885_canary",
        "scratch",
        "approval_probe",
        "tmp",
        "temp",
        "canary",
    }
)

EPHEMERAL_PREFIXES = (
    "repo_scratch",
    "repo_approval_probe",
    "josa885_canary",
)

SENSITIVE_TOKENS = frozenset(
    {
        "clinical",
        "patient",
        "health",
        "healthwa",
        "ward",
        "psych",
        "psychsift",
        "caring",
        "communication",
        "consult",
        "consultation",
    }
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


def _tokens(name: str) -> list[str]:
    return [part for part in name.split("_") if part]


def isolated_canonical(name: str) -> str | None:
    if name in ISOLATED:
        return ISOLATED[name]
    tokens = _tokens(name)
    for key, canonical in sorted(ISOLATED.items(), key=lambda item: len(item[0]), reverse=True):
        if key == "database":
            continue
        key_tokens = _tokens(key)
        if not key_tokens:
            continue
        width = len(key_tokens)
        for index in range(0, len(tokens) - width + 1):
            if tokens[index : index + width] == key_tokens:
                return canonical
    return None


def sensitive_looking(name: str) -> bool:
    tokens = set(_tokens(name))
    if tokens & SENSITIVE_TOKENS:
        return True
    return any(token.startswith("clinical") or token.startswith("patient") for token in tokens)


def clearly_ephemeral(tag: str, name: str) -> bool:
    lowered = tag.lower()
    if lowered in EPHEMERAL_EXACT or name in EPHEMERAL_EXACT:
        return True
    return any(lowered == prefix or lowered.startswith(prefix + "_") or lowered.startswith(prefix + "__") for prefix in EPHEMERAL_PREFIXES)


def _isolated_result(tag: str, canonical: str) -> dict[str, str]:
    return {
        "tag": tag,
        "kind": "generated_isolated",
        "canonical": canonical,
        "domain": canonical,
    }


def classify(tag: str) -> dict[str, str]:
    raw = (tag or "").strip()
    lowered = raw.lower()
    if not raw:
        return {"tag": raw, "kind": "invalid", "canonical": "", "domain": ""}
    if lowered in KEEP_EXACT:
        domain = "isolated_project" if lowered in ISOLATED_KEEP else "canonical"
        return {"tag": raw, "kind": "keep", "canonical": raw, "domain": domain}

    match = GENERATED_REPO.match(raw)
    name = strip_worktree_noise(match.group("name") if match else (lowered[5:] if lowered.startswith("repo_") else lowered))
    isolated = isolated_canonical(name)
    if isolated:
        return _isolated_result(raw, isolated)
    if name in {"ai_rules", "airules"}:
        return {
            "tag": raw,
            "kind": "generated_repo",
            "canonical": CANONICAL_SPACES["per_repo_ai_rules"],
            "domain": "per_repo",
        }
    if clearly_ephemeral(lowered, name) and not sensitive_looking(name):
        return {
            "tag": raw,
            "kind": "ephemeral",
            "canonical": CANONICAL_SPACES["estate_ops"],
            "domain": "estate_ops",
        }
    if sensitive_looking(name) or name in {"unknown"} or match or lowered.startswith("repo_"):
        canonical = f"repo_{name}" if name not in KEEP_EXACT else name
        return {
            "tag": raw,
            "kind": "generated_isolated" if sensitive_looking(name) or name == "unknown" else "generated_repo",
            "canonical": canonical,
            "domain": "isolated_unknown" if sensitive_looking(name) or name == "unknown" else "per_repo",
        }
    return {"tag": raw, "kind": "other", "canonical": raw, "domain": "unmapped"}


def canonical_tag(tag: str) -> str:
    return classify(tag)["canonical"] or tag
