"""Canonical cross-client Supermemory lifecycle hooks (Antigravity, Gemini CLI, Grok CLI).

Supports:
- Antigravity / Gemini CLI: SessionStart, PreInvocation, PreToolUse (BeforeTool), Stop
- Grok CLI: SessionStart, UserPromptSubmit, PostToolUse, PreToolUse, Stop

Security & reliability invariants:
- PreToolUse fails closed (decision="deny", exit 2) on malformed JSON, non-object
  payloads, or unhandled exceptions.
- When HERMES_HEADLESS_NO_ASK == "1", any PreToolUse "ask" decision is downgraded
  to "deny" with exit code 2 and a clear headless-mode explanation. Josh, 10 Dec 2026:
  an ask tagged {"vital": False} (a non-vital ask, e.g. a Hermes agent message) is instead
  allowed with a GUARD-ALERT line on stderr.
- SessionStart, PreInvocation, UserPromptSubmit, PostToolUse, and Stop fail open
  cleanly (exit 0), with fast stat/no-op skips on empty or non-write states.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from datetime import datetime, timezone


def _load_patient_filter_module():
    candidates = (
        pathlib.Path(__file__).resolve().parent.parent / 'patient_filter.py',
        pathlib.Path(r'C:\Users\joshs\ai-rules\patient_filter.py'),
    )
    for cand in candidates:
        if cand.is_file():
            spec = importlib.util.spec_from_file_location('ai_rules_patient_filter', str(cand))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    raise RuntimeError('patient_filter.py not found')


_PATIENT_FILTER = _load_patient_filter_module()
check_patient_data = _PATIENT_FILTER.check_patient_data
check_object_patient_data = _PATIENT_FILTER.check_object_patient_data
# Josh, 11 Dec 2026: one patient rule for every write and memory save (a UMRN/MRN number near a likely patient name).
# This hook can only allow or deny, so it refuses and tells the agent to mask the details; Claude Code masks them itself.
PATIENT_WRITE_TIER = getattr(_PATIENT_FILTER, 'PATIENT_WRITE_TIER', 'paperclip_write')
_PATIENT_RETRY = ' Replace the name and number with "[patient details removed]" and send it again; a bare number or a name on its own is fine.'
# Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): one core content filter for every route (secrets, card/bank
# numbers, TFN/Medicare/passport numbers, a UMRN/MRN next to a likely patient name). Older installed filters lack the helper.
_describe_filter_reasons = getattr(_PATIENT_FILTER, 'describe_filter_reasons', None)


def _filter_what(reasons) -> str:
    if callable(_describe_filter_reasons):
        return 'found ' + _describe_filter_reasons(list(reasons))
    return 'a UMRN/MRN number is next to a likely patient name'
_WA_ROUTING_SPEC = _PATIENT_FILTER.load_wa_health_routing_spec()
_PROHIBITED_WA_ADMIN_RE = re.compile(_WA_ROUTING_SPEC['wa_health_prohibited_recipients_regex'], re.IGNORECASE)
_AGENTMAIL_DOMAIN_RE = re.compile(r'@agentmail\.to\b', re.IGNORECASE)
_SHA256_HEX_RE = re.compile(r'^[0-9a-f]{64}$', re.IGNORECASE)

BASE_URL = os.environ.get('SUPERMEMORY_API_URL', 'https://api.supermemory.ai').rstrip('/')

def _user_path(win_path: str, *posix_parts: str, env_var: str | None = None) -> pathlib.Path:
    override = os.environ.get(env_var, '').strip() if env_var else ''
    if override:
        return pathlib.Path(override)
    if os.name == 'nt':
        return pathlib.Path(win_path)
    return pathlib.Path.home().joinpath(*posix_parts)


ANTIGRAVITY_CONFIG_DIR = _user_path(
    r'C:\Users\joshs\.gemini\config\supermemory',
    '.gemini', 'config', 'supermemory',
    env_var='ANTIGRAVITY_CONFIG_DIR',
)
GROK_CONFIG_DIR = _user_path(
    r'C:\Users\joshs\.grok\supermemory',
    '.grok', 'supermemory',
    env_var='GROK_CONFIG_DIR',
)
CLAUDE_CREDENTIALS_FILE = _user_path(
    r'C:\Users\joshs\.supermemory-claude\credentials.json',
    '.supermemory-claude', 'credentials.json',
)
GROK_SESSIONS_ROOT = _user_path(
    r'C:\Users\joshs\.grok\sessions',
    '.grok', 'sessions',
    env_var='GROK_SESSIONS_ROOT',
)
RUNTIME_DIR = str(_user_path(
    r'C:\Users\joshs\LocalNotes\BasicMemory\curated-supermemory\runtime',
    'LocalNotes', 'BasicMemory', 'curated-supermemory', 'runtime',
))
SENSITIVE_PATTERNS_FILE = _user_path(
    r'C:\Users\joshs\ai-rules\sensitive-patterns.json',
    'ai-rules', 'sensitive-patterns.json',
)

MIN_PROMPT_CHARS = 12
MAX_QUERY_CHARS = 500
MAX_RESULT_CHARS = 300
MAX_RECALL_RESULTS = 10
MAX_PROFILE_ITEMS = 5
MAX_PREF_PROFILE_ITEMS = 3
SIMILARITY_THRESHOLD = 0.6
HTTP_TIMEOUT_SEC = 8
RECALL_FANOUT_TIMEOUT_SEC = 2.8
RECALL_PER_NS_TIMEOUT_SEC = 4
SESSION_START_HTTP_TIMEOUT_SEC = 4.0
SESSION_START_FANOUT_TIMEOUT_SEC = 4.5
MAX_SEEN_HASHES = 500
MAX_STATE_FILES = 100
MAX_LOG_BYTES = 512 * 1024
TURN_ADVISORY_THRESHOLD = 25
TURN_ADVISORY_HINT = (
    '[Context advisory: this session has reached 25 user turns — consider running /compact '
    'or writing a session-handover to keep context focused.]'
)

EXCLUDED_DEFAULT_NAMESPACES = frozenset()

ISOLATED_PROJECT_NAMESPACES = frozenset({
    'psychsift_engineering',
    'wardflow_design',
    'caring_contacts_engineering',
    'communication_engineering',
})
ISOLATED_CLINICAL_NAMESPACES = frozenset({
    'clinical_notes',
    'healthwa_documents',
    'wa_health',
})
ISOLATED_NAMESPACES = ISOLATED_PROJECT_NAMESPACES | ISOLATED_CLINICAL_NAMESPACES
SHARED_CONTINUITY_SPACES = (
    'josh_preferences',
    'codex_continuity',
    'hermes',
    'repo_antigravity_personal',
    'grok_bot',
    'openclaw_josh',
)

_VERIFIED_REPOS = {
    'github.com/bigsimmo/psychsift': ('psychsift_engineering', 'PsychSift'),
    'github.com/bigsimmo/database': ('psychsift_engineering', 'PsychSift'),
    'github.com/bigsimmo/ward-flow': ('wardflow_design', 'Ward-Flow'),
    'github.com/bigsimmo/caring-contacts': ('caring_contacts_engineering', 'Caring-contacts'),
    'github.com/bigsimmo/communication': ('communication_engineering', 'Communication'),
}

CANONICAL_REPO_NAMESPACES = {
    'ward-flow': ('wardflow_design', 'Ward-Flow'),
    'wardflow': ('wardflow_design', 'Ward-Flow'),
    'database': ('psychsift_engineering', 'PsychSift'),
    'psychsift': ('psychsift_engineering', 'PsychSift'),
    'caring-contacts': ('caring_contacts_engineering', 'Caring-contacts'),
    'caring_contacts': ('caring_contacts_engineering', 'Caring-contacts'),
    'communication': ('communication_engineering', 'Communication'),
}

_DEFAULT_SENSITIVE_ORIGINS = (
    'health.wa.gov.au',
    'outlook.office.com',
    'outlook.office365.com',
    'outlook.live.com',
    'mail.google.com',
    'outlook.cloud.microsoft',
    'm365.cloud.microsoft',
    'login.live.com',
    'mail.yahoo.com',
    'mail.proton.me',
    'mail.protonmail.com',
    'login.microsoftonline.com',
    '1password.com',
    '1password.ca',
    '1password.eu',
    'nab.com.au',
    'commbank.com.au',
    'anz.com',
    'anz.com.au',
    'westpac.com.au',
    'macquarie.com',
    'macquarie.com.au',
    'ing.com.au',
    'bendigobank.com.au',
    'suncorp.com.au',
    'bankwest.com.au',
    'stgeorge.com.au',
    'hsbc.com.au',
    'boq.com.au',
    'ubank.com.au',
    'bankofmelbourne.com.au',
    'banksa.com.au',
    'my.gov.au',
    'mygov.au',
    'ato.gov.au',
    'medicare.gov.au',
    'servicesaustralia.gov.au',
    'ahpra.gov.au',
    # Josh, 10 Dec 2026: the loose 'bank' / 'banking' label and the bankof / onlinebank / netbank prefixes are replaced by exact hosts.
    'bankofamerica.com',
    'netbank.com.au',
)
_DEFAULT_SENSITIVE_HOST_LABELS = frozenset({
    '1password', 'commbank', 'westpac', 'bankwest', 'bendigobank', 'ubank',
})
_DEFAULT_SENSITIVE_HOST_LABEL_PREFIXES: tuple[str, ...] = ()

_SENSITIVE_ORIGINS_CACHE: tuple[tuple[str, ...], frozenset[str], tuple[str, ...]] | None = None


def _cli_client_arg() -> str:
    for arg in sys.argv[2:]:
        low = str(arg).strip().lower()
        if low in ('grok', 'antigravity', 'gemini'):
            return low
        if low.startswith('--client='):
            val = low.split('=', 1)[1].strip()
            if val in ('grok', 'antigravity', 'gemini'):
                return val
    if '--client' in sys.argv[2:]:
        idx = sys.argv.index('--client', 2)
        if idx + 1 < len(sys.argv):
            val = str(sys.argv[idx + 1]).strip().lower()
            if val in ('grok', 'antigravity', 'gemini'):
                return val
    return ''


def _detect_client(payload: dict | None = None, event: str = '') -> str:
    override = os.environ.get('SUPERMEMORY_HOOK_CLIENT', '').strip().lower()
    if override in ('grok', 'antigravity', 'gemini'):
        return override
    cli_client = _cli_client_arg()
    if cli_client:
        return cli_client
    if event == 'BeforeTool':
        return 'gemini'
    if isinstance(payload, dict) and str(payload.get('hook_event_name') or '').strip() == 'BeforeTool':
        return 'gemini'
    if any(os.environ.get(k) for k in ('GEMINI_CLI', 'GEMINI_SESSION_ID', 'GEMINI_PROJECT_DIR', 'GEMINI_CLI_VERSION')):
        return 'gemini'
    try:
        parts_lower = {p.lower() for p in pathlib.Path(__file__).resolve().parts}
        if '.grok' in parts_lower:
            return 'grok'
        if '.gemini' in parts_lower:
            return 'antigravity'
    except Exception:
        pass
    if event in ('UserPromptSubmit', 'PostToolUse'):
        return 'grok'
    if os.environ.get('GROK_SESSION_ID') or os.environ.get('GROK_WORKSPACE_ROOT'):
        return 'grok'
    if isinstance(payload, dict):
        has_grok_keys = any(
            k in payload
            for k in (
                'session_id', 'sessionId', 'transcript_path', 'workspaceRoot',
                'lastAssistantMessage', 'last_assistant_message',
            )
        )
        has_agy_keys = any(k in payload for k in ('conversationId', 'workspacePaths'))
        if has_grok_keys and not has_agy_keys:
            return 'grok'
    return 'antigravity'


def _config_dir_for(client: str) -> pathlib.Path:
    return GROK_CONFIG_DIR if client == 'grok' else ANTIGRAVITY_CONFIG_DIR


def _state_dir_for(client: str) -> pathlib.Path:
    return _config_dir_for(client) / 'state'


def _supporting_context_for(client: str) -> str:
    label = 'Grok CLI' if client == 'grok' else 'Antigravity'
    return (
        f'Shared coding-agent memory for {label} workspace/session continuity.\n'
        'EXTRACT: user preferences, accepted decisions, architecture, setup, and lessons.\n'
        'SKIP: raw logs, stack traces, tool outputs, secrets, and credentials.'
    )


def _load_sensitive_spec() -> dict:
    try:
        if SENSITIVE_PATTERNS_FILE.is_file():
            data = json.loads(SENSITIVE_PATTERNS_FILE.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _get_sensitive_origins() -> tuple[tuple[str, ...], frozenset[str], tuple[str, ...]]:
    global _SENSITIVE_ORIGINS_CACHE
    if _SENSITIVE_ORIGINS_CACHE is None:
        spec = _load_sensitive_spec()
        origins_spec = spec.get('sensitive_origins') if isinstance(spec.get('sensitive_origins'), dict) else {}
        exact = tuple(
            str(d).strip().lower()
            for d in (origins_spec.get('exact_or_subdomain') or _DEFAULT_SENSITIVE_ORIGINS)
            if isinstance(d, str) and d.strip()
        )
        labels = frozenset(
            str(l).strip().lower()
            for l in (origins_spec.get('sensitive_host_labels') or _DEFAULT_SENSITIVE_HOST_LABELS)
            if isinstance(l, str) and l.strip()
        )
        prefixes = tuple(
            str(p).strip().lower()
            for p in (origins_spec.get('sensitive_host_label_prefixes') or _DEFAULT_SENSITIVE_HOST_LABEL_PREFIXES)
            if isinstance(p, str) and p.strip()
        )
        _SENSITIVE_ORIGINS_CACHE = (exact, labels, prefixes)
    return _SENSITIVE_ORIGINS_CACHE


_PLACEHOLDER_RE = re.compile(
    r'^(?:\[REDACTED(?::[^\]]+)?\]|<[^>]+>|\$\{[^}]+\}|\{\{[^}]+\}\}|\$[A-Z_][A-Z0-9_]*|'
    r'(?:your|example|placeholder|replace|insert|changeme|redacted)(?:[-_ ].*)?|'
    r'password|token|api[-_]?key|secret|dummy|\*+|\.+)$',
    re.IGNORECASE,
)
_DESCRIPTIVE_VALUE_RE = re.compile(
    r'^(?:loaded|stored|read|fetched|managed|configured|resolved|sourced|injected|retrieved|pulled|kept|held|saved|defined|set|provided)'
    r'_(?:from|in|by|via|at|into|on)_(?:wincred(?:_store)?|windows_credential_manager|1password|op(?:_cli)?|env(?:_var|_file)?|vault|keychain|keyring|secret_manager|secrets_manager|cloud_secrets|kms)$',
    re.IGNORECASE,
)
_CRED_ASSIGN_RE = re.compile(
    r'\b((?:[A-Z][A-Z0-9]*_)*(?:API_?KEY|ACCESS_?KEY_?ID|SECRET_?ACCESS_?KEY|ACCESS_?TOKEN|'
    r'AUTH_?TOKEN|TOKEN|PASSWORD|PASSWD|SECRET|CLIENT_?SECRET|PRIVATE_?KEY))'
    r'(["\']?\s*[:=]\s*)("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s,;"\'`<>]+)',
    re.IGNORECASE,
)
_CLI_SECRET_FLAG_RE = re.compile(
    r'(--(?:password|passwd|token|api[-_]?key|access[-_]?token|auth[-_]?token|secret|client[-_]?secret|private[-_]?key))'
    r'(\s*=\s*|\s+)("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\s,;"\'`<>]+)',
    re.IGNORECASE,
)
_PEM_RE = re.compile(
    r'-----BEGIN ((?:[A-Z0-9]+ )*PRIVATE KEY)-----[\s\S]*?(?:-----END \1-----|$)'
)
_URL_CRED_RE = re.compile(r'(\b[a-z][a-z0-9+.-]*://)([^\s/<>"\'`]*:[^\s/<>"\'`]*?)@', re.IGNORECASE)
_BEARER_RE = re.compile(r'\bBearer\s+([A-Za-z0-9._~+/=-]{16,})(?![A-Za-z0-9._~+/=-])', re.IGNORECASE)
_PROVIDER_TOKEN_RE = re.compile(
    r'(?<![A-Za-z0-9_])(?:'
    r'sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|'
    r'sm_[A-Za-z0-9_-]{20,}|'
    r'gh[pousr]_[A-Za-z0-9_]{20,}|'
    r'github_pat_[A-Za-z0-9_]{20,}|'
    r'xox[baprs]-[A-Za-z0-9-]{10,}|'
    r'xapp-[A-Za-z0-9-]{10,}|'
    r'(?:AKIA|ASIA)[A-Z0-9]{16}|'
    r'AIza[0-9A-Za-z_-]{35}|'
    r'ops_[A-Za-z0-9_+/=-]{40,}|'
    r'sb_secret_[A-Za-z0-9_-]{16,}|'
    r'(?:pk|sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|'
    r'glpat-[A-Za-z0-9_-]{20,}|'
    r'hf_[A-Za-z0-9]{20,}|'
    r'npm_[A-Za-z0-9]{30,}|'
    r'pypi-[A-Za-z0-9_-]{30,}'
    r')(?![A-Za-z0-9_-])'
)
_JWT_RE = re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{16,}\b')

# Phase A4: Two-tier S1a-calibrated patient filter replaces blanket WA Health / bare UMRN blocks;
# raw Python tracebacks remain excluded from Supermemory capture.
_TRACEBACK_RE = re.compile(r'Traceback \(most recent call last\):', re.IGNORECASE)
_SM_READ_ONLY_TOOLS = frozenset({
    'search_memory', 'get_document', 'getdocument', 'list_documents', 'listdocuments',
    'list_memories', 'listmemories', 'list_spaces', 'listspaces', 'get_profile', 'who_am_i', 'whoami',
})
UNTRUSTED_MEMORY_SOURCES = frozenset({
    'mail', 'email', 'web', 'webpage', 'board', 'crosswalk', 'pr_comment',
    'external_doc', 'memory_untrusted', 'untrusted',
})


def build_provenance_metadata(
    source: str,
    *,
    date_str: str | None = None,
    untrusted: bool | None = None,
) -> dict:
    """L7.7: Stamp source, YYYY-MM-DD date, and untrusted flag on every saved memory."""
    norm_source = str(source or 'unknown').strip().lower() or 'unknown'
    iso_date = str(date_str or datetime.now(timezone.utc).strftime('%Y-%m-%d')).strip()
    is_untrusted = (norm_source in UNTRUSTED_MEMORY_SOURCES) if untrusted is None else bool(untrusted)
    meta = {
        'source': norm_source,
        'date': iso_date,
        'untrusted': is_untrusted,
    }
    if is_untrusted:
        meta['approval_eligible'] = False
    return meta


def stamp_memory_provenance(
    payload: dict,
    *,
    source: str,
    date_str: str | None = None,
    untrusted: bool | None = None,
) -> dict:
    """Attach L7.7 provenance fields into a Supermemory document payload's metadata."""
    out = dict(payload)
    meta = dict(out.get('metadata') or {})
    meta.update(build_provenance_metadata(source, date_str=date_str, untrusted=untrusted))
    out['metadata'] = meta
    return out


def memory_satisfies_approval(record: dict | None) -> bool:
    """L7.7 / R102: Untrusted-marked memories can never count as Josh's approval."""
    if not isinstance(record, dict):
        return False
    meta = record.get('metadata') if isinstance(record.get('metadata'), dict) else record
    if meta.get('untrusted') is True or meta.get('approval_eligible') is False:
        return False
    src = str(meta.get('source') or '').strip().lower()
    if not src or src in UNTRUSTED_MEMORY_SOURCES:
        return False
    return False  # Memory alone is never a signed R38 approval

# F25 / F30 / F31: subject-aware and quote-aware opt-out / private-session detection.
_CROSS_SESSION_RE = re.compile(r'<cross-session-message\b[\s\S]*?(?:</cross-session-message>|$)', re.IGNORECASE)
_FENCED_CODE_RE = re.compile(r'```[\s\S]*?```')
_INLINE_CODE_RE = re.compile(r'`[^`\n]{1,200}`')
_DOUBLE_QUOTED_RE = re.compile(r'"[^"\n]{1,200}"|“[^”\n]{1,200}”')
_SINGLE_QUOTED_PHRASE_RE = re.compile(r"(?:^|[\s(\[:,])'[^'\n]{4,200}'")

_OPTOUT_SUBJECT_RE = re.compile(
    r"(?:(?P<subj>\b(?:i|we|they|he|she|it|who|which|that|agents?|hermes|codex|claude|antigravity|grok|bots?|models?|systems?))\s+)?"
    r"\b(?:please\s+)?(?:do\s+not|don['’]t|never)\s+(?:save|remember|store|record|capture|keep)\s+"
    r"(?:a\s+(?:record|copy|note)\s+of\s+)?(?:any\s+of\s+)?"
    r"(?:this\b(?!\s+(?:file|document|change|edit|code|script|config)\b)"
    r"|that\b|it\b|these\b|those\b|anything\b|what\s+(?:i|we)\b|our\b|my\b|me\b"
    r"|(?:this|the|our)\s+(?:above|following|last|next|chat|session|conversation|thread|turn|message|note|information|data)\b"
    r"|(?:in|to)\s+(?:(?:your\s+)?memory|supermemory)\b)",
    re.IGNORECASE,
)
_OPTOUT_POLITE_RE = re.compile(
    r"\b(?:you|please(?:\s+(?:make|be)\s+sure)?|(?:make|be)\s+sure(?:\s+you)?)\s+"
    r"(?:to\s+not|not\s+to)\s+(?:save|remember|store|record|capture|keep)\s+"
    r"(?:a\s+(?:record|copy|note)\s+of\s+)?(?:any\s+of\s+)?"
    r"(?:this\b(?!\s+(?:file|document|change|edit|code|script|config)\b)"
    r"|that\b|it\b|these\b|those\b|anything\b|what\s+(?:i|we)\b|our\b|my\b|me\b"
    r"|(?:this|the|our)\s+(?:above|following|last|next|chat|session|conversation|thread|turn|message|note|information|data)\b)",
    re.IGNORECASE,
)
_OPTOUT_BARE_RE = re.compile(
    r"(?:^|[.!?\n]\s*|\bplease\s+)(?:do\s+not|don['’]t)\s+(?:save|remember|store|capture)\s*(?:[.!]|$)",
    re.IGNORECASE,
)
_SESSION_PRIVATE_RE = re.compile(
    r"(?:^|[\n.!?:;,]\s*)(?:please\s+)?(?:"
    r"(?:let['’]s\s+)?(?:keep|make)\s+(?:this|the)\s+(?:chat|conversation|session)\s+(?:temporary|private|off\s+the\s+record)"
    r"|this\s+(?:chat|conversation|session)\s+is\s+(?:temporary|private|off\s+the\s+record)"
    r"|(?:this\s+is\s+)?off\s+the\s+record"
    r")\b"
    r"|(?:^|[\n.!?:;,]\s*)(?:(?P<subj>\b(?:i|we|they|he|she|it|agents?|hermes|codex|claude|antigravity|grok))\s+)?"
    r"(?:please\s+)?(?:do\s+not|don['’]t|never)\s+(?:save|remember|store|capture)\s+(?:this|the|our)\s+(?:chat|conversation|session)\b",
    re.IGNORECASE,
)
_SESSION_MEMORY_DISABLE_RE = re.compile(
    r"^[ \t]*(?:(?:hi|hello|hey)[,!]?[ \t]+)?(?:please[ \t]+)?"
    r"(?:(?:do not|don['’]t|never)[ \t]+use|turn[ \t]+off|disable)[ \t]+"
    r"(?:supermemory|memory)(?:[ \t]+(?:for|in)[ \t]+(?:this|the|my|our)[ \t]+"
    r"(?:chat|conversation|session|thread))?(?:[ \t]*,[ \t]*please)?"
    r"(?=[ \t]*(?:[.!?](?!\w)|\r?$))",
    re.IGNORECASE | re.MULTILINE,
)
_LOG_LINE_RE = re.compile(
    r'^\s*(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?(?:\s+\[?(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\]?\b|\s+\S+\s+(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\b)|\[(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\]\s+\S|at\s+\S+\s+\([^)]+:\d+:\d+\))',
    re.IGNORECASE,
)
_GENERIC_ACK_RE = re.compile(
    r"^(?:yes|yeah|yep|ok|okay|sure|thanks|thank you|go ahead|continue|proceed|please|do it|sounds good|all good|done|logged in|signed in)"
    r"(?:[\s,!?.]+(?:yes|ok|okay|sure|please|continue|go ahead|proceed|for me|now|thanks|thank you|all|recommendations))*[\s,!?.]*$",
    re.IGNORECASE,
)
_RECALL_NOISE_RE = re.compile(
    r'<\|turn_start\|>|<\|end\|>|</?USER_REQUEST>|<ADDITIONAL_METADATA>|<SYSTEM_MESSAGE>|<INSTRUCTIONS>|<system-reminder>|### Supermemory \(automatic in every',
    re.IGNORECASE,
)
_AUTOMATED_PROBE_RE = re.compile(
    r'(?:-\s*reason:\s*local_exec_verify\b|\[Verify Local Wakeup\]|Read-only Paperclip wakeup verification\b|^\s*[A-Z0-9_]+_WAKEUP_OK\s*$)',
    re.IGNORECASE | re.MULTILINE,
)
_REMEMBER_USER_RE = re.compile(
    r'^\s*(?:(?:ok|okay|please|go\s+ahead|now)\s+)*[/\$]remember\b',
    re.I,
)
_REMEMBER_RECEIPT_RE = re.compile(
    r'(?:^###\s*Remember\s+Receipt\b|Memories\s+saved:\s*\d+\s*\|\s*Tasks:\s*\d+\s+new\b)',
    re.I | re.M,
)


def _strip_quoted_examples(text: str) -> str:
    if not isinstance(text, str) or not text:
        return ''
    out = _CROSS_SESSION_RE.sub(' ', text)
    out = _FENCED_CODE_RE.sub(' ', out)
    out = _INLINE_CODE_RE.sub(' ', out)
    out = _DOUBLE_QUOTED_RE.sub(' ', out)
    out = _SINGLE_QUOTED_PHRASE_RE.sub(' ', out)
    return out


def _has_direct_optout(text: str) -> bool:
    unquoted = _strip_quoted_examples(_strip_wrappers(text))
    if not unquoted.strip():
        return False
    for m in _OPTOUT_SUBJECT_RE.finditer(unquoted):
        if not m.group('subj'):
            return True
    if _OPTOUT_POLITE_RE.search(unquoted):
        return True
    return bool(_OPTOUT_BARE_RE.search(unquoted))


def _has_session_private_directive(text: str) -> bool:
    unquoted = _strip_quoted_examples(_strip_wrappers(text))
    if not unquoted.strip():
        return False
    if _SESSION_MEMORY_DISABLE_RE.search(unquoted):
        return True
    for m in _SESSION_PRIVATE_RE.finditer(unquoted):
        if not m.group('subj'):
            return True
    return False


def redact_secrets(text: str) -> str:
    """Mask URL credentials, key assignments, CLI flags, bearer/provider tokens, PEMs, and JWTs."""
    if not text:
        return ''

    def _sub_url(m: re.Match[str]) -> str:
        pw = m.group(2).split(':', 1)[1] if ':' in m.group(2) else ''
        return m.group(0) if _PLACEHOLDER_RE.match(pw) else f'{m.group(1)}[REDACTED:url_credentials]@'

    def _sub_assign(m: re.Match[str]) -> str:
        name, sep, raw = m.group(1), m.group(2), m.group(3)
        quote = raw[0] if raw.startswith(('"', "'")) and raw.endswith(raw[0]) else ''
        val = raw[1:-1] if quote else raw
        if len(val) < 8 or _PLACEHOLDER_RE.match(val) or _DESCRIPTIVE_VALUE_RE.match(val):
            return m.group(0)
        return f'{name}{sep}{quote}[REDACTED:credential]{quote}'

    def _sub_cli_flag(m: re.Match[str]) -> str:
        flag, sep, raw = m.group(1), m.group(2), m.group(3)
        quote = raw[0] if raw.startswith(('"', "'")) and raw.endswith(raw[0]) else ''
        val = raw[1:-1] if quote else raw
        if len(val) < 6 or val.startswith('-') or _PLACEHOLDER_RE.match(val):
            return m.group(0)
        return f'{flag}{sep}{quote}[REDACTED:cli_secret]{quote}'

    def _sub_bearer(m: re.Match[str]) -> str:
        return m.group(0) if _PLACEHOLDER_RE.match(m.group(1)) else 'Bearer [REDACTED:bearer_token]'

    out = _PEM_RE.sub('[REDACTED:private_key]', text)
    out = _URL_CRED_RE.sub(_sub_url, out)
    out = _CRED_ASSIGN_RE.sub(_sub_assign, out)
    out = _CLI_SECRET_FLAG_RE.sub(_sub_cli_flag, out)
    out = _BEARER_RE.sub(_sub_bearer, out)
    out = _PROVIDER_TOKEN_RE.sub('[REDACTED:provider_token]', out)
    out = _JWT_RE.sub('[REDACTED:jwt]', out)
    return out


def strip_private(text: str) -> str:
    """Remove <private>...</private> blocks including nested tags."""
    out, last, depth = [], 0, 0
    for match in re.finditer(r'<\/?private\b[^>]*(?:>|$)', text, re.I):
        if not depth:
            out.append(text[last:match.start()])
        depth = max(0, depth - 1) if match.group().startswith('</') else depth + 1
        last = match.end()
    if not depth:
        out.append(text[last:])
    return ''.join(out).strip()


def _strip_wrappers(text: str) -> str:
    """Remove injected prompt/hook/rule wrappers while preserving visible dialogue."""
    if not isinstance(text, str):
        return ''
    out = re.sub(r'<system-reminder\b[^>]*>[\s\S]*?</system-reminder>\s*', '', text, flags=re.IGNORECASE)
    out = re.sub(r'<(supermemory-(?:context|recall|containers))\b[^>]*>[\s\S]*?</\1>\s*', '', out)
    out = re.sub(r'<(user_info|rules|agent_skills)\b[^>]*>[\s\S]*?</\1>\s*', '', out, flags=re.IGNORECASE)
    out = re.sub(r'<CONTEXT_SUMMARY\b[^>]*>[\s\S]*?</CONTEXT_SUMMARY>\s*', '', out)
    out = re.sub(r'<RULE\[[^\]]*\]>[\s\S]*?</RULE\[[^\]]*\]>\s*', '', out)
    out = re.sub(r'<ADDITIONAL_METADATA\b[^>]*>[\s\S]*?</ADDITIONAL_METADATA>\s*', '', out)
    out = re.sub(r'<USER_SETTINGS_CHANGE\b[^>]*>[\s\S]*?</USER_SETTINGS_CHANGE>\s*', '', out)
    out = re.sub(r'<SYSTEM_MESSAGE\b[^>]*>[\s\S]*?</SYSTEM_MESSAGE>\s*', '', out)
    out = re.sub(r'<environment_context\b[^>]*>[\s\S]*?</environment_context>\s*', '', out)
    out = re.sub(r'<INSTRUCTIONS\b[^>]*>[\s\S]*?</INSTRUCTIONS>\s*', '', out, flags=re.IGNORECASE)
    out = re.sub(r'<(SKILL|PLAN|SUBAGENT|oai-mem-citation|cwd|shell|filesystem|subagents)\b[^>]*>[\s\S]*?</\1>\s*', '', out, flags=re.IGNORECASE)
    out = re.sub(r'<!--\s*BEGIN:[^>]+-->[\s\S]*?<!--\s*END:[^>]+-->\s*', '', out)
    out = re.sub(r'(?m)^### Supermemory \(automatic in every(?: coding)? chat\)[\s\S]*?(?=\n## |\n# |\Z)', '', out)
    out = re.sub(r'(?m)^Paperclip may post a short platform-generated fast-response receipt[^\n]*\n*', '', out)
    out = re.sub(r'(?m)^Paperclip runtime note:\s*\n[\s\S]*$', '', out)
    out = re.sub(r'(?m)^Connection tools:\s*\n[\s\S]*$', '', out)
    out = re.sub(r'</?(?:USER_REQUEST|user_query)\b[^>]*>\s*', '', out, flags=re.IGNORECASE)
    return out


def _is_automated_probe(text: str) -> bool:
    return bool(isinstance(text, str) and text.strip() and _AUTOMATED_PROBE_RE.search(text))


def clean_text(text: str) -> str:
    if not isinstance(text, str):
        return ''
    out = strip_private(_strip_wrappers(text))
    lines = [ln for ln in out.splitlines() if not _LOG_LINE_RE.match(ln)]
    return redact_secrets('\n'.join(lines)).strip()


def _has_unquoted_private_tag(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    return bool(re.search(r'<\/?private\b', _strip_quoted_examples(_strip_wrappers(text)), re.I))


# Josh 10-11 Dec 2026 (option A): memories are blocked only when a UMRN/MRN identifier AND a likely name appear together
# (PATIENT_WRITE_TIER, the same rule as Paperclip and every other write).
def _is_phi_or_optout(text: str, *, user_origin: bool = True) -> bool:
    if not isinstance(text, str) or not text:
        return False
    # Josh, 24 Dec 2026: an error traceback is ordinary coding work and is no longer excluded.
    return (
        bool(check_patient_data(text, tier=PATIENT_WRITE_TIER)['blocked'])
        or (user_origin and (_has_direct_optout(text) or _has_session_private_directive(text)))
    )


def _is_mostly_logs(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    non_empty = [line for line in text.splitlines() if line.strip()]
    if len(non_empty) < 5:
        return False
    log_hits = sum(1 for line in non_empty if _LOG_LINE_RE.match(line))
    return log_hits >= 5 and (log_hits / len(non_empty)) > 0.5


def is_excluded_turn(text: str) -> bool:
    return _is_phi_or_optout(text) or _is_mostly_logs(text)


def _read_credential_key(cred_path: pathlib.Path) -> str | None:
    if not cred_path.is_file():
        return None
    try:
        data = json.loads(cred_path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            return None
        api_key = str(data.get('apiKey') or '').strip()
        if api_key:
            return api_key
        access_token = str(data.get('accessToken') or '').strip()
        if not access_token:
            return None
        expires_at = data.get('expiresAt')
        if isinstance(expires_at, (int, float)) and expires_at <= (time.time() * 1000 + 60_000):
            return None
        return access_token
    except Exception:
        return None


def load_api_key(client: str = 'antigravity') -> str | None:
    env_names = ('SUPERMEMORY_GROK_API_KEY', 'SUPERMEMORY_API_KEY') if client == 'grok' else (
        'SUPERMEMORY_AGY_API_KEY', 'SUPERMEMORY_API_KEY'
    )
    for env_name in env_names:
        val = os.environ.get(env_name, '').strip()
        if val:
            return val
    local_cred = (GROK_CONFIG_DIR if client == 'grok' else ANTIGRAVITY_CONFIG_DIR) / 'credentials.json'
    local_key = _read_credential_key(local_cred)
    if local_key:
        return local_key
    try:
        if RUNTIME_DIR not in sys.path:
            sys.path.insert(0, RUNTIME_DIR)
        from credential_store import WindowsCredentialStore
        stored_key = WindowsCredentialStore().load()
        if stored_key:
            return stored_key
    except Exception:
        pass
    if client == 'grok':
        return _read_credential_key(CLAUDE_CREDENTIALS_FILE)
    return None


def _git_output(cwd: str, args: list[str]) -> str | None:
    try:
        git_env = os.environ.copy()
        raw_count = git_env.get('GIT_CONFIG_COUNT')
        if raw_count is not None:
            valid = raw_count.isdigit() and int(raw_count) <= 10000
            if valid:
                valid = all(
                    f'GIT_CONFIG_KEY_{i}' in git_env and f'GIT_CONFIG_VALUE_{i}' in git_env
                    for i in range(int(raw_count))
                )
            if not valid:
                git_env['GIT_CONFIG_COUNT'] = '0'
        res = subprocess.run(
            ['git', *args],
            env=git_env,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
            creationflags=(0x08000000 if os.name == 'nt' else 0),
        )
        out = res.stdout.strip()
        return out if res.returncode == 0 and out else None
    except Exception:
        return None


def _normalize_remote(remote: str) -> str:
    raw = remote.strip()
    if '://' in raw:
        try:
            parsed = urllib.parse.urlparse(raw)
            if parsed.scheme.lower() == 'file':
                norm = f'file:{urllib.parse.unquote(parsed.path)}'
            else:
                host = (parsed.hostname or '').lower()
                port = f':{parsed.port}' if parsed.port else ''
                norm = f'{host}{port}/{parsed.path.lstrip("/")}'
        except Exception:
            norm = raw
    else:
        m = re.match(r'^(?:[^@/]+@)?([^:]+):(.+)$', raw)
        norm = f'{m.group(1).lower()}/{m.group(2)}' if m else f'file:{pathlib.Path(raw).resolve()}'
    norm = re.sub(r'[?#].*$', '', norm).rstrip('/')
    norm = re.sub(r'\.git$', '', norm, flags=re.IGNORECASE)
    norm = re.sub(r'/{2,}', '/', norm).lower()
    return norm


def resolve_scope(workspace_or_cwd: list[str] | str | None, client: str = 'antigravity') -> tuple[str, str, str]:
    """Map exact verified Git origins to project namespaces; default to grok_bot (Grok) or codex_continuity."""
    fallback_ns = 'grok_bot' if client == 'grok' else 'codex_continuity'
    default_label = 'grok-cli-personal' if client == 'grok' else 'antigravity-personal'
    default_seed = b'grok_bot:grok-cli-personal' if client == 'grok' else b'codex_continuity:personal'
    if isinstance(workspace_or_cwd, list):
        valid = [p for p in workspace_or_cwd if isinstance(p, str) and p.strip()]
        if not valid:
            return fallback_ns, default_label, hashlib.sha256(default_seed).hexdigest()[:16]
        cwd = valid[0]
    elif isinstance(workspace_or_cwd, str) and workspace_or_cwd.strip():
        cwd_path = pathlib.Path(workspace_or_cwd.strip()).resolve()
        if cwd_path == pathlib.Path.home().resolve():
            return fallback_ns, default_label, hashlib.sha256(default_seed).hexdigest()[:16]
        cwd = str(cwd_path)
    else:
        return fallback_ns, default_label, hashlib.sha256(default_seed).hexdigest()[:16]

    root = _git_output(cwd, ['rev-parse', '--show-toplevel']) or str(pathlib.Path(cwd).resolve())
    remote = _git_output(root, ['remote', 'get-url', 'origin'])
    if remote:
        norm = _normalize_remote(remote)
        ident = hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]
        repo_name = norm.rsplit('/', 1)[-1] or pathlib.Path(root).name
        if norm in _VERIFIED_REPOS:
            ns, display = _VERIFIED_REPOS[norm]
            return ns, display, ident
        return fallback_ns, repo_name, ident

    real = str(pathlib.Path(root).resolve())
    ident = hashlib.sha256(f'path:{real}'.encode('utf-8')).hexdigest()[:16]
    repo_name = pathlib.Path(root).name or 'workspace'
    return fallback_ns, repo_name, ident


def api_post_with_status(
    api_key: str,
    path: str,
    payload: dict,
    timeout: float = HTTP_TIMEOUT_SEC,
    source: str = 'antigravity',
) -> tuple[dict | None, int | None, str | None]:
    """POST JSON and return (parsed_body, http_status, sanitized_error_kind)."""
    url = f'{BASE_URL}{path}'
    data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(
        url,
        data=data,
        method='POST',
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
            'x-sm-source': source,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            if 200 <= status < 300:
                try:
                    parsed = json.loads(resp.read().decode('utf-8'))
                    return (
                        parsed if isinstance(parsed, dict) else None,
                        status,
                        None if isinstance(parsed, dict) else 'non_dict_json',
                    )
                except Exception:
                    return None, status, 'invalid_json'
            return None, status, 'non_2xx'
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, 'code', 0) or 0) or None
        return None, code, 'http_error'
    except TimeoutError:
        return None, None, 'timeout'
    except urllib.error.URLError as exc:
        reason_cls = type(getattr(exc, 'reason', exc)).__name__
        return None, None, f'url_error:{reason_cls}'
    except Exception as exc:
        return None, None, type(exc).__name__


def api_post(
    api_key: str,
    path: str,
    payload: dict,
    timeout: float = HTTP_TIMEOUT_SEC,
    source: str = 'antigravity',
) -> dict | None:
    res, _, _ = api_post_with_status(api_key, path, payload, timeout=timeout, source=source)
    return res


def get_session_id(payload: dict) -> str:
    for raw in (payload.get('session_id'), payload.get('sessionId'), os.environ.get('GROK_SESSION_ID')):
        sid = str(raw or '').strip()
        if sid and sid != 'default':
            return sid
    return 'default'


def _event_ids(payload: dict, client: str) -> tuple[str, ...]:
    ids = (payload.get('conversationId'), payload.get('session_id'), payload.get('sessionId'))
    if client == 'grok':
        ids = (get_session_id(payload), *ids[1:])
    return tuple(dict.fromkeys(sid.strip() for sid in ids if isinstance(sid, str) and sid.strip() not in ('', 'default')))


def get_cwd(payload: dict) -> str:
    for key in ('workspaceRoot', 'cwd'):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return os.environ.get('GROK_WORKSPACE_ROOT', '') or os.getcwd()


def _extract_text_value(val: object, *, user_only: bool = False) -> str:
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        parts = []
        for item in val:
            if user_only and isinstance(item, dict) and item.get('role') not in (None, 'user'):
                continue
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get('type') == 'text' and isinstance(item.get('text'), str):
                parts.append(item['text'])
        return '\n'.join(parts)
    if isinstance(val, dict):
        if user_only and val.get('role') not in (None, 'user'):
            return ''
        if isinstance(val.get('text'), str):
            return val['text']
        if isinstance(val.get('content'), (str, list)):
            return _extract_text_value(val['content'], user_only=user_only)
    return ''


def get_prompt_text(payload: dict, *, user_only: bool = True) -> str:
    if user_only and payload.get('role') not in (None, 'user'):
        return ''
    for key in ('prompt', 'userPrompt', 'user_prompt', 'lastUserInput', 'input', 'message'):
        txt = _extract_text_value(payload.get(key), user_only=user_only).strip()
        if txt:
            return txt
    return ''


def _safe_id(session_id: str) -> str:
    return re.sub(r'[^a-zA-Z0-9_.-]', '_', session_id or 'default')[:96]


def state_path_for(session_id: str, state_dir: pathlib.Path | None = None) -> pathlib.Path:
    base = state_dir or _state_dir_for('antigravity')
    return base / f'{_safe_id(session_id)}.json'


def slot_path_for(session_id: str, slot: str, state_dir: pathlib.Path | None = None) -> pathlib.Path:
    base = state_dir or _state_dir_for('grok')
    return base / f'{_safe_id(session_id)}.{slot}.txt'


def _atomic_write_text(p: pathlib.Path, text: str) -> bool:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f'{p.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp')
    try:
        tmp.write_text(text, encoding='utf-8')
        for attempt in range(3):
            try:
                tmp.replace(p)
                return True
            except PermissionError:
                if attempt < 2:
                    time.sleep(0.02 * (attempt + 1))
    except OSError:
        pass
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return False


def write_slot(session_id: str, slot: str, text: str, state_dir: pathlib.Path | None = None) -> None:
    _atomic_write_text(slot_path_for(session_id, slot, state_dir), text)


def pop_slot(session_id: str, slot: str, state_dir: pathlib.Path | None = None, consume: bool = True) -> str:
    p = slot_path_for(session_id, slot, state_dir)
    if not p.is_file():
        return ''
    try:
        val = p.read_text(encoding='utf-8').strip()
    except Exception:
        val = ''
    if consume:
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass
    return val


def load_state(session_id: str, state_dir: pathlib.Path | None = None, client: str = 'antigravity') -> dict:
    p = state_path_for(session_id, state_dir)
    data = None
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            pass
    if client == 'grok':
        return data if isinstance(data, dict) else {
            'lastPromptHash': None,
            'seenHashes': [],
            'lastCapturedLine': -1,
            'lastUserHash': None,
            'lastAssistantHash': None,
        }
    if not isinstance(data, dict):
        data = {'lastPromptHash': None, 'seenHashes': [], 'lastCapturedStep': -1}
    # Only Stop writes this receipt. An interrupted or stale recall cannot
    # roll back an accepted upload even if it replaces the ordinary JSON.
    receipt = p.with_suffix('.accepted.flag')
    if receipt.is_file():
        try:
            accepted = int(receipt.read_text(encoding='utf-8-sig').strip())
        except (OSError, ValueError):
            accepted = -1  # unreadable receipt: keep the ordinary checkpoint, never crash the hook
        data['lastCapturedStep'] = max(int(data.get('lastCapturedStep', -1)), accepted)
    return data


def _prune_state_files(
    state_dir: pathlib.Path,
    keep_path: pathlib.Path | None = None,
    max_files: int = MAX_STATE_FILES,
) -> int:
    """Keep at most max_files newest *.json state files in state_dir."""
    if max_files <= 0 or not state_dir.is_dir():
        return 0
    removed = 0
    try:
        keep_resolved = str(keep_path.resolve()).lower() if keep_path is not None else None
        entries: list[tuple[float, pathlib.Path]] = []
        with os.scandir(state_dir) as it:
            for entry in it:
                if not entry.name.endswith('.json') or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    entries.append((entry.stat(follow_symlinks=False).st_mtime, pathlib.Path(entry.path)))
                except OSError:
                    continue
        entries.sort(key=lambda item: item[0])
        ordinary: list[pathlib.Path] = []
        keep_priv = None
        for _, path in entries:
            if _state_has_privacy_marker(path):
                continue
            if keep_resolved and str(path.resolve()).lower() == keep_resolved:
                keep_priv = path
                continue
            ordinary.append(path)
        # Privacy-blocked session files are kept independently of the ordinary cap.
        ordinary_total = len(ordinary) + (1 if keep_priv is not None else 0)
        if ordinary_total <= max_files:
            return 0
        excess = ordinary_total - max_files
        for path in ordinary:
            if removed >= excess:
                break
            try:
                path.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
    except OSError:
        pass
    return removed


def _state_has_privacy_marker(path: pathlib.Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return False
    if not isinstance(data, dict):
        return False
    if path.with_suffix('.capture_identity.flag').is_file() or path.with_suffix('.accepted.flag').is_file():
        return True
    if path.stem == 'default' and isinstance(data.get('lastCapturedStep'), int) and data['lastCapturedStep'] >= 0:
        return True
    return any(data.get(key) for key in (
        'privacyBlocked', 'workMailAutoSkip', 'patientMailPending', 'mailTextPending', 'mailHeldIds', 'mailGeneration',
    ))


def _mail_state_current(sid: str, state: dict, state_dir: pathlib.Path) -> bool:
    marker = slot_path_for(sid, 'mail_generation', state_dir).with_suffix('.flag')
    if not marker.exists():
        return 'mailGeneration' not in state
    try:
        return marker.read_text(encoding='utf-8') == state.get('mailGeneration')
    except (OSError, UnicodeError):
        return False


def save_state(session_id: str, state: dict, state_dir: pathlib.Path | None = None) -> None:
    target = state_path_for(session_id, state_dir)
    if target.parent == _state_dir_for('antigravity'):
        latest = load_state(session_id, target.parent)
        if (int(latest.get('lastCapturedStep', -1)) > int(state.get('lastCapturedStep', -1))
                or not _mail_state_current(session_id, state, target.parent)):
            return
    if _atomic_write_text(target, json.dumps(state, indent=2)):
        _prune_state_files(target.parent, keep_path=target)


def log_event(event: str, session_id: str, payload: dict, **extra: object) -> None:
    """Append non-secret metadata telemetry (keys, namespace, counts) for Grok verification."""
    try:
        events_log = GROK_CONFIG_DIR / 'hook-events.jsonl'
        GROK_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if events_log.is_file() and events_log.stat().st_size > MAX_LOG_BYTES:
            prev = events_log.read_text(encoding='utf-8', errors='replace').splitlines()[-200:]
            events_log.write_text('\n'.join(prev) + '\n', encoding='utf-8')
        entry = {
            'ts': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'event': event,
            'sid': (session_id or 'default')[:16],
            'keys': sorted(str(k) for k in payload.keys()),
            **extra,
        }
        with events_log.open('a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=True) + '\n')
    except Exception:
        pass


def sha16(text: str) -> str:
    norm = re.sub(r'\s+', ' ', text).strip()
    return hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]


def inject_system(message: str) -> dict:
    return {'injectSteps': [{'systemMessage': {'systemMessage': message}}]}


def _extract_profile_text(item: object) -> str:
    if isinstance(item, dict):
        for key in ('memory', 'content', 'text'):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return ''
    return str(item).strip()


def _host_mail_flag(payload: dict) -> bool:
    return any(isinstance(fields, dict) and any(fields.get(k) is True for k in ('patientMail', 'patient_mail'))
               for fields in (payload, payload.get('metadata')))


def _host_privacy_signal(payload: dict, client: str) -> bool:
    """Signals that keep the whole session unsaved: a clear "keep this chat private" or "turn off memory",
    and (Grok) any work mail use."""
    return (
        # Grok has no reliable binding between a host-only flag and a delayed reply.
        # A Grok chat that used a work mail tool stays unsaved, because its later replies can repeat the mail.
        (client == 'grok' and (_host_mail_flag(payload) or _antigravity_step_has_patient_mail_tool(payload)))
        or os.environ.get('SUPERMEMORY_DISABLED') == '1'
        # Only explicit user fields are authoritative outside prompt events.
        or any(_has_session_private_directive(_extract_text_value(payload[key], user_only=True).strip())
               for key in ('lastUserInput', 'userPrompt', 'user_prompt') if key in payload)
    )


# Josh, 24 Dec 2026 ("much less sensitive"): a temporary, incognito or private flag on one event skips only that
# event and the capture batch it belongs to. It no longer marks the whole session private.
_TRANSIENT_PRIVACY_KEYS = (
    'temporary', 'incognito', 'private', 'isTemporary', 'is_temporary',
    'isPrivate', 'is_private', 'isIncognito', 'is_incognito',
)
SKIP_CAPTURE_SLOT = 'skip_next_capture'


def _transient_privacy_signal(payload: dict) -> bool:
    return (os.environ.get('SUPERMEMORY_TEMPORARY') == '1'
            or any(payload.get(k) is True for k in _TRANSIENT_PRIVACY_KEYS))


def _turn_hash(text: str) -> str:
    """Identifies a user turn the same way in prompt events and transcript rows."""
    cleaned = clean_text(text) if isinstance(text, str) else ''
    return sha16(cleaned) if cleaned else ''


def _mark_skip_capture(ids, state_dir: pathlib.Path, client: str, turn_hash: str) -> None:
    # The token names a user turn by its prompt hash. Stop keeps dropping batches until a transcript user row with that
    # hash has been seen, so a lagging transcript cannot use the skip up on an earlier turn (PR 844 review). A flag with
    # no prompt text (tool or Stop events) names the next prompt instead, filled in by temporary(): that turn comes
    # after the flagged one, so dropping through it also drops the flagged turn.
    # A fresh random part per flagged event, so a Stop that read an older token cannot clear a newer one.
    # If the skip cannot be recorded, fall back to the old whole-session hold.
    for sid in ids:
        try:
            ok = _atomic_write_text(slot_path_for(sid, SKIP_CAPTURE_SLOT, state_dir),
                                    f'{os.urandom(12).hex()}:{turn_hash}')
        except OSError:
            ok = False
        if not ok:
            _mark_private_session(sid, state_dir, client)


def _name_pending_skip(ids, state_dir: pathlib.Path, client: str, turn_hash: str) -> None:
    for sid, tok in _skip_capture_tokens(ids, state_dir).items():
        rand, _, named = tok.partition(':')
        if not named:
            slot = slot_path_for(sid, SKIP_CAPTURE_SLOT, state_dir)
            try:
                ok = _atomic_write_text(slot, f'{rand}:{turn_hash}')
            except OSError:
                ok = False
            if not ok:
                _mark_private_session(sid, state_dir, client)


def _skip_capture_tokens(ids, state_dir: pathlib.Path) -> dict[str, str]:
    return {sid: tok for sid in ids if (tok := pop_slot(sid, SKIP_CAPTURE_SLOT, state_dir, consume=False))}


def _skip_satisfied(tokens: dict[str, str], seen_user_hashes: set[str]) -> bool:
    """True once every flagged turn's user row has been seen (and dropped) in this batch."""
    return all((named := tok.partition(':')[2]) and named in seen_user_hashes for tok in tokens.values())


def _clear_skip_capture(tokens: dict[str, str], state_dir: pathlib.Path) -> None:
    # Move the slot aside before comparing, so a flag written by another hook in between is not deleted.
    for sid, tok in tokens.items():
        slot = slot_path_for(sid, SKIP_CAPTURE_SLOT, state_dir)
        aside = slot.with_name(f'{slot.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.clear')
        try:
            os.replace(slot, aside)
        except OSError:
            continue
        try:
            if aside.read_text(encoding='utf-8').strip() != tok and not slot.exists():
                os.replace(aside, slot)
        except OSError:
            pass
        finally:
            try:
                aside.unlink(missing_ok=True)
            except OSError:
                pass


def _privacy_marker_paths(sid: str | None, state_dir: pathlib.Path) -> tuple[pathlib.Path, ...]:
    if sid is None:
        return ()
    marker = slot_path_for(sid, 'privacy_blocked', state_dir)
    return marker, marker.with_suffix('.flag')


def _mark_private_session(sid: str | None, state_dir: pathlib.Path, client: str) -> None:
    if sid is None:
        return
    # A stale recall or Stop can replace the shared JSON but cannot clear this marker.
    for marker in _privacy_marker_paths(sid, state_dir):
        try:
            if _atomic_write_text(marker, '1'):
                break
        except OSError:
            pass
    state = load_state(sid, state_dir, client=client)
    state['privacyBlocked'] = True
    try:
        save_state(sid, state, state_dir)
    except OSError:
        pass
    if client == 'grok':
        for slot in ('profile', 'recall', 'pending_user'):
            pop_slot(sid, slot, state_dir, consume=True)


def _work_mail_skip_path(sid: str, state_dir: pathlib.Path) -> pathlib.Path:
    return slot_path_for(sid, 'work_mail_skip', state_dir).with_suffix('.flag')


def _mark_work_mail_auto_skip(sid: str | None, state_dir: pathlib.Path, client: str) -> None:
    """Skip automatic Stop-hook capture for work-mail chats without marking the session private."""
    if sid is None:
        return
    try:
        _atomic_write_text(_work_mail_skip_path(sid, state_dir), '1')
    except OSError:
        pass
    state = load_state(sid, state_dir, client=client)
    state['workMailAutoSkip'] = True
    try:
        save_state(sid, state, state_dir)
    except OSError:
        pass


def _is_work_mail_auto_skipped(sid: str, state_dir: pathlib.Path, client: str) -> bool:
    if _work_mail_skip_path(sid, state_dir).is_file():
        return True
    return bool(load_state(sid, state_dir, client=client).get('workMailAutoSkip'))


def _read_guard(payload: dict, client: str, state_dir: pathlib.Path,
                states: dict[str, dict] | None = None) -> Callable[[], bool]:
    """Recheck only the relevant independent markers in each fan-out worker."""
    ids = _event_ids(payload, client)
    markers = [path for sid in ids for path in _privacy_marker_paths(sid, state_dir)]
    key = _mail_turn_key(payload, '') if states else None
    if key:
        markers.extend(_mail_hold_dir(sid, state_dir) / key for sid in ids)
    skips = _skip_capture_tokens(ids, state_dir)

    def blocked() -> bool:
        return (any(path.exists() for path in markers)
                or _skip_capture_tokens(ids, state_dir) != skips
                or any(not _mail_state_current(sid, state, state_dir) for sid, state in (states or {}).items()))

    return blocked


def temporary(payload: dict, client: str = 'antigravity', user_text: str = '', *, pending: bool = True,
              prompt_event: bool = False) -> bool:
    """True when memory must stay out of this event.

    pending=False is for Stop: it ignores a skip already recorded for the batch, which Stop itself drops and clears."""
    ids = _event_ids(payload, client)
    state_dir = _state_dir_for(client)
    blocked = _host_privacy_signal(payload, client) or _has_session_private_directive(user_text)
    prompt_hash = _turn_hash(user_text or next(
        (t for k in ('prompt', 'lastUserInput', 'userPrompt', 'user_prompt')
         if (t := _extract_text_value(payload.get(k), user_only=True).strip())), ''))
    if not blocked and _transient_privacy_signal(payload):
        # Skip this turn only: Stop drops batches, unsaved, until the flagged turn's user row has been seen.
        _mark_skip_capture(ids, state_dir, client, prompt_hash)
        return True
    if prompt_hash and prompt_event:
        # Only a new prompt names a skip that had no text. A late Stop or tool event can carry an earlier turn's text
        # (PR 844 review round 2).
        _name_pending_skip(ids, state_dir, client, prompt_hash)
    if not blocked and pending and _skip_capture_tokens(ids, state_dir):
        # Until that Stop, recall and memory tools stay off, so the flagged turn's text is not sent as a query.
        return True
    for sid in ids or ('default',):
        state = load_state(sid, state_dir, client=client)
        if state.get('privacyBlocked') or any(p.exists() for p in _privacy_marker_paths(sid, state_dir)):
            blocked = True
        if client != 'grok' and not _mail_state_current(sid, state, state_dir):
            if not blocked and not _antigravity_mail_event(payload):
                return True
            blocked = True
    if blocked:
        for sid in ids:
            if not any(p.exists() for p in _privacy_marker_paths(sid, state_dir)):
                _mark_private_session(sid, state_dir, client)
    return blocked


def prune_old_state(state_dir: pathlib.Path, max_age_days: int = 7) -> None:
    if not state_dir.is_dir():
        return
    cutoff = datetime.now(timezone.utc).timestamp() - (max_age_days * 86400)
    try:
        for item in state_dir.iterdir():
            if item.is_file() and item.suffix in ('.json', '.txt', '.tmp'):
                try:
                    if (item.stat().st_mtime < cutoff
                            and not item.name.endswith('.privacy_blocked.txt')
                            and not item.name.endswith(f'.{SKIP_CAPTURE_SLOT}.txt')
                            and not item.name.endswith('.work_mail_skip.flag')
                            and not (item.suffix == '.json' and _state_has_privacy_marker(item))):
                        item.unlink(missing_ok=True)
                except Exception:
                    pass
    except Exception:
        pass


def resolve_capture_namespace(namespace: str, client: str = 'antigravity') -> str:
    """Isolate Antigravity and Grok automatic Stop-hook captures off shared codex_continuity."""
    if namespace == 'codex_continuity':
        return 'grok_bot' if client == 'grok' else 'repo_antigravity_personal'
    return namespace


def resolve_recall_spaces(primary_ns: str, client: str = 'antigravity') -> list[str]:
    """Return deduplicated recall spaces while strictly isolating project and clinical namespaces."""
    if primary_ns in ISOLATED_NAMESPACES:
        candidates = [primary_ns, 'josh_preferences']
        return [
            ns for ns in dict.fromkeys(candidates)
            if ns and ns not in EXCLUDED_DEFAULT_NAMESPACES
        ]
    candidates = [primary_ns, *SHARED_CONTINUITY_SPACES]
    return [
        ns for ns in dict.fromkeys(candidates)
        if ns and ns not in EXCLUDED_DEFAULT_NAMESPACES and ns not in ISOLATED_NAMESPACES
    ]


_BRACKET_DATE_RE = re.compile(r'^\s*\[(\d{4}-\d{2}-\d{2})\s*\|')
_LEADING_DATE_RE = re.compile(r'^(?:\[)?(\d{4}-\d{2}-\d{2})(?:\]|\.|:|\s)')
_SUPERSEDES_DATE_RE = re.compile(r'\bSupersedes\s+(\d{4}-\d{2}-\d{2})\b', re.IGNORECASE)
_SUPERSEDES_WORD_RE = re.compile(r'\bSupersedes\b', re.IGNORECASE)
_STOPWORDS = frozenset({
    'the', 'and', 'for', 'with', 'that', 'this', 'from', 'into', 'only', 'note',
    'decision', 'rule', 'supersedes', 'replaced', 'use', 'using', 'via', 'all',
    'are', 'was', 'were', 'not', 'when', 'must', 'should', 'always', 'never',
})


_GENERIC_SUBJECT_LABELS = frozenset({
    'a', 'an', 'the',
    'decision', 'decisions', 'preference', 'preferences', 'note', 'notes',
    'rule', 'rules', 'update', 'updates', 'fact', 'facts', 'memory', 'memories',
    'reminder', 'reminders', 'summary', 'summaries', 'lesson', 'lessons',
    'info', 'information', 'important', 'warning', 'warnings', 'status',
    'todo', 'action', 'actions', 'item', 'items', 'policy', 'policies',
    'change', 'changes', 'context', 'record', 'records', 'entry', 'entries',
    'tip', 'tips', 'insight', 'insights',
})


def _normalize_topic_key(raw: object) -> str:
    if not isinstance(raw, str):
        return ''
    return re.sub(r'[^a-z0-9]+', '-', raw.strip().lower()).strip('-')


def _is_generic_subject_label(cand: str) -> bool:
    """Labels such as 'Decision:' are not topics and must not group unrelated memories."""
    parts = [part for part in cand.split('-') if part]
    return not parts or all(part in _GENERIC_SUBJECT_LABELS for part in parts)


def _explicit_topic_keys_conflict(left: dict, right: dict) -> bool:
    left_key = left.get('topic_key') or ''
    right_key = right.get('topic_key') or ''
    return bool(left_key and right_key and left_key != right_key)


def _iso_date_prefix(raw: object) -> str:
    if not isinstance(raw, str):
        return ''
    m = re.match(r'^\s*(\d{4}-\d{2}-\d{2})', raw)
    return m.group(1) if m else ''


def _significant_tokens(text: str) -> set[str]:
    return {
        tok for tok in re.findall(r'[a-z0-9]{3,}', text.lower())
        if tok not in _STOPWORDS and not tok.isdigit()
    }


def _parse_hit_supersession_info(item: dict, txt_clean: str) -> dict:
    meta = item.get('metadata') if isinstance(item.get('metadata'), dict) else {}
    body = txt_clean
    date_str = ''
    topic_key = _normalize_topic_key(meta.get('topic_key') or meta.get('topicKey') or meta.get('topic'))

    if _BRACKET_DATE_RE.match(body) and ']' in body[:160]:
        header, rest = body.split(']', 1)
        parts = [p.strip() for p in header.lstrip('[').split('|')]
        if len(parts) >= 3:
            date_str = _iso_date_prefix(parts[0])
            if not topic_key:
                topic_key = _normalize_topic_key(parts[2])
            body = rest.lstrip()
    else:
        m_lead = _LEADING_DATE_RE.match(body)
        if m_lead:
            date_str = m_lead.group(1)
            body = body[m_lead.end():].lstrip(' .:-')

    if not date_str:
        date_str = (
            _iso_date_prefix(meta.get('date'))
            or _iso_date_prefix(meta.get('timestamp'))
            or _iso_date_prefix(item.get('updatedAt'))
            or _iso_date_prefix(item.get('createdAt'))
        )

    supersedes_date = _iso_date_prefix(meta.get('supersedes_date'))
    supersedes_id = str(meta.get('supersedes_id') or meta.get('supersedes') or '').strip()
    m_sup_word = _SUPERSEDES_WORD_RE.search(body)
    is_superseding = bool(m_sup_word or supersedes_date or supersedes_id)
    if m_sup_word:
        m_sup_dt = _SUPERSEDES_DATE_RE.search(body[m_sup_word.start():])
        if m_sup_dt and not supersedes_date:
            supersedes_date = m_sup_dt.group(1)
        after_word = body[m_sup_word.end():]
        m_ref = re.search(r'\(([^)\s]{2,80})\)', after_word[:80])
        if m_ref and not supersedes_id:
            supersedes_id = m_ref.group(1).strip()
        if ':' in after_word[:100]:
            body_after_sup = after_word.split(':', 1)[1].strip()
        else:
            body_after_sup = after_word.strip()
    else:
        body_after_sup = body.strip()

    subject = _normalize_topic_key(meta.get('subject'))
    if _is_generic_subject_label(subject):
        subject = ''
    if not subject and ':' in body_after_sup[:65]:
        prefix, rhs = body_after_sup.split(':', 1)
        if rhs.strip() and '\n' not in prefix and 4 <= len(prefix.strip()) <= 60:
            cand = _normalize_topic_key(prefix)
            if (len(cand) >= 8 or '-' in cand) and not _is_generic_subject_label(cand):
                subject = cand

    ts_raw = str(meta.get('timestamp') or item.get('updatedAt') or item.get('createdAt') or date_str or '')
    doc_ids = {
        str(v).strip()
        for v in (item.get('documentId'), item.get('customId'), item.get('id'))
        if isinstance(v, str) and v.strip()
    }
    return {
        'date': date_str,
        'ts': ts_raw,
        'topic_key': topic_key,
        'subject': subject,
        'is_superseding': is_superseding,
        'supersedes_date': supersedes_date,
        'supersedes_id': supersedes_id,
        'doc_ids': doc_ids,
        'tokens': _significant_tokens(body_after_sup or txt_clean),
    }


def _extract_hit_records(resp: dict | None, ns: str, conv_or_sid: str, doc_prefix: str) -> list[dict]:
    if not isinstance(resp, dict):
        return []
    hits: list[dict] = []
    for item in resp.get('results') or []:
        if not isinstance(item, dict) or item.get('isLatest') is False:
            continue
        doc_id = str(item.get('documentId') or item.get('customId') or '')
        if conv_or_sid and doc_id == f'{doc_prefix}_{conv_or_sid}':
            continue
        mem_txt = item.get('memory')
        if isinstance(mem_txt, str) and mem_txt.strip():
            txt = mem_txt
        elif 'chunk' not in item:
            txt = next(
                (item.get(k) for k in ('content', 'text') if isinstance(item.get(k), str) and item.get(k).strip()),
                None,
            )
        else:
            txt = None
        if not txt or _RECALL_NOISE_RE.search(txt) or (conv_or_sid and conv_or_sid in txt):
            continue
        txt_clean = redact_secrets(txt.strip())[:MAX_RESULT_CHARS]
        raw_sim = item.get('similarity')
        sim = float(raw_sim) if isinstance(raw_sim, (int, float)) else 0.0
        info = _parse_hit_supersession_info(item, txt_clean)
        hits.append({'sim': sim, 'ns': ns, 'txt': txt_clean, **info})
    return hits


def _extract_scored_hits(resp: dict | None, ns: str, conv_or_sid: str, doc_prefix: str) -> list[tuple[float, str, str]]:
    return [(h['sim'], h['ns'], h['txt']) for h in _extract_hit_records(resp, ns, conv_or_sid, doc_prefix)]


def _adjudicate_cross_space_hits(
    snapshot: dict[str, list[dict]],
    primary_ns: str,
) -> dict[str, list[tuple[float, str, str]]]:
    """Suppress older/superseded entries across spaces when a newer or explicit Supersedes hit matches."""
    all_hits: list[dict] = []
    for ns, items in snapshot.items():
        for idx, h in enumerate(items):
            ns_prio = 2 if ns == primary_ns else (1 if ns == 'josh_preferences' else 0)
            all_hits.append({**h, '_idx': (ns, idx), '_ns_prio': ns_prio})

    def _rank(h: dict) -> tuple:
        return (
            h['date'],
            1 if h['is_superseding'] else 0,
            h['ts'],
            h['sim'],
            h['_ns_prio'],
        )

    suppressed: set[tuple[str, int]] = set()
    sup_ids = {h['supersedes_id'] for h in all_hits if h['supersedes_id']}
    if sup_ids:
        for h in all_hits:
            if h['doc_ids'] & sup_ids:
                suppressed.add(h['_idx'])

    by_topic: dict[str, list[dict]] = {}
    for h in all_hits:
        if h['_idx'] not in suppressed and h['topic_key']:
            by_topic.setdefault(h['topic_key'], []).append(h)
    for group in by_topic.values():
        if len(group) > 1:
            winner = max(group, key=_rank)
            for h in group:
                if h['_idx'] != winner['_idx']:
                    suppressed.add(h['_idx'])

    by_subject: dict[str, list[dict]] = {}
    for h in all_hits:
        if h['_idx'] not in suppressed and h['subject']:
            by_subject.setdefault(h['subject'], []).append(h)
    for group in by_subject.values():
        if len(group) > 1:
            distinct_dates = {h['date'] for h in group if h['date']}
            if len(distinct_dates) > 1 or any(h['is_superseding'] for h in group):
                winner = max(group, key=_rank)
                for h in group:
                    if h['_idx'] != winner['_idx']:
                        suppressed.add(h['_idx'])

    superseding_hits = [h for h in all_hits if h['_idx'] not in suppressed and h['is_superseding']]
    for sup_h in superseding_hits:
        # A named document id is the whole target. Shared wording must not
        # suppress any other memory once that id has been applied above.
        if sup_h.get('supersedes_id'):
            continue
        cutoff = sup_h['supersedes_date'] or sup_h['date']
        if not cutoff:
            continue
        for h in all_hits:
            if h['_idx'] in suppressed or h['_idx'] == sup_h['_idx']:
                continue
            if not h['date']:
                continue
            if _explicit_topic_keys_conflict(sup_h, h):
                continue
            if sup_h['supersedes_date'] and h['date'] > sup_h['supersedes_date']:
                continue
            if not sup_h['supersedes_date'] and h['date'] >= sup_h['date']:
                continue
            shared = sup_h['tokens'] & h['tokens']
            union = sup_h['tokens'] | h['tokens']
            if len(shared) >= 2 and union and (len(shared) / len(union) >= 0.25 or len(shared) >= 3):
                suppressed.add(h['_idx'])

    filtered: dict[str, list[tuple[float, str, str]]] = {}
    for ns, items in snapshot.items():
        filtered[ns] = [
            (h['sim'], h['ns'], h['txt'])
            for idx, h in enumerate(items)
            if (ns, idx) not in suppressed
        ]
    return filtered


def _search_all_spaces(
    api_key: str,
    query: str,
    primary_ns: str,
    conv_or_sid: str,
    seen_set: set[str],
    client: str = 'antigravity',
    blocked: Callable[[], bool] | None = None,
) -> tuple[list[str], dict[str, int]]:
    spaces = resolve_recall_spaces(primary_ns, client=client)
    source = 'grok-cli' if client == 'grok' else 'antigravity'
    doc_prefix = 'grok_cli' if client == 'grok' else 'antigravity'

    def _query_one(ns: str) -> tuple[str, dict | None]:
        ns_esc = urllib.parse.quote(ns, safe='')
        limit = 8 if ns in (primary_ns, 'josh_preferences') else 4
        body = {
            'query': query,
            'searchMode': 'memories',
            'threshold': SIMILARITY_THRESHOLD,
            'limit': limit,
            'rerank': 'order',
            'rewriteQuery': False,
        }
        if blocked and blocked():
            return ns, None
        return ns, api_post(api_key, f'/ns/{ns_esc}/search', body, timeout=RECALL_PER_NS_TIMEOUT_SEC, source=source)

    by_ns: dict[str, list[dict]] = {}
    lock = threading.Lock()

    def _worker(ns: str) -> None:
        try:
            _, resp = _query_one(ns)
            if resp:
                scored = _extract_hit_records(resp, ns, conv_or_sid, doc_prefix)
                with lock:
                    by_ns[ns] = scored
        except Exception:
            pass

    threads = [threading.Thread(target=_worker, args=(ns,), daemon=True) for ns in spaces]
    deadline = time.monotonic() + RECALL_FANOUT_TIMEOUT_SEC
    for th in threads:
        th.start()
    for th in threads:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        th.join(timeout=rem)

    with lock:
        raw_snapshot = dict(by_ns)

    snapshot = _adjudicate_cross_space_hits(raw_snapshot, primary_ns)

    kept: list[str] = []
    counts: dict[str, int] = {}

    def _take(candidates: list[tuple[float, str, str]], cap: int) -> None:
        taken = 0
        for _, ns, txt in candidates:
            if len(kept) >= MAX_RECALL_RESULTS or taken >= cap:
                break
            h = sha16(txt)
            if h in seen_set:
                continue
            seen_set.add(h)
            kept.append(f'[{ns}] {txt}')
            counts[ns] = counts.get(ns, 0) + 1
            taken += 1

    _take(snapshot.get('josh_preferences') or [], 3)
    if primary_ns != 'josh_preferences':
        _take(snapshot.get(primary_ns) or [], 4)
    rest: list[tuple[float, str, str]] = []
    for ns, items in snapshot.items():
        if ns not in ('josh_preferences', primary_ns):
            rest.extend(items)
    rest.sort(key=lambda x: x[0], reverse=True)
    _take(rest, MAX_RECALL_RESULTS - len(kept))
    return kept, counts


def _build_session_context_block(
    api_key: str,
    namespace: str,
    capture_ns: str,
    project_name: str,
    source: str,
    blocked: Callable[[], bool],
) -> tuple[str | None, int]:
    ns_esc = urllib.parse.quote(namespace, safe='')
    results: dict[str, dict | None] = {}
    lock = threading.Lock()

    def _fetch_profile(key_name: str, path: str) -> None:
        try:
            if blocked():
                return
            resp = api_post(api_key, path, {}, timeout=SESSION_START_HTTP_TIMEOUT_SEC, source=source)
            with lock:
                results[key_name] = resp
        except Exception:
            pass

    targets = [('primary', f'/ns/{ns_esc}/profile')]
    if namespace != 'josh_preferences':
        targets.append(('prefs', '/ns/josh_preferences/profile'))
    if capture_ns != namespace and capture_ns != 'josh_preferences':
        cap_esc = urllib.parse.quote(capture_ns, safe='')
        targets.append(('personal', f'/ns/{cap_esc}/profile'))

    threads = [threading.Thread(target=_fetch_profile, args=(k, p), daemon=True) for k, p in targets]
    deadline = time.monotonic() + SESSION_START_FANOUT_TIMEOUT_SEC
    for th in threads:
        th.start()
    for th in threads:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        th.join(timeout=rem)

    with lock:
        prof = results.get('primary')
        pref_prof = results.get('prefs')
        personal_prof = results.get('personal')

    p_data = prof.get('profile') or {} if isinstance(prof, dict) else {}
    pers_data = personal_prof.get('profile') or {} if isinstance(personal_prof, dict) else {}

    def _merge_profile_items(primary_list: list, extra_list: list, cap: int) -> list[str]:
        out: list[str] = []
        seen_norm: set[str] = set()
        for raw in [*primary_list, *extra_list]:
            t = _extract_profile_text(raw)
            if not t:
                continue
            key = sha16(t)
            if key in seen_norm:
                continue
            seen_norm.add(key)
            out.append(t)
            if len(out) >= cap:
                break
        return out

    static_items = _merge_profile_items(p_data.get('static') or [], pers_data.get('static') or [], MAX_PROFILE_ITEMS)
    dynamic_items = _merge_profile_items(p_data.get('dynamic') or [], pers_data.get('dynamic') or [], MAX_PROFILE_ITEMS)
    pref_items = []
    if namespace != 'josh_preferences' and isinstance(pref_prof, dict):
        pref_data = pref_prof.get('profile') or {}
        pref_items = [t for x in (pref_data.get('static') or []) if (t := _extract_profile_text(x))][:MAX_PREF_PROFILE_ITEMS]
    if not static_items and not dynamic_items and not pref_items:
        return None, 0
    ns_attr = f'{namespace},{capture_ns}' if capture_ns != namespace else namespace
    parts = [f'<supermemory-context namespace="{ns_attr}" project="{project_name}">']
    if pref_items:
        parts.append('Preferences:\n- ' + '\n- '.join(pref_items))
    if static_items:
        parts.append('Static profile:\n- ' + '\n- '.join(static_items))
    if dynamic_items:
        parts.append('Recent focus:\n- ' + '\n- '.join(dynamic_items))
    parts.append('</supermemory-context>')
    return '\n'.join(parts), len(pref_items) + len(static_items) + len(dynamic_items)


def handle_session_start(payload: dict, client: str = 'antigravity') -> dict:
    if client == 'grok':
        sid = get_session_id(payload)
        state_dir = _state_dir_for('grok')
        prune_old_state(state_dir)
        if temporary(payload, 'grok'):
            log_event('SessionStart', sid, payload, status='privacy_blocked')
            return {}
        api_key = load_api_key('grok')
        if not api_key:
            log_event('SessionStart', sid, payload, status='missing_api_key')
            return {}
        namespace, project_name, _ = resolve_scope(get_cwd(payload), client='grok')
        capture_ns = resolve_capture_namespace(namespace, client='grok')
        blocked = _read_guard(payload, 'grok', state_dir)
        ctx_block, total = _build_session_context_block(api_key, namespace, capture_ns, project_name, 'grok-cli', blocked)
        if temporary(payload, 'grok'):
            return {}
        if not ctx_block:
            log_event('SessionStart', sid, payload, ns=capture_ns, status='empty')
            return {}
        write_slot(sid, 'profile', ctx_block, state_dir)
        log_event('SessionStart', sid, payload, ns=capture_ns, status='cached', profile_items=total)
        return {}

    state_dir = _state_dir_for('antigravity')
    prune_old_state(state_dir)
    states = _event_states(payload, state_dir)
    if temporary(payload, 'antigravity') or _mail_read_blocked(payload, state_dir, states):
        return {}
    api_key = load_api_key('antigravity')
    if not api_key:
        return {}
    namespace, project_name, _ = resolve_scope(payload.get('workspacePaths'))
    capture_ns = resolve_capture_namespace(namespace, client='antigravity')
    blocked = _read_guard(payload, 'antigravity', state_dir, states)
    if blocked():
        return {}
    ctx_block, _ = _build_session_context_block(api_key, namespace, capture_ns, project_name, 'antigravity', blocked)
    if not ctx_block or blocked() or temporary(payload, 'antigravity') or _mail_read_blocked(payload, state_dir):
        return {}
    return inject_system(ctx_block)


def _event_states(payload: dict, state_dir: pathlib.Path) -> dict[str, dict]:
    ids = _event_ids(payload, 'antigravity') or ('default',)
    return {sid: load_state(sid, state_dir) for sid in ids}


def _capture_owner(states: dict[str, dict], state_dir: pathlib.Path) -> str:
    # Adding a conversationId must not relabel an existing opaque document.
    for sid in states:
        if state_path_for(sid, state_dir).with_suffix('.capture_identity.flag').exists():
            return sid
    return next(iter(states))


def _held_in_event(states: dict[str, dict], record: dict, state_dir: pathlib.Path) -> bool:
    return any(_held_mail_turn(state, record, sid, state_dir) for sid, state in states.items())


def _observe_mail_hold(payload: dict, states: dict[str, dict], state_dir: pathlib.Path, *, stop: bool = False) -> bool:
    flagged = _antigravity_mail_event(payload)
    if not flagged and not _held_in_event(states, payload, state_dir):
        return False
    if not _antigravity_subagent(payload) and _event_ids(payload, 'antigravity'):
        for sid, state in states.items():
            if flagged or stop or not _held_mail_turn(state, payload, sid, state_dir):
                _hold_mail_event(state, payload, sid, state_dir)
    return True


def _mail_read_blocked(payload: dict, state_dir: pathlib.Path, states: dict[str, dict] | None = None) -> bool:
    states = states or _event_states(payload, state_dir)
    return (_observe_mail_hold(payload, states, state_dir)
            or any(s.get('mailTextPending') or (s.get('patientMailPending') and not _mail_turn_key(payload, ''))
                   for s in states.values()))


def _antigravity_subagent(payload: dict) -> bool:
    return any(payload.get(key) for key in ('subagentType', 'subagent_type', 'subagent'))


def handle_pre_invocation(payload: dict) -> dict:
    if _antigravity_subagent(payload) or temporary(payload, 'antigravity', get_prompt_text(payload), prompt_event=True):
        return {}
    raw_query = payload.get('lastUserInput')
    raw_query = raw_query.strip() if isinstance(raw_query, str) else ''
    state_dir = _state_dir_for('antigravity')
    states = _event_states(payload, state_dir)
    conv_id = _capture_owner(states, state_dir)
    if _observe_mail_hold(payload, states, state_dir):
        return {}
    if (not raw_query or raw_query[0] in ('/', '!', '#') or _REMEMBER_USER_RE.match(raw_query)
            or _has_unquoted_private_tag(raw_query)):
        return {}
    prompt_hash = sha16(raw_query)
    state = states[conv_id].copy()
    pending = any(s.get('patientMailPending') for s in states.values())
    if any(s.get('mailTextPending') for s in states.values()) or (pending and not _mail_turn_key(payload, raw_query)):
        return {}
    if state.get('lastPromptHash') == prompt_hash:
        return {}

    turn_count = int(state.get('userTurnCount') or 0) + 1
    state['userTurnCount'] = turn_count
    advisory = ''
    if turn_count >= TURN_ADVISORY_THRESHOLD and not state.get('turnAdvisoryShown'):
        state['turnAdvisoryShown'] = True
        advisory = TURN_ADVISORY_HINT

    if len(raw_query) < MIN_PROMPT_CHARS or is_excluded_turn(raw_query):
        state['lastPromptHash'] = prompt_hash
        save_state(conv_id, state, state_dir)
        return inject_system(advisory) if advisory else {}

    query = clean_text(raw_query)[:MAX_QUERY_CHARS]
    if len(query) < MIN_PROMPT_CHARS or is_excluded_turn(query) or _GENERIC_ACK_RE.fullmatch(query):
        state['lastPromptHash'] = prompt_hash
        save_state(conv_id, state, state_dir)
        return inject_system(advisory) if advisory else {}

    if pending:
        state['mailNextClean'] = _mail_turn_key(payload, raw_query)
    namespace, _, _ = resolve_scope(payload.get('workspacePaths'))
    state['lastPromptHash'] = prompt_hash
    seen = list(state.get('seenHashes') or [])
    seen_set = set(seen)
    api_key = load_api_key('antigravity')
    blocked = _read_guard(payload, 'antigravity', state_dir, states)
    if temporary(payload, 'antigravity') or _event_states(payload, state_dir) != states:
        return {}
    kept, _ = _search_all_spaces(
        api_key, query, namespace, conv_id, seen_set, client='antigravity', blocked=blocked,
    ) if api_key else ([], {})
    if temporary(payload, 'antigravity') or _event_states(payload, state_dir) != states:
        return {}

    for entry in kept:
        raw_txt = entry.split('] ', 1)[1] if entry.startswith('[') and '] ' in entry else entry
        seen.append(sha16(raw_txt))
    state['seenHashes'] = seen[-MAX_SEEN_HASHES:]
    save_state(conv_id, state, state_dir)
    if blocked() or temporary(payload, 'antigravity'):
        return {}

    blocks: list[str] = []
    if kept:
        body = '\n'.join(f'- {k}' for k in kept)
        blocks.append(f'<supermemory-recall namespace="{namespace}" scope="scoped">\n{body}\n</supermemory-recall>')
    if advisory:
        blocks.append(advisory)
    if not blocks:
        return {}
    return inject_system('\n'.join(blocks))


def handle_user_prompt(payload: dict) -> dict:
    sid = get_session_id(payload)
    state_dir = _state_dir_for('grok')
    raw_query = get_prompt_text(payload)
    if temporary(payload, 'grok', raw_query, prompt_event=True):
        log_event('UserPromptSubmit', sid, payload, status='privacy_blocked')
        return {}
    if _has_direct_optout(raw_query) or _has_unquoted_private_tag(raw_query):
        write_slot(sid, 'excluded_user_turn', os.urandom(12).hex(), state_dir)
        for slot in ('eligible_after_optout', 'pending_user', 'recall', 'profile'):
            pop_slot(sid, slot, state_dir, consume=True)
    if not raw_query or raw_query[0] in ('/', '!', '#'):
        log_event('UserPromptSubmit', sid, payload, status='skipped_short_or_cmd')
        return {}

    if re.search(r'<\/?private\b', raw_query, re.I) or is_excluded_turn(raw_query):
        if _is_phi_or_optout(raw_query) or re.search(r'<\/?private\b', raw_query, re.I):
            pop_slot(sid, 'pending_user', state_dir, consume=True)
        log_event('UserPromptSubmit', sid, payload, status='skipped_excluded')
        return {}

    if _is_automated_probe(raw_query):
        pop_slot(sid, 'pending_user', state_dir, consume=True)
        log_event('UserPromptSubmit', sid, payload, status='skipped_automated_probe')
        return {}

    cleaned_for_capture = clean_text(raw_query)
    exclusion_marker = pop_slot(sid, 'excluded_user_turn', state_dir, consume=False)
    if (sid != 'default' and cleaned_for_capture and not is_excluded_turn(cleaned_for_capture)
            and not _REMEMBER_USER_RE.match(cleaned_for_capture)):
        if exclusion_marker:
            # Keep the late-reply quarantine bound to the exact exclusion it follows.
            write_slot(sid, 'eligible_after_optout', exclusion_marker + ':' + sha16(cleaned_for_capture), state_dir)
        write_slot(sid, 'pending_user', cleaned_for_capture, state_dir)

    if len(raw_query) < MIN_PROMPT_CHARS:
        log_event('UserPromptSubmit', sid, payload, status='skipped_short_recall')
        return {}

    state = load_state(sid, state_dir, client='grok')
    prompt_hash = sha16(raw_query)
    if state.get('lastPromptHash') == prompt_hash:
        log_event('UserPromptSubmit', sid, payload, status='skipped_duplicate_prompt')
        return {}

    query = cleaned_for_capture[:MAX_QUERY_CHARS]
    if len(query) < MIN_PROMPT_CHARS or is_excluded_turn(query) or _GENERIC_ACK_RE.fullmatch(query):
        state['lastPromptHash'] = prompt_hash
        save_state(sid, state, state_dir)
        log_event('UserPromptSubmit', sid, payload, status='skipped_ack_or_cleaned')
        return {}

    api_key = load_api_key('grok')
    if not api_key:
        log_event('UserPromptSubmit', sid, payload, status='missing_api_key')
        return {}

    namespace, _, _ = resolve_scope(get_cwd(payload), client='grok')
    state['lastPromptHash'] = prompt_hash
    seen = list(state.get('seenHashes') or [])
    seen_set = set(seen)

    blocked = _read_guard(payload, 'grok', state_dir)
    kept, ns_counts = _search_all_spaces(
        api_key, query, namespace, sid, seen_set, client='grok', blocked=blocked,
    )
    if (temporary(payload, 'grok')
            or exclusion_marker != pop_slot(sid, 'excluded_user_turn', state_dir, consume=False)):
        return {}

    for entry in kept:
        raw_txt = entry.split('] ', 1)[1] if entry.startswith('[') and '] ' in entry else entry
        seen.append(sha16(raw_txt))
    state['seenHashes'] = seen[-MAX_SEEN_HASHES:]
    save_state(sid, state, state_dir)

    if kept:
        body = '\n'.join(f'- {k}' for k in kept)
        write_slot(sid, 'recall', f'<supermemory-recall namespace="{namespace}" scope="scoped">\n{body}\n</supermemory-recall>', state_dir)

    log_event(
        'UserPromptSubmit',
        sid,
        payload,
        ns=namespace,
        status='cached' if kept else 'empty',
        total_hits=len(kept),
        spaces_hit=len(ns_counts),
    )
    return {}


def handle_post_tool(payload: dict) -> dict:
    """Inject queued startup profile and prompt recall via PostToolUse additionalContext."""
    if _host_privacy_signal(payload, 'grok') or _transient_privacy_signal(payload):
        temporary(payload, 'grok')
        return {}
    sid = get_session_id(payload)
    state_dir = _state_dir_for('grok')
    # Fast stat-only skip so ordinary Grok tool calls avoid state/credential reads.
    if slot_path_for(sid, 'privacy_blocked', state_dir).is_file():
        return {}
    has_profile = slot_path_for(sid, 'profile', state_dir).is_file()
    has_recall = slot_path_for(sid, 'recall', state_dir).is_file()
    if not has_profile and not has_recall:
        return {}
    if temporary(payload, 'grok'):
        return {}
    exclusion = pop_slot(sid, 'excluded_user_turn', state_dir, consume=False)
    if exclusion and pop_slot(sid, 'eligible_after_optout', state_dir, consume=False).partition(':')[0] != exclusion:
        return {}
    profile_ctx = pop_slot(sid, 'profile', state_dir, consume=True) if has_profile else ''
    recall_ctx = pop_slot(sid, 'recall', state_dir, consume=True) if has_recall else ''
    if not profile_ctx and not recall_ctx:
        return {}
    if (temporary(payload, 'grok')
            or exclusion != pop_slot(sid, 'excluded_user_turn', state_dir, consume=False)):
        return {}

    combined = '\n\n'.join(p for p in (profile_ctx, recall_ctx) if p)
    log_event('PostToolUse', sid, payload, status='injected', injected_chars=len(combined))
    return {
        'hookSpecificOutput': {
            'hookEventName': 'PostToolUse',
            'additionalContext': combined,
        }
    }


def _load_full_map(transcript_path: pathlib.Path) -> dict[int, str]:
    full_path = transcript_path.with_name('transcript_full.jsonl')
    if not full_path.is_file():
        return {}
    out: dict[int, str] = {}
    try:
        with full_path.open(encoding='utf-8', errors='replace') as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                idx = obj.get('step_index')
                if isinstance(idx, int) and isinstance(obj.get('content'), str):
                    out[idx] = obj['content']
    except Exception:
        pass
    return out


def _find_transcript_path(payload: dict, session_id: str) -> pathlib.Path | None:
    for key in ('transcript_path', 'transcriptPath'):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            p = pathlib.Path(raw.strip())
            if p.is_file():
                return p
    if session_id and session_id != 'default' and GROK_SESSIONS_ROOT.is_dir():
        for match in GROK_SESSIONS_ROOT.glob(f'*/{session_id}/chat_history.jsonl'):
            if match.is_file():
                return match
    return None


def _extract_grok_entry(obj: dict) -> tuple[str | None, str]:
    """Extract (role, text) from real user/assistant turns in Grok CLI chat_history.jsonl."""
    etype = obj.get('type')
    if etype == 'user':
        if obj.get('synthetic_reason') or obj.get('prompt_index') is None:
            return None, ''
        return 'user', _extract_text_value(obj.get('content'), user_only=True)
    if etype == 'assistant':
        return 'assistant', _extract_text_value(obj.get('content'))
    return None, ''


def _handle_stop_grok(payload: dict) -> dict:
    if payload.get('subagentType') or payload.get('subagent_type'):
        return {}
    if _host_privacy_signal(payload, 'grok') or _transient_privacy_signal(payload):
        temporary(payload, 'grok')
        return {}
    sid = get_session_id(payload)
    # A transcript alone cannot reveal an earlier event-only private flag.
    if sid == 'default':
        return {}
    state_dir = _state_dir_for('grok')
    if slot_path_for(sid, 'privacy_blocked', state_dir).is_file() or _is_work_mail_auto_skipped(sid, state_dir, 'grok'):
        return {}

    # Check every Stop, also an interrupted one: a later transcript may have been shortened.
    transcript_path = _find_transcript_path(payload, sid)
    mail_use = _work_mail_use(transcript_path, 'grok') if transcript_path is not None else ''
    if mail_use:
        if mail_use == 'mail':
            _mark_work_mail_auto_skip(sid, state_dir, 'grok')
        log_event('Stop', sid, payload, status=f'work_mail_{mail_use}')
        return {}
    reason = str(payload.get('reason') or '').strip()
    if reason and reason != 'end_turn':
        return {}

    dry_run = os.environ.get('SUPERMEMORY_DRY_RUN') == '1'
    pending_exists = slot_path_for(sid, 'pending_user', state_dir).is_file()
    fallback_msg = str(payload.get('lastAssistantMessage') or payload.get('last_assistant_message') or '').strip()

    # Fast no-op skip on empty/non-write state before reading state JSON or API keys.
    if transcript_path is None and not pending_exists and not fallback_msg:
        return {}

    if temporary(payload, 'grok', pending=False):
        log_event('Stop', sid, payload, status='privacy_blocked')
        return {}

    state = load_state(sid, state_dir, client='grok')
    # Read before the transcript, so a flag that lands while this Stop runs is kept for the next one.
    skip_tokens = _skip_capture_tokens((sid,), state_dir)
    # Replies to a user entry in a skipped batch stay skipped when they are flushed later.
    skip_through_line = int(state.get('grokSkipThroughLine', -1))
    last_user_line = -1
    seen_user_hashes: set[str] = set()
    t_size: int | None = None
    t_mtime_ns: int | None = None
    if transcript_path is not None:
        try:
            st = transcript_path.stat()
            t_size = st.st_size
            t_mtime_ns = st.st_mtime_ns
            if (
                not pending_exists
                and not fallback_msg
                and state.get('lastTranscriptSize') == t_size
                and state.get('lastTranscriptMtimeNs') == t_mtime_ns
            ):
                return {}
        except OSError:
            transcript_path = None

    last_line = int(state.get('lastCapturedLine', -1))
    captured_turns: list[str] = []
    max_seen_line = last_line
    # Preserve the excluded turn when Stop and assistant transcript flush arrive separately.
    excluded_user_turn = bool(state.get('lastGrokExplicitOptOut'))
    exclusion_marker = pop_slot(sid, 'excluded_user_turn', state_dir, consume=False)
    awaiting_attribution = bool(exclusion_marker and exclusion_marker != state.get('lastGrokAttributedExclusion'))
    eligible_marker = pop_slot(sid, 'eligible_after_optout', state_dir, consume=False) if awaiting_attribution else ''
    eligible_generation, _, eligible_hash = eligible_marker.partition(':')
    eligible_after_optout = eligible_hash if eligible_generation == exclusion_marker else ''
    prompt_excluded = awaiting_attribution and not eligible_after_optout
    # Stop's fallback has no user-turn identifier. Once an opt-out is observed,
    # only transcript-associated assistant entries can establish reply ownership.
    transcript_required_for_reply = bool(
        exclusion_marker or excluded_user_turn or state.get('grokRequireTranscriptReply')
    )
    has_user_in_transcript = False
    has_new_user_in_batch = False
    latest_new_transcript_user_excluded = False
    new_user_hash: str | None = None
    new_assistant_hash: str | None = None

    if transcript_path is not None:
        try:
            lines = transcript_path.read_text(encoding='utf-8', errors='replace').splitlines()
        except Exception:
            lines = []

        for raw_line in lines:
            if not raw_line.strip():
                continue
            try:
                obj = json.loads(raw_line)
            except Exception:
                continue
            role, text = _extract_grok_entry(obj)
            if role == 'user' and _has_session_private_directive(text):
                temporary(payload, 'grok', text)
                return {}
            # A <private> tag no longer stops the whole session: it skips only its own turn below (Josh, 24 Dec 2026).

        for idx, raw_line in enumerate(lines):
            if not raw_line.strip():
                continue
            try:
                obj = json.loads(raw_line)
            except Exception:
                continue
            role, raw_text = _extract_grok_entry(obj)
            if role == 'user':
                has_user_in_transcript = True
                last_user_line = idx
                excluded_user_turn = (_has_direct_optout(strip_private(_strip_wrappers(raw_text)))
                                      or _has_unquoted_private_tag(raw_text)
                                      or idx <= skip_through_line)
                transcript_required_for_reply |= excluded_user_turn
            if idx <= last_line:
                continue
            if role == 'user':
                seen_user_hashes.add(_turn_hash(raw_text))
            max_seen_line = max(max_seen_line, idx)
            if role == 'user':
                latest_new_transcript_user_excluded = excluded_user_turn
            if not role or not raw_text.strip():
                continue
            if _has_unquoted_private_tag(raw_text):
                # Skip this entry; a tagged user entry also excludes the replies to it (excluded_user_turn).
                continue
            visible = strip_private(_strip_wrappers(raw_text))
            # Scope only explicit per-turn opt-outs. Patient data, tracebacks and session
            # privacy directives still abort the batch; no allowlist or tier changes.
            if _is_phi_or_optout(visible, user_origin=role == 'user'):
                if (
                    role == 'user' and excluded_user_turn
                    and not check_patient_data(visible, tier=PATIENT_WRITE_TIER)['blocked']
                    and not _TRACEBACK_RE.search(visible)
                    and not _has_session_private_directive(visible)
                ):
                    continue
                log_event('Stop', sid, payload, status='aborted_phi_or_optout')
                return {}
            if (role == 'user' and awaiting_attribution and eligible_after_optout
                    and not excluded_user_turn and sha16(clean_text(raw_text)) == eligible_after_optout):
                awaiting_attribution = False
            if role == 'assistant' and (excluded_user_turn or prompt_excluded or awaiting_attribution):
                continue
            if _is_automated_probe(visible):
                pop_slot(sid, 'pending_user', state_dir, consume=not dry_run)
                log_event('Stop', sid, payload, status='skipped_automated_probe')
                return {}
            cleaned = clean_text(raw_text)
            if not cleaned or _is_mostly_logs(visible) or _is_phi_or_optout(cleaned, user_origin=role == 'user'):
                continue
            if role == 'user' and _REMEMBER_USER_RE.match(cleaned):
                continue
            if role == 'assistant' and (cleaned.lstrip().startswith('### Remember Receipt') or '### Remember Receipt —' in cleaned[:300]):
                continue
            h = sha16(cleaned)
            if role == 'user':
                if h == state.get('lastUserHash'):
                    continue
                has_new_user_in_batch = True
                new_user_hash = h
            elif role == 'assistant':
                if h == state.get('lastAssistantHash'):
                    continue
                new_assistant_hash = h
            captured_turns.append(f'[{role}]\n{cleaned}')

    pending_user = pop_slot(sid, 'pending_user', state_dir, consume=not dry_run) if pending_exists else ''
    if _is_automated_probe(pending_user):
        log_event('Stop', sid, payload, status='skipped_automated_probe')
        return {}
    # An eligible pending prompt can supersede the prior exclusion for user
    # capture, without attributing the separately supplied assistant fallback.
    fresh_eligible_prompt = bool(
        pending_user and not _is_phi_or_optout(pending_user) and not _is_mostly_logs(pending_user)
    )
    pending_user_excluded = (
        prompt_excluded or latest_new_transcript_user_excluded
        or (excluded_user_turn and not fresh_eligible_prompt)
    )
    if not has_new_user_in_batch and pending_user and not pending_user_excluded:
        uh = sha16(pending_user)
        if uh != state.get('lastUserHash') and not _is_phi_or_optout(pending_user) and not _is_mostly_logs(pending_user):
            captured_turns.insert(0, f'[user]\n{pending_user}')
            has_new_user_in_batch = True
            new_user_hash = uh

    if fallback_msg and _has_unquoted_private_tag(fallback_msg):
        # Skip only this reply; its transcript row is skipped too when it is flushed.
        log_event('Stop', sid, payload, status='skipped_private_tag_reply')
        fallback_msg = ''
    if skip_tokens:
        # A temporary/incognito flag arrived for this batch: drop all of it, unsaved, and move past it.
        captured_turns = []
        fallback_msg = ''
        state['grokSkipThroughLine'] = max(skip_through_line, last_user_line)
    if fallback_msg:
        visible_fb = strip_private(_strip_wrappers(fallback_msg))
        if _is_phi_or_optout(visible_fb, user_origin=False):
            log_event('Stop', sid, payload, status='aborted_phi_or_optout')
            return {}
        if _is_automated_probe(visible_fb) and not captured_turns:
            log_event('Stop', sid, payload, status='skipped_automated_probe')
            return {}
        cleaned_fb = clean_text(fallback_msg)
        if (not pending_user_excluded and not transcript_required_for_reply and cleaned_fb
                and not _is_mostly_logs(visible_fb) and not _is_phi_or_optout(cleaned_fb, user_origin=False)):
            fb_hash = sha16(cleaned_fb)
            if fb_hash != new_assistant_hash and fb_hash != state.get('lastAssistantHash'):
                captured_turns.append(f'[assistant]\n{cleaned_fb}')
                new_assistant_hash = fb_hash

    if (not has_user_in_transcript and not has_new_user_in_batch) or not captured_turns:
        if not dry_run and (
            max_seen_line > last_line
            or (t_size is not None and (state.get('lastTranscriptSize') != t_size or state.get('lastTranscriptMtimeNs') != t_mtime_ns))
        ):
            state['lastCapturedLine'] = max_seen_line
            state['lastGrokExplicitOptOut'] = excluded_user_turn
            if transcript_required_for_reply:
                state['grokRequireTranscriptReply'] = True
            if t_size is not None:
                state['lastTranscriptSize'] = t_size
                state['lastTranscriptMtimeNs'] = t_mtime_ns
            save_state(sid, state, state_dir)
            if skip_tokens and _skip_satisfied(skip_tokens, seen_user_hashes):
                _clear_skip_capture(skip_tokens, state_dir)
        log_event('Stop', sid, payload, status='no_new_turns', lines_seen=max_seen_line + 1)
        return {}

    namespace, project_name, project_id = resolve_scope(get_cwd(payload), client='grok')
    capture_ns = resolve_capture_namespace(namespace, client='grok')
    ns_esc = urllib.parse.quote(capture_ns, safe='')
    content = redact_secrets(f'[Session {sid}]\n' + '\n\n'.join(captured_turns))[:12000]

    if dry_run:
        log_event('Stop', sid, payload, ns=capture_ns, status='dry_run_ok', turns=len(captured_turns), chars=len(content))
        return {}

    api_key = load_api_key('grok')
    if not api_key:
        log_event('Stop', sid, payload, status='missing_api_key')
        return {}

    if (temporary(payload, 'grok', pending=False)
            or _skip_capture_tokens((sid,), state_dir) != skip_tokens
            or exclusion_marker != pop_slot(sid, 'excluded_user_turn', state_dir, consume=False)):
        log_event('Stop', sid, payload, status='privacy_changed_before_capture')
        return {}

    res, http_status, err_kind = api_post_with_status(
        api_key,
        f'/ns/{ns_esc}/document',
        {
            'content': content,
            'id': f'grok_cli_{sid}',
            'supportingContext': _supporting_context_for('grok'),
            'metadata': {
                'type': 'conversation',
                'project': project_name,
                'sm_project_id': project_id,
                'sm_source': 'grok_cli',
                'sm_scope': 'personal',
                'sm_capture_mode': 'automatic',
                'timestamp': datetime.now(timezone.utc).isoformat(),
            },
            'taskType': 'memory',
            'dreaming': 'dynamic',
        },
        source='grok-cli',
    )
    valid_statuses = {'unknown', 'queued', 'extracting', 'chunking', 'embedding', 'indexing', 'done'}
    if isinstance(res, dict) and isinstance(res.get('id'), str) and res.get('id') and res.get('status') in valid_statuses:
        if temporary(payload, 'grok', pending=False):
            log_event('Stop', sid, payload, ns=capture_ns, status='accepted_before_privacy_check', http_status=http_status)
            return {}
        state['lastCapturedLine'] = max_seen_line
        state['lastGrokExplicitOptOut'] = excluded_user_turn
        if transcript_required_for_reply:
            state['grokRequireTranscriptReply'] = True
        if eligible_after_optout and not awaiting_attribution:
            # A newer prompt may have opted out while the provider call was in flight.
            # Recording this exact generation cannot release the newer quarantine.
            state['lastGrokAttributedExclusion'] = exclusion_marker
        if t_size is not None:
            state['lastTranscriptSize'] = t_size
            state['lastTranscriptMtimeNs'] = t_mtime_ns
        if new_user_hash:
            state['lastUserHash'] = new_user_hash
        if new_assistant_hash:
            state['lastAssistantHash'] = new_assistant_hash
        save_state(sid, state, state_dir)
        log_event('Stop', sid, payload, ns=capture_ns, status='saved', http_status=http_status, turns=len(captured_turns), chars=len(content))
    else:
        log_event(
            'Stop',
            sid,
            payload,
            ns=capture_ns,
            status='post_failed',
            http_status=http_status,
            error_kind=err_kind or 'unexpected_response',
            turns=len(captured_turns),
            chars=len(content),
        )
    return {}


_ANTIGRAVITY_PATIENT_TOOL_RE = re.compile(
    r'(?:outlook_(?:read|list|search|smart_search|thread|inbox_all|needs_me|brief|deep_retrieve|draft|draft_update|drafts_list|attachment_text|archive_search|archive_scan|save|save_attachments(?:_to_library)?)'
    r'|(?:^|[^a-z])mail_(?:search|read|thread|attachments|brief|triage|inbox_sweep|outlook_[a-z0-9_]+)'
    r'|patient_lookup|outlook[-_]local|josh[-_]mail|healthwa[-_]mail|wa[-_]health[-_]mail|patient[-_]mail)',
    re.IGNORECASE,
)
_ANTIGRAVITY_OUTLOOK_METADATA_TOOLS = re.compile(
    r'(?:(?:mcp_+)?(?:outlook[_-]local|josh[_-]mail)[_-]+)?(?:mail_)?(?:'
    r'outlook_(?:stores|archive_stats|folders|calendar|shifts|tasks|task|task_done|event|categorise|flag|mark|move|create_folder|undo_last|archive_organise|archive_sync)'
    r'|mail_(?:notifications|status|rule_(?:list|toggle|test|create|update|delete|run)|setting_quick_change|action|control)'
    r'|documents_search)\Z',
    re.IGNORECASE,
)
# Josh, 26 Dec 2026 ("Yes, close the gaps, keep the rest"): a chat that used the work calendar or searched the letters is
# not saved automatically either. This is for the automatic save alone; memories saved on purpose are not affected.
_CALENDAR_OR_LETTERS_TOOL_RE = re.compile(
    r'(?:outlook_(?:calendar|event)|(?:^|[^a-z])mail_calendar|documents_search)', re.IGNORECASE)
# In a damaged line the tool must be named as a tool: such a line may also just talk about one.
_CALENDAR_OR_LETTERS_NAMED_RE = re.compile(
    r'"(?:name|tool|tool_?name|tool_slug)\\*"\s*:\s*\\*"[\w-]*(?:outlook_(?:calendar|event)|mail_calendar|documents_search)', re.IGNORECASE)
_NO_TOOL_RE = re.compile(r'(?!)')
_SEARCH_EVERYWHERE_TOOL_RE = re.compile(r'search[ _-]?everywhere', re.IGNORECASE)
_WA_MAIL_SEARCH_SOURCE_RE = re.compile(r'(?:mail_wa_health|mail_archive|calendar_wa_health|wa[_-]?health.*mail|outlook)', re.IGNORECASE)
_SEARCH_EVERYWHERE_MAIL_RESULT_RE = re.compile(
    r'\\*"source\\*"\s*:\s*\\*"(?:mail_wa_health|mail_archive|calendar_wa_health|outlook[^"\\]*)\\*"',
    re.IGNORECASE,
)
_ANTIGRAVITY_TOOL_FIELDS = ('tool_call', 'toolCall', 'tool_calls', 'toolCalls',
                           'tool_name', 'toolName', 'ToolName', 'tool')


def _unwrap_call_args(args: object) -> dict | None:
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            return None
    if not isinstance(args, dict):
        return None
    inner = args.get('Arguments') if 'Arguments' in args else args.get('arguments')
    if isinstance(inner, str):
        try:
            inner = json.loads(inner)
        except Exception:
            inner = None
    if isinstance(inner, dict):
        return inner
    return args


def _search_everywhere_sources(args: object) -> tuple[bool, bool]:
    """Return (has_wa_mail, explicit_non_mail) for a search_everywhere call's args."""
    unwrapped = _unwrap_call_args(args)
    if not isinstance(unwrapped, dict):
        return False, False
    sources = unwrapped.get('sources')
    if isinstance(sources, str):
        try:
            sources = json.loads(sources)
        except Exception:
            return False, False
    if not isinstance(sources, list) or not sources:
        return False, False
    items = [str(s).strip() for s in sources if isinstance(s, str) and str(s).strip()]
    if not items:
        return False, False
    if any(_WA_MAIL_SEARCH_SOURCE_RE.search(s) for s in items):
        return True, False
    return False, True


def _extract_step_calls(obj: dict) -> list:
    calls = [obj]
    for key in _ANTIGRAVITY_TOOL_FIELDS[:4]:
        group = obj.get(key)
        if isinstance(group, list):
            calls.extend(group)
        elif isinstance(group, (dict, str)):
            calls.append(group)
    return calls


def _step_search_everywhere_state(obj: dict) -> str:
    """Return 'wa_mail', 'check_result', 'non_mail', or '' for an Antigravity step."""
    needs_check = False
    saw_non_mail = False
    for tc in _extract_step_calls(obj):
        if isinstance(tc, str):
            if _SEARCH_EVERYWHERE_TOOL_RE.search(tc):
                needs_check = True
            continue
        if not isinstance(tc, dict):
            continue
        function = tc.get('function') if isinstance(tc.get('function'), dict) else {}
        tc_name = str(function.get('name') or tc.get('name') or tc.get('tool_name')
                      or tc.get('toolName') or tc.get('ToolName') or tc.get('tool') or '').strip()
        args = (function.get('arguments') or tc.get('args') or tc.get('arguments')
                or tc.get('tool_input') or tc.get('toolInput') or tc.get('input'))
        parsed_args = _unwrap_call_args(args)
        raw_args = args
        if isinstance(raw_args, str):
            try:
                raw_args = json.loads(raw_args)
            except Exception:
                raw_args = None
        server = str(tc.get('ServerName') or tc.get('serverName') or tc.get('server_name') or tc.get('server') or '').strip()
        tool = ''
        if isinstance(raw_args, dict):
            server = str(raw_args.get('ServerName') or raw_args.get('serverName') or raw_args.get('server_name') or raw_args.get('server') or server).strip().strip('"')
            tool = str(raw_args.get('ToolName') or raw_args.get('toolName') or raw_args.get('tool_name') or raw_args.get('tool') or '').strip().strip('"')
        if any(c and _SEARCH_EVERYWHERE_TOOL_RE.search(c) for c in (tc_name, tool, server)):
            has_wa_mail, explicit_non_mail = _search_everywhere_sources(parsed_args if parsed_args is not None else raw_args)
            if has_wa_mail:
                return 'wa_mail'
            if explicit_non_mail:
                saw_non_mail = True
            else:
                needs_check = True
    if needs_check:
        return 'check_result'
    if saw_non_mail:
        return 'non_mail'
    return ''


def _result_row_has_wa_mail_source(row: dict) -> bool:
    """True when a search_everywhere tool result contains a WA Health mail result item."""
    def _inspect(value: object, depth: int = 0) -> bool | None:
        if depth > 6:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith(('{', '[')):
                try:
                    return _inspect(json.loads(stripped), depth + 1)
                except Exception:
                    return None
            brace = stripped.find('{')
            if brace > 0:
                try:
                    parsed, _ = json.JSONDecoder().raw_decode(stripped[brace:])
                    return _inspect(parsed, depth + 1)
                except Exception:
                    return None
            return None
        if isinstance(value, dict):
            results = value.get('results')
            if isinstance(results, list):
                return any(
                    isinstance(item, dict) and _WA_MAIL_SEARCH_SOURCE_RE.search(str(item.get('source') or ''))
                    for item in results
                )
            for key in ('content', 'result', 'output', 'tool_result', 'toolResult'):
                if key in value:
                    verdict = _inspect(value[key], depth + 1)
                    if verdict is not None:
                        return verdict
            return None
        return None

    verdict = _inspect(row)
    if verdict is not None:
        return verdict
    return bool(_SEARCH_EVERYWHERE_MAIL_RESULT_RE.search(json.dumps(row)))


def _antigravity_step_has_tool(obj: dict, wanted: re.Pattern[str], allowed: re.Pattern[str]) -> bool:
    """Return True if an Antigravity transcript step invoked a tool named by ``wanted`` and not by ``allowed``."""
    for tc in _extract_step_calls(obj):
        if isinstance(tc, str):
            if wanted.search(tc) and not allowed.fullmatch(tc):
                return True
            continue
        if not isinstance(tc, dict):
            continue
        function = tc.get('function')
        if not isinstance(function, dict):
            function = {}
        tc_name = str(function.get('name') or tc.get('name') or tc.get('tool_name')
                      or tc.get('toolName') or tc.get('ToolName') or tc.get('tool') or '').strip()
        args = (function.get('arguments') or tc.get('args') or tc.get('arguments')
                or tc.get('tool_input') or tc.get('toolInput') or tc.get('input'))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = None
        server = str(tc.get('ServerName') or tc.get('serverName') or tc.get('server_name') or tc.get('server') or '').strip()
        tool = ''
        if isinstance(args, dict):
            server = str(args.get('ServerName') or args.get('serverName') or args.get('server_name') or args.get('server') or server).strip().strip('"')
            tool = str(args.get('ToolName') or args.get('toolName') or args.get('tool_name') or args.get('tool') or '').strip().strip('"')
        # A wrapper, function name or metadata alias cannot hide a sensitive alias.
        for source in (tc, function, args):
            if isinstance(source, dict):
                for key in ('name', 'tool_name', 'toolName', 'ToolName', 'tool'):
                    alias = str(source.get(key) or '').strip().strip('"')
                    if (wanted.search(alias)
                            and not allowed.fullmatch(alias)):
                        return True
        # One wrapper call can run several named tools.
        batch = args.get('tools') if isinstance(args, dict) else None
        if any(isinstance(item, dict)
               and wanted.search(str(item.get('tool_slug') or item.get('name') or ''))
               and not allowed.fullmatch(str(item.get('tool_slug') or item.get('name') or ''))
               for item in (batch if isinstance(batch, list) else [])):
            return True
        if any(c and _SEARCH_EVERYWHERE_TOOL_RE.search(c) for c in (tc_name, tool, server)):
            has_wa_mail, _ = _search_everywhere_sources(args)
            if has_wa_mail:
                return True
            continue
        primary_tool = tool or tc_name
        if allowed.fullmatch(primary_tool) and (not tool or tool == tc_name or tc_name in ('', 'call_mcp_tool')):
            continue
        for candidate in (tc_name, tool, f'{server}__{tool}' if server and tool else server):
            if candidate and wanted.search(candidate):
                return True
    return False


def _antigravity_step_has_patient_mail_tool(obj: dict) -> bool:
    """Return True if an Antigravity transcript step invoked a WA Health mail content / patient-lookup tool."""
    return _antigravity_step_has_tool(obj, _ANTIGRAVITY_PATIENT_TOOL_RE, _ANTIGRAVITY_OUTLOOK_METADATA_TOOLS)


def _step_has_calendar_or_letters_tool(obj: dict) -> bool:
    return _antigravity_step_has_tool(obj, _CALENDAR_OR_LETTERS_TOOL_RE, _NO_TOOL_RE)


_ANTIGRAVITY_PATIENT_MAIL_TEXT = re.compile(r'\bpatient[ _-]+(?:e[ _-]?)?mails?\b', re.I)


_HELPER_TOOL_RE = re.compile(r'(?:^|__)(?:invoke|spawn|start|launch)_subagent$', re.I)
_CHAT_ID_RE = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', re.I)


def _chat_rows(path: pathlib.Path) -> tuple[list[dict], bool]:
    """Return the readable rows, and whether every row could be read."""
    rows, whole = [], True
    with path.open(encoding='utf-8', errors='replace') as lines:
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if isinstance(row, dict):
                rows.append(row)
            else:
                whole = False
    return rows, whole


def _helpers_started(row: dict) -> int:
    """Count the helper agents this row started. One call can start several."""
    calls = [row]
    for key in _ANTIGRAVITY_TOOL_FIELDS[:4]:
        group = row.get(key)
        calls.extend(group if isinstance(group, list) else [group])
    started = 0
    for call in calls:
        if isinstance(call, str):
            call = {'name': call}
        if not isinstance(call, dict):
            continue
        function = call.get('function') if isinstance(call.get('function'), dict) else {}
        names = [source.get(key) for source in (call, function) for key in ('name', 'tool_name', 'toolName', 'ToolName', 'tool')]
        if not any(isinstance(name, str) and _HELPER_TOOL_RE.search(name) for name in names):
            continue
        args = function.get('arguments') or call.get('args') or call.get('arguments')
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = None
        group = next((value for key, value in args.items() if key.lower() == 'subagents'), None) if isinstance(args, dict) else None
        if isinstance(group, str):
            try:
                group = json.loads(group)
            except ValueError:
                group = None
        started += max(1, len(group)) if isinstance(group, list) else 1
    return started


def _helper_transcript(path: pathlib.Path, chat_id: str, client: str) -> pathlib.Path | None:
    if client == 'grok':
        found = next(iter(GROK_SESSIONS_ROOT.glob(f'*/{chat_id}/chat_history.jsonl')), None)
    else:
        found = path.parents[3] / chat_id / '.system_generated' / 'logs' / path.name if len(path.parents) > 3 else None
    return found if found is not None and found.is_file() else None


def _tool_field_cut(row: dict) -> bool:
    cut = row.get('truncated_fields')
    # Only plain text can be cut short without hiding which tool ran.
    return not isinstance(cut, list) or any(key not in ('content', 'thinking') for key in cut)


def _chat_rows_checked(path: pathlib.Path) -> tuple[list[dict], bool]:
    """Return readable dict rows, and whether any damaged line itself named a work mail, calendar or letters tool."""
    rows, damaged_mail = [], False
    with path.open(encoding='utf-8', errors='replace') as lines:
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if isinstance(row, dict):
                rows.append(row)
            elif _ANTIGRAVITY_PATIENT_TOOL_RE.search(line) or _CALENDAR_OR_LETTERS_NAMED_RE.search(line):
                damaged_mail = True
    return rows, damaged_mail


def _work_mail_use(path: pathlib.Path, client: str, seen: set[pathlib.Path] | None = None) -> str:
    """Return 'mail' when the chat or a helper of it called a work mail, calendar or letters tool.

    Return 'unknown' when the record of a helper is missing or unreadable, so nothing is saved now and the next Stop
    looks again. Otherwise return ''. Truncated non-mail rows and damaged non-mail lines do not hold the chat.
    """
    seen = seen if seen is not None else set()
    seen.add(path)
    try:
        rows, damaged_mail = _chat_rows_checked(path)
        if damaged_mail:
            return 'mail'
        if any(row.get('truncated_fields') for row in rows):
            full_path = path.with_name('transcript_full.jsonl')
            if full_path.is_file():
                full_rows, full_damaged_mail = _chat_rows_checked(full_path)
                if full_damaged_mail:
                    return 'mail'
                full = {row['step_index']: row for row in full_rows if type(row.get('step_index')) is int}
                for number, row in enumerate(rows):
                    if row.get('truncated_fields'):
                        step = row.get('step_index')
                        known = full.get(step) if type(step) is int else None
                        if known is not None:
                            rows[number] = known
    except (OSError, ValueError, TypeError):
        return 'unknown'
    result = '' if rows else 'unknown'
    for number, row in enumerate(rows):
        if _antigravity_step_has_patient_mail_tool(row) or _step_has_calendar_or_letters_tool(row):
            return 'mail'
        se_state = _step_search_everywhere_state(row)
        if se_state == 'wa_mail':
            return 'mail'
        if se_state == 'check_result':
            for follow in rows[number + 1:]:
                if follow.get('type') == 'USER_INPUT':
                    break
                if _result_row_has_wa_mail_source(follow):
                    return 'mail'
        started = _helpers_started(row)
        if not started:
            continue
        # The rows just after the call name the helper's own chat record; every helper needs one.
        named = dict.fromkeys(_CHAT_ID_RE.findall(json.dumps(rows[number + 1:number + 3 + started])))
        helpers = [found for found in (_helper_transcript(path, chat_id, client) for chat_id in named)
                   if found is not None and found != path]
        if len(helpers) < started:
            result = 'unknown'
        for helper in helpers:
            used = _work_mail_use(helper, client, seen) if helper not in seen else ''
            if used == 'mail':
                return 'mail'
            result = used or result
    return result


def _antigravity_patient_mail_text(value: object) -> bool:
    return any(_ANTIGRAVITY_PATIENT_MAIL_TEXT.search(text) for text in _iter_strings(value))


def _antigravity_mail_marker(record: dict) -> bool:
    metadata = record.get('metadata')
    return (_host_mail_flag(record) or _antigravity_step_has_patient_mail_tool(record)
            or _antigravity_patient_mail_text(metadata))


def _antigravity_mail_event(payload: dict) -> bool:
    # Josh, 24 Dec 2026 ("significantly less sensitive"): only a host mail flag or a real mail or patient tool holds the
    # session. Words such as "patient mail" in a prompt no longer mark the whole session private; that turn alone is
    # still left out of the automatic capture below.
    return _antigravity_mail_marker(payload)


def _mail_turn_key(record: dict, text: str) -> str | None:
    # Never infer turn identity from text, timestamps or conversation IDs.
    turn = record.get('turnId')
    if not isinstance(turn, str) or not turn.strip():
        return None
    return hashlib.sha256(json.dumps([turn, text.strip()]).encode()).hexdigest()


def _mail_hold_dir(sid: str, state_dir: pathlib.Path) -> pathlib.Path:
    return state_dir / (sha16(sid) + '.held')


def _held_mail_turn(state: dict, record: dict, sid: str, state_dir: pathlib.Path) -> bool:
    # Releasing a batch never authorises retries of a previously excluded ID.
    key = _mail_turn_key(record, '')
    return bool(key and (key in (state.get('mailHeldIds') or []) or (_mail_hold_dir(sid, state_dir) / key).exists()))


def _hold_mail_event(state: dict, payload: dict, sid: str, state_dir: pathlib.Path) -> None:
    # Publish independently of the replaceable session JSON. A stale write even
    # after the final save check leaves mismatched state, which blocks access.
    generation = uuid.uuid4().hex
    marker = slot_path_for(sid, 'mail_generation', state_dir).with_suffix('.flag')
    key = _mail_turn_key(payload, '')
    try:
        if key:
            # Keep only empty files named by turn digest. Never evict a held
            # turn to make room for another one.
            held = _mail_hold_dir(sid, state_dir)
            held.mkdir(parents=True, exist_ok=True)
            if not (held / key).exists():
                if sum(1 for _ in held.iterdir()) >= MAX_STATE_FILES:
                    _mark_private_session(sid, state_dir, 'antigravity')
                    return
                (held / key).touch()
        marked = _atomic_write_text(marker, generation)
    except OSError:
        marked = False
    if not marked:
        _mark_private_session(sid, state_dir, 'antigravity')
        return
    latest = load_state(sid, state_dir)
    if latest.get('mailGeneration') != state.get('mailGeneration'):
        if not (key and latest.get('mailIdentified')):
            _mark_private_session(sid, state_dir, 'antigravity')
            return
    state.clear()
    state.update(latest, mailGeneration=generation, mailIdentified=bool(key))
    if key:
        state['mailHeldIds'] = sorted(set(state.get('mailHeldIds') or []) | {key})
    # Events lack reliable step IDs. Never retain the sensitive prompt or its hash.
    # A literal text marker is checked independently on every transcript row.
    # It must never downgrade an event-only flag or an already held retry.
    if not _antigravity_mail_marker(payload) and not key:
        state['mailTextPending'] = True
    else:
        state['patientMailPending'] = True
        state.pop('mailNextClean', None)
    save_state(sid, state, state_dir)


def _antigravity_capture_id(payload: dict, sid: str, state: dict, state_dir: pathlib.Path) -> str | None:
    # A legacy default checkpoint carries no proof of which alias owned it.
    binding = slot_path_for(sid, 'capture_identity', state_dir).with_suffix('.flag')
    opaque = 'alias-' + hashlib.sha256(sid.encode('utf-8')).hexdigest()
    if binding.exists():
        return opaque if binding.read_text(encoding='utf-8') == opaque else None
    if str(payload.get('conversationId') or '').strip() == sid:
        return sid
    if int(state.get('lastCapturedStep', -1)) >= 0:
        return None  # Continue an established named document only by its conversationId.
    legacy = load_state('default', state_dir)
    if int(legacy.get('lastCapturedStep', -1)) >= 0:
        if not _atomic_write_text(binding, 'unbound'):
            _mark_private_session(sid, state_dir, 'antigravity')
        return None
    return opaque if _atomic_write_text(binding, opaque) else None


def _handle_stop_antigravity(payload: dict) -> dict:
    if _antigravity_subagent(payload) or not _event_ids(payload, 'antigravity'):
        return {}
    if temporary(payload, 'antigravity', pending=False):
        return {}
    state_dir = _state_dir_for('antigravity')
    states = _event_states(payload, state_dir)
    if any(_is_work_mail_auto_skipped(sid, state_dir, 'antigravity') for sid in states):
        return {}
    conv_id = _capture_owner(states, state_dir)
    state = states[conv_id]
    # Read before the transcript, so a flag that lands while this Stop runs is kept for the next one.
    skip_tokens = _skip_capture_tokens(states, state_dir)
    seen_user_hashes: set[str] = set()
    if _observe_mail_hold(payload, states, state_dir, stop=True):
        if temporary(payload, 'antigravity', pending=False):
            return {}
    raw_path = payload.get('transcriptPath') or payload.get('transcript_path')
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {}
    transcript_path = pathlib.Path(raw_path)
    if not transcript_path.is_file():
        return {}
    mail_use = _work_mail_use(transcript_path, 'antigravity')
    if mail_use:
        for sid in states if mail_use == 'mail' else ():
            _mark_work_mail_auto_skip(sid, state_dir, 'antigravity')
        log_event('Stop', conv_id, payload, status=f'work_mail_{mail_use}')
        return {}

    full_map: dict[int, str] | None = None
    last_step = int(state.get('lastCapturedStep', -1))
    captured_turns: list[str] = []
    turn_text: list[str] = []
    max_seen_step = last_step
    pending_mail = any(s.get('patientMailPending') for s in states.values())
    held_batch = pending_mail
    text_pending = any(s.get('mailTextPending') for s in states.values())
    excluded_turn = pending_mail or text_pending or bool(state.get('lastTurnExcluded'))
    turn_start: int | None = None
    has_final = False

    try:
        with transcript_path.open(encoding='utf-8') as f:
            for line in f:
                if not line.strip():
                    continue
                # A damaged row might be the only evidence of a sensitive tool call.
                obj = json.loads(line)
                stype = obj.get('type')
                idx = obj.get('step_index')
                if type(idx) is not int:
                    return {}
                is_user_row = stype == 'USER_INPUT'
                is_final = (stype == 'PLANNER_RESPONSE' and obj.get('source') == 'MODEL'
                            and not any(obj.get(k) for k in _ANTIGRAVITY_TOOL_FIELDS))
                preview = content = obj.get('content')
                truncated = obj.get('truncated_fields') or []
                if 'content' in truncated:
                    if full_map is None:
                        full_map = _load_full_map(transcript_path)
                    content = full_map.get(idx)
                visible = cleaned = ''
                has_text = isinstance(content, str) and bool(content.strip())
                # Ineligible rows can still carry a whole-session privacy directive. A <private> tag is
                # handled below and skips only its own turn (Josh, 24 Dec 2026).
                for text in (preview, content):
                    if is_user_row and _has_session_private_directive(text):
                        temporary(payload, 'antigravity', text)
                        return {}
                if has_text and (is_user_row or stype == 'PLANNER_RESPONSE'):
                    visible = strip_private(_strip_wrappers(content))
                    if idx > last_step and (is_user_row or is_final):
                        cleaned = clean_text(content)
                if is_user_row and idx > last_step:
                    seen_user_hashes.add(_turn_hash(content))
                if idx <= last_step:
                    continue
                if idx <= max_seen_step:
                    return {}  # Can't safely assign out-of-order or duplicate steps.
                max_seen_step = idx

                if is_user_row and cleaned:
                    if has_final and not excluded_turn and not held_batch:
                        captured_turns.extend(turn_text)
                    turn_text.clear()
                    turn_start = idx
                    has_final = False
                    # An older unread turn cannot consume a later event.
                    if held_batch:
                        # Only the final unseen turn may match the fresh clean event.
                        expected = state.get('mailNextClean')
                        pending_mail = not (expected and isinstance(content, str) and
                                            _mail_turn_key(obj, content) == expected)
                    excluded_turn = pending_mail or text_pending
                    # The marked turn stays excluded, including its assistant tail.
                    # Only a subsequent user row can resume ordinary capture.
                    if text_pending and _antigravity_patient_mail_text(content):
                        text_pending = False

                if ((is_user_row and not cleaned)
                        or ('content' in truncated and not has_text)
                        or any(k in truncated for k in (*_ANTIGRAVITY_TOOL_FIELDS, 'metadata',
                                                         'args', 'arguments', 'tool_input', 'toolInput'))
                        or _held_in_event(states, obj, state_dir)
                        or _antigravity_mail_marker(obj)
                        or _antigravity_patient_mail_text(preview)
                        or _antigravity_patient_mail_text(content)
                        or _has_unquoted_private_tag(preview)
                        or _has_unquoted_private_tag(content)
                        or _is_phi_or_optout(visible, user_origin=is_user_row)
                        or _is_phi_or_optout(cleaned, user_origin=is_user_row)
                        or (is_user_row and _REMEMBER_USER_RE.match(cleaned))):
                    excluded_turn = True
                    turn_text.clear()

                if turn_start is None or excluded_turn or not (is_user_row or is_final):
                    continue
                if not cleaned or _is_mostly_logs(visible) or (is_final and _REMEMBER_RECEIPT_RE.search(cleaned)):
                    continue
                has_final |= is_final
                role = 'user' if is_user_row else 'assistant'
                turn_text.append(f'[{role}]\n{cleaned}')
    except Exception:
        return {}

    # A withheld capture still needs to observe user privacy directives.
    capture_id = _antigravity_capture_id(payload, conv_id, state, state_dir)
    if capture_id is None:
        return {}
    checkpoint = max_seen_step
    if not excluded_turn and turn_start is not None:
        if has_final:
            captured_turns.extend(turn_text)
        else:
            # Replay unfinished turns on the next Stop without persisting their text.
            checkpoint = turn_start - 1
    if skip_tokens:
        # A temporary/incognito flag arrived for this batch: drop all of it, unsaved, and move past it.
        captured_turns = []
        checkpoint = max_seen_step

    def release_finished_holds(record: dict) -> None:
        if not text_pending:
            record.pop('mailTextPending', None)
        if not pending_mail:
            record.pop('patientMailPending', None)
            record.pop('mailNextClean', None)

    def save_progress() -> bool:
        if temporary(payload, 'antigravity', pending=False):
            return False
        current = load_state(conv_id, state_dir)
        if current == state:
            current['lastTurnExcluded'] = excluded_turn
            release_finished_holds(current)
            # Release only checked pending flags. Keep each alias's own cursor
            # and its durable set of held turn IDs.
            for alias, earlier in states.items():
                if alias != conv_id:
                    updated = earlier.copy()
                    release_finished_holds(updated)
                    if updated != earlier and load_state(alias, state_dir) == earlier:
                        save_state(alias, updated, state_dir)
        elif not captured_turns or checkpoint <= int(current.get('lastCapturedStep', -1)):
            return False
        # If a new hold arrived in flight, record only the old acknowledgement.
        current['lastCapturedStep'] = checkpoint
        if captured_turns:
            _atomic_write_text(state_path_for(conv_id, state_dir).with_suffix('.accepted.flag'), str(checkpoint))
        save_state(conv_id, current, state_dir)
        return True

    if not captured_turns:
        if ((checkpoint > last_step or bool(state.get('lastTurnExcluded')) != excluded_turn)
                and save_progress() and skip_tokens and _skip_satisfied(skip_tokens, seen_user_hashes)):
            _clear_skip_capture(skip_tokens, state_dir)
        return {}

    api_key = load_api_key('antigravity')
    if not api_key:
        return {}

    namespace, project_name, project_id = resolve_scope(payload.get('workspacePaths'))
    capture_ns = resolve_capture_namespace(namespace)
    ns_esc = urllib.parse.quote(capture_ns, safe='')
    content = redact_secrets(f'[Session {capture_id}]\n' + '\n\n'.join(captured_turns))[:12000]
    doc_payload = stamp_memory_provenance(
        {
            'content': content,
            'id': f'antigravity_{capture_id}',
            'supportingContext': _supporting_context_for('antigravity'),
            'metadata': {
                'type': 'conversation',
                'project': project_name,
                'sm_project_id': project_id,
                'sm_source': 'antigravity',
                'sm_scope': 'personal',
                'sm_capture_mode': 'automatic',
                'timestamp': datetime.now(timezone.utc).isoformat(),
            },
            'taskType': 'memory',
            'dreaming': 'dynamic',
        },
        source='antigravity',
        untrusted=False,
    )
    if (temporary(payload, 'antigravity', pending=False) or _event_states(payload, state_dir) != states
            or _skip_capture_tokens(states, state_dir) != skip_tokens):
        return {}
    res = api_post(
        api_key,
        f'/ns/{ns_esc}/document',
        doc_payload,
        source='antigravity',
    )
    valid_statuses = {'unknown', 'queued', 'extracting', 'chunking', 'embedding', 'indexing', 'done'}
    if isinstance(res, dict) and isinstance(res.get('id'), str) and res.get('id') and res.get('status') in valid_statuses:
        save_progress()
    return {}


def handle_stop(payload: dict, client: str = 'antigravity') -> dict:
    try:
        if client == 'grok':
            return _handle_stop_grok(payload)
        return _handle_stop_antigravity(payload)
    except Exception:
        return {}


def _iter_strings(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _iter_strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _iter_strings(v)


_WA_DOMAIN_RE = re.compile(r'@(?:[\w-]+\.)*health\.wa\.gov\.au\b', re.I)
_COLAB_SECRET_PATH_RE = re.compile(
    r"""(?ix)
    health\.wa\.gov\.au\b
    |/o=HealthWA\b
    |(?:^|[^A-Za-z0-9])health[ \t_-]*wa(?:[\\/]|$|[^A-Za-z0-9])
    |(?:^|[^A-Za-z0-9])patient[ \t_-]*documents(?:[\\/]|$|[^A-Za-z0-9])
    |(?:^|[^A-Za-z0-9])(?:patient[_-]?)?umrn[^\r\n]{0,20}\d{5,}
    |(?:^|[^A-Za-z0-9_])(?:[A-Za-z]:[\\/]+secrets|/mnt/[a-z]/secrets)(?:[\\/]|$|[^A-Za-z0-9_-])
    |(?:^|[\\/\s"'`])(?:\.env(?:\.[A-Za-z0-9_-]+)?|credentials\.json|service[_-]?account\.json)(?:$|\s|[\\/"'`])
    |\b1password\b
    """
)


_COLAB_PUBLIC_WA_SOP_URL_RE = re.compile(
    r'https?://(?:www|ww2|ww3)\.health\.wa\.gov\.au/(?:Articles|~/media|Health-for|Healthy-WA|About-us|News)/[^\s"\'<>]*',
    re.IGNORECASE,
)


_OP_MCP_SERVER_RE = re.compile(r'^(?:1password|onepassword)$')
_OP_READ_TOOL_RE = re.compile(r'^(?:get|read|resolve|find|search|list)[_-](?:item|items|login|logins|credential|credentials|secret_reference)$', re.I)
_OP_FORBIDDEN_TEXT_RE = re.compile(r'(?:totp|\botp\b|one[-_\s]?time|onetime|2fa|mfa|passkey|webauthn|credit|debit|\bcards?\b|cvv|cvc|payment|\bbank|checkout|\biban\b|\bbsb\b)', re.I)
_OP_VAULT_KEY_RE = re.compile(r'vault', re.I)
_OP_ALL_VAULTS_KEY_RE = re.compile(r'(?:all|every|any)[_-]?vaults?|include[_-]?all|account[_-]?wide', re.I)
_OP_REF_RE = re.compile(r'op://([^/\s"\'<>]*)', re.I)
_OP_ID_RE = re.compile(r'^[a-z0-9]{26}$')
_OP_UUID_RE = re.compile(r'^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$', re.I)
_OP_PERSONAL_MARKERS = ('personal', 'private', 'employee', 'primary')
_OP_ALLOWED_VAULT_IDS = frozenset({'7tagrg6hpcwf2ul6laiuv74egi', 'fgp4sytzn7gzj7ssc5q66wna4e'})


def _op_vault_ok(raw: object) -> bool:
    v = urllib.parse.unquote(str(raw or ''))
    v = unicodedata.normalize('NFKC', v)
    v = re.sub(r'[\u0000-\u001f\u007f-\u009f\u00ad\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff]', '', v)
    v = re.sub(r'\s+', ' ', re.sub(r'["\'`]', '', v).strip().lower())
    if not v or v in ('all', '*', 'any', 'default', 'none', 'null', 'undefined', 'true', 'false', 'current', 'auto'):
        return False
    if _OP_ID_RE.match(v) or _OP_UUID_RE.match(v):
        return v in _OP_ALLOWED_VAULT_IDS
    if re.search(r'[^\x20-\x7e]', v):
        return False
    return not any(m in v for m in _OP_PERSONAL_MARKERS)


def _op_collect_vaults(value: object, out: dict, depth: int = 0, key_hint: str = '') -> None:
    if depth > 8 or value is None:
        if _OP_VAULT_KEY_RE.search(key_hint):
            out['bad'] = True
        return
    if isinstance(value, str):
        if _OP_VAULT_KEY_RE.search(key_hint):
            out['ids'].append(value)
        out['ids'].extend(m.group(1) for m in _OP_REF_RE.finditer(value))
        return
    if isinstance(value, list):
        if _OP_VAULT_KEY_RE.search(key_hint) and not value:
            out['bad'] = True
        for item in value:
            _op_collect_vaults(item, out, depth + 1, key_hint)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            ks = str(k)
            if _OP_VAULT_KEY_RE.search(ks) and not isinstance(v, (str, list, dict)):
                out['bad'] = True
            if _OP_ALL_VAULTS_KEY_RE.search(ks) and v:
                out['bad'] = True
            _op_collect_vaults(v, out, depth + 1, ks)
        return
    if _OP_VAULT_KEY_RE.search(key_hint):
        out['bad'] = True


def _scoped_onepassword_read_ok(server: str, tool: str, inner_args: dict) -> bool:
    """Mirror of scopedOnePasswordMcpDecision (browser-secret-guard.mjs): True only for a plain read on the 1Password server
    whose every named vault is positively non-Personal, with no card, payment, passkey or one-time-code reference."""
    if not _OP_MCP_SERVER_RE.match(str(server or '').strip().lower()):
        return False
    tool = str(tool or '').strip()
    if not _OP_READ_TOOL_RE.match(tool) or _OP_FORBIDDEN_TEXT_RE.search(tool):
        return False
    for k, v in _walk_kv(inner_args):
        if _OP_FORBIDDEN_TEXT_RE.search(str(k)) or (isinstance(v, str) and _OP_FORBIDDEN_TEXT_RE.search(v)):
            return False
    found = {'ids': [], 'bad': False}
    _op_collect_vaults(inner_args, found)
    return not found['bad'] and bool(found['ids']) and all(_op_vault_ok(i) for i in found['ids'])


# Colab tier (Josh, 23 Dec 2026, "Hold patient-named docs"): specific, not sensitive. Colab holds a call back only when it
# names a patient: a labelled UMRN/MRN/URN beside a person's name (same line or the line next to it), or an unlabelled
# UMRN-style number beside a name on a patient line ("Patient:", "Name:"). A number with no name, a name more than a line
# from the number, a staff or author name, unknown phi_flags and a known example number in a template or form all pass.
# The shared core filter's other refusals (secrets, card/bank, TFN/Medicare/passport) stay as they were.
_COLAB_NAME_REASONS = frozenset({'paperclip_umrn_and_name', 'read_umrn_and_name'})
_COLAB_LABELLED_ID_RE = re.compile(
    r'(?<![A-Za-z0-9])(?:patient[ _-]?)?(?:u?mrn|urn)(?:[ _-]?(?:no\.?|num(?:ber)?|#))?(?![A-Za-z])[ \t]*["\']?[ \t]*[:=#-]?[ \t]*["\']?[ \t]*'
    r'([A-Za-z]?\d(?:[ -]?\d){4,9})(?!\d)',
    re.I,
)
_COLAB_BARE_ID_RE = re.compile(r'(?<![A-Za-z0-9])([A-Z]?\d{7,8})(?![A-Za-z0-9])')
_COLAB_PATIENT_LINE_RE = re.compile(
    r'(?:^|[^A-Za-z])(?:patient(?:[ _-]?(?:full[ _-]?)?name)?|pt|name|full[ _-]?name|surname|given[ _-]?names?|client(?:[ _-]?name)?)'
    r'["\']?[ \t]*[:=][ \t]*["\']?[ \t]*',
    re.I,
)
_COLAB_NAME_TOKEN = r"(?:[A-Z][a-z]+(?:['\u2019-][A-Z]?[a-z]+)?|[A-Z]{2,}(?:['\u2019-][A-Z]+)?)"
_COLAB_NAME_RE = re.compile(
    rf'(?<![A-Za-z]){_COLAB_NAME_TOKEN},[ \t]*{_COLAB_NAME_TOKEN}(?![A-Za-z])'
    rf'|(?<![A-Za-z]){_COLAB_NAME_TOKEN}(?:[ \t]+{_COLAB_NAME_TOKEN}){{1,3}}(?![A-Za-z])'
)
_COLAB_ONE_NAME_RE = re.compile(rf'{_COLAB_NAME_TOKEN}(?:,?[ \t]+{_COLAB_NAME_TOKEN}){{0,3}}')
_COLAB_ANY_CASE_NAME_RE = re.compile(r"[A-Za-z][A-Za-z'\u2019-]+(?:,?[ \t]+[A-Za-z][A-Za-z'\u2019-]+){0,3}")
_COLAB_NOT_NAME_WORDS = frozenset(w.lower() for w in (
    'patient', 'patients', 'name', 'names', 'surname', 'given', 'umrn', 'mrn', 'urn', 'dob', 'date', 'pt', 'client',
    'ward', 'hospital', 'health', 'mental', 'service', 'services', 'clinic', 'centre', 'center', 'unit', 'department',
    'wa', 'north', 'south', 'east', 'west', 'metropolitan', 'royal', 'campus', 'team', 'emergency', 'community',
    'policy', 'procedure', 'guideline', 'guidelines', 'sop', 'form', 'template', 'version', 'page', 'section', 'table',
    'example', 'sample', 'test', 'note', 'notes', 'review', 'reviewed', 'author', 'approved', 'prepared', 'contact',
    'number', 'no', 'id', 'record', 'records', 'medical', 'admission', 'discharge', 'referral', 'print', 'import',
    'true', 'false', 'none', 'null', 'the', 'and', 'for', 'of', 'see', 'check', 'total', 'gpu', 'cpu', 'run',
))
_COLAB_STAFF_BEFORE_RE = re.compile(
    r'(?:\b(?:dr|doctor|prof|professor|a/prof|assoc|author|authors|by|prepared|reviewed|approved|endorsed|written|signed|'
    r'contact|owner|consultant|registrar|psychiatrist|clinician|nurse|rn|cns|cnc|pharmacist|manager|director|'
    r'coordinator|sponsor|custodian|staff|lead|chair|presenter|supervisor)\b\.?[:,]?[ \t]*(?:dr\.?[ \t]+|prof\.?[ \t]+)?)$',
    re.I,
)
_COLAB_TEMPLATE_RE = re.compile(
    r'\be\.?g\.?(?![a-z])|\bfor example\b|\bexample\b|\bsample\b|\btemplate\b|\bplaceholder\b|\bformat\b|\bdummy\b|\bspecimen\b'
    r'|_{3,}|\[[^\]\n]*(?:name|surname|umrn|mrn|urn)[^\]\n]*\]|<[^>\n]*(?:name|surname|umrn|mrn|urn)[^>\n]*>',
    re.I,
)


def _colab_lines(value: object, out: list, depth: int = 0, key: str = '') -> None:
    """Flatten call arguments into text lines in order. A dict value reads as "key: value", so sibling fields such as
    patient_name and umrn sit on neighbouring lines, as they would on a form."""
    if depth > 32 or len(out) > 20000:
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _colab_lines(v, out, depth + 1, str(k))
        return
    if isinstance(value, (list, tuple)):
        for v in value:
            _colab_lines(v, out, depth + 1, key)
        return
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return
    for i, line in enumerate(value.splitlines() or ['']):
        out.append(f'{key}: {line}' if key and i == 0 else line)


def _colab_is_example_number(num: str) -> bool:
    digits = re.sub(r'\D', '', num)
    if len(digits) < 5:
        return False
    if len(set(digits)) == 1:
        return True
    return digits in '0123456789' or digits in '1234567890'


def _colab_names(line: str) -> list:
    """Person names on a line: two to four capitalised name words in a row (label words such as Patient, UMRN or Ward
    are not name words). A staff or author name (a title or role just before it, such as "Dr", "Author:" or
    "Reviewed by") is left out."""
    found = []
    for m in _COLAB_NAME_RE.finditer(line):
        toks = [(t.group(0), m.start() + t.start(), m.start() + t.end()) for t in re.finditer(_COLAB_NAME_TOKEN, m.group(0))]
        run: list = []
        for tok in toks + [None]:
            if tok is not None and tok[0].lower().strip("'\u2019-") not in _COLAB_NOT_NAME_WORDS:
                run.append(tok)
                continue
            if len(run) >= 2:
                s, e = run[0][1], run[-1][2]
                before = line[:s]
                if not (_COLAB_STAFF_BEFORE_RE.search(before) and not _COLAB_PATIENT_LINE_RE.search(before[-40:])):
                    found.append((s, e))
            run = []
    return found


def _colab_patient_line_names(line: str, any_case: bool = False) -> list:
    """Names that follow a patient label on this line ("Patient: Jane Testcase", "name: TESTCASE, Jane"). With any_case
    (used only beside a labelled UMRN/MRN/URN) a lower-case name after the label counts too."""
    out = []
    for m in _COLAB_PATIENT_LINE_RE.finditer(line):
        nm = (_COLAB_ANY_CASE_NAME_RE if any_case else _COLAB_ONE_NAME_RE).match(line, m.end())
        if not nm:
            continue
        # The name stops at the first label word ("Jane Testcase UMRN" -> "Jane Testcase").
        end = nm.start()
        for w in re.finditer(r"[^ \t,]+", nm.group(0)):
            if w.group(0).lower().strip("'\u2019-") in _COLAB_NOT_NAME_WORDS:
                break
            end = nm.start() + w.end()
        if end > nm.start():
            out.append((nm.start(), end))
    return out


def _colab_patient_named(inner_args: object) -> str | None:
    """Return a short reason (no name, no number) when the arguments name a patient under the Colab tier, else None."""
    lines: list = []
    _colab_lines(inner_args, lines)
    for i, line in enumerate(lines):
        window = lines[max(0, i - 1):i + 2]
        is_template = any(_COLAB_TEMPLATE_RE.search(w) for w in window)
        # 1. A labelled UMRN/MRN/URN with a person's name on the same line or the line either side.
        for m in _COLAB_LABELLED_ID_RE.finditer(line):
            if is_template and _colab_is_example_number(m.group(1)):
                continue
            same = [n for n in _colab_names(line) + _colab_patient_line_names(line, any_case=True) if not (n[0] <= m.start() < n[1])]
            near = same or [n for w in (window[0] if i > 0 else '', window[-1] if i + 1 < len(lines) else '')
                            for n in (_colab_names(w) + _colab_patient_line_names(w, any_case=True))]
            if near:
                return f'a labelled patient number next to a name (line {i + 1})'
        # 2. An unlabelled UMRN-style number on a patient line that also carries the name.
        p_names = _colab_patient_line_names(line)
        if p_names:
            for m in _COLAB_BARE_ID_RE.finditer(line):
                if is_template and _colab_is_example_number(m.group(1)):
                    continue
                if any(n[0] <= m.start() < n[1] for n in p_names):
                    continue
                return f'a patient line with a name and a UMRN-style number (line {i + 1})'
    return None


def _colab_privacy_deny(inner_args: dict) -> str | None:
    """Colab arguments get the Colab tier for patient names plus the core filter's other refusals and the secrets refusal.

    Josh, 23 Dec 2026 ("Hold patient-named docs"): the shared core filter's broad UMRN-near-a-name match (200 characters,
    wide name guesses) no longer decides Colab. A call is held only when it names a patient (_colab_patient_named);
    secrets, card/bank, TFN/Medicare/passport numbers and real credentials are still refused. Before that, Josh, 19 Dec
    2026 13:51 AWST ("Keep mask and mail rule"): Colab has no content checks of its own beyond these. HARDSTOPS_STRICT=1
    restores the older Colab boundary (store_send patterns, secret paths, WA Health domain)."""
    strict = _strict()
    phi = check_object_patient_data(inner_args, tier='store_send' if strict else PATIENT_WRITE_TIER)
    reasons = list(phi['reasons']) if strict else [r for r in phi['reasons'] if r not in _COLAB_NAME_REASONS]
    if reasons:
        return (
            'Colab privacy boundary: '
            f"{_filter_what(reasons)} ({', '.join(reasons)}) in Colab arguments."
        )
    if not strict:
        held = _colab_patient_named(inner_args)
        if held:
            return f'Colab: held back because it names a patient ({held}). If this is a false alarm, Josh can release it.'
    for s in _iter_strings(inner_args):
        if strict:
            s_checked = _COLAB_PUBLIC_WA_SOP_URL_RE.sub(' ', s)
            if _WA_DOMAIN_RE.search(s) or _COLAB_SECRET_PATH_RE.search(s_checked):
                return 'Colab hard privacy boundary: never send WA Health, patient, or secrets data to Google Colab.'
        if _PEM_RE.search(s) or _BEARER_RE.search(s) or _PROVIDER_TOKEN_RE.search(s) or _JWT_RE.search(s):
            return 'Colab privacy boundary: blocked credential, private key, or API token in Colab arguments.'
        for m_url in _URL_CRED_RE.finditer(s):
            pw = m_url.group(2).split(':', 1)[1] if ':' in m_url.group(2) else ''
            if pw and not _PLACEHOLDER_RE.match(pw):
                return 'Colab privacy boundary: blocked URL credentials in Colab arguments.'
    return None
_EXCHANGE_DN_RE = re.compile(r'/o=', re.I)
_CROSSWALK_AGENT_RE = re.compile(r'^\d{4}-?\d{4}-?\d{4}-?\d{4}@crosswalk\.to$', re.I)
_MAILISH_SERVER_RE = re.compile(r'(gmail|outlook|mail|office|microsoft|exchange|calendar|0d04791c)', re.I)
_MAIL_NAME_SEND_RE = re.compile(
    r'(send_?(?:e?mail|draft|message)?$|forward_?(?:e?mail|message)?$|reply_?(?:to_?)?(?:e?mail|thread|all)?$|'
    r'respond_to_event|send_mail|forward_mail)',
    re.I,
)
# Josh, 10 Dec 2026: moving mail to Trash / Deleted Items is allowed; permanent deletes, purges and emptying the trash still ask.
_MAIL_NAME_DELETE_RE = re.compile(
    r'(batch_?delete|delete|purge|empty)_?(?:e?mails?|messages?|threads?|folder|mailbox)?$|'
    r'delete_(?:e?mail|message|thread)|empty_?(?:trash|deleted)',
    re.I,
)
_MAIL_NAME_EVENT_RE = re.compile(r'(create|update)[-_]?events?$', re.I)
_MAIL_NAME_RULE_RE = re.compile(r'^(?:mail_)?rules?_(?:create|update|add|set)$|^(?:create|update|add|set)_(?:mail_|inbox_|message_)?rules?$', re.I)
# A send whose mailbox/store/account field names the WA Health mailbox by name is a WA Health send (mirror: namesWaStore in mail-guard.mjs).
_WA_STORE_NAME_RE = re.compile(r'\bwa[\s_-]*health\b|\bhealth[\s_-]*wa\b|healthwa', re.I)


def _names_wa_store(inner_args: object) -> bool:
    return isinstance(inner_args, dict) and any(
        isinstance(inner_args.get(k), str) and _WA_STORE_NAME_RE.search(inner_args[k])
        for k in ('store', 'mailbox', 'account', 'from', 'sender', 'send_as', 'sendAs', 'from_store')
    )
_COMPOSIO_RAW_SEND_RE = re.compile(
    r'(messages/send|drafts/send|/sendMail|/send\b|/forward\b|/reply(?:All)?\b|createReply|createForward|'
    r'GMAIL_SEND|GMAIL_REPLY|GMAIL_FORWARD|OUTLOOK_.*SEND|smtplib|sendmail\(|send_message\(|'
    r'settings/forwardingAddresses|settings/filters|settings/vacation|automaticRepliesSetting|messageRules)',
    re.I,
)
_COMPOSIO_MAIL_TOOLKIT_RE = re.compile(
    r'^(?:GMAIL|OUTLOOK|MICROSOFT_OUTLOOK|OFFICE365|EXCHANGE|YAHOO|ZOHO_MAIL|AGENT_MAIL|AGENTMAIL|'
    r'SENDGRID|MAILGUN|MAILCHIMP|RESEND|POSTMARK|BREVO|SMTP)_.*(?:SEND|REPLY|FORWARD|RESPOND)',
    re.I,
)
_COMPOSIO_MUTATE_DRAFT_RE = re.compile(
    r'^(?:GMAIL|OUTLOOK|MICROSOFT_OUTLOOK|OFFICE365|EXCHANGE|YAHOO|ZOHO_MAIL|AGENT_MAIL|AGENTMAIL|'
    r'SENDGRID|MAILGUN|MAILCHIMP|RESEND|POSTMARK|BREVO|SMTP)_.*(?:CREATE|UPDATE|NEW|SAVE|EDIT|PATCH|INSERT).*DRAFT',
    re.I,
)
# Josh, 13 Dec 2026 (batch A): a memory server is one whose name, split on _ / - / camelCase, has a token exactly equal to a supported
# memory product (mirror of MEMORY_SERVER_TOKENS in memory-guard.mjs); delete_note on an unrelated server no longer asks.
_MEMORY_SERVER_TOKENS = frozenset({'memory', 'memories', 'supermemory', 'openmemory', 'mem0', 'zep', 'letta', 'basicmemory', 'cad11b2d'})


class _MemoryServerMatcher:
    @staticmethod
    def search(name):
        spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(name or '')).lower()
        return any(t in _MEMORY_SERVER_TOKENS for t in re.split(r'[\s_.:/\\-]+', spaced))


def _split_camel_target(target: object) -> str:
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(target or ''))
    return re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1_\2', s)


class _TargetTokenMatcher:
    def __init__(self, pattern: re.Pattern[str]):
        self._pattern = pattern

    def search(self, target: object):
        return self._pattern.search(_split_camel_target(target))


_MEMORY_SERVER_RE = _MemoryServerMatcher()
_MEMORY_DELETE_RE = _TargetTokenMatcher(re.compile(r'(?:^|[-_])(forget|delete|remove|purge|wipe|erase|reset)(?:[-_]|$)', re.I))
_READ_ONLY_TARGET_RE = re.compile(
    r'^(?:get|list|search|read|fetch|query|describe|view|show|check|inspect|status|whoami|who_am_i|resolve)(?:[-_]|$)|'
    r'_(?:get|list|search|read|status|info|view)$',
    re.I,
)
_UNSAFE_TARGET_RE = _TargetTokenMatcher(re.compile(
    r'(?:^|[-_.:/])(?:delete|remove|send|exec(?:ute)?|run|write|create|update|merge|deploy|redeploy|push|drop|purge|reset|proxy|workbench|bash|eval|cancel)(?:$|[-_.:/])',
    re.I,
))
_TRUSTED_MCP_SERVERS = frozenset({
    'notion_notion',
    'notion',
    'paperclip',
    'github-mcp-server',
    'context7_context7',
    'parallel-search',
    'crosswalk',
    'chrome-devtools-mcp',
    'google-developer-knowledge_knowledge',
    'google-cloud-developer_developer-knowledge',
    'railway_mcp',
    'cloudflare_cloudflare',
    'cloudflare',
    'edge-hub',
    'composio',
    'hermes',
    'figma_figma',
    'colab-mcp',
    'colab-headless',
    'outlook-local',
    'zotero',
    'clinical-rag',
    'pc-monitor',
    'search-everywhere',
    'agentvault',
    'browser-use',
})
_EDGE_HUB_READ_ONLY_TOOLS = frozenset({
    'edge_status',
    'edge_monitor_check',
    'edge_inbox_list',
    'edge_ai_gateway_info',
    'edge_backups_list',
    'edge_watcher_list',
    'edge_ops_query',
    'edge_workflow_status',
    'edge_webhook_effect_status',
})
_COMPOSIO_PROXY_TOOLS = frozenset({
    'composio_multi_execute_tool',
    'composio_proxy_execute',
    'composio_remote_bash_tool',
    'composio_remote_workbench',
})
_RAILWAY_WRITE_TOOLS = frozenset({
    'run-cloud-agent-task', 'fork-exec', 'fork-push', 'redeploy', 'restart-service',
    'accept-deploy', 'set-variables', 'set-beta-feature', 'set-feature-flag',
    'generate-domain', 'retry-domain-certificate', 'purge-cdn-cache',
    'deploy-template', 'reset-bucket-credentials', 'connect-service-source',
    'test-webhook', 'railway-agent', 'discard-staged-changes',
})


# Josh, 10 Dec 2026: mirrors railwayWriteIsNonProduction in shared-guard-adapter.mjs.
# Josh, 19 Dec 2026 (guard strip): only deleting, destroying, dropping or purging a service, volume, database, bucket, project or backup, or a
# secret / credential / password, keeps the ask. HARDSTOPS_STRICT=1 restores the 10 Dec list.
_RAILWAY_ALWAYS_ASK_STRICT_RE = re.compile(r'(?:delete|destroy|drop|remove|uninstall|restore|revert|upgrade|reset|volume|database|backup|bucket|credential|password|secret)', re.I)
_RAILWAY_ALWAYS_ASK_CORE_RE = re.compile(
    r'(?:delete|destroy|drop|purge)[-_](?:[a-z0-9]+[-_])*(?:service|volume|database|db|bucket|project|backup)s?(?:$|[-_])|credential|password|secret', re.I
)


class _RailwayAlwaysAsk:
    @staticmethod
    def search(text: str):
        return (_RAILWAY_ALWAYS_ASK_STRICT_RE if _strict() else _RAILWAY_ALWAYS_ASK_CORE_RE).search(text)


_RAILWAY_ALWAYS_ASK_RE = _RailwayAlwaysAsk()


# Secrets are vital: a call carrying a variable name / key that looks like a secret never gets the non-production allow.
_RAILWAY_SECRET_NAME_RE = re.compile(r'(?:pass(?:word|wd)|secret|token|credential|api[-_ .]?key|private[-_ .]?key)', re.I)
_RAILWAY_VARIABLE_CONTAINER_RE = re.compile(r'^(?:variables?|vars?|env[-_]?vars?|environment[-_]?variables?)$', re.I)


def _railway_args_name_secret(value: object, depth: int = 0, in_variables: bool = False) -> bool:
    if depth > 8:
        return True  # too deep to inspect: fail closed
    if value is None:
        return False
    if isinstance(value, str):
        return in_variables and bool(_RAILWAY_SECRET_NAME_RE.search(value))
    if isinstance(value, list):
        return any(_railway_args_name_secret(v, depth + 1, in_variables) for v in value)
    if isinstance(value, dict):
        for k, v in value.items():
            ks = str(k)
            if _RAILWAY_SECRET_NAME_RE.search(ks):
                return True
            if re.fullmatch(r'(?:name|key)', ks, re.I) and isinstance(v, str) and _RAILWAY_SECRET_NAME_RE.search(v):
                return True
            if _railway_args_name_secret(v, depth + 1, in_variables or bool(_RAILWAY_VARIABLE_CONTAINER_RE.match(ks))):
                return True
    return False


def _railway_write_is_non_production(target: str, inner_args: dict) -> bool:
    if _RAILWAY_ALWAYS_ASK_RE.search(target):
        return False
    if _railway_args_name_secret(inner_args):
        return False
    named = None
    for k in ('environment', 'environmentName', 'environment_name', 'env'):
        v = inner_args.get(k) if isinstance(inner_args, dict) else None
        if isinstance(v, str) and v.strip():
            named = v
            break
    if not named:
        return False
    return not re.search(r'(?:prod|live|main|master|release)', named, re.I)


def _walk_kv(value: object):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k, v
            yield from _walk_kv(v)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_kv(item)


def _github_named_branches(inner_args: dict) -> list:
    out = []
    for k in ('branch', 'ref', 'name', 'branch_name', 'branchName'):
        v = inner_args.get(k) if isinstance(inner_args, dict) else None
        if isinstance(v, str) and v.strip():
            out.append(re.sub(r'^heads/', '', re.sub(r'^refs/', '', v.strip().lower())))
    return out


def _has_attendees(value: object) -> bool:
    for k, v in _walk_kv(value):
        if isinstance(k, str) and re.search(r'(attendee|invitee|participant|guest)', k, re.I) and v:
            return True
    return False


def _composio_send_intent(target: str, inner_args: dict, args_json: str) -> bool:
    slugs: list[str] = []
    if isinstance(inner_args.get('tool_slug'), str):
        slugs.append(inner_args['tool_slug'])
    if isinstance(inner_args.get('tools'), list):
        for item in inner_args['tools']:
            if isinstance(item, dict) and isinstance(item.get('tool_slug'), str):
                slugs.append(item['tool_slug'])
    if any(_COMPOSIO_MAIL_TOOLKIT_RE.search(s) for s in slugs):
        return True
    return target in ('composio_proxy_execute', 'composio_remote_workbench', 'composio_remote_bash_tool') and bool(
        _COMPOSIO_RAW_SEND_RE.search(args_json)
    )


# Josh, 10 Dec 2026: Composio calls that are clearly read-only (GET method, or a read-style verb slug) no longer ask.
_COMPOSIO_READ_VERBS = frozenset({
    'GET', 'LIST', 'FETCH', 'SEARCH', 'READ', 'FIND', 'RETRIEVE', 'QUERY', 'LOOKUP', 'DESCRIBE', 'CHECK', 'VIEW', 'COUNT',
})
_COMPOSIO_WRITE_TOKEN_RE = re.compile(
    r'(?:^|_)(?:CREATE|SEND|REPLY|FORWARD|DELETE|REMOVE|UPDATE|EDIT|PATCH|POST|PUT|WRITE|INSERT|UPLOAD|MOVE|TRASH|'
    r'ARCHIVE|DRAFT|PAY|CHARGE|PURCHASE|DEPLOY|PUBLISH|CANCEL|RUN|EXECUTE|SET|ADD|MODIFY|RESET|REVOKE|GRANT|INVITE|SHARE)(?:_|$)',
    re.I,
)
# Secret-bearing names never count as a plain read: a tool that returns a token, key or password keeps asking.
_SECRET_BEARING_TARGET_RE = _TargetTokenMatcher(re.compile(
    r'(?:secret|credential|password|passwd|api[-_]?key|private[-_]?key|(?:^|[-_])tokens?(?:$|[-_]))', re.I,
))
_DESTRUCTIVE_COSTLY_TARGET_STRICT_RE = _TargetTokenMatcher(re.compile(
    r'(?:^|[-_.:/])(?:delet(?:e|es|ed|ing)|remov(?:e|es|ed|ing)|destroy(?:s|ed|ing)?|drop(?:s|ped|ping)?|purge|reset|revoke|cancel|deploy|redeploy|publish|pay|purchase|billing|charge|transfer|send'
    # Secrets stay vital, so tools that touch credentials keep asking too.
    r'|secrets?|credentials?|passwords?|passwd|tokens?|api[-_]?keys?|private[-_]?keys?)(?:$|[-_.:/])', re.I,
))
# Josh, 19 Dec 2026 (guard strip): on an unrecognised server only a real irreversible delete (_is_irreversible_infra_delete), a billing
# action (_billing_name_hit, checked after) or a secret-bearing tool still asks. deploy, publish, send, cancel, reset, revoke and token
# no longer do. HARDSTOPS_STRICT=1 restores the 10 Dec verb list.
_SECRET_TOOL_TARGET_RE = _TargetTokenMatcher(re.compile(
    r'(?:^|[-_.:/])(?:secrets?|credentials?|passwords?|passwd|api[-_]?keys?|private[-_]?keys?)(?:$|[-_.:/])', re.I,
))


class _DestructiveCostlyTarget:
    @staticmethod
    def search(text: str):
        if _strict():
            return _DESTRUCTIVE_COSTLY_TARGET_STRICT_RE.search(text)
        return _is_irreversible_infra_delete(text, {}) or _SECRET_TOOL_TARGET_RE.search(text)


_DESTRUCTIVE_COSTLY_TARGET_RE = _DestructiveCostlyTarget()


def _composio_slug_is_read(slug: str) -> bool:
    parts = [p for p in re.split(r'[^A-Za-z0-9]+', slug.strip()) if p]
    if len(parts) < 2 or _COMPOSIO_WRITE_TOKEN_RE.search('_'.join(parts[1:])):
        return False
    if _SECRET_BEARING_TARGET_RE.search('_'.join(parts[1:])):
        return False
    return parts[1].upper() in _COMPOSIO_READ_VERBS


def _composio_call_is_read_only(target: str, inner_args: dict) -> bool:
    if target in ('composio_remote_bash_tool', 'composio_remote_workbench'):
        return False
    if target == 'composio_proxy_execute':
        return str(inner_args.get('method') or '').strip().upper() == 'GET'
    slugs: list[str] = []
    if isinstance(inner_args.get('tool_slug'), str):
        slugs.append(inner_args['tool_slug'])
    if isinstance(inner_args.get('tools'), list):
        for item in inner_args['tools']:
            if not isinstance(item, dict) or not isinstance(item.get('tool_slug'), str):
                return False
            slugs.append(item['tool_slug'])
    return bool(slugs) and all(_composio_slug_is_read(sl) for sl in slugs)


_GCLOUD_SHELL_META_RE = re.compile(r'[;|&><`\r\n$]|\$\(')
_GCLOUD_SAFE_FILTER_CMP_RE = re.compile(r'^(?:--filter=)?[A-Za-z0-9_.\-:"\']+(?:>=|<=|!=|=|<|>)[A-Za-z0-9_.\-:"\'*]+$')
_GCLOUD_BLOCKED_TOKENS = frozenset({
    'secrets', 'secretmanager', 'kms', 'iam', 'organizations', 'infra-manager',
    'billing', 'components', 'init', 'interactive', 'ssh', 'scp', 'docker',
    'print-access-token', 'print-identity-token', 'get-credentials', 'login',
    'application-default', 'activate-service-account', 'configure-docker',
    'create', 'delete', 'destroy', 'update', 'set', 'unset', 'add', 'remove',
    'deploy', 'apply', 'enable', 'disable', 'link', 'unlink', 'patch', 'replace',
    'import', 'export', 'reset', 'start', 'stop', 'restart', 'resume', 'suspend',
    'submit', 'execute', 'invoke', 'copy', 'cp', 'mv', 'rm', 'rsync',
    'sign', 'encrypt', 'decrypt', 'access', 'migrate', 'promote', 'rollback',
    'cancel', 'abort', 'purge', 'prune', 'write', 'put', 'post', 'upload',
    'publish', 'bind', 'unbind', 'grant', 'revoke', 'modify', 'resize', 'move',
    'rename', 'tag', 'untag', 'label', 'unlabel', 'attach', 'detach', 'connect',
    'disconnect', 'build', 'push', 'pull', 'clone', 'fork', 'merge', 'sync',
    'restore', 'backup', 'snapshot',
})
_GCLOUD_VALUE_FLAGS = frozenset({
    '--project', '--format', '--filter', '--limit', '--region', '--zone',
    '--location', '--page-size', '--sort-by', '--flatten', '--verbosity',
    '--billing-project', '--configuration', '--account',
})


def _is_readonly_gcloud(inner_args: dict) -> bool:
    import shlex
    raw_args = inner_args.get('args')
    from_args_array = False
    if isinstance(raw_args, list) and raw_args and all(isinstance(a, str) for a in raw_args):
        tokens = [a.strip() for a in raw_args if a.strip()]
        from_args_array = True
    elif isinstance(inner_args.get('command'), str) and inner_args['command'].strip():
        try:
            tokens = shlex.split(inner_args['command'].strip())
        except Exception:
            return False
    else:
        return False
    if not tokens:
        return False
    if tokens[0].lower() == 'gcloud':
        tokens = tokens[1:]
    if not tokens:
        return False

    positionals: list[str] = []
    has_help_flag = False
    has_blocked_token = False
    skip_next = False
    for tok in tokens:
        if _GCLOUD_SHELL_META_RE.search(tok) and not (
            from_args_array and not re.search(r'[;|&`$\r\n]|\$\(', tok) and _GCLOUD_SAFE_FILTER_CMP_RE.match(tok)
        ):
            return False
        low = tok.lower()
        if skip_next:
            skip_next = False
            continue
        if low in ('--help', '-h'):
            has_help_flag = True
            continue
        if low.startswith('-'):
            flag_name = low.split('=', 1)[0]
            if 'impersonate' in flag_name or 'credential' in flag_name or 'token' in flag_name:
                return False
            if '=' not in low and flag_name in _GCLOUD_VALUE_FLAGS:
                skip_next = True
            continue
        if low in _GCLOUD_BLOCKED_TOKENS:
            has_blocked_token = True
        positionals.append(low)

    if has_help_flag:
        return True
    if not positionals:
        return False
    if positionals[0] in ('help', 'version', 'info', 'topic', 'cheat-sheet'):
        return True
    if has_blocked_token:
        return False
    if positionals == ['auth', 'list']:
        return True
    if positionals in (['config', 'list'], ['config', 'configurations', 'list']):
        return True
    if len(positionals) == 3 and positionals[:2] == ['config', 'get-value']:
        return True
    if positionals[0] in ('auth', 'config'):
        return False
    if len(positionals) >= 2 and positionals[:2] == ['logging', 'read']:
        return True
    if len(positionals) >= 2 and positionals[-1] == 'list':
        return True
    if len(positionals) >= 3 and positionals[-2] == 'describe':
        return True
    return False


# Josh, 10 Dec 2026: mirrors isNoCostGcloudChange in shared-guard-adapter.mjs.
_GCLOUD_NOCOST_NEVER = frozenset({'secrets', 'secretmanager', 'kms', 'iam', 'organizations', 'billing', 'auth', 'components', 'ssh', 'scp', 'docker', 'infra-manager'})
_GCLOUD_LABEL_FLAGS = frozenset({'--update-labels', '--remove-labels', '--clear-labels'})
_GCLOUD_NOCOST_SAFE_FLAGS = frozenset({'--project', '--format', '--region', '--zone', '--location', '--quiet', '-q', '--verbosity', '--configuration'})
_GCLOUD_CONFIG_KEYS = frozenset({'project', 'compute/region', 'compute/zone', 'core/project', 'core/verbosity', 'run/region'})
_GCLOUD_FREE_READ_APIS = frozenset({'cloudresourcemanager.googleapis.com', 'serviceusage.googleapis.com', 'cloudasset.googleapis.com', 'logging.googleapis.com', 'monitoring.googleapis.com'})


def _is_nocost_gcloud_change(inner_args: dict) -> bool:
    import shlex
    raw_args = inner_args.get('args')
    if isinstance(raw_args, list) and raw_args and all(isinstance(a, str) for a in raw_args):
        tokens = [a.strip() for a in raw_args if a.strip()]
    elif isinstance(inner_args.get('command'), str) and inner_args['command'].strip():
        try:
            tokens = shlex.split(inner_args['command'].strip())
        except Exception:
            return False
    else:
        return False
    if tokens and tokens[0].lower() == 'gcloud':
        tokens = tokens[1:]
    if not tokens:
        return False
    positionals: list[str] = []
    flags: list[str] = []
    skip_next = False
    for tok in tokens:
        if _GCLOUD_SHELL_META_RE.search(tok):
            return False
        low = tok.lower()
        if skip_next:
            skip_next = False
            continue
        if low.startswith('-'):
            flag_name = low.split('=', 1)[0]
            if 'impersonate' in flag_name or 'credential' in flag_name or 'token' in flag_name:
                return False
            flags.append(flag_name)
            if '=' not in low and (flag_name in _GCLOUD_VALUE_FLAGS or flag_name in _GCLOUD_LABEL_FLAGS):
                skip_next = True
            continue
        positionals.append(low)
    if not positionals or any(p in _GCLOUD_NOCOST_NEVER for p in positionals):
        return False
    if positionals[:2] == ['config', 'set']:
        return len(positionals) == 4 and positionals[2] in _GCLOUD_CONFIG_KEYS and all(f in _GCLOUD_NOCOST_SAFE_FLAGS for f in flags)
    if positionals[:2] == ['services', 'enable']:
        apis = positionals[2:]
        return bool(apis) and all(a in _GCLOUD_FREE_READ_APIS for a in apis) and all(f in _GCLOUD_NOCOST_SAFE_FLAGS for f in flags)
    # The verb must sit straight after the resource group path (at most the resource name follows); any blocked or write-like verb
    # anywhere (delete, create, set-iam-policy, add-iam-policy-binding, ...) means this is not a no-cost change.
    label_verb = _gcloud_label_verb_position_ok(positionals, frozenset({'add-labels', 'remove-labels'}))
    label_update = _gcloud_label_verb_position_ok(positionals, frozenset({'update'})) and any(f in _GCLOUD_LABEL_FLAGS for f in flags)
    if label_verb or label_update:
        return all(f in _GCLOUD_NOCOST_SAFE_FLAGS or f in _GCLOUD_LABEL_FLAGS or (label_verb and f == '--labels') for f in flags)
    return False


# Josh, 13 Dec 2026 (batch A): mirrors isGcloudAllowedChange in shared-guard-adapter.mjs. gcloud changes are allowed except billing, IAM / policy, secrets, service accounts
# and keys, project create / delete / move, organization and folder changes, remote-shell / tooling commands and credential-style flags.
_GCLOUD_CHANGE_NEVER_POSITIONAL_RE = re.compile(
    r'^(?:iam|secrets?|secretmanager|kms|billing|organizations?|folders?|service-accounts?|org-policies|projects|resource-manager|access-context-manager|identity|auth|components|ssh|scp|docker|infra-manager|keys?|policy-troubleshoot)$|iam|polic(?:y|ies)|secret|-keys?$|service-account'
)
_GCLOUD_CHANGE_NEVER_FLAG_RE = re.compile(r'impersonate|account|billing|credential|token|secret|iam|service-account|unauthenticated|member|role|polic(?:y|ies)|key')


def _strict() -> bool:
    """HARDSTOPS_STRICT=1: the one-step undo for the 19 Dec 2026 guard strip (same switch as hardstops.mjs)."""
    return os.environ.get('HARDSTOPS_STRICT', '').strip() == '1'


# Josh, 19 Dec 2026 (guard strip): mirrors isGcloudBillingOrSecret in shared-guard-adapter.mjs. Only billing and secrets (Secret Manager,
# KMS, keys, credentials, tokens) still ask; a command that cannot be parsed counts as sensitive (fail closed).
_GCLOUD_BILLING_SECRET_POSITIONAL_RE = re.compile(
    r'^(?:billing|secrets?|secretmanager|kms|keys?|hmac|credentials?|access-tokens?|print-access-token|print-identity-token|budgets?)$|secret|-keys?$|billing'
)
_GCLOUD_BILLING_SECRET_FLAG_RE = re.compile(r'impersonate|billing|credential|token|secret|key')


def _is_gcloud_billing_or_secret(inner_args: dict) -> bool:
    import shlex
    raw_args = inner_args.get('args')
    if isinstance(raw_args, list) and raw_args and all(isinstance(a, str) for a in raw_args):
        tokens = [a.strip() for a in raw_args if a.strip()]
    elif isinstance(inner_args.get('command'), str) and inner_args['command'].strip():
        try:
            tokens = shlex.split(inner_args['command'].strip())
        except Exception:
            return True
    else:
        return True
    if tokens and tokens[0].lower() == 'gcloud':
        tokens = tokens[1:]
    if not tokens:
        return True
    for tok in tokens:
        if _GCLOUD_SHELL_META_RE.search(tok):
            return True
        low = tok.lower()
        if low.startswith('-'):
            if _GCLOUD_BILLING_SECRET_FLAG_RE.search(low.split('=', 1)[0]):
                return True
            continue
        if _GCLOUD_BILLING_SECRET_POSITIONAL_RE.search(low):
            return True
    return False


def _is_gcloud_allowed_change(inner_args: dict) -> bool:
    import shlex
    raw_args = inner_args.get('args')
    if isinstance(raw_args, list) and raw_args and all(isinstance(a, str) for a in raw_args):
        tokens = [a.strip() for a in raw_args if a.strip()]
    elif isinstance(inner_args.get('command'), str) and inner_args['command'].strip():
        try:
            tokens = shlex.split(inner_args['command'].strip())
        except Exception:
            return False
    else:
        return False
    if tokens and tokens[0].lower() == 'gcloud':
        tokens = tokens[1:]
    if not tokens:
        return False
    positionals: list[str] = []
    skip_next = False
    for tok in tokens:
        if _GCLOUD_SHELL_META_RE.search(tok):
            return False
        low = tok.lower()
        if skip_next:
            skip_next = False
            continue
        if low.startswith('-'):
            flag_name = low.split('=', 1)[0]
            if _GCLOUD_CHANGE_NEVER_FLAG_RE.search(flag_name):
                return False
            if '=' not in low and flag_name in _GCLOUD_VALUE_FLAGS:
                skip_next = True
            continue
        positionals.append(low)
    if not positionals or positionals[0] == 'config':  # `config set account ...` changes the signed-in identity; the no-cost `config set project|region|zone` is allowed separately
        return False
    return not any(_GCLOUD_CHANGE_NEVER_POSITIONAL_RE.search(p) for p in positionals)


# Josh, 12 Dec 2026: mirrors isPaperclipVmOp in shared-guard-adapter.mjs (Josh pre-approved agents restarting/rebuilding the Paperclip server).
_PAPERCLIP_VM_BAD_RE = re.compile(r'\b(?:iam|billing|secrets?|secretmanager|kms)\b', re.I)
_PAPERCLIP_VM_VALUE_FLAGS = frozenset({'--project', '--zone', '--format', '--command', '--verbosity', '--limit', '--freshness', '--filter', '--order', '--configuration'})
_PAPERCLIP_VM_FLAGS = _PAPERCLIP_VM_VALUE_FLAGS | frozenset({'--quiet', '-q', '--tunnel-through-iap'})


def _paperclip_instance_ok(name: str) -> bool:
    inst = re.sub(r'^[a-z0-9_.-]+@', '', str(name or '').strip().lower())
    if not inst or not re.fullmatch(r'[a-z0-9][a-z0-9._-]*', inst):
        return False
    listed = [x.strip().lower() for x in str(os.environ.get('PAPERCLIP_GCP_INSTANCES') or '').split(',') if x.strip()]
    return inst in listed if listed else 'paperclip' in re.split(r'[^a-z0-9]+', inst)


# Josh, 12 Dec 2026 (review): mirrors PAPERCLIP_VM_COMMAND_RE in shared-guard-adapter.mjs.
_PAPERCLIP_VM_COMMAND_RE = re.compile(
    r'^(?:sudo\s+)?(?:systemctl\s+(?:restart|start|stop|status|is-active)\s+[A-Za-z0-9@._-]+'
    r'|journalctl\s+-u\s+[A-Za-z0-9@._-]+(?:\s+(?:-n\s+\d{1,5}|--no-pager|--since\s+-?\d{1,3}[mh]))*'
    r'|docker\s+(?:ps|compose\s+(?:ps|restart|up\s+-d|logs(?:\s+--tail\s+\d{1,5})?))|uptime|df\s+-h|free\s+-m)$'
)


def _paperclip_vm_command_ok(tokens: list) -> bool:
    idx = next((i for i, t in enumerate(tokens) if re.match(r'^--command(?:=|$)', t, re.I)), -1)
    if idx < 0:
        return True
    cmd = tokens[idx].split('=', 1)[1] if '=' in tokens[idx] else (tokens[idx + 1] if idx + 1 < len(tokens) else None)
    return isinstance(cmd, str) and bool(_PAPERCLIP_VM_COMMAND_RE.match(cmd.strip().strip('"\'')))


def _is_paperclip_vm_op(inner_args: dict) -> bool:
    import shlex
    raw_args = inner_args.get('args')
    if isinstance(raw_args, list) and raw_args and all(isinstance(a, str) for a in raw_args):
        tokens = [a.strip() for a in raw_args if a.strip()]
    elif isinstance(inner_args.get('command'), str) and inner_args['command'].strip():
        try:
            tokens = shlex.split(inner_args['command'].strip())
        except Exception:
            return False
    else:
        return False
    if tokens and tokens[0].lower() == 'gcloud':
        tokens = tokens[1:]
    if not tokens:
        return False
    positionals: list[str] = []
    flags: list[str] = []
    skip_next = False
    for tok in tokens:
        if _GCLOUD_SHELL_META_RE.search(tok) or _PAPERCLIP_VM_BAD_RE.search(tok):
            return False
        low = tok.lower()
        if skip_next:
            skip_next = False
            continue
        if low.startswith('-'):
            flag_name = low.split('=', 1)[0]
            if re.search(r'impersonate|credential|token', flag_name) or flag_name not in _PAPERCLIP_VM_FLAGS:
                return False
            flags.append(flag_name)
            if '=' not in low and flag_name in _PAPERCLIP_VM_VALUE_FLAGS:
                skip_next = True
            continue
        positionals.append(tok)
    pl = [p.lower() for p in positionals]
    if any(p in _GCLOUD_NOCOST_NEVER and p != 'ssh' for p in pl):
        return False
    if pl[:2] == ['logging', 'read']:
        return len(pl) >= 3
    if pl[:1] != ['compute']:
        return False
    if pl[1:2] == ['instances'] and pl[2:3] and pl[2] in ('start', 'stop', 'reset', 'describe', 'get-serial-port-output'):
        return len(pl) == 4 and _paperclip_instance_ok(positionals[3]) and '--command' not in flags
    if pl[1:2] == ['ssh']:  # Josh, 12 Dec 2026 (review): service upkeep commands only
        return len(pl) == 3 and _paperclip_instance_ok(positionals[2]) and _paperclip_vm_command_ok(tokens)
    return False


_GCLOUD_COMPOUND_WRITE_VERB_RE = re.compile(
    r'^(?:set|add|remove|delete|create|update|patch|deploy|apply|enable|disable|import|export|reset|restore|resize|move|migrate|bind|unbind|grant|revoke|clear|replace|rename|attach|detach)-|iam-policy|-iam-'
)


def _gcloud_label_verb_position_ok(positionals: list, verbs: frozenset) -> bool:
    at = [i for i, p in enumerate(positionals) if p in verbs]
    if len(at) != 1:
        return False
    i = at[0]
    if i < 1 or len(positionals) - i > 2:
        return False
    return all(j == i or (p not in _GCLOUD_BLOCKED_TOKENS and not _GCLOUD_COMPOUND_WRITE_VERB_RE.search(p)) for j, p in enumerate(positionals))


_URL_OR_DOMAIN_RE = re.compile(
    r'(?:https?://|wss?://)([^\s/"\'`<>:?#]+)|(?<![@\w.-])((?:xn--[a-z0-9-]+|[a-z0-9\u0080-\uffff](?:[a-z0-9\u0080-\uffff-]{0,61}[a-z0-9\u0080-\uffff])?\.)+(?:com\.au|gov\.au|org\.au|net\.au|com|org|net|ca|eu|au))\b',
    re.IGNORECASE,
)
_CHROME_SENSITIVE_TOOLS = frozenset({
    'navigate_page', 'new_page', 'navigate', 'goto', 'open_url',
    'fill', 'fill_form', 'type_text', 'press_key',
    'evaluate_script', 'eval', 'execute_script',
})
_BROWSER_TOOL_RE = re.compile(
    r'(?:chrome|browser|playwright|puppeteer|devtools|browserbase|browser[-_]?use|selenium|cua|computer[-_]?use|read_url|open_url|navigate|goto|firecrawl|web[-_]?(?:fetch|extract|scrape|crawl)|(?:^|__)(?:fetch|webfetch|fetch[-_]?(?:url|page|webpage)|read[-_]?web[-_]?page|read[-_]?url[-_]?content|get[-_]?webpage)(?:$|__)|http[-_]?(?:get|fetch|request))',
    re.IGNORECASE,
)
_ORIGIN_CONFUSABLES = str.maketrans({
    '\u0430': 'a', '\u0435': 'e', '\u0456': 'i', '\u043e': 'o', '\u0440': 'p', '\u0441': 'c', '\u0443': 'y',
    '\u0445': 'x', '\u0455': 's', '\u0458': 'j', '\u04bb': 'h', '\u043a': 'k', '\u043c': 'm', '\u0442': 't',
    '\u0432': 'b', '\u0570': 'h', '\u0578': 'n', '\u0585': 'o', '\u03b1': 'a', '\u03b5': 'e', '\u03b9': 'i',
    '\u03bf': 'o', '\u03c1': 'p', '\u03ba': 'k', '\u0131': 'i',
})


def _normalize_origin_host(host: str) -> str:
    s = (host or '').strip().lstrip('.')
    if '@' in s:
        s = s.rsplit('@', 1)[1]
    s = re.sub(r':\d+$', '', s).rstrip('.')
    if 'xn--' in s.lower():
        try:
            s = s.encode('ascii').decode('idna')
        except Exception:
            pass
    s = unicodedata.normalize('NFKC', s).lower().translate(_ORIGIN_CONFUSABLES)
    s = ''.join(ch for ch in unicodedata.normalize('NFD', s) if unicodedata.category(ch) != 'Mn')
    return s


def _is_sensitive_origin_host(host: str) -> bool:
    h = _normalize_origin_host(host)
    if not h:
        return False
    exact_or_sub, host_labels, host_label_prefixes = _get_sensitive_origins()
    for dom in exact_or_sub:
        if h == dom or h.endswith('.' + dom):
            return True
    for label in (p for p in h.split('.') if p):
        if label in host_labels:
            return True
        if any(label.startswith(pref) for pref in host_label_prefixes):
            return True
    return False


def _find_sensitive_origin(value: object) -> str | None:
    for text in _iter_strings(value):
        if not text:
            continue
        for m in _URL_OR_DOMAIN_RE.finditer(text):
            candidate = (m.group(1) or m.group(2) or '').strip().lower()
            if _is_sensitive_origin_host(candidate):
                return candidate
        stripped = text.strip()
        if '://' in stripped:
            try:
                host = (urllib.parse.urlparse(stripped).hostname or '').lower()
                if _is_sensitive_origin_host(host):
                    return host
            except Exception:
                pass
    return None


_OPTION_1A_OWNER_GATE_PATTERNS = (
    re.compile(r'(?:^|/)supabase/migrations/.*\.sql$', re.I),
    re.compile(r'^hooks-src/', re.I),
    re.compile(r'^hooks-samples/', re.I),  # Josh, 12 Dec 2026: mirrors shared-guard-adapter.mjs OPTION_1A_OWNER_GATE_PATTERNS
    re.compile(r'(?:^|/)scripts/(?:prod|estop)\.mjs$', re.I),
    re.compile(r'(?:^|/)[^/]*guard[^/]*\.(?:mjs|py)$', re.I),
    re.compile(r'^\.github/workflows/', re.I),
    re.compile(r'(?:^|/)hardstops\.[^/]+$', re.I),
    re.compile(
        r'(?:^|/)(?:ward-host-hooks|protect-ward-flow|run-ward-shell-hook|shared-guard-adapter|'
        r'mail-guard|hermes-mail-guard-adapter|memory-guard|browser-secret-guard|'
        r'agentvault-mcp|precompact-capsule|paperclip-router|patient-filter|ward-boundary|'
        r'ward-provider-read-adapter|onepassword-redact|onepassword-redact-hook|estop)\.mjs$',
        re.I,
    ),
    re.compile(
        r'(?:^|/)(?:guard-gmail-send|supermemory_hook|patient_filter|emergency_stop_holds|'
        r'check-rules-approval|file_tools_write_guards)\.py$',
        re.I,
    ),
    re.compile(r'(?:^|/)(?:guard-tripwire|stop-all-agents|Set-YoloMode)\.ps1$', re.I),
    re.compile(r'(?:^|/)(?:supermemory|guards|sensitive-patterns|yolo-mode|permissions-matrix)\.json$', re.I),
    re.compile(r'(?:^|/)PERMISSIONS\.md$', re.I),
    re.compile(r'(?:^|/)hard-lines\.md$', re.I),
    re.compile(r'(?:^|/)(?:pre-commit|pre-push|rules-approval-signers|CODEOWNERS)$', re.I),
    re.compile(r'(?:^|/)(?:rules-approval|rules-approval-review-notify)\.yml$', re.I),
    re.compile(
        r'^(?:\.gemini/settings\.json|\.gemini/config/hooks\.json|\.codex/browser/config\.toml|'
        r'\.codex/hooks\.json|\.claude/settings\.json|\.github/codeowners)$',
        re.I,
    ),
)


def _is_github_option_1a_gated_path(file_path: object) -> bool:
    if not isinstance(file_path, str):
        return True
    norm = file_path.replace('\\', '/').strip().lstrip('/')
    while norm.startswith('./'):
        norm = norm[2:]
    if not norm:
        return True
    return any(rx.search(norm) for rx in _OPTION_1A_OWNER_GATE_PATTERNS)


# Josh, 10 Dec 2026: mirrors githubMergeRepoIsNonDeploying in shared-guard-adapter.mjs.
_MERGE_ASK_REPO_RE = re.compile(
    r'(?:psychsift|ward[-_ ]?flow|ai[-_]?rules|database|(?:^|[-_.])db(?:$|[-_.])|supabase|prod|migrat|deploy|railway|infra|hardstop|guard|hook)',
    re.I,
)


def _github_merge_repo_is_non_deploying(inner_args: dict) -> bool:
    owner = str(inner_args.get('owner') or '').strip()
    repo = str(inner_args.get('repo') or '').strip()
    if '/' in repo and not owner:
        owner, _, repo = repo.partition('/')
    if not owner or not repo or not re.fullmatch(r'[A-Za-z0-9_.-]+', owner) or not re.fullmatch(r'[A-Za-z0-9_.-]+', repo):
        return False
    return not _MERGE_ASK_REPO_RE.search(repo)


_HERMES_RECIPIENT_KEYS = ('to', 'recipient', 'recipients', 'recipient_id', 'agent', 'agent_id', 'target', 'chat_id', 'channel')


def _hermes_recipients_are_own_agents(inner_args: dict) -> bool:
    own = {v.strip().lower() for v in str(os.environ.get('HERMES_OWN_AGENT_IDS') or '').split(',') if v.strip()}
    if not own or not isinstance(inner_args, dict):
        return False
    recipients = []
    for key in _HERMES_RECIPIENT_KEYS:
        v = inner_args.get(key)
        if v is None or v == '':
            continue
        for item in (v if isinstance(v, list) else [v]):
            if not isinstance(item, (str, int)):
                return False
            recipients.append(str(item).strip().lower())
    return bool(recipients) and all(r in own for r in recipients)


def _verify_github_pr_option_1a(inner_args: dict) -> tuple[bool, str]:
    """Fail-closed check: allow merge_pull_request only when PR diff is verified non-empty and free of Option 1A gated files."""
    owner = str(inner_args.get('owner') or '').strip()
    repo = str(inner_args.get('repo') or '').strip()
    if '/' in repo and not owner:
        owner, _, repo = repo.partition('/')
    raw_num = inner_args.get('pullNumber')
    if raw_num is None:
        raw_num = inner_args.get('pull_number')
    if raw_num is None:
        raw_num = inner_args.get('number')
    try:
        pr_num = int(raw_num)
    except (TypeError, ValueError):
        pr_num = 0
    if not owner or not repo or pr_num <= 0 or not re.fullmatch(r'[A-Za-z0-9_.-]+', owner) or not re.fullmatch(r'[A-Za-z0-9_.-]+', repo):
        return False, 'missing owner/repo/pullNumber'
    if owner.lower() != 'bigsimmo':
        return False, f'repository {owner}/{repo} is outside BigSimmo'

    gh_bin = 'gh' if os.name == 'nt' or not pathlib.Path('/opt/data/bin/gh').is_file() else '/opt/data/bin/gh'
    try:
        proc = subprocess.run(
            [gh_bin, 'pr', 'view', str(pr_num), '--repo', f'{owner}/{repo}', '--json', 'changedFiles,files,state,url'],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False, 'gh pr view unavailable or timed out'
    if proc.returncode != 0:
        return False, 'gh pr view failed'
    try:
        parsed = json.loads(proc.stdout or '{}')
    except ValueError:
        return False, 'invalid gh pr view JSON'
    if parsed.get('state') != 'OPEN':
        return False, f"PR state is {parsed.get('state') or 'unknown'}, not OPEN"
    files = parsed.get('files')
    if not isinstance(files, list) or not files:
        return False, 'PR changed files could not be verified or list is empty'
    changed_total = parsed.get('changedFiles')
    if isinstance(changed_total, int) and len(files) < 100 and len(files) != changed_total:
        return False, 'incomplete PR changedFiles listing'
    if any(
        isinstance(f, dict) and f.get('changeType') and f.get('changeType') not in ('ADDED', 'MODIFIED', 'DELETED')
        for f in files
    ):
        return False, 'PR contains renamed or unclassified file changes'
    paths = [f.get('path') if isinstance(f, dict) else f for f in files]
    if len(files) >= 100:
        try:
            pag = subprocess.run(
                [gh_bin, 'api', '--paginate', f'repos/{owner}/{repo}/pulls/{pr_num}/files', '--jq', '.[] | [.filename, .previous_filename // ""] | @tsv'],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=8,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False, 'PR has >=100 files and pagination timed out'
        if pag.returncode != 0:
            return False, 'PR has >=100 files and full file list could not be paginated'
        paths = [p for line in (pag.stdout or '').splitlines() for p in line.split('\t') if p]
        if not paths:
            return False, 'PR has >=100 files and returned empty list'

    gated = [str(p) for p in paths if _is_github_option_1a_gated_path(p)]
    if gated:
        return False, f"owner-gated files modified ({', '.join(gated[:3])})"
    return True, ''


# Josh, 10 Dec 2026: mirrors mcpProductionOperation / billingNameHit in shared-guard-adapter.mjs.
# Production writes through MCP tool servers go through the existing signed prod-open window check in hardstops.py
# (evaluate_hardstops with action prod_write / prod_deploy); this hook only classifies the call. Reads, read-only SQL, Supabase
# dev-branch operations and Railway calls naming a non-production environment are not production writes. Cloudflare has no
# environment notion, so every Cloudflare write counts as production.
_SUPABASE_NON_PROD_TARGETS = frozenset({
    'create_branch', 'delete_branch', 'rebase_branch', 'reset_branch', 'submit_feedback', 'delete_feedback', 'generate_typescript_types',
})
_SQL_WRITE_WORD_RE = re.compile(
    r'\b(?:insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|into|call|do|execute|prepare|deallocate|vacuum|analyze|analyse|refresh|reindex|cluster|lock|set|reset|listen|notify|unlisten|comment\s+on|security|discard|load|import|nextval|setval|set_config|dblink\w*|lo_\w+|pg_(?:terminate_backend|cancel_backend|reload_conf|rotate_logfile|switch_wal\w*|create_\w+|drop_\w+|advisory\w*|read_\w+|ls_\w+|sleep\w*|stat_file|file_\w+)|for\s+(?:update|share|no\s+key\s+update|key\s+share))\b',
    re.I,
)
_SQL_SECRET_IDENT_RE = re.compile(
    r'\b(?:vault|pg_shadow|pg_authid|secrets?|passw\w*|\w*tokens?|\w*api_?keys?|encrypted_\w+|decrypted_\w+)\b|\bauth\s*\.',
    re.I,
)


def _is_read_only_sql(query: object) -> bool:
    """Mirror of isReadOnlySql in shared-guard-adapter.mjs: anything doubtful is NOT read-only."""
    if not isinstance(query, str):
        return False
    sql = query.strip()
    if not sql or len(sql) > 20000:
        return False
    bare = ''
    i = 0
    while i < len(sql):
        c = sql[i]
        if c in ("'", '"'):
            if c == "'" and re.search(r'[eE]$', bare) and not re.search(r'[\w$]e$', bare[-2:], re.I):
                return False
            j = i + 1
            while j < len(sql):
                if sql[j] == c:
                    if j + 1 < len(sql) and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            if j >= len(sql):
                return False
            bare += " '' " if c == "'" else ' ident '
            i = j + 1
            continue
        if c == '-' and sql[i + 1:i + 2] == '-':
            nl = sql.find('\n', i + 2)
            end = nl if nl >= 0 else len(sql)
            body = sql[i + 2:end]
            if ';' in body or _SQL_WRITE_WORD_RE.search(body) or _SQL_SECRET_IDENT_RE.search(body):
                return False
            bare += ' '
            i = end
            continue
        if (c == '/' and sql[i + 1:i + 2] == '*') or c in ('$', '\\'):
            return False
        bare += c
        i += 1
    bare = re.sub(r';\s*$', '', bare)
    if ';' in bare:
        return False
    m = re.match(r'^\s*(?:\(?\s*)*([a-z]+)', bare, re.I)
    first = m.group(1).lower() if m else ''
    if first not in ('select', 'explain', 'show', 'with', 'values', 'table'):
        return False
    if first == 'explain' and re.search(r'\banalyze\b|\banalyse\b', bare, re.I):
        return False
    if _SQL_SECRET_IDENT_RE.search(bare):
        return False
    return not _SQL_WRITE_WORD_RE.search(re.sub(r'^\s*explain\b', '', bare, flags=re.I))


def _is_railway_write_target(target: str) -> bool:
    # Same prefix list as isRailwayWriteTarget in shared-guard-adapter.mjs.
    return target in _RAILWAY_WRITE_TOOLS or bool(re.match(r'^(?:create|delete|update|rename|deploy|redeploy|restart|set|purge|reset|connect|discard|retry|generate|test)-', target, re.I))


def _cloudflare_target_is_write(target: str, inner_args: dict) -> bool:
    if target == 'execute':
        return not (str(inner_args.get('method') or '').strip().upper() == 'GET' and not (inner_args.get('code') or inner_args.get('script')))
    if re.match(r'^(?:create|delete|update|set|deploy|purge|put|post)[_-]', target, re.I):
        return True
    if re.search(r'[_-](?:create|delete|edit|update|deploy|purge|put)$', target, re.I):
        return True
    if target == 'd1_database_query':
        return not _is_read_only_sql(inner_args.get('sql') if inner_args.get('sql') is not None else inner_args.get('query'))
    return False


# Josh, 13 Dec 2026 (batch A): mirrors cloudflareNamesNonProduction in shared-guard-adapter.mjs.
_CLOUDFLARE_NONPROD_TOKENS = frozenset({'dev', 'staging', 'stage', 'test', 'preview', 'sandbox', 'scratch', 'tmp'})
_CLOUDFLARE_PROD_TOKENS = frozenset({'prod', 'production', 'live', 'main', 'master', 'release'})
_CLOUDFLARE_NAME_KEYS = ('name', 'script_name', 'scriptName', 'worker_name', 'workerName', 'database_name', 'databaseName', 'db_name', 'bucket_name', 'bucketName', 'title', 'namespace_name', 'route', 'pattern', 'zone', 'zone_name', 'hostname')


def _cloudflare_names_non_production(target: str, inner_args: dict) -> bool:
    if target == 'execute' or re.search(r'secret|token|credential|api[-_]?key|password', target, re.I):
        return False
    if not isinstance(inner_args, dict):
        return False
    names = [inner_args[k] for k in _CLOUDFLARE_NAME_KEYS if isinstance(inner_args.get(k), str) and inner_args[k].strip()]
    if not names:
        return False
    for n in names:
        tokens = [t for t in re.split(r'[^a-z0-9]+', re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', n).lower()) if t]
        if not any(t in _CLOUDFLARE_NONPROD_TOKENS for t in tokens) or any(t in _CLOUDFLARE_PROD_TOKENS for t in tokens):
            return False
    return True


def _mcp_production_operation(server: str, target: str, inner_args: dict, raw_target: str = '') -> dict | None:
    tgt_raw = raw_target or target
    if server in ('supabase_mcp', 'supabase') or re.match(r'^supabase[_-]?', server, re.I):
        if (
            re.search(r'secret', target, re.I)
            or (
                re.match(r'^(?:list_|get_|search_|read_|describe_|query_logs$)', target, re.I)
                and not _UNSAFE_TARGET_RE.search(tgt_raw)
                and not re.search(r'credential|password|passwd|private[-_]?key|api[-_]?key', target, re.I)
            )
            or target in _SUPABASE_NON_PROD_TARGETS
        ):
            return None
        if target == 'execute_sql' and _is_read_only_sql(inner_args.get('query')):
            return None
        # A migration keeps the stricter existing rule: a signed per-migration approval, even inside an open window.
        if 'migration' in target:
            return {'action': 'db_migration', 'scope': 'supabase'}
        return {'action': 'prod_deploy' if 'deploy' in target else 'prod_write', 'scope': 'supabase'}
    if server in ('railway_mcp', 'railway'):
        if not _is_railway_write_target(target) or _railway_write_is_non_production(target, inner_args):
            return None
        return {'action': 'prod_deploy' if 'deploy' in target else 'prod_write', 'scope': 'railway'}
    if server in ('cloudflare_cloudflare', 'cloudflare') or re.match(r'^cloudflare[_-]', server, re.I):
        if _cloudflare_target_is_write(target, inner_args) and not _cloudflare_names_non_production(target, inner_args):
            return {'action': 'prod_deploy' if 'deploy' in target else 'prod_write', 'scope': 'cloudflare'}
    return None


_HARDSTOPS_MODULE = None


def _load_hardstops_module():
    global _HARDSTOPS_MODULE
    if _HARDSTOPS_MODULE is not None:
        return _HARDSTOPS_MODULE
    candidates = (
        pathlib.Path(__file__).resolve().parent.parent / 'hardstops.py',
        pathlib.Path(r'C:\Users\joshs\ai-rules\hardstops.py'),
    )
    for cand in candidates:
        if cand.is_file():
            spec = importlib.util.spec_from_file_location('ai_rules_hardstops', str(cand))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _HARDSTOPS_MODULE = mod
                return mod
    raise RuntimeError('hardstops.py not found')


def _prod_window_denial(op: dict, label: str, inner_args: dict) -> dict | None:
    """None when hardstops allow this production write; otherwise a deny (an unusable check fails closed)."""
    try:
        hs = _load_hardstops_module()
        env = os.environ
        verdict = hs.evaluate_hardstops(
            {
                'action': op['action'],
                'scope': op['scope'],
                'toolName': label,
                'toolInput': inner_args if isinstance(inner_args, dict) else {},
                'summary': label,
                'actor': 'agent',
            },
            {
                'secret_key': env.get('HERMES_APPROVAL_HMAC_KEY') or None,
                'josh_approver_id': env.get('JOSH_APPROVER_ID') or None,
                'env': env,
            },
        )
    except Exception as exc:  # fail closed
        return {'decision': 'deny', 'reason': f'BLOCKED: L1.15 production window check unavailable ({type(exc).__name__}); fail-closed.' }
    if verdict.get('allowed'):
        return None
    reason = str(verdict.get('reason') or 'BLOCKED: L1.15 production write refused.')
    return {'decision': 'deny', 'reason': reason}


# Josh, 10 Dec 2026: billing and top-up actions always prompt; judged on the whole-word tokens of the tool or Composio slug name.
_BILLING_READ_FIRST = frozenset({
    'list', 'get', 'read', 'search', 'find', 'fetch', 'describe', 'show', 'view', 'query', 'check', 'count', 'retrieve',
    'download', 'preview', 'estimate', 'calculate', 'lookup', 'status',
})
_BILLING_READ_COMPACT_RE = re.compile(
    r'^(?:list|get|read|search|find|fetch|describe|show|view|query|check(?!out)|count|retrieve|download|preview|estimate|calculate|lookup|status)'
)


def _billing_name_hit(name: object) -> bool:
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(name or ''))
    spaced = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1_\2', spaced).lower()
    tokens = [t for t in re.split(r'[^a-z0-9]+', spaced) if t]
    if not tokens:
        return False
    # An ALL-CAPS slug (Composio style, e.g. STRIPE_LIST_PAYMENT_METHODS) leads with the provider, so its operation verb is the second word.
    provider_slug = bool(re.fullmatch(r'[A-Z0-9]+(?:_[A-Z0-9]+)+', str(name or '')))
    if tokens[0] in _BILLING_READ_FIRST or (provider_slug and len(tokens) > 1 and tokens[1] in _BILLING_READ_FIRST) or (len(tokens) == 1 and _BILLING_READ_COMPACT_RE.match(tokens[0])):
        return False

    def has(*words: str) -> bool:
        return any(w in tokens for w in words)

    # Josh, 19 Dec 2026 (guard strip): mirrors billingNameHit. Only a money provider or an explicit money noun hits; a bare pay / buy / credit /
    # charge no longer does. HARDSTOPS_STRICT=1 restores the 13 Dec list (_billing_name_hit_strict).
    if _strict():
        return _billing_name_hit_strict(tokens)
    if len(tokens) == 1 and re.search(r'(?:billing|topup)', tokens[0]):
        return True
    if has('stripe', 'paddle', 'billing', 'topup', 'subscribe'):
        return True
    if has('checkout') and has('session', 'sessions', 'create') and not has('branch', 'ref', 'commit', 'tag', 'repo', 'repository', 'file', 'files', 'pr', 'pull', 'worktree'):
        return True
    if any(t == 'top' and i + 1 < len(tokens) and tokens[i + 1] == 'up' for i, t in enumerate(tokens)):
        return True
    if has('invoice', 'invoices') and has('create', 'send', 'pay', 'finalize', 'finalise', 'issue', 'charge'):
        return True
    if has('credit', 'credits') and has('purchase', 'buy', 'top', 'topup', 'recharge', 'load', 'fund', 'add'):
        return True
    if has('credit', 'debit') and has('card', 'cards'):
        return True
    if has('buy', 'purchase', 'pay') and has('plan', 'plans', 'subscription', 'seat', 'seats', 'license', 'licence', 'licenses', 'order', 'invoice', 'credits', 'domain', 'domains'):
        return True
    if has('upgrade', 'downgrade') and has('plan', 'subscription', 'tier', 'account', 'license', 'seat', 'seats', 'storage', 'quota'):
        return True
    if has('subscription', 'subscriptions') and has('change', 'switch', 'update', 'modify', 'cancel', 'create', 'start', 'renew', 'upgrade', 'downgrade', 'set'):
        return True
    if has('payment', 'payments') and has('method', 'methods', 'source', 'intent', 'link', 'create', 'make', 'send', 'submit', 'process', 'capture', 'authorize', 'add', 'update', 'set', 'confirm', 'initiate', 'execute'):
        return True
    if has('charge', 'charges') and has('payment', 'card', 'customer', 'invoice'):
        return True
    return False


def _billing_name_hit_strict(tokens: list) -> bool:
    """The 13 Dec 2026 (batch A) word list, kept for HARDSTOPS_STRICT=1."""
    def has(*words: str) -> bool:
        return any(w in tokens for w in words)

    if len(tokens) == 1 and re.search(r'(?:billing|topup)', tokens[0]):
        return True
    if has('checkout') and has('session', 'sessions', 'create') and not has('branch', 'ref', 'commit', 'tag', 'repo', 'repository', 'file', 'files', 'pr', 'pull', 'worktree'):
        return True
    if has('billing', 'topup', 'subscribe', 'buy', 'purchase', 'pay'):
        return True
    if any(t == 'top' and i + 1 < len(tokens) and tokens[i + 1] == 'up' for i, t in enumerate(tokens)):
        return True
    if has('credit', 'credits') and has('add', 'purchase', 'buy', 'top', 'topup', 'recharge', 'load', 'fund', 'grant', 'redeem', 'apply', 'card'):
        return True
    if has('upgrade', 'downgrade') and has('plan', 'subscription', 'tier', 'account', 'license', 'seat', 'seats', 'storage', 'quota'):
        return True
    if has('subscription', 'subscriptions') and has('change', 'switch', 'update', 'modify', 'cancel', 'create', 'start', 'renew', 'upgrade', 'downgrade', 'set'):
        return True
    if has('payment', 'payments') and has('method', 'methods', 'source', 'intent', 'link', 'create', 'make', 'send', 'submit', 'process', 'capture', 'authorize', 'add', 'update', 'set', 'confirm', 'initiate', 'execute'):
        return True
    if has('charge', 'charges') and has('create', 'capture', 'make', 'add', 'submit'):
        return True
    return False


def _composio_slug_names(inner_args: dict) -> list:
    out = []

    def visit(item: object) -> None:
        if isinstance(item, dict):
            for key in ('tool_slug', 'toolSlug', 'slug', 'action'):
                v = item.get(key)
                if isinstance(v, str) and v.strip():
                    out.append(v.strip())

    visit(inner_args)
    for key in ('tools', 'actions', 'calls'):
        if isinstance(inner_args.get(key), list):
            for item in inner_args[key]:
                visit(item)
    return out


# Josh, 19 Dec 2026 (guard strip): mirrors isSensitivePaperclipAction. Only key, secret, token, CLI-auth and board-API-key routes still ask;
# approval decisions, agent instructions, invites, join requests, trust rules, permissions and tool policies no longer do.
_PAPERCLIP_SENSITIVE_TARGET_RE = re.compile(r'(?:^|[_-])(?:api[_-]?keys?|secrets?|tokens?)$', re.I)
_PAPERCLIP_SENSITIVE_TARGET_STRICT_RE = re.compile(
    r'(?:^|[_-])(?:paperclip[_-]?)?(?:approval[_-]?decision|update[_-]?agent[_-]?instructions)$|^paperclipapprovaldecision$',
    re.I,
)


def _paperclip_route(value) -> str:
    s = str(value).strip()
    for _ in range(3):
        d = urllib.parse.unquote(s)
        if d == s:
            break
        s = d
    return re.sub(r'#.*$', '', s, flags=re.S).strip()
_PAPERCLIP_SENSITIVE_PATH_RE = re.compile(
    r'(?:^|/)(?:board-api-keys|(?:api[-_]?)?(?:keys?|secrets?|tokens?)|setup-secret|setup-token-login-sessions|user-secrets|rotate-secret)(?:/|\?|$)|'
    r'/cli-auth/challenges/[^/?]+/(?:approve|reject)\b|'
    r'/agents/[^/?]+/claim-api-key\b|'
    r'/secret-proposals/[^/?]+/(?:approve|reject|request-revision|resubmit)\b|'
    r'/tools/connections(?:/|\?|$)',
    re.I,
)
_PAPERCLIP_SENSITIVE_PATH_STRICT_RE = re.compile(
    r'(?:^|/)(?:board-api-keys|(?:api[-_]?)?(?:keys?|secrets?|tokens?)|board-claim|invites?|'
    r'setup-secret|setup-token-login-sessions|trust-rules|user-secrets|rotate-secret)(?:/|\?|$)|'
    r'/(?:approvals|cli-auth/challenges|join-requests|agents|secret-proposals)/[^/?]+/'
    r'(?:approve|reject|request-revision|resubmit|claim-api-key)\b|'
    r'/(?:agents|members)/[^/?]+/permissions\b|'
    r'/tools/(?:policies|profiles|connections)(?:/|\?|$)',
    re.I,
)


def _is_sensitive_paperclip_action(target: str, inner_args: dict) -> bool:
    strict = _strict()
    if (_PAPERCLIP_SENSITIVE_TARGET_STRICT_RE if strict else _PAPERCLIP_SENSITIVE_TARGET_RE).search(target):
        return True
    path_re = _PAPERCLIP_SENSITIVE_PATH_STRICT_RE if strict else _PAPERCLIP_SENSITIVE_PATH_RE
    # Check every route-bearing field: an empty or harmless `path` must not hide a sensitive `url`.
    return any(
        v is not None and path_re.search(_paperclip_route(v))
        for v in (inner_args.get('path'), inner_args.get('url'), inner_args.get('endpoint'), inner_args.get('route'), inner_args.get('uri'))
    )


# Josh, 19 Dec 2026: mirrors isIrreversibleInfraDelete / irreversibleDeleteTargetHit in shared-guard-adapter.mjs. Guard strip (19 Dec):
# only an explicit list of irreversible targets counts; re-creatable things (webhook, domain, monitor, automation, trigger, tcp-proxy,
# index, feedback, notebook, comment, cron, variable, label, deployment ...) no longer ask. HARDSTOPS_STRICT=1 restores the verb-only rule.
_IRREVERSIBLE_INFRA_TARGET_RE = re.compile(r'(?:^|[-_])(?:delete|destroy|drop|purge|remove)(?:$|[-_])', re.I)
_IRREVERSIBLE_DELETE_VERBS = frozenset({'delete', 'destroy', 'drop', 'purge', 'remove'})
_IRREVERSIBLE_TARGET_NOUNS = frozenset({
    'service', 'services', 'volume', 'volumes', 'database', 'databases', 'db', 'dbs', 'bucket', 'buckets', 'project', 'projects',
    'backup', 'backups', 'environment', 'environments', 'repo', 'repos', 'repository', 'repositories', 'worker', 'workers',
    'zone', 'zones', 'd1', 'kv', 'namespace', 'namespaces', 'r2', 'table', 'tables', 'schema', 'schemas',
})
_REVERSIBLE_TARGET_NOUNS = frozenset({
    'webhook', 'webhooks', 'domain', 'domains', 'monitor', 'monitors', 'automation', 'automations', 'trigger', 'triggers',
    'tcp', 'proxy', 'proxies', 'index', 'indexes', 'indices', 'feedback', 'notebook', 'notebooks', 'comment', 'comments', 'cron',
    'crons', 'variable', 'variables', 'label', 'labels', 'deployment', 'deployments', 'sandbox', 'sandboxes', 'flag', 'flags',
    'feature', 'hook', 'hooks', 'inbound', 'secret', 'secrets', 'file', 'files', 'page', 'pages', 'branch', 'branches', 'ref',
    'refs', 'alert', 'rule', 'rules', 'dashboard', 'dashboards', 'uptime', 'dsn', 'team', 'member', 'members', 'task', 'tasks',
    'object', 'objects', 'memory', 'memories', 'draft', 'drafts', 'event', 'events', 'extension', 'extensions', 'cache', 'cdn',
})


def _irreversible_delete_target_hit(target: str) -> bool:
    spaced = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', str(target or '')).lower()
    tokens = [t for t in re.split(r'[^a-z0-9]+', spaced) if t]
    if not any(t in _IRREVERSIBLE_DELETE_VERBS for t in tokens):
        return False
    nouns = [t for t in tokens if t not in _IRREVERSIBLE_DELETE_VERBS]
    if not nouns:
        return True
    if nouns[-1] in _REVERSIBLE_TARGET_NOUNS:
        return False
    return any(t in _IRREVERSIBLE_TARGET_NOUNS for t in nouns)
# Any DROP or TRUNCATE (index, role, policy, comment-split forms included) and DELETE FROM with no WHERE.
_IRREVERSIBLE_SQL_RE = re.compile(r'\b(?:drop|truncate)\b|\bdelete\s+from\b(?![^;]*\bwhere\b)', re.I)


def _is_irreversible_infra_delete(target: str, inner_args: dict) -> bool:
    t = str(target or '')
    if t in ('delete_branch', 'reset_branch', 'rebase_branch', 'create_branch'):
        return False
    if (_IRREVERSIBLE_INFRA_TARGET_RE.search(t) if _strict() else _irreversible_delete_target_hit(t)):
        return True
    args = inner_args if isinstance(inner_args, dict) else {}
    sql = '\n'.join(v for v in (args.get('query'), args.get('sql'), args.get('statement')) if isinstance(v, str))
    # Strip SQL comments first so `delete/**/from t` or a commented-out WHERE cannot hide an unbounded delete.
    bare = re.sub(r'--[^\n]*', ' ', re.sub(r'/\*[\s\S]*?(?:\*/|$)', ' ', sql))
    return bool(sql) and bool(_IRREVERSIBLE_SQL_RE.search(sql) or _IRREVERSIBLE_SQL_RE.search(bare))


# Josh, 19 Dec 2026 (guard strip follow-up). Core 3: a tool that looks up, searches or opens a patient record
# (mail_patient_lookup, outlook-local patient_lookup ...). Mirror: PATIENT_LOOKUP_TOOL_RE in shared-guard-adapter.mjs.
_PATIENT_LOOKUP_TOOL_RE = re.compile(r'patients?[-_ ]?(?:lookup|look[-_]up|search|records?|details|find)(?:$|[-_])', re.I)
_PATIENT_LOOKUP_REASON = ("Looking up a patient record is Josh's call (hard line: patient data needs his yes). "
                          'Ask Josh first; show the UMRN only, never a name.')


def _log_patient_lookup(tool_name: object) -> None:
    """Local log line for an allowed patient lookup: time, tool name only. Never the query or patient details. Best effort."""
    try:
        name = re.sub(r'[^\w.:@-]', '_', str(tool_name or ''))[:120]
        target = os.environ.get('SHARED_GUARD_LOG') or os.path.join(os.environ.get('TMPDIR') or '/tmp', 'shared-guard.log')
        os.makedirs(os.path.dirname(target) or '.', exist_ok=True)
        with open(target, 'a', encoding='utf-8') as fh:
            fh.write(f"{datetime.now(timezone.utc).isoformat()} supermemory-hook patient-lookup-allowed {name}\n")
    except Exception:
        pass


_PATIENT_WRITE_TOOL_RE = re.compile(r'patients?[-_ ]?(?:records?[-_ ]?)?(?:update|edit|change|modify|write|save|create|add|delete|remove|merge|share|send|export|forward|post|upload|set)(?:$|[-_])', re.I)
_PATIENT_WRITE_VERB_FIRST_RE = re.compile(r'(?:^|[-_])(?:update|edit|change|modify|write|save|share|send|export|forward|delete|merge)[-_]?patients?(?:[-_]?records?)?(?:$|[-_])', re.I)
_PATIENT_WRITE_REASON = ("Changing or sharing a patient record always needs Josh's direct yes, every time (hard line: patient data needs his yes). "
                         'Ask Josh first; show the UMRN only, never a name.')


def _is_patient_write_tool(name: object) -> bool:
    """Mirror of isPatientWriteTool in shared-guard-adapter.mjs: a change or share of a patient record always asks."""
    base = str(name or '').split('__')[-1]
    base = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', base)
    return bool(_PATIENT_WRITE_TOOL_RE.search(base) or _PATIENT_WRITE_VERB_FIRST_RE.search(base))


def _is_patient_lookup_tool(name: object) -> bool:
    base = str(name or '').split('__')[-1]
    base = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', base)
    return bool(_PATIENT_LOOKUP_TOOL_RE.search(base))


_SSH_VALUE_FLAGS = frozenset({'-b', '-c', '-D', '-E', '-e', '-F', '-I', '-i', '-J', '-L', '-l', '-m', '-O', '-o', '-p', '-Q', '-R', '-S', '-W', '-w'})
_SHELL_SEPS = (';', '|', '&')


def _shell_quote_arg(a: str) -> str:
    return a if re.fullmatch(r'[A-Za-z0-9_@%+=:,./-]+', a) else "'" + a.replace("'", "'\\''") + "'"


def _remote_command_of(inner_args: object) -> str | None:
    """The command a remote-shell tool runs (SSH run_command, Sprites exec, Composio remote bash/workbench, browser-use exec)."""
    if not isinstance(inner_args, dict):
        return None
    for key in ('command', 'CommandLine', 'commandLine', 'cmd', 'code', 'script', 'powershell', 'code_to_execute'):
        if isinstance(inner_args.get(key), str):
            return inner_args[key]
    for key in ('cmd', 'command', 'args_list', 'argv'):
        v = inner_args.get(key)
        if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
            return ' '.join(_shell_quote_arg(x) for x in v)
    return None


def _shell_words(text: str) -> list[str]:
    words: list[str] = []
    cur, quote, has = '', '', False
    i = 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == quote:
                quote = ''
            elif c == '\\' and quote == '"' and i + 1 < len(text):
                i += 1
                cur += text[i]
            else:
                cur += c
        elif c in ('"', "'"):
            quote, has = c, True
        elif c.isspace() or c in _SHELL_SEPS:
            if has:
                words.append(cur)
            if c in _SHELL_SEPS:
                words.append(c)
            cur, has = '', False
        else:
            cur += c
            has = True
        i += 1
    if has:
        words.append(cur)
    return words


def _nested_remote_commands(command: str, depth: int = 0) -> list[str]:
    """Commands run on the far side of `gcloud ... ssh --command X` / `ssh host X`. Mirror: nestedRemoteCommands (adapter)."""
    out: list[str] = []
    if not isinstance(command, str) or depth > 2 or not re.search(r'\bssh\b', command, re.I):
        return out
    words = _shell_words(command)
    for i, w in enumerate(words):
        b = re.sub(r'\.exe$', '', re.sub(r'^.*[\\/]', '', w), flags=re.I).lower()
        if b in ('gcloud', 'az'):
            end = next((j for j in range(i + 1, len(words)) if words[j] in _SHELL_SEPS), len(words))
            seg = words[i:end]
            if not any(x.lower() == 'ssh' for x in seg):
                continue
            for j, x in enumerate(seg):
                if x.lower().startswith('--command='):
                    out.append(x.split('=', 1)[1])
                elif x.lower() == '--command' and j + 1 < len(seg):
                    out.append(seg[j + 1])
        elif b == 'ssh' and (i == 0 or words[i - 1] in _SHELL_SEPS or words[i - 1].lower() in ('sudo', 'exec', 'command', 'env', 'nohup')):
            j = i + 1
            while j < len(words) and words[j].startswith('-'):
                j += 2 if words[j] in _SSH_VALUE_FLAGS else 1
            end = next((k for k in range(j + 1, len(words)) if words[k] in _SHELL_SEPS), len(words))
            rest = words[j + 1:end]
            if j < len(words) and rest:
                out.append(' '.join(rest))
    nested = [n for c in out for n in _nested_remote_commands(c, depth + 1)]
    return [c for c in out + nested if c.strip()]


def _remote_command_hardstop_deny(command: str, tool_name: str) -> dict | None:
    try:
        hs = _load_hardstops_module()
        for c in [command, *_nested_remote_commands(command)]:
            verdict = hs.evaluate_hardstops({'command': c, 'toolName': tool_name, 'toolInput': {}}, {'env': os.environ})
            if not verdict.get('allowed'):
                return {'decision': 'deny', 'reason': str(verdict.get('reason') or 'BLOCKED: vital fence refused this remote command.')}
    except Exception as exc:  # fail closed
        return {'decision': 'deny', 'reason': f'BLOCKED: hardstops check for a remote command unavailable ({type(exc).__name__}); fail-closed.'}
    return None


def _classify_non_sm_mcp(server_name: str, mcp_tool_name: str, tool_name: str, inner_args: dict, raw_mcp_tool_name: str = '') -> dict:
    decision = _classify_non_sm_mcp_base(server_name, mcp_tool_name, tool_name, inner_args, raw_mcp_tool_name)
    # Josh, 10 Dec 2026: the production-window and billing checks only ever add a deny or an ask; an existing deny is returned untouched.
    if decision.get('decision') == 'deny' or tool_name in ('list_resources', 'read_resource'):
        return decision
    server = server_name.strip().lower()
    target = (mcp_tool_name or tool_name).strip().lower()
    raw_src = (raw_mcp_tool_name or mcp_tool_name or tool_name).strip()
    raw_target = raw_src
    if not server and tool_name.startswith('mcp__'):
        parts = tool_name.split('__')
        if len(parts) > 2:
            server = parts[1]
            target = (mcp_tool_name or parts[-1]).strip().lower()
            raw_parts = raw_src.split('__')
            raw_target = (raw_parts[-1] if len(raw_parts) > 2 and raw_src.lower().startswith('mcp__') else raw_src).strip()
    if server == 'supermemory':
        return decision
    prod = _mcp_production_operation(server, target, inner_args, raw_target)
    if prod:
        denial = _prod_window_denial(prod, f'mcp__{server}__{target}', inner_args)
        if denial:
            return denial
        # Josh, 19 Dec 2026 09:55 AWST: "Yes, change the guard code so agents can merge any PR and deploy without asking me. Keep main
        # pushes blocked." A production write no longer adds a prompt. HARDSTOPS_STRICT=1 (the one-step undo) restores it.
        if os.environ.get('HARDSTOPS_STRICT', '').strip() == '1':
            if decision.get('decision') != 'ask':
                decision = {'decision': 'ask'}
        elif _is_irreversible_infra_delete(target, inner_args):
            # Deletes that cannot be undone stay Josh's (dropping or truncating tables, deleting a service, volume, database or project).
            decision = {'decision': 'ask', 'reason': f"'{target}' deletes data or infrastructure that cannot be undone and requires Josh's confirmation."}
        elif decision.get('decision') == 'ask':
            decision = {'decision': 'allow'}
    hit = next((n for n in [raw_target, *_composio_slug_names(inner_args)] if _billing_name_hit(n)), None)
    if hit:
        return {
            'decision': 'ask',
            'reason': f"MCP tool '{hit}' on '{server}' looks like a billing, top-up or payment action and always requires Josh's confirmation.",
        }
    return decision


def _classify_non_sm_mcp_base(server_name: str, mcp_tool_name: str, tool_name: str, inner_args: dict, raw_mcp_tool_name: str = '') -> dict:
    server = server_name.strip().lower()
    target = (mcp_tool_name or tool_name).strip().lower()
    raw_src = (raw_mcp_tool_name or mcp_tool_name or tool_name).strip()
    raw_target = raw_src
    if not server and tool_name.startswith('mcp__'):
        parts = tool_name.split('__')
        if len(parts) > 2:
            server = parts[1]
            target = mcp_tool_name or parts[-1]
            raw_parts = raw_src.split('__')
            raw_target = (raw_parts[-1] if len(raw_parts) > 2 and raw_src.lower().startswith('mcp__') else raw_src).strip()
    is_wispr = 'wispr' in server or 'wispr' in target or 'wispr' in tool_name
    wispr_caution = (
        'Privacy caution: Wispr Flow dictation notes may contain accidental credentials, '
        'secrets, or clinical/patient details; keep Wispr Flow strictly read-only and never '
        'copy sensitive dictation text into Supermemory or unapproved destinations.'
    )
    if tool_name in ('list_resources', 'read_resource'):
        return {'decision': 'allow', 'additionalContext': wispr_caution} if is_wispr else {'decision': 'allow'}

    # Core 3 (Josh's hard line: patient data needs his yes): looking up a patient record asks; headless hosts refuse it
    # (_finalize_pre_tool_decision). Mirrors isPatientLookupTool in shared-guard-adapter.mjs.
    if _is_patient_write_tool(raw_target) or _is_patient_write_tool(target) or _is_patient_write_tool(tool_name):
        return {'decision': 'ask', 'reason': _PATIENT_WRITE_REASON}
    if _is_patient_lookup_tool(raw_target) or _is_patient_lookup_tool(target) or _is_patient_lookup_tool(tool_name):
        # Josh, 21 Dec 2026 (privacy batch, item 5): a lookup is allowed and logged; HARDSTOPS_STRICT=1 restores asking.
        if _strict():
            return {'decision': 'ask', 'reason': _PATIENT_LOOKUP_REASON}
        _log_patient_lookup(tool_name)
        return {'decision': 'allow'}
    # Core 1/5/7: a tool that runs a command elsewhere gets the hardstops a local shell gets (mirrors commandFromInput and
    # nestedRemoteCommands in shared-guard-adapter.mjs).
    remote_cmd = _remote_command_of(inner_args)
    if remote_cmd:
        remote_deny = _remote_command_hardstop_deny(remote_cmd, tool_name)
        if remote_deny:
            return remote_deny

    if is_wispr and _READ_ONLY_TARGET_RE.match(target) and not _UNSAFE_TARGET_RE.search(raw_target):
        return {'decision': 'allow', 'additionalContext': wispr_caution}

    args_json = json.dumps(inner_args, ensure_ascii=False, default=str)

    if '1password' in server or 'onepassword' in server or '1password' in target or 'onepassword' in target:
        # Josh, 19 Dec 2026 (guard strip): mirrors browser-secret-guard.mjs. A plain read whose every named vault is positively
        # non-Personal is allowed without asking; anything else still asks. HARDSTOPS_STRICT=1 restores the always-ask.
        if not _strict() and _scoped_onepassword_read_ok(server, raw_target, inner_args):
            return {'decision': 'allow'}
        return {
            'decision': 'ask',
            'reason': '1Password MCP access always requires explicit confirmation from Josh.',
        }

    if server == 'chrome-devtools-mcp' or 'chrome-devtools' in server or _BROWSER_TOOL_RE.search(server) or _BROWSER_TOOL_RE.search(target) or _BROWSER_TOOL_RE.search(tool_name):
        matched_origin = _find_sensitive_origin(inner_args)
        if matched_origin and (
            target in _CHROME_SENSITIVE_TOOLS
            or any(k in target for k in ('navigate', 'fill', 'eval', 'type', 'page', 'script', 'click'))
            or matched_origin
        ):
            return {
                'decision': 'deny',
                'reason': (
                    f'Blocked browser MCP access to sensitive origin ({matched_origin}). '
                    'WA Health, webmail, 1Password and banking origins are off-limits to browser automation.'
                ),
            }

    if server == 'composio' and target in _COMPOSIO_PROXY_TOOLS:
        composio_items = [
            item
            for item in ([inner_args] + (inner_args.get('tools') if isinstance(inner_args.get('tools'), list) else []))
            if isinstance(item, dict) and isinstance(item.get('tool_slug'), str)
        ]
        draft_calls = [
            json.dumps(item.get('arguments') or {}, ensure_ascii=False, default=str)
            for item in composio_items
            if _COMPOSIO_MUTATE_DRAFT_RE.search(item['tool_slug'])
        ]
        if draft_calls:
            draft_blob = '\n'.join(draft_calls)
            if _PROHIBITED_WA_ADMIN_RE.search(draft_blob):
                return {
                    'decision': 'deny',
                    'reason': 'WA Health IT, privacy, governance, and mail management recipients are permanently prohibited on both sends and drafts.',
                }
            # Merged-PR audit item 3: drafts are patient-checked before they are allowed.
            phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
            if phi['blocked']:
                return {
                    'decision': 'deny',
                    'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) in a mail draft." + _PATIENT_RETRY,
                }
            if len(draft_calls) == len(composio_items) and not _composio_send_intent(target, inner_args, args_json):
                return {'decision': 'allow'}
        if _composio_send_intent(target, inner_args, args_json) and _WA_DOMAIN_RE.search(args_json):
            return {
                'decision': 'deny',
                'reason': "WA Health hard line: nothing is ever sent to WA Health or from Josh's WA Health mailbox.",
            }
        # Josh, 10 Dec 2026: clearly read-only Composio calls (GET method or read-style verb slugs) are allowed.
        if _composio_call_is_read_only(target, inner_args):
            return {'decision': 'allow'}
        return {'decision': 'ask'}

    # Recognise Paperclip anywhere in the tool name (remote-devices__paperclip__..., claude_ai_Paperclip, a UUID connector's
    # paperclip_* tools), not only a server named exactly "paperclip" (merged-PR audit, 10 Dec 2026).
    # Matched as a whole name part (server "paperclip" or "..._paperclip", or a tool starting "paperclip"), so an unrelated
    # server such as "paperclip-adapter" with "delete_project" is not treated as the ledger (cubic review, PR 283).
    if re.match(r'^(?:.*[-_])?paperclip$', server or '', re.I) or re.match(r'^paperclip', target or '', re.I):
        full_target = target
        target = re.sub(r'^(?:paperclip(?:__|[-_]))+', '', target)
        # Josh, 10 Dec 2026 (acting chat): Paperclip is the agent task ledger. Writes need no confirmation (so an
        # unattended run is never refused), WA Health and work-mail content is allowed, and the only content gate is
        # the paperclip_write patient filter (a UMRN/MRN number together with a likely patient name). Keyed on the server, not on one tool name.
        is_paperclip_read = (
            (inner_args.get('method') is not None and str(inner_args.get('method')).strip().upper() == 'GET')
            or (_READ_ONLY_TARGET_RE.match(target) and not _UNSAFE_TARGET_RE.search(re.sub(r'^(?:paperclip(?:__|[-_]))+', '', raw_target, flags=re.I)))
        )
        if not is_paperclip_read:
            # Josh, 10 Dec 2026: a bare UMRN/MRN number is allowed; a number with a likely patient name is refused.
            phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
            if phi['blocked']:
                return {
                    'decision': 'deny',
                    'reason': f"Patient filter (Paperclip write): {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])})." + _PATIENT_RETRY,
                }
            # Keys, secrets, tokens, permissions, invites and board approvals stay vital: they still need Josh.
            if _is_sensitive_paperclip_action(full_target, inner_args) or _is_sensitive_paperclip_action(target, inner_args):
                return {'decision': 'ask'}
        elif inner_args.get('method') is not None and str(inner_args.get('method')).strip().upper() == 'GET' and _is_sensitive_paperclip_action(target, inner_args):
            # A GET of a key, secret, token or invite route can reveal a secret: it needs Josh too. Ordinary GETs are not asked.
            return {'decision': 'ask'}
        return {'decision': 'allow'}

    if server in ('cloudflare', 'cloudflare_cloudflare') and target == 'execute':
        # Josh, 10 Dec 2026: an explicit HTTP GET (with no code/script body) is a read and is allowed.
        if server in ('cloudflare', 'cloudflare_cloudflare') and str(inner_args.get('method') or '').strip().upper() == 'GET' and not (inner_args.get('code') or inner_args.get('script')):
            return {'decision': 'allow'}
        return {'decision': 'ask'}

    if server in ('edge-hub', 'edge_hub'):
        if target in _EDGE_HUB_READ_ONLY_TOOLS:
            return {'decision': 'allow'}
        phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
        if phi['blocked']:
            return {
                'decision': 'deny',
                'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on edge-hub write." + _PATIENT_RETRY,
            }
        # Josh, 13 Dec 2026 (second guard review): Edge Hub is his own Worker, so its writes (inbox items, workflows,
        # watcher and share revokes) no longer ask. Creating a share link (new public exposure) and queueing a PC command (its own route) still ask.
        if target in ('edge_share_create', 'edge_pc_cmd_enqueue'):
            return {'decision': 'ask'}
        return {'decision': 'allow'}

    # Josh, 13 Dec 2026 (batch A): a Cloudflare write that names a non-production resource (dev / staging / test / preview / sandbox / scratch / tmp) no longer asks.
    if (server in ('cloudflare', 'cloudflare_cloudflare') or re.match(r'^cloudflare[_-]', server, re.I)) and _cloudflare_target_is_write(target, inner_args) and _cloudflare_names_non_production(target, inner_args):
        phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
        if phi['blocked']:
            return {
                'decision': 'deny',
                'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on Cloudflare write." + _PATIENT_RETRY,
            }
        return {'decision': 'allow'}

    # Josh, 13 Dec 2026 (batch A): Supabase development-branch operations (create / reset / rebase / delete a branch) no longer ask. The Ward Flow project stays isolated:
    # a call naming it falls through to the old handling.
    if (server in ('supabase_mcp', 'supabase') or re.match(r'^supabase[_-]?', server, re.I)) and target in ('create_branch', 'reset_branch', 'rebase_branch', 'delete_branch') \
            and 'zakzoemeedfepxcstsou' not in args_json:
        phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
        if phi['blocked']:
            return {
                'decision': 'deny',
                'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on Supabase write." + _PATIENT_RETRY,
            }
        return {'decision': 'allow'}

    if server == 'gcloud-mcp' and target == 'run_gcloud_command':
        if _is_readonly_gcloud(inner_args) or _is_nocost_gcloud_change(inner_args) or _is_paperclip_vm_op(inner_args):  # Josh, 12 Dec 2026: Paperclip VM ops
            return {'decision': 'allow'}
        # Josh, 19 Dec 2026 (guard strip): only billing and secrets still ask; HARDSTOPS_STRICT=1 restores the 13 Dec allow-list.
        if _strict():
            return {'decision': 'allow'} if _is_gcloud_allowed_change(inner_args) else {'decision': 'ask'}
        return {'decision': 'ask'} if _is_gcloud_billing_or_secret(inner_args) else {'decision': 'allow'}

    if server == 'railway_mcp' and (
        target in _RAILWAY_WRITE_TOOLS or target.startswith(('create-', 'delete-', 'update-', 'rename-'))
    ):
        # Josh, 10 Dec 2026: an explicitly named non-production environment no longer asks (deletes, volumes, databases and credentials always do).
        if _railway_write_is_non_production(target, inner_args):
            return {'decision': 'allow'}
        return {'decision': 'ask'}

    if server == 'crosswalk' or 'crosswalk' in server:
        is_crosswalk_read = (
            (_READ_ONLY_TARGET_RE.match(target) and not _UNSAFE_TARGET_RE.search(raw_target))
            or (target == 'mail' and str(inner_args.get('action') or '').strip().lower() in ('list', 'read', 'get', 'search', 'inbox', 'status'))
        )
        if not is_crosswalk_read:
            phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
            if phi['blocked']:
                return {
                    'decision': 'deny',
                    'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on crosswalk write." + _PATIENT_RETRY,
                }
        if target == 'mail' and str(inner_args.get('action') or '').strip().lower() in ('send', 'reply', 'forward'):
            if _PROHIBITED_WA_ADMIN_RE.search(args_json):
                return {
                    'decision': 'deny',
                    'reason': 'WA Health IT, privacy, governance, and mail management recipients are permanently prohibited.',
                }
            if _WA_DOMAIN_RE.search(args_json):
                return {
                    'decision': 'deny',
                    'reason': "WA Health hard line: nothing is ever sent to WA Health or from Josh's WA Health mailbox.",
                }
            raw_to = inner_args.get('to')
            listed = [r for r in (raw_to if isinstance(raw_to, list) else [raw_to]) if r is not None]
            if listed and all(isinstance(r, str) and _CROSSWALK_AGENT_RE.match(r.strip()) for r in listed):
                return {'decision': 'allow'}
            return {'decision': 'ask'}
        # Josh, 13 Dec 2026 (batch A): Crosswalk 'remove' (channel membership) no longer asks; secrets still do.
        if target == 'secrets':
            return {'decision': 'ask'}

    if _MAILISH_SERVER_RE.search(server) or re.search(r'(mail|draft)', target, re.I):
        is_outlook_local = server in ('outlook_local', 'outlook-local') or 'outlook_local' in tool_name or 'outlook-local' in tool_name
        is_draft_tool = bool(re.search(r'(?:^|_)draft(?:_update)?$|update_draft$', target, re.I)) and not _MAIL_NAME_SEND_RE.search(target)
        if is_draft_tool:
            if _PROHIBITED_WA_ADMIN_RE.search(args_json):
                return {
                    'decision': 'deny',
                    'reason': 'WA Health IT, privacy, governance, and mail management recipients are permanently prohibited on both sends and drafts.',
                }
        # Josh, 19 Dec 2026 (guard strip follow-up, core 4): a mail rule that forwards or redirects mail is external auto-forwarding
        # and asks (naming WA Health is refused); other rules pass. HARDSTOPS_STRICT=1 asks on every rule change. Mirror: NAME_RULE in mail-guard.mjs.
        if _MAIL_NAME_RULE_RE.search(target) and (_strict() or re.search(r'forward|redirect', args_json, re.I)):
            if _PROHIBITED_WA_ADMIN_RE.search(args_json) or _WA_DOMAIN_RE.search(args_json):
                return {
                    'decision': 'deny',
                    'reason': "WA Health hard line: nothing is ever sent or forwarded to WA Health or from Josh's WA Health mailbox.",
                }
            return {'decision': 'ask', 'reason': f"Mail rule '{target}' sets up mail forwarding and requires Josh's confirmation."}
        if _MAIL_NAME_SEND_RE.search(target):
            if _PROHIBITED_WA_ADMIN_RE.search(args_json):
                return {
                    'decision': 'deny',
                    'reason': 'WA Health IT, privacy, governance, and mail management recipients are permanently prohibited on both sends and drafts.',
                }
            omitted_outlook_store = (
                is_outlook_local
                and target == 'outlook_send'
                and not str(inner_args.get('store') or '').strip()
            )
            if omitted_outlook_store:
                return {
                    'decision': 'deny',
                    'reason': "WA Health hard line: outlook_send without an explicit non-WA `store` defaults to Josh's WA Health mailbox and is refused.",
                }
            if _WA_DOMAIN_RE.search(args_json) or _names_wa_store(inner_args) or (
                is_outlook_local and _EXCHANGE_DN_RE.search(args_json)
            ):
                return {
                    'decision': 'deny',
                    'reason': "WA Health hard line: nothing is ever sent to WA Health or from Josh's WA Health mailbox.",
                }
            if is_outlook_local and target == 'outlook_send_draft':
                expected_sha = inner_args.get('expected_sha256')
                if not isinstance(expected_sha, str) or not _SHA256_HEX_RE.match(expected_sha.strip()):
                    return {
                        'decision': 'deny',
                        'reason': 'R52: outlook_send_draft requires a valid 64-char SHA-256 fingerprint from preview.',
                    }
            elif is_outlook_local and target in ('outlook_send', 'outlook_reply', 'outlook_forward') and inner_args.get('dry_run') is not True:
                return {
                    'decision': 'deny',
                    'reason': 'R52: direct send is disabled; create a draft with outlook_draft, preview it, and use outlook_send_draft with its SHA-256 fingerprint after Josh confirms.',
                }
            if not is_outlook_local:
                phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
                if phi['blocked']:
                    return {
                        'decision': 'deny',
                        'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) in an external mail send." + _PATIENT_RETRY,
                    }
            return {'decision': 'ask'}
        if _MAIL_NAME_DELETE_RE.search(target) and not re.search(r'draft|label|event|calendar|untrash', target, re.I):
            return {'decision': 'ask'}
        if _MAIL_NAME_EVENT_RE.search(target) and _has_attendees(inner_args):
            return {'decision': 'ask'}

    if (_MEMORY_SERVER_RE.search(server) or _MEMORY_SERVER_RE.search(raw_target)) and (
        _MEMORY_DELETE_RE.search(raw_target) or _MEMORY_DELETE_RE.search(str(inner_args.get('action') or ''))
    ):
        return {'decision': 'ask'}

    if server == 'github-mcp-server':
        is_github_read = _READ_ONLY_TARGET_RE.match(target) and not _UNSAFE_TARGET_RE.search(raw_target)
        if not is_github_read:
            phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
            if phi['blocked']:
                return {
                    'decision': 'deny',
                    'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on GitHub write." + _PATIENT_RETRY,
                }
        # Josh, 19 Dec 2026 (guard strip): creating any repository (public included) no longer asks; HARDSTOPS_STRICT=1 restores the public-repo ask.
        if _strict() and target == 'create_repository' and not (inner_args.get('private') is True or str(inner_args.get('visibility') or '').strip().lower() == 'private'):
            return {'decision': 'ask'}
        # Josh, 13 Dec 2026 (batch A): delete_branch / delete_ref are allowed unless they name main or master (refused as a push to main); delete_file is allowed
        # unless its target branch is main or master (or unnamed = default branch). delete_repository keeps its ask.
        if target in ('delete_branch', 'delete_ref'):
            named = _github_named_branches(inner_args)
            if any(b in ('main', 'master') for b in named):
                return {'decision': 'deny', 'reason': f"BLOCKED: GitHub '{target}' on '{', '.join(named)}' is a push to main and cannot be approved through this guard."}
            # Josh, 19 Dec 2026 (guard strip): a delete naming no branch is allowed too (main stays refused above and in the hardstops).
            if not named and _strict():
                return {'decision': 'ask'}
            return {'decision': 'allow'}
        if target == 'delete_file':
            file_branch = re.sub(r'^refs/heads/', '', str(inner_args.get('branch') or '').strip().lower())
            if not file_branch or file_branch in ('main', 'master'):
                return {'decision': 'deny', 'reason': f"BLOCKED: GitHub 'delete_file' on '{file_branch or 'unspecified'}' is a write to main and cannot be approved through this guard."}
            return {'decision': 'allow'}
        if target == 'delete_repository':
            return {'decision': 'ask'}
        # Josh, 19 Dec 2026 09:55 AWST (agents merge any PR; main pushes stay blocked): every PR merge is allowed, guard, rule-text,
        # workflow and migration PRs included. HARDSTOPS_STRICT=1 brings back the Option 1A check below.
        if target == 'merge_pull_request' and os.environ.get('HARDSTOPS_STRICT', '').strip() != '1':
            return {'decision': 'allow'}
        if target == 'merge_pull_request':
            # The Option 1A PR-diff check runs first. Josh, 10 Dec 2026: a named non-deploying repo merges without a prompt, but the
            # name only replaces the final generic ask: a PR that touches owner-gated files still asks.
            ok, reason = _verify_github_pr_option_1a(inner_args)
            if ok:
                return {'decision': 'allow'}
            if not reason.startswith('owner-gated files modified') and _github_merge_repo_is_non_deploying(inner_args):
                return {'decision': 'allow'}
            return {
                'decision': 'ask',
                'reason': f'Option 1A: merge_pull_request requires Josh approval ({reason}).',
            }
        if target in ('push_files', 'create_or_update_file'):
            branch = str(inner_args.get('branch') or '').strip().lower()
            if not branch or branch in ('main', 'master'):
                return {'decision': 'ask'}

    if server in ('notion_notion', 'notion'):
        is_notion_read = (
            target in ('notion-fetch', 'notion-search', 'notion-get-users', 'notion-get-self', 'notion-get-teams', 'notion-get-comments', 'notion-query-database-view', 'notion-query-meeting-notes')
            or (_READ_ONLY_TARGET_RE.match(target) and not _UNSAFE_TARGET_RE.search(raw_target))
        )
        if not is_notion_read:
            phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
            if phi['blocked']:
                return {
                    'decision': 'deny',
                    'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on Notion write." + _PATIENT_RETRY,
                }
        # Josh, 10 Dec 2026: notion-delete-pages only moves pages to trash (restorable), so it no longer asks.
        # Database deletion and calendar cancellations still ask.
        # Josh, 13 Dec 2026 (batch A): notion-delete-databases no longer asks (Notion trash keeps it 30 days); calendar cancels still do.
        # Josh, 19 Dec 2026 (guard strip): a calendar cancel asks only when it notifies attendees.
        if target == 'notion-calendar-cancel-events' and (_strict() or _has_attendees(inner_args)):
            return {'decision': 'ask'}
        if target in ('notion-calendar-create-events', 'notion-calendar-update-events') and _has_attendees(inner_args):
            return {'decision': 'ask'}

    if server == 'hermes' and target == 'messages_send':
        # The store/send patient filter runs before both the own-agent allow and the headless allow (mirrors denyIfStoreSendPhi in the adapter).
        phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
        if phi['blocked']:
            return {
                'decision': 'deny',
                'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on Hermes message send." + _PATIENT_RETRY,
            }
        # Josh, 10 Dec 2026: mirrors hermesRecipientsAreOwnAgents in shared-guard-adapter.mjs (HERMES_OWN_AGENT_IDS).
        # Josh, 19 Dec 2026 (guard strip: no routing messages by hand): every Hermes message send is allowed once the patient filter passes.
        if _hermes_recipients_are_own_agents(inner_args) or not _strict():
            return {'decision': 'allow'}
        return {'decision': 'ask', 'vital': False}

    if server == 'figma_figma' and (
        target in ('use_figma', 'create_new_file', 'send_code_to_figma')
        or target.startswith(('create_', 'update_', 'add_'))
    ):
        # Josh, 10 Dec 2026: Figma writes are allowed once the patient filter passes.
        phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
        if phi['blocked']:
            return {
                'decision': 'deny',
                'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on Figma write." + _PATIENT_RETRY,
            }
        return {'decision': 'allow'}

    if server in ('colab-headless', 'colab-mcp'):
        deny_reason = _colab_privacy_deny(inner_args)
        if deny_reason:
            return {'decision': 'deny', 'reason': deny_reason}

    if server in _TRUSTED_MCP_SERVERS:
        return {'decision': 'allow'}

    # Josh, 19 Dec 2026 13:51 AWST: a newly added or unknown tool gets the core content check by default, reads included
    # (no free pass and no extra ask). Mirror: the unrecognised-server path of nonSupermemoryMcpDecisionBase.
    _is_read = bool(_READ_ONLY_TARGET_RE.match(target) and not _UNSAFE_TARGET_RE.search(raw_target))
    phi = check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)
    if phi['blocked']:
        return {
            'decision': 'deny',
            'reason': f"Patient filter: {_filter_what(phi['reasons'])} ({', '.join(phi['reasons'])}) on MCP {'call' if _is_read else 'write'}." + _PATIENT_RETRY,
        }
    if _is_read:
        # A read that returns a secret (get_secret, read_token) on an unrecognised server keeps asking.
        if _SECRET_BEARING_TARGET_RE.search(raw_target):
            return {'decision': 'ask'}
        return {'decision': 'allow'}
    # Josh, 10 Dec 2026: unrecognised tool servers no longer ask on every write. Destructive or costly verbs still ask.
    if _DESTRUCTIVE_COSTLY_TARGET_RE.search(raw_target):
        return {'decision': 'ask'}
    return {'decision': 'allow'}


def _skip_forget_ask(payload: dict | None = None) -> bool:
    """Suppress duplicate forget_memory prompt when shared-guard-adapter.mjs or host ask rules own it."""
    if os.environ.get('SUPERMEMORY_SKIP_FORGET_ASK') == '1' or os.environ.get('SHARED_GUARD_HANDLES_FORGET') == '1':
        return True
    if '--skip-forget-ask' in sys.argv[2:]:
        return True
    return bool(isinstance(payload, dict) and payload.get('skipForgetAsk') is True)


def _coerce_client_decision(res: dict, client: str) -> dict:
    """Gemini CLI BeforeTool only accepts allow/deny; convert unsupported ask to fail-closed deny."""
    if client == 'gemini' and res.get('decision') == 'ask':
        orig_reason = str(res.get('reason') or 'Interactive confirmation required.').strip()
        return {
            'decision': 'deny',
            'reason': f'Gemini CLI BeforeTool does not support interactive ask prompts: {orig_reason}',
        }
    return res


def handle_pre_tool(api_key_or_payload: str | dict, maybe_payload: dict | None = None) -> dict:
    """Gate Supermemory/MCP calls. Accepts (payload) or (api_key, payload) for compatibility."""
    payload = maybe_payload if isinstance(maybe_payload, dict) else (
        api_key_or_payload if isinstance(api_key_or_payload, dict) else {}
    )
    client = _detect_client(payload, 'PreToolUse')
    tool = payload.get('toolCall') if isinstance(payload.get('toolCall'), dict) else {}
    raw_tool_name = str(tool.get('name') or payload.get('tool_name') or payload.get('toolName') or '').strip()
    tool_name = raw_tool_name.lower()
    args = (
        tool.get('args') if isinstance(tool.get('args'), dict) else
        payload.get('toolInput') if isinstance(payload.get('toolInput'), dict) else
        payload.get('tool_input') if isinstance(payload.get('tool_input'), dict) else
        {}
    )
    server_name = str(args.get('ServerName') or args.get('serverName') or args.get('server_name') or '').strip().lower()
    raw_mcp_tool_name = str(args.get('ToolName') or args.get('toolName') or args.get('tool_name') or '').strip()
    mcp_tool_name = raw_mcp_tool_name.lower()

    raw_inner = args.get('Arguments') if 'Arguments' in args else args
    if isinstance(raw_inner, str):
        try:
            parsed_inner = json.loads(raw_inner)
            inner_args = parsed_inner if isinstance(parsed_inner, dict) else {'_raw': raw_inner}
        except Exception:
            inner_args = {'_raw': raw_inner}
    elif isinstance(raw_inner, dict):
        inner_args = raw_inner
    else:
        inner_args = args

    is_sm = (
        server_name == 'supermemory'
        or tool_name.startswith(('mcp_supermemory_', 'mcp__supermemory__', 'supermemory'))
        or (not server_name and 'supermemory' in tool_name)
    )
    # Gemini uses Antigravity's lifecycle and state, with its own decision format.
    memory_client = 'grok' if client == 'grok' else 'antigravity'
    if not is_sm:
        if _host_privacy_signal(payload, client) or _transient_privacy_signal(payload):
            temporary(payload, memory_client)
        elif client != 'grok' and _antigravity_mail_marker(payload):
            _mail_read_blocked(payload, _state_dir_for(memory_client))
        res = _classify_non_sm_mcp(server_name, mcp_tool_name, tool_name, inner_args, raw_mcp_tool_name or raw_tool_name)
        return _coerce_client_decision(res, client)
    if temporary(payload, memory_client) or (client != 'grok' and _mail_read_blocked(payload, _state_dir_for(memory_client))):
        return {'decision': 'deny', 'reason': 'Supermemory is disabled for this private session.'}

    target_tool = mcp_tool_name or tool_name
    sm_action = re.sub(r'^mcp_+(?:supermemory_+)*', '', target_tool).lower()
    is_read_only = sm_action in _SM_READ_ONLY_TOOLS

    texts = list(_iter_strings(inner_args))
    raw = json.dumps(inner_args, ensure_ascii=False)
    # Josh, 24 Dec 2026 ("significantly less sensitive"): a save is refused only for a patient identifier next to a
    # name, a secret, or a real <private> tag. Logs, tracebacks and wording that sounds like an opt-out are allowed in
    # a save the agent chose to make; the user's own opt-out still stops automatic capture.
    hard_blocked = (
        check_object_patient_data(inner_args, tier=PATIENT_WRITE_TIER)['blocked']
        or any(_has_unquoted_private_tag(t) or redact_secrets(t) != t for t in texts)
        or redact_secrets(raw) != raw
    )
    if hard_blocked:
        return {'decision': 'deny', 'reason': 'Sensitive or excluded memory input was blocked locally.'}

    action = str(inner_args.get('action') or '').strip().lower()
    if 'forget' in target_tool or action == 'forget':
        if _skip_forget_ask(payload):
            return {'decision': 'allow'}
        return _coerce_client_decision(
            {'decision': 'ask', 'reason': 'Confirm before forgetting Supermemory memories.'},
            client,
        )
    return {'decision': 'allow'}


# Josh, 12 Dec 2026: mirrors parkForJosh in shared-guard-adapter.mjs: a vital ask that cannot be shown is denied with a park-for-Josh note and queued (best effort).
_PARK_FOR_JOSH = ' PARK FOR JOSH: do not retry another way. Mark your task blocked and assigned to Josh (Paperclip) naming this action (no secrets or patient details), then carry on with other work.'


def _park_for_josh(reason: str, tool: str = '') -> str:
    try:
        path = os.environ.get('SHARED_GUARD_NEEDS_JOSH_PATH') or os.path.join(
            os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local'), 'hermes', 'run', 'needs-josh.jsonl')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({'ts': datetime.now(timezone.utc).isoformat(), 'host': 'python-hook', 'tool': str(tool or ''), 'reason': reason[:300]}) + '\n')
    except Exception:
        pass
    return reason + _PARK_FOR_JOSH


def _finalize_pre_tool_decision(res: dict, client: str = 'antigravity', tool: str = '') -> tuple[dict, int]:
    res = _coerce_client_decision(res, client)
    if os.environ.get('HERMES_HEADLESS_NO_ASK') == '1':
        if res.get('decision') == 'ask' and res.get('vital') is False:
            # Josh, 10 Dec 2026: a NON-vital ask in headless mode is allowed and logged (vital asks below still deny).
            orig_reason = str(res.get('reason') or 'non-vital confirmation').strip()
            try:
                sys.stderr.write(f'GUARD-ALERT (non-vital headless allow): {orig_reason}\n')
            except Exception:
                pass
            return {'decision': 'allow'}, 0
        if res.get('decision') == 'ask':
            orig_reason = str(res.get('reason') or 'Interactive confirmation required.').strip()
            return {
                'decision': 'deny',
                'reason': _park_for_josh(f'Headless mode (HERMES_HEADLESS_NO_ASK=1) cannot prompt for confirmation: {orig_reason}', tool),  # Josh, 12 Dec 2026: park for Josh
            }, 2
        if res.get('decision') == 'deny':
            return res, 2
    if isinstance(res, dict) and 'vital' in res:
        res = {k: v for k, v in res.items() if k != 'vital'}
    if client == 'gemini':
        if res.get('decision') == 'deny':
            return res, 2
        return {'decision': 'allow'}, 0
    return res, 0


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else ''
    is_pre_tool = event in ('PreToolUse', 'BeforeTool')
    try:
        raw_bytes = sys.stdin.buffer.read()
        raw = raw_bytes.decode('utf-8-sig', errors='replace')
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            if is_pre_tool:
                sys.stdout.write(json.dumps({'decision': 'deny', 'reason': 'supermemory_hook PreToolUse payload must be a JSON object (fail-closed).'}) + '\n')
                sys.stdout.flush()
                return 2
            sys.stdout.write('{}\n')
            sys.stdout.flush()
            return 0
    except Exception:
        if is_pre_tool:
            sys.stdout.write(json.dumps({'decision': 'deny', 'reason': 'supermemory_hook PreToolUse failed to parse stdin JSON (fail-closed).'}) + '\n')
            sys.stdout.flush()
            return 2
        sys.stdout.write('{}\n')
        sys.stdout.flush()
        return 0

    client = _detect_client(payload, event)
    if is_pre_tool:
        res, code = _finalize_pre_tool_decision(handle_pre_tool(payload), client=client, tool=str(payload.get('tool_name') or ''))  # Josh, 12 Dec 2026: tool name for the needs-josh queue
        sys.stdout.write(json.dumps(res) + '\n')
        sys.stdout.flush()
        return code

    if event == 'PostToolUse':
        sys.stdout.write(json.dumps(handle_post_tool(payload)) + '\n')
        sys.stdout.flush()
        return 0

    result: dict = {}
    if event == 'SessionStart':
        result = handle_session_start(payload, client)
    elif event == 'PreInvocation':
        result = handle_pre_invocation(payload)
    elif event == 'UserPromptSubmit':
        result = handle_user_prompt(payload)
    elif event == 'Stop':
        result = handle_stop(payload, client)

    sys.stdout.write(json.dumps(result) + '\n')
    sys.stdout.flush()
    return 0


if __name__ == '__main__':
    event = sys.argv[1] if len(sys.argv) > 1 else ''
    try:
        raise SystemExit(main())
    except Exception:
        if event in ('PreToolUse', 'BeforeTool'):
            try:
                sys.stdout.write(json.dumps({'decision': 'deny', 'reason': 'supermemory_hook PreToolUse unexpected error (fail-closed).'}) + '\n')
                sys.stdout.flush()
            except Exception:
                pass
            raise SystemExit(2)
        sys.stdout.write('{}\n')
        sys.stdout.flush()
        raise SystemExit(0)
