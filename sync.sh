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

master="$dir/global-rules.md"
sync_generated() {
  local section="$1" target="$2"
  local begin="<!-- BEGIN:global-rules-$section -->"
  local end="<!-- END:global-rules-$section -->"
  local wanted current tmp

  if [ ! -r "$master" ] || [ ! -f "$target" ]; then
    echo "SOURCE UNAVAILABLE $master or $target"; return 1
  fi
  if [ "$(grep -cFx "$begin" "$master")" != 1 ] ||
     [ "$(grep -cFx "$end" "$master")" != 1 ] ||
     ! awk -v b="$begin" -v e="$end" '
       $0 == b { start=NR } $0 == e { finish=NR }
       END { exit !(start && finish && start < finish) }
     ' "$master"; then
    echo "MARKERS INVALID  $master ($section)"; return 1
  fi

  wanted="$(awk -v b="$begin" -v e="$end" '
    $0 == b { inside=1; next } $0 == e { inside=0 } inside { print }
  ' "$master")"
  if [ -z "${wanted//[[:space:]]/}" ]; then
    echo "SECTION EMPTY    $master ($section)"; return 1
  fi
  current="$(tr -d '\r' < "$target")"
  if [ "$current" = "$wanted" ]; then
    echo "same             $target"; return 0
  fi
  if [ "$mode" = "--check" ]; then
    echo "DIFFERS          $target"; return 1
  fi

  tmp="$target.sync-tmp"
  if printf '%s\n' "$wanted" > "$tmp" && mv "$tmp" "$target"; then
    echo "updated          $target"
  else
    echo "UPDATE FAILED    $target" >&2; return 1
  fi
}

if [ "$scope" = "all" ] || [ "$scope" = "local" ]; then
  sync_generated core "$dir/core.md" || exit 1
  sync_generated detail "$dir/working-rules.md" || exit 1
  sync_generated core "$dir/cursor-user-rules.txt" || exit 1
  sync_generated curated "$dir/curated-supermemory-saving.md" || exit 1
fi

if [ "$scope" = "local" ]; then
  exit 0
fi

# block name | source file in this folder | target file
targets=(
  "josh-rules-core|claude-core-import.md|$HOME/.claude/CLAUDE.md"
  "josh-rules-core|core.md|$HOME/.codex/AGENTS.md"
  "josh-rules-core|core.md|$HOME/.gemini/GEMINI.md"
  "josh-rules-core|core.md|$HOME/.config/opencode/AGENTS.md"
  "josh-rules-core|core.md|$HOME/.copilot/copilot-instructions.md"
  "josh-rules-core|core.md|$HOME/.trae/user_rules/josh-shared-core.md"
  "josh-rules-core|core.md|$HOME/.commandcode/AGENTS.md"
  "josh-rules-core|core.md|$HOME/.cursor/rules/josh-core.mdc"
  "josh-rules-core|core.md|$HOME/.grok/rules/josh-shared-core.md"
  "josh-rules-reference|working-rules.md|$HOME/.gemini/config/skills/collaboration-policy/SKILL.md"
  "codex-subagent-allocation|codex-subagent-rule.md|$HOME/.codex/AGENTS.md"
  "curated-supermemory-saving|curated-supermemory-saving.md|$HOME/.claude/CLAUDE.md"
  "curated-supermemory-saving|curated-supermemory-saving.md|$HOME/.codex/AGENTS.md"
  "curated-supermemory-saving|curated-supermemory-saving.md|$HOME/.gemini/GEMINI.md"
  "curated-supermemory-saving|curated-supermemory-saving.md|$HOME/.grok/rules/josh-shared-core.md"
  "josh-hermes-shared-core|core.md|$HOME/AppData/Local/hermes/SOUL.md"
  "curated-supermemory-saving|curated-supermemory-saving.md|$HOME/AppData/Local/hermes/SOUL.md"
  "curated-supermemory-saving|curated-supermemory-saving.md|$HOME/.cursor/rules/curated-supermemory-saving.mdc"
  "curated-supermemory-saving|curated-supermemory-saving.md|$HOME/.gemini/config/rules/antigravity-engineering-memory.md"
)
if [ "$scope" = "codex-subagents" ]; then
  targets=("codex-subagent-allocation|codex-subagent-rule.md|$HOME/.codex/AGENTS.md")
fi

status=0
for entry in "${targets[@]}"; do
  IFS='|' read -r name src target <<<"$entry"
  begin_prefix="<!-- BEGIN:$name "
  if [ "$name" = "josh-rules-core" ]; then
    begin_line="<!-- BEGIN:$name (generated from C:/Users/joshs/ai-rules/global-rules.md by sync.sh; edit that file, not this block) -->"
  elif [ "$name" = "curated-supermemory-saving" ]; then
    begin_line="<!-- BEGIN:$name (generated from C:/Users/joshs/ai-rules/global-rules.md by sync.sh; approved by Josh 18 Oct 2026, 17:12 AWST; edit that file, not this block) -->"
  elif [ "$name" = "josh-rules-reference" ]; then
    begin_line="<!-- BEGIN:$name (generated from C:/Users/joshs/ai-rules/global-rules.md by sync.sh; edit that file, not this block) -->"
  else
    begin_line="<!-- BEGIN:$name (copied from C:/Users/joshs/ai-rules/$src by sync.sh; edit that file, not this block) -->"
  fi
  end_line="<!-- END:$name -->"

  if [ ! -r "$dir/$src" ] || ! grep -q '[^[:space:]]' "$dir/$src"; then
    echo "SOURCE UNAVAILABLE $dir/$src"; status=1; continue
  fi
  if [ ! -f "$target" ]; then
    echo "NO FILE          $target"; status=1; continue
  fi
  if [ "$(grep -cF "$begin_prefix" "$target")" != 1 ] || [ "$(grep -cF "$end_line" "$target")" != 1 ]; then
    echo "MARKERS MISSING  $target"; status=1; continue
  fi
  if ! awk -v b="$begin_prefix" -v e="$end_line" '
    index($0,b)==1 { start=NR } index($0,e)==1 { finish=NR }
    END { exit !(start && finish && start < finish) }
  ' "$target"; then
    echo "MARKERS INVALID  $target"; status=1; continue
  fi

  current="$(awk -v b="$begin_prefix" -v e="$end_line" \
    'index($0,b)==1{inside=1;next} index($0,e)==1{inside=0} inside' "$target" | tr -d '\r')"
  wanted="$(tr -d '\r' < "$dir/$src")"
  current_begin="$(grep -F "$begin_prefix" "$target")"
  if [ "$current" = "$wanted" ] && [ "$current_begin" = "$begin_line" ]; then
    echo "same             $target"; continue
  fi
  if [ "$mode" = "--check" ]; then
    echo "DIFFERS          $target"; status=1; continue
  fi

  tmp="$target.sync-tmp"
  if awk -v b="$begin_prefix" -v e="$end_line" -v bl="$begin_line" -v src="$dir/$src" '
    index($0,b)==1 { print bl; while ((getline line < src) > 0) { sub(/\r$/, "", line); print line }; close(src); skipping=1; next }
    index($0,e)==1 { skipping=0 }
    !skipping { print }
  ' "$target" > "$tmp" && mv "$tmp" "$target"; then
    echo "updated          $target"
  else
    echo "UPDATE FAILED    $target" >&2; status=1
  fi
done
exit "$status"
