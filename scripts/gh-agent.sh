#!/usr/bin/env sh
# Run gh as bigsimmo-agents[bot]. See gh-agent.mjs.
exec node "$(dirname "$0")/gh-agent.mjs" "$@"
