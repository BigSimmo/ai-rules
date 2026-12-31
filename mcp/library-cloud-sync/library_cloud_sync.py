#!/usr/bin/env python3
"""Cloud copy of Josh's document library: patient-filtered Markdown -> Cloudflare AI Search (built-in storage).

Asked for by Josh on 13 Dec 2026 ("Documents only", "use the most effective system") so library search keeps
working when the PC is asleep. The josh-mcp-gateway tool `library_search` reads the AI Search instance this
script fills; the gateway also falls back to it when a PC library search cannot reach the PC.

HARD LINES (fail closed; a doubt means the document stays on the PC):
- Patient documents never leave the PC: hard-excluded folders (Health WA\\Patient documents, Clinical-OCR-*,
  Outlook-Legacy, DoH OneDrive, mail stores) are never read, and any document the shared store/send patient
  filter (patient_filter.py) blocks, in its text, title or path, is skipped WHOLE. The one exception is the clinical
  catalogue with "patient_match": "off" (Josh, 14 Dec 2026 11:32 AWST: "For RAG documents. NO masking and no filters
  applied. However... Please ensure you only accept RAG documents which are all stored in the correct location/folder
  in google drive"). There Josh controls what goes up by folder: "off" is refused unless "require_source_under"
  names the Drive folder, and each document goes only if its original file exists inside that folder (real path,
  after links and junctions); an unreachable folder stops the run. BUCKET_3 and secrets are still refused.
  ("redact", PR 380, is kept in code but unused after the 14 Dec spot-check.)
- Decision 2A admission (19 Dec 2026): every upload goes through may_publish(record, route, grant), whatever the
  folder rule or patient_match say. public route = one positively labelled tier-1 bucket and phi_flags integer 0;
  private route = tier 1 or 2, phi_flags integer 0 and an explicit current grant (config "cloud_grants"). Tier 3, a
  missing/ambiguous bucket, missing/null/non-integer/non-zero phi_flags and an unknown route are refused. The
  route comes from the explicit config key "route" (resolve_route; the instance name is only a cross-check); apply() re-checks each candidate at the upload sink.
- WA Health mail is never included: attachments that carry a WA Health address or marker are skipped.
- Documents carrying secrets (keys, tokens, private keys) are skipped.
- Nothing from a document (text, title, file name) is ever printed or logged off the PC. Console output is counts
  only; a PC-only report with paths goes to the state folder.
- Default is a dry run. --apply is needed to upload, and uploads stop at --max-tokens (cost cap).
- A run that would delete more than 20% of what is already in the cloud copy stops (a Drive that is offline
  looks like "everything was deleted"), unless --allow-mass-delete.

Uses the `cf` CLI already signed in on the PC (same as edge-platform/scripts/sync-public-rag-to-r2.py).
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import html
import itertools
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from xml.etree import ElementTree

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import patient_filter  # noqa: E402  (shared ai-rules filter, fails closed to its embedded spec)

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "sources.json"
DEFAULT_STATE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / "library-cloud-sync"
DEFAULT_INSTANCE = "josh-private-library"
VALID_SOURCES = {"library", "attachments", "clinical_library"}

TEXT_EXT = {".md", ".txt", ".csv", ".json"}
HTML_EXT = {".html", ".htm"}
OFFICE_EXT = {".docx", ".pptx"}
PDF_EXT = {".pdf"}
SUPPORTED_EXT = TEXT_EXT | HTML_EXT | OFFICE_EXT | PDF_EXT

MAX_SOURCE_BYTES = 60 * 1024 * 1024      # don't even open bigger files
MAX_MARKDOWN_BYTES = 9 * 1024 * 1024     # AI Search plain-text limit is 10 MiB
MIN_TEXT_CHARS = 200                     # less than this from a PDF means a scan; scans are not OCR'd here
MASS_DELETE_FRACTION = 0.20
BYTES_PER_TOKEN = 3.0                    # cautious: real English prose is ~4 bytes/token, so this over-estimates
USD_PER_MILLION_TOKENS = 0.75            # AI Search base ingestion beyond the 5M free tokens a month (Dec 2026)
FREE_TOKENS_PER_MONTH = 5_000_000

# Folders that are never read, whatever the config says. Matched case-insensitively against each path segment
# or the whole path.
HARD_EXCLUDED_SEGMENTS = [
    "*patient*", "clinical-ocr-*", "outlook-legacy", "healthwa-patient*", "referral*", "clinic letter*",
    "discharge summar*", "letters", "correspondence", "progress notes", "case notes", "mse*",
    "onedrive - department of health*", "onedrive - wa health*", "onedrive - health*", "$recycle.bin",
    ".git", "node_modules", "backups", "estate backups",
]
HARD_EXCLUDED_FILE_GLOBS = [
    "*.pst", "*.ost", "*.msg", "*.eml", "*.env", ".env*", "*.key", "*.pem", "*.p12", "*.pfx", "*.sqlite", "*.db",
    "*.kdbx", "*.ocbackup", "state.db", "cookies*", "login data*",
]

# Attachments come from mail. WA Health mail is never included, so any attachment that carries a WA Health
# address or one of these markers stays on the PC.
WA_HEALTH_MARKERS = re.compile(
    r"@(?:[\w-]+\.)*health\.wa\.gov\.au\b|\bwa[_ -]?health\b|\bhealth[_ ]?wa\b|\bPSOLIS\b|\bWebPAS\b|"
    r"\b(?:East|South|North) Metropolitan Health Service\b|\bWA Country Health Service\b|"
    r"\bChild and Adolescent Health Service\b|\b(?:EMHS|SMHS|NMHS|WACHS|CAHS|CAMHS)\b|"
    r"\b(?:Royal Perth|Fiona Stanley|Sir Charles Gairdner|Graylands|Fremantle|Joondalup|King Edward Memorial|"
    r"Perth Children['’]?s|Bentley|Armadale) Hospital\b",
    re.IGNORECASE,
)

SCRIPT_VERSION = "2026-12-14.5"  # unchanged on purpose: bumping it re-screens and re-uploads every item (review A3)
# 21 Dec 2026 write-mode hold: no --apply writes or deletes unless the caller explicitly passes --release-write-hold.
WRITE_MODE_HOLD_ACTIVE = True
MAX_OFFICE_UNCOMPRESSED = 100 * 1024 * 1024

SECRET_MARKERS = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}\b|"
    r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b|\bxox[abpr]-[A-Za-z0-9-]{10,}\b|\bpcp_[A-Za-z0-9_-]{20,}\b|"
    r"\bops_[A-Za-z0-9_-]{40,}\b|\bmcpsk_[A-Za-z0-9_-]{16,}\b|\bAIza[0-9A-Za-z_-]{30,}\b",
)


class FailClosed(RuntimeError):
    """Stops the whole run: something about the setup means filtering cannot be trusted."""


class NoExtractor(ValueError):
    """No PDF text extractor installed: the PDF is skipped (stays on the PC), the run goes on."""


@dataclass
class Candidate:
    source: str
    origin: str                  # path relative to the source root, for the result's "original path"
    path: Path
    title: str
    root_id: str = ""
    markdown: str = ""
    md_sha: str = ""
    key: str = ""
    shown_origin: str = ""       # what the cloud copy shows as the original (a masked catalogue id); "" = origin
    admission: dict[str, Any] | None = None   # privacy record may_publish() judges at upload time (None = refused)
    meta: dict[str, str] = field(default_factory=dict)   # extra cloud metadata: the single `screening` field
    refresh: bool = False        # unchanged content re-sent only to add metadata (--refresh-metadata)
    content_sha: str = ""        # hash of the cloud copy WITHOUT its "Synced:" stamp: changes only when what is sent changes
    unchanged_text: bool = False  # re-screened under new rules, same text and same label as the cloud copy: no re-upload
    label_changed: bool = False  # privacy label changed while text hash may be unchanged: must not skip as unchanged


@dataclass
class Report:
    seen: int = 0
    included: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    skipped_paths: list[tuple[str, str]] = field(default_factory=list)   # PC-only report
    unchanged: int = 0
    to_upload: int = 0
    to_delete: int = 0
    uploaded: int = 0
    deleted: int = 0
    upload_errors: int = 0
    tokens_to_upload: int = 0
    missing_roots: list[str] = field(default_factory=list)
    refused_keys: set[str] = field(default_factory=set)        # previously uploaded, now refused by screening
    label_refused_keys: set[str] = field(default_factory=set)  # previously uploaded, now refused by bucket/phi_flags/folder rule
    owner_holds: int = 0                                       # owner-approved items no longer listed: held, not deleted
    label_deletes_held: int = 0                                # label-refused deletes NOT done (no --allow-label-deletes)
    label_deletes_pending: int = 0                             # how many label-refused items a delete run would remove
    approvals: dict[str, dict[str, str]] = field(default_factory=dict)  # doc_id -> {route: date} owner-approved exceptions
    refused_origins: set[str] = field(default_factory=set)     # catalogue ids refused by B3 / missing or bad phi_flags / exclusion / folder: removed at once
    guarded_origins: set[str] = field(default_factory=set)     # catalogue ids refused by missing/non-zero phi_flags, allowed_buckets or the folder rule: removed only under the 20% per-root guard
    guarded_keys: set[str] = field(default_factory=set)
    guarded_pending: int = 0                                   # how many guarded hard-refusal deletes a run would do
    held_origins: set[str] = field(default_factory=set)        # catalogue ids refused only by the new tier tightening (B2 on public): held
    josh_hold_origins: set[str] = field(default_factory=set)   # catalogue ids josh holds as they are (hold_doc_ids_file): never uploaded, never deleted
    josh_hold_keys: set[str] = field(default_factory=set)
    label_conflicts_resolved: int = 0                          # documents whose labels disagreed: the more private label was used
    label_changes_detected: int = 0                            # already-synced docs whose label changed (even when text hash is unchanged)
    held_label_changes: int = 0                                # held docs whose label is now refused or changed: flagged, NOT deleted
    held_label_change_reasons: dict[str, int] = field(default_factory=dict)
    generation: str = ""                                       # clinical catalogue generation folder used this run ("" = the root itself)
    warnings: list[str] = field(default_factory=list)
    refreshed: int = 0                                         # unchanged items re-sent this run to add metadata
    refresh_left: int = 0
    deletes_suppressed: int = 0                                # deletes not done because the route is unknown or there is no current grant
    label_sources: list[str] = field(default_factory=list)     # where clinical privacy labels were read from
    redacted: int = 0                                          # documents sent with flagged spans masked
    admissions: dict[str, dict[str, Any]] = field(default_factory=dict)  # catalogue id -> admission record
    label_shas: dict[str, str] = field(default_factory=dict)   # catalogue id -> type-preserving privacy label hash
    admission_refused: int = 0                                 # candidates stopped by may_publish at the upload sink
    rescreen_updates: dict[str, dict[str, Any]] = field(default_factory=dict)  # key -> record fields to refresh in place (new rules passed, nothing to send)
    rescreened_in_place: int = 0                               # documents re-screened under new rules with the same outcome: record updated, not re-sent

    def skip(self, reason: str, path: Path) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1
        self.skipped_paths.append((reason, str(path)))

    def include(self, source: str) -> None:
        self.included[source] = self.included.get(source, 0) + 1


# --------------------------------------------------------------------------------------------- selection

def _segment_excluded(path: Path) -> bool:
    parts = [p.lower() for p in path.parts]
    for seg in parts:
        for pat in HARD_EXCLUDED_SEGMENTS:
            if fnmatch.fnmatch(seg, pat):
                return True
    return False


def _file_excluded(path: Path) -> bool:
    name = path.name.lower()
    return any(fnmatch.fnmatch(name, g) for g in HARD_EXCLUDED_FILE_GLOBS)


def _is_link(p: Path) -> bool:
    """True for a symlink or junction, and for anything whose link status can't be read (fail closed)."""
    q = _io(p)
    try:
        os.lstat(q)  # pathlib's is_symlink() hides errors; a path we can't lstat is treated as a link
        if q.is_symlink() or bool(getattr(q, "is_junction", lambda: False)()):
            return True
    except OSError:
        return True
    try:
        os.readlink(q)  # also catches junctions on Pythons without Path.is_junction (before 3.12)
        return True
    except (OSError, ValueError):
        return False


def iter_source_files(root: Path, excludes: list[str]) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        rel = d.relative_to(root)
        if _segment_excluded(rel) or any(fnmatch.fnmatch(str(rel).replace("\\", "/").lower(), e.lower()) for e in excludes):
            dirnames[:] = []
            continue
        # prune excluded children early
        dirnames[:] = [n for n in dirnames if not _segment_excluded(Path(n)) and not _is_link(d / n)]
        for fn in filenames:
            p = d / fn
            if _is_link(p):
                continue  # never follow a link: it could point into a patient or other excluded folder
            out.append(p)
    out.sort()
    return out


def _pick_all(cols: list[str], names: list[str]) -> list[str]:
    want = {n.lower() for n in names}
    return [c for c in cols if c.lower() in want]


def _pick(cols: list[str], names: list[str]) -> str | None:
    low = {c.lower(): c for c in cols}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


BUCKET_NAMES = ["privacy_bucket", "bucket"]
DEFAULT_LABEL_FILES = [{"path": "http_manifest_cache.json", "records": "scan_index"},
                       {"path": "diffs/manifest_prev.json", "records": "documents"}]
PHI_NAMES = ["phi_flags", "phi_flag", "phi_count"]
# Label files the pipeline writes only at the catalogue root (beside generations\), never into a generation folder.
ROOT_ONLY_LABEL_FILES = ("diffs/manifest_prev.json",)


def _phi_zero(v: Any) -> bool:
    """Lenient reader helper kept for its existing test; admission uses the strict integer check in may_publish."""
    try:
        return v is not None and not isinstance(v, bool) and str(v).strip() != "" and float(v) == 0.0
    except (TypeError, ValueError, OverflowError):
        return False


ROUTES = ("public", "private")
_TIER = re.compile(r"^BUCKET_([123])(?:_|$)")


def route_for_instance(instance: str) -> str | None:
    """The route an AI Search instance serves. Anything not clearly public or private is None, which is refused."""
    n = (instance or "").lower()
    if "private" in n and "public" not in n:
        return "private"
    if "public" in n and "private" not in n:
        return "public"
    return None


def resolve_route(config: dict[str, Any], instance: str) -> tuple[str | None, list[str]]:
    """The route comes from an explicit config key: config["instances"][instance]["route"], else config["route"], each
    "public" or "private". Absent or invalid means None (everything refused). The instance name is only a cross-check:
    a name that points the other way refuses, and a name hint with no config key is a warning, never a route."""
    warnings: list[str] = []
    inst = (config.get("instances") or {}).get(instance) if isinstance(config.get("instances"), dict) else None
    explicit = (inst or {}).get("route") if isinstance(inst, dict) else None
    if explicit is None:
        explicit = config.get("route")
    hint = route_for_instance(instance)
    if explicit not in ROUTES:
        if hint:
            warnings.append(f"instance name suggests {hint} but no explicit config route is set: route unknown, nothing sent")
        return None, warnings
    if hint and hint != explicit:
        warnings.append(f"config route {explicit} contradicts the instance name ({hint}): route refused")
        return None, warnings
    return explicit, warnings


def current_grant(config: dict[str, Any], route: str | None, today: dt.date | None = None) -> bool:
    """True only for an explicit, dated, unexpired grant for this route in config["cloud_grants"][route]."""
    g = (config.get("cloud_grants") or {}).get(route) if route in ROUTES else None
    if not isinstance(g, dict):
        return False
    today = today or dt.date.today()
    try:
        if dt.date.fromisoformat(str(g.get("granted_on"))) > today:
            return False
        if g.get("expires_on") not in (None, "") and dt.date.fromisoformat(str(g["expires_on"])) < today:
            return False
    except ValueError:
        return False
    return True


def may_publish(record: Any, route: Any, current_grant: Any, approvals: Any = None) -> tuple[bool, str]:
    """The one admission rule every upload goes through (Decision 2A). Returns (allowed, reason).

    Independent of folder membership and of patient_match (which only picks the text-level patient filter).
    - catalogue record {"buckets": [...], "phi_flags": value or [values]}:
        public  -> exactly one bucket label, tier 1, every phi_flags value an integer 0
        private -> exactly one bucket label, tier 1 or 2, every phi_flags value an integer 0, and current_grant True
      Tier 3, a missing/empty/ambiguous/unrecognised bucket, a missing/null/non-integer ("0", 0.0, True)/non-zero
      phi_flags value, and any route other than public/private are refused.
    - owner-approved exception (josh, 19 Dec 2026): a private-route tier 1/2 record whose phi_flags are integers with at least
      one non-zero, and whose record["doc_id"] is listed for "private" with a date in `approvals` ({doc_id: {route: date}}),
      is admitted with reason "owner_approved". Never public, never tier 3, never missing/null/non-integer phi_flags.
    - folder record {"kind": "folder"}: documents with no tier labels; REFUSED on ALL routes (including private),
      so switching a folder source back on cannot bring unlabelled documents into the cloud copy.
    """
    if route not in ROUTES:
        return False, "route_unknown"
    if not isinstance(record, dict):
        return False, "record_invalid"
    if record.get("kind") == "folder":
        return False, "unlabelled_not_public" if route != "private" else "unlabelled_folder_refused"
    b = record.get("buckets")
    labels = {b.strip()} if isinstance(b, str) else {str(x).strip() for x in b if x is not None} if isinstance(b, (list, tuple, set, frozenset)) else set()
    if len(labels) != 1 or "" in labels:
        return False, "catalogue_bucket_not_allowed:" + ("ambiguous" if len(labels) > 1 and "" not in labels else "none")
    (label,) = labels
    m = _TIER.match(label.upper())
    tier = int(m.group(1)) if m else None
    if tier is None or tier == 3 or (route == "public" and tier != 1) or tier not in (1, 2):
        return False, "catalogue_bucket_not_allowed:" + (f"BUCKET_{tier}" if tier else label[:40])
    ph = record.get("phi_flags")
    ph = list(ph) if isinstance(ph, (list, tuple, set, frozenset)) else [ph]
    ints = bool(ph) and all(isinstance(v, int) and not isinstance(v, bool) for v in ph)
    if not ints:
        return False, "catalogue_phi_flags_not_zero_or_missing"
    if any(v != 0 for v in ph):
        did = record.get("doc_id")
        dated = isinstance(approvals, dict) and isinstance(did, str) and did and \
            isinstance(approvals.get(did), dict) and bool(approvals[did].get("private"))
        if route != "private" or not dated:
            return False, "catalogue_phi_flags_not_zero_or_missing"
        if current_grant is not True:
            return False, "no_current_grant"
        return True, "owner_approved"
    if route == "private" and current_grant is not True:
        return False, "no_current_grant"
    return True, "ok"


SCREENING_FIELD = "screening"


def encode_screening(record: Any) -> str:
    """The ONE custom metadata field (AI Search allows 5 custom fields; title, source, origin, synced_at use 4) that carries
    all admission data to the gateway, as colon-separated text:
      clinical item  "c:<B1|B2>:<phi_flags>"            e.g. "c:B1:0"
      owner-approved "c:<B1|B2>:<phi_flags>:owner"      e.g. "c:B1:3:owner"
      folder item    "f:pf"   (non-clinical folder source, passed the patient filter; private route only)
    Empty string = unlabelled (the gateway treats the item as legacy)."""
    if isinstance(record, dict) and record.get("kind") == "folder":
        return "f:pf"
    if not isinstance(record, dict):
        return ""
    labels = [str(x) for x in (record.get("buckets") or [])]
    m = _TIER.match(labels[0].upper()) if len(labels) == 1 else None
    ph = [v for v in (record.get("phi_flags") or []) if isinstance(v, int) and not isinstance(v, bool)]
    if not m or not ph:
        return ""
    out = f"c:B{m.group(1)}:{max(ph, key=abs)}"
    return out + ":owner" if record.get("owner_approved") is True else out


def admission_metadata(record: Any) -> dict[str, str]:
    """Custom metadata uploaded with an item so the gateway can decide at serve time: the single `screening` field
    (see encode_screening). Empty for anything unlabelled."""
    enc = encode_screening(record)
    return {SCREENING_FIELD: enc} if enc else {}


def rag_store_labels(root: Path, src: dict[str, Any], con: Any, dcols: list[str], d_id: str | None,
                     fallback_root: Path | None = None):
    """Privacy labels per document, from every place the clinical RAG keeps them.

    Sources, each used when present: the catalogue's documents table, the router (guidelines_router.json, one entry
    per document), the pipeline's scan manifests (label_files, default http_manifest_cache.json scan_index and
    diffs/manifest_prev.json documents) and the chunk store (guidelines_chunks.parquet, one row per chunk). A document's labels are the union
    of all of them, so one BUCKET_3 chunk, or one non-zero phi_flags anywhere, refuses the whole document.
    A root-only label file (ROOT_ONLY_LABEL_FILES) is looked up in `root` (the generation folder) first, then in
    `fallback_root` (the catalogue root). Returns ({doc_id: (set of buckets, list of phi values)}, [names of the sources read]).
    If the chunk store exists it MUST be read (pyarrow needed): this fails closed rather than skip it.
    """
    labels: dict[str, tuple[set[str], list[Any]]] = {}
    used: list[str] = []

    def add(did: Any, bucket: Any, phi: Any, has_phi: bool) -> None:
        if did is None:
            return
        b, ph = labels.setdefault(str(did), (set(), []))
        b.add(str(bucket or "").strip())
        if has_phi:
            ph.append(phi)

    bucket_names_low = {n.lower() for n in BUCKET_NAMES}
    phi_names_low = {n.lower() for n in PHI_NAMES}

    d_buckets, d_phis = _pick_all(dcols, BUCKET_NAMES), _pick_all(dcols, PHI_NAMES)
    if d_id and (d_buckets or d_phis):
        sel_cols = [d_id, *d_buckets, *d_phis]
        sel = f"SELECT {', '.join(sel_cols)} FROM documents"
        nb = len(d_buckets)
        for row in con.execute(sel):
            did = row[0]
            if did is None:
                continue
            b_vals = row[1:1 + nb]
            p_vals = row[1 + nb:]
            b, ph = labels.setdefault(str(did), (set(), []))
            for bv in b_vals:
                b.add(str(bv or "").strip())
            for pv in p_vals:
                ph.append(pv)
        used.append("catalogue")

    router = root / src.get("router", "guidelines_router.json")
    if _io(router).is_file():
        data = json.loads(_io(router).read_text(encoding="utf-8"))
        docs = data.get("documents", []) if isinstance(data, dict) else data if isinstance(data, list) else []
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            bks = [k for k in doc if k.lower() in bucket_names_low]
            pks = [k for k in doc if k.lower() in phi_names_low]
            did = doc.get("doc_id")
            if did is None or not (bks or pks):
                continue
            b, ph = labels.setdefault(str(did), (set(), []))
            for bk in bks:
                b.add(str(doc.get(bk) or "").strip())
            for pk in pks:
                ph.append(doc.get(pk))
        used.append("router")

    # Per-document scan manifests written by the clinical pipeline (the same records the RAG's HTTP guard checks).
    # A record flagged bad, with phi hits, or not cloud-eligible counts as a non-zero phi_flags.
    for lf in src.get("label_files", DEFAULT_LABEL_FILES):
        path = root / lf["path"]
        if (not _io(path).is_file() and fallback_root is not None and lf["path"] in ROOT_ONLY_LABEL_FILES
                and _io(fallback_root / lf["path"]).is_file()):
            path = fallback_root / lf["path"]
        if not _io(path).is_file():
            continue
        data = json.loads(_io(path).read_text(encoding="utf-8"))
        recs = data.get(lf["records"]) if isinstance(data, dict) else None
        if not isinstance(recs, dict):
            raise FailClosed(f"Label file {lf['path']} has no '{lf['records']}' map")
        for key, rec in recs.items():
            if not isinstance(rec, dict):
                continue
            did = rec.get("doc_id", key)
            if did is None or str(did) != str(key):
                add(key, "", None, True)  # mismatched record: refuse both ids it names
                if did is not None:
                    add(did, "", None, True)
                continue
            bks = [k for k in rec if k.lower() in bucket_names_low]
            pks = [k for k in rec if k.lower() in phi_names_low]
            b, ph = labels.setdefault(str(did), (set(), []))
            for bk in bks:
                b.add(str(rec.get(bk) or "").strip())
            if rec.get("bad") or rec.get("has_phi_hits") or rec.get("cloud_eligible") is False:
                ph.append(1)
            if pks:
                for pk in pks:
                    ph.append(rec.get(pk))
            elif not (rec.get("bad") or rec.get("has_phi_hits") or rec.get("cloud_eligible") is False):
                ph.append(None)
        used.append(lf["path"])

    chunks = root / src.get("chunks", "guidelines_chunks.parquet")
    if _io(chunks).is_file():
        try:
            import pyarrow.parquet as pq  # type: ignore
        except ImportError:
            raise FailClosed("Clinical chunk store needs pyarrow to check privacy labels: pip install pyarrow")
        pf = pq.ParquetFile(str(_io(chunks)))
        names = list(pf.schema_arrow.names)
        c_id = _pick(names, ["doc_id", "document_id"])
        c_buckets, c_phis = _pick_all(names, BUCKET_NAMES), _pick_all(names, PHI_NAMES)
        if not c_id or not (c_buckets or c_phis):
            raise FailClosed("Clinical chunk store layout not recognised. columns: " + ", ".join(names))
        want = [c_id, *c_buckets, *c_phis]
        for batch in pf.iter_batches(columns=want, batch_size=65536):
            cols = batch.to_pydict()
            ids = cols[c_id]
            b_cols = [cols[c] for c in c_buckets]
            p_cols = [cols[c] for c in c_phis]
            for i, did in enumerate(ids):
                if did is None:
                    continue
                b, ph = labels.setdefault(str(did), (set(), []))
                for bc in b_cols:
                    b.add(str(bc[i] or "").strip())
                for pc in p_cols:
                    ph.append(pc[i])
        used.append("chunks")
    return labels, used


SOURCE_PATH_COLUMNS = ["source_path", "source_file_path", "file_path", "original_path", "pdf_path", "filepath",
                       "path", "source_file", "relative_path", "rel_path", "filename", "file_name"]


def _real(p: Path) -> Path:
    """Real location: symlinks and Windows junctions resolved (os.path.realpath does both on Python 3.8+)."""
    return Path(os.path.realpath(_io(p)))


def _norm(p: Path) -> str:
    s = os.path.normcase(str(p))
    for pre in ("\\\\?\\unc\\", "\\\\?\\"):
        if s.startswith(pre):
            s = ("\\\\" if "unc" in pre else "") + s[len(pre):]
    return s.rstrip("\\/")


def _inside(child: Path, folder: Path) -> bool:
    c, f = _norm(child), _norm(folder)
    try:
        return os.path.commonpath([c, f]) == f
    except ValueError:  # different drives
        return False


def load_excluded_doc_ids(src: dict[str, Any]) -> set[str]:
    """Doc ids Josh keeps out (e.g. the flagged screenshot guide), one per line, from a PC-only file so no id is in the
    repo. Lines starting with # are notes. If the source names the file and it can't be read, the run stops."""
    f = src.get("exclude_doc_ids_file")
    if not f:
        return set()
    fp = Path(os.path.expandvars(str(f)))
    try:
        lines = _io(fp).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        raise FailClosed("Exclusion list for the clinical source can't be read (exclude_doc_ids_file)")
    return {ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")}


def load_hold_doc_ids(src: dict[str, Any]) -> set[str]:
    """Doc ids josh holds exactly as they are in the cloud copy (josh, 20 Dec 2026 16:49 AWST: leave the 63 re-labelled
    BUCKET_3 items for now). One per line from a PC-only file; # lines are notes. A held id is neither uploaded nor deleted,
    whatever its labels say, until josh takes it off the list. If the source names the file and it can't be read, the run stops."""
    f = src.get("hold_doc_ids_file")
    if not f:
        return set()
    fp = Path(os.path.expandvars(str(f)))
    try:
        lines = _io(fp).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        raise FailClosed("Hold list for the clinical source can't be read (hold_doc_ids_file)")
    ids = {ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")}
    if not ids:  # a truncated or half-synced file must not silently release the held items to deletion
        raise FailClosed("Hold list for the clinical source is empty (hold_doc_ids_file); remove the setting if nothing is held")
    return ids


# <UTC time>_<hash>, optionally followed by a "-<suffix>" for a repaired build (e.g. ..._14835b0fce9d-textrepair-20261220).
GENERATION_NAME = re.compile(r"^\d{8}T\d{6}Z_[0-9A-Fa-f]+(?:-[A-Za-z0-9][A-Za-z0-9._-]*)?$")
GENERATION_POINTER = "current_generation.json"
# The pointer is written by the release gate (never by hand). The live file (checked on the PC 20 Dec 2026) is an object
# with string keys generation_id, index_generation_id, corpus_dir, switched_at_utc, previous_generation_id,
# previous_corpus_dir, note; corpus_dir holds the full path of the live folder (e.g. the -textrepair one). corpus_dir is
# read first, then generation_id, then older/other shapes. A bare JSON string also works. Only the final path component
# is used. previous_* keys are never read.
GENERATION_POINTER_KEYS = ("corpus_dir", "generation_id", "generation", "current_generation", "version", "name", "dir",
                           "folder", "path", "version_dir")


def _pointer_generation_name(root: Path) -> str | None:
    """The folder name <root>/current_generation.json points to, or None if the pointer file doesn't exist.
    A pointer that exists but can't be read or names nothing usable stops the run (never guess past it)."""
    f = root / GENERATION_POINTER
    fi = _io(f)
    if not (fi.exists() or fi.is_symlink()):
        return None
    if not fi.is_file():
        raise FailClosed(f"{GENERATION_POINTER} exists but is not a readable file; nothing read")
    try:
        data = json.loads(_io(f).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise FailClosed(f"{GENERATION_POINTER} exists but can't be read as JSON; nothing read")
    val = data if isinstance(data, str) else None
    if isinstance(data, dict):
        val = next((data[k] for k in GENERATION_POINTER_KEYS if isinstance(data.get(k), str) and data[k].strip()), None)
    if not isinstance(val, str) or not val.strip():
        raise FailClosed(f"{GENERATION_POINTER} doesn't name a generation folder; nothing read")
    name = re.split(r"[\\/]", val.strip().rstrip("\\/"))[-1]
    if name in ("", ".", "..") or ":" in name:
        raise FailClosed(f"{GENERATION_POINTER} names an unusable folder; nothing read")
    return name


def latest_generation(root: Path, src: dict[str, Any]) -> Path | None:
    """The clinical pipeline writes each rebuild to <root>/<latest_generation_dir>/<UTC timestamp>_<hash>/ (since 18 Dec 2026).
    Returns the newest such folder that holds the catalogue, or None when the source has no "latest_generation_dir" or the
    catalogue is still at the root. Every clinical file (catalogue, router, manifests, chunks, Drive cache) is then read from
    that one folder, so new and old labels are never mixed. Item ids stay tied to the configured root."""
    sub = src.get("latest_generation_dir")
    if not sub:
        return None
    store = src.get("store", "guidelines_catalog.sqlite")
    gdir = root / str(sub)
    gens = []
    pointed = _pointer_generation_name(root)
    if pointed is not None:
        # The release-gated pointer is the source of truth (the live search server follows it). Fail closed if it is stale.
        pd = gdir / pointed
        if not (_io(pd).is_dir() and _io(pd / store).is_file()):
            raise FailClosed(f"{GENERATION_POINTER} names generation {pointed!r}, which has no folder with a catalogue under "
                             f"{sub!r}; nothing read")
        gens = [pd]
    elif _io(gdir).is_dir():
        gens = sorted((d for d in _io(gdir).iterdir()
                       if d.is_dir() and GENERATION_NAME.match(d.name) and (d / store).is_file()), key=lambda d: d.name)
    if not gens:
        if src.get("generation_fallback_to_root") is True:
            return None
        raise FailClosed("No clinical generation folder with a catalogue found (latest_generation_dir); nothing read from the old root")
    gen = gens[-1]
    # Every label file the root still has must also be in the generation, or the run would silently lose a screening source.
    names = [src.get("router", "guidelines_router.json"), src.get("chunks", "guidelines_chunks.parquet")]
    names += [lf["path"] for lf in src.get("label_files", DEFAULT_LABEL_FILES)]
    missing = [n for n in names if _io(root / n).is_file() and not _io(gen / n).is_file() and n not in ROOT_ONLY_LABEL_FILES]
    if missing:
        raise FailClosed("Newest clinical generation lacks label files the root has: " + ", ".join(missing))
    return gen


FREE_MONTHLY_TOKENS = 5_000_000
# Absolute ceiling for any cap set by flag or env, and since 25 Dec 2026 the default for both caps (so up to this much a
# month): the owner's spend limit (A$55, about US$36) at roughly US$0.75 per
# million tokens beyond the free 5M allows about 48M billable tokens, i.e. about 53M in total. 52M (about US$35.25,
# about A$53.6) keeps a margin. The full repaired-library upload measured 48.0M tokens (dry run, 20 Dec 2026).
# A cap above this is refused, never silently clamped.
HARD_OWNER_TOKEN_CEILING = 52_000_000
# Josh, 25 Dec 2026: "I want to use credits or payment as well in Cloudflare if needed". So by default a run carries on
# into paid usage, up to the owner ceiling above, instead of stopping at the free 5M. Set the env vars below (or the
# flags) to a lower number to cap it again; the free allowance is FREE_MONTHLY_TOKENS.
DEFAULT_TOKEN_CAP = HARD_OWNER_TOKEN_CEILING
# One-off higher monthly ceilings Josh has approved, by Perth month. The default stays the ordinary ceiling: a run must
# ask for more with --monthly-token-cap, and in any other month the ordinary ceiling applies. --max-tokens is unchanged.
# 2026-12: re-sending the library with its section headings. 90M in all is about US$63.75 for the month.
ONE_OFF_MONTHLY_CEILINGS = {"2026-12": 90_000_000}


def monthly_ceiling(now: dt.datetime | None = None) -> int:
    return ONE_OFF_MONTHLY_CEILINGS.get(perth_month(now), HARD_OWNER_TOKEN_CEILING)


def env_token_cap(var: str, default: int = DEFAULT_TOKEN_CAP) -> int:
    """Default for --max-tokens / --monthly-token-cap: the environment variable `var` if set, else `default` (the owner ceiling)."""
    raw = os.environ.get(var, "").strip().replace("_", "").replace(",", "")
    if not raw:
        return default
    try:
        v = int(raw)
    except ValueError:
        raise FailClosed(f"{var} must be a whole number of tokens")
    if v <= 0:
        raise FailClosed(f"{var} must be positive")
    return v


PERTH = dt.timezone(dt.timedelta(hours=8))  # Australia/Perth has no daylight saving; avoids needing tzdata on Windows


def perth_month(now: dt.datetime | None = None) -> str:
    return (now or dt.datetime.now(dt.timezone.utc)).astimezone(PERTH).strftime("%Y-%m")


def month_tokens_used(state: dict[str, Any], now: dt.datetime | None = None) -> int:
    v = state.get("tokens_by_month", {}).get(perth_month(now), 0)
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


DEFAULT_APPROVALS_FILE = DEFAULT_STATE_DIR / "owner-approved-doc-ids.txt"


def load_owner_approvals(src: dict[str, Any] | None = None, today: dt.date | None = None) -> dict[str, dict[str, str]]:
    """Owner-approved exceptions for the PRIVATE cloud copy, from a PC-only file (no ids in the repo).

    One line per document: `<doc_id>\t<approved_by>\t<date>\t<route>`. Lines starting with # and blank lines are notes. Every
    other line must parse: four TAB-separated non-empty fields, an ISO date that is not in the future, and route exactly
    `private` (nothing is ever approved for the public route). A line that does not parse STOPS the run (FailClosed), as does a
    file with no valid entry (the hand-typed file is likely to carry a typo, and treating it as "no exceptions" would delete the
    approved documents). A missing or unreadable file also stops the run. Only the source setting
    `"owner_approvals_optional": true` allows a missing or empty file (no exceptions); it never excuses a malformed line.
    Returns {doc_id: {route: date}}.
    """
    f = (src or {}).get("owner_approved_doc_ids_file") or str(DEFAULT_APPROVALS_FILE)
    optional = (src or {}).get("owner_approvals_optional") is True
    try:
        lines = _io(Path(os.path.expandvars(str(f)))).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        if optional:
            return {}
        raise FailClosed(f"Owner-approved exception list can't be read ({Path(os.path.expandvars(str(f))).name} at the configured "
                         "owner_approved_doc_ids_file path); the run stops so the approved "
                         "documents are not deleted. Create the file, or set owner_approvals_optional: true on the clinical source")
    today = today or dt.date.today()
    out: dict[str, dict[str, str]] = {}
    for n, ln in enumerate(lines, 1):
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        parts = [x.strip() for x in ln.split("\t")]
        problem = None
        if len(parts) != 4 or not all(parts):
            problem = "needs four TAB-separated fields: doc_id, approved_by, date, route"
        elif parts[3] != "private":
            problem = "route must be exactly 'private'"
        else:
            try:
                if dt.date.fromisoformat(parts[2]) > today:
                    problem = "date is in the future"
            except ValueError:
                problem = "date is not an ISO date (YYYY-MM-DD)"
        if problem:
            raise FailClosed(f"Owner-approved exception list line {n} is not valid ({problem}); the run stops so approved documents "
                             "are not deleted. Fix the file (the line text is not shown)")
        out.setdefault(parts[0], {})["private"] = parts[2]
    if not out and not optional:
        raise FailClosed("Owner-approved exception list has no valid entry; the run stops so approved documents are not deleted. "
                         "Fix the file, or set owner_approvals_optional: true on the clinical source if there are none")
    return out


def _load_path_map(root: Path, spec: dict[str, Any]) -> dict[str, str]:
    """doc_id -> path from a JSON catalogue (e.g. drive_catalog_cache.json). Accepts a list of records, a dict keyed
    by doc_id, or a dict holding the list under "records_key". Field names default to doc_id/id and rel_path/path."""
    f = Path(os.path.expandvars(str(spec.get("file", ""))))
    if not f.is_absolute():
        f = root / f
    try:
        data = json.loads(_io(f).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise FailClosed("Drive path catalogue for the folder rule can't be read")
    id_fields = [spec["id_field"]] if spec.get("id_field") else ["doc_id", "id", "document_id"]
    path_fields = [spec["path_field"]] if spec.get("path_field") else ["rel_path", "relative_path", "path", "drive_path"]
    if isinstance(data, dict) and spec.get("records_key"):
        data = data.get(spec["records_key"])
    elif isinstance(data, dict) and not any(isinstance(v, dict) and any(k in v for k in path_fields) for v in data.values()):
        lists = [v for v in data.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if len(lists) == 1:
            data = lists[0]
    out: dict[str, str] = {}

    def pick(rec: dict[str, Any], names: list[str]) -> Any:
        return next((rec[n] for n in names if rec.get(n) not in (None, "")), None)

    if isinstance(data, dict):
        for k, rec in data.items():
            if isinstance(rec, dict):
                did, sp = pick(rec, id_fields) or k, pick(rec, path_fields)
                if sp is not None:
                    out[str(did)] = str(sp)
                    if str(did) != str(k):  # a record whose key and doc_id disagree proves nothing: refuse both
                        out[str(k)] = out[str(did)] = ""
    elif isinstance(data, list):
        for rec in data:
            if isinstance(rec, dict):
                did, sp = pick(rec, id_fields), pick(rec, path_fields)
                if did is not None and sp is not None:
                    d = str(did)
                    out[d] = "" if d in out and out[d] != str(sp) else str(sp)  # conflicting duplicates: refuse
    if not out:
        raise FailClosed("Drive path catalogue for the folder rule has no doc_id/path records (check its field names)")
    return out


def source_folder_check(root: Path, src: dict[str, Any], con: Any, dcols: list[str], d_id: str, report: Report):
    """Josh's folder rule (14 Dec 2026): a clinical document goes only if its file or document folder is inside the
    folder(s) in "require_source_under" and exists there now. Returns None when the source has no such rule, else a
    doc_id -> bool check. Paths come from "source_path_map" (a JSON catalogue, e.g. drive_catalog_cache.json) or a
    catalogue column ("source_path_column", or the usual names). Relative paths are read against "source_path_base"
    (default: the first allowed folder). Fails closed if a folder or the path source can't be read.
    Nothing about a document is printed."""
    folders = src.get("require_source_under") or []
    if isinstance(folders, str):
        folders = [folders]
    if not folders:
        if src.get("patient_match") == "off":
            raise FailClosed('patient_match "off" needs "require_source_under" (Josh\'s Drive folder rule)')
        return None
    allowed = []
    for f in folders:
        fp = Path(os.path.expandvars(str(f)))
        if not fp.is_absolute() or not _io(fp).is_dir():
            raise FailClosed("Allowed source folder can't be reached (is Google Drive running?)")
        allowed.append(_real(fp))
    if src.get("source_path_map"):
        paths = _load_path_map(root, src["source_path_map"])
    else:
        col = src.get("source_path_column") or _pick(dcols, SOURCE_PATH_COLUMNS)
        if not col or col not in dcols:
            raise FailClosed("Clinical catalogue has no file path column to check the Drive folder rule. documents "
                             "columns: " + ", ".join(dcols) + ' (set "source_path_map" or "source_path_column")')
        paths = {str(did): "" if sp is None else str(sp)
                 for did, sp in con.execute(f"SELECT {d_id}, {col} FROM documents")}
    base = Path(os.path.expandvars(str(src.get("source_path_base") or folders[0])))

    def check(did: str) -> bool:
        raw = paths.get(did, "").strip()
        if not raw:
            report.skip("source_path_missing", Path(did))
            return False
        p = Path(raw.replace("\\", os.sep).replace("/", os.sep)) if not Path(raw).is_absolute() else Path(raw)
        if not p.is_absolute():
            p = base / p
        try:
            real = _real(p)
            exists = _io(real).exists()
        except OSError:
            real, exists = p, False
        if not any(_inside(real, a) for a in allowed) or any(_norm(real) == _norm(a) for a in allowed):
            report.skip("source_outside_allowed_folder", Path(did))
            return False
        if not exists:
            report.skip("source_file_not_in_folder_now", Path(did))
            return False
        return True
    return check


def resolve_label_conflict(buckets: set[str]) -> tuple[set[str], bool]:
    """Several labels for one document: keep only the most restrictive (higher BUCKET_n = more private), never a lower one.
    Resolved only when every label is a recognised BUCKET_1/2/3 label; a blank or unknown label (missing, mismatched record,
    garbage) stays as it is so may_publish refuses the document. Returns (labels, whether a conflict was resolved)."""
    if len(buckets) < 2 or "" in buckets:
        return buckets, False
    tiers = {}
    for b in buckets:
        m = _TIER.match(b.upper())
        if not m:
            return buckets, False
        tiers[b] = int(m.group(1))
    top = max(tiers.values())
    return {sorted(b for b, t in tiers.items() if t == top)[0]}, True


def compute_label_sha(record: dict[str, Any]) -> str:
    """Type-preserving hash of a document's privacy label (no title or text) for change detection."""
    buckets = sorted(str(b) for b in (record.get("buckets") or []))
    ph_raw = record.get("phi_flags")
    ph_list = list(ph_raw) if isinstance(ph_raw, (list, tuple, set, frozenset)) else [ph_raw]
    phis = sorted({(type(v).__name__, repr(v)) for v in ph_list})
    payload = {"buckets": buckets, "phi_flags": [list(x) for x in phis], "owner_approved": record.get("owner_approved") is True}
    return hashlib.sha256(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _has_bucket_3(buckets: set[str]) -> bool:
    return any((m := _TIER.match(b.strip().upper())) and m.group(1) == "3" for b in buckets)


def _stored_label_differs(prev_entries: list[dict[str, Any]], want_meta: dict[str, str], cur_label_sha: str) -> bool:
    """True when an already-synced item carries a stored label hash or screening value that differs from current labels."""
    for it in prev_entries:
        stored_lsha = it.get("label_sha")
        if stored_lsha and cur_label_sha and stored_lsha != cur_label_sha:
            return True
        stored_meta = it.get("meta") or {}
        if stored_meta.get(SCREENING_FIELD) and stored_meta != want_meta:
            return True
    return False


def section_order(parent_id: Any) -> str:
    # Pad every numeric run after the last section marker so composite IDs (table_p10_1, fig_p10_f1,
    # rescue_p10, table_10_part2) and >=10-digit numbers sort naturally.
    return re.sub(
        r"(.*(?:__parent_|__table_|__rescue_|__fig_))(.*)$",
        lambda m: m[1] + re.sub(r"\d+", lambda d: d[0].zfill(12), m[2]),
        str(parent_id or ""),
    )


_EMBEDDED_PAGE_RE = re.compile(r"(?:__rescue_p?|__(?:table|fig)_(?:[a-z]+_)?p)(\d+)(?:\D|$)", re.I)


def in_page_order(sections: list[tuple], opens: dict[str, int], *, missing_pages: list[str] | None = None) -> list[tuple]:
    """One document's sections, each (parent id, ...), as a reader meets them. The library stores tables, figures and AI page
    readings after all the prose, so each goes back to its page, after the prose that starts there. `opens` is the first page
    of each. Prose with no known page stays after the section before it; non-prose without a page uses an explicit p-prefixed
    marker if present, otherwise goes last (and is recorded in `missing_pages` when supplied)."""
    placed, page = [], 0
    for n, s in enumerate(sorted(sections, key=lambda s: section_order(s[0]))):
        pid = str(s[0])
        prose = "__parent_" in pid
        if pid in opens:
            at = opens[pid]
        elif prose:
            at = page
        elif (m := _EMBEDDED_PAGE_RE.search(pid)):
            at = int(m[1])
        else:
            at = 10**9
            if missing_pages is not None:
                missing_pages.append(pid)
        page = at if prose else page
        placed.append((at, not prose, n, s))
    return [s for *_, s in sorted(placed, key=lambda x: x[:3])]


def table_name(path: Any, page: int | None) -> str:
    """A heading for a table the library names only by its file, or by one word. Without one, a dosing table that falls after
    "Contraindications" would read as part of it."""
    def name(m: re.Match[str]) -> str:
        raw = m[1].strip()
        where = f"Table on page {page}" if page else "Table"
        return where if re.fullmatch(r"(?:table[\s_-]*)?\d+", raw, re.I) else f"{where}: {raw}"
    return re.sub(r"\bTable:\s*(table[\s_-]*\d+|[\w-]+)$", name, str(path or ""), flags=re.I)


# A list under one of these reads as its opposite when the heading is lost.
WARNING_HEADING = re.compile(r"contra-?indicat|\bdo not\b|\bdon['\u2019]t\b|\bnever\b|\bavoid|\bmust not\b|\bshould not\b|\bnot (?:be|to|for|recommended|suitable)\b|"
                             r"\bexclu|\bunsuitable|\bstop\b|\bcease\b|\bwithh[eo]ld|\bcaution|\bwarning|\bprecaution", re.I)
# Clinical qualifiers (population, organ impairment, severity, thresholds/limits) that alter who or when a section applies.
QUALIFIER_HEADING = re.compile(
    r"\b(?:pa?ediatr\w*|child(?:ren)?|infants?|neonat\w*|newborns?|adolescen\w*|pregnan\w*|breast[- ]?feed\w*|"
    r"lactat\w*|post[- ]?partum|elderly|geriatr\w*|older adults?|renal|hepatic|liver|kidney|cardiac|"
    r"heart failure|egfr|crcl|impair\w*|insufficien\w*|cirrhosis|dialysis|immunosuppress\w*|immunocompromis\w*|"
    r"severe|moderate|mild|acute|chronic|life[- ]?threatening|uncontrolled|max(?:imum)?|min(?:imum)?|"
    r"weight|age|allergy|allergic|anaphyla\w*|intoleran\w*|overdose|toxicity)\b|[<>\u2265\u2264]|"
    r"(?<![A-Za-z])\d+(?:\.\d+)?\s*(?:kg|mg|mcg|\u00b5g|mL|ml|mmol|yr|yrs|years?|months?|weeks?|days?|hours?|hrs?|%)(?![A-Za-z])",
    re.I,
)
# An AI reading of a whole page. The library hides the wrong ones by page, so every passage of one must say its page.
PAGE_READING = re.compile(r"\bVisual OCR Rescue p\.\s?\d+|\bPage \d+ Visual OCR Rescue\b", re.I)
# In a heading: a number that starts one of its own ("10.2 Cessation", "3. aspirin", "1st line"), and one that is a limit whatever follows it.
OWN_NUMBER = re.compile(r"\d+(?:\.\d+)*[.):]?\s+[A-Z]|\d+[.):]\s|\d+(?:st|nd|rd|th)\b")
LIMIT = re.compile(r"\d+(?:\.\d+)?\s*(?:(?:hours?|hrs?|days?|weeks?|months?|years?|yrs?|min(?:ute)?s?|ms(?:ec)?|sec|m?kg|mg|mcg|ml|mm|cm|mmhg|m?mol/l|units?)"
                   r"\W*(?:of age\W*|gestation\b.*)?$|with\b)", re.I)
REPEAT_HEADING_EVERY = 1200  # characters: under one search passage, so each passage of a long "Do not use" list says so


def with_heading(path: Any, text: str, title: str, after_reading: bool = False) -> str:
    """The section's text under its own heading. The catalogue keeps headings apart from the text, so without this a "Do not
    use" list goes up bare. A warning, page-reading, or clinical-qualifier heading higher up the path is kept as well, and
    warning/page-reading headings are repeated through a long section (including inside long Markdown tables).
    No heading is added when it is the title or a table's file name, or when the text already opens with it. After an AI
    reading of a page the text always gets one, or it would seem to belong to that reading and be hidden with it."""
    if not text.strip():
        return text

    def plain(value: str) -> str:
        return re.sub(r"[\W_]+", "", value).casefold()

    parts = [re.sub(r"\s+", " ", p).strip() for p in str(path or "").split(" > ")]
    # The path is joined with " > ", so "Age > 2 months" comes back in two. Rejoin it, or the limit loses what it limits.
    # A numbered or ordinal heading ("10.2 Cessation", "1st line") is a heading of its own.
    for i in range(len(parts) - 1, 0, -1):
        if (re.match(r"[=\u2265\u2264~]?\s*\d", parts[i]) and (LIMIT.match(parts[i]) or not OWN_NUMBER.match(parts[i]))
                and not re.fullmatch(r"(?:[0-9a-f]{8})?" + re.escape(plain(title)), plain(parts[i - 1]))):
            parts[i - 1:i + 1] = [parts[i - 1] + " > " + parts[i]]
    parts = [p for p in parts if len(plain(p)) > 1 and plain(p) != plain(title) and not re.match(r"Table:\s*(?:table[\s_-]*\d+|\w+)$", p, re.I)]
    if not parts:
        name = re.sub(r"\s+", " ", title).strip().replace("[", "(").replace("]", ")") or "Document"
        return f"## [Section: {name}]\n\n{text}" if after_reading else text
    shown = [p for p in parts[:-1] if WARNING_HEADING.search(p) or PAGE_READING.search(p) or QUALIFIER_HEADING.search(p)] + parts[-1:]
    heading = " > ".join(dict.fromkeys(shown))
    # Marked as ours, so the library's own hides and cautions can read the stored text without it.
    mark = heading.replace("[", "(").replace("]", ")")
    warns = bool(WARNING_HEADING.search(heading) or PAGE_READING.search(heading))
    opens = not after_reading and not PAGE_READING.search(heading) and plain(text[:len(heading) * 3 + 40]).startswith(plain(heading))
    if warns and len(text) > REPEAT_HEADING_EVERY:
        out, since = [], 0
        for n, block in enumerate(text.split("\n\n")):
            lines = block.split("\n")
            is_table_block = bool(lines) and all(ln.lstrip().startswith("|") for ln in lines if ln.strip())
            table_hdr = ""
            hdr_len = 0
            if is_table_block and len(lines) >= 2 and re.match(r"^\s*\|[\s:|=-]+\|\s*$", lines[1]):
                table_hdr = f"{lines[0]}\n{lines[1]}\n"
                hdr_len = 2
            for m, line in enumerate(lines):
                if line.lstrip().startswith("|"):
                    # Inside a Markdown table, repeat the warning heading (and header/separator when present)
                    # before a data row once past the interval, never splitting the header/separator pair.
                    can_repeat = m == 0 or (m >= hdr_len and not re.match(r"^\s*\|[\s:|=-]+\|\s*$", line))
                    if since > REPEAT_HEADING_EVERY and can_repeat:
                        out.append(f"\n\n## [Section: {mark} (continued)]\n\n{table_hdr if m > 0 else ''}")
                        since = 0
                    elif n or m:
                        out.append("\n" if m else "\n\n")
                else:
                    # Inside a block, wait for the next list item, but not for ever.
                    fits = m == 0 or re.match(r"(?:[-*+\u2022]|\d+[.)])\s", line) or since > 2 * REPEAT_HEADING_EVERY
                    if since > REPEAT_HEADING_EVERY and fits:
                        out.append(f"\n\n## [Section: {mark} (continued)]\n\n")
                        since = 0
                    elif n or m:
                        out.append("\n" if m else "\n\n")
                out.append(line)
                since += len(line) + 1
        text = "".join(out)
    return text if opens else f"## [Section: {mark}]\n\n{text}"


PAGE_MARK = "## [Section: Original page {}]"  # the online version's own words for "what follows is from this page"


def own_line(text: str) -> str:
    """The first line of a passage that can be told apart from others, or nothing."""
    line = next((ln.strip() for ln in text.split("\n") if ln.strip()), "")
    return line if len(re.sub(r"[\W_]+", "", line)) >= 12 and not line.startswith(("|", "## [Section: ")) else ""


def with_pages(pid: Any, part: str, page: int | None, later: list[tuple[int, str]], under: str, bare: bool) -> str:
    """The section with the page of the original it starts on and, where the library's own passages show it, each page it runs on to.
    So a link opens the page cited, even of a table or a picture, where there is little print to match.

    `later`: (page, passage) of the section. `under`: the last heading before this section. `bare`: this one has no heading of
    its own, so under a warning it gets no mark either, or its items would lose the "Do not use" they were read under.
    A page starts only at a new paragraph with that passage's own first line, found once. A mark never cuts a sentence or a
    table, and the heading being read under is said again after it. Where the place isn't certain nothing is added."""
    if not page or not part.strip() or re.match(r"\s*(?:<!--\s*)?pdf_page:", part) or bare and WARNING_HEADING.search(under):
        return part
    if "__table_" not in str(pid):
        at, now, cuts = 0, page, []
        for n, text in sorted(later, key=lambda x: x[0]):
            if n <= now or not (line := own_line(text)):
                continue
            spots = [m.start() for m in re.finditer(r"(?<=\n\n)" + re.escape(line), part)]
            if len(spots) == 1 and spots[0] > at:
                at, now = spots[0], n
                cuts.append((at, n))
        for at, n in reversed(cuts):
            last = [m for m in _SECTION_MARKER_RE.finditer(part[:at]) if not m[1].startswith("Original page ")]
            # A heading that stands right there is the passage's own; it is said once.
            again = f"## [Section: {last[-1][1]} (continued)]\n\n" if last and part[last[-1].end():at].strip() else ""
            if last and not again:
                at = last[-1].start()
            part = part[:at] + PAGE_MARK.format(n) + "\n\n" + again + part[at:]
    return PAGE_MARK.format(page) + "\n\n" + part


def rag_store_documents(root: Path, src: dict[str, Any], report: Report, route: str | None = None, grant: bool = False,
                        label_fallback_root: Path | None = None,
                        prev_by_origin: dict[str, list[dict[str, Any]]] | None = None):
    """Clinical library: whole documents rebuilt from the clinical RAG's own catalogue (guidelines_catalog.sqlite).

    This is exactly what the PC's clinical RAG searches. Each document's parent sections are joined in order.
    Privacy labels (bucket, phi_flags) come from rag_store_labels. A document is sent only if it has at least one
    bucket and phi_flags, and may_publish() (Decision 2A tier rule, the same for patient_match "off" as for any
    other mode) admits it for this route; the config's allowed_buckets and the Drive folder rule are further limits.
    Fails closed (stops the run) if the layout is not what this reader expects, naming only column names.
    """
    import sqlite3

    db = root / src.get("store", "guidelines_catalog.sqlite")
    if not _io(db).is_file():
        raise FailClosed("Clinical library catalogue not found")
    allowed = list(src.get("allowed_buckets", []))
    if not allowed:
        raise FailClosed("Clinical library source has no allowed_buckets")
    con = sqlite3.connect(_io(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        def cols(table: str) -> list[str]:
            return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        dcols, pcols = cols("documents"), cols("parent_sections")
        d_id = _pick(dcols, ["doc_id", "id"])
        d_title = _pick(dcols, ["title", "doc_title", "display_title", "name", "filename", "source_file"])
        p_doc = _pick(pcols, ["doc_id", "document_id"])
        p_text = _pick(pcols, ["parent_section_text", "text"])
        # Set per source. Switching it on changes nearly every document, so the next full run re-sends the library.
        p_path = _pick(pcols, ["section_path"]) if src.get("section_headings") is True else None
        if src.get("section_headings") is True and not p_path:
            raise FailClosed("section_headings is on, but parent_sections has no section_path column")
        p_order = _pick(pcols, ["ordinal", "section_index", "seq", "position", "parent_index", "start_page", "parent_id"])
        if not (d_id and p_doc and p_text):
            raise FailClosed(
                "Clinical catalogue layout not recognised. documents columns: " + ", ".join(dcols)
                + " | parent_sections columns: " + ", ".join(pcols))
        labels, used = rag_store_labels(root, src, con, dcols, d_id, label_fallback_root)
        # Fail closed whatever patient_match says: with no bucket labels, or no phi_flags values, anywhere, every
        # clinical row is refused (the run stops, nothing is sent or deleted) and the count says how many.
        n_docs = con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        if not any(b - {""} for b, _ in labels.values()):
            raise FailClosed(f"No privacy bucket found for any clinical document: all {n_docs} rows refused (looked in: "
                             + (", ".join(used) or "nothing") + ")")
        if not any(ph for _, ph in labels.values()):
            raise FailClosed(f"No phi_flags found for any clinical document: all {n_docs} rows refused (looked in: "
                             + (", ".join(used) or "nothing") + ")")
        report.label_sources = used
        meta: dict[str, str] = {}
        for did, title in con.execute(f"SELECT {d_id}, {d_title or d_id} FROM documents"):
            meta[str(did)] = str(title or did)
        in_folder = source_folder_check(root, src, con, dcols, d_id, report)
        excluded_ids = load_excluded_doc_ids(src)
        hold_ids = load_hold_doc_ids(src)
        report.josh_hold_origins |= hold_ids - excluded_ids  # held even if the id has left the catalogue
        approvals = load_owner_approvals(src)
        report.approvals = approvals

        def allowed_doc(did: str) -> bool:
            prev_entries = (prev_by_origin or {}).get(did, [])
            if did in hold_ids and did not in excluded_ids:  # josh holds it as it is: not sent, not removed (an exclusion still wins)
                report.skip("held_by_josh", Path(did))
                # Still inspect current labels so held docs that become B3 / phi-flagged / conflicting / relabelled are FLAGGED, never deleted.
                if prev_entries:
                    buckets_h, phis_h = labels.get(did, (set(), []))
                    has_b3_h = _has_bucket_3(buckets_h)
                    buckets_h, _ = resolve_label_conflict(buckets_h)
                    rec_h: dict[str, Any] = {"buckets": sorted(buckets_h), "phi_flags": list(phis_h), "doc_id": did}
                    def check_h(rte: Any, gr: bool) -> tuple[bool, str]:
                        ok_, why_ = may_publish(rec_h, rte, gr, approvals)
                        if ok_:
                            bad_ = [x for x in buckets_h if not any(fnmatch.fnmatch(x, a) for a in allowed)]
                            if bad_:
                                return False, f"catalogue_bucket_not_allowed:{bad_[0][:40]}"
                        return ok_, why_
                    ok_h, why_h = check_h(route, grant)
                    hard_ok_h, hard_why_h = check_h(route if route in ROUTES else "private", True)
                    flag_reason = ""
                    if not hard_ok_h:
                        flag_reason = "catalogue_bucket_not_allowed:BUCKET_3" if has_b3_h else hard_why_h
                    else:
                        if ok_h and why_h == "owner_approved":
                            rec_h["owner_approved"] = True
                        lsha_h = compute_label_sha(rec_h)
                        if _stored_label_differs(prev_entries, admission_metadata(rec_h), lsha_h):
                            flag_reason = "label_changed"
                    if flag_reason:
                        report.held_label_changes += 1
                        report.held_label_change_reasons[flag_reason] = report.held_label_change_reasons.get(flag_reason, 0) + 1
                        report.label_changes_detected += 1
                        report.skipped_paths.append((f"held_label_change:{flag_reason}", str(Path(did))))
                return False
            if did in excluded_ids:
                if prev_entries:
                    report.label_changes_detected += 1
                report.skip("excluded_by_josh", Path(did))
                report.refused_origins.add(did)
                return False
            if in_folder is not None and not in_folder(did):
                report.guarded_origins.add(did)
                return False
            buckets, phis = labels.get(did, (set(), []))
            has_b3 = _has_bucket_3(buckets)
            # Public in one list and health-service in another: treated as health-service, so it never reaches a public route.
            # With BUCKET_3, a blank or an unknown label nothing is resolved and may_publish() refuses it.
            buckets, conflicted = resolve_label_conflict(buckets)
            report.label_conflicts_resolved += conflicted
            record = {"buckets": sorted(buckets), "phi_flags": list(phis), "doc_id": did}
            def check(rte: Any, gr: bool) -> tuple[bool, str]:
                ok_, why_ = may_publish(record, rte, gr, approvals)
                if ok_:  # the config's allowed_buckets can only narrow what may_publish admits (also in the hard check, A4)
                    bad = [x for x in buckets if not any(fnmatch.fnmatch(x, a) for a in allowed)]
                    if bad:
                        return False, f"catalogue_bucket_not_allowed:{bad[0][:40]}"
                return ok_, why_

            ok, why = check(route, grant)
            # Label rules that do not depend on the grant (B3, missing/bad phi_flags, allowed_buckets, ...) are judged as if the
            # grant were current, so an unknown route or a missing grant cannot hide them (A1) and never turns a normal item into a delete (A2).
            hard_ok, hard_why = check(route if route in ROUTES else "private", True)
            if ok and why == "owner_approved":
                record["owner_approved"] = True
            if not ok:
                if not hard_ok:
                    why = "catalogue_bucket_not_allowed:BUCKET_3" if has_b3 else hard_why
                report.skip(why, Path(did))
                if why in ("route_unknown", "no_current_grant"):  # a missing grant holds uploads; it deletes nothing
                    pass
                else:
                    if prev_entries:
                        report.label_changes_detected += 1
                    if why == "catalogue_bucket_not_allowed:BUCKET_2" and route == "public" and not conflicted:
                        report.held_origins.add(did)  # only the new tier tightening: held unless --allow-label-deletes
                    elif why.startswith("catalogue_bucket_not_allowed:BUCKET_3") or has_b3:
                        report.refused_origins.add(did)  # explicit B3 (alone or conflicting): removed at once, never held back by a guard
                    else:
                        report.guarded_origins.add(did)  # both public and health-service, missing/non-zero phi_flags, allowed_buckets: removed under the 20% per-root guard
                return False
            report.admissions[did] = record
            report.label_shas[did] = compute_label_sha(record)
            return True

        # Decide every document first, so a refused one is recorded even if it has no sections left.
        ok_ids = {did for did in sorted(meta) if allowed_doc(did)}
        # Stream one document at a time (the catalogue holds ~250M characters).
        # Prose sections are named with three digits and tables with two, so as plain text "parent_1000" sorts between
        # "parent_100" and "parent_101", "table_100" between "table_10" and "table_11", and an AI-read page 10 before page 2.
        # A wider number keeps them all in the document's own order. With headings on, each also goes to its own page.
        con.create_function("section_order", 1, section_order, deterministic=True)
        if p_order == "parent_id":
            by = f"section_order({p_order})"
        elif p_order == "start_page" and "parent_id" in pcols:
            by = f"{p_order}, section_order(parent_id)"
        else:
            by = p_order or "rowid"
        ccols = cols("chunks_meta") if p_path and "parent_id" in pcols else []
        paged = {"doc_id", "parent_id", "page_numbers"} <= set(ccols)
        if paged:  # one small table instead of a scan for every document
            con.execute("CREATE TEMP TABLE section_pages (doc_id TEXT, parent_id TEXT, pages TEXT)")
            con.execute("INSERT INTO section_pages SELECT DISTINCT doc_id, parent_id, page_numbers FROM chunks_meta")
            con.execute("CREATE INDEX temp.section_pages_doc ON section_pages (doc_id)")
        # Also set per source: it says which page of the original each section is from.
        page_marks = src.get("page_headings") is True
        if page_marks and not (paged and "text" in ccols):
            raise FailClosed("page_headings is on, but the catalogue doesn't record which page each passage is from")
        done: set[str] = set()
        missing_non_prose_pages = 0
        rows = con.execute(f"SELECT {p_doc}, {p_text}, {p_path or 'NULL'}, {'parent_id' if paged else 'NULL'} FROM parent_sections ORDER BY {p_doc}, {by}")
        for did, group in itertools.groupby(rows, key=lambda r: str(r[0])):
            if did not in meta:
                continue
            done.add(did)
            if did not in ok_ids:
                continue
            sections = [(pid, text, path) for _, text, path, pid in group]
            if paged:
                opens: dict[str, int] = {}
                for pid, pages in con.execute("SELECT parent_id, pages FROM section_pages WHERE doc_id = ?", (did,)):
                    if nums := [int(n) for n in re.findall(r"\d+", str(pages or ""))]:
                        opens[pid] = min(opens.get(pid, nums[0]), *nums)
                missing_here: list[str] = []
                sections = in_page_order(sections, opens, missing_pages=missing_here)
                missing_non_prose_pages += len(missing_here)
            parts: list[str] = []
            after_reading, under = False, ""
            runs_on: dict[str, list[tuple[int, str]]] = {}
            if page_marks:
                for pid, pages, passage in con.execute("SELECT parent_id, page_numbers, text FROM chunks_meta WHERE doc_id = ?", (did,)):
                    if nums := [int(n) for n in re.findall(r"\d+", str(pages or ""))]:
                        runs_on.setdefault(pid, []).append((min(nums), str(passage or "")))
            for pid, text, path in sections:
                body = str(text or "")
                if p_path:
                    if paged and "__table_" in str(pid):
                        path = table_name(path, opens.get(pid))
                    part = with_heading(path, body, meta[did], after_reading)
                    if body.strip():
                        # A table or figure can now sit between two sections. What follows it says whose it is.
                        after_reading = bool(PAGE_READING.search(str(path or ""))) or paged and "__parent_" not in str(pid)
                    body = part
                if page_marks and body.strip():
                    own = _SECTION_MARKER_RE.match(body)
                    at = opens.get(pid) or (int(m[1]) if (m := _EMBEDDED_PAGE_RE.search(str(pid))) else None)
                    # An AI reading of a page already names it, in words the online version's hides go by.
                    if not (own and PAGE_READING.search(own[1])):
                        body = with_pages(pid, body, at, runs_on.get(pid, []), under, own is None)
                    said = [x[1] for x in _SECTION_MARKER_RE.finditer(body)]
                    # A page mark alone doesn't end a warning, unless it stands over a section of its own.
                    if named := [x for x in said if not x.startswith("Original page ")]:
                        under = named[-1]
                    elif said:
                        under = ""
                parts.append(body)
            yield did, meta[did], "\n\n".join(parts)
        if missing_non_prose_pages:
            report.warnings.append(f"{missing_non_prose_pages} non-prose section(s) lacked chunks_meta page numbers and were placed at the end of their document")
        for did in sorted(ok_ids - done):
            report.skip("catalogue_no_text", Path(did))
    finally:
        con.close()


def router_paths(root: Path, src: dict[str, Any], report: Report) -> list[Path]:
    """Clinical library: only documents the clinical-library router lists with an allowed privacy bucket.

    The router (guidelines_router.json) is the clinical RAG's own catalogue. Its documents are curated Markdown, so
    the folder exclusions above (which target raw OCR and patient folders) do not apply; the patient filter still
    runs on every document. A BUCKET_3 document is never allowed, whatever the config says.
    """
    router = root / src.get("router", "guidelines_router.json")
    if not router.is_file():
        raise FailClosed("Clinical library router file not found")
    allowed = list(src.get("allowed_buckets", []))
    if not allowed:
        raise FailClosed("Clinical library source has no allowed_buckets")
    library_root = root / src.get("library_root", ".")
    data = json.loads(router.read_text(encoding="utf-8"))
    out: list[Path] = []
    for doc in data.get("documents", []) if isinstance(data, dict) else []:
        if not isinstance(doc, dict):
            continue
        bucket = str(doc.get("privacy_bucket") or "").strip()
        if not bucket or bucket.upper().startswith("BUCKET_3") or not any(fnmatch.fnmatch(bucket, a) for a in allowed):
            report.skip(f"router_bucket_not_allowed:{bucket[:40] or 'none'}", Path(str(doc.get("doc_id") or "?")))
            continue
        rel = str(doc.get("verbatim_md") or "").strip()
        if not rel:
            report.skip("router_no_markdown", Path(str(doc.get("doc_id") or "?")))
            continue
        target = (library_root / rel).resolve()
        if library_root.resolve() not in target.parents:
            report.skip("router_path_outside_library", target)
            continue
        out.append(target)
    return out


# --------------------------------------------------------------------------------------------- extraction

def _office_text(path: Path) -> str:
    parts: list[str] = []
    with zipfile.ZipFile(path, "r") as zf:
        if sum(i.file_size for i in zf.infolist()) > MAX_OFFICE_UNCOMPRESSED:
            raise ValueError("office file too large uncompressed")
        names = sorted(n for n in zf.namelist() if n.endswith(".xml") and (
            n.startswith("word/document") or n.startswith("word/header") or n.startswith("word/footer")
            or n.startswith("ppt/slides/slide") or n.startswith("ppt/notesSlides/")))
        for name in names:
            root = ElementTree.fromstring(zf.read(name))
            # Paragraph breaks: Word <w:p>, PowerPoint <a:p>
            paras: list[str] = []
            for el in root.iter():
                if el.tag.endswith("}p"):
                    t = "".join(x.text or "" for x in el.iter() if x.tag.endswith("}t")).strip()
                    if t:
                        paras.append(t)
            parts.append("\n\n".join(paras))
    return "\n\n".join(p for p in parts if p).strip()


def _pdf_text(path: Path) -> str:
    try:
        import fitz  # PyMuPDF
        with fitz.open(path) as doc:
            if doc.is_encrypted:
                raise ValueError("encrypted")
            return "\n\n".join(page.get_text("text") for page in doc).strip()
    except ImportError:
        pass
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise NoExtractor("no PDF text extractor (install PyMuPDF or pypdf)") from exc
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ValueError("encrypted")
    return "\n\n".join((page.extract_text() or "") for page in reader.pages).strip()


_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.IGNORECASE | re.DOTALL)


def _io(path: Path) -> Path:
    """Path to use for file access. On Windows, paths over the old 260-character limit need the \\\\?\\ prefix."""
    p = str(path)
    if os.name == "nt" and len(p) >= 240 and not p.startswith("\\\\?\\") and path.is_absolute():
        if p.startswith("\\\\"):  # network share: \\server\share -> \\?\UNC\server\share
            return Path("\\\\?\\UNC\\" + p[2:])
        return Path("\\\\?\\" + p)
    return path


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in TEXT_EXT:
        return path.read_text(encoding="utf-8", errors="replace")
    if ext in HTML_EXT:
        return html.unescape(_TAG_RE.sub(" ", path.read_text(encoding="utf-8", errors="replace")))
    if ext in OFFICE_EXT:
        return _office_text(path)
    if ext in PDF_EXT:
        return _pdf_text(path)
    raise ValueError("unsupported")


def root_id(source: str, root: str) -> str:
    return hashlib.sha1(f"{source}|{root.lower()}".encode("utf-8")).hexdigest()[:8]


def screen_fingerprint() -> str:
    """Changes whenever the screening rules change, so every document is screened again (nothing kept on trust)."""
    h = hashlib.sha256(SCRIPT_VERSION.encode())
    spec = getattr(patient_filter, "DEFAULT_SPEC_PATH", None)
    try:
        h.update(Path(spec).read_bytes() if spec else b"no-spec")
    except OSError:
        h.update(b"spec-unreadable")
    pf_path = getattr(patient_filter, "__file__", None)
    try:
        h.update(Path(pf_path).read_bytes() if pf_path else b"no-filter-file")
    except OSError:
        h.update(b"filter-unreadable")
    for part in (HARD_EXCLUDED_SEGMENTS, HARD_EXCLUDED_FILE_GLOBS, WA_HEALTH_MARKERS.pattern, SECRET_MARKERS.pattern):
        h.update(json.dumps(part).encode())
    return h.hexdigest()[:16]


def safe_key(source: str, origin: str, title: str, rid: str = "") -> str:
    digest = hashlib.sha1(f"{source}|{rid}|{origin}".encode("utf-8")).hexdigest()[:12]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", title)[:60].strip("_") or "doc"
    return f"{source}__{digest}__{stem}.md"


SCREEN_TIERS = ("store_send", getattr(patient_filter, "PATIENT_WRITE_TIER", "paperclip_write"))


def _blocked(value: str) -> list[str]:
    """Reasons any shared tier blocks this text (empty list = passes both tiers). Fails closed if the spec is degraded."""
    out: list[str] = []
    for tier in SCREEN_TIERS:
        res = patient_filter.check_patient_data(value, tier=tier)
        if res.get("degraded"):
            raise FailClosed("Patient filter spec is degraded (sensitive-patterns.json missing or corrupt)")
        if res.get("blocked"):
            out += list(res.get("reasons") or ["blocked"])
    return out


def redact_text(value: str, passes: int = 3) -> str:
    """Mask what either shared tier flags (identifiers, names, dates of birth), re-checking until clean."""
    for _ in range(passes):
        if not _blocked(value):
            break
        for tier in SCREEN_TIERS:
            value, _ = patient_filter.redact_patient_data(value, tier=tier)
    return value


def screen(c: Candidate, text: str, report: Report, mode: str = "skip", origin_is_catalogue_id: bool = False) -> str | None:
    """The text that may go to the cloud copy, or None to keep the document on the PC.

    mode "skip": a document the patient filter flags stays on the PC whole.
    mode "redact": the flagged spans (identifier, name, date of birth, nearby detail) are masked, and the result
    must then pass both tiers on title, text and both together; otherwise the document stays on the PC.
    Only for sources whose documents are already verified non-patient (clinical catalogue, phi_flags 0).
    """
    # Meta alone, text alone, and both together (co-occurrence rules can fire only across them). No source_path:
    # the filter's synthetic-fixture exemption is for test files, and a folder name proves nothing about content.
    # Both shared tiers must pass: store/send (the cloud-payload tier, working-rules.md) and the stricter write tier
    # (wider patient-name detection near a UMRN/MRN).
    # A clinical catalogue doc_id is a pipeline-made id, not document content: screened on its own (below), but not
    # joined to the title, where an id with digits next to capitalised title words reads as "UMRN next to a name".
    def checks(title: str, body: str):
        meta = title if origin_is_catalogue_id else f"{title}\n{c.origin}"
        return (("meta", meta), ("text", body), ("combined", f"{meta}\n\n{body}"))

    if origin_is_catalogue_id and _blocked(c.origin):
        # The id is never shown as is. In redact mode the cloud copy shows it masked; otherwise the doc stays.
        shown = redact_text(c.origin) if mode == "redact" else ""
        if not shown or _blocked(shown):
            report.skip("patient_filter_origin", c.path)
            return None
        c.shown_origin = shown
    failed = next((label for label, v in checks(c.title, text) if _blocked(v)), None)
    if failed:
        if mode != "redact":
            report.skip(f"patient_filter_{failed}", c.path)
            return None
        title, body = redact_text(c.title), redact_text(text)
        if not origin_is_catalogue_id and _blocked(c.origin):
            report.skip("patient_filter_origin", c.path)
            return None
        still = next((label for label, v in checks(title, body) if _blocked(v)), None)
        if still:
            report.skip(f"patient_filter_after_redaction_{still}", c.path)
            return None
        c.title, text = title, body
        report.redacted += 1
    if SECRET_MARKERS.search(text) or SECRET_MARKERS.search(f"{c.title}\n{c.origin}"):
        report.skip("secret_marker", c.path)
        return None
    # Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): extracted attachment text is no longer screened for WA Health
    # mentions; the shared core filter above is the content check. HARDSTOPS_STRICT=1 restores the marker check.
    if (os.environ.get("HARDSTOPS_STRICT", "").strip() == "1" and c.source == "attachments"
            and (WA_HEALTH_MARKERS.search(text) or WA_HEALTH_MARKERS.search(f"{c.title}\n{c.origin}"))):
        report.skip("wa_health_attachment", c.path)
        return None
    return text


def _check_canonical_secrets(value: str) -> bool:
    """True when canonical patient_filter.py flags a secret. Fails closed if unavailable or degraded."""
    if patient_filter is None or not callable(getattr(patient_filter, "check_patient_data", None)):
        raise FailClosed("Canonical patient_filter.py secret scanner is unavailable")
    try:
        res = patient_filter.check_patient_data(value, tier="store_send")
    except Exception as exc:
        raise FailClosed(f"Canonical patient_filter.py secret scan failed: {type(exc).__name__}") from exc
    if not isinstance(res, dict) or res.get("degraded"):
        raise FailClosed("Patient filter spec is degraded (sensitive-patterns.json missing or corrupt)")
    secret_reason = getattr(patient_filter, "CORE_REASONS", {}).get("secret", "secret")
    return secret_reason in (res.get("reasons") or ())


def no_filter_screen(c: Candidate, text: str, report: Report) -> str | None:
    """patient_match "off" (Josh, 14 Dec 2026): no patient filter and no masking; only secrets stay on the PC."""
    for value in (text, c.title, c.origin):
        if _check_canonical_secrets(value) or SECRET_MARKERS.search(value):
            report.skip("secret_marker", c.path)
            return None
    return text


_SECTION_MARKER_RE = re.compile(r"^## \[Section: (.*?)(?: \(continued\))?\]$", re.MULTILINE)


def split_for_upload(text: str, limit: int = MAX_MARKDOWN_BYTES - 64 * 1024) -> list[str]:
    """Whole document if it fits; otherwise parts on paragraph breaks, each under the upload size limit,
    carrying the active ## [Section: ...] heading onto part 2+ so context is not lost across splits."""
    if len(text.encode("utf-8")) <= limit:
        return [text]
    parts: list[str] = []
    cur: list[str] = []
    size = 0
    active_heading = ""

    def carry_prefix() -> str:
        if not active_heading or not parts:
            return ""
        cand = f"{active_heading[:-1]} (continued)]" if active_heading.endswith("]") and not active_heading.endswith("(continued)]") else active_heading
        return f"{cand}\n\n" if len((cand + "\n\n").encode("utf-8")) < limit else ""

    def start_new_part(first_para: str) -> None:
        nonlocal cur, size
        prefix = carry_prefix()
        if prefix and not first_para.startswith("## [Section: "):
            cur = [prefix.rstrip("\n")]
            size = len(prefix.encode("utf-8"))
        else:
            cur = []
            size = 0

    for para in text.split("\n\n"):
        prefix = carry_prefix()
        eff_limit = max(1, limit - (len(prefix.encode("utf-8")) if prefix and not cur and not para.startswith("## [Section: ") else 0))
        n = len(para.encode("utf-8")) + 2
        if n > eff_limit:  # one enormous paragraph: hard cut while preserving heading prefix on #p2+
            if cur:
                parts.append("\n\n".join(cur))
                cur, size = [], 0
            rest = para
            while rest:
                pfx = carry_prefix() if parts and not rest.startswith("## [Section: ") else ""
                room = max(1, limit - len(pfx.encode("utf-8")))
                cut = rest.encode("utf-8")[:room].decode("utf-8", "ignore")
                if not cut:
                    break
                parts.append(pfx + cut)
                for m in _SECTION_MARKER_RE.finditer(cut):
                    active_heading = f"## [Section: {m[1]}]"
                rest = rest[len(cut):]
            continue
        if size + n > limit and cur:
            parts.append("\n\n".join(cur))
            start_new_part(para)
            if size + n > limit and cur:
                # Heading carry-over itself crowded this paragraph; drop carry-over for this boundary only.
                cur, size = [], 0
        elif not cur and parts:
            start_new_part(para)
        cur.append(para)
        size += n
        for m in _SECTION_MARKER_RE.finditer(para):
            active_heading = f"## [Section: {m[1]}]"
    if cur:
        parts.append("\n\n".join(cur))
    return parts


def body_sha(c: Candidate, text: str) -> str:
    """Hash of exactly what the cloud copy says, minus the run's "Synced:" stamp (which differs every run)."""
    return hashlib.sha256(build_markdown(c, text, "-").encode("utf-8")).hexdigest()


def same_outcome_after_rescreen(prev: dict[str, Any] | None, c: Candidate, legacy_same_source: bool) -> bool:
    """True when a document re-screened under NEW rules still sends the same text with the same label as its cloud copy.

    Then only the record's screening fingerprint needs updating; nothing is re-sent. Anything else (text changed, now redacted
    differently, label changed) returns False and is handled as before. A record with no content hash falls back to the old
    behaviour (re-send) unless `legacy_same_source` is True: the caller's proof that the source is unchanged AND the old copy
    was the unmasked whole text (skip/off modes only), so the same whole text passing again is the same outcome."""
    if not prev or c.refresh or c.label_changed or not prev.get("md_sha") or not c.content_sha:
        return False
    stored = prev.get("content_sha")
    if not (stored == c.content_sha if stored else legacy_same_source):
        return False
    stored_meta = prev.get("meta") or {}
    # An item with no label at all is a legacy item; a missing label is not a change (see plan()); --refresh-metadata adds it.
    return stored_meta == c.meta or not stored_meta


def build_markdown(c: Candidate, text: str, synced_at: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    header = f"# {c.title}\n\nLibrary: {c.source}. Original: {c.shown_origin or c.origin}. Synced: {synced_at}.\n\n"
    return header + text + "\n"


def collect(config: dict[str, Any], state: dict[str, Any], report: Report, synced_at: str,
            only_source: str | None = None, limit: int | None = None,
            extractor: Callable[[Path], str] = extract_text,
            route: str | None = None, refresh_metadata: int = 0) -> tuple[list[Candidate], set[str]]:
    """Returns candidates to keep in the cloud copy, and the set of root ids that were readable this run."""
    items = state.setdefault("items", {})
    grant = current_grant(config, route)
    fingerprint = screen_fingerprint()
    report.refresh_left = max(0, int(refresh_metadata or 0))
    state["screen_fingerprint"] = fingerprint  # informational; trust is decided per item below
    by_origin = {(v.get("root_id"), v.get("origin")): k for k, v in items.items()}
    keep: list[Candidate] = []
    readable_sources: set[str] = set()

    def keep_previous(prev_key: str | None, prev: dict[str, Any] | None) -> None:
        # A file that exists but could not be read this run (locked, Drive hiccup, missing PDF library) keeps its
        # previous cloud copy as it is: a passing read failure must never delete it. It was screened when uploaded.
        if prev_key and prev:
            c0 = Candidate(source=prev.get("source", ""), origin=prev.get("origin", ""), path=Path(prev.get("origin", "")),
                           title="", root_id=prev.get("root_id", ""))
            c0.key, c0.md_sha = prev_key, prev.get("md_sha", "")
            keep.append(c0)

    def collect_text(name: str, rid: str, origin: str, title: str, text: str, where: Path, mode: str = "skip") -> None:
        """A document that arrives as text (clinical catalogue): screen it whole, split only for upload size."""
        src_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if len(text.strip()) < MIN_TEXT_CHARS:
            report.skip("too_little_text_or_scan", where)
            return
        base = Candidate(source=name, origin=origin, path=where, title=title, root_id=rid)
        prev_keys = [k for k, v in items.items() if v.get("root_id") == rid and (v.get("origin") == origin
                     or str(v.get("origin", "")).startswith(origin + "#p"))]
        fp = f"{fingerprint}:{mode}"
        want = admission_metadata(report.admissions.get(origin))
        cur_label_sha = report.label_shas.get(origin, "")
        label_changed = bool(prev_keys) and _stored_label_differs([items[k] for k in prev_keys], want, cur_label_sha)
        if label_changed:
            report.label_changes_detected += 1
        stale = bool(prev_keys) and any(items[k].get("meta", {}) != want for k in prev_keys)
        refresh_this = False
        if prev_keys and stale and not label_changed and report.refresh_left > 0 and all(items[k].get("src_sha") == src_sha for k in prev_keys):
            report.refresh_left -= 1  # --refresh-metadata: re-send this unchanged item (once) to add its metadata
            refresh_this = True
        if prev_keys and not refresh_this and not label_changed and all(items[k].get("fp") == fp and items[k].get("src_sha") == src_sha for k in prev_keys):
            for k in prev_keys:  # unchanged and screened under the same rules: keep as is
                c0 = Candidate(source=name, origin=items[k].get("origin", origin), path=where, title=title, root_id=rid)
                c0.key, c0.md_sha = k, items[k].get("md_sha", "")
                keep.append(c0)
            report.include(name)
            return
        screened = no_filter_screen(base, text, report) if mode == "off" else \
            screen(base, text, report, mode, origin_is_catalogue_id=True)
        if screened is None:
            report.refused_keys.update(prev_keys)
            return
        title, text = base.title, screened
        pieces = split_for_upload(text)
        for i, piece in enumerate(pieces, 1):
            o = origin if len(pieces) == 1 else f"{origin}#p{i}"
            t = title if len(pieces) == 1 else f"{title} (part {i} of {len(pieces)})"
            c = Candidate(source=name, origin=o, path=where, title=t, root_id=rid, admission=report.admissions.get(origin))
            c.meta = admission_metadata(c.admission)
            if base.shown_origin:
                c.shown_origin = base.shown_origin if len(pieces) == 1 else f"{base.shown_origin}#p{i}"
            md = build_markdown(c, piece, synced_at)
            c.markdown, c.md_sha = md, hashlib.sha256(md.encode("utf-8")).hexdigest()
            c.key = safe_key(name, o, t, rid)
            c._fp, c._src_sha = fp, src_sha  # type: ignore[attr-defined]
            c._label_sha = cur_label_sha     # type: ignore[attr-defined]
            c.refresh = refresh_this
            c.label_changed = label_changed
            c.content_sha = body_sha(c, piece)
            prev = items.get(c.key)
            if prev and prev.get("fp") != fp and same_outcome_after_rescreen(
                    prev, c, legacy_same_source=mode in ("skip", "off") and prev.get("src_sha") == src_sha
                    # the old copy must also have been sent whole: its stored fp ends with the mode it was sent in
                    and str(prev.get("fp", "")).rsplit(":", 1)[-1] in ("skip", "off")):
                c.unchanged_text = True
                c.md_sha = prev.get("md_sha", c.md_sha)
                upd = {"fp": fp, "content_sha": c.content_sha, "src_sha": src_sha}
                if cur_label_sha:
                    upd["label_sha"] = cur_label_sha
                report.rescreen_updates[c.key] = upd
            keep.append(c)
        report.include(name)

    for src in config.get("sources", []):
        name = src.get("source")
        if name not in VALID_SOURCES:
            raise FailClosed(f"Unknown source name in config: {name!r}")
        if only_source and name != only_source:
            continue
        if not src.get("enabled", True):
            continue
        kind = src.get("kind", "folder")
        mode = src.get("patient_match", "skip")
        if mode not in ("skip", "redact", "off") or (mode != "skip" and kind != "rag_store"):
            raise FailClosed(f"patient_match {mode!r} not allowed for {name} ({kind}): only the clinical catalogue may use redact/off")
        if mode == "off" and not src.get("require_source_under"):
            raise FailClosed('patient_match "off" needs "require_source_under" (Josh\'s Drive folder rule)')
        root = Path(os.path.expandvars(src.get("root", "")))
        rid = root_id(name, str(root))  # from the configured path, so it stays stable
        if not src.get("root") or not root.is_dir():
            report.missing_roots.append(f"{name}: {root}")
            continue
        # The configured folder may itself be a link or junction (the clinical library is): work from its real
        # location so every path below it, and each document's origin, is measured from the same place.
        configured, root = root, root.resolve()
        if kind == "rag_store":
            gen = latest_generation(root, src)
            catalogue_root = root
            if gen is not None:
                seen_gens = state.setdefault("clinical_generations", {})
                if seen_gens.get(rid, "") > gen.name:
                    raise FailClosed("Newest clinical generation is older than the one last synced (rolled back?); nothing read")
                seen_gens[rid] = gen.name
                root = gen.resolve()
                report.generation = gen.name
            prev_by_origin: dict[str, list[dict[str, Any]]] = {}
            for v in items.values():
                if v.get("root_id") == rid:
                    prev_by_origin.setdefault(str(v.get("origin", "")).split("#p")[0], []).append(v)
            for did, title, text in rag_store_documents(
                    root, src, report, route, grant, catalogue_root if gen is not None else None,
                    prev_by_origin=prev_by_origin):
                if limit is not None and len(keep) >= limit:
                    break
                report.seen += 1
                collect_text(name, rid, did, title, text, Path(did), mode)
            readable_sources.add(rid)  # the catalogue was read; documents no longer in it are removed
            # Re-bucketed or flagged documents come out first, never held back by the delete guard.
            for k, v in items.items():
                o = str(v.get("origin", ""))
                if v.get("root_id") != rid:
                    continue
                if o in report.josh_hold_origins or o.split("#p")[0] in report.josh_hold_origins:
                    report.josh_hold_keys.add(k)
                elif o in report.refused_origins or o.split("#p")[0] in report.refused_origins:
                    report.refused_keys.add(k)
                elif o in report.guarded_origins or o.split("#p")[0] in report.guarded_origins:
                    report.guarded_keys.add(k)
                elif o in report.held_origins or o.split("#p")[0] in report.held_origins:
                    report.label_refused_keys.add(k)
            continue
        if kind == "folder":
            if _segment_excluded(configured) or _segment_excluded(root):
                raise FailClosed(f"Configured root is inside a hard-excluded folder: {name}")
            paths = iter_source_files(root, src.get("exclude", []))
        elif kind == "router":
            paths = router_paths(root, src, report)
        else:
            raise FailClosed(f"Unknown source kind: {kind!r}")
        seen_before = report.seen
        root_had_items = any(v.get("root_id") == rid for v in items.values())
        allowed_ext = {e.lower() for e in src.get("extensions", sorted(SUPPORTED_EXT))} & SUPPORTED_EXT
        folder_ok, folder_why = may_publish({"kind": "folder"}, route, grant)
        for path in paths:
            if limit is not None and len(keep) >= limit:
                break
            report.seen += 1
            if _file_excluded(path):
                report.skip("excluded_file_type", path)
                continue
            if path.suffix.lower() not in allowed_ext:
                report.skip("unsupported_type", path)
                continue
            try:
                st = _io(path).stat()
            except OSError as exc:
                report.skip("unreadable_not_found" if isinstance(exc, FileNotFoundError) else "unreadable", path)
                prev_key = by_origin.get((rid, str(path.relative_to(root)).replace("\\", "/"))) if kind == "folder" else None
                keep_previous(prev_key, items.get(prev_key) if prev_key else None)
                continue
            origin = str(path.relative_to(root)).replace("\\", "/")
            prev_key = by_origin.get((rid, origin))
            if not folder_ok and prev_key:
                # Hold legacy folder items across early skips (too_large / too_little_text_or_scan) too;
                # screen() below still adds to refused_keys, which always overrides this hold for PHI/secrets.
                report.label_refused_keys.add(prev_key)
            if st.st_size > MAX_SOURCE_BYTES:
                report.skip("too_large", path)
                continue
            c = Candidate(source=name, origin=origin, path=path, title=path.stem, root_id=rid)
            # Unchanged since the last run AND the screening rules are the same: reuse the previous decision
            # only if unlabelled folder admission permits it (otherwise fall through to refusal below).
            prev = items.get(prev_key) if prev_key else None
            refresh_this = False
            if (folder_ok and prev and prev.get("fp") == fingerprint and prev.get("mtime") == int(st.st_mtime) and prev.get("size") == st.st_size
                    and prev.get("meta", {}) != admission_metadata({"kind": "folder"}) and report.refresh_left > 0):
                report.refresh_left -= 1  # --refresh-metadata: re-send this unchanged document once to add its label
                refresh_this = True
            if folder_ok and prev and not refresh_this and prev.get("fp") == fingerprint and prev.get("mtime") == int(st.st_mtime) and prev.get("size") == st.st_size:
                c.key, c.md_sha = prev_key, prev.get("md_sha", "")
                keep.append(c)
                report.include(name)
                continue
            try:
                text = extractor(_io(path))
            except FailClosed:
                raise
            except NoExtractor:
                report.skip("no_pdf_extractor", path)
                keep_previous(prev_key, prev)
                continue
            except Exception:
                report.skip("extract_failed", path)
                keep_previous(prev_key, prev)
                continue
            if len(text.strip()) < MIN_TEXT_CHARS:
                report.skip("too_little_text_or_scan", path)
                continue
            if screen(c, text, report) is None:
                if prev_key:
                    report.refused_keys.add(prev_key)  # removing refused content is never held back by the delete guard
                continue
            if not folder_ok:
                report.skip(folder_why, path)
                if prev_key:
                    report.label_refused_keys.add(prev_key)  # hold legacy items unless --allow-label-deletes; never upload
                continue
            md = build_markdown(c, text, synced_at)
            if len(md.encode("utf-8")) > MAX_MARKDOWN_BYTES:
                report.skip("markdown_too_large", path)
                continue
            c.markdown = md
            c.admission = {"kind": "folder"}
            c.meta = admission_metadata(c.admission)
            c.refresh = refresh_this
            c.md_sha = hashlib.sha256(md.encode("utf-8")).hexdigest()
            c.key = safe_key(name, origin, c.title, rid)
            c._mtime = int(st.st_mtime)  # type: ignore[attr-defined]
            c._size = st.st_size         # type: ignore[attr-defined]
            c._fp = fingerprint          # type: ignore[attr-defined]
            c._src_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()  # type: ignore[attr-defined]
            c.content_sha = body_sha(c, text)
            same = items.get(c.key)
            if same and same.get("fp") != fingerprint and same_outcome_after_rescreen(
                    same, c, legacy_same_source=same.get("mtime") == c._mtime and same.get("size") == c._size):
                c.unchanged_text = True
                c.md_sha = same.get("md_sha", c.md_sha)
                report.rescreen_updates[c.key] = {"fp": fingerprint, "content_sha": c.content_sha, "src_sha": c._src_sha,
                                                  "mtime": c._mtime, "size": c._size}
            keep.append(c)
            report.include(name)
        # A root that suddenly yields nothing (unmounted, empty Drive placeholder) never empties its part of the copy.
        # (Only when no files were there at all: if screening dropped every file, its old items must be deleted.)
        # A router whose catalogue was read is readable even if every entry was refused (refused items get deleted).
        if kind != "router" and report.seen == seen_before and root_had_items:
            report.missing_roots.append(f"{name}: {root} (no documents found)")
        else:
            readable_sources.add(rid)
    return keep, readable_sources


# --------------------------------------------------------------------------------------------- cf CLI

MAX_WORKERS = 8
DEFAULT_WORKERS = 4


def parse_item_id(out: str) -> str:
    """Pull the item id out of `cf ai-search items upload` output; "" when it is not there.

    The CLI may print bare JSON, an API envelope ({"result": {...}}), or JSON after a line of text, so look through
    wrappers and accept the usual spellings. Only a JSON field counts: never guess an id from free text."""
    text = (out or "").strip()
    candidates = [text]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        queue = [data]
        while queue:
            node = queue.pop(0)
            if isinstance(node, list):
                queue.extend(node[:1])
            elif isinstance(node, dict):
                for field_name in ("id", "item_id", "itemId"):
                    val = node.get(field_name)
                    if isinstance(val, (str, int)) and str(val):
                        return str(val)
                queue.extend(v for k, v in node.items() if k in ("result", "item", "data", "items") and isinstance(v, (dict, list)))
        return ""
    return ""


def resolve_cf_argv(cf: str) -> list[str]:
    """Run npm's cf.cmd shim through node directly. A .cmd file goes through cmd.exe, which splits or eats
    metadata containing & | < > ^ % or quotes (14 Dec: 82 titles failed that way, never reaching Cloudflare)."""
    if cf.lower().endswith((".cmd", ".bat")):
        js = Path(cf).parent / "node_modules" / "cf" / "bin" / "cf"
        node = shutil.which("node")
        if js.is_file() and node:
            return [node, str(js)]
    return [cf]


class CfClient:
    def __init__(self, instance: str, cf_bin: str | None = None, namespace: str = "default"):
        self.instance = instance
        self.namespace = namespace
        self.cf = cf_bin or shutil.which("cf") or shutil.which("cf.cmd")
        if not self.cf:
            raise FailClosed("Cloudflare CLI `cf` not found on PATH")
        self.argv0 = resolve_cf_argv(self.cf)

    def _run(self, args: list[str], *alternates: list[str]) -> str:
        last = ""
        for cmd_args in [args, *alternates]:
            for retry in range(3):
                res = subprocess.run([*self.argv0, *cmd_args], capture_output=True, text=True, check=False)
                if res.returncode == 0:
                    return res.stdout
                last = (res.stderr or res.stdout or "").strip()[:300]
                if re.search(r"unknown (?:argument|option)|unexpected argument|non-option arguments", last, re.I):
                    break  # try the next flag spelling
                time.sleep(3 * (retry + 1))
        raise RuntimeError(f"cf {' '.join(args[:3])} failed: {last}")

    def upload(self, md_path: Path, metadata: dict[str, str]) -> str:
        meta = json.dumps(metadata, separators=(",", ":"))
        out = self._run(
            # cf CLI checked on the PC 13 Dec: --name (namespace), --id (instance) and --search exist; --namespace,
            # --instance-id and --key do not.
            ["ai-search", "items", "upload", self.instance, "--name", self.namespace, "--file", str(md_path), "--metadata", meta],
            ["ai-search", "items", "upload", "--id", self.instance, "--name", self.namespace, "--file", str(md_path), "--metadata", meta],
        )
        return parse_item_id(out)

    def find_ids(self, key: str) -> list[str]:
        out = self._run(
            ["ai-search", "items", "list", "--id", self.instance, "--name", self.namespace, "--search", key],
            ["ai-search", "items", "list", self.instance, "--name", self.namespace, "--search", key],
        )
        try:
            rows = json.loads(out)
        except json.JSONDecodeError as exc:
            # Unknown is not "absent": the caller must keep its record rather than forget a possibly live item.
            raise RuntimeError("cf items list returned unreadable output") from exc
        if isinstance(rows, dict):
            rows = rows.get("result", [])
        found: list[str] = []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("key") == key:
                cid = str(row.get("id") or "")
                if cid and cid not in found:
                    found.append(cid)
        return found

    def find_id(self, key: str) -> str:
        ids = self.find_ids(key)
        return ids[0] if ids else ""

    def public_endpoint_off(self) -> bool:
        """True only when the instance config says the public endpoint is disabled. Unknown counts as not off."""
        try:
            out = self._run(
                ["ai-search", "get", self.instance, "--name", self.namespace],
                ["ai-search", "get", self.instance],
            )
            data = json.loads(out)
        except (RuntimeError, json.JSONDecodeError):
            return False
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        params = data.get("public_endpoint_params") if isinstance(data, dict) else None
        if isinstance(params, dict) and params.get("enabled") is False:
            return True
        # A never-configured public endpoint may be reported without params; then the id must be absent too.
        return isinstance(data, dict) and params is None and not data.get("public_endpoint_id")

    def delete(self, item_id: str) -> None:
        try:
            self._delete(item_id)
        except RuntimeError as exc:
            if not re.search(r"not.?found|404|does not exist", str(exc), re.I):
                raise

    def _delete(self, item_id: str) -> None:
        self._run(
            ["ai-search", "items", "delete", item_id, "--id", self.instance, "--name", self.namespace, "--force"],
            ["ai-search", "items", "delete", self.instance, item_id, "--name", self.namespace, "--force"],
        )


# --------------------------------------------------------------------------------------------- plan + apply

def plan(keep: list[Candidate], readable: set[str], state: dict[str, Any], report: Report,
         max_tokens: int | None = None) -> tuple[list[Candidate], list[str]]:
    items = state.setdefault("items", {})
    keep_keys = {c.key for c in keep}
    # Only a changed text means upload again. A missing metadata field on an item already in the cloud is NOT a change (the
    # gateway reads such items as legacy); --refresh-metadata N re-sends at most N of them per run, within --max-tokens.
    uploads = [c for c in keep if c.markdown and not c.refresh and not c.unchanged_text
               and (c.label_changed or items.get(c.key, {}).get("md_sha") != c.md_sha)]
    # A document re-screened under new rules whose text and label are unchanged is not re-sent (apply() refreshes its record).
    report.rescreened_in_place = sum(1 for c in keep if c.unchanged_text)
    spent = int(sum(len(c.markdown.encode("utf-8")) for c in uploads) / BYTES_PER_TOKEN)
    for c in keep:
        if c.markdown and c.refresh:
            cost = int(len(c.markdown.encode("utf-8")) / BYTES_PER_TOKEN) + 1
            if max_tokens is not None and spent + cost > max_tokens:
                continue  # over budget: stays as it is, picked up by a later run
            spent += cost
            uploads.append(c)
            report.refreshed += 1
    report.unchanged = len(keep) - len(uploads)
    # Only delete items whose source root was readable this run (an offline Drive must not empty the copy).
    deletes = [k for k, v in items.items() if k not in keep_keys and k not in report.josh_hold_keys and v.get("root_id") in readable]
    report.to_upload, report.to_delete = len(uploads), len(deletes)
    report.label_deletes_pending = sum(1 for k in deletes if k in report.label_refused_keys and k not in report.refused_keys)
    report.guarded_pending = sum(1 for k in deletes if k in report.guarded_keys)
    report.tokens_to_upload = int(sum(len(c.markdown.encode("utf-8")) for c in uploads) / BYTES_PER_TOKEN) + 1 if uploads else 0
    return uploads, deletes


def only_listed(keep: list[Candidate], path: Path) -> list[Candidate]:
    """The candidates whose catalogue id is in the file. A list that is empty, unreadable or names a document that didn't pass
    every check stops the run, so a small upload never quietly does less, or more, than its list says."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise FailClosed(f"--only-doc-ids can't be read: {type(exc).__name__}") from exc
    wanted = {ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")}
    if not wanted:
        raise FailClosed("--only-doc-ids lists no documents")
    listed = [c for c in keep if c.source == "clinical_library" and c.origin.split("#p")[0] in wanted]
    missing = len(wanted - {c.origin.split("#p")[0] for c in listed})
    if missing:
        raise FailClosed(f"--only-doc-ids: {missing} of {len(wanted)} listed documents aren't ready to send; nothing sent")
    return listed


def _document(origin: Any) -> str:
    return str(origin or "").split("#p")[0]


def replaced_copies(keep: list[Candidate], state: dict[str, Any]) -> list[str]:
    """Online copies of the listed documents that this run's files don't overwrite: the old title, or a part no longer needed.
    They hold the old text, so they go once the new copy of that document is up."""
    ours = [c for c in keep if c.source == "clinical_library"]
    docs, keys = {_document(c.origin) for c in ours}, {c.key for c in ours}
    return [k for k, v in state.get("items", {}).items()
            if v.get("source") == "clinical_library" and _document(v.get("origin")) in docs and k not in keys]


def check_proven(uploads: list[Candidate], path: Path | None, program: Path | None = None,
                 state: dict[str, Any] | None = None, deletes: list[str] | None = None,
                 refused_keys: set[str] | None = None) -> None:
    """Josh, 26 Dec 2026: "never upload until everything is perfected". A clinical document goes up (or is removed on a
    non-refused catalogue change) only with the proof written by the whole-library check (finish_check.py, in
    clinical-rag-mcp), and only word for word as that check read it. Any difference, in one document or in this program,
    stops the whole run. Immediate PHI/secret/B3 removals (in `refused_keys`) stay allowed without --proven."""
    ours = [c for c in uploads if c.source == "clinical_library"]
    items = (state or {}).get("items", {})
    refused = refused_keys or set()
    clinical_deletes = [k for k in (deletes or []) if k not in refused and items.get(k, {}).get("source") == "clinical_library"]
    if not ours and not clinical_deletes:
        return
    if path is None:
        raise FailClosed("--proven is missing: clinical library changes go ahead only after the whole-library check has passed; nothing sent or deleted")
    try:
        proof = json.loads(path.read_text(encoding="utf-8-sig"))
        ready, bodies, made_by, keys = proof["ready"], proof["bodies"], proof["program_sha256"], proof["keys"]
        left_ok = set(proof["left_online"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FailClosed(f"--proven can't be read: {type(exc).__name__}; nothing sent or deleted") from exc
    if ready is not True or not isinstance(bodies, dict) or not isinstance(keys, dict):
        raise FailClosed("--proven doesn't say the library passed; nothing sent or deleted")
    # The checker hashes this file and a closing zero byte.
    if made_by != hashlib.sha256((program or Path(__file__)).read_bytes() + b"\0").hexdigest():
        raise FailClosed("--proven was made with another version of this program; run the check again. Nothing sent or deleted")
    if ours:
        changed = sum(1 for c in ours if not c.content_sha or bodies.get(c.origin) != c.content_sha)
        if changed:
            raise FailClosed(f"--proven: {changed} of {len(ours)} documents differ from what was checked; run the check again. Nothing sent")
        # An online copy is overwritten only under the same name. Another name, or another library folder in the settings, would
        # leave the old text online beside the new.
        if renamed := sum(1 for c in ours if keys.get(c.origin) != c.key):
            raise FailClosed(f"--proven: {renamed} of {len(ours)} files have another online name than was checked; is the library folder in the settings the same? Nothing sent")
        known, roots = {_document(o) for o in bodies}, {c.root_id for c in ours}
        old = {k: v for k, v in items.items() if v.get("source") == "clinical_library"}
        if elsewhere := sum(1 for v in old.values() if v.get("root_id") not in roots):
            raise FailClosed(f"--proven: {elsewhere} online copies were sent from another library folder and wouldn't be replaced; nothing sent")
        if unchecked := sum(1 for k, v in old.items() if _document(v.get("origin")) not in known and k not in left_ok):
            raise FailClosed(f"--proven: {unchecked} online copies would stay as they are and weren't checked; nothing sent")
    if kept_clash := sum(1 for k in clinical_deletes if k in left_ok):
        raise FailClosed(f"--proven: {kept_clash} clinical delete(s) are marked left_online in proven.json; nothing deleted")


def apply(uploads: list[Candidate], deletes: list[str], state: dict[str, Any], report: Report, client: CfClient,
          max_tokens: int, allow_mass_delete: bool, state_path: Path, workers: int = 1,
          route: str | None = None, grant: bool = False, allow_label_deletes: bool = False,
          monthly_cap: int = FREE_MONTHLY_TOKENS, now: dt.datetime | None = None) -> None:
    items = state.setdefault("items", {})
    # Re-screened under the new rules, same text, same label: refresh the record in place (no upload, no cost).
    if report.rescreen_updates:
        for k, upd in report.rescreen_updates.items():
            if k in items:
                items[k].update(upd)
        save_state(state_path, state)
    # Last gate before anything leaves the PC: every upload must pass may_publish for this route (fails closed).
    admitted = []
    for c in uploads:
        if may_publish(c.admission, route, grant, report.approvals)[0]:
            admitted.append(c)
        else:
            report.admission_refused += 1
    uploads = admitted
    report.to_upload = len(uploads)
    report.tokens_to_upload = int(sum(len(c.markdown.encode("utf-8")) for c in uploads) / BYTES_PER_TOKEN) + 1 if uploads else 0

    def _queue_pending_delete(stale_id: str) -> None:
        if not stale_id:
            return
        pending = state.setdefault("pending_deletes", [])
        if stale_id not in pending:
            pending.append(stale_id)

    def _drop_pending_delete(stale_id: str) -> None:
        pending = state.get("pending_deletes")
        if isinstance(pending, list) and stale_id in pending:
            pending.remove(stale_id)
            if not pending:
                state.pop("pending_deletes", None)

    def _find_all_ids(key: str) -> list[str]:
        if hasattr(client, "find_ids") and callable(client.find_ids):
            return [str(i) for i in (client.find_ids(key) or []) if i]
        one = client.find_id(key)
        return [str(one)] if one else []

    def _find_replacement_id(key: str, exclude_ids: str | set[str] | list[str] | tuple[str, ...]) -> str:
        excluded: set[str] = {exclude_ids} if isinstance(exclude_ids, str) else {str(i) for i in exclude_ids if i}
        excluded.discard("")
        for cid in _find_all_ids(key):
            if cid not in excluded:
                return cid
        return ""

    tried_pending_deletes: set[str] = set()
    tried_pending_replacements: set[str] = set()

    def delete_key(k: str) -> None:
        try:
            entry = items[k]
            pending_old = str(entry.get("pending_old_id") or "")
            pending_rep = bool(entry.get("pending_replacement"))
            known_id = str(entry.get("item_id") or "")
            superseded: list[str] = [str(i) for i in (entry.get("superseded_ids") or []) if i]
            if pending_old and pending_old not in superseded:
                superseded.append(pending_old)
            superseded_set = set(superseded) | {str(i) for i in (state.get("pending_deletes") or []) if i}
            targets: list[str] = []
            if known_id:
                targets.append(known_id)
            if not known_id or pending_old or pending_rep:
                for cid in _find_all_ids(k):
                    if cid not in targets:
                        targets.append(cid)
            if pending_old and pending_old not in targets:
                targets.append(pending_old)
            replacement_unresolved = bool(
                (pending_old or pending_rep) and not known_id and not any(cid not in superseded_set for cid in targets)
            )
            # Persist every discovered copy to pending_deletes before deleting so an error mid-loop never orphans a copy.
            if len(targets) > 1 or pending_old or pending_rep:
                for cid in targets:
                    _queue_pending_delete(cid)
                save_state(state_path, state)
            failed_any = False
            for cid in targets:
                tried_pending_deletes.add(cid)
                try:
                    client.delete(cid)
                    _drop_pending_delete(cid)
                    if cid == pending_old:
                        entry.pop("pending_old_id", None)
                except RuntimeError:
                    _queue_pending_delete(cid)
                    failed_any = True
                    report.upload_errors += 1
            if replacement_unresolved:
                # Replacement upload never surfaced in lookup yet; retain superseded_ids so stale listings of an
                # already-deleted old copy are never mistaken for the replacement on a subsequent retry.
                entry["pending_replacement"] = True
                if superseded:
                    entry["superseded_ids"] = superseded
                report.upload_errors += 1
            elif not failed_any:
                items.pop(k, None)
                report.deleted += 1
            elif len(targets) > 1 or pending_old or pending_rep:
                # All failed IDs are durably recorded in pending_deletes for retry.
                items.pop(k, None)
        except RuntimeError:
            report.upload_errors += 1
        save_state(state_path, state)

    approved_origins = {d for d, r in report.admissions.items() if isinstance(r, dict) and r.get("owner_approved") is True}

    def is_approved(k: str) -> bool:
        return str(items.get(k, {}).get("origin", "")).split("#p")[0] in approved_origins

    # Content that screening refuses, explicit B3 and josh's exclusions come out first, before any guard or cap can stop the run.
    # An owner-approved item is never removed on label grounds.
    for k in [k for k in deletes if k in report.refused_keys and not is_approved(k)]:
        delete_key(k)
    deletes = [k for k in deletes if k not in report.refused_keys]
    # Other hard label refusals (missing/non-zero phi_flags, allowed_buckets, out-of-folder) are deleted too, but only after the
    # 20% per-root guard and the endpoint/token checks below, so a partial label loss cannot mass-delete.
    guarded = [k for k in deletes if k in report.guarded_keys and not is_approved(k)]
    # An item that went up under an owner approval (stored screening ends ":owner") and is no longer listed is HELD, not
    # deleted, so an edit to the list cannot silently remove it; --allow-label-deletes releases it.
    if not allow_label_deletes:
        stale = {k for k in guarded if str(items.get(k, {}).get("meta", {}).get("screening", "")).endswith(":owner")}
        report.owner_holds = len(stale)
        guarded = [k for k in guarded if k not in stale]
        deletes = [k for k in deletes if k not in stale]
    deletes = [k for k in deletes if k not in report.guarded_keys]
    # With an unknown route or no current grant nothing else is deleted: absent from the upload list is not "refused" (A2).
    if route not in ROUTES or (route == "private" and not grant):
        report.deletes_suppressed = len(deletes)
        report.to_delete = len(guarded)
        deletes = []
    # Items refused only by the new tier tightening (B2 on the public route) are held unless --allow-label-deletes is given.
    label_keys = {k for k in deletes if k in report.label_refused_keys}
    protected = {k for k in label_keys if str(items.get(k, {}).get("origin", "")).split("#p")[0] in approved_origins}
    held = (label_keys if not allow_label_deletes else protected)
    report.label_deletes_held = len(held)
    deletes = [k for k in deletes if k not in held]
    if not allow_mass_delete:
        per_root: dict[str, int] = {}
        for k in deletes + guarded:
            per_root[items[k].get("root_id", "")] = per_root.get(items[k].get("root_id", ""), 0) + 1
        for rid, n in per_root.items():
            total = sum(1 for v in items.values() if v.get("root_id") == rid)
            # Small folders get the guard too: wiping every item of a folder always needs --allow-mass-delete.
            if n > MASS_DELETE_FRACTION * total and (n > 2 or n == total):
                raise FailClosed(f"Would delete {n} of {total} cloud items from one folder (>20%); rerun with --allow-mass-delete if intended")
    if (uploads or guarded) and not client.public_endpoint_off():
        raise FailClosed("Could not confirm the AI Search instance has its public endpoint OFF; nothing sent")
    if report.tokens_to_upload > max_tokens:
        raise FailClosed(f"Upload is about {report.tokens_to_upload:,} tokens, over --max-tokens {max_tokens:,}; nothing sent")
    month_used = month_tokens_used(state, now)
    monthly_cap = min(monthly_cap, monthly_ceiling(now))  # a run that crosses into a new month loses a one-off ceiling
    if uploads and month_used + report.tokens_to_upload > monthly_cap:
        raise FailClosed(f"Upload (about {report.tokens_to_upload:,} tokens) plus {month_used:,} already used this month (Perth) is over "
                         f"--monthly-token-cap {monthly_cap:,}; nothing sent")
    state_lock = threading.Lock()  # guards items, report counters and every state write
    workers = max(1, min(int(workers), MAX_WORKERS))

    def upload_one(c: Candidate, tmp: str) -> None:
        try:
            with state_lock:
                known = c.key in items
                prev_entry = items.get(c.key, {})
                old_id = prev_entry.get("item_id") or ""
                prev_pending_old = prev_entry.get("pending_old_id") or ""
                prev_superseded = [str(i) for i in (prev_entry.get("superseded_ids") or []) if i]
                pending_del_snap = {str(i) for i in (state.get("pending_deletes") or []) if i}
            if known and not old_id:
                pre_excluded = {x for x in (prev_pending_old, *prev_superseded) if x} | pending_del_snap
                old_id = _find_replacement_id(c.key, pre_excluded)
                if prev_pending_old and not old_id:
                    # Previous replacement ID is still unresolved; defer uploading another version
                    # so two unresolved uploads can never share one pending_old_id.
                    with state_lock:
                        tried_pending_replacements.add(c.key)
                        report.upload_errors += 1
                        save_state(state_path, state)
                    return
            # Reserve tentative spend before calling client.upload so a client-side timeout after server ingest
            # is never undercounted against the monthly ceiling.
            est_tokens = int(len(c.markdown.encode("utf-8")) / BYTES_PER_TOKEN) + 1
            with state_lock:
                by_month = state.setdefault("tokens_by_month", {})
                by_month[perth_month(now)] = month_tokens_used(state, now) + est_tokens
                save_state(state_path, state)
            p = Path(tmp) / c.key
            p.write_text(c.markdown, encoding="utf-8")
            item_id = client.upload(p, {
                "title": c.title[:120], "source": c.source, "origin": (c.shown_origin or c.origin)[:400], "synced_at": state["synced_at"],
                **c.meta,
            })
            p.unlink(missing_ok=True)
            # Record the replacement (and durably queue old_id for cleanup or later ID resolution) before deleting
            # old_id so neither a delete error nor an unresolved replacement ID ever loses track of stale content.
            unresolved_old_id = old_id or prev_pending_old
            all_superseded = list(dict.fromkeys([*prev_superseded, *(x for x in (prev_pending_old, old_id) if x)]))
            with state_lock:
                entry = {
                    "source": c.source, "root_id": c.root_id, "origin": c.origin, "md_sha": c.md_sha, "item_id": item_id or "",
                    "mtime": getattr(c, "_mtime", 0), "size": getattr(c, "_size", 0), "fp": getattr(c, "_fp", ""),
                    "src_sha": getattr(c, "_src_sha", ""), "content_sha": c.content_sha, "meta": dict(c.meta),
                }
                lsha = getattr(c, "_label_sha", "")
                if lsha:
                    entry["label_sha"] = lsha
                if not item_id and unresolved_old_id:
                    entry["pending_old_id"] = unresolved_old_id
                    if all_superseded:
                        entry["superseded_ids"] = all_superseded
                    tried_pending_replacements.add(c.key)
                    if prev_pending_old and old_id and prev_pending_old != old_id:
                        _queue_pending_delete(prev_pending_old)
                items[c.key] = entry
                if item_id:
                    for stale in (old_id, prev_pending_old):
                        if stale and stale != item_id:
                            _queue_pending_delete(stale)
                report.uploaded += 1
                save_state(state_path, state)
            # Always upload first and delete the old copy only after the replacement is live (same id = replaced in place).
            # If client.upload fails above, old_id and items[c.key] stay untouched so nothing disappears online.
            if old_id and item_id and item_id != old_id:
                with state_lock:
                    tried_pending_deletes.add(old_id)
                client.delete(old_id)
                with state_lock:
                    _drop_pending_delete(old_id)
                    save_state(state_path, state)
            if not item_id:
                with state_lock:
                    post_excluded = set(all_superseded) | {str(i) for i in (state.get("pending_deletes") or []) if i}
                    if unresolved_old_id:
                        post_excluded.add(unresolved_old_id)
                try:
                    found = _find_replacement_id(c.key, post_excluded)
                except RuntimeError:
                    found = ""
                if found:
                    with state_lock:
                        items[c.key]["item_id"] = found
                        items[c.key].pop("pending_old_id", None)
                        items[c.key].pop("superseded_ids", None)
                        if unresolved_old_id and found != unresolved_old_id:
                            _queue_pending_delete(unresolved_old_id)
                            tried_pending_deletes.add(unresolved_old_id)
                        save_state(state_path, state)
                    if unresolved_old_id and found != unresolved_old_id:
                        client.delete(unresolved_old_id)
                        with state_lock:
                            _drop_pending_delete(unresolved_old_id)
                            save_state(state_path, state)
                elif unresolved_old_id:
                    # Replacement ID could not be distinguished from old_id yet; keep pending_old_id for retry.
                    with state_lock:
                        report.upload_errors += 1
                        save_state(state_path, state)
        except RuntimeError:
            with state_lock:
                report.upload_errors += 1
                save_state(state_path, state)

    with tempfile.TemporaryDirectory(prefix="libsync_") as tmp:
        if workers == 1 or len(uploads) <= 1:
            for c in uploads:
                upload_one(c, tmp)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for fut in [pool.submit(upload_one, c, tmp) for c in uploads]:
                    fut.result()
        # An old copy goes only when every file of its document is up, so a failed upload never leaves a gap.
        failed = {(c.root_id, _document(c.origin)) for c in uploads if items.get(c.key, {}).get("md_sha") != c.md_sha}
        deletes = [k for k in deletes if (items[k].get("root_id"), _document(items[k].get("origin"))) not in failed]
        for k in guarded + deletes:
            delete_key(k)
        # Retry ID resolution for any replacement from a prior run whose upload returned no ID and find_id failed.
        for k, entry in list(items.items()):
            if k in tried_pending_replacements or not isinstance(entry, dict):
                continue
            pending_old = entry.get("pending_old_id") or ""
            if not pending_old:
                continue
            excluded = {pending_old} | {str(i) for i in (entry.get("superseded_ids") or []) if i} | {
                str(i) for i in (state.get("pending_deletes") or []) if i
            }
            try:
                found = _find_replacement_id(k, excluded)
            except RuntimeError:
                found = ""
            if found:
                entry["item_id"] = found
                entry.pop("pending_old_id", None)
                entry.pop("superseded_ids", None)
                if found != pending_old:
                    _queue_pending_delete(pending_old)
            else:
                report.upload_errors += 1
            save_state(state_path, state)
        # Drain any old superseded item IDs left over from an earlier run whose delete failed after replacement upload.
        pending = list(state.get("pending_deletes") or [])
        if pending:
            live_ids = {v.get("item_id") for v in items.values() if isinstance(v, dict) and v.get("item_id")}
            for stale_id in pending:
                if stale_id in tried_pending_deletes:
                    continue
                if not stale_id or stale_id in live_ids:
                    _drop_pending_delete(stale_id)
                    continue
                try:
                    client.delete(stale_id)
                    _drop_pending_delete(stale_id)
                    report.deleted += 1
                except RuntimeError:
                    report.upload_errors += 1
                save_state(state_path, state)
    save_state(state_path, state)


# --------------------------------------------------------------------------------------------- state + main

def token_months_path(path: Path) -> Path:
    """A second record of tokens uploaded per month, kept beside the state file. If the state file is lost or reset, the
    month's count survives here, so the monthly cap still counts what was already sent."""
    return path.with_name(path.stem + "-tokens-by-month.json")


def _valid_months(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    return {str(m): v for m, v in value.items() if isinstance(v, int) and not isinstance(v, bool) and v > 0}


def _read_token_months(path: Path) -> dict[str, int] | None:
    """The spare counts. {} when there is no spare file or it is damaged (nothing to keep). None when it exists but
    can't be read just now (locked, say), so it must not be overwritten."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, UnicodeDecodeError):
        return {}  # none, or not UTF-8 (a hand edit saved as UTF-16, say): nothing to keep, so it gets rewritten
    except OSError:
        return None
    try:
        return _valid_months(json.loads(text))
    except ValueError:
        return {}


def _merge_months(into: dict[str, Any], other: dict[str, int]) -> None:
    """Keep the larger count for each month: counts only ever grow, so the larger one is the true lower bound."""
    for month, v in other.items():
        cur = into.get(month, 0)
        if not (isinstance(cur, int) and not isinstance(cur, bool)) or v > cur:
            into[month] = v


def load_state(path: Path) -> dict[str, Any]:
    state = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {"items": {}}
    saved = _read_token_months(token_months_path(path)) or {}
    if saved:
        _merge_months(state.setdefault("tokens_by_month", {}), saved)
    return state


def _replace(tmp: Path, path: Path, tries: int = 10) -> None:
    for attempt in range(tries):  # Windows: a reader or antivirus holding the file makes os.replace fail briefly
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.5 * (attempt + 1))


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tag = f"{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(4)}"
    tmp = path.with_name(f"{path.name}.{tag}.tmp")
    try:
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        _replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    months = _valid_months(state.get("tokens_by_month"))
    if not months:
        return
    side = token_months_path(path)
    existing = _read_token_months(side)
    if existing is None:
        return  # can't read it now (locked, say): leave it as it is rather than overwrite a higher count
    side_tmp = side.with_name(f"{side.name}.{tag}.tmp")
    try:
        merged: dict[str, Any] = dict(existing or {})
        _merge_months(merged, months)
        side_tmp.write_text(json.dumps(merged, indent=1, sort_keys=True), encoding="utf-8")
        _replace(side_tmp, side, tries=1)  # one try: a spare must never hold up an upload
    except OSError:
        # The state file above already holds the count; this copy is a spare.
        try:
            side_tmp.unlink(missing_ok=True)
        except OSError:
            pass


def write_local_report(state_dir: Path, report: Report) -> Path:
    """PC-only: which files were skipped and why. Never uploaded, never printed."""
    state_dir.mkdir(parents=True, exist_ok=True)
    p = state_dir / "last-run-skipped.tsv"
    with p.open("w", encoding="utf-8") as f:
        for reason, path in report.skipped_paths:
            f.write(f"{reason}\t{path}\n")
    return p


def summary(report: Report, applied: bool, month_before: int = 0) -> dict[str, Any]:
    # Only the part of this run that goes past the month's free allowance is paid, counting what earlier runs this
    # Perth month already used.
    before = max(0, month_before)
    billable = max(0, before + report.tokens_to_upload - FREE_TOKENS_PER_MONTH) - max(0, before - FREE_TOKENS_PER_MONTH)
    return {
        "mode": "apply" if applied else "dry-run",
        "files_seen": report.seen,
        "included_by_source": report.included,
        "clinical_label_sources": report.label_sources,
        "clinical_generation": report.generation,
        "label_conflicts_resolved": report.label_conflicts_resolved,
        "label_changes_detected": report.label_changes_detected,
        "held_label_changes_flagged": report.held_label_changes,
        "held_label_change_reasons": report.held_label_change_reasons,
        "held_by_josh_in_cloud": len(report.josh_hold_keys),
        "redacted_documents": report.redacted,
        "skipped_by_reason": report.skipped,
        "missing_roots": len(report.missing_roots),
        "unchanged": report.unchanged,
        "to_upload": report.to_upload,
        "to_delete": report.to_delete,
        "label_refused_deletes_would_remove": report.label_deletes_pending,
        "hard_label_deletes_guarded": report.guarded_pending,
        "label_refused_deletes_held": report.label_deletes_held,
        "owner_approved_deletes_held": report.owner_holds,
        "deletes_suppressed_no_route_or_grant": report.deletes_suppressed,
        "metadata_refreshed": report.refreshed,
        "rescreened_same_outcome_not_resent": report.rescreened_in_place,
        "warnings": report.warnings,
        "owner_approved_exceptions_loaded": sum(1 for v in report.approvals.values() if "private" in v),
        "refused_at_upload_gate": report.admission_refused,
        "uploaded": report.uploaded,
        "deleted": report.deleted,
        "errors": report.upload_errors,
        "estimated_tokens_to_upload": report.tokens_to_upload,
        "estimated_cost_usd_if_free_allowance_unused": round(billable / 1e6 * USD_PER_MILLION_TOKENS, 2),
        "tokens_used_this_month_before_run": before,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    ap.add_argument("--instance", default=DEFAULT_INSTANCE)
    ap.add_argument("--apply", action="store_true", help="upload (default is a dry run that sends nothing)")
    ap.add_argument("--source", choices=sorted(VALID_SOURCES), help="only this source")
    ap.add_argument("--limit", type=int, help="stop after this many included documents (for a first small test)")
    ap.add_argument("--only-doc-ids", type=Path, metavar="FILE",
                    help="send only the catalogue documents listed in this file, one id a line, and delete nothing; the run stops if an id isn't ready to send")
    ap.add_argument("--proven", type=Path, metavar="FILE",
                    help="proven.json from the whole-library check; needed to send any clinical document, and each must match it exactly")
    ap.add_argument("--max-tokens", type=int, default=None, help="cost cap for one run (default the owner ceiling, 52M, so a run may go past the free 5M into paid usage; or env LIBRARY_SYNC_MAX_TOKENS; never above the owner ceiling)")
    ap.add_argument("--monthly-token-cap", type=int, default=None,
                    help="cap on tokens uploaded per calendar month, Perth time, counted in the state file (default the owner ceiling, 52M, or env LIBRARY_SYNC_MONTHLY_TOKEN_CAP; never above it, except a one-off month in ONE_OFF_MONTHLY_CEILINGS)")
    ap.add_argument("--allow-mass-delete", action="store_true")
    ap.add_argument("--allow-label-deletes", action="store_true",
                    help="also delete items that are now refused by bucket/phi_flags labels (default off: they stay; still under the 20%% guard)")
    ap.add_argument("--release-write-hold", action="store_true",
                    help="explicit opt-in required to override the 21 Dec 2026 write-mode hold on --apply")
    ap.add_argument("--refresh-metadata", type=int, default=0, metavar="N",
                    help="re-send at most N unchanged items per run to add their cloud metadata (upload first, then delete the old copy; default 0 = none)")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help=f"parallel uploads (default {DEFAULT_WORKERS}, max {MAX_WORKERS})")
    args = ap.parse_args(argv)
    if not 1 <= args.workers <= MAX_WORKERS:
        ap.error(f"--workers must be 1 to {MAX_WORKERS}")
    from_setting = args.monthly_token_cap is None
    try:
        if args.max_tokens is None:
            args.max_tokens = env_token_cap("LIBRARY_SYNC_MAX_TOKENS")
        if args.monthly_token_cap is None:
            args.monthly_token_cap = env_token_cap("LIBRARY_SYNC_MONTHLY_TOKEN_CAP")
    except FailClosed as e:
        print(json.dumps({"ok": False, "fail_closed": str(e)}))
        return 3
    # The one-off month's higher ceiling has to be asked for on the command line, not left behind in a setting.
    if from_setting and args.monthly_token_cap > HARD_OWNER_TOKEN_CEILING:
        ap.error(f"LIBRARY_SYNC_MONTHLY_TOKEN_CAP must be 1 to {HARD_OWNER_TOKEN_CEILING:,} (the owner's hard spend ceiling)")
    for flag, val, top in (("--max-tokens", args.max_tokens, HARD_OWNER_TOKEN_CEILING),
                           ("--monthly-token-cap", args.monthly_token_cap, monthly_ceiling())):
        if not 1 <= val <= top:
            ap.error(f"{flag} must be 1 to {top:,} (the owner's hard spend ceiling)")

    if args.apply and WRITE_MODE_HOLD_ACTIVE and not args.release_write_hold:
        print(json.dumps({
            "ok": False,
            "fail_closed": "Write-mode hold (21 Dec 2026) is active; pass --release-write-hold to apply writes or deletes. Nothing sent or deleted",
        }))
        return 3

    lock = args.state_dir / "run.lock"
    args.state_dir.mkdir(parents=True, exist_ok=True)
    acquired = False
    for _attempt in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            acquired = True
            break
        except FileExistsError:
            try:
                age = time.time() - lock.stat().st_mtime
            except FileNotFoundError:
                continue
            if age < 6 * 3600:
                print(json.dumps({"ok": False, "error": "another run is in progress"}))
                return 2
            lock.unlink(missing_ok=True)
    if not acquired:
        print(json.dumps({"ok": False, "error": "another run is in progress"}))
        return 2
    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        state_path = args.state_dir / f"state-{args.instance}.json"
        state = load_state(state_path)
        state["synced_at"] = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
        report = Report()
        route, route_warnings = resolve_route(config, args.instance)
        report.warnings.extend(route_warnings)
        keep, readable = collect(config, state, report, state["synced_at"], args.source, args.limit, route=route,
                                 refresh_metadata=args.refresh_metadata)
        if args.only_doc_ids:
            keep = only_listed(keep, args.only_doc_ids)
        uploads, deletes = plan(keep, readable, state, report, args.max_tokens)
        month_before = month_tokens_used(state)
        if args.source or args.limit or args.only_doc_ids:
            # Partial runs never delete, except the old copies that a proven file replaces.
            deletes = replaced_copies(keep, state) if args.proven else []
            report.to_delete = len(deletes)
        if args.apply or args.proven:  # with a dry run, this says beforehand whether the real run would be allowed
            check_proven(uploads, args.proven, state=state, deletes=deletes, refused_keys=report.refused_keys)
        if args.apply:
            apply(uploads, deletes, state, report, CfClient(args.instance), args.max_tokens, args.allow_mass_delete, state_path, args.workers,
                  route=route, grant=current_grant(config, route),
                  allow_label_deletes=args.allow_label_deletes, monthly_cap=args.monthly_token_cap)
        local = write_local_report(args.state_dir, report)
        out = summary(report, args.apply, month_before)
        out["ok"] = report.upload_errors == 0
        out["pc_only_skip_report"] = str(local)
        print(json.dumps(out, indent=2))
        return 0 if out["ok"] else 1
    except FailClosed as exc:
        print(json.dumps({"ok": False, "fail_closed": str(exc)}))
        return 3
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
