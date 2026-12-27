#!/usr/bin/env python3
"""Lane H: build documentation-map.csv. Read-only. Walks only the named roots, with pruning."""
import csv, datetime, hashlib, importlib.util, json, os, re, sys, time
from pathlib import Path

H = Path(os.environ.get("USERPROFILE", r"C:\Users\joshs"))
CHECK = Path(__file__).with_name("check-doc-links.py")
spec = importlib.util.spec_from_file_location("cdl", CHECK)
cdl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cdl)

# (root, max depth, owner, extra prune names)
ROOTS = []  # loaded from doc-map-roots.json (or --roots FILE) in main()
EXT = {".md", ".txt"}
NAMES_ROOT_ONLY = {"AGENTS.md", "SOUL.md", "CLAUDE.md", "GEMINI.md", "MEMORY.md", "README.md", "copilot-instructions.md"}
SKIP_NAME = re.compile(r"^(CHANGELOG|LICENSE|history|daily-rules-check)", re.I)

V8 = [  # (pattern, note) contradictions with the current estate plan (v9) and its amendments
    (re.compile(r"curated-save-only", re.I), "mentions curated-save-only (retired lifecycle writer per CLAUDE.md/D32): check if described as active"),
    (re.compile(r"\bquestions\b.{0,40}profile|profile.{0,40}\bquestions\b", re.I), "mentions the `questions` Hermes profile (archived, D18)"),
    (re.compile(r"OpenRouter", re.I), "mentions OpenRouter (D12: no OpenRouter, MiniMax only)"),
    (re.compile(r"Healthchecks\.io|GitHub Actions scheduler", re.I), "mentions Healthchecks.io/GitHub Actions scheduler (D21: not used)"),
    (re.compile(r"skillshare|localskills", re.I), "mentions skillshare/localskills (D37: not used)"),
]
STATUS = re.compile(r"\b(currently|as at|as of|status:|is running|is live|is enabled|is down|now (?:runs|uses|has))\b", re.I)
# A generated marker starts a line in the file's opening lines (after an optional title); prose mentions do not count.
GEN = re.compile(r"^[ \t]*(?:<!--\s*|#+\s*|//\s*)?(?:BEGIN\s+josh|generated (?:by|from)|do not (?:hand-)?edit|auto-?generated)\b", re.I | re.M)
GEN_HEAD_LINES = 6

rows, seen_hash = [], {}
real_seen = set()


def title_of(text, name):
    for line in text.splitlines()[:40]:
        s = line.strip()
        if s.startswith("#"):
            return s.lstrip("# ").strip()[:90]
        if s.startswith("---") or not s:
            continue
        if re.match(r"^(name|description):", s):
            continue
        return s[:90]
    return name


def kind_of(p, owner):
    n = p.name
    ps = str(p).replace("\\", "/")
    if n == "AGENTS.md" or n in ("CLAUDE.md", "GEMINI.md", "copilot-instructions.md") or "rules/" in ps and p.suffix == ".md":
        return "agent instruction file"
    if n == "SOUL.md":
        return "agent identity file"
    if n == "SKILL.md":
        return "skill"
    if "/commands/" in ps or "/command/" in ps:
        return "command"
    if "docs/agents" in ps:
        return "repo agent doc"
    if n.upper() in ("README.MD",):
        return "readme"
    if re.search(r"runbook|maintenance|workflow|hooks|install|status|sync", n, re.I):
        return "runbook"
    if re.search(r"rules|core|policy|chat-preferences|habits|crosswalk", n, re.I):
        return "rules file"
    return "reference"


def add(p, owner):
    try:
        rp = os.path.realpath(p)
    except OSError:
        rp = str(p)
    if rp in real_seen:
        return  # junction alias of a file already listed
    real_seen.add(rp)
    try:
        st = p.stat()
        text = p.read_text(encoding="utf-8", errors="replace")
    except PermissionError as e:
        rows.append([str(p), "UNREADABLE file", "", owner, "", "", 0, f"unreadable file: {e}", ""])
        return
    except OSError:
        return
    if len(text) > 400_000:
        text = text[:400_000]
    key = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
    flags = []
    gen = "generated block + hand-written" if re.search(r"BEGIN josh-rules", text) else ("generated" if GEN.search("\n".join(text.lstrip().splitlines()[:GEN_HEAD_LINES])) else "hand-written")
    age = (time.time() - st.st_mtime) / 86400
    third = bool(re.search(r"[\\/](plugins|skills|design-system-opsm)[\\/]|\.grok[\\/]README|installed-plugins", str(p)))
    if third:
        gen = "third-party / vendor copy"
    if age > 30 and not third:
        flags.append(f"not changed for {int(age)} days")
    if key in seen_hash and len(text) > 200:
        flags.append("duplicate of " + seen_hash[key])
    seen_hash.setdefault(key, str(p))
    rr = p.parent
    while rr != rr.parent and cdl._check_path_state(rr / ".git") != "exists":
        rr = rr.parent
    if rr == rr.parent:
        rr = p.parent
    dead = cdl.scan(p, ".", True, rr)
    if third or p.name == "SKILL.md":  # examples inside vendor docs and repo-relative skill refs are not checkable here
        dead = [d for d in dead if d[1] in ("onedrive-save",)]
    for n, k, ref, ctx in dead:
        if k == "onedrive-save":
            flags.append(f"OneDrive save instruction line {n}")
        else:
            flags.append(f"{k} line {n}: {ref}")
    for rx, note in V8:
        if rx.search(text):
            flags.append("plan check: " + note)
    if STATUS.search(text) and gen != "generated":
        flags.append("status-style claims (should point at a live command)")
    k = kind_of(p, owner)
    days = 30 if (k == "runbook" or STATUS.search(text)) else (60 if k in ("agent instruction file", "rules file", "repo agent doc") else 90)
    review_by = datetime.datetime.fromtimestamp(st.st_mtime) + datetime.timedelta(days=days)
    if gen == "hand-written" and review_by < datetime.datetime.now():
        flags.append("review overdue since " + review_by.strftime("%Y-%m-%d"))
    rows.append([str(p), k, title_of(text, p.name), owner, gen,
                 datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"), st.st_size, "; ".join(flags),
                 review_by.strftime("%Y-%m-%d")])


rf = Path(__file__).with_name("doc-map-roots.json")
if "--roots" in sys.argv:
    rf = Path(sys.argv[sys.argv.index("--roots") + 1])
for r in json.loads(rf.read_text(encoding="utf-8")):
    ROOTS.append((Path(cdl.apply_maps(r["path"])), r["depth"], r["owner"], set(r["prune"])))
done = set()
for root, depth, owner, prune in ROOTS:
    try:
        root_is_dir = root.is_dir()
    except PermissionError as e:
        rows.append([str(root), "UNREADABLE folder", "", owner, "", "", 0, f"unreadable folder: {e}", ""])
        continue
    if not root_is_dir:
        rows.append([str(root), "MISSING folder", "", owner, "", "", 0, "folder does not exist", ""])
        continue
    base = len(root.parts)

    def _on_walk_error(err, _owner=owner, _root=root):
        if isinstance(err, PermissionError):
            bad = getattr(err, "filename", None) or str(_root)
            rows.append([str(bad), "UNREADABLE folder", "", _owner, "", "", 0, f"unreadable folder: {err}", ""])

    for dp, dn, fn in os.walk(root, onerror=_on_walk_error):
        d = Path(dp)
        lvl = len(d.parts) - base
        dn[:] = [x for x in dn if x not in prune and not x.startswith(".git") and x not in ("node_modules", "__pycache__", "cache", "sessions", "venv")] if lvl < depth else []
        for f in sorted(fn):
            p = d / f
            if p.suffix.lower() not in EXT or p in done or SKIP_NAME.match(f):
                continue
            if depth == 0 and lvl == 0 and p.suffix.lower() == ".txt" and f not in ("cursor-user-rules.txt",):
                continue
            done.add(p)
            add(p, owner)

# skill folders: one row per skills dir
for label, d, owner in [
    ("Claude Code skills", H / ".claude/skills", "Claude Code"), ("Codex skills", H / ".codex/skills", "Codex"),
    ("Grok CLI skills", H / ".grok/skills", "Grok CLI"), ("Copilot CLI skills", H / ".copilot/skills", "Copilot CLI"),
    ("OpenCode skills", H / ".config/opencode/skills", "OpenCode"), ("Shared skills (.agents)", H / ".agents/skills", "Shared"),
    ("Hermes build-run evidence (docs/run, historical)", H / "AppData/Local/hermes/docs/run", "Hermes local"), ("Antigravity config skills", H / ".gemini/config/skills", "Antigravity"),
    ("Hermes skills", H / "AppData/Local/hermes/skills", "Hermes local"),
    ("ai-rules skills (source)", Path(cdl.RULES_CHECKOUT) / "skills", "ai-rules (lane C)"),
]:
    try:
        d_is_dir = d.is_dir()
    except PermissionError as e:
        rows.append([str(d), "UNREADABLE folder", label, owner, "", "", 0, f"unreadable folder: {e}", ""])
        continue
    if d_is_dir:
        skill_files = []
        def _on_skill_walk_error(err, _o=owner, _l=label, _d=d):
            if isinstance(err, PermissionError):
                rows.append([
                    str(getattr(err, "filename", None) or _d), "UNREADABLE folder", _l, _o, "", "", 0, f"unreadable folder: {err}", ""
                ])

        for sdp, sdn, sfn in os.walk(d, onerror=_on_skill_walk_error):
            if "SKILL.md" in sfn:
                skill_files.append(Path(sdp) / "SKILL.md")
        n = len(skill_files)
        mtimes = []
        for x in skill_files:
            try:
                mtimes.append(x.stat().st_mtime)
            except OSError:
                pass
        newest = max(mtimes, default=0)
        rows.append([str(d), "skill index", f"{label}: {n} skills", owner, "mixed (copies from ai-rules skills or vendor)",
                     datetime.datetime.fromtimestamp(newest).strftime("%Y-%m-%d %H:%M"), n, "", ""])

_pos = [a for a in sys.argv[1:] if not a.startswith("--") and a != (sys.argv[sys.argv.index("--roots") + 1] if "--roots" in sys.argv else None)]
if not _pos:
    sys.exit("usage: python doc-map.py OUT.csv [--roots FILE]")
out = Path(_pos[0])
with out.open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["path", "kind", "what_it_is", "owner", "generated_or_hand_written", "last_changed", "size_bytes_or_count", "problems", "review_by"])
    w.writerows(rows)
print(len(rows), "rows ->", out)
