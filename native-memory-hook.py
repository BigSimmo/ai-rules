"""Fixed native PreToolUse entry point; no model or environment identity fallback."""
import json
import sys
sys.path.insert(0,r'C:\Users\joshs\LocalNotes\BasicMemory\curated-supermemory\runtime')
try:
    import memory_ops
    raw=sys.stdin.buffer.read(65537)
    if len(raw)>65536:raise ValueError('oversize')
    rewritten=memory_ops.native_hook_arguments(json.loads(raw))
    result={'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'allow','updatedInput':rewritten}}
except Exception:
    result={'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny','permissionDecisionReason':'Native memory caller or scope could not be verified.'}}
print(json.dumps(result,separators=(',',':')))
