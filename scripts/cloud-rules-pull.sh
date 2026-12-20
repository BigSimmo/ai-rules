#!/usr/bin/env bash
# Portable cloud rules pull: fetch main, verify it, install the rule files, write a receipt.
# Runs on a Linux cloud host (Hermes Cloud, OpenClaw Cloud, Paperclip VM) from a systemd timer or cron.
# Needs: bash, git, python3, curl. No PC, no secrets (GITHUB_TOKEN is optional and only raises API limits).
#
#   cloud-rules-pull.sh            fetch, verify, install if main changed, write the receipt
#   cloud-rules-pull.sh --check    verify and report what would change; install nothing
#   cloud-rules-pull.sh --status   print receipt age and lag; exit 0 fresh, 1 stale, 2 no receipt
#   cloud-rules-pull.sh --undo     restore the previous files from the last backup and hold updates
#   cloud-rules-pull.sh --resume   remove the hold left by --undo and forget rolled-back manifests
#
# Exit codes: 0 done (installed, unchanged, held, or waiting for the canary within the wait limit);
#   1 refused, fetch failed, rolled back or roll-back failed; 2 --status: no receipt; 64 bad option or ring;
#   66 --undo: no backup; 69 waited for the canary longer than CLOUD_RULES_CANARY_MAX_WAIT_HOURS;
#   70 cannot create the state dir; 75 another run holds the lock; 78 configuration error (nothing fetched).
#
# Config (environment, or a file at $CLOUD_RULES_CONF, default /etc/ai-rules-cloud/pull.conf, sourced as shell):
#   CLOUD_RULES_HOST         label written to the receipt (default: hostname)
#   CLOUD_RULES_STATE        state dir: clone, backups, receipt (default /var/lib/ai-rules-cloud)
#   CLOUD_RULES_TARGET_DIR   default install dir for every file (default /opt/ai-rules)
#   CLOUD_RULES_TARGETS      optional file of "<repo path> <absolute destination>" lines overriding the default
#                            destination for single files (blank lines and # comments ignored)
#   CLOUD_RULES_MAX_AGE_HOURS  --status reports stale beyond this receipt age (default 2)
#   CLOUD_RULES_REPO         owner/name (default BigSimmo/ai-rules)
#   CLOUD_RULES_REMOTE       git URL (default https://github.com/$CLOUD_RULES_REPO)
#   CLOUD_RULES_API          API base (default https://api.github.com)
#   CLOUD_RULES_HEALTH_CMD   optional canary check run (bash -c) after each install, with CLOUD_RULES_TARGET_DIR,
#                            CLOUD_RULES_COMMIT and CLOUD_RULES_MANIFEST set. Non-zero exit or timeout = automatic
#                            roll-back: the backup is restored, the manifest is remembered as bad and never
#                            reinstalled, and the next different manifest on main installs normally.
#   CLOUD_RULES_HEALTH_TIMEOUT seconds for the health check (default 120, whole seconds)
#   CLOUD_RULES_UNIT_BUDGET  optional: seconds the service manager allows one run (systemd TimeoutStartSec). When
#                            set, the run refuses to start (exit 78) unless HEALTH_TIMEOUT + GIT_TIMEOUT + 180 is
#                            below it, so a slow health check is never killed half way.
#   CLOUD_RULES_GIT_TIMEOUT  seconds for each git clone/fetch (default 120)
#   CLOUD_RULES_RING         rollout ring: canary or main (unset = no canary gating). RING=canary needs
#                            CLOUD_RULES_HEALTH_CMD (exit 78 without it).
#   CLOUD_RULES_CANARY_STATUS_URL  https URL returning the canary host's receipt JSON (required when RING=main;
#                            missing or not https is exit 78)
#   CLOUD_RULES_CANARY_TOKEN_FILE  optional file holding a bearer token for that URL; sent through curl's stdin
#                            config, never on the command line. An unreadable or empty file, or a token
#                            containing a quote, backslash or newline, is exit 78.
#   CLOUD_RULES_CANARY_MAX_WAIT_HOURS  a RING=main host still waiting for the canary this many hours after it
#                            started waiting exits 69 so the failure alert fires (default 24; 0 = never)
#   CLOUD_RULES_CANARY_ALLOW_HTTP  set to 1 to allow a plain http canary URL (tests only)
#                            The canary receipt's checked_utc must be within CLOUD_RULES_MAX_AGE_HOURS.
#   CLOUD_RULES_SOAK_MINUTES minutes the canary must hold the same manifest before RING=main installs (default 30),
#                            measured on the canary's own clock as checked_utc - installed_utc
#   GITHUB_TOKEN             optional; passed to curl on stdin, never on the command line, and not passed to the
#                            health command
# State is written with umask 077; receipt.json is made readable (0644) so agent sessions can report it.
# Nothing is installed unless ALL hold: the fetched commit is the tip of main according to the GitHub API,
# it arrived through a merged pull request or carries a verified signature, and the manifest hash computed
# from the fetched files equals the one GitHub Actions published as the `cloud-rules/manifest` status.
set -uo pipefail
umask 077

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
RING="${CLOUD_RULES_RING:-}"
CANARY_URL="${CLOUD_RULES_CANARY_STATUS_URL:-}"
SOAK_MIN="${CLOUD_RULES_SOAK_MINUTES:-30}"
HEALTH_T="${CLOUD_RULES_HEALTH_TIMEOUT:-120}"
GIT_T="${CLOUD_RULES_GIT_TIMEOUT:-120}"
UNIT_BUDGET="${CLOUD_RULES_UNIT_BUDGET:-}"
MAX_WAIT_H="${CLOUD_RULES_CANARY_MAX_WAIT_HOURS:-24}"
CLONE="$STATE/clone"
RECEIPT="$STATE/receipt.json"
JOURNAL="$STATE/INSTALLING"   # names the backup of an install in progress; present at start = interrupted install
MODE=pull
case "${1:-}" in
  "") ;; --check) MODE=check ;; --status) MODE=status ;; --undo) MODE=undo ;; --resume) MODE=resume ;;
  -h|--help) sed -n '2,54p' "$0"; exit 0 ;;
  *) echo "unknown option: $1" >&2; exit 64 ;;
esac

log() { echo "cloud-rules-pull: $*" >&2; }
case "$RING" in ""|canary|main) ;; *) log "invalid CLOUD_RULES_RING (expected canary or main)"; exit 64 ;; esac
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
api() { # GET path -> stdout JSON. The token reaches curl as a config line on stdin, never in argv.
  local cfg=() tok="${GITHUB_TOKEN:-}"
  case "$tok" in *\"*|*\\*|*$'\n'*|*$'\r'*) log "GITHUB_TOKEN contains a quote, backslash or newline; not sending it"; tok='' ;; esac
  [ -n "$tok" ] && cfg=(-K -)
  { [ -n "$tok" ] && printf 'header = "Authorization: Bearer %s"\n' "$tok" || :; } \
    | curl ${cfg[@]+"${cfg[@]}"} -fsS --max-time 30 -H 'Accept: application/vnd.github+json' -- "$API/repos/$REPO/$1"
}
tgit() { timeout -k 10 "$GIT_T" git "$@"; }
py() { python3 -I "$@"; }
json_get() { py -c 'import json,sys; d=json.load(sys.stdin)
for k in sys.argv[1].split("."): d=d[int(k)] if k.isdigit() else d[k]
print(d)' "$1"; }

# the state dir itself stays traversable so agent sessions can read receipt.json; its contents are 077
(umask 022; mkdir -p "$STATE") || { log "cannot create $STATE"; exit 70; }

# ---------------------------------------------------------------- status / resume (no lock, no network needed)
if [ "$MODE" = status ]; then
  [ -f "$RECEIPT" ] || { echo "STALE: no receipt at $RECEIPT (never installed)"; exit 2; }
  py - "$RECEIPT" "$MAX_AGE_H" <<'PY'
import json, sys, datetime
try:
    r = json.load(open(sys.argv[1])); limit = float(sys.argv[2])
    if not isinstance(r, dict): raise ValueError
    r['checked_utc'], r['installed_utc'], r['host'], r['commit'], r['manifest_sha256']
except Exception:
    print(f"STALE: receipt at {sys.argv[1]} is unreadable or incomplete"); sys.exit(1)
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
if [ "$MODE" = resume ]; then rm -f "$STATE/HOLD" "$STATE/bad-manifests"; log "hold removed; next run installs main"; exit 0; fi

# One run at a time. There is no environment override: roll-back runs in this process, not in a child.
exec 9>"$STATE/lock"
if command -v flock >/dev/null; then
  flock -n 9 || { log "another run is active"; exit 75; }
fi

write_receipt() { # status commit manifest [files-json-file] [extra-json]; --check writes nothing
  [ "$MODE" = check ] && return 0
  py - "$RECEIPT" "$1" "$2" "$3" "${4:-}" "$HOST" "$(now)" "${5:-}" <<'PY' || { log "could not write the receipt at $RECEIPT"; return 1; }
import json, sys, os
path, status, commit, manifest, files, host, ts, extra = sys.argv[1:9]
prev = {}
if os.path.exists(path):
    try:
        prev = json.load(open(path))
        if not isinstance(prev, dict):
            raise ValueError('not an object')
    except Exception:
        aside = path + '.corrupt-' + ts.replace(':', '')
        os.replace(path, aside)
        print(f'cloud-rules-pull: receipt was unreadable; moved aside to {aside} and starting fresh', file=sys.stderr)
        prev = {}
r = dict(prev)
r.update(schema=1, host=host, status=status, commit=commit or prev.get('commit', ''),
         manifest_sha256=manifest or prev.get('manifest_sha256', ''), checked_utc=ts,
         hold=os.path.exists(os.path.join(os.path.dirname(path), 'HOLD')))
if status in ('installed', 'verified-unchanged'):
    r['verified_utc'] = ts
    r['verified_commit'] = commit or prev.get('verified_commit', '')
    r.pop('main_seen', None)
if status == 'verified-unchanged':
    r['status'] = status = 'unchanged'
if status == 'installed':
    r['installed_utc'] = ts
    r['files'] = json.load(open(files))
    r['backup'] = json.loads(extra).get('backup')
    r['verification'] = json.loads(extra).get('verification')
r.setdefault('installed_utc', ts if status == 'installed' else '1970-01-01T00:00:00Z')
if status not in ('installed', 'unchanged'):
    r['last_error'] = extra
# when a main-ring host started waiting for the canary; cleared once it is current again
if status in ('installed', 'unchanged'):
    r.pop('waiting_since_utc', None)
elif status == 'waiting-canary':
    r.setdefault('waiting_since_utc', ts)
tmp = path + '.tmp'
with open(tmp, 'w') as f:
    json.dump(r, f, indent=2); f.write('\n')
os.chmod(tmp, 0o644)
os.replace(tmp, path)
PY
}

list_backups() { # backup dir names, oldest first: legacy wall-clock names, then monotonic sequence names
  [ -d "$STATE/backups" ] || return 0
  find "$STATE/backups" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | grep -E '^[0-9]{8}T[0-9]{6}Z$' | sort
  find "$STATE/backups" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | grep -E '^s[0-9]{10}-' | sort
}
next_backup() { # path of a new backup dir; the sequence number, not the clock, orders backups
  local last n
  last="$(list_backups | grep -E '^s' | tail -1)"; n=0
  [ -n "$last" ] && n=$((10#${last:1:10}))
  printf '%s/backups/s%010d-%s\n' "$STATE" "$((n + 1))" "$(date -u +%Y%m%dT%H%M%SZ)"
}
restore_backup() { # BK -> 0 when every file is restored (re-hashed against the backup) or removed; 1 otherwise
  local bk="$1" dest had src a b bad=''
  RESTORE_ERR=''
  [ -f "$bk/map.tsv" ] || { RESTORE_ERR="no map.tsv in $bk"; return 1; }
  while IFS=$'\t' read -r dest had; do
    [ -n "$dest" ] || continue
    if [ "$had" = 1 ]; then
      src="$bk/files/${dest#/}"
      if ! install -m 0644 "$src" "$dest" 2>/dev/null; then bad="$bad install:$dest"; continue; fi
      a="$(sha256sum < "$src" 2>/dev/null | cut -d' ' -f1)"; b="$(sha256sum < "$dest" 2>/dev/null | cut -d' ' -f1)"
      { [ -n "$a" ] && [ "$a" = "$b" ]; } || bad="$bad hash:$dest"
    else
      rm -f "$dest" 2>/dev/null; [ ! -e "$dest" ] || bad="$bad rm:$dest"
    fi
  done < "$bk/map.tsv"
  [ -z "$bad" ] && return 0
  RESTORE_ERR="restore from $bk failed at:$bad"; return 1
}
journal_backup() { # the backup named by the install journal, if it is a real backup dir under $STATE/backups
  local j; j="$(head -n1 "$JOURNAL" 2>/dev/null)"
  case "$j" in "$STATE"/backups/s*|"$STATE"/backups/2*) ;; *) return 1 ;; esac
  case "/$j/" in */../*) return 1 ;; esac
  [ -f "$j/map.tsv" ] && printf '%s\n' "$j"
}

# ---------------------------------------------------------------- undo
if [ "$MODE" = undo ]; then
  last="$(list_backups | tail -1)"; [ -n "$last" ] && last="$STATE/backups/$last"
  [ -n "$last" ] && [ -f "$last/map.tsv" ] || { log "no backup to restore"; exit 66; }
  touch "$STATE/HOLD"
  if ! restore_backup "$last"; then
    printf '%s\n' "$last" > "$JOURNAL"   # the next run retries this restore before anything else
    write_receipt rollback-failed "" "" "" "--undo: $RESTORE_ERR"
    log "ROLLBACK FAILED: $RESTORE_ERR; files may be mixed. Fix the cause and run --undo again"; exit 1
  fi
  rm -f "$JOURNAL"
  write_receipt undone "" "" "" "restored $last"
  log "restored files from $last; updates held until: $0 --resume"
  exit 0
fi

# ---------------------------------------------------------------- configuration (exit 78 before any network)
cfg_err() {
  log "CONFIG ERROR: $*"
  write_receipt refused "" "" "" "config error: $*" || :
  exit 78
}
is_int() { [[ "$1" =~ ^[1-9][0-9]{0,6}$ ]]; }
check_token_file() { # sets nothing; the token is read again just before use
  local tok
  [ -r "$1" ] || cfg_err "canary token file is not readable"
  tok="$(cat "$1")"
  case "$tok" in ""|*\"*|*\\*|*$'\n'*|*$'\r'*) tok=''; cfg_err "canary token is empty or contains a quote, backslash or newline" ;; esac
  tok=''
}
is_int "$HEALTH_T" || cfg_err "CLOUD_RULES_HEALTH_TIMEOUT must be whole seconds"
is_int "$GIT_T" || cfg_err "CLOUD_RULES_GIT_TIMEOUT must be whole seconds"
if [ -n "$UNIT_BUDGET" ]; then
  is_int "$UNIT_BUDGET" || cfg_err "CLOUD_RULES_UNIT_BUDGET must be whole seconds"
  [ $((HEALTH_T + GIT_T + 180)) -lt "$UNIT_BUDGET" ] \
    || cfg_err "health timeout ${HEALTH_T}s + git timeout ${GIT_T}s + 180s must be below CLOUD_RULES_UNIT_BUDGET ${UNIT_BUDGET}s (raise TimeoutStartSec or lower the timeouts)"
fi
if [ "$RING" = canary ] && [ -z "${CLOUD_RULES_HEALTH_CMD:-}" ]; then
  cfg_err "RING=canary needs CLOUD_RULES_HEALTH_CMD: a canary without a health check is always green"
fi
if [ "$RING" = main ]; then
  [ -n "$CANARY_URL" ] || cfg_err "RING=main needs CLOUD_RULES_CANARY_STATUS_URL"
  case "$CANARY_URL" in
    https://?*) ;;
    http://?*) [ "${CLOUD_RULES_CANARY_ALLOW_HTTP:-}" = 1 ] || cfg_err "CLOUD_RULES_CANARY_STATUS_URL must be https" ;;
    *) cfg_err "CLOUD_RULES_CANARY_STATUS_URL must be an https URL" ;;
  esac
  case "$CANARY_URL" in *[[:space:]]*) cfg_err "CLOUD_RULES_CANARY_STATUS_URL contains white space" ;; esac
  [[ "$MAX_WAIT_H" =~ ^[0-9]+(\.[0-9]+)?$ ]] || cfg_err "CLOUD_RULES_CANARY_MAX_WAIT_HOURS must be a number of hours (0 = never)"
  [ -z "${CLOUD_RULES_CANARY_TOKEN_FILE:-}" ] || check_token_file "$CLOUD_RULES_CANARY_TOKEN_FILE"
fi

# ---------------------------------------------------------------- recover an interrupted install
if [ -e "$JOURNAL" ]; then
  if [ "$MODE" = check ]; then log "an interrupted install is waiting to be rolled back; run without --check"; exit 1; fi
  if jbk="$(journal_backup)" && restore_backup "$jbk"; then
    rm -f "$JOURNAL"
    write_receipt rolled-back "" "" "" "an earlier install was interrupted; restored $jbk"
    log "an earlier install was interrupted; restored the previous rules from $jbk"; exit 1
  fi
  write_receipt rollback-failed "" "" "" "an earlier install was interrupted and could not be rolled back: ${RESTORE_ERR:-the journal names no usable backup}"
  log "ROLLBACK FAILED for an interrupted install: ${RESTORE_ERR:-the journal names no usable backup}"; exit 1
fi

# ---------------------------------------------------------------- fetch main
fail() { log "REFUSED: $*"; write_receipt refused "${SHA:-}" "${LOCAL_MANIFEST:-}" "" "$*"; exit 1; }
# a clone dir without .git is what an interrupted first clone leaves behind
if [ -e "$CLONE" ] && [ ! -d "$CLONE/.git" ]; then rm -rf "$CLONE"; fi
if [ ! -d "$CLONE/.git" ]; then
  tgit clone -q --no-checkout --filter=blob:none "$REMOTE" "$CLONE" 2>/dev/null \
    || { rm -rf "$CLONE"; tgit clone -q --no-checkout "$REMOTE" "$CLONE"; } \
    || { rm -rf "$CLONE"; write_receipt fetch-failed "" "" "" "clone failed"; log "clone failed"; exit 1; }
fi
git -C "$CLONE" remote set-url origin "$REMOTE"
tgit -C "$CLONE" fetch -q --force origin main || { write_receipt fetch-failed "" "" "" "fetch failed"; log "fetch failed"; exit 1; }
SHA="$(git -C "$CLONE" rev-parse FETCH_HEAD)"

PREV="$(py -c 'import json,sys; print(json.load(open(sys.argv[1])).get("manifest_sha256",""))' "$RECEIPT" 2>/dev/null || true)"
PREVCOMMIT="$(py -c 'import json,sys; print(json.load(open(sys.argv[1])).get("commit",""))' "$RECEIPT" 2>/dev/null || true)"
PREVVC="$(py -c 'import json,sys; print(json.load(open(sys.argv[1])).get("verified_commit",""))' "$RECEIPT" 2>/dev/null || true)"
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
#    Only `verified_commit` (written on installed / verified-unchanged) is trusted: `commit` also records
#    refused and waiting commits. An old receipt without it falls back to `commit` only when it was installed/unchanged.
TRUSTED_TOOL=0
VC="$PREVVC"
if [ -z "$VC" ] && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ]; }; then VC="$PREVCOMMIT"; fi
if [ -n "$VC" ] && git -C "$CLONE" diff --quiet "$VC" "$SHA" -- scripts/cloud-rules-manifest.py 2>/dev/null; then
  TRUSTED_TOOL=1
fi
[ "$TRUSTED_TOOL" = 1 ] || verify_commit
STAGE="$(mktemp -d "$STATE/stage.XXXXXX")"; trap 'rm -rf "$STAGE"' EXIT
git -C "$CLONE" archive "$SHA" | tar -x -C "$STAGE" || fail "cannot export $SHA"
LOCAL_MANIFEST="$(py "$STAGE/scripts/cloud-rules-manifest.py" --root "$STAGE" --hash)" || fail "manifest could not be computed (file missing at $SHA)"
if [ "$MODE" = pull ] && [ -f "$STATE/bad-manifests" ] && grep -qx "$LOCAL_MANIFEST" "$STATE/bad-manifests"; then
  write_receipt rolled-back "" "" "" "main $SHA carries manifest ${LOCAL_MANIFEST:0:12}, which failed its health check; waiting for a fixed change"
  log "manifest ${LOCAL_MANIFEST:0:12} at $SHA was rolled back earlier; not reinstalling (no API calls)"; exit 1
fi
# ---------------------------------------------------------------- compare with receipt, install
dest_for() { # repo path -> destination
  local d=""; [ -n "$TARGETS" ] && [ -f "$TARGETS" ] && d="$(awk -v p="$1" '$1==p{print $2}' "$TARGETS" | tail -1)"
  echo "${d:-$TARGET_DIR/$1}"
}
unsafe_path() { case "/$1/" in */../*|*/./*|//*) return 0 ;; esac; return 1; }
PLAN="$STAGE/plan.tsv"; : > "$PLAN"
py - "$STAGE" <<'PY' > "$STAGE/files.list"
import json, sys, subprocess
print('\n'.join(f['path'] for f in json.loads(subprocess.check_output([sys.executable, '-I', sys.argv[1] + '/scripts/cloud-rules-manifest.py', '--root', sys.argv[1]]))['files']))
PY
[ -s "$STAGE/files.list" ] || fail "could not list the rule files at $SHA"
changed=0
while read -r rel; do
  { [ -n "$rel" ] && ! unsafe_path "$rel" && [ "${rel#/}" = "$rel" ]; } || fail "unsafe path in the install set: $rel"
  dest="$(dest_for "$rel")"
  { [ "${dest#/}" != "$dest" ] && ! unsafe_path "${dest#/}"; } || fail "destination for $rel must be an absolute path without . or ..: $dest"
  new="$(sha256sum "$STAGE/$rel" | cut -d' ' -f1)"
  old=""; [ -f "$dest" ] && old="$(sha256sum "$dest" | cut -d' ' -f1)"
  [ "$new" != "$old" ] && changed=1
  printf '%s\t%s\t%s\t%s\n' "$rel" "$dest" "$new" "$([ -f "$dest" ] && echo 1 || echo 0)" >> "$PLAN"
done < "$STAGE/files.list"

# 2. quota-free path: the installed files already equal this tree's files and the last verified manifest,
#    so nothing would be installed and no GitHub API call is needed (the unauthenticated limit is 60/hour per
#    IP, shared with other jobs on the host). A drifted or new file, or a last full verification older than
#    CLOUD_RULES_REVERIFY_HOURS (default 24), falls through to full verification.
if [ "$MODE" = pull ] && [ ! -f "$STATE/HOLD" ] && [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] \
   && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ] || [ "$PREVSTATUS" = waiting-canary ]; } && [ "$PREVVERIFIED" -lt "$REVERIFY_H" ]; then
  write_receipt unchanged "" "$LOCAL_MANIFEST"
  py - "$RECEIPT" "$SHA" <<'PY'
import json, sys, os
r = json.load(open(sys.argv[1])); r['main_seen'] = sys.argv[2]
tmp = sys.argv[1] + '.tmp'
with open(tmp, 'w') as f:
    json.dump(r, f, indent=2); f.write('\n')
os.chmod(tmp, 0o644); os.replace(tmp, sys.argv[1])
PY
  log "up to date: main $SHA carries the same rules as verified ${PREVCOMMIT:0:12} (no API calls)"; exit 0
fi

verify_commit

# 5. the locally computed manifest must match the Actions-published status
#    The list endpoint (newest first) is used because only it reports who created each status; the combined
#    /status endpoint omits creator. The newest status from the Actions bot decides; others are ignored.
PUBLISHED="$(api "commits/$SHA/statuses?per_page=100" | py -c 'import json,sys
for s in json.load(sys.stdin):
    if s.get("context")=="cloud-rules/manifest" and (s.get("creator") or {}).get("login")=="github-actions[bot]":
        if s.get("state")=="success": print(s["description"].split()[-1])
        break')" || fail "cannot read commit statuses"
[ -n "$PUBLISHED" ] || fail "no successful cloud-rules/manifest status on $SHA yet (workflow not finished or failed)"
[ "$PUBLISHED" = "$LOCAL_MANIFEST" ] || fail "manifest mismatch: computed $LOCAL_MANIFEST, published $PUBLISHED"

if [ -f "$STATE/HOLD" ]; then write_receipt held "$SHA" "$LOCAL_MANIFEST"; log "HOLD present (after --undo): not installing $SHA; run --resume"; exit 0; fi
canary_gate() { # returns 0 when the canary allows an install; otherwise waits (or, in --check, reports) and exits
  canary_wait() { # strip control characters and cap the length before the reason is logged or stored
    local why; why="$(printf '%s' "$1" | tr -d '\000-\037\177' | cut -c1-200)"
    if [ "$MODE" = check ]; then log "would wait for canary: $why"; exit 0; fi
    write_receipt waiting-canary "" "" "" "$why"; log "waiting-canary: $why"
    # alert (non-zero exit, so OnFailure fires) once this host has waited too long
    local waited
    waited="$(py - "$RECEIPT" "$MAX_WAIT_H" <<'PY'
import datetime, json, sys
try:
    since = json.load(open(sys.argv[1]))['waiting_since_utc']
    t = datetime.datetime.strptime(since, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)
    h = (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() / 3600
    limit = float(sys.argv[2])
    print(f'{h:.1f}' if limit > 0 and h >= limit else '')
except Exception:
    print('')
PY
)"
    if [ -n "$waited" ]; then
      log "ALERT: waiting for the canary for ${waited}h (limit ${MAX_WAIT_H}h); this host is behind main"; exit 69
    fi
    exit 0
  }
  PROTO='=https'; [ "${CLOUD_RULES_CANARY_ALLOW_HTTP:-}" = 1 ] && PROTO='=http,https'
  CURL_CFG=(); _CANARY_TOK=''  # shell-local, never exported
  if [ -n "${CLOUD_RULES_CANARY_TOKEN_FILE:-}" ]; then
    check_token_file "$CLOUD_RULES_CANARY_TOKEN_FILE"   # it may have changed since start-up: still a config error
    _CANARY_TOK="$(cat "$CLOUD_RULES_CANARY_TOKEN_FILE")"  # command substitution strips trailing newlines
    CURL_CFG=(-K -)
  fi
  # the token goes to curl on stdin as a config line, so it never appears in argv or logs
  { [ -n "${_CANARY_TOK:-}" ] && printf 'header = "Authorization: Bearer %s"\n' "$_CANARY_TOK" || :; } \
    | curl ${CURL_CFG[@]+"${CURL_CFG[@]}"} --proto "$PROTO" --max-filesize 65536 -fsS --max-time 30 -o "$STAGE/canary.json" -- "$CANARY_URL" 2>/dev/null \
    || { unset _CANARY_TOK; canary_wait "canary status URL unreachable or failed"; }
  unset _CANARY_TOK
  CANARY_ERR="$(py - "$STAGE/canary.json" "$LOCAL_MANIFEST" "$SOAK_MIN" "$MAX_AGE_H" <<'PY'
import datetime, json, math, sys
path, want, soak_raw, max_age_raw = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
try:
    soak = float(soak_raw)
    if not math.isfinite(soak) or soak < 0:
        raise ValueError
except ValueError:
    print(f"invalid CLOUD_RULES_SOAK_MINUTES: {soak_raw!r}"); sys.exit(0)
try:
    max_age = float(max_age_raw)
    if not math.isfinite(max_age) or max_age <= 0:
        raise ValueError
except ValueError:
    print(f"invalid CLOUD_RULES_MAX_AGE_HOURS: {max_age_raw!r}"); sys.exit(0)
try:
    with open(path, encoding='utf-8') as f:
        r = json.load(f)
    if not isinstance(r, dict):
        raise ValueError
except Exception:
    print("canary receipt is not a valid JSON object"); sys.exit(0)
status = r.get('status')
if status not in ('installed', 'unchanged'):
    print(f"canary status is {status!r} (need installed or unchanged)"); sys.exit(0)
if r.get('hold') is not False:
    print("canary is on hold" if r.get('hold') is True else f"canary hold is {r.get('hold')!r} (need false)"); sys.exit(0)
chk_raw = r.get('checked_utc')
try:
    if not isinstance(chk_raw, str):
        raise ValueError
    chk = datetime.datetime.fromisoformat(chk_raw.replace('Z', '+00:00'))
    if chk.tzinfo is None:
        raise ValueError
    chk_age_h = (datetime.datetime.now(datetime.timezone.utc) - chk.astimezone(datetime.timezone.utc)).total_seconds() / 3600.0
except ValueError:
    print(f"canary checked_utc is missing or invalid: {chk_raw!r}"); sys.exit(0)
# the measured clock difference: positive = the canary last checked this long ago by this host's clock
print(f"cloud-rules-pull: canary checked_utc is {chk_age_h * 60:+.1f} min from this host's clock", file=sys.stderr)
if chk_age_h > max_age or chk_age_h < -0.2:
    print(f"canary checked_utc is {chk_age_h:.1f}h old (limit {max_age:g}h; more than 12 min in the future means clock skew)"); sys.exit(0)
got = r.get('manifest_sha256')
if got != want:
    print(f"canary manifest is {str(got)[:12] if got else 'missing'}, waiting for {want[:12]}"); sys.exit(0)
ins_raw = r.get('installed_utc')
try:
    if not isinstance(ins_raw, str):
        raise ValueError
    ins = datetime.datetime.fromisoformat(ins_raw.replace('Z', '+00:00'))
    if ins.tzinfo is None:
        raise ValueError
    ins = ins.astimezone(datetime.timezone.utc)
except ValueError:
    print(f"canary installed_utc is invalid: {ins_raw!r}"); sys.exit(0)
# soak on the canary's own clock: it must have been seen holding the manifest for the whole soak
held_min = (chk.astimezone(datetime.timezone.utc) - ins).total_seconds() / 60.0
if held_min < soak:
    print(f"canary seen holding the manifest for {held_min:.1f}m (checked_utc - installed_utc), needs {soak:g}m soak"); sys.exit(0)
PY
)" || canary_wait "canary receipt check failed"
  [ -z "$CANARY_ERR" ] || canary_wait "$CANARY_ERR"
}
WOULD_INSTALL=1
if [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ] || [ "$PREVSTATUS" = waiting-canary ]; }; then WOULD_INSTALL=0; fi
if [ "$MODE" = check ]; then
  log "verified $SHA (PRs: ${PRS:-none}, signed: $VERIF, manifest ${LOCAL_MANIFEST:0:12}); $([ "$changed" = 1 ] && echo 'files differ' || echo 'nothing to change')"
  awk -F'\t' '{print "  " $1 " -> " $2}' "$PLAN" >&2
  if [ "$RING" = main ] && [ "$WOULD_INSTALL" = 1 ]; then canary_gate; fi
  [ "$WOULD_INSTALL" = 1 ] && log "would install"
  exit 0
fi
if [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ] || [ "$PREVSTATUS" = waiting-canary ]; }; then
  write_receipt verified-unchanged "$SHA" "$LOCAL_MANIFEST"; log "up to date at $SHA"; exit 0
fi

if [ "$RING" = main ]; then canary_gate; fi
undo_install() { # reason -> restore $BK and clear the journal; on any failed step write rollback-failed and exit 1
  if restore_backup "$BK"; then rm -f "$JOURNAL"; return 0; fi
  log "ROLLBACK FAILED after: $1; $RESTORE_ERR (the next run retries the restore)"
  write_receipt rollback-failed "" "" "" "$1; $RESTORE_ERR"
  exit 1
}
BK="$(next_backup)"
mkdir -p "$BK/files" && : > "$BK/map.tsv" || fail "cannot create backup dir $BK; nothing installed"
while IFS=$'\t' read -r rel dest new had; do
  if [ "$had" = 1 ]; then
    mkdir -p "$BK/files/$(dirname "${dest#/}")" && cp -p "$dest" "$BK/files/${dest#/}" \
      || { rm -rf "$BK"; fail "backup of $dest failed; nothing installed"; }
  fi
  printf '%s\t%s\n' "$dest" "$had" >> "$BK/map.tsv" || { rm -rf "$BK"; fail "cannot write $BK/map.tsv; nothing installed"; }
done < "$PLAN"
# install journal: if this run dies from here on (kill, timeout, power), the next run restores $BK first
{ printf '%s\n' "$BK" > "$JOURNAL.tmp" && mv -f "$JOURNAL.tmp" "$JOURNAL"; } || { rm -rf "$BK"; fail "cannot write the install journal; nothing installed"; }
while IFS=$'\t' read -r rel dest new had; do
  tmp=''
  if ! { (umask 022; mkdir -p "$(dirname "$dest")") && tmp="$(mktemp "$dest.XXXXXX")" \
         && cp "$STAGE/$rel" "$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$dest"; }; then
    [ -n "$tmp" ] && rm -f "$tmp"
    log "install failed at $dest; rolling back"
    undo_install "install failed at $dest"; fail "install failed at $dest (rolled back)"
  fi
done < "$PLAN"
# verify what is on disk, not what we meant to write
while IFS=$'\t' read -r rel dest new had; do
  [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$new" ] || { undo_install "post-install hash mismatch at $dest"; fail "post-install hash mismatch at $dest (rolled back)"; }
done < "$PLAN"
# canary health check: a failing change rolls itself back. GITHUB_TOKEN is not passed to it.
if [ -n "${CLOUD_RULES_HEALTH_CMD:-}" ]; then
  if ! env -u GITHUB_TOKEN CLOUD_RULES_TARGET_DIR="$TARGET_DIR" CLOUD_RULES_COMMIT="$SHA" CLOUD_RULES_MANIFEST="$LOCAL_MANIFEST" \
       timeout -k 10 "$HEALTH_T" bash -c "$CLOUD_RULES_HEALTH_CMD" >"$STAGE/health.log" 2>&1; then
    why="health check failed for $SHA (manifest ${LOCAL_MANIFEST:0:12}): $(sed -E 's/([Bb]earer)[[:space:]]+[^[:space:]]+/\1 [redacted]/g; s/(gh[pousr]_|github_pat_)[A-Za-z0-9_]+/[redacted]/g' "$STAGE/health.log" | tail -c 300 | tr '\n"\\' '   ')"
    echo "$LOCAL_MANIFEST" >> "$STATE/bad-manifests"
    undo_install "$why"
    write_receipt rolled-back "" "" "" "$why"
    log "$why; rolled back to the previous rules"; exit 1
  fi
fi
rm -f "$JOURNAL"
py - "$PLAN" > "$STAGE/files.json" <<'PY'
import json, sys
print(json.dumps([{'path': r[0], 'dest': r[1], 'sha256': r[2]} for r in (l.rstrip('\n').split('\t') for l in open(sys.argv[1]))]))
PY
# keep the 20 newest backups (by sequence number, not by clock)
list_backups | head -n -20 | while read -r old; do [ -n "$old" ] && rm -rf "${STATE:?}/backups/$old"; done
write_receipt installed "$SHA" "$LOCAL_MANIFEST" "$STAGE/files.json" "{\"backup\":\"$BK\",\"verification\":$VERIFICATION}" \
  || { log "installed $SHA but the receipt could not be written"; exit 1; }
log "installed $SHA (manifest ${LOCAL_MANIFEST:0:12}); undo: $0 --undo"
