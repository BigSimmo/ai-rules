#!/usr/bin/env python3
"""Daily area result for the alignment check (lane C's contract, plan v9 6.21 to 6.23). Lane H.

Runs the documentation link check over doc-link-targets.txt, counts hand-written documents past their
review-by date (doc-map.py), and writes two small files (nothing else):
  <estate>\\alignment\\areas\\doc_links.json   {"state","line","updated_at","source"}
  <estate>\\docs\\review-digest.md             ONE digest of documents past due
Read-only otherwise. Exit 0 green, 1 amber, 2 red.
red = a dead reference; amber = stale wording or documents past review-by; green otherwise.

Run: python alignment-doc-links.py [--dry-run]
Environment (for tests): AI_RULES = folder holding the checker files (default: this folder),
ESTATE = the agent-estate folder (default C:\\Users\\joshs\\Backups\\claude-work\\agent-estate),
DOC_MAP_ROOTS = an alternative roots file for doc-map.py.
"""
import csv, datetime, json, os, subprocess, sys, tempfile
from pathlib import Path

RULES = Path(os.environ.get("AI_RULES", str(Path(__file__).parent)))
EST = Path(os.environ.get("ESTATE", r"C:\Users\joshs\Backups\claude-work\agent-estate"))
AREA_DIR = Path(os.environ.get("ALIGNMENT_AREA_DIR", str(EST / "alignment" / "areas")))
AREA = AREA_DIR / "doc_links.json"
DIGEST = EST / "docs" / "review-digest.md"
dry = "--dry-run" in sys.argv
fast = "--fast" in sys.argv


def run(args):
    r = subprocess.run([sys.executable, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    return r.returncode, r.stdout, r.stderr


def main():
    checker = RULES / "check-doc-links.py"
    if not checker.exists():
        return finish("amber", "link checker not found in the rules folder", [])
    base = [str(checker), "--list", str(RULES / "doc-link-targets.txt")]
    allow = ["--allow", str(RULES / "doc-link-allow.txt")] if (RULES / "doc-link-allow.txt").exists() else []
    stale_args = ["--stale", str(RULES / "stale-wording.txt")] if (RULES / "stale-wording.txt").exists() else []
    code, out, err = run(base + allow + stale_args + ["--onedrive", "--status", "--json"])
    try:
        res = json.loads(out)
    except Exception:
        return finish("red", "link checker did not return a result", [])
    dead = [r for r in res if not r["kind"].startswith("warn-")]
    stale = [r for r in res if r["kind"] == "warn-stale-wording"]
    warns = [r for r in res if r["kind"].startswith("warn-") and r["kind"] != "warn-stale-wording"]
    overdue = []
    mapfail = False
    fast_note = ""
    mapper = RULES / "doc-map.py"
    if fast:
        # Preserve prior full-scan review-by results instead of letting --fast clear an overdue warning.
        prior_fresh = False
        prior_overdue_count = 0
        if AREA.is_file():
            try:
                prev = json.loads(AREA.read_text(encoding="utf-8"))
                prev_dt = datetime.datetime.fromisoformat(str(prev.get("updated_at", "")))
                if (datetime.datetime.now() - prev_dt) <= datetime.timedelta(hours=26):
                    prev_line = str(prev.get("line", ""))
                    if "review-by check did not run" in prev_line:
                        mapfail = True
                    else:
                        prior_fresh = True
                        if "past review-by" in prev_line:
                            prior_overdue_count = 1
                            if DIGEST.is_file():
                                d_lines = [ln for ln in DIGEST.read_text(encoding="utf-8", errors="replace").splitlines() if ln.startswith("- ")]
                                if d_lines:
                                    prior_overdue_count = len(d_lines)
            except Exception:
                mapfail = True
        if not prior_fresh and not mapfail:
            mapfail = True
            fast_note = "review-by check skipped in --fast mode (no fresh full scan)"
        elif prior_overdue_count:
            fast_note = f"{prior_overdue_count} document(s) past review-by (from last full scan)"
    elif mapper.exists():
        tmp = Path(tempfile.gettempdir()) / f"doc-map-alignment-{os.getpid()}.csv"
        margs = [str(mapper), str(tmp)]
        if os.environ.get("DOC_MAP_ROOTS"):
            margs += ["--roots", os.environ["DOC_MAP_ROOTS"]]
        try:
            c2, o2, e2 = run(margs)
            if c2 == 0 and tmp.exists():
                with open(tmp, encoding="utf-8", newline="") as fh:
                    for row in csv.DictReader(fh):
                        if "review overdue" in row["problems"]:
                            overdue.append((row["path"], row["review_by"], row["owner"]))
            else:
                mapfail = True
        except Exception:
            mapfail = True
        finally:
            tmp.unlink(missing_ok=True)
    else:
        mapfail = True
    parts = []
    if dead:
        parts.append(f"{len(dead)} dead reference(s), first {Path(dead[0]['doc']).name}:{dead[0]['line']}")
    if stale:
        parts.append(f"{len(stale)} stale wording line(s)")
    if overdue:
        parts.append(f"{len(overdue)} document(s) past review-by")
    if fast_note:
        parts.append(fast_note)
    if mapfail and not fast_note:
        parts.append("review-by check did not run")
    if warns:
        parts.append(f"{len(warns)} status-claim warning(s)")
    state = "red" if dead else ("amber" if (stale or overdue or mapfail or fast_note) else "green")
    line = "; ".join(parts) if parts else "all key documents resolve; no document past its review-by date"
    return finish(state, line, overdue)


def finish(state, line, overdue):
    now = datetime.datetime.now().isoformat(timespec="seconds")
    obj = {"state": state, "line": line[:158], "updated_at": now, "source": "check-doc-links.py + doc-map.py (lane H)"}
    digest = ""
    if overdue:
        digest = "# Documents past their review-by date (%s)\n\nOne message, not one alert each. Re-read each, then touch its date or retire it.\n\n" % now[:10]
        digest += "\n".join(f"- {p}  (due {d}; owner {o})" for p, d, o in sorted(overdue, key=lambda x: x[1])) + "\n"
    if dry:
        print(json.dumps(obj, indent=1))
        print(digest)
    else:
        AREA.parent.mkdir(parents=True, exist_ok=True)
        AREA.write_text(json.dumps(obj), encoding="utf-8", newline="\n")
        if not fast:
            DIGEST.parent.mkdir(parents=True, exist_ok=True)
            DIGEST.write_text(digest or "# Documents past their review-by date\n\nNone (%s).\n" % now[:10], encoding="utf-8", newline="\n")
        print(state, "-", obj["line"])
    return {"green": 0, "amber": 1, "red": 2}[state]


if __name__ == "__main__":
    sys.exit(main())
