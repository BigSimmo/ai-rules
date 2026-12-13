#!/usr/bin/env python3
"""Check (and start) a PC checklist file for Josh's one-click checklist window.

Any agent that needs Josh's hands at the PC writes one small JSON file and hands it to the
window (`Show-PcChecklist.ps1`). This script is the cross-platform half: cloud agents and CI
use it to validate a file before handing it over. The window applies the same rules again when
it opens a file, so a file that skipped this check is still refused there.

  python -B tools/pc-checklist/pc_checklist.py validate FILE [FILE ...]   # exit 0 = all valid
  python -B tools/pc-checklist/pc_checklist.py new "Title" --from "Agent name" > FILE.json

Format, rules and examples: tools/pc-checklist/README.md. Keys never go in the file: a step
names a Windows Credential Manager entry (`secret`), and the window reads it only when Josh
clicks that step's button.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
PATTERNS_FILE = REPO / "sensitive-patterns.json"

ACTIONS = {"copy", "open", "copy_open", "run", "none"}
STEP_KEYS = {"title", "detail", "action", "text", "secret", "url", "path", "script", "args", "admin"}
TOP_KEYS = {"version", "title", "from", "created", "closing", "done_message", "auto_open", "steps"}
SECRET_NAME = re.compile(r"HermesSecrets/[A-Za-z0-9_.-]{1,64}")  # all patterns here are used with fullmatch
SCRIPT_REF = re.compile(r"(ai-rules|pc-control):([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.ps1)")
ARG_OK = re.compile(r"[A-Za-z0-9_.:\\/=,@+-]{1,200}")
URL_SCHEMES = ("https://", "tg://", "onepassword://", "ms-settings:")
LOCAL_HTTP = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d{1,5})?(/|$)", re.I)
# Open steps may only open a folder or a plain document: an allowlist, so nothing an open step names can run code.
PATH_OK = re.compile(r"(?:[A-Za-z]:\\|%(?:USERPROFILE|LOCALAPPDATA|APPDATA|ONEDRIVE|PUBLIC)%\\)[^<>\"|?*\[\]:~%/\x00-\x1f]*")
OPEN_EXT = {"txt", "md", "pdf", "png", "jpg", "jpeg", "gif", "csv", "log", "json", "docx", "xlsx", "pptx"}
TOKEN_SPLIT = re.compile(r"[^A-Za-z0-9+/=_-]+")
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
GIT_SHA = re.compile(r"[0-9a-f]{40}")
SENSITIVE_QUERY = re.compile(r"(?:^|[?&#])(?:[^=&#]*(?:token|key|secret|password|passwd|sig|signature|code|auth)[^=&#]*)=", re.I)
MAX_STEPS = 15
ISO_START = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")

# Fallback if sensitive-patterns.json is missing (the window also needs it: it lives in the ai-rules checkout).
FALLBACK_TOKENS = [r"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}", r"gh[pousr]_[A-Za-z0-9_]{20,}", r"(?:AKIA|ASIA)[A-Z0-9]{16}"]


def load_patterns():
    try:
        data = json.loads(PATTERNS_FILE.read_text(encoding="utf-8"))["secret_tokens"]
        regexes = [p["regex"] for p in data["provider_tokens"]]
        flag = data.get("cli_secret_flag_regex")
    except (OSError, KeyError, ValueError, TypeError):
        regexes, flag = FALLBACK_TOKENS, None
    compiled = [re.compile(r) for r in regexes]
    if flag:
        compiled.append(re.compile(flag, re.I))
    return compiled


PATTERNS = load_patterns()


def u16len(value):
    """Length in UTF-16 units, as .NET counts it, so both checkers agree on emoji."""
    return len(value.encode("utf-16-le")) // 2


def looks_secret(value):
    """True when text holds a known key shape or a long random-looking token."""
    if any(p.search(value) for p in PATTERNS):
        return True
    for token in TOKEN_SPLIT.split(value):
        if len(token) < 32 or UUID.fullmatch(token) or GIT_SHA.fullmatch(token):
            continue
        if re.search(r"[A-Za-z]", token) and re.search(r"[0-9]", token):
            return True
    return False


def url_problem(url):
    if not (url.lower().startswith(URL_SCHEMES) or LOCAL_HTTP.match(url)):
        return "url must start with https://, tg://, onepassword://, ms-settings: or http://localhost"
    if any(c.isspace() for c in url) or len(url) > 2000:
        return "url has spaces or is too long"
    if re.search(r":0*9222(?![0-9])", url):
        return "url points at port 9222"
    if any(p.search(url) for p in PATTERNS):
        return "url looks like it carries a key"
    tail = url.split("?", 1)[1] if "?" in url else ""
    if "#" in url:
        tail += "#" + url.split("#", 1)[1]
    if tail and (SENSITIVE_QUERY.search("?" + tail) or looks_secret(tail) or any(p.search(tail) for p in PATTERNS)):
        return "url query or fragment looks like it carries a key or code"
    return None


def path_problem(path):
    if not PATH_OK.fullmatch(path) or len(path) > 260:
        return "path must be a full Windows path (C:\\... or %USERPROFILE%\\...) without [ ] : ~ % or /"
    body = path[:-1] if path.endswith("\\") else path
    parts = body.split("\\")[1:]
    if any(not part or part in (".", "..") or part != part.rstrip(". ") for part in parts):
        return "path has an empty, . or .. part, or a part ending in a dot or space"
    last = parts[-1] if parts else ""
    if "." in last and last.rsplit(".", 1)[1].lower() not in OPEN_EXT:
        return "path may only open a folder or a document (" + ", ".join(sorted(OPEN_EXT)) + "); use a run step for anything else"
    lowered = path.lower()
    if "\\user data" in lowered or "firefox\\profiles" in lowered or "d:\\secrets" in lowered:
        return "path points at a browser profile or the secrets folder"
    return None


def check_step(i, step):
    where = f"step {i}"
    errors = []
    if not isinstance(step, dict):
        return [f"{where}: must be an object"]
    extra = set(step) - STEP_KEYS
    if extra:
        errors.append(f"{where}: unknown fields {sorted(extra)}")
    title, detail = step.get("title"), step.get("detail", "")
    if not isinstance(title, str) or not 1 <= u16len(title.strip()) <= 80:
        errors.append(f"{where}: title must be 1-80 characters")
    if not isinstance(detail, str) or u16len(detail) > 400:
        errors.append(f"{where}: detail must be text of at most 400 characters")
    action = step.get("action")
    if not isinstance(action, str) or action not in ACTIONS:
        return errors + [f"{where}: action must be one of {sorted(ACTIONS)}"]
    for name in ("title", "detail"):
        if isinstance(step.get(name), str) and looks_secret(step[name]):
            errors.append(f"{where}: {name} looks like it holds a key")

    allowed = {"title", "detail", "action"} | {
        "copy": {"text", "secret"},
        "open": {"url", "path"},
        "copy_open": {"text", "secret", "url", "path"},
        "run": {"script", "args", "admin"},
        "none": set(),
    }[action]
    stray = (set(step) & STEP_KEYS) - allowed
    if stray:
        errors.append(f"{where}: fields {sorted(stray)} do not apply to action {action}")

    if action in ("copy", "copy_open"):
        has_text, has_secret = "text" in step, "secret" in step
        text, secret = step.get("text"), step.get("secret")
        if not has_text and not has_secret:
            errors.append(f"{where}: copy needs text, secret or both")
        if has_text:
            if not isinstance(text, str) or not 1 <= u16len(text) <= 4000:
                errors.append(f"{where}: text must be 1-4000 characters")
            elif looks_secret(text.replace("{{secret}}", "")):
                errors.append(f"{where}: text looks like it holds a key; name a Credential Manager entry in secret instead")
            elif ("{{secret}}" in text) != has_secret:
                errors.append(f"{where}: use {{{{secret}}}} in text exactly when secret is set")
        if has_secret and (not isinstance(secret, str) or not SECRET_NAME.fullmatch(secret)):
            errors.append(f"{where}: secret must be a Credential Manager name like HermesSecrets/EDGE_HUB_KEY")
    if action in ("open", "copy_open"):
        url, path = step.get("url"), step.get("path")
        if ("url" in step) == ("path" in step):
            errors.append(f"{where}: give exactly one of url or path")
        elif "url" in step:
            problem = url_problem(url) if isinstance(url, str) else "url must be text"
            if problem:
                errors.append(f"{where}: {problem}")
        else:
            problem = path_problem(path) if isinstance(path, str) else "path must be text"
            if problem:
                errors.append(f"{where}: {problem}")
    if action == "run":
        script = step.get("script")
        match = SCRIPT_REF.fullmatch(script) if isinstance(script, str) else None
        if not match or any(part in (".", "..") for part in match.group(2).split("/")):
            errors.append(f"{where}: script must be ai-rules:<path>.ps1 or pc-control:<path>.ps1")
        elif any(pat.search(script) for pat in PATTERNS) or any(looks_secret(part) for part in re.split(r"[/-]", script)):
            errors.append(f"{where}: script looks like it holds a key")
        args = step.get("args", [])
        if not isinstance(args, list) or len(args) > 10 or not all(isinstance(a, str) and ARG_OK.fullmatch(a) for a in args):
            errors.append(f"{where}: args must be up to 10 simple words (letters, digits and _.:\\/=,@+-)")
        elif any(looks_secret(a) for a in args):
            errors.append(f"{where}: args look like they hold a key")
        if not isinstance(step.get("admin", False), bool):
            errors.append(f"{where}: admin must be true or false")
    return errors


def validate(data):
    """Return a list of plain-English problems; an empty list means the checklist is valid."""
    if not isinstance(data, dict):
        return ["checklist must be a JSON object"]
    errors = []
    extra = set(data) - TOP_KEYS
    if extra:
        errors.append(f"unknown fields {sorted(extra)}")
    if type(data.get("version")) is not int or data.get("version") != 1:
        errors.append("version must be 1")
    if "auto_open" in data and type(data["auto_open"]) is not bool:
        errors.append("auto_open must be true or false")
    for name, limit, required in (("title", 80, True), ("from", 60, True), ("closing", 200, False), ("done_message", 200, False)):
        value = data.get(name)
        if name not in data and not required:
            continue
        if not isinstance(value, str) or not 1 <= u16len(value.strip()) <= limit:
            errors.append(f"{name} must be 1-{limit} characters")
        elif looks_secret(value):
            errors.append(f"{name} looks like it holds a key")
    created = data.get("created")
    if "created" in data:
        try:
            if not isinstance(created, str) or not ISO_START.match(created):
                raise ValueError(created)
            datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            errors.append("created must be an ISO 8601 date-time")
    steps = data.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        errors.append(f"steps must be a list of 1-{MAX_STEPS} steps")
    else:
        for i, step in enumerate(steps, 1):
            errors.extend(check_step(i, step))
    errors.extend(patient_problems(data))
    return errors


def patient_problems(data):
    """Run the shared store/send patient filter over every field (the window cannot, so agents must validate)."""
    try:
        if str(REPO) not in sys.path:
            sys.path.append(str(REPO))
        from patient_filter import check_object_patient_data
        result = check_object_patient_data(data, tier="store_send")
    except Exception:  # noqa: BLE001 - fail closed if the shared filter is missing or broken
        return ["patient check could not run: validate from the ai-rules checkout"]
    if result.get("blocked"):
        return ["checklist looks like it holds patient details: take them out"]
    return []


def new_checklist(title, source):
    perth = timezone(timedelta(hours=8))
    return {
        "version": 1,
        "title": title,
        "from": source,
        "created": datetime.now(perth).isoformat(timespec="seconds"),
        "closing": f'When done, tell {source} "done" and it will re-test.',
        "steps": [{"title": "Replace this step", "detail": "Say what Josh clicks and what happens.", "action": "none"}],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="check one or more checklist files")
    v.add_argument("files", nargs="+")
    n = sub.add_parser("new", help="print a starter checklist")
    n.add_argument("title")
    n.add_argument("--from", dest="source", required=True)
    args = parser.parse_args(argv)

    if args.cmd == "new":
        print(json.dumps(new_checklist(args.title, args.source), indent=2))
        return 0
    failed = False
    for name in args.files:
        try:
            data = json.loads(Path(name).read_text(encoding="utf-8-sig"))
            errors = validate(data)
        except (OSError, ValueError) as exc:
            errors = [f"could not read JSON: {exc}"]
        if errors:
            failed = True
            print(f"INVALID {name}")
            for e in errors:
                print(f"  - {e}")
        else:
            print(f"OK {name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
