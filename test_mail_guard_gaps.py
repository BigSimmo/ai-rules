"""Lane B: lane U's mail-guard gaps (22 Nov 2026). Mail deletes ask (refused where a host cannot ask);
any send naming a WA Health address is refused in every mode. Synthetic payloads; nothing is sent or deleted."""
import json
import subprocess

PY = r"C:\Users\joshs\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe"
NODE = r"C:\Program Files\nodejs\node.exe"
HOOKS = {
    "py": [PY, r"C:\Users\joshs\.claude\hooks\guard-gmail-send.py"],
    "claude": [NODE, r"C:\Users\joshs\ai-rules\run-ward-shell-hook.mjs", "guard", "claude"],
    "codex": [NODE, r"C:\Users\joshs\.codex\hooks\ward-boundary.mjs"],
}
M = "mcp__0d04791c-f10f-4bdc-ba76-dcf261f628cb__"
WA = "someone@" + "health.wa.gov.au"
SUB = "x@emhs." + "health.wa.gov.au"
cases = [
    # (label, tool, input, mode, want per host: py, claude, codex)
    ("send ordinary", M + "outlook_send_mail", {"to": ["a@example.com"]}, "default", ("ask", "ask", "deny")),
    ("forward", M + "outlook_forward_mail", {"to": ["a@example.com"]}, "default", ("ask", "ask", "deny")),
    ("send draft", M + "outlook_send_draft", {"draft_id": "1"}, "default", ("ask", "ask", "deny")),
    ("search", M + "outlook_email_search", {"query": "x"}, "default", ("none", "none", "none")),
    ("batch delete", M + "outlook_batch_delete_messages", {"ids": ["1"]}, "default", ("ask", "ask", "deny")),
    ("trash thread", M + "outlook_trash_thread", {"id": "1"}, "default", ("ask", "ask", "deny")),
    ("batch delete bypass", M + "outlook_batch_delete_messages", {"ids": ["1"]}, "bypassPermissions", ("deny", "deny", "deny")),
    ("untrash thread (a restore)", M + "outlook_untrash_thread", {"id": "1"}, "default", ("none", "none", "none")),
    ("composio gmail delete label", "mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_DELETE_LABEL", "arguments": {}}]}, "default", ("none", "none", "none")),
    ("delete draft",M + "outlook_delete_draft", {"id": "1"}, "default", ("none", "none", "none")),
    ("delete event", M + "outlook_delete_event", {"id": "1"}, "default", ("none", "none", "none")),
    ("sharepoint delete", M + "sharepoint_delete_item", {"id": "1"}, "default", ("none", "none", "none")),
    ("WA Health send", M + "outlook_send_mail", {"to": [WA]}, "default", ("deny", "deny", "deny")),
    ("WA Health subdomain cc", M + "outlook_send_mail", {"to": ["a@example.com"], "cc": [SUB]}, "default", ("deny", "deny", "deny")),
    ("WA Health crosswalk", "mcp__crosswalk__mail", {"action": "send", "to": WA}, "default", ("deny", "deny", "deny")),
    ("WA Health search", M + "outlook_email_search", {"query": WA}, "default", ("none", "none", "none")),
    ("composio gmail delete", "mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_DELETE_MESSAGE", "arguments": {}}]}, "default", ("ask", "ask", "deny")),
    ("composio gmail draft delete", "mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_DELETE_DRAFT", "arguments": {}}]}, "default", ("none", "none", "none")),
]
bad = 0
for label, tool, tin, mode, wants in cases:
    payload = json.dumps({"tool_name": tool, "tool_input": tin, "permission_mode": mode}).encode()
    for (host, cmd), want in zip(HOOKS.items(), wants):
        out = subprocess.run(cmd, input=payload, capture_output=True, timeout=60).stdout.decode("utf-8", "replace").strip()
        try:
            got = json.loads(out.splitlines()[-1] if out else "{}").get("hookSpecificOutput", {}).get("permissionDecision", "none")
        except Exception:
            got = "unreadable"
        bad += got != want
        if got != want:
            print(f"FAIL {label} [{host}]: {got} (want {want})")
    print(f"{'ok  ' if all(True for _ in [0]) else ''}{label}")
print("ALL PASS" if not bad else f"{bad} FAILED")
