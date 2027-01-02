"""Regression tests for Antigravity supermemory_hook.py PreToolUse MCP classification."""
import json
import os
import pathlib
import subprocess
import sys
import uuid
from datetime import datetime, timezone

# Run in interactive mode by default so an ambient HERMES_HEADLESS_NO_ASK=1 cannot turn
# expected 'ask' results into 'deny'. Headless cases below set it explicitly.
os.environ["HERMES_HEADLESS_NO_ASK"] = "0"

HOOK = r"C:\Users\joshs\.gemini\config\hooks\supermemory_hook.py"
SRC_HOOK = str(pathlib.Path(__file__).resolve().parent / "hooks-src" / "supermemory_hook.py")


# The hook keeps per-session state on disk (on the PC, in the real Antigravity and Grok Supermemory state folders), and a
# session that has been marked as touching patient mail stays held. Each run therefore gets its own session ids, so a
# mark left by an earlier run can't turn this run's "allow" cases into "deny". Calls within one run still share a session.
RUN_TAG = f"run{os.getpid()}-{uuid.uuid4().hex[:8]}"
# Each group of cases gets its own session too (24 Dec 2026): a hold left by one group, such as a private save in the
# hooks-src group, must not turn a later group's "allow" into "deny" (this is why "sm normal allow" failed on the PC).
GROUP = ["main"]
SESSION_KEYS = ("conversationId", "conversation_id", "session_id", "sessionId")


def tag_session(payload):
    if not isinstance(payload, dict):
        return payload
    tagged = dict(payload)
    for key in SESSION_KEYS:
        if isinstance(tagged.get(key), str):
            tagged[key] = f"{tagged[key]}-{GROUP[0]}-{RUN_TAG}"
    return tagged


def remove_run_state():
    """Delete only the state files this run created (their names carry RUN_TAG). Best effort."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("sm_hook_paths", SRC_HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        folders = {hook._state_dir_for("antigravity"), hook._state_dir_for("grok")}
    except Exception:
        return
    for folder in folders:
        try:
            for entry in pathlib.Path(folder).iterdir():
                if RUN_TAG in entry.name and entry.is_file():
                    entry.unlink()
        except OSError:
            pass


def run_hook(payload, hook_path=HOOK, event="PreToolUse", extra_args=None, env=None, allow_nonzero=False):
    cmd = [sys.executable, "-E", "-s", hook_path, event, *(extra_args or [])]
    p = subprocess.run(
        cmd,
        input=json.dumps(tag_session(payload)).encode(),
        capture_output=True,
        timeout=15,
        env=env,
    )
    if not allow_nonzero:
        assert p.returncode == 0, p.stderr.decode()
    return json.loads(p.stdout.decode()), p.returncode


def mcp(server, tool, args=None, conversation="test-mcp-regression-isolated"):
    return {
        "conversationId": conversation,
        "toolCall": {
            "name": "call_mcp_tool",
            "args": {"ServerName": server, "ToolName": tool, "Arguments": args or {}},
        },
    }


def main():
    fake_tok = "sk-" + "proj-1234567890abcdefghij"
    snake_case_secret = "password=synthetic_regression_fixture_value"
    src_colab_cases = [
        ("colab-headless clean run allow", mcp("colab-headless", "colab_run_script", {"gpu": "T4", "code": "import os\nprint(1+1, os.environ.get('PATH'))"}), "allow"),
        ("colab-headless multiline umrn col allow", mcp("colab-headless", "colab_run_script", {"code": "cols = ['umrn', 'dob']\n# ref 12345"}), "allow"),
        ("colab-headless WA email deny", mcp("colab-headless", "colab_run_script", {"code": "print('doc@health.wa.gov.au')"}), "deny"),
        ("colab-headless Exchange HealthWA deny", mcp("colab-headless", "colab_run_script", {"code": "/o=HealthWA"}), "deny"),
        ("colab-headless Health WA space path deny", mcp("colab-headless", "colab_session_upload", {"session": "s1", "local_path": r"G:\My Drive\Health WA\clinic.csv"}), "deny"),
        ("colab-headless bare Patient docs deny", mcp("colab-headless", "colab_session_upload", {"session": "s1", "local_path": r"G:\My Drive\Patient documents"}), "deny"),
        ("colab-headless relative Patient docs deny", mcp("colab-headless", "colab_session_upload", {"session": "s1", "local_path": "Patient documents/x.pdf"}), "deny"),
        ("colab-headless bare backslash secrets deny", mcp("colab-headless", "colab_session_upload", {"session": "s1", "local_path": r"D:\secrets"}), "deny"),
        ("colab-headless bare forward secrets deny", mcp("colab-headless", "colab_run_script", {"code": "ls('D:/secrets')"}), "deny"),
        ("colab-headless wsl bare secrets deny", mcp("colab-headless", "colab_session_upload", {"session": "s1", "local_path": "/mnt/d/secrets"}), "deny"),
        ("colab-headless dotenv deny", mcp("colab-headless", "colab_session_upload", {"session": "s1", "local_path": r"C:\app\.env"}), "deny"),
        ("colab-headless credentials json deny", mcp("colab-headless", "colab_session_upload", {"session": "s1", "local_path": r"C:\app\credentials.json"}), "deny"),
        ("colab-headless provider token deny", mcp("colab-headless", "colab_run_script", {"code": fake_tok}), "deny"),
        ("colab-headless PEM deny", mcp("colab-headless", "colab_run_script", {"code": "-----BEGIN RSA PRIVATE KEY-----\nMIIE"}), "deny"),
        ("colab-headless UMRN attached deny", mcp("colab-headless", "colab_run_script", {"code": "UMRN1234567"}), "deny"),
        ("colab-headless patient_umrn deny", mcp("colab-headless", "colab_run_script", {"code": "patient_umrn = 1234567"}), "deny"),
        ("colab-headless quoted UMRN deny", mcp("colab-headless", "colab_run_script", {"code": "df['umrn'] == '0123456'"}), "deny"),
        ("colab-headless hash UMRN deny", mcp("colab-headless", "colab_run_script", {"code": "umrn #1234567"}), "deny"),
        ("colab-headless second URL cred deny", mcp("colab-headless", "colab_run_script", {"code": "https://u:placeholder@example.com https://u:realpass99@example.com"}), "deny"),
        ("colab-mcp WA deny", mcp("colab-mcp", "open_colab_browser_connection", {"url": "https://health.wa.gov.au"}), "deny"),
        ("colab-mcp token deny", mcp("colab-mcp", "open_colab_browser_connection", {"url": f"https://example.com/?k={fake_tok}"}), "deny"),
        ("src sm read-only SOP URL allow", mcp("supermemory", "search_memory", {"query": "https://health.wa.gov.au/sop UMRN workflow"}), "allow"),
        ("src sm read-only S1a UMRN+name deny", mcp("supermemory", "search_memory", {"query": "Patient: Jane Citizen UMRN G1234567"}), "deny"),
        ("src sm read-only secret deny", mcp("supermemory", "search_memory", {"query": fake_tok}), "deny"),
        ("src sm read-only private session deny", {"conversationId": "test-priv", "temporary": True, "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "supermemory", "ToolName": "search_memory", "Arguments": {"query": "hello"}}}}, "deny"),
        ("src sm add_memory quoted opt-out allow", mcp("supermemory", "add_memory", {"content": 'Rule note: handle "do not save this" safely.'}), "allow"),
        ("src cloudflare docs allow", mcp("cloudflare", "docs", {"query": "workers"}), "allow"),
        ("src cloudflare search allow", mcp("cloudflare", "search", {"code": "spec"}), "allow"),
        ("src cloudflare usage_alert allow", mcp("cloudflare", "usage_alert", {}), "allow"),
        ("src cloudflare execute ask (strict, no prod window)", mcp("cloudflare", "execute", {"code": "() => 1"}), "ask"),
        ("src edge-hub edge_status allow", mcp("edge-hub", "edge_status", {}), "allow"),
        ("src edge-hub edge_monitor_check allow", mcp("edge-hub", "edge_monitor_check", {}), "allow"),
        ("src edge-hub edge_inbox_list allow", mcp("edge-hub", "edge_inbox_list", {}), "allow"),
        ("src edge-hub edge_ai_gateway_info allow", mcp("edge-hub", "edge_ai_gateway_info", {}), "allow"),
        ("src edge-hub edge_backups_list allow", mcp("edge-hub", "edge_backups_list", {}), "allow"),
        ("src edge-hub edge_watcher_list allow", mcp("edge-hub", "edge_watcher_list", {}), "allow"),
        ("src edge-hub edge_ops_query allow", mcp("edge-hub", "edge_ops_query", {}), "allow"),
        ("src edge-hub edge_workflow_status allow", mcp("edge-hub", "edge_workflow_status", {}), "allow"),
        ("src edge-hub edge_webhook_effect_status allow", mcp("edge-hub", "edge_webhook_effect_status", {}), "allow"),
        ("src edge-hub write allow", mcp("edge-hub", "edge_inbox_enqueue", {"title": "check", "body": "non-clinical note"}), "allow"),
        ("src edge-hub share link ask", mcp("edge-hub", "edge_share_create", {"path": "x"}), "ask"),
        ("src edge-hub pc command ask", mcp("edge-hub", "edge_pc_cmd_enqueue", {"command": "Get-Date"}), "ask"),
        ("src edge-hub write PHI deny", mcp("edge-hub", "edge_inbox_enqueue", {"title": "check", "body": "Jane Citizen UMRN: 1234567"}), "deny"),
        ("src cloudflare_cloudflare execute ask (strict, no prod window)", mcp("cloudflare_cloudflare", "execute", {"code": "() => 1"}), "ask"),
        # Josh 10 Dec 2026 (option A): memories blocked only for identifier + name together.
        ("src sm add_memory UMRN+name deny", mcp("supermemory", "add_memory", {"content": "Patient: Jane Citizen UMRN: A1234567"}), "deny"),
        ("src sm add_memory identifier alone allow", mcp("supermemory", "add_memory", {"content": "UMRN: A1234567 workflow note"}), "allow"),
        ("src sm add_memory clinical name no identifier allow", mcp("supermemory", "add_memory", {"content": "Patient: Jane Citizen on clozapine 200mg, DOB 14/05/1982"}), "allow"),
        ("src sm search_memory UMRN+name deny", mcp("supermemory", "search_memory", {"query": "Patient: Jane Citizen UMRN: A1234567"}), "deny"),
        ("src sm search_memory name only allow", mcp("supermemory", "search_memory", {"query": "Patient: Jane Citizen clozapine"}), "allow"),
        ("src sm add_memory opt-out still deny", mcp("supermemory", "add_memory", {"content": "<private>x</private>"}), "deny"),
        ("src crosswalk mail send name+DOB asks (one shared rule, Josh 11 Dec 2026)", mcp("crosswalk", "mail", {"action": "send", "to": "a@b.com", "body": "Patient: Jane Citizen DOB: 14/05/1982 clozapine"}), "ask"),
        ("src crosswalk mail send UMRN+name deny", mcp("crosswalk", "mail", {"action": "send", "to": "a@b.com", "body": "Patient: Jane Citizen UMRN 1234567"}), "deny"),
        ("src sm forget ask default", mcp("supermemory", "forget_memory", {"id": "1"}), "ask"),
        ("src sm add_memory snake-case credential deny", mcp("supermemory", "add_memory", {"content": snake_case_secret}), "deny"),
        ("src github merge_pull_request unverified ask", mcp("github-mcp-server", "merge_pull_request", {"pullNumber": 3920}), "ask"),
        ("src github merge_pull_request PHI deny", mcp("github-mcp-server", "merge_pull_request", {"pullNumber": 121, "commit_message": "Patient Jane Citizen UMRN: 1234567"}), "deny"),
        ("src github delete_repository ask", mcp("github-mcp-server", "delete_repository", {"owner": "BigSimmo", "repo": "x"}), "ask"),
        # Josh, 13 Dec 2026 (batch A): delete_file / delete_branch / delete_ref allow unless they name main or master (then refused as a push to main).
        ("src github delete_file no branch deny", mcp("github-mcp-server", "delete_file", {"path": "x"}), "deny"),
        ("src github delete_file main deny", mcp("github-mcp-server", "delete_file", {"path": "x", "branch": "main"}), "deny"),
        ("src github delete_file feature allow", mcp("github-mcp-server", "delete_file", {"path": "x", "branch": "feat/x"}), "allow"),
        ("src github delete_branch feature allow", mcp("github-mcp-server", "delete_branch", {"branch": "feat/x"}), "allow"),
        ("src github delete_branch main deny", mcp("github-mcp-server", "delete_branch", {"branch": "main"}), "deny"),
        ("src github delete_ref master deny", mcp("github-mcp-server", "delete_ref", {"ref": "refs/heads/master"}), "deny"),
        ("src github delete_ref feature allow", mcp("github-mcp-server", "delete_ref", {"ref": "heads/feat/x"}), "allow"),
        ("src github delete_branch unnamed ask", mcp("github-mcp-server", "delete_branch", {}), "ask"),
        # Josh, 13 Dec 2026 (batch A): a memory server needs a name token exactly equal to a memory product.
        ("src basic-memory delete_note ask", mcp("basic-memory", "delete_note", {"id": "x"}), "ask"),
        ("src claudeMemory delete_note ask", mcp("claudeMemory", "delete_note", {"id": "x"}), "ask"),
        # Josh, 13 Dec 2026 (batch A): Crosswalk 'remove', Supabase branch ops and non-production Cloudflare resources no longer ask.
        ("src crosswalk remove allow", mcp("crosswalk", "remove", {"channel": "c"}), "allow"),
        ("src supabase create_branch allow", mcp("supabase_mcp", "create_branch", {"project_id": "p", "name": "dev"}), "allow"),
        ("src supabase reset_branch allow", mcp("supabase_mcp", "reset_branch", {"branch_id": "b"}), "allow"),
        ("src supabase delete_branch allow", mcp("supabase_mcp", "delete_branch", {"branch_id": "b"}), "allow"),
        ("src cloudflare staging kv create allow", mcp("cloudflare_developer_platform", "kv_namespace_create", {"title": "app-staging"}), "allow"),
        ("src cloudflare staging r2 delete allow", mcp("cloudflare_developer_platform", "r2_bucket_delete", {"name": "scratch-b"}), "allow"),
        ("src cloudflare unnamed r2 delete ask", mcp("cloudflare_developer_platform", "r2_bucket_delete", {"name": "b"}), "ask"),
        # Josh, 10 Dec 2026: create/fork repository no longer ask.
        # Josh, 10 Dec 2026: Paperclip writes refuse a UMRN/MRN together with a likely patient name; a bare number is allowed.
        ("src paperclip create UMRN+name deny", mcp("paperclip", "paperclipCreateIssue", {"title": "Follow up", "description": "UMRN 1234567 Jane Citizen"}), "deny"),
        ("src paperclip update UMRN+name deny", mcp("paperclip", "paperclipUpdateIssue", {"id": "1", "comment": "Mrs Citizen UMRN 1234567"}), "deny"),
        ("src paperclip create name in title, MRN in description deny", mcp("paperclip", "paperclipCreateIssue", {"title": "Jane Citizen", "description": "MRN 123456"}), "deny"),
        ("src paperclip create UMRN alone allow", mcp("paperclip", "paperclipCreateIssue", {"title": "Check import", "description": "UMRN 1234567"}), "allow"),
        ("src paperclip update UMRN alone allow", mcp("paperclip", "paperclipUpdateIssue", {"id": "1", "comment": "UMRN 1234567"}), "allow"),
        ("src paperclip create WA Health mail text no identifier allow", mcp("paperclip", "paperclipCreateIssue", {"title": "Reply to Fiona Stanley Hospital", "description": "From: jane.citizen@health.wa.gov.au\nSubject: Roster for Royal Perth Hospital\nKind regards"}), "allow"),
        ("src paperclip api POST UMRN+name deny", mcp("paperclip", "paperclipApiRequest", {"method": "POST", "path": "/api/issues", "body": {"title": "CITIZEN, Jane  UMRN 1234567"}}), "deny"),
        ("src paperclip api GET with UMRN+name still allow (read)", mcp("paperclip", "paperclipApiRequest", {"method": "GET", "path": "/api/search?q=Jane Citizen UMRN 1234567"}), "allow"),
        ("src github create private repository allow", mcp("github-mcp-server", "create_repository", {"name": "x", "private": True}), "allow"),
        ("src github create public repository ask", mcp("github-mcp-server", "create_repository", {"name": "x", "private": False}), "ask"),
        ("src github create repository unstated visibility ask", mcp("github-mcp-server", "create_repository", {"name": "x"}), "ask"),
        ("src github fork_repository allow", mcp("github-mcp-server", "fork_repository", {"owner": "x", "repo": "y"}), "allow"),
        ("src github push_files main ask", mcp("github-mcp-server", "push_files", {"branch": "main"}), "ask"),
        ("src github create_or_update_file master ask", mcp("github-mcp-server", "create_or_update_file", {"branch": "master"}), "ask"),
        ("src github push_files feature allow", mcp("github-mcp-server", "push_files", {"branch": "feat/x"}), "allow"),
        # Review fixes, 10 Dec 2026: read-named secret tools and extra destructive verbs still ask.
        ("src unknown read-prefixed secret ask", mcp("brand_new_plugin", "get_secret"), "ask"),
        ("src unknown read-prefixed token ask", mcp("brand_new_plugin", "read_token"), "ask"),
        ("src unknown plain list allow", mcp("brand_new_plugin", "list_items"), "allow"),
        ("src unknown plain write allow", mcp("brand_new_plugin", "run_action"), "allow"),
        ("src unknown reset ask", mcp("brand_new_plugin", "reset_account"), "ask"),
        ("src unknown revoke ask", mcp("brand_new_plugin", "revoke_access"), "ask"),
        ("src unknown cancel ask", mcp("brand_new_plugin", "cancel_subscription"), "ask"),
        ("src composio multi secret-read ask", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_GET_ACCESS_TOKEN"}]}), "ask"),
        ("src composio multi read allow", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_FETCH_EMAILS"}]}), "allow"),
        # Vetted local MCP servers and cloudflare GET exemption (2026-12-16)
        ("src notion search allow", mcp("notion", "notion-search", {"query": "tasks"}), "allow"),
        ("src notion page trash allow", mcp("notion", "notion-delete-pages", {"page_ids": ["1"]}), "allow"),
        ("src notion update allow", mcp("notion", "notion-update-page", {"page_id": "1"}), "allow"),
        ("src outlook-local list allow", mcp("outlook-local", "outlook_list", {}), "allow"),
        ("src outlook-local WA draft allow", mcp("outlook-local", "outlook_draft", {"mailbox": "wa_health", "to": "doc@health.wa.gov.au", "body": "draft"}), "allow"),
        ("src zotero search allow", mcp("zotero", "zotero_search_items", {"query": "clozapine"}), "allow"),
        ("src clinical-rag search allow", mcp("clinical-rag", "search_clinical_docs", {"query": "MHA 2014"}), "allow"),
        ("src pc-monitor status allow", mcp("pc-monitor", "get_metrics", {}), "allow"),
        ("src search-everywhere search allow", mcp("search-everywhere", "search_files", {"query": "notes"}), "allow"),
        ("src agentvault list allow", mcp("agentvault", "list", {"vault": "api-keys"}), "allow"),
        ("src browser-use navigate example allow", mcp("browser-use", "navigate", {"url": "https://example.com"}), "allow"),
        ("src cloudflare execute GET allow", mcp("cloudflare", "execute", {"method": "GET", "path": "/zones"}), "allow"),
        ("src cloudflare execute POST ask (strict, no prod window)", mcp("cloudflare", "execute", {"method": "POST", "path": "/zones"}), "ask"),
        ("src cloudflare execute GET with code ask (strict, no prod window)", mcp("cloudflare", "execute", {"method": "GET", "code": "fetch()"}), "ask"),
        # Fail-closed safety gates on vetted servers (WA Health draft-only, UMRN+name, secret/origin, delete/billing)
        ("src outlook-local omitted store send deny", mcp("outlook-local", "outlook_send", {"to": "friend@example.com", "body": "hi"}), "deny"),
        ("src outlook-local WA domain send_draft deny", mcp("outlook-local", "outlook_send_draft", {"store": "wa_health", "to": "doc@health.wa.gov.au", "expected_sha256": "a" * 64}), "deny"),
        ("src outlook-local draft to any department allow", mcp("outlook-local", "outlook_draft", {"to": "privacy@health.wa.gov.au", "body": "draft"}), "allow"),
        ("src outlook-local external send_draft ask", mcp("outlook-local", "outlook_send_draft", {"store": "personal", "to": "friend@example.com", "expected_sha256": "a" * 64}), "ask"),
        ("src outlook-local reply without dry_run deny", mcp("outlook-local", "outlook_reply", {"store": "personal", "to": "friend@example.com"}), "deny"),
        ("src outlook-local delete_email ask", mcp("outlook-local", "delete_email", {"id": "1"}), "ask"),
        ("src notion write UMRN+name deny", mcp("notion", "notion-create-pages", {"content": "Patient: Jane Citizen UMRN: 1234567"}), "deny"),
        ("src notion read UMRN+name allow", mcp("notion", "notion-fetch", {"id": "Patient: Jane Citizen UMRN: 1234567"}), "allow"),
        ("src notion calendar cancel ask", mcp("notion", "notion-calendar-cancel-events", {"id": "1"}), "ask"),
        ("src notion calendar invite ask", mcp("notion", "notion-calendar-create-events", {"attendees": ["a@b.com"]}), "ask"),
        ("src browser-use WA Health origin deny", mcp("browser-use", "navigate", {"url": "https://health.wa.gov.au"}), "deny"),
        ("src browser-use 1password origin deny", mcp("browser-use", "navigate", {"url": "https://my.1password.com"}), "deny"),
        ("src agentvault 1password target ask", mcp("agentvault", "1password_list", {}), "ask"),
        ("src notion billing ask", mcp("notion", "create_checkout_session", {}), "ask"),
        ("src zotero billing ask", mcp("zotero", "pay_invoice", {}), "ask"),
        ("src clinical-rag billing ask", mcp("clinical-rag", "add_credits", {}), "ask"),
        ("src outlook-local billing ask", mcp("outlook-local", "upgrade_plan", {}), "ask"),
        ("src cloudflare short server execute GET allow", mcp("cloudflare", "execute", {"method": "GET", "path": "/zones"}), "allow"),
        ("src cloudflare short server execute POST ask (strict, no prod window)", mcp("cloudflare", "execute", {"method": "POST", "path": "/zones"}), "ask"),
        ("src cloudflare short server execute GET with code ask (strict, no prod window)", mcp("cloudflare", "execute", {"method": "GET", "code": "fetch()"}), "ask"),
        ("src unknown get_deployment_status allow (token boundaries)", mcp("brand_new_plugin", "get_deployment_status"), "allow"),
        ("src unknown list_workflow_runs allow (token boundaries)", mcp("brand_new_plugin", "list_workflow_runs"), "allow"),
        ("src unknown deploy_service ask (token boundaries)", mcp("brand_new_plugin", "deploy_service"), "ask"),
        ("src unknown redeploy ask", mcp("brand_new_plugin", "redeploy"), "ask"),
        ("src supabase describe_table allow", mcp("supabase_mcp", "describe_table", {"project_id": "p"}), "allow"),
        ("src supabase search_tables allow", mcp("supabase_mcp", "search_tables", {"project_id": "p"}), "allow"),
        ("src supabase read_schema allow", mcp("supabase_mcp", "read_schema", {"project_id": "p"}), "allow"),
        ("src supabase execute_sql comment column + trailing note allow", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "SELECT id, comment FROM notes -- benign"}), "allow"),
        ("src supabase execute_sql COMMENT ON ask (strict, no prod window)", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "COMMENT ON TABLE notes IS 'x'"}), "ask"),
        ("src supabase execute_sql comment hiding semicolon ask (strict, no prod window)", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "SELECT 1 -- ; DROP TABLE x"}), "ask"),
    ]
    GROUP[0] = "src"
    for label, payload, want in src_colab_cases:
        got = run_hook(payload, hook_path=SRC_HOOK)[0].get("decision")
        assert got == want, f"{label}: got {got}, want {want}"

    # #10: Gemini CLI BeforeTool compatibility (never emit 'ask'; deny->exit 2, allow->exit 0).
    import os
    GROUP[0] = "gemini"
    gemini_allow, rc_allow = run_hook(
        {"hook_event_name": "BeforeTool", "session_id": "gem-1", "tool_name": "mcp__supermemory__search_memory", "tool_input": {"query": "Perth weather"}},
        hook_path=SRC_HOOK,
        event="BeforeTool",
    )
    assert gemini_allow == {"decision": "allow"} and rc_allow == 0, f"gemini allow failed: {gemini_allow} rc={rc_allow}"
    gemini_forget, rc_forget = run_hook(
        {"hook_event_name": "BeforeTool", "session_id": "gem-1", "tool_name": "mcp__supermemory__forget_memory", "tool_input": {"id": "1"}},
        hook_path=SRC_HOOK,
        event="BeforeTool",
        allow_nonzero=True,
    )
    assert gemini_forget.get("decision") == "deny" and rc_forget == 2, f"gemini forget must deny(2) not ask: {gemini_forget} rc={rc_forget}"
    gemini_env = dict(os.environ, SUPERMEMORY_HOOK_CLIENT="gemini")
    gemini_env_ask, rc_env_ask = run_hook(
        {"session_id": "gem-2", "tool_name": "mcp__notion__notion-calendar-cancel-events", "tool_input": {"id": "1"}},
        hook_path=SRC_HOOK,
        event="PreToolUse",
        env=gemini_env,
        allow_nonzero=True,
    )
    assert gemini_env_ask.get("decision") == "deny" and rc_env_ask == 2, f"gemini env never asks: {gemini_env_ask} rc={rc_env_ask}"

    # Draft E (JOSA-783): a session that touched work mail without per-turn IDs stays held, so the
    # forget dedup checks below use their own conversation instead of the shared one above.
    # #10: Forget-memory dedup when shared-guard-adapter.mjs owns the prompt.
    dedup_allow, rc_dedup = run_hook(
        mcp("supermemory", "forget_memory", {"id": "1"}, conversation="test-mcp-forget-dedup"),
        hook_path=SRC_HOOK,
        extra_args=["--skip-forget-ask"],
    )
    assert dedup_allow.get("decision") == "allow" and rc_dedup == 0, f"dedup allow failed: {dedup_allow}"
    dedup_phi, _ = run_hook(
        mcp("supermemory", "forget_memory", {"id": "1", "reason": "Patient: Jane Citizen UMRN: A1234567"}, conversation="test-mcp-forget-dedup"),
        hook_path=SRC_HOOK,
        extra_args=["--skip-forget-ask"],
    )
    assert dedup_phi.get("decision") == "deny", f"dedup must keep PHI deny: {dedup_phi}"

    # Verify PreInvocation skips prefixed /remember and Stop advances lastCapturedStep past excluded turns.
    import importlib.util
    import tempfile
    spec = importlib.util.spec_from_file_location("sm_hook_src", SRC_HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Josh, 13 Dec 2026 (batch A): a memory server needs a name token exactly equal to a memory product (mirror of memory-guard.mjs).
    for name in ("memory", "basic-memory", "basicmemory", "claudeMemory", "supermemory", "plugin_supermemory_supermemory", "mem0", "zep-cloud", "letta", "openmemory"):
        assert mod._MEMORY_SERVER_RE.search(name), f"memory server: {name}"
    for name in ("memorystore-redis", "nomemoryleak", "memory\u00e9leak", "zeplin", "supermemoryfoo", "lettabox", "notion", "github-mcp-server", ""):
        assert not mod._MEMORY_SERVER_RE.search(name), f"not a memory server: {name}"

    # A credential remains sensitive even when its value resembles prose.
    assert mod.redact_secrets(snake_case_secret) == "password=[REDACTED:credential]"
    placeholder = "password=your_password_here"
    assert mod.redact_secrets(placeholder) == placeholder
    # Josh, 10 Dec 2026: production MCP writes are logged by hardstops, so keep it hermetic (temp log, fixture key).
    _prod_tmp = pathlib.Path(tempfile.mkdtemp(prefix="sm-hook-prod-"))
    os.environ["HERMES_PROD_LOG_PATH"] = str(_prod_tmp / "prod-writes.jsonl")
    os.environ["HERMES_ESTOP_PATH"] = str(_prod_tmp / "ESTOP")
    os.environ["HERMES_APPROVAL_HMAC_KEY"] = "synthetic-hook-test-key-not-real"
    os.environ["JOSH_APPROVER_ID"] = "999000111"
    assert mod.handle_pre_invocation({"lastUserInput": "ok /remember\nPlease review this long doc..."}) == {}
    assert mod._REMEMBER_USER_RE.match("ok /remember\n# Document Title\nbody...")

    # Josh, 10 Dec 2026: direct checks against the source hook (the host-hook case list below is skipped where the host hook is absent).
    for label, payload, want in [
        ("merge non-deploying allow", mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "notes-site", "pullNumber": 3}), "allow"),
        ("merge ward-flow-app ask", mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "Ward-Flow-app", "pullNumber": 3}), "ask"),
        ("merge database ask", mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "Database", "pullNumber": 3}), "ask"),
        ("gcloud config set project allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["config", "set", "project", "p1"]}), "allow"),
        ("gcloud labels allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["storage", "buckets", "update", "gs://b", "--update-labels=a=b"]}), "allow"),
        ("gcloud free api enable allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["services", "enable", "serviceusage.googleapis.com"]}), "allow"),
        # Josh, 13 Dec 2026 (batch A): ordinary gcloud changes allow; billing / IAM / secrets / SA keys / project delete / org / folders still ask.
        ("gcloud run api enable allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["services", "enable", "run.googleapis.com"]}), "allow"),
        ("gcloud iam sa key ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["iam", "service-accounts", "keys", "create", "f"]}), "ask"),
        ("gcloud secrets ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["secrets", "create", "s"]}), "ask"),
        ("gcloud project delete ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["projects", "delete", "p"]}), "ask"),
        ("gcloud folders ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["resource-manager", "folders", "create", "--display-name=f"]}), "ask"),
        ("gcloud config set account ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["config", "set", "account", "a"]}), "ask"),
        ("gcloud unauthenticated ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["run", "deploy", "s", "--allow-unauthenticated"]}), "ask"),
        ("gcloud update with other flag allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["run", "services", "update", "s", "--update-labels=a=b", "--memory=8Gi"]}), "allow"),
        ("gcloud delete resource named add-labels allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["compute", "instances", "delete", "add-labels"]}), "allow"),
        ("gcloud set-iam-policy add-labels ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["projects", "set-iam-policy", "add-labels"]}), "ask"),
        ("gcloud add-labels verb allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["compute", "instances", "add-labels", "vm", "--labels=a=b"]}), "allow"),
        ("gcloud billing ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["billing", "projects", "link", "p"]}), "ask"),
    ]:
        got = mod.handle_pre_tool(payload)["decision"]
        assert got == want, f"{label}: got {got}, want {want}"
    # Josh, 10 Dec 2026: bank matching is an exact host list; the loose 'bank'/'banking' labels and bankof/onlinebank/netbank prefixes are gone.
    _exact, _labels, _prefixes = mod._get_sensitive_origins()
    assert "commbank.com.au" in _exact and "bankofamerica.com" in _exact
    assert "bank" not in _labels and "banking" not in _labels and "commbank" in _labels
    assert _prefixes == ()
    # Josh, 10 Dec 2026: mail trash moves allow; permanent deletes still ask.
    for label, payload, want in [
        ("mail trash allow", mcp("gmail", "trash_message", {"id": "1"}), "allow"),
        ("mail delete ask", mcp("gmail", "delete_message", {"id": "1"}), "ask"),
        ("mail empty trash ask", mcp("gmail", "empty_trash", {}), "ask"),
    ]:
        got = mod.handle_pre_tool(payload)["decision"]
        assert got == want, f"{label}: got {got}, want {want}"
    # Josh, 10 Dec 2026: Railway writes prompt only for production.
    for label, payload, want in [
        ("railway staging allow", mcp("railway_mcp", "redeploy", {"environment": "staging"}), "allow"),
        ("railway staging plain variable allow", mcp("railway_mcp", "set-variables", {"environmentName": "dev", "variables": {"LOG_LEVEL": "debug", "PORT": "3000"}}), "allow"),
        ("railway staging secret variable ask (strict, no prod window)", mcp("railway_mcp", "set-variables", {"environmentName": "dev", "variables": {"DB_PASSWORD": "x"}}), "ask"),
        ("railway staging secret name entry ask (strict, no prod window)", mcp("railway_mcp", "set-variables", {"environmentName": "dev", "variables": [{"name": "API_TOKEN", "value": "x"}]}), "ask"),
        ("railway staging nested private key ask (strict, no prod window)", mcp("railway_mcp", "set-variables", {"environmentName": "dev", "variables": {"n": {"private_key": "x"}}}), "ask"),
        # The prod open window was deleted (Josh, 19 Dec 2026): in STRICT mode these production writes ask like any other.
        ("railway production ask (strict, no prod window)", mcp("railway_mcp", "redeploy", {"environment": "production"}), "ask"),
        ("railway id only ask (strict, no prod window)", mcp("railway_mcp", "redeploy", {"environmentId": "abc"}), "ask"),
        ("railway delete staging ask (strict, no prod window)", mcp("railway_mcp", "delete-service", {"environment": "staging"}), "ask"),
        ("railway volume ask (strict, no prod window)", mcp("railway_mcp", "update-volume", {"environment": "staging"}), "ask"),
    ]:
        got = mod.handle_pre_tool(payload)["decision"]
        assert got == want, f"{label}: got {got}, want {want}"
    # Josh, 10 Dec 2026 (batch 3): production MCP writes are classified and logged (the signed prod-open window was deleted, Josh 19 Dec 2026); billing always asks.
    sys.path.insert(0, str(pathlib.Path(SRC_HOOK).resolve().parent.parent))

    def _decide(payload):
        res = mod.handle_pre_tool(payload)
        return res["decision"], str(res.get("reason") or "")

    closed_writes = [
        ("supabase execute_sql write", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "update t set a = 1"})),
        ("supabase deploy_edge_function", mcp("supabase_mcp", "deploy_edge_function", {"project_id": "p"})),
        ("supabase merge_branch", mcp("supabase_mcp", "merge_branch", {"branch_id": "b"})),
        ("railway set-variables", mcp("railway_mcp", "set-variables", {"serviceId": "s"})),
        ("cloudflare execute POST", mcp("cloudflare_cloudflare", "execute", {"method": "POST", "path": "/zones"})),
        ("cloudflare d1 write", mcp("cloudflare_developer_platform", "d1_database_query", {"sql": "delete from t"})),
        ("cloudflare kv create", mcp("cloudflare_developer_platform", "kv_namespace_create", {"title": "k"})),
        ("cloudflare r2 delete", mcp("cloudflare_developer_platform", "r2_bucket_delete", {"name": "b"})),
        ("cloudflare hyperdrive edit", mcp("cloudflare_developer_platform", "hyperdrive_config_edit", {"id": "h"})),
    ]
    for label, payload in closed_writes:
        got, reason = _decide(payload)
        assert got == "ask" and "prod.mjs" not in reason, f"{label} (strict, no prod window): {got} {reason}"
    for label, payload, want in [
        ("supabase read-only sql allow", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "select 1"}), "allow"),
        ("supabase list allow", mcp("supabase_mcp", "list_tables", {"project_id": "p"}), "allow"),
        ("supabase dev branch create allow", mcp("supabase_mcp", "create_branch", {"project_id": "p", "name": "dev"}), "allow"),
        ("railway read allow", mcp("railway_mcp", "get-logs", {"environment": "production"}), "allow"),
        ("railway staging allow (not production)", mcp("railway_mcp", "redeploy", {"environment": "staging"}), "allow"),
        ("cloudflare GET allow", mcp("cloudflare_cloudflare", "execute", {"method": "GET", "path": "/zones"}), "allow"),
        ("cloudflare d1 read allow", mcp("cloudflare_developer_platform", "d1_database_query", {"sql": "select 1"}), "allow"),
        ("cloudflare list allow", mcp("cloudflare_developer_platform", "kv_namespaces_list", {}), "allow"),
        ("unknown server plain write allow (not production)", mcp("12005555-6729-45da-92ca-8f263eb3efc8", "run_action", {}), "allow"),
    ]:
        got, reason = _decide(payload)
        assert got == want, f"{label}: {got} {reason}"
    assert "execute_sql" in pathlib.Path(os.environ["HERMES_PROD_LOG_PATH"]).read_text(encoding="utf-8")
    # Billing and top-up actions always ask on any server; plain reads and 'credential' do not; existing denies stay.
    for server in ("brand_new_plugin", "12005555-6729-45da-92ca-8f263eb3efc8", "notion_notion", "paperclip"):
        for tool in ("create_checkout_session", "add_credits", "purchase_credits", "top_up_balance", "upgrade_plan", "change_subscription",
                     "add_payment_method", "pay_invoice", "buy_domain", "update_billing_address", "createCheckoutSession"):
            assert _decide(mcp(server, tool, {}))[0] == "ask", f"billing {server}.{tool}"
    # Josh, 13 Dec 2026 (batch A): only clear money actions; generic plan tools and git checkouts are not billing.
    for tool in ("change_plan", "select_plan", "choose_plan", "checkout", "checkout_branch", "switch_plan"):
        assert _decide(mcp("brand_new_plugin", tool, {}))[0] == "allow", f"not billing (batch A): {tool}"
    for tool in ("upgrade_plan", "create_checkout", "checkout_session", "purchase", "pay", "subscribe", "add_credits"):
        assert _decide(mcp("brand_new_plugin", tool, {}))[0] == "ask", f"billing (batch A): {tool}"
    for tool in ("list_invoices", "get_invoice", "get_billing_info", "list_payment_methods", "get_bucket_usage",
                 "list_credits", "get-checkout-session", "download_invoice", "create_checkpoint", "upgrade-database-major-version"):
        assert _decide(mcp("brand_new_plugin", tool, {}))[0] == "allow", f"not billing: {tool}"
    assert _decide(mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "STRIPE_CREATE_CHECKOUT_SESSION"}]}))[0] == "ask"
    assert _decide(mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "STRIPE_LIST_INVOICES"}]}))[0] == "allow"
    assert _decide(mcp("crosswalk", "mail", {"action": "send", "to": "doc@health.wa.gov.au"}))[0] == "deny"
    # Josh, 10 Dec 2026: headless mode allows NON-vital asks (with an alert) and still denies vital asks.
    import os as _os2
    _prev_headless = _os2.environ.get("HERMES_HEADLESS_NO_ASK")
    _os2.environ["HERMES_HEADLESS_NO_ASK"] = "1"
    try:
        res, code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "x"})))
        assert res["decision"] == "allow" and code == 0, (res, code)
        res, code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("gmail", "send_message", {"to": "friend@example.com"})))
        assert res["decision"] == "deny" and code == 2, (res, code)
        res, code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("github-mcp-server", "delete_file", {"path": "x"})))
        assert res["decision"] == "deny" and code == 2, (res, code)
        res, code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("gmail", "delete_message", {"id": "1"})))
        assert res["decision"] == "deny" and code == 2, (res, code)
        res, code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("gmail", "send_message", {"to": "d@health.wa.gov.au"})))
        assert res["decision"] == "deny" and code == 2, (res, code)
    finally:
        if _prev_headless is None:
            _os2.environ.pop("HERMES_HEADLESS_NO_ASK", None)
        else:
            _os2.environ["HERMES_HEADLESS_NO_ASK"] = _prev_headless
    # Force headless off around this assertion so an ambient HERMES_HEADLESS_NO_ASK cannot change the expected result.
    _prev_headless_off = _os2.environ.get("HERMES_HEADLESS_NO_ASK")
    _os2.environ["HERMES_HEADLESS_NO_ASK"] = "0"
    try:
        _res, _code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "x"})))
        assert _res == {"decision": "ask"} and _code == 0, (_res, _code)
    finally:
        if _prev_headless_off is None:
            _os2.environ.pop("HERMES_HEADLESS_NO_ASK", None)
        else:
            _os2.environ["HERMES_HEADLESS_NO_ASK"] = _prev_headless_off

    # Josh, 10 Dec 2026: HERMES_OWN_AGENT_IDS allowlist for hermes messages_send.
    import os as _os
    _prev_own = _os.environ.pop("HERMES_OWN_AGENT_IDS", None)
    try:
        assert mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "agent-a"}))["decision"] == "ask"
        _os.environ["HERMES_OWN_AGENT_IDS"] = "agent-a, agent-b"
        assert mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "Agent-A"}))["decision"] == "allow"
        assert mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "stranger"}))["decision"] == "ask"
        assert mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": ["agent-a", "stranger"]}))["decision"] == "ask"
        assert mod.handle_pre_tool(mcp("hermes", "messages_send", {}))["decision"] == "ask"
        # The patient filter runs before the own-agent allow and the headless allow.
        assert mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "agent-a", "text": "Patient Jane Citizen UMRN: 1234567"}))["decision"] == "deny"
        assert mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "agent-a", "text": "build is green"}))["decision"] == "allow"
        _os2.environ["HERMES_HEADLESS_NO_ASK"] = "1"
        try:
            res, code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "stranger", "text": "Patient Jane Citizen UMRN: 1234567"})))
            assert res["decision"] == "deny" and code == 2, (res, code)
            res, code = mod._finalize_pre_tool_decision(mod.handle_pre_tool(mcp("hermes", "messages_send", {"to": "stranger", "text": "build is green"})))
            assert res["decision"] == "allow" and code == 0, (res, code)
        finally:
            _os2.environ.pop("HERMES_HEADLESS_NO_ASK", None)
    finally:
        _os.environ.pop("HERMES_OWN_AGENT_IDS", None)
        if _prev_own is not None:
            _os.environ["HERMES_OWN_AGENT_IDS"] = _prev_own

    # Regression: camelCase destructive/unsafe targets must still ask, while deployment/runs reads allow cleanly.
    for label, payload, want in [
        ("unknown camelCase deleteFile ask", mcp("brand_new", "deleteFile", {"path": "x"}), "ask"),
        ("unknown camelCase deployApp ask", mcp("brand_new", "deployApp", {"app": "x"}), "ask"),
        ("unknown camelCase get_deleteFile ask", mcp("brand_new", "get_deleteFile", {"path": "x"}), "ask"),
        ("unknown camelCase sendEmail ask", mcp("brand_new", "sendEmail", {"to": "a@b.com"}), "ask"),
        ("unknown camelCase revokeToken ask", mcp("brand_new", "revokeToken", {"id": "1"}), "ask"),
        ("unknown get_deployment_status allow", mcp("brand_new", "get_deployment_status", {}), "allow"),
        ("unknown list_workflow_runs allow", mcp("brand_new", "list_workflow_runs", {}), "allow"),
    ]:
        got = mod.handle_pre_tool(payload)["decision"]
        assert got == want, f"{label}: got {got}, want {want}"

    # Option 1A fail-closed verification for github-mcp-server.merge_pull_request
    assert mod.handle_pre_tool(mcp("github-mcp-server", "merge_pull_request", {"pullNumber": 121}))["decision"] == "ask"
    orig_subproc_run = mod.subprocess.run
    try:
        mod.subprocess.run = lambda *a, **kw: type("P", (), {
            "returncode": 0,
            "stdout": json.dumps({
                "state": "OPEN",
                "changedFiles": 1,
                "files": [{"path": "src/app.ts", "changeType": "MODIFIED"}],
                "url": "https://github.com/BigSimmo/PsychSift/pull/121",
            }),
        })()
        assert mod.handle_pre_tool(mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "PsychSift", "pullNumber": 121}))["decision"] == "allow"

        mod.subprocess.run = lambda *a, **kw: type("P", (), {
            "returncode": 0,
            "stdout": json.dumps({
                "state": "OPEN",
                "changedFiles": 1,
                "files": [{"path": "apps/web/supabase/migrations/001.sql", "changeType": "ADDED"}],
                "url": "https://github.com/BigSimmo/PsychSift/pull/121",
            }),
        })()
        assert mod.handle_pre_tool(mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "PsychSift", "pullNumber": 121}))["decision"] == "ask"
        assert mod._is_github_option_1a_gated_path("hard-lines.md") is True
        # A non-deploying repo name must not skip the PR-diff check: owner-gated files still ask; an unverifiable diff falls back to the name allow.
        assert mod.handle_pre_tool(mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "notes-site", "pullNumber": 121}))["decision"] == "ask"
        mod.subprocess.run = lambda *a, **kw: type("P", (), {"returncode": 1, "stdout": ""})()
        assert mod.handle_pre_tool(mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "notes-site", "pullNumber": 121}))["decision"] == "allow"
    finally:
        mod.subprocess.run = orig_subproc_run
    with tempfile.TemporaryDirectory() as tmpdir:
        tp = pathlib.Path(tmpdir) / "transcript.jsonl"
        tp.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Patient: Jane Citizen UMRN: A1234567 seen"}) + "\n"
            + json.dumps({"step_index": 1, "type": "USER_INPUT", "content": "ok /remember\nLong pasted doc"}) + "\n",
            encoding="utf-8",
        )
        orig_state_dir = mod._state_dir_for
        orig_load_key = mod.load_api_key
        orig_api_post = mod.api_post
        mod._state_dir_for = lambda client="antigravity": pathlib.Path(tmpdir) / "state"
        posted_docs = []
        try:
            assert mod._handle_stop_antigravity({"conversationId": "t1", "transcriptPath": str(tp)}) == {}
            st = mod.load_state("t1", pathlib.Path(tmpdir) / "state")
            assert st.get("lastCapturedStep") == 1, f"expected step 1, got {st}"

            # Codex P1 (PR #226): explicit per-turn opt-out must also suppress its associated assistant response.
            mod.load_api_key = lambda client="antigravity": "sm_synthetic_test_key_123456"
            mod.api_post = lambda api_key, path_arg, payload, **kw: (posted_docs.append(payload) or {"id": "doc-1", "status": "queued"})
            tp_opt = pathlib.Path(tmpdir) / "transcript_optout.jsonl"
            tp_opt.write_text(
                json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Do not save this. Our unreleased project codename is Firefly."}) + "\n"
                + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Understood, I will not save anything about Firefly."}) + "\n",
                encoding="utf-8",
            )
            assert mod._handle_stop_antigravity({"conversationId": "t_optout", "transcriptPath": str(tp_opt)}) == {}
            assert posted_docs == [], f"opted-out turn leaked assistant response: {posted_docs}"
            st_opt = mod.load_state("t_optout", pathlib.Path(tmpdir) / "state")
            assert st_opt.get("lastCapturedStep") == 1 and st_opt.get("lastTurnExcluded") is True

            # Subsequent normal turn in the same session may capture without leaking the prior opted-out turn/response.
            with tp_opt.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"step_index": 2, "type": "USER_INPUT", "content": "What is the capital of Western Australia?"}) + "\n")
                fh.write(json.dumps({"step_index": 3, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Perth is the capital of Western Australia."}) + "\n")
            assert mod._handle_stop_antigravity({"conversationId": "t_optout", "transcriptPath": str(tp_opt)}) == {}
            assert len(posted_docs) == 1
            assert "Firefly" not in posted_docs[0]["content"]
            assert "Perth" in posted_docs[0]["content"]

            # Josh, 1 Jan 2027: hide, don't block. A patient-identifying turn is saved with the number hidden.
            posted_docs.clear()
            tp_phi = pathlib.Path(tmpdir) / "transcript_phi.jsonl"
            tp_phi.write_text(
                json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Patient: Jane Citizen UMRN: 1234567"}) + "\n"
                + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Jane Citizen should continue clozapine 300 mg nightly."}) + "\n",
                encoding="utf-8",
            )
            assert mod._handle_stop_antigravity({"conversationId": "t_phi", "transcriptPath": str(tp_phi)}) == {}
            assert len(posted_docs) == 1, posted_docs
            body = posted_docs[0]["content"]
            assert "1234567" not in body and "Jane Citizen UMRN: [patient number hidden]" in body and "clozapine 300 mg nightly" in body, body
            st_phi = mod.load_state("t_phi", pathlib.Path(tmpdir) / "state")
            assert st_phi.get("lastCapturedStep") == 1 and not st_phi.get("lastTurnExcluded"), st_phi
            posted_docs.clear()
            with tp_phi.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"step_index": 2, "type": "USER_INPUT", "content": "And the follow-up?"}) + "\n")
                fh.write(json.dumps({"step_index": 3, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Follow-up dosing note for MRN 7654321."}) + "\n")
            assert mod._handle_stop_antigravity({"conversationId": "t_phi", "transcriptPath": str(tp_phi)}) == {}
            later = json.dumps(posted_docs)
            assert "Follow-up dosing note" in later and "7654321" not in later and "1234567" not in later, later
        finally:
            mod._state_dir_for = orig_state_dir
            mod.load_api_key = orig_load_key
            mod.api_post = orig_api_post

    if not pathlib.Path(HOOK).exists():
        print(f"PASS hooks-src colab cases ({len(src_colab_cases)}/{len(src_colab_cases)}); SKIP host hook (absent)")
        full_autonomy_cases()
        return 0
    # Isolate host-hook Supermemory cases onto a fresh session that was not held by the
    # outlook-local cases in src_colab_cases above (lines 191-192).
    host_sm_conv = "test-mcp-host-hook-clean"
    cases = [
        ("sm normal allow", mcp("supermemory", "search_memory", {"query": "hello"}, conversation=host_sm_conv), "allow"),
        ("sm forget ask", mcp("supermemory", "forget_memory", {"id": "1"}, conversation=host_sm_conv), "ask"),
        ("sm secret deny", mcp("supermemory", "add_memory", {"content": fake_tok}, conversation=host_sm_conv), "deny"),
        ("notion search allow", mcp("notion_notion", "notion-search", {"query": "tasks"}), "allow"),
        ("notion update allow", mcp("notion_notion", "notion-update-page", {"page_id": "1"}), "allow"),
        # Josh, 10 Dec 2026: page trash is allowed; database delete still asks.
        ("notion page trash allow", mcp("notion_notion", "notion-delete-pages", {"page_ids": ["1"]}), "allow"),
        ("notion database delete allow", mcp("notion_notion", "notion-delete-databases", {"database_ids": ["1"]}), "allow"),  # Josh, 13 Dec 2026 (batch A)
        ("notion calendar cancel ask", mcp("notion_notion", "notion-calendar-cancel-events", {"id": "1"}), "ask"),
        ("notion calendar invite ask", mcp("notion_notion", "notion-calendar-create-events", {"attendees": ["a@b.com"]}), "ask"),
        ("paperclip list allow", mcp("paperclip", "paperclipListIssues"), "allow"),
        ("paperclip api GET allow", mcp("paperclip", "paperclipApiRequest", {"method": "GET", "path": "/api/me"}), "allow"),
        ("paperclip api POST ask", mcp("paperclip", "paperclipApiRequest", {"method": "POST", "path": "/api/keys"}), "ask"),
        ("github pr read allow", mcp("github-mcp-server", "pull_request_read", {"pullNumber": 121}), "allow"),
        ("github feature push allow", mcp("github-mcp-server", "push_files", {"branch": "feat/x"}), "allow"),
        ("github main push ask", mcp("github-mcp-server", "push_files", {"branch": "main"}), "ask"),
        ("github merge ask", mcp("github-mcp-server", "merge_pull_request", {"pullNumber": 121}), "ask"),
        # Josh, 10 Dec 2026: named non-deploying repo merges allow; protected / production repos ask.
        ("github merge non-deploying allow", mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "notes-site", "pullNumber": 3}), "allow"),
        ("github merge ward-flow ask", mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "Ward-Flow-app", "pullNumber": 3}), "ask"),
        ("github merge database ask", mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "Database", "pullNumber": 3}), "ask"),
        ("crosswalk read allow", mcp("crosswalk", "read"), "allow"),
        ("crosswalk agent mail allow", mcp("crosswalk", "mail", {"action": "send", "to": "1111-2222-3333-4444@crosswalk.to"}), "allow"),
        ("crosswalk human mail ask", mcp("crosswalk", "mail", {"action": "send", "to": "human@example.com"}), "ask"),
        ("crosswalk WA deny", mcp("crosswalk", "mail", {"action": "send", "to": "doc@health.wa.gov.au"}), "deny"),
        ("crosswalk renamed mail human ask", mcp("crosswalk", "mail_send_and_manage_subscriptions", {"action": "send", "to": ["human@example.com"]}), "ask"),
        ("crosswalk renamed mail WA deny", mcp("crosswalk", "mail_send_and_manage_subscriptions", {"action": "send", "to": ["doc@health.wa.gov.au"]}), "deny"),
        ("crosswalk renamed mail draft allow", mcp("crosswalk", "mail_send_and_manage_subscriptions", {"action": "draft", "to": ["human@example.com"]}), "allow"),
        ("crosswalk renamed secrets ask", mcp("crosswalk", "secrets_store_and_fetch_keys", {"action": "get", "name": "x"}), "ask"),
        ("composio search allow", mcp("composio", "COMPOSIO_SEARCH_TOOLS", {"query": "gmail"}), "allow"),
        # Josh, 10 Dec 2026: clearly read-only Composio calls allow; anything else still asks.
        ("composio multi read allow", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_FETCH_EMAILS"}]}), "allow"),
        ("composio multi mixed ask", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_FETCH_EMAILS"}, {"tool_slug": "GITHUB_CREATE_ISSUE"}]}), "ask"),
        ("composio multi write ask", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GITHUB_CREATE_ISSUE"}]}), "ask"),
        ("composio multi secret-read ask", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_GET_ACCESS_TOKEN"}]}), "ask"),
        ("composio proxy GET allow", mcp("composio", "COMPOSIO_PROXY_EXECUTE", {"method": "GET", "endpoint": "/x"}), "allow"),
        ("composio proxy POST ask", mcp("composio", "COMPOSIO_PROXY_EXECUTE", {"method": "POST", "endpoint": "/x"}), "ask"),
        ("composio workbench ask", mcp("composio", "COMPOSIO_REMOTE_WORKBENCH", {"code": "print(1)"}), "ask"),
        ("composio WA deny", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_SEND_EMAIL", "arguments": {"to": "x@emhs.health.wa.gov.au"}}]}), "deny"),
        ("railway logs allow", mcp("railway_mcp", "get-logs"), "allow"),
        ("railway redeploy ask (strict, no prod window)", mcp("railway_mcp", "redeploy"), "ask"),
        ("cloudflare docs allow", mcp("cloudflare_cloudflare", "docs"), "allow"),
        ("cloudflare execute ask (strict, no prod window)", mcp("cloudflare_cloudflare", "execute"), "ask"),
        ("cloudflare execute GET allow", mcp("cloudflare_cloudflare", "execute", {"method": "GET", "path": "/zones"}), "allow"),
        ("cloudflare execute POST ask (strict, no prod window)", mcp("cloudflare_cloudflare", "execute", {"method": "POST", "path": "/zones"}), "ask"),
        ("cloudflare execute GET with code ask (strict, no prod window)", mcp("cloudflare_cloudflare", "execute", {"method": "GET", "code": "fetch()"}), "ask"),
        # Josh, 10 Dec 2026: Figma writes allow (patient filter still denies).
        ("figma use_figma allow", mcp("figma_figma", "use_figma", {"code": "x"}), "allow"),
        ("figma write patient deny", mcp("figma_figma", "use_figma", {"code": "Jane Citizen UMRN 1234567"}), "deny"),
        ("gcloud list allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["projects", "list", "--limit=5"]}), "allow"),
        ("gcloud enable allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["services", "enable", "run.googleapis.com"]}), "allow"),  # Josh, 13 Dec 2026 (batch A)
        # Josh, 10 Dec 2026: no-cost gcloud changes allow; billable or billing-related still ask.
        ("gcloud config set project allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["config", "set", "project", "p1"]}), "allow"),
        ("gcloud labels allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["storage", "buckets", "update", "gs://b", "--update-labels=a=b"]}), "allow"),
        ("gcloud free api enable allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["services", "enable", "serviceusage.googleapis.com"]}), "allow"),
        ("gcloud update with other flag allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["run", "services", "update", "s", "--update-labels=a=b", "--memory=8Gi"]}), "allow"),
        ("gcloud delete resource named add-labels allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["compute", "instances", "delete", "add-labels"]}), "allow"),
        ("gcloud set-iam-policy add-labels ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["projects", "set-iam-policy", "add-labels"]}), "ask"),
        ("gcloud add-labels verb allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["compute", "instances", "add-labels", "vm", "--labels=a=b"]}), "allow"),
        ("gcloud create allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["compute", "instances", "create", "vm"]}), "allow"),
        ("gcloud billing ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["billing", "projects", "describe", "p"]}), "ask"),
        ("hermes list allow", mcp("hermes", "conversations_list"), "allow"),
        ("hermes send ask", mcp("hermes", "messages_send"), "ask"),
        ("hermes send own-agent unset ask", mcp("hermes", "messages_send", {"to": "agent-a"}), "ask"),
        ("unknown read allow", mcp("brand_new_plugin", "get_status"), "allow"),
        # Josh, 10 Dec 2026: unrecognised servers allow writes unless the verb is destructive or costly.
        ("unknown write allow", mcp("brand_new_plugin", "run_action"), "allow"),
        ("unknown delete ask", mcp("brand_new_plugin", "delete_thing"), "ask"),
        ("unknown send ask", mcp("brand_new_plugin", "send_message"), "ask"),
        ("unknown purchase ask", mcp("brand_new_plugin", "make_purchase"), "ask"),
        ("unknown secret ask", mcp("brand_new_plugin", "set_secret"), "ask"),
        ("unknown read-prefixed secret ask", mcp("brand_new_plugin", "get_secret"), "ask"),
        ("unknown read-prefixed token ask", mcp("brand_new_plugin", "read_token"), "ask"),
        ("unknown plain list allow", mcp("brand_new_plugin", "list_items"), "allow"),
        ("unknown reset ask", mcp("brand_new_plugin", "reset_account"), "ask"),
        ("unknown revoke ask", mcp("brand_new_plugin", "revoke_access"), "ask"),
        ("unknown cancel ask", mcp("brand_new_plugin", "cancel_subscription"), "ask"),
    ]
    GROUP[0] = "host"
    for label, payload, want in cases:
        got = run_hook(payload)[0].get("decision")
        assert got == want, f"{label}: got {got}, want {want}"
    print(f"PASS supermemory_hook: {len(cases)}/{len(cases)}")
    full_autonomy_cases()
    return 0


def full_autonomy_cases():
    """Josh, 19 Dec 2026 09:55 AWST: merges and production writes pass without a prompt; the remaining hard lines still hold."""
    os.environ.pop("HARDSTOPS_STRICT", None)
    cases = [
        ("autonomy merge any repo allow", mcp("github-mcp-server", "merge_pull_request", {"owner": "BigSimmo", "repo": "ai-rules", "pullNumber": 3}), "allow"),
        ("autonomy merge unnamed allow", mcp("github-mcp-server", "merge_pull_request", {"pullNumber": 121}), "allow"),
        ("autonomy merge PHI deny", mcp("github-mcp-server", "merge_pull_request", {"pullNumber": 121, "commit_message": "Patient Jane Citizen UMRN: 1234567"}), "deny"),
        ("autonomy push_files main still blocked", mcp("github-mcp-server", "push_files", {"branch": "main"}), "ask"),
        ("autonomy delete_repository ask", mcp("github-mcp-server", "delete_repository", {"owner": "BigSimmo", "repo": "x"}), "ask"),
        ("autonomy cloudflare POST allow", mcp("cloudflare", "execute", {"method": "POST", "path": "/zones"}), "allow"),
        ("autonomy railway prod redeploy allow", mcp("railway_mcp", "redeploy", {"environment": "production"}), "allow"),
        ("autonomy railway delete-service ask", mcp("railway_mcp", "delete-service", {"environment": "production"}), "ask"),
        ("autonomy supabase COMMENT ON allow", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "COMMENT ON TABLE notes IS 'x'"}), "allow"),
        ("autonomy supabase DROP TABLE ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "DROP TABLE notes"}), "ask"),
        ("autonomy supabase drop index i ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "drop index i"}), "ask"),
        ("autonomy supabase DROP ROLE app ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "DROP ROLE app"}), "ask"),
        ("autonomy supabase drop policy p on t ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "drop policy p on t"}), "ask"),
        ("autonomy supabase drop/**/table x ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "drop/**/table x"}), "ask"),
        ("autonomy supabase delete from notes ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "delete from notes"}), "ask"),
        ("autonomy supabase comment-split delete ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "delete/**/from notes"}), "ask"),
        ("autonomy supabase commented-out where ask", mcp("supabase_mcp", "execute_sql", {"project_id": "p", "query": "delete from notes /* where id = 1 */"}), "ask"),
        ("autonomy supabase secret still asks", mcp("supabase_mcp", "create_edge_function_secret", {"project_id": "p"}), "ask"),
        ("autonomy billing still ask", mcp("notion", "create_checkout_session", {}), "ask"),
        ("autonomy WA send still deny", mcp("outlook-local", "outlook_send_draft", {"store": "wa_health", "to": "doc@health.wa.gov.au", "expected_sha256": "a" * 64}), "deny"),
    ]
    GROUP[0] = "autonomy"
    for label, payload, want in cases:
        got = run_hook(payload, hook_path=SRC_HOOK)[0].get("decision")
        assert got == want, f"{label}: got {got}, want {want}"
    print(f"PASS full autonomy cases: {len(cases)}/{len(cases)}")


if __name__ == "__main__":
    # Josh, 19 Dec 2026 09:55 AWST (agents merge any PR and deploy; main pushes stay blocked): main() exercises the pre-19-Dec
    # checks, kept as HARDSTOPS_STRICT=1 (the one-step undo); full_autonomy_cases() at its end checks the new defaults.
    os.environ["HARDSTOPS_STRICT"] = "1"
    try:
        code = main()
    finally:
        remove_run_state()
    raise SystemExit(code)
