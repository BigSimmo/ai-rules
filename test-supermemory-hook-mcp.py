"""Regression tests for Antigravity supermemory_hook.py PreToolUse MCP classification."""
import json
import pathlib
import subprocess
import sys

HOOK = r"C:\Users\joshs\.gemini\config\hooks\supermemory_hook.py"
SRC_HOOK = str(pathlib.Path(__file__).resolve().parent / "hooks-src" / "supermemory_hook.py")


def run_hook(payload, hook_path=HOOK):
    p = subprocess.run(
        [sys.executable, "-E", "-s", hook_path, "PreToolUse"],
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=15,
    )
    assert p.returncode == 0, p.stderr.decode()
    return json.loads(p.stdout.decode())


def mcp(server, tool, args=None):
    return {
        "conversationId": "test-mcp-regression-isolated",
        "toolCall": {
            "name": "call_mcp_tool",
            "args": {"ServerName": server, "ToolName": tool, "Arguments": args or {}},
        },
    }


def main():
    fake_tok = "sk-" + "proj-1234567890abcdefghij"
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
        ("src sm add_memory quoted opt-out allow", mcp("supermemory", "add_memory", {"content": 'Rule note: handle "do not save this" safely.'}), "allow"),
        ("src sm add_memory UMRN digits deny", mcp("supermemory", "add_memory", {"content": "Patient UMRN: 1234567"}), "deny"),
        ("src cloudflare docs allow", mcp("cloudflare", "docs", {"query": "workers"}), "allow"),
        ("src cloudflare search allow", mcp("cloudflare", "search", {"code": "spec"}), "allow"),
        ("src cloudflare usage_alert allow", mcp("cloudflare", "usage_alert", {}), "allow"),
        ("src cloudflare execute ask", mcp("cloudflare", "execute", {"code": "() => 1"}), "ask"),
        ("src edge-hub edge_status allow", mcp("edge-hub", "edge_status", {}), "allow"),
        ("src edge-hub edge_monitor_check allow", mcp("edge-hub", "edge_monitor_check", {}), "allow"),
        ("src edge-hub edge_inbox_list allow", mcp("edge-hub", "edge_inbox_list", {}), "allow"),
        ("src edge-hub edge_ai_gateway_info allow", mcp("edge-hub", "edge_ai_gateway_info", {}), "allow"),
        ("src edge-hub edge_backups_list allow", mcp("edge-hub", "edge_backups_list", {}), "allow"),
        ("src edge-hub edge_watcher_list allow", mcp("edge-hub", "edge_watcher_list", {}), "allow"),
        ("src edge-hub edge_ops_query allow", mcp("edge-hub", "edge_ops_query", {}), "allow"),
        ("src edge-hub edge_workflow_status allow", mcp("edge-hub", "edge_workflow_status", {}), "allow"),
        ("src edge-hub edge_webhook_effect_status allow", mcp("edge-hub", "edge_webhook_effect_status", {}), "allow"),
        ("src edge-hub write ask", mcp("edge-hub", "edge_inbox_enqueue", {"title": "check", "body": "non-clinical note"}), "ask"),
        ("src edge-hub write PHI deny", mcp("edge-hub", "edge_inbox_enqueue", {"title": "check", "body": "Patient UMRN: 1234567"}), "deny"),
    ]
    for label, payload, want in src_colab_cases:
        got = run_hook(payload, hook_path=SRC_HOOK).get("decision")
        assert got == want, f"{label}: got {got}, want {want}"

    # Verify PreInvocation skips prefixed /remember and Stop advances lastCapturedStep past excluded turns.
    import importlib.util
    import tempfile
    spec = importlib.util.spec_from_file_location("sm_hook_src", SRC_HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.handle_pre_invocation({"lastUserInput": "ok /remember\nPlease review this long doc..."}) == {}
    assert mod._REMEMBER_USER_RE.match("ok /remember\n# Document Title\nbody...")
    # Live fix #1 (Josh 2026-12-07): raw Python tracebacks are allowed (no longer blocked as PHI/opt-out).
    assert mod._is_phi_or_optout("Traceback (most recent call last):\n  File 'app.py', line 1\nValueError: bad input") is False
    # Live fix #1: public health.wa.gov.au SOP URLs and bare UMRN prose remain allowed.
    assert mod._is_phi_or_optout("See https://health.wa.gov.au/sop for UMRN formatting prose.") is False
    assert mod._is_phi_or_optout("Patient UMRN: 1234567") is True
    with tempfile.TemporaryDirectory() as tmpdir:
        tp = pathlib.Path(tmpdir) / "transcript.jsonl"
        tp.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Patient UMRN: 1234567 seen"}) + "\n"
            + json.dumps({"step_index": 1, "type": "USER_INPUT", "content": "ok /remember\nLong pasted doc"}) + "\n",
            encoding="utf-8",
        )
        orig_state_dir = mod._state_dir_for
        orig_load_key = mod.load_api_key
        orig_api_post = mod.api_post
        orig_api_post_with_status = mod.api_post_with_status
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

            # Codex P1 (PR #226): patient-identifying user turn must suppress its associated assistant response (including across Stop calls).
            posted_docs.clear()
            tp_phi = pathlib.Path(tmpdir) / "transcript_phi.jsonl"
            tp_phi.write_text(
                json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "Patient: Jane Citizen UMRN: 1234567"}) + "\n"
                + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Jane Citizen should continue clozapine 300 mg nightly."}) + "\n",
                encoding="utf-8",
            )
            assert mod._handle_stop_antigravity({"conversationId": "t_phi", "transcriptPath": str(tp_phi)}) == {}
            assert posted_docs == [], f"PHI turn leaked assistant response: {posted_docs}"
            st_phi = mod.load_state("t_phi", pathlib.Path(tmpdir) / "state")
            assert st_phi.get("lastCapturedStep") == 1 and st_phi.get("lastTurnExcluded") is True
            with tp_phi.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Follow-up dosing note without identifiers."}) + "\n")
            assert mod._handle_stop_antigravity({"conversationId": "t_phi", "transcriptPath": str(tp_phi)}) == {}
            assert posted_docs == [], f"cross-Stop PHI response leaked: {posted_docs}"

            # Live fix #3: _handle_stop_grok skips single-turn PHI via continue instead of aborting clean turns,
            # while session-level private directives still abort the whole session.
            posted_docs.clear()
            mod.load_api_key = lambda client="grok": "sm_synthetic_test_key_123456"
            mod.api_post_with_status = lambda api_key, path_arg, payload, **kw: (posted_docs.append(payload) or {"id": "doc-grok-1", "status": "queued"}, 200, "")
            tp_grok = pathlib.Path(tmpdir) / "grok_transcript.jsonl"
            tp_grok.write_text(
                json.dumps({"type": "user", "prompt_index": 0, "content": "Patient UMRN: 1234567"}) + "\n"
                + json.dumps({"type": "user", "prompt_index": 1, "content": "ok /remember\nmanual save request"}) + "\n"
                + json.dumps({"type": "assistant", "content": "### Remember Receipt — saved 1 item"}) + "\n"
                + json.dumps({"type": "user", "prompt_index": 2, "content": "Explain Cloudflare Workers KV eventual consistency."}) + "\n"
                + json.dumps({"type": "assistant", "content": "Cloudflare Workers KV is globally distributed and eventually consistent."}) + "\n",
                encoding="utf-8",
            )
            mod._handle_stop_grok({"session_id": "g_phi_skip", "transcript_path": str(tp_grok)})
            assert len(posted_docs) == 1, f"expected clean Grok turn captured after PHI turn skip, got {posted_docs}"
            assert "1234567" not in posted_docs[0]["content"]
            assert "Remember Receipt" not in posted_docs[0]["content"]
            assert "eventually consistent" in posted_docs[0]["content"]

            posted_docs.clear()
            tp_grok_priv = pathlib.Path(tmpdir) / "grok_private.jsonl"
            tp_grok_priv.write_text(
                json.dumps({"type": "user", "prompt_index": 0, "content": "This chat is off the record."}) + "\n"
                + json.dumps({"type": "user", "prompt_index": 1, "content": "What is Cloudflare D1?"}) + "\n",
                encoding="utf-8",
            )
            mod._handle_stop_grok({"session_id": "g_priv_abort", "transcript_path": str(tp_grok_priv)})
            assert posted_docs == [], f"session-private Grok transcript should abort: {posted_docs}"

            # Live fix #4: single-pass <private check aborts even when <private appears in an already-captured step,
            # and non-int step_index with truncated_fields does not crash.
            posted_docs.clear()
            tp_priv = pathlib.Path(tmpdir) / "transcript_priv_old.jsonl"
            tp_priv.write_text(
                json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<private>secret note</private>"}) + "\n"
                + json.dumps({"step_index": None, "type": "USER_INPUT", "content": "trunc", "truncated_fields": ["content"]}) + "\n"
                + json.dumps({"step_index": 2, "type": "USER_INPUT", "content": "Normal follow-up question about Perth weather."}) + "\n",
                encoding="utf-8",
            )
            st_dir = pathlib.Path(tmpdir) / "state"
            mod.save_state("t_priv_old", {"lastCapturedStep": 1}, st_dir)
            assert mod._handle_stop_antigravity({"conversationId": "t_priv_old", "transcriptPath": str(tp_priv)}) == {}
            assert posted_docs == [], f"earlier <private> step should abort session capture: {posted_docs}"
        finally:
            mod._state_dir_for = orig_state_dir
            mod.load_api_key = orig_load_key
            mod.api_post = orig_api_post
            mod.api_post_with_status = orig_api_post_with_status

    if not pathlib.Path(HOOK).exists():
        print(f"PASS hooks-src colab cases ({len(src_colab_cases)}/{len(src_colab_cases)}); SKIP host hook (absent)")
        return 0
    cases = [
        ("sm normal allow", mcp("supermemory", "search_memory", {"query": "hello"}), "allow"),
        ("sm forget ask", mcp("supermemory", "forget_memory", {"id": "1"}), "ask"),
        ("sm secret deny", mcp("supermemory", "add_memory", {"content": fake_tok}), "deny"),
        ("notion search allow", mcp("notion_notion", "notion-search", {"query": "tasks"}), "allow"),
        ("notion update allow", mcp("notion_notion", "notion-update-page", {"page_id": "1"}), "allow"),
        ("notion delete ask", mcp("notion_notion", "notion-delete-pages", {"page_ids": ["1"]}), "ask"),
        ("notion calendar invite ask", mcp("notion_notion", "notion-calendar-create-events", {"attendees": ["a@b.com"]}), "ask"),
        ("paperclip list allow", mcp("paperclip", "paperclipListIssues"), "allow"),
        ("paperclip api GET allow", mcp("paperclip", "paperclipApiRequest", {"method": "GET", "path": "/api/me"}), "allow"),
        ("paperclip api POST ask", mcp("paperclip", "paperclipApiRequest", {"method": "POST", "path": "/api/keys"}), "ask"),
        ("github pr read allow", mcp("github-mcp-server", "pull_request_read", {"pullNumber": 121}), "allow"),
        ("github feature push allow", mcp("github-mcp-server", "push_files", {"branch": "feat/x"}), "allow"),
        ("github main push ask", mcp("github-mcp-server", "push_files", {"branch": "main"}), "ask"),
        ("github merge ask", mcp("github-mcp-server", "merge_pull_request", {"pullNumber": 121}), "ask"),
        ("crosswalk read allow", mcp("crosswalk", "read"), "allow"),
        ("crosswalk agent mail allow", mcp("crosswalk", "mail", {"action": "send", "to": "1111-2222-3333-4444@crosswalk.to"}), "allow"),
        ("crosswalk human mail ask", mcp("crosswalk", "mail", {"action": "send", "to": "human@example.com"}), "ask"),
        ("crosswalk WA deny", mcp("crosswalk", "mail", {"action": "send", "to": "doc@health.wa.gov.au"}), "deny"),
        ("composio search allow", mcp("composio", "COMPOSIO_SEARCH_TOOLS", {"query": "gmail"}), "allow"),
        ("composio multi ask", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_FETCH_EMAILS"}]}), "ask"),
        ("composio WA deny", mcp("composio", "COMPOSIO_MULTI_EXECUTE_TOOL", {"tools": [{"tool_slug": "GMAIL_SEND_EMAIL", "arguments": {"to": "x@emhs.health.wa.gov.au"}}]}), "deny"),
        ("railway logs allow", mcp("railway_mcp", "get-logs"), "allow"),
        ("railway redeploy ask", mcp("railway_mcp", "redeploy"), "ask"),
        ("cloudflare docs allow", mcp("cloudflare_cloudflare", "docs"), "allow"),
        ("cloudflare execute ask", mcp("cloudflare_cloudflare", "execute"), "ask"),
        ("gcloud list allow", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["projects", "list", "--limit=5"]}), "allow"),
        ("gcloud enable ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["services", "enable", "run.googleapis.com"]}), "ask"),
        ("gcloud billing ask", mcp("gcloud-mcp", "run_gcloud_command", {"args": ["billing", "projects", "describe", "p"]}), "ask"),
        ("hermes list allow", mcp("hermes", "conversations_list"), "allow"),
        ("hermes send ask", mcp("hermes", "messages_send"), "ask"),
        ("unknown read allow", mcp("brand_new_plugin", "get_status"), "allow"),
        ("unknown write ask", mcp("brand_new_plugin", "run_action"), "ask"),
    ]
    for label, payload, want in cases:
        got = run_hook(payload).get("decision")
        assert got == want, f"{label}: got {got}, want {want}"
    print(f"PASS supermemory_hook: {len(cases)}/{len(cases)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
