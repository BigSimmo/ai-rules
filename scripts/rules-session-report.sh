#!/usr/bin/env bash
# Prove, from inside an agent session, which rules that session actually loaded.
# Hashes the loaded rule files, reads the commit/status/hold from the pull receipt, and POSTs one
# session report to the Edge Hub check-in endpoint. Needs only bash, curl and python3.
#
#   rules-session-report.sh [--url URL] [--token-file FILE] [--host NAME] [--state DIR] [--dir DIR]
#
# Config (environment; the flags above override):
#   RULES_REPORT_URL         required; Edge Hub check-in endpoint (https only)
#   RULES_REPORT_TOKEN_FILE  required; file holding the bearer token (never put on a command line)
#   RULES_REPORT_HOST        required; host label, lowercase letters, digits and hyphens
#   CLOUD_RULES_STATE        receipt dir written by cloud-rules-pull.sh (default /var/lib/ai-rules-cloud)
#   RULES_LOADED_DIR         dir the session loaded rules from (default $CLOUD_RULES_TARGET_DIR or /opt/ai-rules)
#   RULES_REPORT_ALLOW_HTTP  set to 1 to allow a plain http URL (tests only)
# Exit: 0 report accepted (2xx); 2 receipt missing, unreadable or without a commit yet (nothing sent); 1 any other failure.
set -uo pipefail

log() { echo "rules-session-report: $*" >&2; }
URL="${RULES_REPORT_URL:-}"; TOKEN_FILE="${RULES_REPORT_TOKEN_FILE:-}"; HOST="${RULES_REPORT_HOST:-}"
STATE="${CLOUD_RULES_STATE:-/var/lib/ai-rules-cloud}"
LOADED="${RULES_LOADED_DIR:-${CLOUD_RULES_TARGET_DIR:-/opt/ai-rules}}"
while [ $# -gt 0 ]; do
  case "$1" in --url|--token-file|--host|--state|--dir) [ $# -ge 2 ] || { log "$1 needs a value"; exit 1; } ;; esac
  case "$1" in
    --url) URL="${2:-}"; shift 2 ;; --token-file) TOKEN_FILE="${2:-}"; shift 2 ;; --host) HOST="${2:-}"; shift 2 ;;
    --state) STATE="${2:-}"; shift 2 ;; --dir) LOADED="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) log "unknown option: $1"; exit 1 ;;
  esac
done

[ -n "$URL" ] || { log "RULES_REPORT_URL is required"; exit 1; }
[ -n "$TOKEN_FILE" ] || { log "RULES_REPORT_TOKEN_FILE is required"; exit 1; }
[[ "$HOST" =~ ^[a-z0-9][a-z0-9-]{0,63}$ ]] || { log "RULES_REPORT_HOST is required and must match ^[a-z0-9][a-z0-9-]{0,63}\$"; exit 1; }
PROTO='=https'; [ "${RULES_REPORT_ALLOW_HTTP:-}" = 1 ] && PROTO='=http,https'
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

RECEIPT="$STATE/receipt.json"
[ -r "$RECEIPT" ] || { log "pull receipt missing or unreadable at $RECEIPT; run cloud-rules-pull.sh first"; exit 2; }
MANIFEST="$(python3 -I "$HERE/cloud-rules-manifest.py" --root "$LOADED" --hash 2>/dev/null)" \
  || { log "cannot hash the loaded rules in $LOADED"; exit 1; }

TMP="$(mktemp -d)" || { log "cannot create a temp dir"; exit 1; }
trap 'rm -rf "$TMP"' EXIT
python3 -I - "$RECEIPT" "$HOST" "$MANIFEST" > "$TMP/body.json" <<'PY'
import datetime, json, re, sys
path, host, manifest = sys.argv[1:4]
try:
    r = json.load(open(path))
    commit, status, hold = r['commit'], r['status'], r['hold']
    assert isinstance(commit, str) and re.fullmatch(r'[0-9a-f]{40}', commit)
    assert isinstance(status, str) and isinstance(hold, bool)
except Exception:
    sys.exit(2)
print(json.dumps({'agent': 'ai-rules', 'kind': 'source', 'host': host, 'source': 'session',
                  'manifest_sha256': manifest, 'commit': commit,
                  'reported_utc': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                  'status': status, 'hold': hold}))
PY
rc=$?
[ "$rc" = 0 ] || { log "pull receipt at $RECEIPT has no valid commit, status and hold; nothing sent"; exit 2; }

[ -r "$TOKEN_FILE" ] || { log "token file is not readable"; exit 1; }
_RPT_TOK="$(cat "$TOKEN_FILE")"  # shell-local, never exported; trailing newlines are stripped
case "$_RPT_TOK" in
  ""|*\"*|*\\*|*$'\n'*|*$'\r'*) unset _RPT_TOK; log "token is empty or contains a quote, backslash or newline; nothing sent"; exit 1 ;;
esac
# the token reaches curl as a config line on stdin (printf is a builtin), so it is never in argv
printf 'header = "Authorization: Bearer %s"\n' "$_RPT_TOK" \
  | curl -K - --proto "$PROTO" -fsS --max-time 30 --max-filesize 65536 -o /dev/null \
      -H 'Content-Type: application/json' --data-binary "@$TMP/body.json" -- "$URL" 2>/dev/null
rc=$?
unset _RPT_TOK
if [ "$rc" = 0 ]; then log "reported host=$HOST manifest=${MANIFEST:0:12}: accepted"; exit 0; fi
log "report to the hub failed (curl exit $rc)"; exit 1
