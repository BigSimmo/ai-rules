#!/usr/bin/env bash
# Regenerates Josh's shared rules from global-rules.md, then copies them into each AI tool.
#
#   bash C:/Users/joshs/ai-rules/sync.sh           update every copy
#   bash C:/Users/joshs/ai-rules/sync.sh --check   report copies that differ; change nothing
#   bash C:/Users/joshs/ai-rules/sync.sh --local [--check]
#     generate/check only this checkout's private derived files; never touch installed clients
#   bash C:/Users/joshs/ai-rules/sync.sh --codex-subagents [--check]
#     update/check only Codex's dedicated subagent rule; preserve other tools and global prose
#
#   bash sync.sh --public [--check]
#     generate/check only the approved public projection; never sync installed clients
#
# A full sync installs a missing Gemini hook, but never replaces an existing one.
# Conflicting Gemini copies block the shared feature, including Grok; --check reports drift.
#
# Each target holds the shared text between a BEGIN and an END marker line. Everything outside the
# markers belongs to that tool (its own notes, Ward Flow rules, saved memories) and is never touched.
# If a required target has invalid or missing markers, planning fails before any sync changes.
# Exit 1 reports drift, a conflict or a failed check or sync.
set -uo pipefail
# Git Bash launched from PowerShell may lack coreutils on PATH.
export PATH="/usr/bin:/bin:$PATH"

dir="$(cd "$(dirname "$0")" && pwd)"
# Native Windows Python cannot open an MSYS-style path (/c/Users/...) when MSYS
# argument conversion is off (MSYS_NO_PATHCONV=1 or MSYS2_ARG_CONV_EXCL=*), which
# makes it resolve to C:\c\Users\... . Convert for python calls only; bash keeps
# using the MSYS paths it needs.
py_dir="$dir"
if command -v cygpath >/dev/null 2>&1; then
  py_dir="$(cygpath -m "$dir")"
  # Git for Windows can report cygwin. Check the MSYS runtime so native
  # Cygwin installations keep their POSIX HOME.
  if [[ "${HOME:-}" == /* && ( "${OSTYPE:-}" == msys* || -f /usr/bin/msys-2.0.dll ) ]]; then
    native_home="$(cygpath -m "$HOME")" || exit 1
    export HOME="$native_home"
  fi
fi
mode="sync"
scope="all"
for arg in "$@"; do
  case "$arg" in
    --check) mode="--check" ;;
    --local) [ "$scope" = "all" ] || { echo "Choose one scope" >&2; exit 2; }; scope="local" ;;
    --codex-subagents) [ "$scope" = "all" ] || { echo "Choose one scope" >&2; exit 2; }; scope="codex-subagents" ;;
    --public) [ "$scope" = "all" ] || { echo "Choose one scope" >&2; exit 2; }; scope="public" ;;
    --repos) [ "$scope" = "all" ] || { echo "Choose one scope" >&2; exit 2; }; scope="repos" ;;
    *) echo "Usage: sync.sh [--check] [--local | --codex-subagents | --public | --repos]" >&2; exit 2 ;;
  esac
done

if [ "$scope" = "public" ]; then
  public_args=()
  [ "$mode" != "--check" ] || public_args+=(--check)
  exec python "$py_dir/generate-public-rules.py" "${public_args[@]}"
fi

if [ "$scope" = "repos" ]; then
  repo_args=()
  [ "$mode" != "--check" ] || repo_args+=(--check)
  exec python "$py_dir/repository_rule_targets.py" "${repo_args[@]}"
fi

if [ "$scope" = "all" ] && [ "$mode" = "--check" ]; then
  # Warn loudly if this checkout lags origin/main (local ref only; no network) so stale checkouts aren't misread as client drift.
  behind="$(git -C "$py_dir" rev-list --count HEAD..origin/main 2>/dev/null || echo 0)"
  if [ "${behind:-0}" -gt 0 ] 2>/dev/null; then
    echo "STALE_CHECKOUT   ai-rules HEAD is $behind commit(s) behind origin/main (run sync.sh or fast-forward before trusting diffs)"
  fi
  # Keep the first failure but still run every feature check, so one run reports all drift.
  rc=0
  python "$py_dir/sync_delivery.py" --scope "$scope" "$mode" || rc=$?
  for feature in prompt-perfector paperclip-router supermemory-hook; do
    python "$py_dir/shared-feature-deploy.py" --repo-root "$py_dir" --feature "$feature" --check || { frc=$?; [ "$rc" -ne 0 ] || rc=$frc; }
  done
  exit "$rc"
fi

if [ "$scope" != "local" ] && [ "$mode" = "sync" ]; then
  # Updates this folder first. It may replace this very file, so nothing below may run after it: keep the exec.
  exec python "$py_dir/sync_source.py" "$scope"
fi

python "$py_dir/sync_delivery.py" --scope "$scope" "$mode"
rc=$?
exit "$rc"
