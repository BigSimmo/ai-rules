"""Unified hot-reload filter switch reader (Python stdlib only, zero deps).

Reads JOSH_FILTER_SWITCHES_PATH or ~/.config/josh-filters/switches.json.
Caches by file (st_ino, st_mtime_ns, st_size) with <=2s refresh so toggles take effect
live with zero restarts. Falls back safely to DEFAULT_SWITCHES on missing or
malformed JSON.

Defaults follow the shared filter switch spec (23 Dec 2026) and match the JS
reader in ../patient-filter.mjs. Hard lines (mail_wa_health_draft_only,
outbound_secret_filter) always read True, whatever the file says. A hard line
only changes in code, with Josh's own words.
"""
from __future__ import annotations

import json
import os
import pathlib
import time
from types import MappingProxyType
from typing import Any, Mapping

DEFAULT_SWITCHES: Mapping[str, bool] = MappingProxyType({
    'paperclip_privacy_filter': False,
    'paperclip_secret_filter': False,
    'paperclip_upload_scan': False,
    'memory_auto_capture': True,
    'memory_patient_filter': True,
    'documents_cloud_privacy_gate': True,
    'documents_unlabelled_strict': False,
    'documents_colab_filter': False,
    'mail_wa_health_draft_only': True,
    'outbound_secret_filter': True,
})

HARDLINE_SWITCHES: frozenset[str] = frozenset({
    'mail_wa_health_draft_only',
    'outbound_secret_filter',
})

SWITCH_CACHE_MAX_SECONDS = 2.0

_cache: dict[str, tuple[int, int, int, float, Mapping[str, bool]]] = {}


def default_switches_path(env: Mapping[str, str] | None = None) -> pathlib.Path:
    source_env = os.environ if env is None else env
    override = str(source_env.get('JOSH_FILTER_SWITCHES_PATH', '') or '').strip()
    if override:
        return pathlib.Path(override)
    return pathlib.Path.home() / '.config' / 'josh-filters' / 'switches.json'


def clear_switches_cache() -> None:
    _cache.clear()


def normalize_switches(raw: Any) -> dict[str, bool]:
    """Known keys only, booleans only; hard lines are forced True."""
    out = dict(DEFAULT_SWITCHES)
    if isinstance(raw, dict):
        for key in DEFAULT_SWITCHES:
            val = raw.get(key)
            if isinstance(val, bool):
                out[key] = val
    for key in HARDLINE_SWITCHES:
        out[key] = True
    return out


def read_switches(
    path: pathlib.Path | str | None = None,
    *,
    fresh: bool = False,
    env: Mapping[str, str] | None = None,
) -> Mapping[str, bool]:
    """Read all filter switches with inode+mtime-based hot reload (<=2s refresh).

    Never raises: falls back to DEFAULT_SWITCHES if missing, unreadable, or malformed.
    """
    try:
        target = default_switches_path(env) if path is None else pathlib.Path(path)
    except Exception:
        return DEFAULT_SWITCHES
    key = str(target)
    now = time.monotonic()

    try:
        st = target.stat()
    except (OSError, ValueError):
        _cache.pop(key, None)
        return DEFAULT_SWITCHES

    ino = st.st_ino
    mtime_ns = st.st_mtime_ns
    size = st.st_size
    cached = _cache.get(key)
    if (
        not fresh
        and cached is not None
        and cached[0] == ino
        and cached[1] == mtime_ns
        and cached[2] == size
        and (now - cached[3]) < SWITCH_CACHE_MAX_SECONDS
    ):
        return cached[4]

    try:
        text = target.read_text(encoding='utf-8-sig')
        parsed = json.loads(text)
        switches = MappingProxyType(normalize_switches(parsed))
        _cache[key] = (ino, mtime_ns, size, now, switches)
        return switches
    except Exception:
        _cache.pop(key, None)
        return DEFAULT_SWITCHES


def is_filter_enabled(
    name: str,
    path: pathlib.Path | str | None = None,
    *,
    fresh: bool = False,
    fallback: bool = True,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return boolean state for switch `name`. A hard line is always True. Never raises."""
    if name in HARDLINE_SWITCHES:
        return True
    switches = read_switches(path, fresh=fresh, env=env)
    if name in switches:
        return bool(switches[name])
    return bool(fallback)


def is_hardline_switch(name: str) -> bool:
    return name in HARDLINE_SWITCHES
