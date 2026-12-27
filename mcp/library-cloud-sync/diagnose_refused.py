"""PC-only, read-only: why did the patient filter hold back clinical documents, and would section-level screening
or redaction let them through? Prints COUNTS ONLY (rule names, numbers). Never prints text, titles or ids.

Usage: py -3.12 diagnose_refused.py [--root <clinical root>] [--tsv <last-run-skipped.tsv>]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import patient_filter  # noqa: E402
sys.path.insert(0, str(HERE))
import library_cloud_sync as lcs  # noqa: E402

TIERS = ("store_send", getattr(patient_filter, "PATIENT_WRITE_TIER", "paperclip_write"))


def reasons(text: str) -> list[str]:
    out: list[str] = []
    for t in TIERS:
        r = patient_filter.check_patient_data(text or "", tier=t)
        if r.get("degraded"):
            raise SystemExit("patient filter degraded")
        out += [f"{t}:{x}" for x in r.get("reasons", [])]
    return out


def redact(text: str) -> str:
    return lcs.redact_text(text)  # exactly what the sync does in "redact" mode


def main() -> int:
    ap = argparse.ArgumentParser()
    la = Path(os.environ.get("LOCALAPPDATA", ".")) / "library-cloud-sync"
    ap.add_argument("--root", type=Path, default=Path(os.path.expandvars(
        r"%USERPROFILE%\.gemini\antigravity\scratch\clinical-ocr-pipeline\output_clinical_library_unified")))
    ap.add_argument("--tsv", type=Path, default=la / "last-run-skipped.tsv")
    a = ap.parse_args()
    ids = {}
    for line in a.tsv.read_text(encoding="utf-8").splitlines():
        reason, _, did = line.partition("\t")
        if reason.startswith("patient_filter_"):
            ids[Path(did).name] = reason
    con = sqlite3.connect((a.root / "guidelines_catalog.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    docs = {str(d): (t or "", o or "") for d, t, o in con.execute("SELECT doc_id, title, organisation FROM documents")}
    matched = [d for d in ids if d in docs]
    doc_reasons = collections.Counter()
    meta_reasons = collections.Counter()
    org = collections.Counter()
    secs_total = secs_bad = secs_bad_after_redact = chars_total = chars_bad = 0
    docs_all_bad = docs_partly_bad = docs_whole_only = docs_clean_after_redact = docs_clean_after_drop = 0
    bad_share = collections.Counter()
    after_redact_rules = collections.Counter()
    title_only_reasons = collections.Counter()
    id_only_reasons = collections.Counter()
    want = set(matched)
    grouped: dict[str, list[str]] = collections.defaultdict(list)
    # The same order the sync sends, so a long book's joined text here is the text that would go up.
    con.create_function("section_order", 1, lcs.section_order, deterministic=True)
    ccols = {r[1] for r in con.execute("PRAGMA table_info(chunks_meta)")}
    paged = {"doc_id", "parent_id", "page_numbers"} <= ccols
    raw_sections: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for did, pid, text in con.execute(
        "SELECT doc_id, parent_id, parent_section_text FROM parent_sections ORDER BY doc_id, section_order(parent_id)"
    ):
        if str(did) in want:
            raw_sections[str(did)].append((str(pid or ""), text or ""))
    opens_by_doc: dict[str, dict[str, int]] = collections.defaultdict(dict)
    if paged:
        import re as _re
        for did, pid, pages in con.execute("SELECT DISTINCT doc_id, parent_id, page_numbers FROM chunks_meta"):
            did_s = str(did)
            if did_s not in want:
                continue
            nums = [int(n) for n in _re.findall(r"\d+", str(pages or ""))]
            if nums:
                pid_s = str(pid or "")
                cur = opens_by_doc[did_s].get(pid_s, nums[0])
                opens_by_doc[did_s][pid_s] = min(cur, *nums)
    for did_s, secs_list in raw_sections.items():
        ordered = lcs.in_page_order(secs_list, opens_by_doc.get(did_s, {})) if paged else secs_list
        grouped[did_s] = [text for _, text in ordered]
    for did in matched:
        title, organisation = docs[did]
        org[organisation[:40] or "none"] += 1
        for r in set(reasons(f"{title}\n{did}")):
            meta_reasons[r] += 1
        for r in set(reasons(title)):
            title_only_reasons[r] += 1
        for r in set(reasons(did)):
            id_only_reasons[r] += 1
        secs = grouped.get(did, [])
        full = "\n\n".join(secs)
        for r in set(reasons(full)):
            doc_reasons[r] += 1
        bad = [s for s in secs if reasons(s)]
        secs_total += len(secs); secs_bad += len(bad)
        chars_total += len(full); chars_bad += sum(len(s) for s in bad)
        if not bad:
            docs_whole_only += 1  # only the joined text or the title trips the filter
        elif len(bad) == len(secs):
            docs_all_bad += 1
        else:
            docs_partly_bad += 1
        share = 0 if not secs else int(100 * len(bad) / len(secs))
        bad_share["0%" if share == 0 else "<10%" if share < 10 else "10-49%" if share < 50 else "50%+"] += 1
        still = sum(1 for s in bad if reasons(redact(s)))
        secs_bad_after_redact += still
        kept = [s for s in secs if not reasons(s)]
        if kept and not reasons("\n\n".join(kept)) and not reasons(f"{title}\n{did}"):
            docs_clean_after_drop += 1
        red = redact(full)
        rtitle = redact(title)
        # As the sync now screens the clinical catalogue: id alone, title, text, title + text.
        left = set(reasons(red)) | set(reasons(did)) | set(reasons(rtitle)) | set(reasons(f"{rtitle}\n\n{red}"))
        if not left:
            docs_clean_after_redact += 1
        for r in left:
            after_redact_rules[r] += 1
    print(json.dumps({
        "refused_in_tsv": len(ids), "matched_in_catalogue": len(matched),
        "docs_by_rule_text": doc_reasons.most_common(), "docs_by_rule_title_plus_id": meta_reasons.most_common(),
        "docs_by_rule_title_only": title_only_reasons.most_common(), "docs_by_rule_id_only": id_only_reasons.most_common(),
        "docs_by_organisation": org.most_common(15),
        "sections_total": secs_total, "sections_flagged": secs_bad,
        "sections_still_flagged_after_redaction": secs_bad_after_redact,
        "chars_total": chars_total, "chars_in_flagged_sections": chars_bad,
        "docs_flagged_share_of_sections": dict(bad_share),
        "docs_every_section_flagged": docs_all_bad, "docs_some_sections_flagged": docs_partly_bad,
        "docs_no_single_section_flagged": docs_whole_only,
        "docs_pass_if_flagged_sections_dropped": docs_clean_after_drop,
        "docs_pass_if_flagged_spans_redacted": docs_clean_after_redact,
        "rules_still_flagging_after_redaction": after_redact_rules.most_common(),
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
