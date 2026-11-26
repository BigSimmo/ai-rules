# Shared rules delivery and verification

Keep shared rules in `global-rules.md`. Review an exact revision once through the existing owner-approval workflow. Use the existing generator and sync commands for Windows copies. The daily alignment task already reconciles its configured Windows copies. Keep project-specific safeguards and unsupported targets on their documented routes.

After approval, Cloud Hermes uses the existing `sync-cloud-rules.ps1 -Send` route where its prerequisites are met. Check `-Check` afterwards. A delivery confirmation or matching cloud fingerprint proves only the observed copy. Use the supported fresh-session check for each target that provides one. Keep missing, drifted or unsupported paths visible.

The sender queues work through the existing cloud inbox. The worker report records any guarded transaction and its deadline. If the report says `verified-pending`, use the owner confirmation named there. Check the retained revision after confirmation, then verify native loading. A sender exit code supplies delivery evidence only.

Run `python -B rules-rollout.py` for current machine-readable status. The checker reports local managed copies, the existing cloud fingerprint result, and an offline Codex prompt match when the CLI can render the exact core. The offline probe makes no model call. Open sessions may retain earlier instructions.

The existing Windows estate status task can run `pythonw.exe -B rules-rollout.py --notion-page <approved-generated-page-id>` as a second action. This uses the existing Notion bridge and updates one generated page underneath Rules. It confirms the page's marker before replacing its content and reads back the exact new receipt. Keep the existing action and trigger. The live rules and authority remain in their existing sources.

The task runs under Josh's signed-in Windows session and starts when available. Record a manual trigger and the next automatic run separately. A cloud observation applies at the displayed scan time. The cloud checker rejects snapshots over 60 minutes old.

For an approved revision, use Paperclip on its existing authenticated route and private Crosswalk as its fallback. Tell each affected owner where to obtain the exact revision. Ask for a native receipt only on surfaces that cannot provide one automatically. Track one overall result and record failures that need attention.
