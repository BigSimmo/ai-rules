#!/usr/bin/env python3
"""Shared agent skill ledger: one source (ai-rules/skills), one register, one gate.

The ledger is not a second registry. Each canonical skill carries its own ledger
fields in its SKILL.md `metadata` map (portable Agent Skills frontmatter), and the
agents it reaches are derived from skills-contract.json, the file sync.sh already
delivers from. `scripts/generate-skills-index.py` renders the readable register
(skills/INDEX.md) from the same data.

Commands (all read-only unless --apply is given):
  list [--json]              print the ledger
  check [--strict]           lint, screen for secrets/patient data, check coverage
  harvest --agent A --from DIR [--since YYYY-MM-DD] [--apply]
                             find skills an agent wrote or changed itself; with
                             --apply copy screened ones to skills/_candidates/A/
  stamp --name N [--verified "who: how"] [--bump patch|minor|major] [--owner O]
                             set ledger fields in a canonical SKILL.md
  scan [--days 7] [--home DIR]
                             daily-check summary: skills agents wrote or changed
                             in their own folders in the last N days (read-only)
  package --name N --out DIR build an upload zip (Claude.ai / ChatGPT) after a
                             strict spec check

Ledger fields (all strings, inside `metadata:`):
  owner          who maintains it (agent or "josh"); default by location
  version        semver; a top-level `version` (Hermes style) is also read
  last-verified  "YYYY-MM-DD <who>: <how>" - set only after a real check
  agents-extra   space-separated agents reached outside sync.sh, e.g.
                 "claude-ai chatgpt-dot openclaw-cloud" (manual upload/copy)

Never prints matched secret or patient text: findings name the file and the
pattern class only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"
CANDIDATES_PATH = Path("skills/_candidates")
CONTRACT_PATH = ROOT / "skills-contract.json"
ALLOW_PATH = SKILLS_DIR / "screen-allow.json"
PATTERNS_PATH = ROOT / "sensitive-patterns.json"

# Target path prefix (relative to the user's home, as in skills-contract.json) ->
# agents that natively load skills from there (vendor docs, checked 14 Dec 2026).
TARGET_AGENTS: list[tuple[str, tuple[str, ...]]] = [
    ("AppData/Local/hermes/skills/", ("hermes-local",)),
    ("hermes-cloud-mirror/skills/", ("hermes-cloud",)),
    (".openclaw-windows-browser/skills/", ("openclaw-pc",)),
    (".agents/skills/", ("codex", "gemini-cli", "copilot")),
    (".claude/skills/", ("claude-code",)),
    (".codex/skills/", ("codex",)),
    (".gemini/config/skills/", ("antigravity",)),
    (".grok/skills/", ("grok",)),
]
KNOWN_AGENTS = {
    "claude-code", "claude-ai", "codex", "chatgpt-dot", "hermes-local", "hermes-cloud",
    "openclaw-pc", "openclaw-cloud", "antigravity", "gemini-cli", "grok", "copilot",
}
# Agent Skills spec (agentskills.io): the only top-level keys Claude.ai/API uploads accept.
SPEC_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
UPLOAD_AGENTS = {"claude-ai", "chatgpt-dot"}
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]$|^[a-z0-9]$")
SEMVER_RE = re.compile(r"^\d+\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z.-]+)?$")  # X.Y accepted (vendored skills)
VERIFIED_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+\S+")
STALE_DAYS = 120
TEXT_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".py", ".js", ".mjs", ".ts",
                 ".sh", ".ps1", ".toml", ".csv", ".tsv", ".html", ".xml", ""}
MAX_HARVEST_FILES = 100
MAX_HARVEST_BYTES = 1_048_576


# ---------------------------------------------------------------- parsing
def read_frontmatter(text: str) -> tuple[dict, str | None]:
    """Return (frontmatter dict, error). Uses PyYAML (pinned in requirements-guards.txt)."""
    m = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", text, re.S)
    if not m:
        return {}, "no YAML frontmatter"
    try:
        import yaml  # type: ignore
    except ImportError:  # pragma: no cover - CI installs it
        return {}, "PyYAML missing"
    try:
        data = yaml.safe_load(m.group(1))
    except Exception as exc:  # yaml.YAMLError and friends
        return {}, f"frontmatter is not valid YAML ({type(exc).__name__})"
    if not isinstance(data, dict):
        return {}, "frontmatter is not a mapping"
    return data, None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_skill_files(skills_dir: Path = SKILLS_DIR) -> list[Path]:
    out = []
    for p in sorted(skills_dir.rglob("SKILL.md")):
        rel = p.relative_to(skills_dir).parts
        if rel and rel[0].startswith("_"):  # _candidates and other staging areas
            continue
        out.append(p)
    return out


def load_contract(path: Path = CONTRACT_PATH) -> list[dict]:
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("skills", [])


def agents_for_target(target: str) -> tuple[str, ...]:
    t = target.replace("\\", "/")
    for prefix, agents in TARGET_AGENTS:
        if t.startswith(prefix):
            return agents
    return ()


def default_owner(rel_posix: str) -> str:
    if rel_posix.startswith("skills/hermes/community/"):
        return "community (vendored)"
    if rel_posix.startswith("skills/hermes/"):
        return "hermes-local"
    return "ai-rules"


def build_ledger(root: Path = ROOT) -> list[dict]:
    skills_dir = root / "skills"
    contract = load_contract(root / "skills-contract.json")
    by_source: dict[str, list[dict]] = {}
    for item in contract:
        by_source.setdefault(str(item.get("source", "")).replace("\\", "/"), []).append(item)
    rows = []
    for p in canonical_skill_files(skills_dir):
        rel = p.relative_to(root).as_posix()
        raw = p.read_bytes()
        fm, err = read_frontmatter(raw.decode("utf-8", errors="replace"))
        meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
        synced: set[str] = set()
        target_dirs: set[str] = set()
        for item in by_source.get(rel, []):
            for t in item.get("targets", []):
                synced.update(agents_for_target(t))
                target_dirs.add(Path(t).parent.name)
        extra = str(meta.get("agents-extra") or "").split()
        if not extra and rel.startswith("skills/hermes/"):
            extra = ["hermes-local"]  # delivered with the Hermes skill tree, outside sync.sh
        version = meta.get("version") or fm.get("version") or ""
        rows.append({
            "name": str(fm.get("name") or p.parent.name),
            "source": rel,
            "owner": str(meta.get("owner") or default_owner(rel)),
            "owner_declared": bool(meta.get("owner")),
            "version": str(version),
            "last_verified": str(meta.get("last-verified") or ""),
            "agents_synced": sorted(synced),
            "agents_extra": sorted(extra),
            "target_dirs": sorted(target_dirs),
            "sha256": sha256_bytes(raw),
            "frontmatter_keys": sorted(str(k) for k in fm),
            "frontmatter_error": err,
            "description_chars": len(re.sub(r"\s+", " ", str(fm.get("description") or "")).strip()),
            "metadata_kind": type(fm.get("metadata")).__name__ if "metadata" in fm else "none",
        })
    return rows


# ---------------------------------------------------------------- screening
def _load_secret_patterns(root: Path = ROOT) -> list[tuple[str, re.Pattern[str]]]:
    spec = json.loads((root / "sensitive-patterns.json").read_text(encoding="utf-8"))
    pats = [(t["name"], re.compile(t["regex"])) for t in spec["secret_tokens"]["provider_tokens"]]
    pats.append(("private_key_block", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")))
    return pats


def _patient_checker(root: Path = ROOT):
    sys.path.insert(0, str(root))
    try:
        import patient_filter  # type: ignore
    finally:
        sys.path.pop(0)
    return patient_filter.check_patient_data


def screen_text(text: str, secret_patterns, patient_check, source_path: str | None = None) -> list[str]:
    """Return finding classes (never the matched text)."""
    found = [f"secret:{name}" for name, rx in secret_patterns if rx.search(text)]
    res = patient_check(text, tier="store_send", source_path=source_path)
    if res.get("blocked"):
        found.append("patient:" + ",".join(sorted(set(res.get("reasons") or ["blocked"]))))
    if res.get("degraded"):
        found.append("patient:filter-degraded")
    return found


def load_allow(path: Path = ALLOW_PATH) -> dict[tuple[str, str], str]:
    """Allow-list entries are bound to the file's exact sha256: any edit voids them."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for e in data.get("allow", []):
        if not e.get("reason"):
            raise ValueError("screen-allow.json entry without a reason")
        out[(e["path"], e["sha256"])] = ",".join(sorted(e["findings"]))
    return out


def iter_text_files(folder: Path):
    """Every regular file, whatever its suffix (binary bytes are decoded with replacement)."""
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.is_symlink():
            yield p


def screen_repo_skills(root: Path = ROOT) -> list[str]:
    secret_patterns = _load_secret_patterns(root)
    patient_check = _patient_checker(root)
    allow = load_allow(root / "skills" / "screen-allow.json")
    problems = []
    for p in iter_text_files(root / "skills"):
        if p.is_relative_to(root / CANDIDATES_PATH):
            continue
        rel = p.relative_to(root).as_posix()
        raw = p.read_bytes()
        found = screen_text(raw.decode("utf-8", errors="replace"), secret_patterns, patient_check, rel)
        if not found:
            continue
        if allow.get((rel, sha256_bytes(raw))) == ",".join(sorted(found)):
            continue
        problems.append(f"SCREEN {rel}: {', '.join(found)} (move it out, or add a reviewed hash-bound entry to skills/screen-allow.json)")
    return problems


# ---------------------------------------------------------------- check
def check(root: Path = ROOT, today: dt.date | None = None) -> tuple[list[str], list[str]]:
    today = today or dt.date.today()
    errors: list[str] = []
    warnings: list[str] = []
    if (root / ".git").exists():
        try:
            tracked = subprocess.run(
                ["git", "ls-files", "--", CANDIDATES_PATH.as_posix()],
                cwd=root, capture_output=True, check=True,
            )
        except (OSError, subprocess.CalledProcessError):
            errors.append("Could not verify that local skill candidates are untracked")
        else:
            if tracked.stdout:
                errors.append("Local skill candidates must not be tracked by Git")
    rows = build_ledger(root)
    contract_sources = {str(i.get("source", "")).replace("\\", "/") for i in load_contract(root / "skills-contract.json")}
    for r in rows:
        where = r["source"]
        if r["frontmatter_error"]:
            errors.append(f"{where}: {r['frontmatter_error']}")
            continue
        if not NAME_RE.match(r["name"]) or len(r["name"]) > 64:
            errors.append(f"{where}: name '{r['name']}' is not a valid Agent Skills name")
        if r["description_chars"] == 0 or r["description_chars"] > 1024:
            errors.append(f"{where}: description must be 1-1024 characters (has {r['description_chars']})")
        for a in r["agents_extra"]:
            if a not in KNOWN_AGENTS:
                errors.append(f"{where}: agents-extra names unknown agent '{a}' (known: {', '.join(sorted(KNOWN_AGENTS))})")
        if r["version"] and not SEMVER_RE.match(r["version"]):
            errors.append(f"{where}: version '{r['version']}' is not a version like 1.2.0")
        if r["last_verified"]:
            m = VERIFIED_RE.match(r["last_verified"])
            if not m:
                errors.append(f"{where}: last-verified must start 'YYYY-MM-DD <who>'")
            else:
                try:
                    age = (today - dt.date.fromisoformat(m.group(1))).days
                except ValueError:
                    errors.append(f"{where}: last-verified date is not a real date")
                else:
                    if age < 0:
                        errors.append(f"{where}: last-verified is in the future")
                    elif age > STALE_DAYS:
                        warnings.append(f"{where}: last verified {age} days ago (re-check)")
        if set(r["agents_extra"]) & UPLOAD_AGENTS:
            extra_keys = sorted(set(r["frontmatter_keys"]) - SPEC_KEYS)
            if extra_keys:
                errors.append(f"{where}: uploaded to {'/'.join(sorted(set(r['agents_extra']) & UPLOAD_AGENTS))} but has non-spec keys {extra_keys} (Claude.ai rejects them; move them under metadata)")
            if re.search(r"claude|anthropic", r["name"]):
                errors.append(f"{where}: Claude.ai/API reject names containing 'claude' or 'anthropic'")
        if r["source"] in contract_sources:
            for d in r["target_dirs"]:
                if d != r["name"]:
                    warnings.append(f"{where}: installed in folder '{d}' but named '{r['name']}' (Copilot and the spec need them equal)")
            if not r["owner_declared"]:
                warnings.append(f"{where}: synced skill has no metadata.owner")
            if not r["version"]:
                warnings.append(f"{where}: synced skill has no version")
            if not r["last_verified"]:
                warnings.append(f"{where}: synced skill has never been verified")
    # Two different canonical skills installed under the same folder name for the same agent clash.
    installed: dict[tuple[str, str], set[str]] = {}
    for item in load_contract(root / "skills-contract.json"):
        src = str(item.get("source", "")).replace("\\", "/")
        if not src.endswith("SKILL.md"):
            continue
        for t in item.get("targets", []):
            for agent in agents_for_target(t):
                installed.setdefault((agent, Path(t).parent.name), set()).add(src)
    for (agent, folder), srcs in sorted(installed.items()):
        if len(srcs) > 1:
            # Agent mapping for shared folders comes from vendor docs, so report, don't fail.
            warnings.append(f"possible clash: {agent} may load skill folder '{folder}' from {sorted(srcs)}")
    for src in sorted(contract_sources):
        if (root / src).resolve().is_relative_to((root / CANDIDATES_PATH).resolve()):
            errors.append("skills-contract.json: local skill candidates cannot be delivered")
        elif src.endswith("SKILL.md") and not (root / src).is_file():
            errors.append(f"skills-contract.json: source {src} does not exist")
    errors.extend(screen_repo_skills(root))
    return errors, warnings


# ---------------------------------------------------------------- harvest
def _agent_copy_matches(folder: Path, files: list[Path], canon_folder: Path) -> bool:
    """True when every file in the agent's copy exists, byte-identical, in the canonical folder.

    Files the agent copy lacks are fine (sync delivers only listed files); a file the agent
    added or changed, including a supporting script or reference, makes it a changed skill.
    """
    for p in files:
        rel = p.relative_to(folder)
        if any(part.startswith(".") for part in rel.parts):
            continue
        other = canon_folder / rel
        if not other.is_file() or other.read_bytes() != p.read_bytes():
            return False
    return True

def harvest(agent: str, src_dir: Path, since: dt.date | None, apply: bool, root: Path = ROOT) -> dict:
    """Find skills an agent wrote or changed; optionally stage screened copies for review."""
    if agent not in KNOWN_AGENTS:
        raise ValueError(f"unknown agent '{agent}'")
    src_dir = src_dir.expanduser().resolve()
    if not src_dir.is_dir():
        raise ValueError(f"not a folder: {src_dir}")
    canon = {r["name"]: r for r in build_ledger(root)}
    secret_patterns = _load_secret_patterns(root)
    patient_check = _patient_checker(root)
    report = {"agent": agent, "from": str(src_dir), "new": [], "changed": [], "same": 0,
              "held_back": [], "staged": [], "skipped": []}
    for skill_md in sorted(src_dir.rglob("SKILL.md")):
        if len(skill_md.relative_to(src_dir).parts) > 7:
            continue
        folder = skill_md.parent
        if any(part.startswith(".") for part in folder.relative_to(src_dir).parts):
            continue
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        fm, err = read_frontmatter(text)
        name = str(fm.get("name") or folder.name)
        if err or not NAME_RE.match(name):
            report["skipped"].append({"path": str(skill_md), "why": err or "invalid name"})
            continue
        files = [p for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink()]
        if not files:
            report["skipped"].append({"path": str(folder), "why": "no regular files (links are not followed)"})
            continue
        newest = max(dt.date.fromtimestamp(p.stat().st_mtime) for p in files)
        if since and newest < since:
            continue
        c = canon.get(name)
        if c and _agent_copy_matches(folder, files, root / Path(c["source"]).parent):
            report["same"] += 1
            continue
        kind = "changed" if c else "new"
        entry = {"name": name, "path": str(folder), "modified": newest.isoformat()}
        if len(files) > MAX_HARVEST_FILES or sum(p.stat().st_size for p in files) > MAX_HARVEST_BYTES:
            report["skipped"].append({"path": str(folder), "why": "over 100 files or 1 MiB"})
            continue
        findings = []
        for p in files:
            if p.suffix.lower() not in TEXT_SUFFIXES:
                findings.append(f"binary:{p.name}")
                continue
            for f in screen_text(p.read_text(encoding="utf-8", errors="replace"), secret_patterns, patient_check):
                findings.append(f"{f} in {p.relative_to(folder).as_posix()}")
        dest = root / CANDIDATES_PATH / agent / name
        if findings:
            held = {**entry, "findings": findings}
            if apply and dest.is_dir():
                shutil.rmtree(dest)  # an older staged copy must not look current
                held["removed_stale_candidate"] = True
            report["held_back"].append(held)
            continue
        report[kind].append(entry)
        if apply:
            if dest.exists():
                shutil.rmtree(dest)
            # Never follow links out of the agent's folder; skip hidden files.
            shutil.copytree(folder, dest, symlinks=False,
                            ignore=lambda d, names: [n for n in names
                                                     if n.startswith(".") or Path(d, n).is_symlink()])
            (dest / "HARVEST.json").write_text(json.dumps({
                "agent": agent, "kind": kind, "source_path": str(folder),
                "skill_md_sha256": sha256_bytes(skill_md.read_bytes()),
                "harvested": dt.date.today().isoformat(),
                "canonical": c["source"] if c else None,
            }, indent=2) + "\n", encoding="utf-8")
            report["staged"].append(dest.relative_to(root).as_posix())
    return report


# ---------------------------------------------------------------- stamp
def _set_meta(text: str, key: str, value: str) -> str:
    m = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.S)
    if not m:
        raise ValueError("no frontmatter")
    fm = m.group(1)
    line = f'  {key}: "{value}"'
    mm = re.search(r"^metadata:[ \t]*$", fm, re.M)
    if not mm:
        if re.search(r"^metadata:", fm, re.M):
            raise ValueError("metadata is not a block map; edit by hand")
        fm = fm + "\nmetadata:\n" + line
    else:
        start = mm.end()
        block_end = start
        for bm in re.finditer(r"\n([^\n]*)", fm[start:]):
            if bm.group(1).startswith((" ", "\t")) or not bm.group(1).strip():
                block_end = start + bm.end()
            else:
                break
        block = fm[start:block_end]
        kre = re.compile(rf"^  {re.escape(key)}:.*$", re.M)
        block = kre.sub(lambda _m: line, block, count=1) if kre.search(block) else block + "\n" + line
        fm = fm[:start] + block + fm[block_end:]
    return text[:m.start(1)] + fm + text[m.end(1):]


def stamp(name: str, verified: str | None, bump: str | None, owner: str | None,
          root: Path = ROOT, today: dt.date | None = None) -> Path:
    # `name` is a skill name or its canonical source path (several sources can share a name).
    rows = [r for r in build_ledger(root) if name in (r["name"], r["source"])]
    if len(rows) != 1:
        raise ValueError(f"expected one canonical skill for '{name}', found {len(rows)}; pass the source path")
    r = rows[0]
    path = root / r["source"]
    text = path.read_text(encoding="utf-8")
    if owner:
        text = _set_meta(text, "owner", owner)
    if bump:
        cur = r["version"] or "0.0.0"
        parts = [int(x) for x in (cur.split("-")[0].split("+")[0].split(".") + ["0", "0"])[:3]]
        i = {"major": 0, "minor": 1, "patch": 2}[bump]
        parts = parts[:i] + [parts[i] + 1] + [0] * (2 - i)
        text = _set_meta(text, "version", ".".join(map(str, parts)))
    if verified:
        if not re.match(r"^\S+: \S", verified):
            raise ValueError("--verified must look like 'who: how'")
        text = _set_meta(text, "last-verified", f"{(today or dt.date.today()).isoformat()} {verified}")
    fm, err = read_frontmatter(text)
    if err:
        raise ValueError(f"stamp would break the frontmatter: {err}")
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


# ---------------------------------------------------------------- scan
# Folders (relative to the user's home) where agents keep or write their own skills.
AGENT_SKILL_DIRS: list[tuple[str, str]] = [
    ("hermes-local", "AppData/Local/hermes/skills"),
    ("openclaw-pc", ".openclaw-windows-browser/skills"),
    ("openclaw-pc", ".openclaw-windows-browser/agents"),
    ("claude-code", ".claude/skills"),
    ("codex", ".codex/skills"),
    ("codex", ".agents/skills"),
    ("antigravity", ".gemini/config/skills"),
    ("grok", ".grok/skills"),
]


def scan(home: Path, days: int, root: Path = ROOT) -> dict:
    since = dt.date.today() - dt.timedelta(days=days)
    totals = {"new": 0, "changed": 0, "held_back": 0, "by_agent": {}, "missing_dirs": []}
    for agent, rel in AGENT_SKILL_DIRS:
        folder = home / rel
        if not folder.is_dir():
            totals["missing_dirs"].append(rel)
            continue
        rep = harvest(agent, folder, since, apply=False, root=root)
        n, c, h = len(rep["new"]), len(rep["changed"]), len(rep["held_back"])
        if n or c or h:
            a = totals["by_agent"].setdefault(agent, {"new": [], "changed": [], "held_back": []})
            a["new"] += [e["name"] for e in rep["new"]]
            a["changed"] += [e["name"] for e in rep["changed"]]
            a["held_back"] += [e["name"] for e in rep["held_back"]]
        totals["new"] += n
        totals["changed"] += c
        totals["held_back"] += h
    return totals


# ---------------------------------------------------------------- package
def package(name: str, out_dir: Path, root: Path = ROOT) -> Path:
    rows = [r for r in build_ledger(root) if r["name"] == name]
    if len(rows) != 1:
        raise ValueError(f"expected exactly one canonical skill named '{name}', found {len(rows)}")
    r = rows[0]
    if r["frontmatter_error"]:
        raise ValueError(f"frontmatter problem: {r['frontmatter_error']}")
    if not NAME_RE.match(r["name"]) or len(r["name"]) > 64 or r["name"] != Path(r["source"]).parent.name:
        raise ValueError("name must be a valid Agent Skills name matching its folder")
    if not 1 <= r["description_chars"] <= 1024:
        raise ValueError("description must be 1-1024 characters")
    extra_keys = sorted(set(r["frontmatter_keys"]) - SPEC_KEYS)
    if extra_keys:
        raise ValueError(f"non-spec frontmatter keys {extra_keys}; Claude.ai upload would reject them")
    if re.search(r"claude|anthropic", name):
        raise ValueError("Claude.ai/API reject names containing 'claude' or 'anthropic'")
    if r["metadata_kind"] not in ("dict", "none"):
        raise ValueError("metadata must be a map")
    folder = (root / r["source"]).parent
    problems = [p for p in screen_repo_skills(root) if f" {folder.relative_to(root).as_posix()}/" in p]
    if problems:
        raise ValueError("screening findings: " + "; ".join(problems))
    out_dir.mkdir(parents=True, exist_ok=True)
    zpath = out_dir / f"{name}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(folder.rglob("*")):
            parts = p.relative_to(folder).parts
            if p.is_file() and not p.is_symlink() and not any(x.startswith(".") for x in parts):
                z.write(p, f"{name}/{p.relative_to(folder).as_posix()}")
    return zpath


# ---------------------------------------------------------------- cli
def _print_table(rows: list[dict]) -> None:
    print(f"{'skill':32} {'owner':20} {'version':9} {'verified':11} agents")
    for r in sorted(rows, key=lambda r: r["name"]):
        agents = " ".join(r["agents_synced"] + [a + "*" for a in r["agents_extra"]]) or "-"
        verified = (r["last_verified"][:10] if r["last_verified"] else "never")
        print(f"{r['name'][:32]:32} {r['owner'][:20]:20} {(r['version'] or '-')[:9]:9} {verified:11} {agents}")
    print("(* = reached by manual upload or copy, not sync.sh)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_list = sub.add_parser("list"); p_list.add_argument("--json", action="store_true")
    p_check = sub.add_parser("check"); p_check.add_argument("--strict", action="store_true", help="warnings also fail")
    p_h = sub.add_parser("harvest")
    p_h.add_argument("--agent", required=True); p_h.add_argument("--from", dest="src", required=True)
    p_h.add_argument("--since"); p_h.add_argument("--apply", action="store_true")
    p_s = sub.add_parser("stamp"); p_s.add_argument("--name", required=True, help="skill name or skills/.../SKILL.md path")
    p_s.add_argument("--verified"); p_s.add_argument("--bump", choices=["patch", "minor", "major"]); p_s.add_argument("--owner")
    p_sc = sub.add_parser("scan"); p_sc.add_argument("--days", type=int, default=7)
    p_sc.add_argument("--home", default=str(Path.home())); p_sc.add_argument("--json", action="store_true")
    p_p = sub.add_parser("package"); p_p.add_argument("--name", required=True); p_p.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    if a.cmd == "list":
        rows = build_ledger()
        if a.json:
            print(json.dumps(rows, indent=2))
        else:
            _print_table(rows)
        return 0
    if a.cmd == "check":
        errors, warnings = check()
        for w in warnings:
            print("WARN  " + w)
        for e in errors:
            print("ERROR " + e)
        print(f"skill ledger: {len(build_ledger())} skills, {len(errors)} errors, {len(warnings)} warnings")
        return 1 if errors or (a.strict and warnings) else 0
    if a.cmd == "harvest":
        since = dt.date.fromisoformat(a.since) if a.since else None
        rep = harvest(a.agent, Path(a.src), since, a.apply)
        print(json.dumps(rep, indent=2))
        return 0
    if a.cmd == "stamp":
        print(stamp(a.name, a.verified, a.bump, a.owner))
        return 0
    if a.cmd == "scan":
        t = scan(Path(a.home), a.days)
        if a.json:
            print(json.dumps(t, indent=2))
        else:
            who = "; ".join(f"{k}: {len(v['new'])} new, {len(v['changed'])} changed, {len(v['held_back'])} held back"
                            for k, v in sorted(t["by_agent"].items()))
            print(f"agent-written skills in the last {a.days} days: {t['new']} new, {t['changed']} changed, "
                  f"{t['held_back']} held back" + (f" ({who})" if who else ""))
        return 0
    if a.cmd == "package":
        print(package(a.name, Path(a.out)))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
