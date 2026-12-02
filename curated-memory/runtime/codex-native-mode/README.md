# Pilot-only Windows mode guard

This component protects the existing twelve-document pilot lookup. It is **not** the global Codex lifecycle policy. `install.ps1` installs the source `privacy-policy.cjs` as `.codex/supermemory/pilot-privacy-policy.cjs`, alongside the read-only inspector installed as `pilot-native-process-mode.py` and a generated `native-runtime.json`. `pilot_search.py` points only its own precredential check at that pilot policy. The installer preserves the global `privacy-policy.cjs` and `native-process-mode.py`, client settings and single automatic writer. The pilot inspector requires a single-chat CLI and must stay independent of the Desktop session inspector.

The inspector uses Windows Toolhelp for ancestry and queries command-line information only for identified Codex executables. Recognized CLI identities are the existing npm vendor CLI and the Store package backend `OpenAI.Codex_<version>_<architecture>__2p2nqsd0c76g0/app/resources/codex.exe`. The outer Electron `app/Codex.exe` is not regular-session proof. Recognizing an executable alone is insufficient: multiplexed app-server/mcp-server and unsupported command forms remain PRIVATE. Only default interactive CLI or explicit exec/resume/fork commands without a private flag can attest a single session. An interrupted chain or pid 0 without a positively inspected CLI remains PRIVATE. Missing arguments, failed queries, cycles, excessive depth, missing runtime and unknown output also remain PRIVATE; a higher private CLI ancestor overrides an earlier regular CLI. Explicit private/temporary/opt-out signals are checked first.

A persisted session file or nonce by itself is not used as proof of regular mode. The helper separately checks exact session identity and transcript exclusions before credential loading. No authoritative universal GUI regular-mode field was established. A dispatched Desktop chat that cannot establish native mode must stop remote lookup and may select source IDs from the local catalogue offline. It must not reopen sources through another route after a privacy refusal.

The Windows internal query may change or be unavailable on later systems; that produces PRIVATE rather than a fallback. API references: [Microsoft NtQueryInformationProcess](https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntqueryinformationprocess), [phnt ProcessCommandLineInformation layout](https://github.com/winsiderss/phnt/blob/master/ntpsapi.h). Argument buffers stay local and are never printed.

## Runtime refresh after a bundle update

The checked-in `native-runtime.json` is an unpinned example and is never deployed verbatim. If the selected bundle is removed, the installed guard refuses before issuing a request. There is no silent interpreter fallback or additional writer.

Use Codex's `load_workspace_dependencies` tool to obtain the current supported Python executable. Then review the source and run:

```powershell
$pilotHash = (Get-FileHash 'C:/Users/joshs/.codex/supermemory/pilot-privacy-policy.cjs' -Algorithm SHA256).Hash
& 'C:/Users/joshs/ai-rules/curated-memory/runtime/codex-native-mode/install.ps1' -PythonPath '<CURRENT_SUPPORTED_PYTHON_PATH>' -ExpectedPolicySha256 $pilotHash
```

For a first installation only, use `-ExpectedPolicySha256 absent`. The installer validates the supported path, existing privacy integration and expected pilot hash, backs up only the affected files to the task's `Backups/claude-work` directory, refreshes the pointer and verifies that the global policy and inspector did not change. Reinstalling with the current supported path was tested; an unsupported path was refused before mutation. Runtime-removal refusal has a separate test.

```powershell
python C:/Users/joshs/ai-rules/curated-memory/runtime/codex-native-mode/tests/test_native_process_mode.py
node C:/Users/joshs/ai-rules/curated-memory/runtime/codex-native-mode/tests/test_native_policy.cjs
```

These checks do not prove remote retrieval; rerun the fixed scoped lookup and private refusal in the actual caller before claiming that route works.

## 21 November 2026 checkpoint

- An intermediate host invocation returned the correct real filtered source in 2.51 seconds. Its ancestor was subsequently identified as multiplexed app-server, which cannot attest chat mode. That result is withdrawn as regular-mode acceptance. The final guard refuses this Desktop context before a request.
- Strict mode tests: 27 policy assertions, 13 ancestry/command-mode cases and 5 executable-identity cases passed without network access. Missing/interrupted ancestry with and without a confirmed CLI, outer GUI rejection, and later-private-ancestor precedence are covered.
- Real fresh dispatched chat: native context remained unknown; it refused remote lookup and selected the current ID from local records only. This is not fresh server-filtered acceptance.
- Real ephemeral CLI: completed with a refusal; all three lifecycle gates denied, with zero intercepted outgoing requests. This was observed during the strict guard trial; global installation was subsequently restored.
- Original global policy was restored byte-for-byte from its task backup. Its existing 19 MCP and 35 installed-hook checks passed again, including ordinary profile/redaction controls, with transport intercepted before network.

The global WMI/PowerShell timeout and unknown-ancestry assumptions remain an unresolved existing defect. No global native-capture repair or universal Desktop mode acceptance is claimed. Detailed transcripts and command summaries are in the task's `work/pilot-fresh-recall-results.md` checkpoint.
