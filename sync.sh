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
# A full sync (no scope flag) also copies hooks-src/supermemory_hook.py over the Antigravity/Gemini CLI
# (.gemini/config/hooks) and Grok CLI (.grok/hooks) installed copies; --check reports them when they differ.
#
# Each target holds the shared text between a BEGIN and an END marker line. Everything outside the
# markers belongs to that tool (its own notes, Ward Flow rules, saved memories) and is never touched.
# A target missing either marker is reported and skipped rather than guessed at. Exit 1 means at
# least one copy differs (with --check) or is missing its markers.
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
  # Keep the first failure but still run every feature check, so one run reports all drift.
  rc=0
  python "$py_dir/sync_delivery.py" --scope "$scope" "$mode" || rc=$?
  for feature in prompt-perfector paperclip-router supermemory-hook; do
    python "$py_dir/shared-feature-deploy.py" --repo-root "$py_dir" --feature "$feature" --check || { frc=$?; [ "$rc" -ne 0 ] || rc=$frc; }
  done
  exit "$rc"
fi

python "$py_dir/sync_delivery.py" --scope "$scope" "$mode"
rc=$?
# The Antigravity/Gemini CLI and Grok CLI copies of supermemory_hook.py are plain copies of hooks-src/supermemory_hook.py.
# Only after the main sync succeeded, so a failed sync never leaves a half-applied install.
if [ "$scope" = "all" ] && [ "$rc" -eq 0 ]; then
  python "$py_dir/shared-feature-deploy.py" --repo-root "$py_dir" --feature supermemory-hook --apply || rc=$?
fi
exit "$rc"
