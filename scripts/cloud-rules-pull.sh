#!/usr/bin/env bash
# Portable cloud rules pull: fetch main, verify it, install the rule files, write a receipt.
# Runs on a Linux cloud host (Hermes Cloud, OpenClaw Cloud, Paperclip VM) from a systemd timer or cron.
# Needs: bash, git, python3, curl. No PC, no secrets (GITHUB_TOKEN is optional and only raises API limits).
#
#   cloud-rules-pull.sh            fetch, verify, install if main changed, write the receipt
#   cloud-rules-pull.sh --check    verify and report what would change; install nothing
#   cloud-rules-pull.sh --status   print receipt age and lag; exit 0 fresh, 1 stale, 2 no receipt
#   cloud-rules-pull.sh --undo     restore the previous files from the last backup and hold updates
#   cloud-rules-pull.sh --resume   remove the hold left by --undo
#
# Config (environment, or a file at $CLOUD_RULES_CONF, default /etc/ai-rules-cloud/pull.conf, sourced as shell):
#   CLOUD_RULES_HOST         label written to the receipt (default: hostname)
#   CLOUD_RULES_STATE        state dir: clone, backups, receipt (default /var/lib/ai-rules-cloud)
#   CLOUD_RULES_TARGET_DIR   default install dir for every file (default /opt/ai-rules)
#   CLOUD_RULES_TARGETS      optional file of "<repo path> <absolute destination>" lines overriding the default
#                            destination for single files (blank lines and # comments ignored)
#   CLOUD_RULES_MAX_AGE_HOURS  --status reports stale beyond this receipt age (default 2)
#   CLOUD_RULES_HEALTH_CMD   optional canary check run (bash -c) after an install; exit 0 = healthy. On failure the files are
#                            restored from the backup, the commit is listed in $STATE/bad-commits (never retried) and the
#                            receipt says rolled-back. Later commits still install. Sees CLOUD_RULES_{STATE,TARGET_DIR,HOST,COMMIT}.
#   CLOUD_RULES_HEALTH_TIMEOUT  seconds allowed for the health check (default 120; a timeout counts as failure)
#   CLOUD_RULES_REPO         owner/name (default BigSimmo/ai-rules)
#   CLOUD_RULES_REMOTE       git URL (default https://github.com/$CLOUD_RULES_REPO)
#   CLOUD_RULES_API          API base (default https://api.github.com)
#   GITHUB_TOKEN             optional
# Nothing is installed unless ALL hold: the fetched commit is the tip of main according to the GitHub API,
# it arrived through a merged pull request or carries a verified signature, and the manifest hash computed
# from the fetched files equals the one GitHub Actions published as the `cloud-rules/manifest` status.
set -uo pipefail

CONF="${CLOUD_RULES_CONF:-/etc/ai-rules-cloud/pull.conf}"
# shellcheck disable=SC1090
[ -f "$CONF" ] && . "$CONF"
REPO="${CLOUD_RULES_REPO:-BigSimmo/ai-rules}"
REMOTE="${CLOUD_RULES_REMOTE:-https://github.com/$REPO}"
API="${CLOUD_RULES_API:-https://api.github.com}"
STATE="${CLOUD_RULES_STATE:-/var/lib/ai-rules-cloud}"
TARGET_DIR="${CLOUD_RULES_TARGET_DIR:-/opt/ai-rules}"
TARGETS="${CLOUD_RULES_TARGETS:-}"
HOST="${CLOUD_RULES_HOST:-$(hostname)}"
MAX_AGE_H="${CLOUD_RULES_MAX_AGE_HOURS:-2}"
HEALTH_CMD="${CLOUD_RULES_HEALTH_CMD:-}"
HEALTH_TIMEOUT="${CLOUD_RULES_HEALTH_TIMEOUT:-120}"
CLONE="$STATE/clone"
RECEIPT="$STATE/receipt.json"
MODE=pull
case "${1:-}" in
  "") ;; --check) MODE=check ;; --status) MODE=status ;; --undo) MODE=undo ;; --resume) MODE=resume ;;
  -h|--help) sed -n '2,33p' "$0"; exit 0 ;;
  *) echo "unknown option: $1" >&2; exit 64 ;;
esac

log() { echo "cloud-rules-pull: $*" >&2; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
api() { # GET path -> stdout JSON
  local auth=(); [ -n "${GITHUB_TOKEN:-}" ] && auth=(-H "Authorization: Bearer $GITHUB_TOKEN")
  curl -fsS --max-time 30 -H 'Accept: application/vnd.github+json' "${auth[@]}" "$API/repos/$REPO/$1"
}
py() { python3 -I "$@"; }
json_get() { py -c 'import json,sys; d=json.load(sys.stdin)
for k in sys.argv[1].split("."): d=d[int(k)] if k.isdigit() else d[k]
print(d)' "$1"; }

mkdir -p "$STATE" || { log "cannot create $STATE"; exit 70; }

# ---------------------------------------------------------------- status / resume (no lock, no network needed)
if [ "$MODE" = status ]; then
  [ -f "$RECEIPT" ] || { echo "STALE: no receipt at $RECEIPT (never installed)"; exit 2; }
  py - "$RECEIPT" "$MAX_AGE_H" <<'PY'
import json, sys, datetime
r = json.load(open(sys.argv[1])); limit = float(sys.argv[2])
t = lambda s: datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)
n = datetime.datetime.now(datetime.timezone.utc)
chk = (n - t(r['checked_utc'])).total_seconds() / 3600
ins = (n - t(r['installed_utc'])).total_seconds() / 3600
hold = r.get('hold', False)
stale = chk > limit or r.get('status') not in ('installed', 'unchanged') or hold
print(f"{'STALE' if stale else 'FRESH'}: host={r['host']} commit={r['commit'][:12]} status={r['status']}"
      f"{' HOLD(undo)' if hold else ''} last_check_age_h={chk:.1f} installed_age_h={ins:.1f} limit_h={limit:g} manifest={r['manifest_sha256'][:12]}")
sys.exit(1 if stale else 0)
PY
  exit $?
fi
if [ "$MODE" = resume ]; then rm -f "$STATE/HOLD"; log "hold removed; next run installs main"; exit 0; fi

exec 9>"$STATE/lock"
if [ -z "${CLOUD_RULES_LOCKED:-}" ] && command -v flock >/dev/null; then
  flock -n 9 || { log "another run is active"; exit 75; }
fi
export CLOUD_RULES_LOCKED=1

write_receipt() { # status commit manifest [files-json-file] [extra-json]
  py - "$RECEIPT" "$1" "$2" "$3" "${4:-}" "$HOST" "$(now)" "${5:-}" <<'PY'
import json, sys, os
path, status, commit, manifest, files, host, ts, extra = sys.argv[1:9]
prev = json.load(open(path)) if os.path.exists(path) else {}
r = dict(prev)
rb = status == 'rolled-back'  # a rolled-back commit is recorded as bad_commit; commit stays the one still installed
if rb:
    r['bad_commit'] = commit
r.update(schema=1, host=host, status=status, commit=prev.get('commit', '') if rb else commit or prev.get('commit', ''),
         manifest_sha256=manifest or prev.get('manifest_sha256', ''), checked_utc=ts,
         hold=os.path.exists(os.path.join(os.path.dirname(path), 'HOLD')))
if status in ('installed', 'verified-unchanged'):
    r['verified_utc'] = ts
    r.pop('main_seen', None)
if status == 'verified-unchanged':
    r['status'] = status = 'unchanged'
if status == 'installed':
    r['installed_utc'] = ts
    r['files'] = json.load(open(files))
    r['backup'] = json.loads(extra).get('backup')
    r['verification'] = json.loads(extra).get('verification')
    r['health'] = json.loads(extra).get('health')
    r.pop('bad_commit', None)
r.setdefault('installed_utc', ts if status == 'installed' else '1970-01-01T00:00:00Z')
if status not in ('installed', 'unchanged'):
    r['last_error'] = extra
tmp = path + '.tmp'
json.dump(r, open(tmp, 'w'), indent=2); open(tmp, 'a').write('\n'); os.replace(tmp, path)
PY
}

# ---------------------------------------------------------------- undo
if [ "$MODE" = undo ]; then
  last="$(ls -1d "$STATE"/backups/*/ 2>/dev/null | sort | tail -1)"
  [ -n "$last" ] && [ -f "$last/map.tsv" ] || { log "no backup to restore"; exit 66; }
  while IFS=$'\t' read -r dest had; do
    if [ "$had" = 1 ]; then install -m 0644 "$last/files/$(printf '%s' "$dest" | sed 's#^/##')" "$dest"; else rm -f "$dest"; fi
  done < "$last/map.tsv"
  if [ -n "${CLOUD_RULES_ROLLBACK:-}" ]; then log "rolled back to $last"; exit 0; fi
  touch "$STATE/HOLD"
  write_receipt undone "" "" "" "restored $last"
  log "restored files from $last; updates held until: $0 --resume"
  exit 0
fi

# ---------------------------------------------------------------- fetch main
BAD="$STATE/bad-commits"
fail() { log "REFUSED: $*"; write_receipt refused "${SHA:-}" "${LOCAL_MANIFEST:-}" "" "$*"; exit 1; }
if [ ! -d "$CLONE/.git" ]; then git clone -q --no-checkout --filter=blob:none "$REMOTE" "$CLONE" 2>/dev/null || git clone -q --no-checkout "$REMOTE" "$CLONE" || { write_receipt fetch-failed "" "" "" "clone failed"; log "clone failed"; exit 1; }; fi
git -C "$CLONE" remote set-url origin "$REMOTE"
git -C "$CLONE" fetch -q --force origin main || { write_receipt fetch-failed "" "" "" "fetch failed"; log "fetch failed"; exit 1; }
SHA="$(git -C "$CLONE" rev-parse FETCH_HEAD)"
if [ "$MODE" = pull ] && [ -f "$BAD" ] && grep -qx "$SHA" "$BAD"; then
  write_receipt rolled-back "$SHA" "" "" "commit failed the health check earlier; waiting for a newer commit"
  log "main $SHA failed the health check earlier and was rolled back: not installing it again"; exit 1
fi

PREV="$(py -c 'import json,sys; print(json.load(open(sys.argv[1])).get("manifest_sha256",""))' "$RECEIPT" 2>/dev/null || true)"
PREVCOMMIT="$(py -c 'import json,sys; print(json.load(open(sys.argv[1])).get("commit",""))' "$RECEIPT" 2>/dev/null || true)"
PREVSTATUS="$(py -c 'import json,sys; print(json.load(open(sys.argv[1])).get("status",""))' "$RECEIPT" 2>/dev/null || true)"
PREVVERIFIED="$(py -c 'import json,sys,time,calendar
v = json.load(open(sys.argv[1])).get("verified_utc") or json.load(open(sys.argv[1])).get("installed_utc", "1970-01-01T00:00:00Z")
print(int((time.time() - calendar.timegm(time.strptime(v, "%Y-%m-%dT%H:%M:%SZ"))) / 3600))' "$RECEIPT" 2>/dev/null || echo 999999)"
REVERIFY_H="${CLOUD_RULES_REVERIFY_HOURS:-24}"

verify_commit() { # API steps: tip of main, merged PR or signature (no-op when already done)
  [ -n "${VERIFICATION:-}" ] && return 0
  # 3. commit is the tip of main according to GitHub (not just what $REMOTE said)
  API_SHA="$(api "branches/main" | json_get commit.sha)" || fail "GitHub API unreachable: cannot confirm main"
  [ "$API_SHA" = "$SHA" ] || fail "fetched $SHA is not the tip of main per API ($API_SHA)"
  git -C "$CLONE" merge-base --is-ancestor "$SHA" FETCH_HEAD || fail "commit not on fetched main"

  # 4. merged via pull request, or signature verified by GitHub
  PRS="$(api "commits/$SHA/pulls" | py -c 'import json,sys
print(",".join(str(p["number"]) for p in json.load(sys.stdin) if p.get("merged_at") and p["base"]["ref"]=="main"))')" || fail "cannot read associated pull requests"
  VERIF=n/a
  if [ -z "$PRS" ]; then VERIF="$(api "commits/$SHA" | json_get commit.verification.verified)" || fail "cannot read commit verification"; fi
  if [ -z "$PRS" ] && [ "$VERIF" != True ]; then fail "$SHA has no merged pull request and no verified signature"; fi
  VERIFICATION="{\"main_tip\":true,\"merged_prs\":\"$PRS\",\"signature_verified\":\"$VERIF\"}"
}

# 1. The staged tree's manifest script is run below. Run it before any API check only when it is
#    byte-identical to the one at the last verified commit; otherwise verify the commit first.
TRUSTED_TOOL=0
if { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ]; } && [ -n "$PREVCOMMIT" ] \
   && git -C "$CLONE" diff --quiet "$PREVCOMMIT" "$SHA" -- scripts/cloud-rules-manifest.py 2>/dev/null; then
  TRUSTED_TOOL=1
fi
[ "$TRUSTED_TOOL" = 1 ] || verify_commit
STAGE="$(mktemp -d "$STATE/stage.XXXXXX")"; trap 'rm -rf "$STAGE"' EXIT
git -C "$CLONE" archive "$SHA" | tar -x -C "$STAGE" || fail "cannot export $SHA"
LOCAL_MANIFEST="$(py "$STAGE/scripts/cloud-rules-manifest.py" --root "$STAGE" --hash)" || fail "manifest could not be computed (file missing at $SHA)"
# ---------------------------------------------------------------- compare with receipt, install
dest_for() { # repo path -> destination
  local d=""; [ -n "$TARGETS" ] && [ -f "$TARGETS" ] && d="$(awk -v p="$1" '$1==p{print $2}' "$TARGETS" | tail -1)"
  echo "${d:-$TARGET_DIR/$1}"
}
PLAN="$STAGE/plan.tsv"; : > "$PLAN"
py - "$STAGE" <<'PY' > "$STAGE/files.list"
import json, sys, subprocess
print('\n'.join(f['path'] for f in json.loads(subprocess.check_output([sys.executable, '-I', sys.argv[1] + '/scripts/cloud-rules-manifest.py', '--root', sys.argv[1]]))['files']))
PY
[ -s "$STAGE/files.list" ] || fail "could not list the rule files at $SHA"
changed=0
while read -r rel; do
  dest="$(dest_for "$rel")"; new="$(sha256sum "$STAGE/$rel" | cut -d' ' -f1)"
  old=""; [ -f "$dest" ] && old="$(sha256sum "$dest" | cut -d' ' -f1)"
  [ "$new" != "$old" ] && changed=1
  printf '%s\t%s\t%s\t%s\n' "$rel" "$dest" "$new" "$([ -f "$dest" ] && echo 1 || echo 0)" >> "$PLAN"
done < "$STAGE/files.list"

# 2. quota-free path: the installed files already equal this tree's files and the last verified manifest,
#    so nothing would be installed and no GitHub API call is needed (the unauthenticated limit is 60/hour per
#    IP, shared with other jobs on the host). A drifted or new file, or a last full verification older than
#    CLOUD_RULES_REVERIFY_HOURS (default 24), falls through to full verification.
if [ "$MODE" = pull ] && [ ! -f "$STATE/HOLD" ] && [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] \
   && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ]; } && [ "$PREVVERIFIED" -lt "$REVERIFY_H" ]; then
  write_receipt unchanged "" "$LOCAL_MANIFEST"
  py - "$RECEIPT" "$SHA" <<'PY'
import json, sys, os
r = json.load(open(sys.argv[1])); r['main_seen'] = sys.argv[2]
tmp = sys.argv[1] + '.tmp'; json.dump(r, open(tmp, 'w'), indent=2); open(tmp, 'a').write('\n'); os.replace(tmp, sys.argv[1])
PY
  log "up to date: main $SHA carries the same rules as verified ${PREVCOMMIT:0:12} (no API calls)"; exit 0
fi

verify_commit

# 5. the locally computed manifest must match the Actions-published status
PUBLISHED="$(api "commits/$SHA/status" | py -c 'import json,sys
for s in json.load(sys.stdin).get("statuses",[]):
    if s["context"]=="cloud-rules/manifest" and s["state"]=="success" and (s.get("creator") or {}).get("login")=="github-actions[bot]": print(s["description"].split()[-1]); break')" || fail "cannot read commit statuses"
[ -n "$PUBLISHED" ] || fail "no successful cloud-rules/manifest status on $SHA yet (workflow not finished or failed)"
[ "$PUBLISHED" = "$LOCAL_MANIFEST" ] || fail "manifest mismatch: computed $LOCAL_MANIFEST, published $PUBLISHED"

if [ -f "$STATE/HOLD" ]; then write_receipt held "$SHA" "$LOCAL_MANIFEST"; log "HOLD present (after --undo): not installing $SHA; run --resume"; exit 0; fi
if [ "$MODE" = check ]; then
  log "verified $SHA (PRs: ${PRS:-none}, signed: $VERIF, manifest ${LOCAL_MANIFEST:0:12}); $([ "$changed" = 1 ] && echo 'would install' || echo 'nothing to change')"
  awk -F'\t' '{print "  " $1 " -> " $2}' "$PLAN" >&2; exit 0
fi
if [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] && [ "$PREVSTATUS" = installed -o "$PREVSTATUS" = unchanged ]; then
  write_receipt verified-unchanged "$SHA" "$LOCAL_MANIFEST"; log "up to date at $SHA"; exit 0
fi

BK="$STATE/backups/$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$BK/files"; : > "$BK/map.tsv"
while IFS=$'\t' read -r rel dest new had; do
  if [ "$had" = 1 ]; then
    mkdir -p "$BK/files/$(dirname "${dest#/}")" && cp -p "$dest" "$BK/files/${dest#/}" \
      || fail "backup of $dest failed; nothing installed"
  fi
  printf '%s\t%s\n' "$dest" "$had" >> "$BK/map.tsv"
done < "$PLAN"
while IFS=$'\t' read -r rel dest new had; do
  mkdir -p "$(dirname "$dest")" && tmp="$(mktemp "$dest.XXXXXX")" && cp "$STAGE/$rel" "$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$dest" \
    || { log "install failed at $dest; rolling back"; CLOUD_RULES_ROLLBACK=1 "$0" --undo >/dev/null 2>&1; fail "install failed at $dest (rolled back)"; }
done < "$PLAN"
# verify what is on disk, not what we meant to write
while IFS=$'\t' read -r rel dest new had; do
  [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$new" ] || { CLOUD_RULES_ROLLBACK=1 "$0" --undo >/dev/null 2>&1; fail "post-install hash mismatch at $dest (rolled back)"; }
done < "$PLAN"
py - "$PLAN" > "$STAGE/files.json" <<'PY'
import json, sys
print(json.dumps([{'path': r[0], 'dest': r[1], 'sha256': r[2]} for r in (l.rstrip('\n').split('\t') for l in open(sys.argv[1]))]))
PY
# canary health check: a failure restores the backup, marks this commit bad and keeps later commits flowing
HEALTH=none
if [ -n "$HEALTH_CMD" ]; then
  tmo=(); command -v timeout >/dev/null && tmo=(timeout "$HEALTH_TIMEOUT")
  if CLOUD_RULES_STATE="$STATE" CLOUD_RULES_TARGET_DIR="$TARGET_DIR" CLOUD_RULES_HOST="$HOST" CLOUD_RULES_COMMIT="$SHA" \
       "${tmo[@]}" bash -c "$HEALTH_CMD" >&2; then HEALTH=ok
  else
    CLOUD_RULES_ROLLBACK=1 "$0" --undo >/dev/null 2>&1
    echo "$SHA" >> "$BAD"
    write_receipt rolled-back "$SHA" "" "" "health check failed after installing $SHA; restored $BK"
    log "HEALTH CHECK FAILED for $SHA: rolled back to the previous files; $SHA will not be retried"; exit 1
  fi
fi
# keep the 20 newest backups
ls -1d "$STATE"/backups/*/ 2>/dev/null | sort | head -n -20 | xargs -r rm -rf
write_receipt installed "$SHA" "$LOCAL_MANIFEST" "$STAGE/files.json" "{\"backup\":\"$BK\",\"verification\":$VERIFICATION,\"health\":\"$HEALTH\"}"
log "installed $SHA (manifest ${LOCAL_MANIFEST:0:12}); undo: $0 --undo"
