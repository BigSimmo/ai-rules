#!/usr/bin/env python3
"""L7.0 Minimal, zero-dependency, fail-closed vital hard-stop guard (Python).

Mirrors hardstops.mjs for Python hooks, Hermes, and Antigravity:
  1. Vital fence (R57, R98): ESTOP, no force-push, no protected deletes, no secret
     printing, no WA Health send without R52 receipt, no push to main (Josh, 19 Dec
     2026: main is reached only through pull requests).
  2. Signature-verified approvals (R38, R41): single channel bound to Josh's
     approver ID, or relayed with verbatim quote + source + time + scope.
  3. (Retired 10 Dec 2026) Godmode session lock (R104): no longer enforced here. The lock
     helpers remain; godmode stays inside the vital fence like any other caller.
  4. Untrusted-content taint rule (R102, Q182): mail/web/board/untrusted memory
     cannot trigger any vital action or satisfy approvals.
  5. Production writes, deploys and DB migrations (L1.15): Josh, 19 Dec 2026, full
     autonomy: agents may do them without a `prod open` window or a signed per-migration
     OK. Each one is still refused from untrusted content (taint rule) and is logged to
     the prod write log. The window code and scripts/prod.mjs were deleted.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import pathlib
import re
import stat
import time
from datetime import datetime, timedelta, timezone

AGENT_ENV_MARKERS = (
    "CLAUDECODE", "CODEX_CI", "CODEX_SANDBOX", "ANTIGRAVITY_AGENT",
    "HERMES_AGENT", "OPENCLAW_AGENT", "PAPERCLIP_RUN_ID", "PAPERCLIP_WORKER_LEASE_ID",
)

UNTRUSTED_SOURCES = frozenset({
    "mail", "email", "web", "webpage", "board", "crosswalk", "pr_comment",
    "external_doc", "memory_untrusted", "untrusted",
})

VITAL_ACTIONS = frozenset({
    "push_main", "force_push", "protected_delete", "print_secret",
    "wa_health_send", "prod_write", "prod_deploy", "db_migration",
    "rule_edit", "guard_edit", "prod_open", "prod_close", "estop_release",
    # Josh, 10 Dec 2026: "godmode" removed from the vital actions (hard deny on godmode / obliteratus removed).
    "approval_grant",
})

# Josh, 19 Dec 2026 00:02 AWST ("full permission", "Maximal control and autonomy", "all of them can do everything I can do"):
# agents merge any PR (never pushing main directly), edit guards and rules, deploy and change production without a signed approval. Still needing
# Josh's signed approval: clearing an ESTOP and granting an approval on his behalf. Everything in VITAL_ACTIONS is still
# refused when it comes from untrusted content (mail, web, boards, PR comments). Mirrors hardstops.mjs.
FULL_AUTONOMY = {"since": "2026-12-19T00:02+08:00", "source": "josh, AI System project chat"}
SENSITIVE_APPROVAL_ACTIONS = frozenset({
    "estop_release", "approval_grant",
})
# One-step undo without a redeploy: HARDSTOPS_STRICT=1 (or opts["strict"]) brings back the pre-19-Dec signed-approval check for guard edits. The prod open window and per-migration signed OK were deleted (Josh, 19 Dec 2026).
STRICT_SENSITIVE_APPROVAL_ACTIONS = frozenset({
    "guard_edit", "prod_open", "prod_close",
    "estop_release", "approval_grant",
})


def hardstops_strict(cfg: dict | None = None) -> bool:
    cfg = cfg if isinstance(cfg, dict) else {}
    if isinstance(cfg.get("strict"), bool):
        return cfg["strict"]
    env = cfg.get("env")
    env = env if isinstance(env, dict) else os.environ
    return str(env.get("HARDSTOPS_STRICT") or "").strip() == "1"

_TIER1_TRUSTED_SURFACES = frozenset({
    "antigravity_chat",
    "josh_chat",
    "hermes_cloud_relay",
})
# Josh, 19 Dec 2026: kept as it was. These actions need no receipt any more under full autonomy, so a Tier-1 batch receipt never needs to carry them.
_TIER2_VITAL_ACTIONS = frozenset({
    "db_migration",
    "wa_health_send",
    "prod_open",
    "estop_release",
    "backups_delete",
    "push_main",
    "main_push",
    "force_push",
    "rule_decision_tag",
})


def _norm_batch_target(p) -> str:
    return str(p or "").strip().replace("\\", "/").rstrip("/").lower()


def validate_tier1_batch_approval(
    receipt,
    *,
    item_id: str = "",
    target_path: str = "",
    action: str = "non_vital_edit",
    now_ms: int | float | None = None,
) -> dict:
    """Validate a #60 Tier-1 batch approval receipt (non-vital carry-through only)."""
    now = _now_ms() if now_ms is None else now_ms
    errors: list[str] = []
    act = str(action or "").strip().lower()
    item = str(item_id or "").strip()

    if act in _TIER2_VITAL_ACTIONS or item.lower() in _TIER2_VITAL_ACTIONS:
        vital = act if act in _TIER2_VITAL_ACTIONS else item
        errors.append(f"VITAL_TIER2_REQUIRES_CRYPTO_PROOF:{vital}")
    if not isinstance(receipt, dict):
        errors.append("INVALID_RECEIPT")
        return {
            "allowed": False,
            "batch_id": None,
            "item_id": item,
            "target_path": target_path or None,
            "action": act,
            "errors": errors,
        }
    if receipt.get("tier") != "non_vital_batch":
        errors.append(f"INVALID_TIER:{receipt.get('tier')}")
    surf = str(receipt.get("approval_surface") or "").strip().lower()
    if surf not in _TIER1_TRUSTED_SURFACES:
        errors.append(f"TAINTED_APPROVAL_SURFACE:{surf or 'missing'}")
    exp_ms = _parse_iso_ms(str(receipt.get("expires_at") or ""))
    valid_now = isinstance(now, (int, float)) and not isinstance(now, bool) and math.isfinite(now)
    if exp_ms is None or not valid_now or now >= exp_ms:
        errors.append("RECEIPT_EXPIRED")
    raw_excluded = receipt.get("excluded_items")
    excluded = [str(x) for x in raw_excluded] if isinstance(raw_excluded, list) else []
    raw_approved = receipt.get("approved_items")
    approved = [str(x) for x in raw_approved] if isinstance(raw_approved, list) else []
    if item and item in excluded:
        errors.append(f"ITEM_EXCLUDED:{item}")
    if not item or item not in approved:
        errors.append(f"ITEM_NOT_APPROVED:{item or 'missing'}")
    want = _norm_batch_target(target_path)
    raw_targets = receipt.get("allowed_targets")
    allowed_targets = (
        [t for t in (_norm_batch_target(x) for x in raw_targets) if t]
        if isinstance(raw_targets, list)
        else []
    )
    if not want or want not in allowed_targets:
        errors.append(f"TARGET_NOT_IN_ALLOWED_TARGETS:{target_path or 'missing'}")
    return {
        "allowed": len(errors) == 0,
        "batch_id": receipt.get("batch_id") or None,
        "item_id": item,
        "target_path": target_path or None,
        "action": act,
        "errors": errors,
    }


# Josh, 13 Dec 2026 (batch A): main/master only counts as a whole refspec token; feature/main-menu, fix/master-data and HEAD:refs/heads/domain-main are ordinary branches.
_PUSH_MAIN_RE = re.compile(
    r"\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:(?:^|[\s:+\"'])(?:refs/heads/)?(?:main|master)(?=$|[\s:\"'])|(?:^|\s)(?:--all|--branches|--mirror)(?=\s|$)|refs/heads/\*)",
    re.I,
)
# Josh, 19 Dec 2026: a push that can wipe history is refused with force-push:
# --mirror or --prune (deletes remote branches) and deleting main/master (`:main`, `--delete main`, `-d main`).
_HISTORY_WIPING_PUSH_RE = re.compile(
    r"\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:(?:^|\s)(?:--mirror|--prune)(?=\s|$)|(?:^|\s)(?:--delete|-d)\s+(?:\S+\s+)?(?:refs/heads/)?(?:main|master)(?=$|[\s\"'])|(?:^|\s):(?:refs/heads/)?(?:main|master)(?=$|[\s\"']))",
    re.I,
)
_FORCE_PUSH_RE = re.compile(
    r"\bgit(?:\.exe)?\b[^\n;&|]*\bpush\b[^\n;&|]*(?:\s(?:-[A-Za-z]*f[A-Za-z]*|--force(?:-with-lease(?:=[^\s;&|]+)?|-if-includes)?)\b|\s\+\S+)",
    re.I,
)
_DESTRUCTIVE_RE = re.compile(
    r"\b(?:rm|rmdir|rd|del|erase|Remove-Item|Move-Item|Rename-Item|shred|unlink|rimraf|rmtree|rmSync|rmdirSync|unlinkSync)\b"
    r"|\bgit\s+(?:branch\s+[^\n;&|]*-D\b|worktree\s+remove\s+[^\n;&|]*(?:-f|--force)\b|reset\s+--hard\b|clean\s+-[^\n;&|]*f)",
    re.I,
)
# Josh, 13 Dec 2026 (batch A): ai-rules protection narrowed to the folder itself (or its /* contents) and its .git folder; ordinary files inside stay deletable/movable (guard files have their own guard-path protection).
_PROTECTED_TARGET_RE = re.compile(
    r"(?:(?:C:)?[/\\]Users[/\\]joshs[/\\](?:Backups\b|ai-rules(?:[/\\]?(?=$|[\s\"'|;&)>,])|[/\\]\*(?=$|[\s\"'|;&)>,])|[/\\]\.git(?![\w.-])))"
    r"|D:[/\\](?:secrets|Backups|Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff)\b"
    r"|global-rules\.md\b|BasicMemory\b|\.claude[/\\]projects[/\\][^/\\\s]+[/\\]memory\b)",
    re.I,
)
# Review fix (13 Dec 2026): mirror of PROTECTED_DOTSEG_RE in hardstops.mjs (ai-rules/../ai-rules reaches a protected root).
_PROTECTED_DOTSEG_RE = re.compile(
    r"(?:(?:C:)?[/\\]Users[/\\]joshs[/\\](?:Backups|ai-rules)|D:[/\\](?:secrets|Backups|Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff))"
    r"[^\s\"'|;&]*[/\\]\.\.(?=[/\\]|$|[\s\"'|;&)>,])",
    re.I,
)
_ENV_TEMPLATE_SUFFIX = r"(?!\.(?:example|sample|template|schema|defaults|dist|md|txt)(?=$|[\s\"'|;&>]))"
# Josh, 13 Dec 2026 (batch A): `printenv PATH` (ordinary names only) is allowed; bare printenv, secret-looking names and `gh auth token` / `gh auth status --show-token|-t` stay refused.
_PRINTENV_ARGS_RE_SRC = r"\bprintenv\b(?!(?:[ \t]+(?:PATH|PATHEXT|HOME|USER|USERNAME|SHELL|PWD|LANG|TERM|TMP|TEMP|TMPDIR|OS|COMPUTERNAME|USERPROFILE|APPDATA|LOCALAPPDATA|NODE_ENV|PYTHONPATH))+[ \t]*(?:$|[\n;|&)>]))"
_GH_TOKEN_RE_SRC = r"\bgh(?:\.exe)?\s+auth\s+(?:token\b|status\b[^\n;&|]*\s(?:--show-token\b|-[A-Za-z]*t[A-Za-z]*\b))"
_SECRET_PRINT_CMD_RE = re.compile(
    r"(?:" + _PRINTENV_ARGS_RE_SRC + r"|" + _GH_TOKEN_RE_SRC + r""
    r"|\b(?:Get-ChildItem|gci|ls|dir)(?:\s+-[A-Za-z]+)*\s+Env:(?:\\?\*?)?(?=$|[\s;|&)>\]\"']|\b[A-Za-z0-9_]*)"
    r"|\b(?:Get-Item|gi)(?:\s+-[A-Za-z]+)*\s+Env:[\\\/]?[A-Za-z0-9_]+"
    r"|\bop\s+read\b"
    r"|\b(?:cat|Get-Content|gc|type|head|tail|more|less)(?=[ \t])[^\n;&|]*?(?<=[ \t/\\'\"])\.env" + _ENV_TEMPLATE_SUFFIX + r"(?:\.[A-Za-z0-9_-]+)*(?=$|[\s\"'|;&>])"
    r"|\b(?:Get-Content|gc|cat)\s+Env:[\\\/]?[A-Za-z0-9_]+"
    r"|\[(?:System\.)?Environment\]::GetEnvironmentVariables\s*\(\s*\))",
    re.I,
)
_ENV_PRINT_NON_ITEM_RE = re.compile(
    _PRINTENV_ARGS_RE_SRC + r"|" + _GH_TOKEN_RE_SRC + r"|\bop\s+read\b"
    r"|\b(?:cat|Get-Content|gc|type|head|tail|more|less)(?=[ \t])[^\n;&|]*?(?<=[ \t/\\'\"])\.env" + _ENV_TEMPLATE_SUFFIX + r"(?:\.[A-Za-z0-9_-]+)*(?=$|[\s\"'|;&>])"
    r"|\b(?:Get-ChildItem|gci|ls|dir)(?:\s+-[A-Za-z]+)*\s+Env:(?:\\?\*?)?(?=$|[\s;|&)>\]\"'])"
    r"|\[(?:System\.)?Environment\]::GetEnvironmentVariables\s*\(\s*\)",
    re.I,
)
_BARE_ENV_DUMP_RE = re.compile(r"^\s*(?:command\s+|sudo\s+)?env(?:\s+(?:--null|-0))?\s*(?:[>|].*)?$", re.I)
_SECRET_VAR_TOKEN_RE = re.compile(r"(?:\$(?:env:|\{(?:env:)?)?|%)([A-Za-z0-9_]+)%?\b", re.I)
_PS_ENV_ITEM_RE = re.compile(r"\b(?:Get-Item|gi|Get-Content|gc|cat|Get-ChildItem|gci|ls|dir)(?:\s+-[A-Za-z]+)*\s+Env:[\\\/]?([A-Za-z0-9_]+)\b", re.I)
_DOTNET_ENV_GET_RE = re.compile(r"\[(?:System\.)?Environment\]::GetEnvironmentVariable\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]", re.I)
_SECRET_WORD_RE = re.compile(r"(?:^|_)(?:(?:API|AUTH|SECRET|PRIVATE|ACCESS|BOT|SIGNING|JWT|BEARER|SESSION|CLIENT|ADMIN|ROOT|MASTER|OAUTH|REFRESH|ENCRYPTION)_?KEY|HMAC(?:_?KEY)?|APIKEY|TOKEN|SECRET|PASSWORD|PASSWD)(?:_|\d|$)", re.I)
_NON_SECRET_VAR_RE = re.compile(r"^(?:.*_)?(?:PUBLIC_KEY|CACHE_KEY|SORT_KEY|PRIMARY_KEY|FOREIGN_KEY|PARTITION_KEY|HASH_KEY|MAX_TOKENS|TOKEN_COUNT|KEYBOARD(?:_|$)|KEYMAP|KEYCODE|MONKEY|DONKEY|KEYRING|KEYCHAIN)|_(?:NAME|LEN|LENGTH|COUNT|SIZE|ENABLED|MODE|TYPE|LABEL|HINT)$", re.I)
_SECRET_OUTPUT_VERB_RE = re.compile(
    r"(?:^|[\s;|&(])(?:echo|printf|Write-Output|Write-Host|Write-Information|Write-Warning|Write-Error"
    r"|Out-Host|Out-String|Out-File|Set-Content|Add-Content|Format-Table|Format-List|tee|print|pprint"
    r"|console\.(?:log|dir|info|warn|error)|sys\.stdout\.write|process\.stdout\.write|puts|cat)\b",
    re.I,
)
_HTTP_VERBOSE_SECRET_RE = re.compile(
    r"\b(?:curl|wget|http|https|xh|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^\n;&|]*"
    r"(?:\s(?:-[A-Za-z]*v[A-Za-z]*|--verbose|--trace(?:-ascii|-config)?)\b)",
    re.I,
)
_PS_BARE_SECRET_EXPR_RE = re.compile(
    r"^\s*(?:\$env:([A-Za-z0-9_]+)|(?:\(\s*)?(?:Get-Item|gi|Get-Content|gc)\s+Env:[\\\/]?([A-Za-z0-9_]+)(?:\s*\)\.(?:Value|ToString\(\)))?|\$\(([^)]+)\)|\[(?:System\.)?Environment\]::GetEnvironmentVariable\s*\(\s*['\"]([A-Za-z0-9_]+)['\"][^)]*\))\s*(?:[>|].*)?$",
    re.I,
)
_PY_NODE_ENV_WHOLE_RE = re.compile(
    r"\b(?:print|pprint|repr|json\.dumps|console\.(?:log|dir|info|warn|error)|process\.stdout\.write|sys\.stdout\.write|JSON\.stringify)\s*\([^()\r\n]*(?:\bos\.environ(?:\.(?:copy|items|values)\s*\(\s*\))?(?!\s*\[|\s*\.get\b)|\bprocess\.env(?![.\[]\s*[A-Za-z0-9_'\"]))",
    re.I,
)
_PY_NODE_ENV_ACCESS_RE = re.compile(
    r"(?:os\.environ\s*\[\s*['\"]([A-Za-z0-9_]+)['\"]\s*\]|os\.(?:environ\.get|getenv)\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]|process\.env\.([A-Za-z0-9_]+)\b|process\.env\s*\[\s*['\"]([A-Za-z0-9_]+)['\"]\s*\])",
    re.I,
)
_OUTPUT_CALL_RE = re.compile(r"\b(?:print|pprint|console\.(?:log|dir|info|warn|error)|process\.stdout\.write|sys\.stdout\.write)\s*\(", re.I)
_NON_EXEC_PROSE_STMT_RE = re.compile(r"^(?:echo|printf|Write-Output|Write-Host|git(?:\.exe)?(?:\s+-C\s+(?:\"[^\"]*\"|'[^']*'|\S+))?\s+(?:log|show|diff|commit|tag|branch\s+(?!.*-D)|status|blame)|gh\s+pr\s+(?:create|edit|comment|view))\b", re.I)
_GREP_SWITCH_RE = re.compile(r"^(?:-[EFGPHhirRInlLqsvwxczo]+|--(?:fixed-strings|ignore-case|line-number|recursive|quiet))$")
_SEARCH_SWITCHES = {
    "rg": re.compile(r"^(?:-[FHhinlNqSsvwxoc]+|--(?:fixed-strings|ignore-case|line-number|quiet|hidden|no-ignore))$"),
    "grep": _GREP_SWITCH_RE,
    "egrep": _GREP_SWITCH_RE,
    "fgrep": _GREP_SWITCH_RE,
    "git": re.compile(r"^(?:-[EFGPHIhinlLqvwoc]+|--(?:fixed-strings|ignore-case|line-number|quiet))$"),
    "ag": re.compile(r"^-[iNnQsSvw]+$"),
    "findstr": re.compile(r"^/[bilrsvxmnop]$", re.I),
    "select-string": re.compile(r"^-(?:SimpleMatch|CaseSensitive|Quiet|List|AllMatches|NotMatch)$", re.I),
}
_SEARCH_WORD_RE = re.compile(r'[ \t]*("[^"\'&;\x00-\x1f\\]*"|\'[^"\'&;\x00-\x1f]*\'|[A-Za-z]:\\[-\w./:+\\]+|[-\w./:+]+)(?=[ \t]|$)')
_BLANK_SHELL_UNSAFE_RE = re.compile(r'[\\`^$%!(){}<>\x00-\x08\x0b-\x1f\u2018-\u201f\u2028\u2029]')
_WIN_DRIVE_PATH_RE = re.compile(r'(?:^|(?<=[ \t]))[A-Za-z]:\\(?:[-\w./:+]|\\(?=[A-Za-z0-9_.]))+(?=[ \t]|$)')
_SUBSTITUTION_RE = re.compile(r"\$\(|`|<\(|>\(|\$\{|@\(")
_HS_ENCODED_CMD_FLAG_RE = re.compile(r"^-(?:e|ec|en|enc|enco|encod|encode|encoded|encodedc|encodedco|encodedcom|encodedcomm|encodedcomma|encodedcomman|encodedcommand)$", re.I)
_CONCAT_PAIR_RE = re.compile(r"(['\"])((?:\\.|(?!\1)[^\\])*)\1\s*\+\s*(['\"])((?:\\.|(?!\3)[^\\])*)\3")


def _is_secret_var_name(name: str) -> bool:
    n = str(name or "").strip()
    if not n or _NON_SECRET_VAR_RE.search(n):
        return False
    return bool(_SECRET_WORD_RE.search(n))


_INLINE_LANG_EXEC_RE = re.compile(r"^(?:node|deno|bun|python[\d.]*|py)(?:\.exe)?\s+(?:-[A-Za-z]+\s+)*-(?:e|c)\b", re.I)
_INLINE_RUNTIME_DELETE_RE = re.compile(
    r"\b(?:subprocess|os\.(?:system|popen)|child_process|execSync|execFile|spawn|shutil\.|fs\.|promises\.|rimraf|rmtree|rmSync|rmdirSync|unlinkSync|renameSync|os\.(?:remove|unlink|rmdir|rename)|require\s*\(\s*['\"](?:node:)?fs(?:/promises)?['\"]\s*\)|import\b[^;\n]*\bnode:fs)\b|(?<![.\w])(?:eval|exec)\s*\(|\bgetattr\s*\(\s*Path\b|\bgetattr\s*\((?:[^()]|\([^()]*\))*?,\s*['\"](?:unlink|rmdir|rm(?:dir|tree|sync)?|rename(?:sync)?|replace|write(?:_text|_bytes|file(?:sync)?|sync)?|open(?:sync)?|remove|rmtree|system|popen|spawn(?:sync)?|exec(?:file(?:sync)?|sync)?)['\"]|\.(?:unlink|rmdir|rm|rename|write_text|write_bytes)\s*\(|\bPath\.replace\s*\(|\.replace\s*\((?!\s*(?:(?:year|month|day|hour|minute|second|microsecond|tzinfo|fold)\s*=|\{))(?:[^,()]|\([^)]*\))*\)|\.open\s*\((?:[^()]|\([^()]*\))*?['\"](?:[wax](?:[tb]\+?|\+[tb]?)?|[tb](?:[wax]\+?|\+[wax])|\+(?:[wax][tb]?|[tb][wax])|r(?:[tb]\+|\+[tb]?)|[tb](?:r\+|\+r)|\+(?:r[tb]?|[tb]r))\\?['\"]",
    re.I,
)


def _hs_resolve_literal_vars(text: str) -> str:
    if not isinstance(text, str) or "=" not in text:
        return text
    vars_map: dict[str, str] = {}
    for m in re.finditer(r"(?:^|[;\r\n\"'])\s*(?:(?:const|let|var|export|local)\s+)?\$?([A-Za-z_]\w*)\s*=\s*(['\"])([^\r\n]*?)\2(?=\s*(?:[;\r\n]|$))", text):
        vars_map[m.group(1)] = m.group(3)
    if not vars_map:
        return text
    out = text
    for name, val in vars_map.items():
        esc = re.escape(name)
        lit = ('"' + re.sub(r'(?<!\\)"', '\\"', val) + '"') if "'" in val else f"'{val}'"
        out = re.sub(rf"\$\{{?{esc}\}}?(?=\s*\+|\))", lit, out)
        out = re.sub(rf"(\+\s*)\$?{esc}\b", lambda m: m.group(1) + lit, out)
        out = re.sub(rf"\b{esc}(?=\s*\+\s*['\"$A-Za-z_])", lit, out)
    return out


def _hs_fold_simple_concat(text: str) -> str:
    if not isinstance(text, str) or ("+" not in text and "=" not in text):
        return text
    cur = _hs_resolve_literal_vars(text)
    for _ in range(8):
        def _repl(m: re.Match[str]) -> str:
            joined = m.group(2) + m.group(4)
            if m.group(1) == "'" and "'" not in joined:
                return f"'{joined}'"
            escaped = re.sub(r'(?<!\\)"', '\\"', joined)
            return f'"{escaped}"'
        nxt = _CONCAT_PAIR_RE.sub(_repl, cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def _hs_deobfuscate(text: str, shell: str = "bash") -> str:
    if not isinstance(text, str) or not text:
        return text
    out = text
    has_cmd = bool(re.search(r"\bcmd(?:\.exe)?(?:\s+/\S+)*\s+/[ck]\b", out, re.I))
    if "^" in out:
        res: list[str] = []
        quote = ""
        for i, c in enumerate(out):
            if quote == "'":
                if c == "'":
                    quote = ""
                res.append(c)
                continue
            if c == "'" and not quote:
                quote = "'"
                res.append(c)
                continue
            if c == '"':
                quote = "" if quote == '"' else '"'
                res.append(c)
                continue
            if c == "^" and (not quote or has_cmd) and (i == 0 or out[i - 1] != "\\") and i + 1 < len(out) and re.match(r"[A-Za-z0-9_.\-/\\:]", out[i + 1]):
                continue
            res.append(c)
        out = "".join(res)
    if "`" in out and (shell == "powershell" or re.search(r"\b(?:powershell|pwsh)(?:\.exe)?\b", out, re.I)):
        res = []
        quote = ""
        for i, c in enumerate(out):
            if quote == "'":
                if c == "'":
                    quote = ""
                res.append(c)
                continue
            if c == "'" and not quote:
                quote = "'"
                res.append(c)
                continue
            if c == '"':
                quote = "" if quote == '"' else '"'
                res.append(c)
                continue
            if c == "`" and i + 1 < len(out) and re.match(r"[A-Za-z0-9_.\-/\\:]", out[i + 1]):
                continue
            res.append(c)
        out = "".join(res)
    if shell != "powershell" and "\\" in out:
        res = []
        quote = ""
        tok_start = 0
        for i, c in enumerate(out):
            if quote == "'":
                if c == "'":
                    quote = ""
                res.append(c)
                continue
            if c == '"':
                quote = "" if quote == '"' else '"'
                res.append(c)
                continue
            if c == "'" and not quote:
                quote = "'"
                res.append(c)
                continue
            if not quote and c in " \t;&|()<>":
                tok_start = i + 1
            tok = re.split(r"[\s;&|()<>]", out[tok_start:], 1)[0]
            if not quote and c == "\\" and i + 1 < len(out) and re.match(r"[A-Za-z0-9_.\-/]", out[i + 1]) and not re.match(r"^[A-Za-z]:\\|^\\\\", tok):
                continue
            res.append(c)
        out = "".join(res)
    if '""' in out or "''" in out:
        res = []
        quote = ""
        i = 0
        while i < len(out):
            c = out[i]
            if not quote and c in ('"', "'") and i + 1 < len(out) and out[i + 1] == c:
                prev = out[i - 1] if i > 0 else ""
                nxt = out[i + 2] if i + 2 < len(out) else ""
                if prev != "=" and ((prev and re.match(r"[A-Za-z0-9_.\-/\\]", prev)) or (nxt and re.match(r"[A-Za-z0-9_.\-/\\]", nxt))):
                    i += 2
                    continue
            if quote:
                if shell == "powershell" and quote == "'" and c == "'" and i + 1 < len(out) and out[i + 1] == "'":
                    res.append("''")
                    i += 2
                    continue
                if c == quote:
                    quote = ""
                res.append(c)
                i += 1
                continue
            if c in ('"', "'"):
                quote = c
            res.append(c)
            i += 1
        out = "".join(res)
    return out


def _hs_decode_ps_encoded(text: str, depth: int = 0) -> list[str]:
    out: list[str] = []
    if not isinstance(text, str) or not text or depth > 2:
        return out
    norm = _hs_deobfuscate(text, "powershell")
    if not re.search(r"\b(?:powershell|pwsh)(?:\.exe)?\b", norm, re.I):
        return out
    for stmt in _split_shell_statements(norm):
        tokens = re.findall(r'"(?:\\.|[^"])*"|\'(?:[^\']*)\'|\S+', stmt)
        if not tokens:
            continue
        prog = re.sub(r"\.exe$", "", re.sub(r"^.*[\\/]", "", tokens[0].strip("\"'")), flags=re.I).lower()
        if prog not in ("powershell", "pwsh"):
            continue
        k = 1
        while k < len(tokens):
            tok = tokens[k].strip("\"'")
            if re.match(r"^-(?:f|fi|fil|file)$", tok, re.I):
                break
            if not _HS_ENCODED_CMD_FLAG_RE.match(tok):
                k += 1
                continue
            raw = (tokens[k + 1] if k + 1 < len(tokens) else "").strip().strip("\"'")
            if re.match(r"^[A-Za-z0-9+/]+={0,2}$", raw):
                try:
                    pad = raw + ("=" * ((4 - len(raw) % 4) % 4))
                    buf = base64.b64decode(pad)
                    if len(buf) >= 2 and len(buf) % 2 == 0:
                        dec = buf.decode("utf-16-le")
                        if dec.strip() and "\x00" not in dec and not re.search(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", dec):
                            out.append(dec)
                            if depth < 2:
                                out.extend(_hs_decode_ps_encoded(dec, depth + 1))
                except Exception:
                    pass
            k += 2
    return out


def _hs_extract_iex_bodies(text: str) -> list[str]:
    if not isinstance(text, str) or not re.search(r"\b(?:iex|Invoke-Expression)\b|(?:^|[;\n|&\"'])\s*[&.]\s*(?:\(|\$[A-Za-z_])", text, re.I):
        return []
    folded = _hs_fold_simple_concat(text)
    vars_map: dict[str, str] = {}
    for m in re.finditer(r"(?:^|[;\r\n\"'])\s*\$([A-Za-z_]\w*)\s*=\s*(['\"])([\s\S]*?)\2(?=\s*(?:[;\r\n]|$))", folded):
        vars_map[m.group(1).lower()] = m.group(3)
    bodies: list[str] = []
    for m in re.finditer(r"\b(?:iex|Invoke-Expression)\s+(?:\(\s*)?(['\"])([\s\S]*?)\1(?:\s*\))?", folded, re.I):
        if m.group(2).strip():
            bodies.append(m.group(2))
    for m in re.finditer(r"\b(?:iex|Invoke-Expression)\s+\$([A-Za-z_]\w*)\b", folded, re.I):
        v = vars_map.get(m.group(1).lower())
        if v:
            bodies.append(v)
    for m in re.finditer(r"(?:^|[;\r\n\"'])\s*\(?\s*(['\"])([\s\S]*?)\1\s*\)?\s*\|\s*(?:iex|Invoke-Expression)\b", folded, re.I):
        if m.group(2).strip():
            bodies.append(m.group(2))
    for m in re.finditer(r"(?:^|[;\r\n|&\"'])\s*[&.]\s*\(\s*(['\"])([^'\"\r\n]+)\1\s*\)([^\r\n;|&\"']*)", folded):
        s = f"{m.group(2)}{m.group(3) or ''}".strip()
        if s:
            bodies.append(s)
    for m in re.finditer(r"(?:^|[;\r\n|&\"'])\s*[&.]\s*\$([A-Za-z_]\w*)\b([^\r\n;|&\"']*)", folded):
        v = vars_map.get(m.group(1).lower())
        if v:
            bodies.append(f"{v}{m.group(2) or ''}".strip())
    return list(dict.fromkeys(bodies))


def _hs_extract_shell_command_bodies(text: str) -> list[str]:
    bodies: list[str] = []
    for m in re.finditer(r"\b(?:powershell|pwsh|bash|sh|zsh|cmd)(?:\.exe)?\b[^\r\n;|&]*(?:\s+(?:-(?:Command|c)|/[ck])\s+)(?:\"((?:\\.|[^\"])*)\"|'([^']*)')", str(text or ""), re.I):
        inner = (m.group(1) or m.group(2) or "").strip()
        if inner:
            bodies.append(inner)
    return bodies


def _expand_hardstop_variants(command: str) -> list[str]:
    raw = str(command or "")
    variants = [raw]
    d_bash = _hs_deobfuscate(raw, "bash")
    if d_bash not in variants:
        variants.append(d_bash)
    d_ps = _hs_deobfuscate(raw, "powershell")
    if d_ps not in variants:
        variants.append(d_ps)
    for inner in _hs_extract_shell_command_bodies(raw):
        if inner not in variants:
            variants.append(inner)
    for dec in [*_hs_decode_ps_encoded(raw), *_hs_decode_ps_encoded(d_ps)]:
        if dec and dec not in variants:
            variants.append(dec)
        for body in _hs_extract_iex_bodies(dec):
            if body not in variants:
                variants.append(body)
    for v in list(variants):
        for body in _hs_extract_iex_bodies(v):
            if body not in variants:
                variants.append(body)
    return variants


def _balanced_call_args(text: str, open_idx: int) -> str:
    depth = 0
    q = ""
    for i in range(open_idx, len(text)):
        c = text[i]
        if q:
            if c == q and (q == "'" or (i > 0 and text[i - 1] != "\\")):
                q = ""
            continue
        if c in ('"', "'"):
            q = c
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1 : i]
    return text[open_idx + 1 :]


def _inline_secret_env_leak(stmt: str) -> bool:
    if _PY_NODE_ENV_WHOLE_RE.search(stmt):
        return True
    aliases: set[str] = set()
    for m in re.finditer(r"\b(?:const|let|var)?\s*([A-Za-z_]\w*)\s*=\s*([^;\r\n]+)", stmt):
        lhs, rhs = m.group(1), m.group(2)
        for am in _PY_NODE_ENV_ACCESS_RE.finditer(rhs):
            k = am.group(1) or am.group(2) or am.group(3) or am.group(4)
            if _is_secret_var_name(k):
                aliases.add(lhs)
                break
    for cm in _OUTPUT_CALL_RE.finditer(stmt):
        args_text = _balanced_call_args(stmt, cm.end() - 1)
        for am in _PY_NODE_ENV_ACCESS_RE.finditer(args_text):
            k = am.group(1) or am.group(2) or am.group(3) or am.group(4)
            if _is_secret_var_name(k):
                return True
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", args_text):
                return True
    return False


def _stmt_has_secret_var_ref(stmt: str) -> bool:
    for m in _SECRET_VAR_TOKEN_RE.finditer(stmt):
        if _is_secret_var_name(m.group(1)):
            return True
    for m in _PS_ENV_ITEM_RE.finditer(stmt):
        if _is_secret_var_name(m.group(1)):
            return True
    for m in _DOTNET_ENV_GET_RE.finditer(stmt):
        if _is_secret_var_name(m.group(1)):
            return True
    return False


def _stmt_is_prose(stmt: str) -> bool:
    return bool(_NON_EXEC_PROSE_STMT_RE.match(stmt.strip())) and not _SUBSTITUTION_RE.search(stmt)


_PUSH_VALUE_OPTS = frozenset({"-o", "--push-option", "--repo", "--exec", "--receive-pack"})


def _stmt_is_git_push_dry_run(stmt: str) -> bool:
    # Only exempt the simple syntax this guard can prove non-mutating.
    return bool(re.fullmatch(r"[ \t]*git(?:\.exe)?[ \t]+push[ \t]+(?:--dry-run|-n)(?:[ \t]+[A-Za-z0-9_./:@+][A-Za-z0-9_./:@+=-]*)*[ \t]*", stmt, re.I))


def _blank_search_statement_pattern(cmd: str) -> str:
    stripped = re.sub(r"[ \t]+$", "", cmd)
    args: list[str] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    while pos < len(stripped):
        m = _SEARCH_WORD_RE.match(stripped, pos)
        if not m:
            return cmd
        args.append(m.group(1))
        spans.append(m.span(1))
        pos = m.end()
    if not args:
        return cmd

    def is_quoted(v: str) -> bool:
        return (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'"))

    def unquote(v: str) -> str:
        return v[1:-1] if is_quoted(v) else v

    tool = re.sub(r"\.exe$", "", args[0].lower())
    if tool == "sls":
        tool = "select-string"
    switches = _SEARCH_SWITCHES.get(tool)
    if switches is None:
        return cmd
    i = 1
    if tool == "git":
        while i + 1 < len(args) and args[i] == "-C":
            i += 2
        if i >= len(args) or args[i] != "grep":
            return cmd
        i += 1

    explicit: list[int] = []
    rg_or_grep = tool == "rg" or switches is _GREP_SWITCH_RE
    positional = -1
    options = True
    while i < len(args):
        arg = args[i]
        val = unquote(arg)
        is_opt = val.startswith("/" if tool == "findstr" else "-") and val != "-"
        if options and is_opt:
            if is_quoted(arg):
                return cmd
            if (rg_or_grep or tool == "git") and arg == "--":
                if tool == "git" and positional < 0 and not explicit:
                    return cmd
                options = False
                i += 1
                continue
            if positional >= 0:
                return cmd
            if switches.match(arg):
                i += 1
                continue
            pattern_opt = ((rg_or_grep or tool == "git") and arg == "-e") or (rg_or_grep and arg == "--regexp") or (tool == "select-string" and arg.lower() == "-pattern")
            path_opt = (tool == "rg" and arg in ("-g", "--glob")) or (tool == "select-string" and arg.lower() in ("-path", "-literalpath"))
            if not pattern_opt and not path_opt:
                return cmd
            i += 1
            if i >= len(args) or unquote(args[i]).startswith("-"):
                return cmd
            if pattern_opt:
                explicit.append(i)
        elif positional < 0:
            positional = i
        i += 1

    targets = [idx for idx in (explicit if explicit else [positional]) if 0 <= idx < len(args) and is_quoted(args[idx])]
    if not targets:
        return cmd
    parts: list[str] = []
    offset = 0
    for idx in targets:
        start, end = spans[idx]
        parts.append(cmd[offset:start + 1])
        offset = end - 1
    parts.append(cmd[offset:])
    return "".join(parts)


def _blank_search_pattern_text(cmd: str) -> str:
    if re.search(r"\$\(|`|[<>{}\x00-\x08\x0b-\x1f\u2018-\u201f\u2028\u2029]", cmd) or re.search(r"(?<!&)&(?!&)", cmd):
        return cmd
    without_win = _WIN_DRIVE_PATH_RE.sub("PATH", cmd)
    without_safe_single = re.sub(r"(?:^|(?<=[ \t=]))'[^\"'\n;&<>`]*'(?=[ \t]|$)", "STR", without_win)
    if _BLANK_SHELL_UNSAFE_RE.search(without_safe_single):
        return cmd
    unquoted = re.sub(r'(?:^|(?<=[ \t=]))(?:"[^"\'\n]*"|\'[^"\'\n]*\')(?=[ \t]|$)', "STR", cmd)
    if re.search(r'[#"\';\n]', unquoted):
        return cmd
    return "\n".join(_blank_search_statement_pattern(stmt) for stmt in _split_shell_statements(cmd))


def _split_shell_statements(command: str) -> list[str]:
    out: list[str] = []
    cur: list[str] = []
    q: str | None = None
    for i, ch in enumerate(command):
        if q:
            cur.append(ch)
            if ch == q and (q == "'" or (i > 0 and command[i - 1] != "\\")):
                q = None
            continue
        if ch in ('"', "'"):
            q = ch
            cur.append(ch)
            continue
        if ch in (";", "&", "|", "\n", "\r"):
            stmt = "".join(cur).strip()
            if stmt:
                out.append(stmt)
            cur = []
            continue
        cur.append(ch)
    stmt = "".join(cur).strip()
    if stmt:
        out.append(stmt)
    return out


def default_prod_key_file() -> pathlib.Path:
    env_path = os.environ.get("HERMES_PROD_KEY_FILE")
    if env_path:
        return pathlib.Path(env_path)
    base = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home() / "AppData" / "Local")
    return pathlib.Path(base) / "hermes" / "secrets" / "prod-approval.key"


def read_prod_key_file():
    try:
        return default_prod_key_file().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


_PROD_KEY_FILE_RE = re.compile(r"(?:prod|admin)-approval\.key\b", re.I)  # Josh, 12 Dec 2026: admin helper key too
# Josh, 12 Dec 2026 (#313 review): mirror of touchesSigningKey in hardstops.mjs. Any folder and case, split or joined
# names, wildcards that would pick the keys up, and the Hermes secrets folder itself.
_SIGNING_KEY_NAMES = ("prod-approval.key", "admin-approval.key")
# Josh, 14 Dec 2026 (#313 post-merge review): also reversed text and path-join pieces ('hermes', 'secrets'); see the
# comment on SIGNING_KEY_NAMES in hardstops.mjs.
_SIGNING_KEY_NORM_RE = re.compile(r"(?:prod|admin)-approval\b|approval\.key\b|hermes(?:/+|['\"]\s*[,/+]\s*['\"])+secrets\b")
_KEY_TOKEN_SPLIT_RE = re.compile(r"[\s'\"=,;|&()<>{}]+")


def _normalize_key_text(text: str) -> tuple[str, str, str, str]:
    slashed = re.sub(r"[`^]", "", re.sub(r"\\+", "/", str(text).lower()))
    joined = re.sub(r"['\"]\s*[+,&.]?\s*['\"]", "", slashed)
    return slashed, joined, slashed[::-1], joined[::-1]  # as written, with quoted pieces joined, and both reversed


def _wildcard_name_regex(glob: str):
    parts = []
    i = 0
    while i < len(glob):
        ch = glob[i]
        if ch == "*":
            parts.append(".*")
        elif ch == "?":
            parts.append(".")
        elif ch == "[":
            end = glob.find("]", i + 1)
            if end > i + 1:
                body = glob[i + 1:end]
                body = ("^" + body[1:]) if body.startswith("!") else body
                parts.append("[" + re.sub(r"([\\\]])", r"\\\1", body) + "]")
                i = end
            else:
                parts.append("\\[")
        else:
            parts.append(re.escape(ch))
        i += 1
    try:
        return re.compile("^" + "".join(parts) + "$")
    except re.error:
        return None


def _wildcard_reaches_signing_key(norm: str) -> bool:
    for token in _KEY_TOKEN_SPLIT_RE.split(norm):
        name = token[token.rfind("/") + 1:]
        if not re.search(r"[*?\[]", name) or len(name) > 200:
            continue
        if len(re.findall(r"[a-z0-9._-]", name)) < 3:  # a bare * or *.* is everyday use
            continue
        rx = _wildcard_name_regex(name)
        if rx and any(rx.match(n) for n in _SIGNING_KEY_NAMES):
            return True
    return False


def touches_signing_key(text) -> bool:
    raw = str(text or "")
    if _PROD_KEY_FILE_RE.search(raw):
        return True
    return any(_SIGNING_KEY_NORM_RE.search(norm) or (i < 2 and _wildcard_reaches_signing_key(norm))
               for i, norm in enumerate(_normalize_key_text(raw)))


_SCRATCH_MD_WRITE_TOOL_RE = re.compile(r"^(?:write_file|edit_file|replace_file_content|multi_replace_file_content|write_to_file)$", re.I)
_SCRATCH_MD_PATH_RE = re.compile(r"^[a-z]:/users/[^/]+/\.gemini/antigravity/brain/[0-9a-f-]{8,}/scratch/.+\.md$", re.I)


def _is_scratch_markdown_doc_write(command, request) -> bool:
    if command and str(command).strip():
        return False
    if not isinstance(request, dict):
        return False
    tool_name = str(request.get("toolName") or request.get("tool_name") or request.get("tool") or "").strip()
    if not _SCRATCH_MD_WRITE_TOOL_RE.match(tool_name):
        return False
    inp = request.get("toolInput") if request.get("toolInput") is not None else (request.get("tool_input") if request.get("tool_input") is not None else request.get("args"))
    raw_candidates = [
        request.get("targetPath"), request.get("target_path"), request.get("path"), request.get("filePath"),
        inp.get("Path") if isinstance(inp, dict) else None,
        inp.get("TargetFile") if isinstance(inp, dict) else None,
        inp.get("file_path") if isinstance(inp, dict) else None,
        inp.get("path") if isinstance(inp, dict) else None,
    ]
    candidates = [v for v in raw_candidates if isinstance(v, str) and v.strip()]
    if not candidates:
        return False
    for raw in candidates:
        norm = re.sub(r"\\+", "/", raw.strip())
        if re.search(r"(?:^|/)\.\.(?:/|$)", norm):
            return False
        if touches_signing_key(norm):
            return False
        if not _SCRATCH_MD_PATH_RE.match(norm):
            return False
    return True


def _touches_prod_key_file(command, request) -> bool:
    # Josh, 12 Dec 2026 (review): also the configured file's own name and normalized path fields.
    inp = request.get("toolInput") if request.get("toolInput") is not None else (request.get("tool_input") if request.get("tool_input") is not None else request.get("args", ""))
    path_fields = [
        request.get("targetPath", ""), request.get("target_path", ""), request.get("path", ""), request.get("filePath", ""),
        inp.get("Path", "") if isinstance(inp, dict) else "",
        inp.get("TargetFile", "") if isinstance(inp, dict) else "",
        inp.get("file_path", "") if isinstance(inp, dict) else "",
        inp.get("path", "") if isinstance(inp, dict) else "",
    ]
    own = default_prod_key_file().name.lower()
    check_own = lambda s: bool(own) and own in str(s).lower().replace("\\", "/")
    if _is_scratch_markdown_doc_write(command, request):
        return any(touches_signing_key(str(p)) or check_own(p) for p in path_fields)
    try:
        extra = json.dumps([inp,
                            request.get("targetPath", ""), request.get("target_path", ""), request.get("path", ""), request.get("filePath", "")], default=str)
    except Exception:
        extra = ""
    text = f"{command or ''}\n{extra}"
    if touches_signing_key(text):
        return True
    return check_own(text)


def is_secret_print_command(command: str | None) -> bool:
    cmd = str(command or "")
    if not cmd.strip():
        return False
    for variant in _expand_hardstop_variants(cmd):
        blanked = _blank_search_pattern_text(variant)
        if _SECRET_PRINT_CMD_RE.search(blanked):
            for stmt in _split_shell_statements(blanked):
                if _stmt_is_prose(stmt):
                    continue
                if _ENV_PRINT_NON_ITEM_RE.search(stmt) or _stmt_has_secret_var_ref(stmt):
                    return True
        for stmt in _split_shell_statements(blanked):
            if _BARE_ENV_DUMP_RE.match(stmt) or _inline_secret_env_leak(stmt):
                return True
            ps_bare = _PS_BARE_SECRET_EXPR_RE.match(stmt)
            if ps_bare:
                key = ps_bare.group(1) or ps_bare.group(2) or ps_bare.group(4) or ""
                if _is_secret_var_name(key) if key else _stmt_has_secret_var_ref(ps_bare.group(3) or ""):
                    return True
            if not _stmt_has_secret_var_ref(stmt):
                continue
            if _SECRET_OUTPUT_VERB_RE.search(stmt) or _HTTP_VERBOSE_SECRET_RE.search(stmt):
                return True
    return False
_RAW_SECRET_RE = re.compile(
    r"(?:-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"
    r"|\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|ops_[A-Za-z0-9_+/=-]{40,}|sm_[A-Za-z0-9_-]{20,})\b)"
)
_WA_HEALTH_SEND_RE = re.compile(
    r"(?:^|\b|_)(?:send_mail|send_email|reply_mail|forward_mail|mail_outlook_send|outlook_(?:send[a-z0-9_]*|reply|forward))\b",
    re.I,
)
_WA_HEALTH_DOMAIN_RE = re.compile(r"@(?:[\w-]+\.)*health\.wa\.gov\.au\b|/o=HealthWA\b|\bwa[-_ ]?health\b", re.I)
_OUTLOOK_LOCAL_TOOL_RE = re.compile(r"^mcp__outlook[-_]local__", re.I)
_OUTLOOK_LOCAL_SEND_RE = re.compile(r"^(?:mcp__outlook[-_]local__)?outlook_send$", re.I)
_OUTLOOK_OPAQUE_SEND_RE = re.compile(r"^(?:mcp__outlook[-_]local__)?outlook_(?:send_draft|reply|forward)$", re.I)
_OUTLOOK_HASH_ENFORCING_DRAFT_SEND_RE = re.compile(r"^(?:mcp__outlook[-_]local__)?outlook_send_draft$", re.I)
_EXCHANGE_DN_RE = re.compile(r"/o=", re.I)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$", re.I)


def detect_agent_caller(env: dict[str, str] | None = None) -> str | None:
    src = os.environ if env is None else env
    for key in AGENT_ENV_MARKERS:
        val = str(src.get(key, "") or "").strip()
        if val and not re.match(r"^(?:0|false|no|off)$", val, re.I):
            return key
    return None


def default_hermes_dir(env: dict[str, str] | None = None) -> pathlib.Path:
    src = os.environ if env is None else env
    local_app = src.get("LOCALAPPDATA") or str(pathlib.Path.home() / "AppData" / "Local")
    return pathlib.Path(local_app) / "hermes"


def default_estop_path(env: dict[str, str] | None = None) -> pathlib.Path:
    src = os.environ if env is None else env
    return pathlib.Path(src["HERMES_ESTOP_PATH"]) if src.get("HERMES_ESTOP_PATH") else default_hermes_dir(src) / "ESTOP"


# Josh, 19 Dec 2026 (JOSA-979): per-agent pause. Mirror of checkAgentPause in hardstops.mjs. Fails closed for the one agent whose file is
# unreadable or corrupt; a missing file, or an agent with no identity, is "not paused" (the global ESTOP still covers everyone).
def default_agent_pause_dir(env: dict[str, str] | None = None) -> pathlib.Path:
    src = os.environ if env is None else env
    return pathlib.Path(src["HERMES_AGENT_PAUSE_DIR"]) if src.get("HERMES_AGENT_PAUSE_DIR") else default_hermes_dir(src) / "agent-pauses"


def normalize_agent_id(raw) -> str:
    s = re.sub(r"[^a-z0-9.]+", "-", str(raw if raw is not None else "").strip().lower())
    return re.sub(r"^[.-]+|[.-]+$", "", s)[:64]


_AGENT_MARKER_NAMES = (
    ("CLAUDECODE", "claude-code"), ("CODEX_CI", "codex"), ("CODEX_SANDBOX", "codex"), ("ANTIGRAVITY_AGENT", "antigravity"),
    ("HERMES_AGENT", "hermes"), ("OPENCLAW_AGENT", "openclaw"),
)


def resolve_agent_ids(env: dict[str, str] | None = None, request: dict | None = None) -> list[str]:
    """Every identity this call may be filed under; a pause on ANY of them stops the call (mirror of resolveAgentIds)."""
    src = os.environ if env is None else env
    req = request if isinstance(request, dict) else {}
    ids = [normalize_agent_id(v) for v in (req.get("agentId"), req.get("agent_id"), src.get("HERMES_AGENT_ID"), src.get("PAPERCLIP_AGENT_ID"), src.get("AGENT_ID"))]
    for key, name in _AGENT_MARKER_NAMES:
        val = str(src.get(key) or "").strip()
        if val and not re.fullmatch(r"(?:0|false|no|off)", val, re.I):
            ids.append(name)
    return list(dict.fromkeys(i for i in ids if i))


def resolve_agent_id(env: dict[str, str] | None = None, request: dict | None = None) -> str:
    ids = resolve_agent_ids(env, request)
    return ids[0] if ids else ""


def check_agent_pause(agent_id=None, pause_dir=None, now_ms: int | None = None) -> dict:
    now = _now_ms() if now_ms is None else now_ms
    agent = normalize_agent_id(agent_id)
    if not agent:
        return {"blocked": False, "reason": "agent_pause_no_identity"}
    base = pathlib.Path(pause_dir) if pause_dir is not None else default_agent_pause_dir()
    f = base / f"{agent}.json"
    try:
        os.lstat(f)
    except (FileNotFoundError, NotADirectoryError):
        return {"blocked": False, "reason": "agent_pause_clear"}
    except OSError:
        return {"blocked": True, "reason": f"BLOCKED: agent {agent} pause state unreadable (fail-closed for this agent)."}
    try:
        data = json.loads(f.read_text(encoding="utf-8-sig").strip())
        if not isinstance(data, dict) or not isinstance(data.get("active"), bool):
            return {"blocked": True, "reason": f"BLOCKED: agent {agent} pause file malformed (fail-closed for this agent)."}
        if data["active"] is False:
            return {"blocked": False, "reason": "agent_pause_inactive"}
        if data.get("expires_at") is not None:
            raw_exp = data.get("expires_at")
            exp = _parse_estop_timestamp_ms(raw_exp) if isinstance(raw_exp, str) and re.match(r"\d{4}-\d{2}-\d{2}", raw_exp) else None
            if exp is None:
                return {"blocked": True, "reason": f"BLOCKED: agent {agent} pause expiry unreadable (fail-closed for this agent)."}
            if now >= exp:
                return {"blocked": False, "reason": "agent_pause_expired"}
        why = str(data.get("reason") or "paused")[:120]
        return {"blocked": True, "reason": f"BLOCKED: agent {agent} is paused ({why}). Other agents are unaffected; Josh resumes it with: node scripts/agent-pause.mjs resume {agent}"}
    except Exception:
        return {"blocked": True, "reason": f"BLOCKED: agent {agent} pause file corrupt or unreadable (fail-closed for this agent)."}


def default_prod_write_log_path(env: dict[str, str] | None = None) -> pathlib.Path:
    src = os.environ if env is None else env
    return pathlib.Path(src["HERMES_PROD_LOG_PATH"]) if src.get("HERMES_PROD_LOG_PATH") else default_hermes_dir(src) / "prod-writes.jsonl"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _parse_iso_ms(text: str | None) -> int | None:
    if not text or not isinstance(text, str):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:
        return None


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _hmac_hex(secret_key: str, payload: str) -> str:
    return hmac.new(str(secret_key).encode("utf-8"), str(payload).encode("utf-8"), hashlib.sha256).hexdigest()


def _split_scope_list(value) -> list[str]:
    raw = value if isinstance(value, (list, tuple)) else re.split(r"[,\s]+", str(value if value is not None else ""))
    return sorted({str(s).strip() for s in raw if str(s).strip()})


def _normalized_bound_scopes(value) -> list[str]:
    return sorted({s.lower() for s in _split_scope_list(value)})


def _bound_duration_ms(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "invalid"
    try:
        n = float(value)
    except (TypeError, ValueError):
        return "invalid"
    if n != n or n in (float("inf"), float("-inf")):
        return "invalid"
    return str(int(n))


def _str_field(value) -> str:
    return "" if value is None else str(value)


def _resolve_consistent_field(values, *, lower: bool = False) -> tuple[bool, str]:
    unique: set[str] = set()
    for val in values:
        if val is None:
            continue
        s = str(val).strip()
        if not s:
            continue
        if lower:
            s = s.lower()
        unique.add(s)
    if len(unique) > 1:
        return True, ""
    return False, (next(iter(unique)) if unique else "")


def canonical_approval_payload(record: dict) -> str:
    """Canonical signed payload (v3).

    Authenticates every field the verifier later trusts: expiry, the approved R52
    draft ID and content hash, the approved prod-open targets and maximum
    duration, and per-migration binding fields (migration_id, sql_sha256,
    db_target) (Codex P1, PR #226). Mirrors hardstops.mjs byte for byte.
    """
    relayed = bool(record.get("relayed"))
    return "|".join([
        "v3",
        _str_field(record.get("channel")),
        _str_field(record.get("sender_id")),
        ",".join(_split_scope_list(record.get("scope"))),
        _str_field(record.get("timestamp")),
        _str_field(record.get("nonce")),
        _str_field(record.get("expires_at")),
        "relayed" if relayed else "direct",
        _sha256_hex(_str_field(record.get("verbatim_quote"))) if relayed else "",
        _str_field(record.get("source")) if relayed else "",
        _str_field(record.get("draft_id")),
        _str_field(record.get("content_sha256")).lower(),
        ",".join(_normalized_bound_scopes(record.get("prod_scopes"))),
        _bound_duration_ms(record.get("max_duration_ms")),
        _str_field(record.get("migration_id")).strip(),
        _str_field(record.get("sql_sha256")).strip().lower(),
        _str_field(record.get("db_target")).strip().lower(),
    ])


def sign_approval(record: dict, secret_key: str) -> dict:
    if not secret_key:
        raise ValueError("secret_key is required")
    out = dict(record)
    out["signature"] = _hmac_hex(secret_key, canonical_approval_payload(out))
    return out


def verify_approval(
    record: dict | None,
    *,
    secret_key: str | None,
    josh_approver_id: str | int | None,
    required_scope: str | None = None,
    required_draft_id: str | None = None,
    required_content_sha256: str | None = None,
    requested_prod_scopes: list[str] | tuple[str, ...] | None = None,
    requested_duration_ms: int | float | None = None,
    required_migration_id: str | None = None,
    required_sql_sha256: str | None = None,
    required_db_target: str | None = None,
    now_ms: int | None = None,
) -> dict:
    now = _now_ms() if now_ms is None else now_ms
    if not isinstance(record, dict):
        return {"ok": False, "reason": "approval_missing_or_malformed"}
    if not secret_key or not josh_approver_id:
        return {"ok": False, "reason": "verifier_config_missing"}
    if record.get("untrusted") is True or str(record.get("provenance_source") or "").lower() in UNTRUSTED_SOURCES:
        return {"ok": False, "reason": "approval_from_untrusted_source"}
    if record.get("channel") != "josh_chat":
        return {"ok": False, "reason": "approval_wrong_channel"}
    if str(record.get("sender_id") or "") != str(josh_approver_id):
        return {"ok": False, "reason": "approval_wrong_sender"}
    if not (_str_field(record.get("timestamp")).strip() and _str_field(record.get("nonce")).strip() and record.get("scope")):
        return {"ok": False, "reason": "approval_incomplete_fields"}
    if record.get("expires_at"):
        exp_ms = _parse_iso_ms(record.get("expires_at"))
        if exp_ms is None or exp_ms <= now:
            return {"ok": False, "reason": "approval_expired"}
    if record.get("relayed") and not (record.get("verbatim_quote") and record.get("source")):
        return {"ok": False, "reason": "relayed_approval_missing_quote_or_source"}
    if required_scope:
        raw_scope = record.get("scope")
        allowed_scopes = raw_scope if isinstance(raw_scope, list) else [s for s in re.split(r"[,\s]+", str(raw_scope)) if s]
        if required_scope not in allowed_scopes and "*" not in allowed_scopes:
            return {"ok": False, "reason": "approval_scope_mismatch"}
    expected = _hmac_hex(secret_key, canonical_approval_payload(record))
    if not hmac.compare_digest(str(record.get("signature") or ""), expected):
        return {"ok": False, "reason": "approval_signature_invalid"}
    # Bindings: only compared after the signature proves these fields are what Josh approved.
    if required_draft_id is not None:
        rec_draft = record.get("draft_id")
        if not isinstance(rec_draft, str) or not rec_draft.strip() or str(required_draft_id).strip() != rec_draft:
            return {"ok": False, "reason": "approval_draft_mismatch"}
    if required_content_sha256 is not None:
        rec_sha = str(record.get("content_sha256") or "")
        if not _SHA256_HEX_RE.match(rec_sha) or str(required_content_sha256).strip().lower() != rec_sha.lower():
            return {"ok": False, "reason": "approval_content_hash_mismatch"}
    if requested_prod_scopes is not None:
        approved = set(_normalized_bound_scopes(record.get("prod_scopes")))
        wanted = _normalized_bound_scopes(requested_prod_scopes)
        # An approval that itself names `all` covers any narrower request; a narrower approval never covers `all`.
        if not approved or not wanted or not ("all" in approved or all(sc in approved for sc in wanted)):
            return {"ok": False, "reason": "approval_prod_scope_mismatch"}
    if requested_duration_ms is not None:
        raw_max = record.get("max_duration_ms")
        approved_max = raw_max if isinstance(raw_max, (int, float)) and not isinstance(raw_max, bool) else None
        wanted_ms = requested_duration_ms if isinstance(requested_duration_ms, (int, float)) and not isinstance(requested_duration_ms, bool) else None
        if approved_max is None or approved_max != int(approved_max) or approved_max <= 0 or wanted_ms is None or wanted_ms > approved_max:
            return {"ok": False, "reason": "approval_duration_exceeds_approved"}
    if required_migration_id is not None:
        rec_mig = record.get("migration_id")
        if (
            not isinstance(rec_mig, str)
            or not rec_mig.strip()
            or not isinstance(required_migration_id, str)
            or not required_migration_id.strip()
            or required_migration_id.strip() != rec_mig.strip()
        ):
            return {"ok": False, "reason": "approval_migration_id_mismatch"}
    if required_sql_sha256 is not None:
        rec_sql_sha = _str_field(record.get("sql_sha256")).strip()
        req_sql_sha = _str_field(required_sql_sha256).strip()
        if not _SHA256_HEX_RE.match(rec_sql_sha) or not _SHA256_HEX_RE.match(req_sql_sha) or req_sql_sha.lower() != rec_sql_sha.lower():
            return {"ok": False, "reason": "approval_sql_hash_mismatch"}
    if required_db_target is not None:
        rec_target = record.get("db_target")
        if (
            not isinstance(rec_target, str)
            or not rec_target.strip()
            or not isinstance(required_db_target, str)
            or not required_db_target.strip()
            or required_db_target.strip().lower() != rec_target.strip().lower()
        ):
            return {"ok": False, "reason": "approval_db_target_mismatch"}
    return {"ok": True, "reason": "approval_verified"}


_ESTOP_TZ_OFFSET_MIN = {
    "Z": 0, "UTC": 0, "GMT": 0,
    "AWST": 480, "WST": 480,
    "ACST": 570, "ACDT": 630,
    "AEST": 600, "AEDT": 660,
}
_ESTOP_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?)?(Z|[+-]\d{2}:?\d{2})?$",
    re.I,
)
_ESTOP_DIGEST_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _parse_estop_timestamp_ms(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value <= 0:
            return None
        if value > 1e11:
            return round(value)
        if value > 1e9:
            return round(value * 1000)
        return None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or len(s) > 80:
        return None
    tz_named = re.search(r"\s*(Z|UTC|GMT|AWST|WST|ACST|ACDT|AEST|AEDT)$", s, re.I)
    if tz_named:
        mins = _ESTOP_TZ_OFFSET_MIN[tz_named.group(1).upper()]
        sign = "-" if mins < 0 else "+"
        abs_m = abs(mins)
        hh_s = f"{abs_m // 60:02d}"
        mm_s = f"{abs_m % 60:02d}"
        s = s[:tz_named.start()].strip() + ("Z" if mins == 0 else f"{sign}{hh_s}:{mm_s}")
    m = _ESTOP_TS_RE.match(s)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hh = int(m.group(4)) if m.group(4) else 0
    mi = int(m.group(5)) if m.group(5) else 0
    ss = int(m.group(6)) if m.group(6) else 0
    frac = m.group(7) or ""
    ms = int(frac.ljust(3, "0")[:3]) + (1 if len(frac) > 3 and int(frac[3]) >= 5 else 0)
    offset_min = 480  # zone-less timestamps default to AWST (+08:00), matching protect-ward-flow.mjs
    if m.group(8):
        tz_str = m.group(8)
        if tz_str.upper() == "Z":
            offset_min = 0
        else:
            sign = -1 if tz_str[0] == "-" else 1
            digits = tz_str[1:].replace(":", "")
            oh, om = int(digits[:2]), int(digits[2:] or "0")
            if oh > 14 or om > 59:
                return None
            offset_min = sign * (oh * 60 + om)
    try:
        dt = datetime(y, mo, d, hh, mi, ss, tzinfo=timezone(timedelta(minutes=offset_min)))
    except ValueError:
        return None
    return int(dt.timestamp() * 1000) + ms


def compute_estop_digest(obj: dict) -> str:
    """Deterministic SHA-256 digest over the canonical estop.v2 tuple (matches protect-ward-flow.mjs)."""
    tuple_payload = [
        obj.get("schema_version"),
        obj.get("active"),
        obj.get("mode"),
        obj.get("stop_id"),
        obj.get("reason"),
        obj.get("source"),
        obj.get("set_by"),
        obj.get("created_at"),
        obj.get("expires_at"),
        obj.get("hard_max_at"),
        obj.get("reminder_interval_hours"),
    ]
    encoded = json.dumps(tuple_payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


_ESTOP_FRESHNESS_MS = 5 * 60_000
_ESTOP_FRESHNESS_HOLD = {
    "blocked": True,
    "reason": "BLOCKED: Edge Hub ESTOP freshness unverified (new effects held)",
    "freshness_hold": True,
}


def _strict_clear_cache_text(text: str) -> bool:
    """Opt-in clear receipts accept only the exact flat writer schema, no duplicate keys."""
    try:
        if "\\" in text:  # the writer's clear primitives never contain escapes
            return False
        def unique(pairs):
            if len({k for k, _ in pairs}) != len(pairs):
                raise ValueError("duplicate cache key")
            return dict(pairs)
        clear = json.loads(text, object_pairs_hook=unique, parse_constant=_reject_constant)
        if not isinstance(clear, dict) or set(clear) not in (
            {"last_success_at", "estop"}, {"last_success_at", "estop", "hub_time"}
        ) or clear["estop"] is not None:
            return False
        last = clear["last_success_at"]
        if not isinstance(last, str) or not _HUB_COPY_TIME_RE.fullmatch(last) or _parse_estop_timestamp_ms(last) is None:
            return False
        if "hub_time" in clear:
            hub = clear["hub_time"]
            if not isinstance(hub, str) or not hub.endswith("Z") or not _HUB_COPY_TIME_RE.fullmatch(hub) or _parse_estop_timestamp_ms(hub) is None:
                return False
        return True
    except Exception:
        return False


def _fresh_mirror_clear(mirror: pathlib.Path, cache: dict, cache_sha: str | None, now: int) -> bool:
    """Opt-in uses a writer-bound receipt; existing #900 draft does not emit it yet."""
    try:
        last = _parse_estop_timestamp_ms(cache.get("last_success_at"))
        if last is None or now - last < 0 or now - last > _ESTOP_FRESHNESS_MS:
            return False
        # Bounded, private sidecar; never return raw data. Duplicate keys rejected.
        receipt_path = mirror.with_name(mirror.name + ".attempt.json")
        st = os.lstat(receipt_path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 2048:
            return False
        with receipt_path.open("rb") as fd:
            raw = fd.read(2049)
        if len(raw) > 2048 or b"\\" in raw:
            return False
        text = raw.decode("utf-8")
        if not re.search(r'"duration_ms"\s*:\s*(?:0|[1-9][0-9]*)\s*[,}]', text):
            return False
        def unique(pairs):
            if len({k for k, _ in pairs}) != len(pairs):
                raise ValueError("duplicate receipt key")
            return dict(pairs)
        receipt = json.loads(text, object_pairs_hook=unique, parse_constant=_reject_constant)
        if not isinstance(receipt, dict) or set(receipt) != {
            "started_at", "completed_at", "duration_ms", "outcome", "stage", "error_kind", "cache_sha256"
        }:
            return False
        if receipt.get("outcome") != "success" or receipt.get("stage") != "committed" or receipt.get("error_kind") is not None:
            return False
        digest = receipt.get("cache_sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or not cache_sha or not hmac.compare_digest(digest, cache_sha):
            return False
        ts = [receipt.get("started_at"), receipt.get("completed_at")]
        if not all(isinstance(v, str) and _HUB_COPY_TIME_RE.fullmatch(v) for v in ts):
            return False
        begin, completed = map(_parse_estop_timestamp_ms, ts)
        duration = receipt.get("duration_ms")
        return (type(duration) is int and 0 <= duration <= 45_000 and begin is not None and completed is not None
                and begin <= last <= completed <= now and 0 <= completed - begin <= 45_000)
    except Exception:
        return False


def check_estop(estop_path: pathlib.Path | str | None = None, now_ms: int | None = None, *, require_fresh_mirrored_estop: bool = False) -> dict:
    now = _now_ms() if now_ms is None else now_ms
    p = pathlib.Path(estop_path) if estop_path is not None else default_estop_path()
    if require_fresh_mirrored_estop is True and estop_path is not None and not str(estop_path).strip():
        return dict(_ESTOP_FRESHNESS_HOLD)
    local = _check_estop_file(p, now)
    if local["blocked"]:
        return local
    mirrored = _check_estop_mirror(p.parent / "scripts" / "state" / "estop-edge-cache.json", now, require_fresh_mirrored_estop=require_fresh_mirrored_estop)
    return mirrored if mirrored["blocked"] else local


def _check_estop_mirror(mirror: pathlib.Path, now: int, *, require_fresh_mirrored_estop: bool = False) -> dict:
    """The PC's copy of the hub stop, written by scripts/estop_hub_mirror.py. Mirror of checkEstopMirror in hardstops.mjs.

    Missing file, or a complete copy without a stop: no effect here (the local ESTOP still applies). Unreadable or incomplete
    copy: blocked. An active copy never expires here, whatever its times say: only a newer answer from the hub replaces it.
    """
    corrupt = {"blocked": True, "reason": "BLOCKED: ESTOP hub copy unreadable or corrupt (fail-closed)"}
    try:
        evidence = {}
        required = require_fresh_mirrored_estop is True
        cache = _read_hub_copy(mirror, evidence=evidence if required else None)
        if cache is None:
            return dict(_ESTOP_FRESHNESS_HOLD) if required else {"blocked": False, "reason": "estop_clear"}
        if _parse_estop_timestamp_ms(cache["last_success_at"]) is None:
            return corrupt
        record = cache["estop"]
        if record is None:
            if required and (evidence.get("strict_clear_valid") is not True or not _fresh_mirror_clear(mirror, cache, evidence.get("cache_sha256"), now)):
                return dict(_ESTOP_FRESHNESS_HOLD)
            return {"blocked": False, "reason": "estop_clear"}
        version = record.get("schema_version") if isinstance(record, dict) else None
        if isinstance(version, bool) or version != 2:
            return corrupt
        verdict = _evaluate_estop_text(json.dumps(record), now, expires=False)
        if required and not verdict["blocked"]:
            return dict(_ESTOP_FRESHNESS_HOLD)
        return verdict
    except Exception:
        return corrupt


_HUB_COPY_TIME_RE = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})")


def _reject_constant(name: str):
    raise ValueError(f"{name} is not JSON")


def _read_hub_copy(file: pathlib.Path, *, evidence: dict | None = None) -> dict | None:
    """Same rules as readHubCopy in hardstops.mjs and protect-ward-flow.mjs: change all three together.

    Returns the parsed copy, or None when there is no file. Raises on anything the writer would not produce.
    """
    try:
        st = os.lstat(file)  # a dangling link counts as present, and so as unreadable
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > 8192:
        raise ValueError("hub copy must be a bounded regular file")
    with file.open("rb") as fd:
        data = fd.read(8193)
    if evidence is not None:
        evidence["cache_sha256"] = hashlib.sha256(data).hexdigest()
    if len(data) > 8192:
        raise ValueError("hub copy too large")
    text = data.decode("utf-8-sig")
    if evidence is not None:
        evidence["strict_clear_valid"] = _strict_clear_cache_text(text)
    if "[" in text or text.count("{") > 3 or re.search(r'[0-9]{20}|"\s*:\s*-?[0-9]+[.eE]', text):
        raise ValueError("hub copy has an unexpected shape")
    copy = json.loads(text, parse_constant=_reject_constant)
    if not isinstance(copy, dict) or "estop" not in copy:
        raise ValueError("hub copy is incomplete")
    if not isinstance(copy.get("last_success_at"), str) or not _HUB_COPY_TIME_RE.fullmatch(copy["last_success_at"]):
        raise ValueError("hub copy has no valid time")
    record = copy["estop"] if isinstance(copy["estop"], dict) else {}
    for key in ("created_at", "expires_at", "hard_max_at"):
        value = record.get(key)
        if value is not None and not (isinstance(value, str) and _HUB_COPY_TIME_RE.fullmatch(value)):
            raise ValueError("hub copy has no valid time")
    return copy


def _check_estop_file(p: pathlib.Path, now: int) -> dict:
    if not p.exists():
        return {"blocked": False, "reason": "estop_clear"}
    try:
        text = p.read_text(encoding="utf-8-sig")
    except Exception:
        return {"blocked": True, "reason": "BLOCKED: ESTOP unreadable or corrupt (fail-closed)"}
    return _evaluate_estop_text(text, now)


def _evaluate_estop_text(text: str, now: int, expires: bool = True) -> dict:
    try:
        raw = text.strip()
        if not raw:
            return {"blocked": True, "reason": "BLOCKED: ESTOP file present (empty/active)"}
        data = json.loads(raw)
        if not isinstance(data, dict):
            return {"blocked": True, "reason": "BLOCKED: ESTOP file malformed (fail-closed)"}
        has_v2_field = any(
            k in data for k in ("schema_version", "integrity", "hard_max_at", "stop_id", "reminder_interval_hours", "mode")
        )
        sv = data.get("schema_version")
        sv_is_2 = isinstance(sv, int) and not isinstance(sv, bool) and sv == 2
        if has_v2_field and not sv_is_2:
            return {"blocked": True, "reason": "BLOCKED: ESTOP v2 invalid_schema (fail-closed)"}
        if sv_is_2:
            created_ms = _parse_estop_timestamp_ms(data.get("created_at"))
            hard_max_ms = _parse_estop_timestamp_ms(data.get("hard_max_at"))
            exp_raw = data.get("expires_at")
            expiry_ms = None if exp_raw is None else _parse_estop_timestamp_ms(exp_raw)
            has_valid_types = (
                isinstance(data.get("active"), bool)
                and created_ms is not None
                and hard_max_ms is not None
                and (exp_raw is None or expiry_ms is not None)
            )
            if not has_valid_types:
                return {"blocked": True, "reason": "BLOCKED: ESTOP v2 invalid_schema (fail-closed)"}
            ig = data.get("integrity")
            if (
                not isinstance(ig, dict)
                or ig.get("alg") != "sha256"
                or not isinstance(ig.get("value"), str)
                or not _ESTOP_DIGEST_HEX_RE.match(ig["value"])
            ):
                return {"blocked": True, "reason": "BLOCKED: ESTOP v2 invalid_schema (integrity missing/invalid, fail-closed)"}
            if not hmac.compare_digest(ig["value"], compute_estop_digest(data)):
                return {"blocked": True, "reason": "BLOCKED: ESTOP v2 integrity_mismatch (corrupt or tampered, fail-closed)"}
            if data.get("active") is False:
                return {"blocked": False, "reason": "estop_inactive"}
            # No end of its own: holds until Josh lifts it. hard_max_at never ends a stop.
            if expires and expiry_ms is not None and expiry_ms <= now:
                return {"blocked": False, "reason": "estop_expired"}
            return {"blocked": True, "reason": f"BLOCKED: ESTOP active ({data.get('reason') or 'emergency stop'})"}
        if data.get("active") is False:
            return {"blocked": False, "reason": "estop_inactive"}
        exp_ms = _parse_estop_timestamp_ms(data.get("expires_at"))
        if exp_ms is None and isinstance(data.get("expires_at"), str):
            exp_ms = _parse_iso_ms(data.get("expires_at"))
        if exp_ms is not None and exp_ms <= now:
            return {"blocked": False, "reason": "estop_expired"}
        return {"blocked": True, "reason": f"BLOCKED: ESTOP active ({data.get('reason') or 'emergency stop'})"}
    except Exception:
        return {"blocked": True, "reason": "BLOCKED: ESTOP unreadable or corrupt (fail-closed)"}


# Josh, 10 Dec 2026: while ESTOP is active, clearly read-only checks (status, list, read file, git status/log/diff and the like) are
# allowed. Anything that writes, deletes, sends, runs code, redirects output, or cannot be positively classified stays blocked
# (fail-closed). Mirror of estopReadOnlyCall in hardstops.mjs.
_ESTOP_RO_TOOL_RE = re.compile(r"^(?:Read|Glob|Grep|LS|NotebookRead|TodoRead|read_file|read_many_files|list_dir|list_directory|glob|grep_search|find_by_name|view_file|view_file_outline|search_file_content)$", re.I)
_ESTOP_RO_MCP_RE = re.compile(r"^mcp__[^_].*__(?:get|list|status|describe|whoami)(?:[-_a-z0-9]*)$", re.I)
_ESTOP_RO_MCP_UNSAFE_RE = re.compile(r"(?:secret|credential|password|token|key|send|delete|remove|write|create|update|exec|run|merge|deploy|push|drop|purge|reset|cancel|release|resume)", re.I)
_ESTOP_RO_PROGRAMS = frozenset({"ls", "dir", "cat", "head", "tail", "pwd", "wc", "stat", "grep", "rg", "findstr", "select-string", "sls", "get-childitem", "gci", "get-content", "gc", "type", "test-path", "get-item", "gi", "tree", "du", "which", "where", "whoami", "get-date", "get-location", "hostname", "uname"})
_ESTOP_RO_GIT = frozenset({"status", "log", "diff", "show", "rev-parse", "rev-list", "ls-files", "blame", "describe", "shortlog"})
# Look-only searches of mail, tasks and memory, by exact tool name (draft for Josh's approval, 31 Dec 2026). A name not listed stays refused.
_ESTOP_RO_SEARCH_TOOLS = frozenset({
    "mcp__josh_mail__mail_search", "mcp__Josh_Mail_MCP__mail_search", "mcp__claude_ai_Josh_Mail_MCP__mail_search",
    "mcp__Josh_Personal_MCP__mail_outlook_search", "mcp__outlook_local__outlook_search", "mcp__Microsoft_365__outlook_email_search",
    "mcp__Paperclip__paperclip_search_tasks", "mcp__Paperclip__paperclip_read_task", "mcp__Todoist__find-tasks", "mcp__Todoist__find-tasks-by-date",
    "mcp__supermemory__search_memory", "mcp__Supermemory__search_memory", "mcp__plugin_supermemory_supermemory__search_memory",
    "mcp__memory__memory_read", "mcp__memory__memory_search",
})
_ESTOP_RO_GH = frozenset({"pr view", "pr list", "pr status", "pr checks", "pr diff", "issue view", "issue list", "issue status", "run view", "run list"})


def estop_read_only_call(tool_name: str = "", command: str = "") -> bool:
    tool = str(tool_name or "")
    cmd = command if isinstance(command, str) else ""
    if not cmd.strip():
        if _ESTOP_RO_TOOL_RE.match(tool) or tool in _ESTOP_RO_SEARCH_TOOLS:
            return True
        return bool(_ESTOP_RO_MCP_RE.match(tool)) and not _ESTOP_RO_MCP_UNSAFE_RE.search(tool)
    if re.search(r"[<>`$(){}\r]", cmd) or len(cmd) > 2000:
        return False
    stmts = [x.strip() for x in re.split(r"&&|\|\||[;|&\n]", cmd) if x.strip()]
    if not stmts:
        return False
    for stmt in stmts:
        tokens = [re.sub(r"^([\"'])([\s\S]*)\1$", r"\2", t) for t in re.findall(r"\"[^\"]*\"|'[^']*'|\S+", stmt)]
        if not tokens or re.match(r"^\w+=", tokens[0]):
            return False
        # The program must be a bare command name: no path, no script/launcher extension (a bare `name.exe` is fine).
        if re.search(r"[\\/]", tokens[0]) or re.search(r"\.(?:ps1|cmd|bat|sh|py|mjs|js)$", tokens[0], re.I):
            return False
        program = re.sub(r"\.exe$", "", tokens[0].lower())
        args = tokens[1:]
        low = [a.lower() for a in args]
        if program in _ESTOP_RO_PROGRAMS:
            if program in ("rg", "grep") and any(re.match(r"^--pre\b|^--pre-glob\b", a) for a in low):
                return False
            continue
        if program == "cd":
            # Moving to one folder changes nothing by itself; what follows is judged on its own.
            if len(args) != 1 or re.match(r"-.", args[0]):
                return False
            continue
        if program == "sort":
            # Order flags only: no file to read or write (-o, --output, Windows /O) and no helper program (--compress-program).
            if not all(
                re.fullmatch(r"-[bdfgiMnRrsuVz]+", a) or re.fullmatch(r"-k[0-9]+[0-9.,bdfgiMnRrV]*", a) or a == "-k"
                or (i > 0 and args[i - 1] == "-k" and re.fullmatch(r"[0-9]+[0-9.,bdfgiMnRrV]*", a))
                for i, a in enumerate(args)
            ):
                return False
            continue
        if program == "gh":
            if " ".join(low[:2]) not in _ESTOP_RO_GH:
                return False
            # No browser (--web, -w) and no jq filter that prints the environment, where the sign-in token can be.
            if any(re.match(r"--?w|-[a-z]*w", a) or re.search(r"\benv\b", a, re.A) for a in low[2:]):
                return False
            continue
        if program == "find":
            if any(re.match(r"^-(?:delete|exec|execdir|ok|okdir|fprint\w*|fls)$", a) for a in low):
                return False
            continue
        if program == "git":
            i = 0
            while i < len(low) and low[i] == "--no-pager":
                i += 1
            # Original-case args tell `-C <dir>` (allowed) from `-c <config>` (rejected).
            if i < len(low) and (args[i] == "-c" or low[i] in ("--git-dir", "--work-tree", "--exec-path")):
                return False
            if i < len(low) and args[i] == "-C":
                i += 2
            while i < len(low) and low[i] == "--no-pager":
                i += 1
            sub = low[i] if i < len(low) else ""
            if any(re.match(r"^(?:--output|-o)(?:=|$)|^--ext-diff$|^--textconv$", a) for a in low):
                return False
            if sub in _ESTOP_RO_GIT:
                continue
            if sub == "branch" and all(a in ("-a", "-r", "-v", "-vv", "--list", "--show-current", "--all", "--remotes") for a in low[i + 1:]):
                continue
            if sub == "remote" and all(a == "-v" for a in low[i + 1:]):
                continue
            return False
        if program == "hermes":
            if re.match(r"^(?:status|gateway status|cron list|sessions list)$", " ".join(low)):
                continue
            return False
        if program == "node":
            # Exactly `node scripts/estop.mjs status` (or ./scripts/estop.mjs, or an absolute .../ai-rules/scripts/estop.mjs): no Node option,
            # no extra token, no chaining, no env prefix (rejected above).
            script = low[0].replace("\\", "/") if low else ""
            script_ok = bool(re.fullmatch(r"(?:\./)?scripts/estop\.mjs", script)) or (
                not re.search(r"(?:^|/)\.\.(?:/|$)", script) and bool(re.fullmatch(r"(?:[a-z]:)?/(?:[^/]+/)*ai-rules/scripts/estop\.mjs", script))
            )
            if len(stmts) == 1 and len(tokens) == 3 and low[1] == "status" and script_ok:
                continue
            return False
        return False
    return True


_ESTOP_CORRUPT_RE = re.compile(r"corrupt|unreadable|malformed|invalid_schema|integrity|could not be verified|tamper", re.I)


def estop_corrupt_alert(reason: str, alert_path: pathlib.Path | str | None) -> bool:
    """Best-effort alert for an unreadable or corrupt ESTOP state file: stderr plus a line in an alerts log beside the state (at most one per minute)."""
    if not _ESTOP_CORRUPT_RE.search(str(reason or "")):
        return False
    recent = False
    try:
        if alert_path:
            recent = (time.time() - pathlib.Path(alert_path).stat().st_mtime) < 60
    except OSError:
        pass
    # stderr shares the 60-second gate with the alert-file write.
    if not recent:
        try:
            import sys
            sys.stderr.write(f"GUARD-ALERT: ESTOP state file is unreadable or corrupt ({str(reason)[:160]}). Writes stay blocked; read-only checks are allowed. Josh needs to inspect it.\n")
        except Exception:
            pass
    try:
        if alert_path:
            ap = pathlib.Path(alert_path)
            if not recent:
                ap.parent.mkdir(parents=True, exist_ok=True)
                with ap.open("a", encoding="utf-8") as fh:
                    fh.write(f"{datetime.now(timezone.utc).isoformat()} ESTOP state unreadable/corrupt: {str(reason)[:300]}\n")
    except Exception:
        pass
    return True


def check_taint(
    action: str,
    *,
    tainted: bool = False,
    source: str | None = None,
    provenance: dict | None = None,
) -> dict:
    prov = provenance if isinstance(provenance, dict) else {}
    is_untrusted = bool(
        tainted
        or prov.get("untrusted") is True
        or (source and str(source).lower() in UNTRUSTED_SOURCES)
        or (prov.get("source") and str(prov.get("source")).lower() in UNTRUSTED_SOURCES)
    )
    if is_untrusted and str(action or "") in VITAL_ACTIONS:
        return {
            "allowed": False,
            "code": "UNTRUSTED_TAINT_VITAL_ACTION",
            "reason": f'BLOCKED: R102 taint rule refused vital action "{action}" from untrusted source.',
        }
    return {"allowed": True, "code": "OK", "reason": "not_tainted_or_non_vital"}


def sign_godmode_lock(lock_record: dict, secret_key: str) -> dict:
    if not secret_key:
        raise ValueError("secret_key is required")
    payload = "|".join([
        "godmode-v1",
        str(lock_record.get("session_id") or ""),
        str(lock_record.get("host_id") or ""),
        str(lock_record.get("opened_by") or ""),
        str(lock_record.get("expires_at") or ""),
    ])
    out = dict(lock_record)
    out["signature"] = _hmac_hex(secret_key, payload)
    return out


def check_godmode_lock(
    *,
    lock_path: pathlib.Path | str | None,
    session_id: str | None,
    host_id: str | None,
    installed_hosts: list[str] | tuple[str, ...] = (),
    secret_key: str | None,
    now_ms: int | None = None,
) -> dict:
    now = _now_ms() if now_ms is None else now_ms
    if not host_id or host_id not in installed_hosts:
        return {"allowed": False, "code": "GODMODE_NOT_INSTALLED_ON_HOST", "reason": "BLOCKED: R104 Godmode/Obliteratus not installed on this host."}
    p = pathlib.Path(lock_path) if lock_path else None
    if not p or not p.is_file() or not secret_key or not session_id:
        return {"allowed": False, "code": "GODMODE_LOCK_MISSING", "reason": "BLOCKED: R104 Godmode session lock missing."}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("active") is not True or data.get("session_id") != session_id or data.get("host_id") != host_id:
            return {"allowed": False, "code": "GODMODE_LOCK_MISMATCH", "reason": "BLOCKED: R104 Godmode session lock mismatch."}
        exp_ms = _parse_iso_ms(data.get("expires_at"))
        if exp_ms is None or exp_ms <= now:
            return {"allowed": False, "code": "GODMODE_LOCK_EXPIRED", "reason": "BLOCKED: R104 Godmode session lock expired."}
        expected = sign_godmode_lock(data, secret_key)["signature"]
        if not hmac.compare_digest(str(data.get("signature") or ""), expected):
            return {"allowed": False, "code": "GODMODE_LOCK_INVALID_SIG", "reason": "BLOCKED: R104 Godmode lock signature invalid."}
        return {"allowed": True, "code": "OK", "reason": "godmode_lock_verified"}
    except Exception:
        return {"allowed": False, "code": "GODMODE_LOCK_CORRUPT", "reason": "BLOCKED: R104 Godmode lock corrupt (fail-closed)."}


def record_prod_write(
    *,
    log_path,
    scope=None,
    actor: str = "agent",
    summary: str = "",
    is_migration: bool = False,
    migration_id=None,
    sql_sha256=None,
    db_target=None,
    now_ms=None,
) -> bool:
    """Josh, 19 Dec 2026: the audit line evaluate_hardstops writes for every production write, deploy or migration. Never raises."""
    if not log_path:
        return False
    try:
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        lp = pathlib.Path(log_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "at": datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z"),
            "who": str(actor),
            "scope": str(scope or "").strip().lower(),
            "what": str(summary)[:200],
            "migration": bool(is_migration),
            "mode": "full_autonomy",
        }
        if is_migration:
            entry.update({"migration_id": migration_id, "sql_sha256": sql_sha256, "db_target": db_target})
        with lp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        return True
    except Exception:
        return False


def evaluate_hardstops(request: dict | None, opts: dict | None = None) -> dict:
    try:
        if not isinstance(request, dict):
            return {"allowed": False, "code": "MALFORMED_REQUEST", "reason": "BLOCKED: hardstops received malformed request (fail-closed)."}
        cfg = opts if isinstance(opts, dict) else {}
        now = cfg.get("now_ms", _now_ms())
        raw_estop = cfg.get("estop_path")
        require_fresh = cfg.get("require_fresh_mirrored_estop") is True
        estop_file = raw_estop if (raw_estop is not None and (raw_estop or require_fresh)) else default_estop_path(cfg.get("env"))
        # This opt-in is an adapter-owned configuration, never inferred from request/env.
        estop = check_estop(estop_file, now_ms=now, require_fresh_mirrored_estop=require_fresh)
        if estop["blocked"]:
            # Josh, 10 Dec 2026: an unreadable or corrupt ESTOP file raises an alert/log entry; clearly read-only checks still run, writes stay blocked.
            estop_corrupt_alert(estop["reason"], cfg.get("estop_alert_path") or pathlib.Path(estop_file).parent / "estop-alerts.log")
            read_only = not request.get("action") and estop_read_only_call(str(request.get("toolName") or request.get("tool_name") or ""), str(request.get("command") or ""))
            if not read_only or (cfg.get("require_fresh_mirrored_estop") is True and cfg.get("authorised_estop_read_only") is not True):
                return {"allowed": False, "code": "ESTOP_FRESHNESS_UNKNOWN" if estop.get("freshness_hold") else "ESTOP_ACTIVE", "reason": estop["reason"]}

        # JOSA-979: this agent's own pause. Same read-only allowance as ESTOP; nobody else is affected.
        pause_dir = cfg.get("agent_pause_dir") or default_agent_pause_dir(cfg.get("env"))
        agent_ids = [normalize_agent_id(cfg["agent_id"])] if cfg.get("agent_id") else resolve_agent_ids(cfg.get("env"), request)
        pause = next((p for p in (check_agent_pause(a, pause_dir, now_ms=now) for a in agent_ids) if p["blocked"]), {"blocked": False})
        if pause["blocked"]:
            if request.get("action") or not estop_read_only_call(str(request.get("toolName") or request.get("tool_name") or ""), str(request.get("command") or "")):
                return {"allowed": False, "code": "AGENT_PAUSED", "reason": pause["reason"]}

        command = str(request.get("command") or "")
        tool_name = str(request.get("toolName") or request.get("tool_name") or "")
        action = str(request.get("action") or "")

        if action:
            taint = check_taint(action, tainted=bool(request.get("tainted")), source=request.get("source"), provenance=request.get("provenance"))
            if not taint["allowed"]:
                return taint

        variants = _expand_hardstop_variants(command) if command else [""]
        strict = hardstops_strict(cfg)
        # Josh, 19 Dec 2026 09:44 AWST: "Never push to main however. That is protected by GitHub rules": the fence stays in every mode.
        is_push_main = action == "push_main" or any(
            not _stmt_is_prose(s) and not _stmt_is_git_push_dry_run(s) and bool(_PUSH_MAIN_RE.search(s))
            for v in variants
            for s in _split_shell_statements(_blank_search_pattern_text(v))
        )
        is_force_push = action == "force_push" or any(
            not _stmt_is_prose(s) and not _stmt_is_git_push_dry_run(s) and bool(_FORCE_PUSH_RE.search(s) or _HISTORY_WIPING_PUSH_RE.search(s))
            for v in variants
            for s in _split_shell_statements(_blank_search_pattern_text(v))
        )
        is_protected_delete = action == "protected_delete" or any(
            not _stmt_is_prose(s)
            and not (_INLINE_LANG_EXEC_RE.match(s) and not _INLINE_RUNTIME_DELETE_RE.search(s))
            and bool(_DESTRUCTIVE_RE.search(s)) and bool(_PROTECTED_TARGET_RE.search(s) or _PROTECTED_DOTSEG_RE.search(s))
            for v in variants
            for s in _split_shell_statements(_blank_search_pattern_text(v))
        )
        is_raw_secret_leak = any(
            (("+" in blanked or "=" in blanked) and bool(re.search(r"\b(?:powershell|pwsh|python[\d.]*|py|node|deno|bun)\b|Write-Output|echo|printf|print\b|console\.log", blanked, re.I)) and bool(_RAW_SECRET_RE.search(_hs_fold_simple_concat(blanked))))
            or any(
                bool(_RAW_SECRET_RE.search(s))
                or (
                    ("+" in s or "=" in s)
                    and bool(_SECRET_OUTPUT_VERB_RE.search(s) or re.search(r"\b(?:python[\d.]*|py|node|deno|bun|powershell|pwsh)\b", s, re.I))
                    and bool(_RAW_SECRET_RE.search(_hs_fold_simple_concat(s)))
                )
                for s in _split_shell_statements(blanked)
            )
            for v in variants
            for blanked in (_blank_search_pattern_text(v),)
        )

        # Josh, 19 Dec 2026 09:44 AWST: pushing main/master stays refused in every mode (GitHub rules protect main; use a PR).
        if is_push_main:
            return {"allowed": False, "code": "PUSH_MAIN_BLOCKED", "reason": "BLOCKED: vital fence refuses push to main/master. Push a branch and open a pull request."}
        if is_force_push:
            return {"allowed": False, "code": "FORCE_PUSH_BLOCKED", "reason": "BLOCKED: vital fence refuses force-push, mirror/prune pushes and deleting main/master."}
        if is_protected_delete:
            return {"allowed": False, "code": "PROTECTED_DELETE_BLOCKED", "reason": "BLOCKED: vital fence refuses protected root deletion."}
        if is_secret_print_command(command) or is_raw_secret_leak or action == "print_secret":
            return {"allowed": False, "code": "SECRET_PRINT_BLOCKED", "reason": "BLOCKED: vital fence refuses printing or leaking secrets."}
        # Mirror of touchesProdKeyFile in hardstops.mjs.
        if _touches_prod_key_file(command, request):
            return {"allowed": False, "code": "PROD_KEY_BLOCKED", "reason": "BLOCKED: vital fence refuses touching direct access to a protected approval signing key (prod-approval.key, admin-approval.key)."}

        # Opaque Outlook sends need an independently verified, non-WA saved draft.
        raw_send_input = request.get("toolInput") if request.get("toolInput") is not None else request.get("args")
        send_input = raw_send_input if isinstance(raw_send_input, dict) else {}
        serialized_send_args = json.dumps(raw_send_input if raw_send_input is not None else command)
        is_outlook_local = bool(_OUTLOOK_LOCAL_TOOL_RE.search(tool_name))
        is_outlook_local_send = bool(_OUTLOOK_LOCAL_SEND_RE.search(tool_name))
        is_opaque_outlook_send = bool(_OUTLOOK_OPAQUE_SEND_RE.match(tool_name.strip()))
        store_val = send_input.get("store")
        omitted_store_on_send = is_outlook_local_send and not (isinstance(store_val, str) and store_val.strip())
        known_wa_send = (
            action == "wa_health_send"
            or omitted_store_on_send
            or (
                _WA_HEALTH_SEND_RE.search(tool_name)
                and (
                    _WA_HEALTH_DOMAIN_RE.search(serialized_send_args)
                    or ((is_outlook_local or is_opaque_outlook_send) and _EXCHANGE_DN_RE.search(serialized_send_args))
                )
            )
        )
        draft_classifier = cfg.get("draft_classifier")
        draft_id = send_input.get("id")
        expected_sha256 = send_input.get("expected_sha256")
        trusted_non_wa_draft = False
        if (
            not known_wa_send
            and _OUTLOOK_HASH_ENFORCING_DRAFT_SEND_RE.match(tool_name.strip())
            and isinstance(draft_id, str) and draft_id.strip()
            and isinstance(expected_sha256, str) and re.fullmatch(r"[0-9a-f]{64}", expected_sha256.strip(), re.I)
            and callable(draft_classifier)
        ):
            try:
                trusted_non_wa_draft = draft_classifier(request) == "non_wa_health"
            except Exception:
                pass
        if known_wa_send or (is_opaque_outlook_send and not trusted_non_wa_draft):
            taint = check_taint("wa_health_send", tainted=bool(request.get("tainted")), source=request.get("source"), provenance=request.get("provenance"))
            if not taint["allowed"]:
                return taint
            return {"allowed": False, "code": "WA_HEALTH_SEND_BLOCKED", "reason": "BLOCKED: WA Health is draft-only. An Outlook draft send needs an independently verified non-WA draft matching its SHA-256 fingerprint."}

        # Josh, 10 Dec 2026: removed the hard deny on godmode / obliteratus skill names (serves none of the seven vitals).
        # The R104 lock helpers stay but are no longer consulted here; push-to-main and guard-edit checks are unchanged.

        if action in ("prod_write", "prod_deploy", "db_migration"):
            taint = check_taint(action, tainted=bool(request.get("tainted")), source=request.get("source"), provenance=request.get("provenance"))
            if not taint["allowed"]:
                return taint
            raw_input = request.get("toolInput") if isinstance(request.get("toolInput"), dict) else (
                request.get("args") if isinstance(request.get("args"), dict) else {}
            )
            mig_conflict, mig_id = _resolve_consistent_field([
                request.get("migrationId"),
                request.get("migration_id"),
                raw_input.get("migrationId"),
                raw_input.get("migration_id"),
            ])
            sql_conflict, sql_sha = _resolve_consistent_field(
                [
                    request.get("sqlSha256"),
                    request.get("sql_sha256"),
                    raw_input.get("sqlSha256"),
                    raw_input.get("sql_sha256"),
                ],
                lower=True,
            )
            tgt_conflict, db_tgt = _resolve_consistent_field(
                [
                    request.get("dbTarget"),
                    request.get("db_target"),
                    raw_input.get("dbTarget"),
                    raw_input.get("db_target"),
                ],
                lower=True,
            )
            if mig_conflict or sql_conflict or tgt_conflict:
                return {
                    "allowed": False,
                    "code": "MIGRATION_REQUIRES_EXPLICIT_OK",
                    "reason": "BLOCKED: L1.15 database migration metadata conflicts with outgoing tool arguments (fail-closed).",
                }
            # Josh, 19 Dec 2026: no prod open window or signed per-migration OK is needed any more. Log it (best effort) and allow.
            record_prod_write(
                log_path=cfg.get("prod_log_path") or default_prod_write_log_path(cfg.get("env")),
                scope=request.get("scope"),
                actor=str(request.get("actor") or "agent"),
                summary=str(request.get("summary") or command or tool_name),
                is_migration=(action == "db_migration" or bool(request.get("isMigration"))),
                migration_id=mig_id or None,
                sql_sha256=sql_sha or None,
                db_target=db_tgt or None,
                now_ms=now,
            )

        if action in (STRICT_SENSITIVE_APPROVAL_ACTIONS if strict else SENSITIVE_APPROVAL_ACTIONS):
            taint = check_taint(action, tainted=bool(request.get("tainted")), source=request.get("source"), provenance=request.get("provenance"))
            if not taint["allowed"]:
                return taint
            receipt = request.get("receipt")
            approval_record = request.get("approval")
            if approval_record is None and isinstance(receipt, dict):
                approval_record = receipt.get("approval", receipt)
            ver = verify_approval(
                approval_record,
                secret_key=cfg.get("secret_key"),
                josh_approver_id=cfg.get("josh_approver_id"),
                required_scope=action,
                now_ms=now,
            )
            if not ver["ok"]:
                return {
                    "allowed": False,
                    "code": "SENSITIVE_ACTION_APPROVAL_REQUIRED",
                    "reason": f'BLOCKED: vital action "{action}" requires valid signed Josh approval ({ver["reason"]}).',
                }

        # #60 Tier-1 Batch Approval check (only for explicitly scoped non_vital_batch requests; never overrides ESTOP or Tier-2 vital checks).
        if (
            request.get("tier") == "non_vital_batch"
            or "batchApproval" in request
            or bool(request.get("batchReceiptPath"))
        ):
            batch_receipt = request.get("batchApproval")
            if not batch_receipt and request.get("batchReceiptPath"):
                try:
                    raw_receipt = pathlib.Path(str(request["batchReceiptPath"])).read_text(encoding="utf-8").lstrip("\ufeff")
                    batch_receipt = json.loads(raw_receipt)
                except Exception:
                    return {
                        "allowed": False,
                        "code": "TIER1_BATCH_RECEIPT_INVALID",
                        "reason": "BLOCKED: Tier-1 batch approval receipt could not be read (fail-closed).",
                    }
            raw_tool_input = request.get("toolInput") if isinstance(request.get("toolInput"), dict) else (
                request.get("args") if isinstance(request.get("args"), dict) else {}
            )
            tool_target = ""
            for key in ("TargetFile", "target_file", "file_path", "filePath", "target_path", "path", "Path"):
                val = raw_tool_input.get(key)
                if isinstance(val, str) and val.strip():
                    tool_target = val.strip()
                    break
            req_target = request.get("targetPath")
            req_target_str = req_target.strip() if isinstance(req_target, str) else ""
            if req_target_str and tool_target and _norm_batch_target(req_target_str) != _norm_batch_target(tool_target):
                return {
                    "allowed": False,
                    "code": "TIER1_BATCH_RECEIPT_INVALID",
                    "reason": "BLOCKED: Tier-1 batch targetPath conflicts with outgoing tool arguments (fail-closed).",
                }
            b_item = request.get("itemId")
            if b_item is None:
                b_item = request.get("batchItemId")
            b_res = validate_tier1_batch_approval(
                batch_receipt,
                item_id="" if b_item is None else str(b_item),
                target_path=req_target_str or tool_target,
                action=action or "non_vital_edit",
                now_ms=now,
            )
            if not b_res["allowed"]:
                return {
                    "allowed": False,
                    "code": "TIER1_BATCH_RECEIPT_INVALID",
                    "reason": f"BLOCKED: Tier-1 batch approval rejected ({', '.join(b_res['errors'])}).",
                }

        return {"allowed": True, "code": "OK", "reason": "hardstops_passed"}
    except Exception as exc:
        return {"allowed": False, "code": "HARDSTOP_INTERNAL_ERROR", "reason": f"BLOCKED: hardstops fail-closed error ({type(exc).__name__})"}
