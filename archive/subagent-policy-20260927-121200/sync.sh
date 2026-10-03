#!/usr/bin/env bash
# Copies Josh's shared rules into each AI tool's own instructions file.
#
#   bash C:/Users/joshs/ai-rules/sync.sh           update every copy
#   bash C:/Users/joshs/ai-rules/sync.sh --check   report copies that differ; change nothing
#
# Each target holds the shared text between a BEGIN and an END marker line. Everything outside the
# markers belongs to that tool (its own notes, Ward Flow rules, saved memories) and is never touched.
# A target missing either marker is reported and skipped rather than guessed at. Exit 1 means at
# least one copy differs (with --check) or is missing its markers.
set -uo pipefail

dir="$(cd "$(dirname "$0")" && pwd)"
mode="${1:-sync}"

# block name | source file in this folder | target file
targets=(
  "josh-rules-core|core.md|$HOME/.claude/CLAUDE.md"
  "josh-rules-core|core.md|$HOME/.codex/AGENTS.md"
  "josh-rules-core|core.md|$HOME/.gemini/config/GEMINI.md"
  "josh-rules-reference|working-rules.md|$HOME/.gemini/config/skills/collaboration-policy/SKILL.md"
)

status=0
for entry in "${targets[@]}"; do
  IFS='|' read -r name src target <<<"$entry"
  begin_prefix="<!-- BEGIN:$name "
  begin_line="<!-- BEGIN:$name (copied from C:/Users/joshs/ai-rules/$src by sync.sh; edit that file, not this block) -->"
  end_line="<!-- END:$name -->"

  if [ ! -f "$target" ]; then
    echo "NO FILE          $target"; status=1; continue
  fi
  if [ "$(grep -cF "$begin_prefix" "$target")" != 1 ] || [ "$(grep -cF "$end_line" "$target")" != 1 ]; then
    echo "MARKERS MISSING  $target"; status=1; continue
  fi

  current="$(awk -v b="$begin_prefix" -v e="$end_line" \
    'index($0,b)==1{inside=1;next} index($0,e)==1{inside=0} inside' "$target" | tr -d '\r')"
  wanted="$(tr -d '\r' < "$dir/$src")"
  if [ "$current" = "$wanted" ]; then
    echo "same             $target"; continue
  fi
  if [ "$mode" = "--check" ]; then
    echo "DIFFERS          $target"; status=1; continue
  fi

  tmp="$target.sync-tmp"
  awk -v b="$begin_prefix" -v e="$end_line" -v bl="$begin_line" -v src="$dir/$src" '
    index($0,b)==1 { print bl; while ((getline line < src) > 0) { sub(/\r$/, "", line); print line }; close(src); skipping=1; next }
    index($0,e)==1 { skipping=0 }
    !skipping { print }
  ' "$target" > "$tmp" && mv "$tmp" "$target" && echo "updated          $target"
done
exit "$status"
