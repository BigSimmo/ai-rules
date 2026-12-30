#!/usr/bin/env bash
# Portable cloud rules pull: fetch main, verify it, install the rule files, write a receipt.
# Runs on a Linux cloud host (Hermes Cloud, OpenClaw Cloud, Paperclip VM) from a systemd timer or cron.
# Needs: bash, git, python3, curl. No PC, no secrets (GITHUB_TOKEN is optional and only raises API limits).
#
#   cloud-rules-pull.sh            fetch, verify, install if main changed, write the receipt
#   cloud-rules-pull.sh --force-reinstall  reinstall current main through the normal backup, health check and
#                                  roll-back path even when nothing changed (drill: set a failing
#                                  CLOUD_RULES_HEALTH_CMD to prove roll-back; the manifest is not blacklisted,
#                                  not even when the drill is interrupted and the next run rolls it back)
#   cloud-rules-pull.sh --check    verify and report what would change; install nothing
#   cloud-rules-pull.sh --status   print receipt age and lag; exit 0 fresh, 1 stale, 2 no receipt
#   cloud-rules-pull.sh --undo     restore the previous files from the last backup and hold updates (an empty,
#                                  truncated, incomplete or invalid backup map.tsv is refused: rollback-failed, exit 1)
#   cloud-rules-pull.sh --resume   remove the hold left by --undo and forget rolled-back manifests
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
#   CLOUD_RULES_HEALTH_TIMEOUT seconds for the health check (default 120; whole seconds above 0, since
#                            timeout(1) would read 0 as no limit). The health command does not get
#                            GITHUB_TOKEN, and Bearer (any case) or GitHub tokens in its output are redacted before it is
#                            logged or stored in the receipt.
#   CLOUD_RULES_GIT_TIMEOUT  seconds for each git clone/fetch (default 120; killed 10 s later if it ignores TERM)
#   CLOUD_RULES_UNIT_BUDGET  seconds the supervisor (systemd TimeoutStartSec) allows one whole run (default 540).
#                            The run refuses to start (exit 78) unless HEALTH_TIMEOUT + 3*GIT_TIMEOUT <= UNIT_BUDGET - 60,
#                            so two clone attempts, the fetch and the health check cannot be killed mid-install.
#   CLOUD_RULES_CANARY_MAX_WAIT_H  hours a main-ring host may wait for the canary on one manifest (default 6);
#                            beyond it the run exits 1 with status waiting-canary-overdue (so OnFailure fires)
#   CLOUD_RULES_RING         rollout ring: canary or main (unset = no canary gating). canary needs HEALTH_CMD.
#   CLOUD_RULES_CANARY_STATUS_URL  https URL with a host, returning the canary host's receipt JSON (required when
#                            RING=main; no host, a bad port or a space is a configuration error)
#   CLOUD_RULES_CANARY_TOKEN_FILE  optional file holding a bearer token for that URL; sent through curl's stdin
#                            config, never on the command line. A token containing a quote, backslash or
#                            newline is refused.
#   CLOUD_RULES_CANARY_ALLOW_HTTP  set to 1 to allow a plain http canary URL (tests only)
#                            The canary receipt's checked_utc must be within CLOUD_RULES_MAX_AGE_HOURS.
#   CLOUD_RULES_SOAK_MINUTES minutes the canary must hold the same manifest before RING=main installs (default 30),
#                            measured on the canary's own clock as checked_utc - installed_utc; the clock
#                            difference between the two hosts is logged
#   GITHUB_TOKEN_FILE        optional; file holding a read-only GitHub token, used as GITHUB_TOKEN when that is not set.
#                            A missing, unreadable or empty file means unauthenticated (60 requests/hour) with a
#                            log line that never shows the value. Content with a quote, backslash or newline is
#                            refused (exit 78). Keep it 0600, owned by the pull user; a group- or world-readable
#                            file (this one or the canary token file) logs a warning, never the value.
#   GITHUB_TOKEN             optional; passed to curl on stdin (-K -), never on the command line. A token containing
#                            a quote, backslash or newline is refused (exit 78).
# Exit codes: 0 ok/waiting, 1 refused / failed / rolled back / rollback-failed / canary overdue / receipt not
#   written, 2 --status no receipt, 64 usage, 66 no backup, 70 state dir, 75 another run active, 78 configuration
#   error.
# State is written with umask 077; receipt.json is made readable (0644) so agent sessions can report it. A receipt
# that cannot be parsed is moved aside (receipt.json.corrupt-<time>). --check writes no receipt. Backups are named
# by a sequence number (s0000000001-<time>), so a clock step never changes which backup --undo restores.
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
HEALTH_TIMEOUT="${CLOUD_RULES_HEALTH_TIMEOUT:-120}"
UNIT_BUDGET="${CLOUD_RULES_UNIT_BUDGET:-540}"
CANARY_MAX_WAIT_H="${CLOUD_RULES_CANARY_MAX_WAIT_H:-6}"
GIT_TIMEOUT="${CLOUD_RULES_GIT_TIMEOUT:-120}"
# warn (never the value) when a token file can be read by its group or by everyone; the run goes on as before
warn_token_file_mode() { # <setting name> <path>
  local m; m="$(stat -c %a -- "$2" 2>/dev/null || stat -f %Lp -- "$2" 2>/dev/null)" || return 0
  case "$m" in *[!0-7]*|"") return 0 ;; esac
  [ $((8#$m & 8#044)) -eq 0 ] \
    || echo "cloud-rules-pull: WARNING: $1 is group- or world-readable (mode $m); keep it 0600, owned by the user that reads it" >&2
}
# GITHUB_TOKEN_FILE: read once here; the value stays a shell-local variable (never exported, never logged)
if [ -z "${GITHUB_TOKEN:-}" ] && [ -n "${GITHUB_TOKEN_FILE:-}" ]; then
  if [ -f "$GITHUB_TOKEN_FILE" ] && [ -r "$GITHUB_TOKEN_FILE" ]; then
    warn_token_file_mode GITHUB_TOKEN_FILE "$GITHUB_TOKEN_FILE"
    GITHUB_TOKEN="$(cat "$GITHUB_TOKEN_FILE")"
    [ -n "$GITHUB_TOKEN" ] || echo "cloud-rules-pull: GITHUB_TOKEN_FILE is empty; continuing unauthenticated" >&2
  else
    echo "cloud-rules-pull: GITHUB_TOKEN_FILE is missing or unreadable; continuing unauthenticated" >&2
  fi
fi
# a trailing slash (/opt/ai-rules/) would make destinations like /opt/ai-rules//core.md
while [ "${TARGET_DIR%/}" != "$TARGET_DIR" ] && [ -n "${TARGET_DIR%/}" ]; do TARGET_DIR="${TARGET_DIR%/}"; done
CLONE="$STATE/clone"
RECEIPT="$STATE/receipt.json"
MODE=pull; FORCE=0
case "${1:-}" in
  "") ;; --force-reinstall) FORCE=1 ;; --check) MODE=check ;; --status) MODE=status ;; --undo) MODE=undo ;; --resume) MODE=resume ;;
  -h|--help) sed -n '2,67p' "$0"; exit 0 ;;
  *) echo "unknown option: $1" >&2; exit 64 ;;
esac

log() { echo "cloud-rules-pull: $*" >&2; }
case "$RING" in ""|canary|main) ;; *) log "invalid CLOUD_RULES_RING (expected canary or main)"; exit 64 ;; esac
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
api() { # GET path -> stdout JSON
  # the token goes to curl on stdin as a config line (printf is a builtin), so it never appears in argv
  local cfg=(); [ -n "${GITHUB_TOKEN:-}" ] && cfg=(-K -)
  { [ -n "${GITHUB_TOKEN:-}" ] && printf 'header = "Authorization: Bearer %s"\n' "$GITHUB_TOKEN" || :; } \
    | curl ${cfg[@]+"${cfg[@]}"} -fsS --max-time 30 -H 'Accept: application/vnd.github+json' "$API/repos/$REPO/$1"
}
tgit() { timeout -k 10 "$GIT_TIMEOUT" git "$@"; }
py() { python3 -I "$@"; }
json_get() { py -c 'import json,sys; d=json.load(sys.stdin)
for k in sys.argv[1].split("."): d=d[int(k)] if k.isdigit() else d[k]
print(d)' "$1"; }

# the state dir itself stays traversable so agent sessions can read receipt.json; its contents are 077
(umask 022; mkdir -p "$STATE") || { log "cannot create $STATE"; exit 70; }

# ---------------------------------------------------------------- status (no lock, no network needed)
if [ "$MODE" = status ]; then
  py -c 'import math,sys; v=float(sys.argv[1]); sys.exit(0 if math.isfinite(v) and v>0 else 1)' "$MAX_AGE_H" 2>/dev/null \
    || { log "CONFIG ERROR: CLOUD_RULES_MAX_AGE_HOURS must be a positive number of hours"; exit 78; }
  [ -f "$RECEIPT" ] || { echo "STALE: no receipt at $RECEIPT (never installed)"; exit 2; }
  py - "$RECEIPT" "$MAX_AGE_H" <<'PY'
import json, sys, datetime
try:
    r = json.load(open(sys.argv[1])); limit = float(sys.argv[2])
    if not isinstance(r, dict): raise ValueError
    t = lambda s: datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)
    n = datetime.datetime.now(datetime.timezone.utc)
    # timestamps are parsed here too, so an invalid one reports STALE instead of a traceback
    chk = (n - t(r['checked_utc'])).total_seconds() / 3600
    ins = (n - t(r['installed_utc'])).total_seconds() / 3600
    if not all(isinstance(r[k], str) for k in ('host', 'commit', 'manifest_sha256')): raise ValueError
except Exception:
    print(f"STALE: receipt at {sys.argv[1]} is unreadable or incomplete"); sys.exit(1)
hold = r.get('hold', False)
skew = chk < -0.2
stale = chk > limit or skew or r.get('status') not in ('installed', 'unchanged') or hold
note = ' CLOCK-SKEW(future)' if skew else ''
print(f"{'STALE' if stale else 'FRESH'}: host={r['host']} commit={r['commit'][:12]} status={r.get('status')}"
      f"{' HOLD(undo)' if hold else ''}{note} last_check_age_h={chk:.1f} installed_age_h={ins:.1f} limit_h={limit:g} manifest={r['manifest_sha256'][:12]}")
sys.exit(1 if stale else 0)
PY
  exit $?
fi

# One run at a time. There is no environment override: roll-back runs in this process, not in a child.
exec 9>"$STATE/lock"
if command -v flock >/dev/null; then
  flock -n 9 || { log "another run is active"; exit 75; }
fi
if [ "$MODE" = resume ]; then rm -f "$STATE/HOLD" "$STATE/bad-manifests"; log "hold removed; next run installs main"; exit 0; fi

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
tmp = path + '.tmp'
with open(tmp, 'w') as f:
    json.dump(r, f, indent=2); f.write('\n')
os.chmod(tmp, 0o644)
os.replace(tmp, path)
PY
}

list_backups() { # backup dir names, oldest first: legacy wall-clock names, then sequence names (s0000000001-...)
  [ -d "$STATE/backups" ] || return 0
  find "$STATE/backups" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | grep -E '^[0-9]{8}T[0-9]{6}Z$' | sort
  find "$STATE/backups" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | grep -E '^s[0-9]{10}-' | sort
}
next_backup() { # path of a new backup dir; the sequence number, not the clock, orders backups
  local last n=0
  last="$(list_backups | grep -E '^s' | tail -1)"
  [ -n "$last" ] && n=$((10#${last:1:10}))
  printf '%s/backups/s%010d-%s\n' "$STATE" "$((n + 1))" "$(date -u +%Y%m%dT%H%M%SZ)"
}

# ---------------------------------------------------------------- restore / undo
# restore_backup DIR: put every file back from DIR, then re-hash each one. Returns non-zero on ANY failure.
# map.tsv lines are "<dest>\t<had>\t<sha256 of dest before the install>"; older backups lack the hash and are
# compared against their own backup copy instead. map.check holds "<entries>\t<sha256 of map.tsv>", written before
# map.tsv is renamed into place, so a map with a row missing (or changed) is refused. Only legacy wall-clock
# backups (made before map.check existed) may lack it.
map_problem() { # prints why DIR/map.tsv is not a complete, valid backup map; prints nothing when it is
  local map="$1/map.tsv" dest had want extra
  [ -s "$map" ] || { echo "backup map $map is empty"; return 0; }
  [ -z "$(tail -c1 "$map")" ] || { echo "backup map $map is truncated (no final newline)"; return 0; }
  while IFS=$'\t' read -r dest had want extra; do
    case "/${dest#/}/" in *//*|*/../*|*/./*) echo "backup map $map has an empty or dotted destination"; return 0 ;; esac
    [ "${dest#/}" != "$dest" ] || { echo "backup map $map has a relative destination: $dest"; return 0; }
    case "$had" in 0|1) ;; *) echo "backup map $map has an invalid entry for $dest"; return 0 ;; esac
    { [ -z "$want" ] || [[ "$want" =~ ^[0-9a-f]{64}$ ]]; } && [ -z "$extra" ] \
      || { echo "backup map $map has an invalid entry for $dest"; return 0; }
  done < "$map"
  local n want_n want_sum
  n=$(( $(wc -l < "$map") ))
  if [ -f "$1/map.check" ]; then
    IFS=$'\t' read -r want_n want_sum extra < "$1/map.check" || true
    [[ "${want_n:-}" =~ ^[0-9]+$ ]] && [[ "${want_sum:-}" =~ ^[0-9a-f]{64}$ ]] && [ -z "${extra:-}" ] \
      || { echo "backup map check $1/map.check is invalid"; return 0; }
    [ "$n" = "$((10#$want_n))" ] || { echo "backup map $map has $n entries but the backup recorded $want_n (incomplete)"; return 0; }
    [ "$(sha256sum "$map" | cut -d' ' -f1)" = "$want_sum" ] || { echo "backup map $map does not match its recorded hash"; return 0; }
  elif [[ "${1##*/}" =~ ^s[0-9]{10}- ]]; then
    echo "backup map $map has no map.check, so it cannot be shown to be complete"
  fi
}
restore_backup() {
  local dir="$1" dest had want src got rc=0 prob
  [ -f "$dir/map.tsv" ] || { log "no backup map in $dir"; return 66; }
  # nothing is touched unless every line is valid: a bad line could delete or overwrite a file that is not ours
  prob="$(map_problem "$dir")"; [ -z "$prob" ] || { log "restore failed: $prob"; return 1; }
  while IFS=$'\t' read -r dest had want; do
    src="$dir/files/${dest#/}"
    if [ "$had" = 1 ]; then
      [ -f "$src" ] || { log "restore failed: backup copy of $dest is missing"; rc=1; continue; }
      [ -n "$want" ] || want="$(sha256sum "$src" | cut -d' ' -f1)"
      [ "$(sha256sum "$src" | cut -d' ' -f1)" = "$want" ] || { log "restore failed: backup copy of $dest is corrupt"; rc=1; continue; }
      { (umask 022; mkdir -p "$(dirname "$dest")") && install -m 0644 "$src" "$dest"; } || { log "restore failed: cannot write $dest"; rc=1; continue; }
      [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$want" ] || { log "restore failed: hash mismatch at $dest"; rc=1; }
    else
      rm -f "$dest" || { log "restore failed: cannot remove $dest"; rc=1; continue; }
      [ ! -e "$dest" ] || { log "restore failed: $dest still exists"; rc=1; }
    fi
  done < "$dir/map.tsv"
  return $rc
}
# rollback_or_die DIR WHY: restore and verify. On failure write status rollback-failed, hold updates, exit 1.
rollback_or_die() {
  if restore_backup "$1"; then rm -f "$STATE/install-in-progress" "$STATE/install-unreceipted"; return 0; fi
  touch "$STATE/HOLD"
  write_receipt rollback-failed "" "" "" "$2: restore from $1 failed or did not verify; files may be broken; fix by hand"
  log "ROLLBACK FAILED ($2): restore from $1 did not verify; updates held"; exit 1
}
if [ "$MODE" = undo ]; then
  # a backup dir without map.tsv never finished (the map is renamed into place last), so no install followed it
  last="$(list_backups | while read -r b; do [ -f "$STATE/backups/$b/map.tsv" ] && echo "$b"; done | tail -1)"
  [ -n "$last" ] && last="$STATE/backups/$last"
  [ -n "$last" ] && [ -f "$last/map.tsv" ] || { log "no backup to restore"; exit 66; }
  rollback_or_die "$last" "undo"
  touch "$STATE/HOLD"
  write_receipt undone "" "" "" "restored $last"
  log "restored files from $last; updates held until: $0 --resume"
  exit 0
fi

# ---------------------------------------------------------------- recover a half-finished install
# The marker is written after the backup and before the first file is swapped, and removed only after the
# receipt. If it is still here, the previous run died mid-install (killed, power loss): the files on disk are
# not a trustworthy "previous", so roll back from the RECORDED backup instead of backing them up again.
if [ "$MODE" = pull ] && [ -f "$STATE/install-in-progress" ]; then
  IFS=$'\t' read -r IBK IMAN IDRILL < "$STATE/install-in-progress" || true
  log "found an unfinished install (backup ${IBK:-unknown}); rolling back before doing anything else"
  rollback_or_die "${IBK:-/nonexistent}" "interrupted install"
  if [ "${IDRILL:-}" = 1 ]; then  # an interrupted --force-reinstall drill proves nothing about the manifest
    write_receipt rolled-back "" "" "" "interrupted --force-reinstall drill rolled back from ${IBK}; manifest ${IMAN:0:12} not held back"
  else
    [ -n "${IMAN:-}" ] && echo "$IMAN" >> "$STATE/bad-manifests"
    write_receipt rolled-back "" "" "" "interrupted install rolled back from ${IBK}; manifest ${IMAN:0:12} held back until --resume or a new change"
  fi
  log "interrupted install rolled back; exiting 1 so the failure is visible"; exit 1
fi

# ---------------------------------------------------------------- configuration checks (exit 78)
config_error() { log "CONFIG ERROR: $*"; [ "$MODE" = check ] || write_receipt config-error "" "" "" "$*"; exit 78; }
canary_token_problem() { # prints a problem, or nothing when the token file is fine (or not used)
  [ -n "${CLOUD_RULES_CANARY_TOKEN_FILE:-}" ] || return 0
  [ -r "$CLOUD_RULES_CANARY_TOKEN_FILE" ] || { echo "canary token file is not readable"; return 0; }
  warn_token_file_mode CLOUD_RULES_CANARY_TOKEN_FILE "$CLOUD_RULES_CANARY_TOKEN_FILE"
  local t; t="$(cat "$CLOUD_RULES_CANARY_TOKEN_FILE")"
  case "$t" in ""|*\"*|*\\*|*$'\n'*|*$'\r'*) echo "canary token is empty or contains a quote, backslash or newline" ;; esac
}
# timeout(1) treats 0 as "no limit", so 0 (or 00) is refused like a non-number
case "$HEALTH_TIMEOUT" in ""|*[!0-9]*) config_error "CLOUD_RULES_HEALTH_TIMEOUT must be whole seconds above 0" ;; *[1-9]*) ;;
  *) config_error "CLOUD_RULES_HEALTH_TIMEOUT must be whole seconds above 0 (0 would mean no limit)" ;; esac
case "$UNIT_BUDGET" in ""|*[!0-9]*) config_error "CLOUD_RULES_UNIT_BUDGET must be whole seconds" ;; esac
case "$GIT_TIMEOUT" in ""|*[!0-9]*) config_error "CLOUD_RULES_GIT_TIMEOUT must be whole seconds above 0" ;; *[1-9]*) ;;
  *) config_error "CLOUD_RULES_GIT_TIMEOUT must be whole seconds above 0 (0 would mean no limit)" ;; esac
# bash arithmetic treats a leading zero as octal, so 0300 would become 192 and 008 would abort the check
HEALTH_TIMEOUT=$((10#$HEALTH_TIMEOUT)); GIT_TIMEOUT=$((10#$GIT_TIMEOUT)); UNIT_BUDGET=$((10#$UNIT_BUDGET))
# a first run can spend two clone timeouts (filtered clone, then a plain retry) and then a fetch timeout
[ $((HEALTH_TIMEOUT + 3 * GIT_TIMEOUT)) -le $((UNIT_BUDGET - 60)) ] \
  || config_error "CLOUD_RULES_HEALTH_TIMEOUT ($HEALTH_TIMEOUT) + 3 * CLOUD_RULES_GIT_TIMEOUT ($GIT_TIMEOUT) must be at most CLOUD_RULES_UNIT_BUDGET ($UNIT_BUDGET) minus 60, or the supervisor can kill a run mid-install"
py -c 'import math,sys; v=float(sys.argv[1]); sys.exit(0 if math.isfinite(v) and v>0 else 1)' "$CANARY_MAX_WAIT_H" 2>/dev/null \
  || config_error "CLOUD_RULES_CANARY_MAX_WAIT_H must be a positive number of hours"
py -c 'import math,sys; v=float(sys.argv[1]); sys.exit(0 if math.isfinite(v) and v>0 else 1)' "$MAX_AGE_H" 2>/dev/null \
  || config_error "CLOUD_RULES_MAX_AGE_HOURS must be a positive number of hours"
py -c 'import math,sys; v=float(sys.argv[1]); sys.exit(0 if math.isfinite(v) and v>=0 else 1)' "$SOAK_MIN" 2>/dev/null \
  || config_error "CLOUD_RULES_SOAK_MINUTES must be a non-negative number of minutes"
case "${GITHUB_TOKEN:-}" in *\"*|*\\*|*$'\n'*|*$'\r'*) config_error "GITHUB_TOKEN contains a quote, backslash or newline" ;; esac
[ "$RING" != canary ] || [ -n "${CLOUD_RULES_HEALTH_CMD:-}" ] || config_error "CLOUD_RULES_RING=canary needs CLOUD_RULES_HEALTH_CMD, or nothing can prove a broken change"
if [ "$RING" = main ]; then
  [ -n "$CANARY_URL" ] || config_error "CLOUD_RULES_RING=main needs CLOUD_RULES_CANARY_STATUS_URL"
  case "$CANARY_URL" in https://*) ;; http://*) [ "${CLOUD_RULES_CANARY_ALLOW_HTTP:-}" = 1 ] || config_error "CLOUD_RULES_CANARY_STATUS_URL must be https" ;; *) config_error "CLOUD_RULES_CANARY_STATUS_URL must be an https URL" ;; esac
  # a URL with no host (a bare scheme) would only ever fail to fetch and leave the host waiting with exit 0
  urlprob="$(py - "$CANARY_URL" <<'PY'
import sys, urllib.parse
url = sys.argv[1]
if any(ord(c) <= 32 or ord(c) == 127 for c in url):
    print("CLOUD_RULES_CANARY_STATUS_URL contains a space or control character"); sys.exit(0)
try:
    u = urllib.parse.urlsplit(url)
    u.port  # raises ValueError on a bad port
except ValueError:
    print("CLOUD_RULES_CANARY_STATUS_URL has an invalid host or port"); sys.exit(0)
if not u.hostname:
    print("CLOUD_RULES_CANARY_STATUS_URL has no host")
PY
)" || urlprob="CLOUD_RULES_CANARY_STATUS_URL could not be checked"
  [ -z "$urlprob" ] || config_error "$urlprob"
  tokprob="$(canary_token_problem)"; [ -z "$tokprob" ] || config_error "$tokprob"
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
# an empty segment (a//b) is unsafe too: map_problem refuses it, so such a backup could never be restored
unsafe_path() { case "/$1/" in */../*|*/./*|*//*) return 0 ;; esac; return 1; }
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

[ "$FORCE" = 1 ] && changed=1  # --force-reinstall: always take the install path (drill)

# 2. quota-free path: the installed files already equal this tree's files and the last verified manifest,
#    so nothing would be installed and no GitHub API call is needed (the unauthenticated limit is 60/hour per
#    IP, shared with other jobs on the host). A drifted or new file, or a last full verification older than
#    CLOUD_RULES_REVERIFY_HOURS (default 24), falls through to full verification.
if [ "$MODE" = pull ] && [ ! -f "$STATE/HOLD" ] && [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] \
   && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ] || [ "$PREVSTATUS" = waiting-canary ] || [ "$PREVSTATUS" = waiting-canary-overdue ]; } && [ "$PREVVERIFIED" -lt "$REVERIFY_H" ]; then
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
    local verdict; verdict="$(py - "$STATE/waiting-since" "$LOCAL_MANIFEST" "$CANARY_MAX_WAIT_H" <<'PY'
import os, sys, time
path, manifest, hours = sys.argv[1], sys.argv[2], float(sys.argv[3])
now = int(time.time()); first = now
try:
    m, t = open(path).read().split()
    if m == manifest:
        first = int(t)
except Exception:
    pass
if first == now:
    tmp = path + '.tmp'
    open(tmp, 'w').write(f'{manifest} {now}\n'); os.replace(tmp, path)
print('overdue' if now - first > hours * 3600 else 'waiting')
PY
)"
    if [ "$verdict" = overdue ]; then
      write_receipt waiting-canary-overdue "" "" "" "canary has not accepted manifest ${LOCAL_MANIFEST:0:12} for over ${CANARY_MAX_WAIT_H}h: $why"
      log "waiting-canary-overdue: more than ${CANARY_MAX_WAIT_H}h on manifest ${LOCAL_MANIFEST:0:12}: $why"; exit 1
    fi
    write_receipt waiting-canary "" "" "" "$why"; log "waiting-canary: $why"; exit 0
  }
  PROTO='=https'; [ "${CLOUD_RULES_CANARY_ALLOW_HTTP:-}" = 1 ] && PROTO='=http,https'
  CURL_CFG=(); _CANARY_TOK=''  # shell-local, never exported
  if [ -n "${CLOUD_RULES_CANARY_TOKEN_FILE:-}" ]; then
    tokprob="$(canary_token_problem)"; [ -z "$tokprob" ] || config_error "$tokprob"
    _CANARY_TOK="$(cat "$CLOUD_RULES_CANARY_TOKEN_FILE")"  # command substitution strips trailing newlines
    CURL_CFG=(-K -)
  fi
  # the token goes to curl on stdin as a config line, so it never appears in argv or logs
  local canary_http='' crc=0
  canary_http="$({ [ -n "${_CANARY_TOK:-}" ] && printf 'header = "Authorization: Bearer %s"\n' "$_CANARY_TOK" || :; } \
    | curl ${CURL_CFG[@]+"${CURL_CFG[@]}"} --proto "$PROTO" --max-filesize 65536 -fsS --max-time 30 -w '%{http_code}' -o "$STAGE/canary.json" -- "$CANARY_URL" 2>/dev/null)" \
    || crc=$?
  unset _CANARY_TOK
  if [ "$crc" -ne 0 ]; then
    local hint="" code_note=""
    case "$canary_http" in [1-5][0-9][0-9]) code_note=" (HTTP $canary_http)" ;; esac
    if [ "$crc" = 22 ] || [ "$canary_http" = 401 ] || [ "$canary_http" = 403 ]; then
      if [ -z "${CLOUD_RULES_CANARY_TOKEN_FILE:-}" ]; then
        hint=" (the URL answered with an HTTP error; if it needs a login, set CLOUD_RULES_CANARY_TOKEN_FILE)"
      elif [ "$canary_http" = 401 ] || [ "$canary_http" = 403 ]; then
        hint=" (auth rejected; check CLOUD_RULES_CANARY_TOKEN_FILE)"
      fi
    fi
    canary_wait "canary status URL unreachable or failed${code_note}${hint}"
  fi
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
if [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ] || [ "$PREVSTATUS" = waiting-canary ] || [ "$PREVSTATUS" = waiting-canary-overdue ]; }; then WOULD_INSTALL=0; fi
if [ "$MODE" = check ]; then
  log "verified $SHA (PRs: ${PRS:-none}, signed: $VERIF, manifest ${LOCAL_MANIFEST:0:12}); $([ "$changed" = 1 ] && echo 'files differ' || echo 'nothing to change')"
  awk -F'\t' '{print "  " $1 " -> " $2}' "$PLAN" >&2
  if [ "$RING" = main ] && [ "$WOULD_INSTALL" = 1 ]; then canary_gate; fi
  [ "$WOULD_INSTALL" = 1 ] && log "would install"
  exit 0
fi
if [ "$changed" = 0 ] && [ "$PREV" = "$LOCAL_MANIFEST" ] && { [ "$PREVSTATUS" = installed ] || [ "$PREVSTATUS" = unchanged ] || [ "$PREVSTATUS" = waiting-canary ] || [ "$PREVSTATUS" = waiting-canary-overdue ]; }; then
  write_receipt verified-unchanged "$SHA" "$LOCAL_MANIFEST"; log "up to date at $SHA"; exit 0
fi

# an earlier run installed this manifest and passed its checks, but its receipt was not written (exit 1). Record
# that install against ITS backup instead of backing up the new files again, so --undo still returns to the rules
# from before it. Anything else (main moved on, files changed since) drops the record and installs normally.
if [ -f "$STATE/install-unreceipted" ]; then
  IFS=$'\t' read -r PBK PMAN PSHA < "$STATE/install-unreceipted" || true
  # every planned file must still be on disk exactly as that install left it (changed is forced to 1 by a drill)
  if [ -n "${PBK:-}" ] && [ "${PMAN:-}" = "$LOCAL_MANIFEST" ] && [ -f "$PBK/map.tsv" ] && [ -z "$(map_problem "$PBK")" ] \
     && awk -F'\t' '{print $2 "\t" $3}' "$PLAN" | while IFS=$'\t' read -r dest new; do
          [ -f "$dest" ] && [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$new" ] || exit 1; done; then
    py - "$PLAN" > "$STAGE/files.json" <<'PY'
import json, sys
print(json.dumps([{'path': r[0], 'dest': r[1], 'sha256': r[2]} for r in (l.rstrip('\n').split('\t') for l in open(sys.argv[1]))]))
PY
    local_extra="$(py - "$PBK" "$VERIFICATION" <<'PY'
import json, sys
print(json.dumps({'backup': sys.argv[1], 'verification': json.loads(sys.argv[2])}))
PY
)"
    write_receipt installed "$SHA" "$LOCAL_MANIFEST" "$STAGE/files.json" "$local_extra" \
      || { log "the install of manifest ${LOCAL_MANIFEST:0:12} is still unrecorded: the receipt could not be written"; exit 1; }
    rm -f "$STATE/install-unreceipted" "$STATE/waiting-since"
    log "recorded the earlier install of manifest ${LOCAL_MANIFEST:0:12} (its receipt was not written then); undo: $0 --undo restores $PBK"
    [ "$FORCE" = 1 ] || exit 0
  else
    log "dropping the unrecorded install of manifest ${PMAN:0:12}: main or the installed files changed since"
    rm -f "$STATE/install-unreceipted"
  fi
fi
if [ "$RING" = main ]; then canary_gate; fi
BK="$(next_backup)"
{ mkdir -p "$BK/files" && : > "$BK/map.tsv.tmp"; } || { rm -rf "$BK"; fail "cannot create backup dir $BK; nothing installed"; }
while IFS=$'\t' read -r rel dest new had; do
  oldsha=""
  if [ "$had" = 1 ]; then
    mkdir -p "$BK/files/$(dirname "${dest#/}")" && cp -p "$dest" "$BK/files/${dest#/}" \
      || { rm -rf "$BK"; fail "backup of $dest failed; nothing installed"; }
    oldsha="$(sha256sum "$dest" | cut -d' ' -f1)"
    [ "$(sha256sum "$BK/files/${dest#/}" | cut -d' ' -f1)" = "$oldsha" ] || { rm -rf "$BK"; fail "backup of $dest does not match; nothing installed"; }
  fi
  printf '%s\t%s\t%s\n' "$dest" "$had" "$oldsha" >> "$BK/map.tsv.tmp" || { rm -rf "$BK"; fail "cannot write $BK/map.tsv; nothing installed"; }
done < "$PLAN"
# publish the map only when it is complete: map.check (entry count and hash) first, then rename map.tsv into place
{ printf '%s\t%s\n' "$(( $(wc -l < "$BK/map.tsv.tmp") ))" "$(sha256sum "$BK/map.tsv.tmp" | cut -d' ' -f1)" > "$BK/map.check.tmp" \
    && mv -f "$BK/map.check.tmp" "$BK/map.check" && mv -f "$BK/map.tsv.tmp" "$BK/map.tsv" \
    && [ -z "$(map_problem "$BK")" ]; } || { rm -rf "$BK"; fail "cannot publish $BK/map.tsv; nothing installed"; }
# marker: from here until the receipt is written, a crash leaves the files half-swapped. The third field is the
# --force-reinstall flag, so recovery from an interrupted drill does not blacklist a good manifest.
printf '%s\t%s\t%s\n' "$BK" "$LOCAL_MANIFEST" "$FORCE" > "$STATE/install-in-progress.tmp" && mv -f "$STATE/install-in-progress.tmp" "$STATE/install-in-progress" \
  || { rm -f "$STATE/install-in-progress.tmp"; rm -rf "$BK"; fail "cannot write the install marker; nothing installed"; }
while IFS=$'\t' read -r rel dest new had; do
  tmp=''
  if ! { (umask 022; mkdir -p "$(dirname "$dest")") && tmp="$(mktemp "$dest.XXXXXX")" \
         && cp "$STAGE/$rel" "$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$dest"; }; then
    [ -n "$tmp" ] && rm -f "$tmp"  # no half-written temp file left beside the rules
    log "install failed at $dest; rolling back"; rollback_or_die "$BK" "install failed at $dest"; fail "install failed at $dest (rolled back)"
  fi
done < "$PLAN"
# verify what is on disk, not what we meant to write
while IFS=$'\t' read -r rel dest new had; do
  [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$new" ] || { rollback_or_die "$BK" "post-install hash mismatch at $dest"; fail "post-install hash mismatch at $dest (rolled back)"; }
done < "$PLAN"
# canary health check: a failing change rolls itself back. GITHUB_TOKEN is not passed to it, and tokens in its
# output are redacted before they reach the log or the receipt.
if [ -n "${CLOUD_RULES_HEALTH_CMD:-}" ]; then
  if ! env -u GITHUB_TOKEN -u GITHUB_TOKEN_FILE -u CLOUD_RULES_CANARY_TOKEN_FILE CLOUD_RULES_TARGET_DIR="$TARGET_DIR" CLOUD_RULES_COMMIT="$SHA" CLOUD_RULES_MANIFEST="$LOCAL_MANIFEST" \
       timeout -k 10 "$HEALTH_TIMEOUT" bash -c "$CLOUD_RULES_HEALTH_CMD" >"$STAGE/health.log" 2>&1; then
    why="health check failed for $SHA (manifest ${LOCAL_MANIFEST:0:12}): $(sed -E 's/(bearer)[[:space:]]+[^[:space:]]+/\1 [redacted]/gI; s/(gh[pousr]_|github_pat_)[A-Za-z0-9_]+/[redacted]/g' "$STAGE/health.log" | tail -c 300 | tr '\n"\\' '   ')"
    rollback_or_die "$BK" "$why"
    # a --force-reinstall drill must not blacklist a manifest that is in fact good
    [ "$FORCE" = 1 ] || echo "$LOCAL_MANIFEST" >> "$STATE/bad-manifests"
    write_receipt rolled-back "" "" "" "$why"
    log "$why; rolled back to the previous rules"; exit 1
  fi
fi
py - "$PLAN" > "$STAGE/files.json" <<'PY'
import json, sys
print(json.dumps([{'path': r[0], 'dest': r[1], 'sha256': r[2]} for r in (l.rstrip('\n').split('\t') for l in open(sys.argv[1]))]))
PY
# keep the 20 newest backups (by sequence number, not by clock)
list_backups | head -n -20 | while read -r old; do [ -n "$old" ] && rm -rf "${STATE:?}/backups/$old"; done
# install fully done and verified: drop the marker BEFORE the receipt (a crash between the two leaves a complete
# install and a stale receipt, which the next run reconciles; the reverse would roll back a good install)
# install-unreceipted keeps this transaction (its backup) until the receipt is written, so a retry after a failed
# receipt write records it instead of backing up the new files as if they were the previous ones
printf '%s\t%s\t%s\n' "$BK" "$LOCAL_MANIFEST" "$SHA" > "$STATE/install-unreceipted.tmp" \
  && mv -f "$STATE/install-unreceipted.tmp" "$STATE/install-unreceipted" \
  || { rm -f "$STATE/install-unreceipted.tmp"; log "could not record the install transaction; a failed receipt write would not be reconciled"; }
rm -f "$STATE/install-in-progress" "$STATE/waiting-since"
bk_extra="$(py - "$BK" "$VERIFICATION" <<'PY'
import json, sys
print(json.dumps({'backup': sys.argv[1], 'verification': json.loads(sys.argv[2])}))
PY
)"
write_receipt installed "$SHA" "$LOCAL_MANIFEST" "$STAGE/files.json" "$bk_extra" \
  || { log "installed $SHA but the receipt could not be written; the next run records it against $BK"; exit 1; }
rm -f "$STATE/install-unreceipted"
log "installed $SHA (manifest ${LOCAL_MANIFEST:0:12}); undo: $0 --undo"
