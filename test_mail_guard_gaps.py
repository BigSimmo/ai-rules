"""Mail-guard regression tests across Hermes, Claude Code, and Codex.
Synthetic payloads; nothing is sent or deleted."""
import json
import subprocess

NODE = r"C:\Program Files\nodejs\node.exe"
HOOKS = {
    "hermes": [NODE, r"C:\Users\joshs\ai-rules\hermes-mail-guard-adapter.mjs"],
    "claude": [NODE, r"C:\Users\joshs\ai-rules\run-ward-shell-hook.mjs", "guard", "claude"],
    "codex": [NODE, r"C:\Users\joshs\.codex\hooks\ward-boundary.mjs"],
}
M = "mcp__0d04791c-f10f-4bdc-ba76-dcf261f628cb__"
OL = "mcp__outlook_local__"
WA = "someone@" + "health.wa.gov.au"
SUB = "x@emhs." + "health.wa.gov.au"
cases = [
    # (label, tool, input, mode, want per host: hermes, claude, codex)
    ("send ordinary", M + "outlook_send_mail", {"to": ["a@example.com"]}, "default", ("deny", "ask", "deny")),
    ("forward", M + "outlook_forward_mail", {"to": ["a@example.com"]}, "default", ("deny", "ask", "deny")),
    ("send draft", M + "outlook_send_draft", {"draft_id": "1"}, "default", ("deny", "ask", "deny")),
    ("search", M + "outlook_email_search", {"query": "x"}, "default", ("none", "none", "none")),
    ("batch delete", M + "outlook_batch_delete_messages", {"ids": ["1"]}, "default", ("deny", "ask", "deny")),
    ("trash thread (a move to Trash, allowed since 10 Dec 2026)", M + "outlook_trash_thread", {"id": "1"}, "default", ("none", "none", "none")),
    ("batch delete bypass", M + "outlook_batch_delete_messages", {"ids": ["1"]}, "bypassPermissions", ("deny", "deny", "deny")),
    ("untrash thread (a restore)", M + "outlook_untrash_thread", {"id": "1"}, "default", ("none", "none", "none")),
    ("composio gmail delete label", "mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_DELETE_LABEL", "arguments": {}}]}, "default", ("none", "none", "none")),
    ("delete draft", M + "outlook_delete_draft", {"id": "1"}, "default", ("none", "none", "none")),
    ("delete event", M + "outlook_delete_event", {"id": "1"}, "default", ("none", "none", "none")),
    ("sharepoint delete", M + "sharepoint_delete_item", {"id": "1"}, "default", ("none", "none", "none")),
    ("WA Health send", M + "outlook_send_mail", {"to": [WA]}, "default", ("deny", "deny", "deny")),
    ("WA Health subdomain cc", M + "outlook_send_mail", {"to": ["a@example.com"], "cc": [SUB]}, "default", ("deny", "deny", "deny")),
    ("WA Health Exchange DN", OL + "send_mail", {"to": ["/o=HealthWA/ou=Exchange"]}, "default", ("deny", "deny", "deny")),
    ("WA Health crosswalk", "mcp__crosswalk__mail", {"action": "send", "to": WA}, "default", ("deny", "deny", "deny")),
    ("WA Health privacy hard-deny", M + "outlook_send_mail", {"to": ["privacy@" + "health.wa.gov.au"]}, "default", ("deny", "deny", "deny")),
    ("WA Health servicedesk hard-deny", OL + "outlook_send", {"to": ["servicedesk@" + "health.wa.gov.au"]}, "default", ("deny", "deny", "deny")),
    ("outlook_local WA Health send hard-deny", OL + "outlook_send", {"to": [WA]}, "default", ("deny", "deny", "deny")),
    ("outlook_local omitted store defaults WA Health hard-deny", OL + "outlook_send", {"to": ["a@example.com"]}, "default", ("deny", "deny", "deny")),
    ("outlook_local ordinary send -> Hermes Telegram", OL + "outlook_send", {"to": ["a@example.com"], "store": "josh@stoicable.com"}, "default", ("none", "ask", "deny")),
    ("outlook_local saved draft -> Hermes Telegram", OL + "outlook_send_draft", {"draft_id": "1"}, "default", ("none", "ask", "deny")),
    ("WA Health search", M + "outlook_email_search", {"query": WA}, "default", ("none", "none", "none")),
    ("outlook_local move allowed", OL + "outlook_move", {"id": "1", "folder": "Archive"}, "default", ("none", "none", "none")),
    ("outlook_local draft allowed", OL + "outlook_draft", {"to": [WA], "body": "x"}, "default", ("none", "none", "none")),
    ("outlook_local flag allowed", OL + "outlook_flag", {"id": "1"}, "default", ("none", "none", "none")),
    ("outlook_local mark allowed", OL + "outlook_mark", {"id": "1"}, "default", ("none", "none", "none")),
    ("outlook_local categorise allowed", OL + "outlook_categorise", {"id": "1"}, "default", ("none", "none", "none")),
    ("crosswalk agent mail allowed", "mcp__crosswalk__mail", {"action": "send", "to": "1111-2222-3333-4444@crosswalk.to"}, "default", ("none", "none", "none")),
    ("crosswalk human mail blocked", "mcp__crosswalk__mail", {"action": "send", "to": "person@example.com"}, "default", ("deny", "ask", "deny")),
    ("composio gmail delete", "mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_DELETE_MESSAGE", "arguments": {}}]}, "default", ("deny", "ask", "deny")),
    ("composio gmail draft delete", "mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_DELETE_DRAFT", "arguments": {}}]}, "default", ("none", "none", "none")),
]
bad = 0
for label, tool, tin, mode, wants in cases:
    for (host, cmd), want in zip(HOOKS.items(), wants):
        body = {"tool_name": tool, "args" if host == "hermes" else "tool_input": tin, "permission_mode": mode}
        out = subprocess.run(cmd, input=json.dumps(body).encode(), capture_output=True, timeout=60).stdout.decode("utf-8", "replace").strip()
        try:
            parsed = json.loads(out.splitlines()[-1] if out else "{}")
            if host == "hermes":
                got = "deny" if parsed.get("action") == "block" else "none"
            else:
                got = parsed.get("hookSpecificOutput", {}).get("permissionDecision", "none")
        except Exception:
            got = "unreadable"
        bad += got != want
        if got != want:
            print(f"FAIL {label} [{host}]: {got} (want {want})")
    print(f"ok  {label}")
print("ALL PASS" if not bad else f"{bad} FAILED")
if bad:
    raise SystemExit(1)
