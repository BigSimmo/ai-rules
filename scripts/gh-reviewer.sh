#!/usr/bin/env sh
# Run gh as bigsimmo-reviewer[bot]. See gh-reviewer.mjs.
exec node "$(dirname "$0")/gh-reviewer.mjs" "$@"
