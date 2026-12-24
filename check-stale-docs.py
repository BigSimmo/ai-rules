#!/usr/bin/env python3
"""[R46] Draft-only stale-doc checker. Reads docs and REPORTS lines that look out of date; it never edits anything.
Usage: python check-stale-docs.py [folder ...]   (default: this folder)   [--days 60]
Flags: (1) phrases listed in stale-wording.txt ("phrase => replacement"); (2) dated claims ("as of 3 Oct 2026") older
than --days; (3) "TODO/pending/unverified" markers older than --days by file modification time.
Exit 0 always: this is a draft report for a human or agent to action, not a gate."""
import argparse, datetime, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser(); ap.add_argument("folders", nargs="*", default=[HERE]); ap.add_argument("--days", type=int, default=60)
a = ap.parse_args()
today = datetime.date.today()
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
phrases = []
try:
    for l in open(os.path.join(HERE, "stale-wording.txt"), encoding="utf-8"):
        if "=>" in l and not l.lstrip().startswith("#"):
            p, r = l.split("=>", 1); phrases.append((p.strip().lower(), r.strip()))
except OSError: pass
asof = re.compile(r"\b(?:as of|checked|verified|updated|last reviewed)\s+(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(20\d\d)", re.I)
marker = re.compile(r"\b(TODO|pending|unverified|not yet verified)\b", re.I)
findings = []
for root_dir in a.folders:
    for root, dirs, files in os.walk(root_dir):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "archive", "third-party", "fixtures", ".worktrees", ".claude"}]
        for fn in files:
            if not fn.endswith(".md"): continue
            path = os.path.join(root, fn)
            age = (datetime.datetime.now() - datetime.datetime.fromtimestamp(os.path.getmtime(path))).days
            try: text = open(path, encoding="utf-8").read().splitlines()
            except (OSError, UnicodeDecodeError): continue
            for i, line in enumerate(text, 1):
                low = line.lower()
                for p, r in phrases:
                    if p and p in low: findings.append((path, i, f"replaced wording '{p}' -> '{r}'"))
                m = asof.search(line)
                if m and m.group(2).lower() in MONTHS:
                    d = datetime.date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
                    if (today - d).days > a.days: findings.append((path, i, f"dated claim is {(today - d).days} days old"))
                if age > a.days and marker.search(line): findings.append((path, i, f"'{marker.search(line).group(1)}' marker in a file untouched for {age} days"))
for p, i, why in findings[:300]: print(f"{p}:{i}: {why}")
print(f"\n{len(findings)} possible stale item(s){' (first 300 shown)' if len(findings) > 300 else ''}. Draft only; nothing was changed.")
