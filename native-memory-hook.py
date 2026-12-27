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
    # Serialise inside the guarded block so an unencodable rewrite also denies.
    output=json.dumps(result,separators=(',',':'))
except BaseException:
    # BaseException: a runtime that exits or is interrupted during import must still deny.
    output=json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny','permissionDecisionReason':'Native memory caller or scope could not be verified.'}},separators=(',',':'))
print(output)
