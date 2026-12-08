#!/usr/bin/env bash
# Josh's one-sitting approval of ai-rules pull requests (rules-approval gate, plan Amendment 12).
# Same behaviour as sign-rules-decisions.ps1 (see its help for details):
#   lists open PRs whose rules-approval check failed, asks once, then for each exact head creates the
#   SSH-signed tag rules-decision/pr-<N>-<first 12 of head SHA> with your configured SSH signing key
#   (1Password SSH agent), verifies it locally against origin/main's rules-approval-signers, pushes it
#   with a plain push, and re-triggers the check (re-run, or close+reopen when the run predates the
#   current signers file on main).
# Never reads or prints key material, never merges, never enables auto-merge, never edits signers.
#
# Usage: scripts/sign-rules-decisions.sh [--dry-run] [--yes] [--pr N]... [--repo owner/name] [--path DIR]
set -uo pipefail
echo 'RETIRED (Josh, 9 Dec 2026: "I don'\''t want a signature"): the signed rules-approval tag is no longer required to merge ai-rules pull requests. This script does nothing.' >&2
exit 0
REPO=BigSimmo/ai-rules
REPO_PATH=$(cd "$(dirname "$0")/.." && pwd)
DRY=0; YES=0; ONLY=()
PRINCIPAL=josh-rules-approval; CHECK=rules-approval
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;; --yes) YES=1 ;;
    --pr) ONLY+=("$2"); shift ;; --repo) REPO=$2; shift ;; --path) REPO_PATH=$2; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac; shift
done
stop() { echo "STOP: $*" >&2; exit 1; }
g() { git -C "$REPO_PATH" "$@"; }
command -v git >/dev/null || stop "git is not on PATH"
command -v gh >/dev/null || stop "gh is not on PATH"
gh auth status >/dev/null 2>&1 || stop "gh is not signed in (run: gh auth login)"
g rev-parse --git-dir >/dev/null 2>&1 || stop "$REPO_PATH is not a git checkout"
if [ $DRY -eq 0 ]; then
  [ "$(g config --get gpg.format)" = ssh ] || stop "git gpg.format is not ssh (configure 1Password Git signing)"
  g config --name-only --get-regexp '^user\.signingkey$' >/dev/null || stop "git user.signingkey is not set (configure 1Password Git signing)"
fi
g fetch --quiet --no-tags origin main || stop "git fetch origin main failed"

SIGNERS=$(mktemp); trap 'rm -f "$SIGNERS"' EXIT
g show origin/main:rules-approval-signers > "$SIGNERS" 2>/dev/null
ready=1; n=0
while read -r first _; do
  case "$first" in ''|'#'*) continue ;; esac
  n=$((n+1)); [ "$first" = "$PRINCIPAL" ] || ready=0
done < "$SIGNERS"
[ $n -gt 0 ] || ready=0
since=$(gh api "repos/$REPO/commits?path=rules-approval-signers&sha=main&per_page=1" --jq '.[0].commit.committer.date')
epoch() { date -d "$1" +%s 2>/dev/null || python3 -c "import sys,datetime;print(int(datetime.datetime.fromisoformat(sys.argv[1].replace('Z','+00:00')).timestamp()))" "$1"; }
since_s=$(epoch "$since")

rows=()
while IFS=$'\t' read -r num sha draft title; do
  if [ ${#ONLY[@]} -gt 0 ] && ! printf '%s\n' "${ONLY[@]}" | grep -qx "$num"; then continue; fi
  link=$(gh pr checks "$num" -R "$REPO" --json name,state,link --jq ".[] | select(.name==\"$CHECK\" and .state==\"FAILURE\") | .link" 2>/dev/null | head -1)
  [ -n "$link" ] || continue
  tag="rules-decision/pr-$num-${sha:0:12}"
  run=$(printf '%s' "$link" | sed -n 's#.*/actions/runs/\([0-9]*\).*#\1#p')
  # Always reopen: a re-run reuses the original event's base, which may predate the current signers file.
  how=reopen
  exists=no; [ -n "$(g ls-remote --tags origin "refs/tags/$tag")" ] && exists=yes
  files=$(gh pr diff "$num" -R "$REPO" --name-only | paste -sd, -)
  rows+=("$num|$sha|$tag|$run|$how|$exists")
  d=""; [ "$draft" = true ] && d=" [draft]"
  echo "  #$num$d  $title"
  echo "      head $sha  tag $tag"
  echo "      $( [ $exists = yes ] && echo 'tag already pushed; will only re-trigger' || echo 'will sign'); check re-trigger: $how; files: $files"
done < <(gh pr list -R "$REPO" --state open --limit 100 --json number,headRefOid,isDraft,title --jq '.[] | [.number, .headRefOid, .isDraft, .title] | @tsv')

[ ${#rows[@]} -gt 0 ] || { echo "Nothing to sign: no open PR has a failing rules-approval check."; exit 0; }
if [ $ready -eq 0 ]; then
  echo "origin/main's rules-approval-signers has no $PRINCIPAL key yet, so no tag can verify." >&2
  echo "Add your approval public key to main first (see the PR that added this script)." >&2
  [ $DRY -eq 1 ] || exit 1
fi
[ $DRY -eq 1 ] && { echo "Dry run: nothing signed, pushed or re-run."; exit 0; }
if [ $YES -eq 0 ]; then
  read -r -p "Sign and push the approval tags for the heads above? Type yes to continue: " a
  [ "$a" = yes ] || { echo "Cancelled. Nothing changed."; exit 0; }
fi

failed=0
for r in "${rows[@]}"; do
  IFS='|' read -r num sha tag run how exists <<<"$r"
  printf '#%s: ' "$num"
  if [ "$exists" = no ]; then
    g fetch --quiet --no-tags origin "pull/$num/head" || { echo "could not fetch the head; skipped"; failed=1; continue; }
    cur=$(gh pr view "$num" -R "$REPO" --json headRefOid --jq .headRefOid)
    [ "$cur" = "$sha" ] || { echo "head moved to $cur since listing; skipped (run again)"; failed=1; continue; }
    # Reuse a tag left by an earlier run whose push failed; it is verified again below.
    g rev-parse -q --verify "refs/tags/$tag" >/dev/null || g -c gpg.format=ssh tag -s -m "approve PR $num at $sha" "$tag" "$sha" || { echo "signing failed or was cancelled; skipped"; failed=1; continue; }
    out=$(g -c gpg.format=ssh -c "gpg.ssh.allowedSignersFile=$SIGNERS" verify-tag --raw "$tag" 2>&1); rc=$?
    if [ $rc -ne 0 ] || ! grep -q "$PRINCIPAL" <<<"$out"; then
      g tag -d "$tag" >/dev/null 2>&1
      echo "tag did not verify against origin/main's signers; deleted locally, not pushed"; failed=1; continue
    fi
    g push origin "refs/tags/$tag" >/dev/null 2>&1 || { echo "push failed"; failed=1; continue; }
    printf 'signed and pushed %s; ' "$tag"
  fi
  if [ "$how" = rerun ]; then
    gh run rerun "$run" -R "$REPO" --failed >/dev/null 2>&1 && echo "re-ran the check" || echo "re-run failed; re-run it from the PR's Checks tab"
  else
    gh pr close "$num" -R "$REPO" >/dev/null 2>&1; gh pr reopen "$num" -R "$REPO" >/dev/null 2>&1 \
      && echo "closed and reopened the PR to re-run the check on the current base" || { echo "reopen failed; reopen PR #$num by hand"; failed=1; }
  fi
done
echo "Done. Nothing was merged and auto-merge was not touched. Check each PR, then merge with a merge commit yourself."
exit $failed
