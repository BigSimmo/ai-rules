#!/usr/bin/env python3
"""Hermes change journal (READ-ONLY on the Hermes tree). Python 3.12 stdlib only.

Shows what changed, when (Perth time), source and agent, from: checkpoints /
state-snapshots / backups, docs/run/ledger.md, git logs of listed repos, and a
hash index of a watch-list. Only the index file is written (to state_dir,
never inside the live hermes tree by default).
"""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

PERTH = timezone(timedelta(hours=8))  # Australia/Perth, no DST
UNKNOWN = "unknown/outside edit"
LEGACY_SIZE_ONLY_BYTES = 5_000_000
SECRET_PAT = re.compile(r"(auth\.json|^\.env|mcp-token|vault|secret|credential|token|\.pem$|\.key$|id_rsa)", re.I)
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv"}
DEFAULT_WATCH = ["config.yaml", "SOUL.md", "AGENTS.md", "skills", "scripts", "hooks", "plugins"]


def is_secret(name):
    return bool(SECRET_PAT.search(name))


def fmt(ts):
    return datetime.fromtimestamp(ts, PERTH).strftime("%Y-%m-%d %H:%M:%S")


def parse_since(s):
    if not s:
        return None
    m = re.fullmatch(r"(\d+)\s*([smhd])", s.strip())
    if m:
        unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[m[2]]
        return datetime.now(PERTH).timestamp() - int(m[1]) * unit
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, f).replace(tzinfo=PERTH).timestamp()
        except ValueError:
            pass
    sys.exit("bad --since (use 30m, 2h, 1d or 'YYYY-MM-DD [HH:MM]')")


def load_config(path):
    cfg = {"hermes_home": os.path.join(os.environ.get("LOCALAPPDATA", ""), "hermes"),
           "watch": DEFAULT_WATCH, "repos": [], "state_dir": None}
    if path:
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    if not cfg["state_dir"]:
        cfg["state_dir"] = os.path.join(tempfile.gettempdir(), "hermes-change-journal")
    return cfg


def excluded(path):
    name = os.path.basename(os.path.normpath(path))
    return (name in SKIP_DIRS or is_secret(name) or os.path.islink(path)
            or (hasattr(os.path, "isjunction") and os.path.isjunction(path)))


def watch_path(home, name):
    # Apply the same exclusions to explicitly selected parents and old index rows.
    path = os.path.abspath(home)
    if os.path.isabs(name):
        try:
            name = os.path.relpath(name, path)
        except ValueError:  # different drive
            return None
    for part in name.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == ".." or ":" in part:
            return None
        path = os.path.join(path, part)
        if excluded(path):
            return None
    return path


def iter_files(root):
    if excluded(root):
        return
    if os.path.isfile(root):
        yield root
        return
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if not excluded(os.path.join(d, x))]
        for fn in files:
            path = os.path.join(d, fn)
            if not excluded(path) and os.path.isfile(path):
                yield path


def file_sig(p):
    st = os.stat(p)
    digest = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(256 * 1024), b""):
            digest.update(chunk)
    return {"h": digest.hexdigest()[:16], "m": st.st_mtime}


def legacy_unchanged(old_sig, new_sig, path):
    # Older indexes kept a size-only signature for files over 5 MB. Accept it once
    # when size and mtime still match, so the upgrade to full hashing does not
    # report every large file as an outside edit.
    if not isinstance(old_sig, dict) or not isinstance(new_sig, dict):
        return False
    h = old_sig.get("h")
    m = old_sig.get("m")
    nm = new_sig.get("m")
    if (not isinstance(h, str) or not h.startswith("size:")
            or isinstance(m, bool) or not isinstance(m, (int, float))
            or isinstance(nm, bool) or m != nm):
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return (stat.S_ISREG(st.st_mode) and st.st_size > LEGACY_SIZE_ONLY_BYTES
            and h == "size:%d" % st.st_size)


def scan(cfg):
    home, out = cfg["hermes_home"], {}
    for w in cfg["watch"]:
        root = watch_path(home, w)
        if root is None:
            continue
        for p in iter_files(root):
            try:
                out[os.path.relpath(p, home).replace("\\", "/")] = file_sig(p)
            except OSError:
                pass
    return out


def read_ledger(home):
    p = os.path.join(home, "docs", "run", "ledger.md")
    if not os.path.isfile(p):
        return []
    with open(p, encoding="utf-8", errors="replace") as f:
        text = f.read()
    fallback = datetime.fromtimestamp(os.stat(p).st_mtime, PERTH)
    m = re.search(r"(\d{1,2} [A-Z][a-z]{2} \d{4})", text)
    try:
        day = datetime.strptime(m[1], "%d %b %Y") if m else fallback
    except ValueError:
        day = fallback
    rows = []
    for line in text.splitlines():
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(c) >= 5 and re.fullmatch(r"\d{1,2}:\d{2}", c[1]):
            hh, mm = map(int, c[1].split(":"))
            ts = datetime(day.year, day.month, day.day, hh, mm, tzinfo=PERTH).timestamp()
            rows.append({"id": c[0], "ts": ts, "lane": c[2], "job": c[3], "change": c[4]})
    return rows


def ledger_agent(rows, rel, ts):
    path = os.path.normcase(rel).replace("\\", "/")
    mention = re.compile(r"(?:^|[\s(\[])(?:\./)?" + re.escape(path) + r"(?=$|[\s),;\]]|[.:](?:\s|$))")
    quoted = re.compile(r"""(["`]|(?<!\w)')(.+?)\1""")
    best = None
    for r in rows:
        ch = os.path.normcase(r["change"]).replace("\\", "/")
        if not (r["ts"] <= ts + 60 and ts - r["ts"] < 86400):
            continue
        # Keep whole quoted names only. A masked span must not create a word
        # boundary where a path fragment was touching its neighbour.
        masked = quoted.sub(lambda m: path if m[2].removeprefix("./") == path else "\0", ch)
        if mention.search(masked):
            if best is None or r["ts"] > best["ts"]:
                best = r
    return "%s (%s)" % (best["lane"], best["id"]) if best else None


def store_events(home):
    ev = []
    for sub, src in (("checkpoints", "checkpoint"), ("state-snapshots", "snapshot"), ("backups", "backup")):
        d = os.path.join(home, sub)
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if is_secret(name):
                continue
            p = os.path.join(d, name)
            agent = "hermes (system)"
            if os.path.isdir(p):
                for mf in ("meta.json", "manifest.json", "metadata.json"):
                    mp = os.path.join(p, mf)
                    if os.path.isfile(mp):
                        try:
                            with open(mp, encoding="utf-8") as f:
                                j = json.load(f)
                            agent = str(j.get("agent") or j.get("author") or j.get("lane") or agent)
                        except (OSError, ValueError):
                            pass
                        break
            try:
                ev.append({"ts": os.stat(p).st_mtime, "what": "%s created: %s/%s" % (src, sub, name),
                           "source": src, "agent": agent})
            except OSError:
                pass
    return ev


def git_events(repos, since_ts):
    ev = []
    for r in repos:
        if not os.path.isdir(r):
            continue
        cmd = ["git", "-C", r, "log", "--no-color", "--pretty=format:%ct\x1f%an\x1f%s"]
        if since_ts:
            cmd.append("--since=%d" % int(since_ts))
        else:
            cmd += ["-n", "50"]
        try:
            o = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        name = os.path.basename(r.rstrip("/\\"))
        for ln in o.splitlines():
            p = ln.split("\x1f")
            if len(p) == 3:
                ev.append({"ts": float(p[0]), "what": "commit: " + p[2][:80],
                           "source": "git:" + name, "agent": p[1]})
    return ev


def run(args):
    cfg = load_config(args.config)
    home = cfg["hermes_home"]
    since = parse_since(args.since)
    now = datetime.now(PERTH).timestamp()
    os.makedirs(cfg["state_dir"], exist_ok=True)
    idx_path = os.path.join(cfg["state_dir"], "index.json")
    old = None
    baseline = True
    try:
        with open(idx_path, encoding="utf-8") as f:
            old = json.load(f)
    except FileNotFoundError:
        if os.path.lexists(idx_path):
            sys.exit("invalid index %s (broken link; remove or restore it to rebuild)" % idx_path)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        sys.exit("invalid index %s (%s; fix, restore, or remove it to rebuild)" % (idx_path, exc))
    else:
        if not isinstance(old, dict):
            kind = "null" if old is None else type(old).__name__
            sys.exit("invalid index %s (expected JSON object, got %s; fix, restore, or remove it to rebuild)"
                     % (idx_path, kind))
        baseline = False
    cur = scan(cfg)
    ledger = read_ledger(home)
    ev = store_events(home) + git_events(cfg["repos"], since)
    for r in ledger:
        ev.append({"ts": r["ts"], "what": "ledger: " + r["change"][:90], "source": "ledger",
                   "agent": r["lane"]})
    changed = set()
    if not baseline:
        for rel, s in cur.items():
            o = old.get(rel)
            if not isinstance(o, dict) or (o.get("h") != s["h"]
                                           and not legacy_unchanged(o, s, os.path.join(home, rel))):
                changed.add(rel)
                kind = "new file" if o is None else "modified"
                ev.append({"ts": s["m"], "what": "%s: %s" % (kind, rel), "source": "file-watch",
                           "agent": ledger_agent(ledger, rel, s["m"]) or UNKNOWN})
        for rel in old:
            if rel not in cur and watch_path(home, rel) is not None:
                ev.append({"ts": now, "what": "deleted: " + rel, "source": "file-watch",
                           "agent": ledger_agent(ledger, rel, now) or UNKNOWN})
    if since:
        for rel, s in cur.items():
            if rel not in changed and s["m"] >= since:
                ev.append({"ts": s["m"], "what": "mtime in window: " + rel, "source": "file-watch",
                           "agent": ledger_agent(ledger, rel, s["m"]) or UNKNOWN})
        ev = [e for e in ev if e["ts"] >= since]
    elif args.watch_once or not args.all:
        # default / --watch-once: only what changed since the last look
        ev = [e for e in ev if e["source"] == "file-watch"]
    ev.sort(key=lambda e: e["ts"])
    if not args.no_save:
        with open(idx_path, "w", encoding="utf-8") as f:
            json.dump(cur, f)
    for e in ev:
        e["time"] = fmt(e["ts"])
    if args.json:
        print(json.dumps({"baseline_created": baseline, "events": ev}, indent=1))
    else:
        if baseline:
            print("(baseline index created with %d files; changes show from the next run)" % len(cur))
        print("%-19s | %-12s | %-26s | what" % ("time (Perth)", "source", "agent"))
        for e in ev:
            print("%-19s | %-12s | %-26s | %s" % (e["time"], e["source"][:12], e["agent"][:26], e["what"]))
        if not ev:
            print("(nothing to show)")
    return ev


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", help="JSON config: hermes_home, watch[], repos[], state_dir")
    ap.add_argument("--since", help="30m, 2h, 1d or 'YYYY-MM-DD [HH:MM]' (Perth)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--watch-once", action="store_true", help="one scan: changes since last look, update index")
    ap.add_argument("--all", action="store_true", help="without --since, also show ledger/git/checkpoint rows")
    ap.add_argument("--no-save", action="store_true", help="do not update the index")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    main()
