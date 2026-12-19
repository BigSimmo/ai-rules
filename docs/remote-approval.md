> **Superseded 19 Dec 2026 (full autonomy, guard strip):** Josh removed this approval step. Kept for history only (see the 19 Dec 2026 entry in the standing decisions).

# Approving PC terminal steps remotely (Josh, 12 Dec 2026)

Josh should never need to type into a terminal on his PC. Steps that used to be "Josh runs this himself"
(git pull + `sync.sh`, `guard-tripwire.ps1 -Accept`, OpenClaw settings, Hermes config) are run by an agent
after Josh approves the exact command where he is. The ai-rules hooks still check every call, so the vital
set (patient UMRN+name, WA Health send, money, secrets, irreversible deletes, ESTOP, push to main) is
unchanged.

## How it works

1. **Claude Code on the PC, driven from the Claude app (Remote Control).** A thread starts a Remote Control
   session on the PC, or Josh runs `/remote-control` in an open session. When a guard returns "ask" (Backups
   overwrite, merges of gated PRs, gcloud/Supabase/Railway writes, config changes), Claude Code shows its
   permission prompt in the Claude app; Josh taps Allow or Deny there. Lane 2 steps (guard-file edits,
   tripwire `-Accept`) no longer need Josh's words since 19 Dec 2026 (reviewed PR, backup and undo instead); steps that touch a hard line still need his exact words (or a card tap in the originating chat, see below) first, then the prompt tap runs the step. With
   `"inputNeededNotifEnabled": true` in `C:\Users\joshs\.claude\settings.json` he gets a push notification.
   Claude Code's own auto-mode checker is separate: its `autoMode` block (`docs/claude-code-automode.json`)
   lists Josh's own systems so routine admin isn't refused before the hooks see it.
2. **Direct approval in the originating chat (Josh, 16 Dec 2026).**
   Ask Josh once in the originating chat. No separate approval channel or agent is required. The 13 Dec `[JOSH-APPROVAL v1]` Paperclip route was
   declined by Hermes and replaced by PC-signed proofs (`hermes-pc-control/approve-cloud.ps1`, Ed25519; live since
   14 Dec 15:07 AWST). Staging on Hermes Cloud is review-only and needs no Josh step: any project agent asks it directly
   (API :8642, Paperclip issue or cloud inbox). The acting agent or subagent checks and activates routine skills and
   instructions automatically. Hermes Cloud's own guard and config bundles take one card tap or plain yes from Josh in
   the originating chat naming the plan id and sha; the thread builds the canonical line (`Apply bundle PLAN-x <sha>`,
   `Confirm PLAN-x`) and runs the signed proof itself (`--canonical-words --approval-ref`, or `--apply-and-confirm`), one
   tap per plan id and sha. Other hard lines keep their own rules. No agent impersonates Josh: quote the real tap, time and target.
   See `cloud/PLAN-HERMES-NO-PASTE.md`. Retired: the Telegram `/prod` and `/admin` plugins and the bound PC signer (v2).
   **Earlier (Josh, 12 Dec 2026): no Telegram requirement.** Approval comes from whatever agent Josh is talking to at the time; Telegram counts only when he is already talking to Hermes there, and is never a separate required step. Hermes's confirm-code route is
   retired. Hermes's remote ask still works when Josh is chatting with Hermes in Telegram; when he is talking to
   another agent, that agent asks and relays his exact words with `approve-cloud.ps1` or the cloud inbox. The weekly rules batch takes an answer given to any other agent with
   `rules-batch.py collect --relay`.
3. **Unattended agents.** Continue routine work automatically. If only Josh can authorise a step, record the blocker and request his decision in the originating chat. Never delegate consent to another agent.

4. **Held admin commands need a Paperclip-verified yes (F230, Josh 19 Dec 2026 14:03 AWST card "Yes, build it as a PR").**
   Ordinary admin requests run automatically (auto mode). The held list (Defender, firewall, Windows accounts, remote
   access, Tailscale, disks/boot/BitLocker) no longer accepts `approve-in-chat`: every agent runs as Josh's Windows
   account, so a quote it types could be its own. Instead the chat Josh said yes in writes the block printed by
   `admin.mjs approval-block <id>` as a comment on the Paperclip task through the Paperclip MCP (authored as Josh's own
   Paperclip user), the agent runs `admin.mjs approve-paperclip <id> --sha256 <request_sha256> --issue <id> --comment <id>`,
   and the elevated broker fetches that comment itself with its admin-only `paperclip-read.token` and checks author
   (Josh's user, no agent key), request id, request hash and age (30 minutes). Without the token, held commands never
   run. Accepted limit: any client signed in to Paperclip as Josh could write the comment.
   The text below describes the earlier chat-quote route, still used only when auto mode is switched off.

4. **Admin (elevated) PowerShell from any agent.** UAC cannot be safely switched off for agents, so a one-time
   elevated helper does it instead (`scripts/admin-broker/`). The agent files the exact command (at most 1,500
   characters): `node scripts/admin-broker/admin.mjs request "<PowerShell command>" --reason "why" --by "<agent>"`,
   which prints the id and `request_sha256` (the sha256 of the request file's exact bytes; `admin.mjs show <id>`
   prints the command and the same hash from one read). It shows Josh the exact command in the chat he is using
   (with the first 12 characters of the hash) and asks for his yes. On his yes it records his words and that hash:
   `node scripts/admin-broker/admin.mjs approve-in-chat <id> --sha256 <request_sha256> --quote "<his words>" --where "<chat, time>"`
   (Josh, 12 Dec 2026: no Telegram confirmations for any agent). Josh does nothing extra; if the request changed after
   it was shown, approve-in-chat refuses and the agent shows it to him again. The broker accepts chat approvals while the admin-only
   marker `C:\ProgramData\AgentAdminBroker\chat-approvals.on` exists (the installer writes it; `-NoChatApprovals`
   removes it). A chat approval rests on the agent relaying Josh's yes honestly, like every other chat approval.
   The Telegram `/admin yes` plugin was retired on 13 Dec 2026. The
   broker still checks any signed approval against its own copy of `admin-approval.key` (Administrators and SYSTEM
   only, and the only copy: since 14 Dec 2026 the installer deletes the user-readable one the plugin used, because an
   agent runs as Josh's account and a `node -e` or `python -c` can build the file name in ways no pattern catches; the
   hardstops still refuse the key to agents in any folder, by split name, wildcard, reversed text or path-join
   pieces), but nothing ships that makes one. The elevated task `AgentAdminBroker` starts
   through `cmd.exe /d` and `run-broker.cmd`, which clears `NODE_OPTIONS` and the other loader variables an agent could
   set in Josh's user environment, and finds its folders from where it is installed, never from environment
   variables. It runs the command once, one command per minute, **only while Josh is logged on**
   (it stores no password), and writes the output to `results\<id>.json` (`admin.mjs status <id>`). The filter is a
   pattern list, not a full parser: it refuses `-EncodedCommand` and its short forms, `FromBase64String`, `iex` /
   `Invoke-Expression`, download-piped-to-a-shell, invisible characters, anything the vital hardstops refuse, and any
   command that names guards, hooks, agent settings, tripwire, ESTOP, ACL or scheduled-task tools or the helper itself
   (a guard change is a reviewed pull request since 19 Dec 2026; a hard-line step still needs Josh's exact words through the normal route). The real safeguard is that Josh reads
   the exact command before saying yes. Approvals expire after 15 minutes. Code and state live in admin-owned
   `C:\ProgramData\AgentAdminBroker`; agents may add requests, approvals and refusals there, never delete a refusal
   or a single-use marker. **What makes the command Josh was shown the one that runs is the hash binding** (#381
   review, 14 Dec 2026): every approval (chat, signed or auto) records `request_sha256`, and the elevated task re-reads
   the request, re-hashes its bytes and refuses, logged, if the hash differs or the approval has none; it then runs the
   command from those same bytes. `requests\` is also create-only for Josh's account (a request filed in place cannot
   be rewritten, renamed or deleted), but that only raises the bar: a file made elsewhere as Josh and moved, renamed or
   hard-linked into `requests\` keeps his full control, and a creator can keep writing through an open handle, so the
   folder rights alone cannot stop a swap. Install once, elevated: `scripts/admin-broker/install-admin-broker.ps1` (writes a fresh
   key each run, and writes the chat-approvals marker).

   **Auto mode (Josh, 13 Dec 2026: "give yourself and all agents access to have maximal and full control").** Installed
   with `install-admin-broker.ps1 -AutoApprove`, the elevated task approves a filed request by itself (no chat yes)
   when it passes every check above, is under an hour old, and is not on the hold list. The hold list still needs
   Josh's yes in chat: switching off Defender, the firewall or UAC, opening an inbound port or remote access
   (PSRemoting, WinRM, RDP, sshd), creating or changing Windows accounts or groups, disks and partitions, boot and
   recovery settings, BitLocker, restore points or shadow copies, and restarting, shutting down or logging off. Every auto approval is logged (`approve_auto`). Off switches: an
   ESTOP refuses every request; re-running the installer without `-AutoApprove` removes the admin-only marker
   `auto-approve.on`. Guard, hook, tripwire, ACL and scheduled-task commands stay refused here as before. An auto
   approval records the request's hash too, and a request changed after it is refused like any other.
   Limitation (accepted by Josh for maximal autonomy): for every command outside the hold list, auto mode removes
   Josh's review of the exact command, which was the main safeguard above. The filter and the hold list are
   cooperative pattern matches, not a full parser, so a command written to dodge them (variables, aliases, a script
   file) would run unreviewed. Review afterwards with `admin.mjs status <id>` and the `approve_auto` log entries.

5. **Production on, from any agent (13 Dec 2026, Josh: "Yes, chat approval opens it").** The agent asks Josh in the
   chat he is using; on his yes it runs `node scripts/prod.mjs approve-in-chat --quote "<his words>" --where "<chat, time>"`
   (or the card-tap quote `[card <card-id> <YYYY-MM-DD HH:MM AWST>] <card question> -> <option label>` for a card naming the scope; at most 2 hours; `--scope` for one service). The window is signed with the key file the guards and `/prod` use
   (created on first use if missing; never printed or returned); his words are kept in the window and in `%LOCALAPPDATA%\hermes\prod-chat-approvals.jsonl`.
   Each yes opens one window and is never reused. Like every chat approval, it rests on the agent relaying Josh's
   words honestly: the signature proves the window came from this route, not that Josh said the words (accepted risk,
   Josh 13 Dec 2026). Off switch: create `%LOCALAPPDATA%\hermes\prod-chat-approvals.off`. Hardstops, ESTOP and per-migration approval still apply.

## Still Josh-only, by design

- Releasing an ESTOP (`node scripts/estop.mjs release`): the stop must be something an agent cannot undo.
- The production and admin signing key files (`prod-approval.key`, `admin-approval.key`): created on the PC, never read by agents.
- (Merging Lane-2 guard PRs was here until 19 Dec 2026; it is now an ordinary independently reviewed merge.)

## Card taps accepted wherever exact words are (Josh, 14 Dec 2026)

Josh: "I want the PC to accept cards as well as long as they are available on the phone." Every PC-side approval route that needs his typed or quoted words also accepts a decision-card tap he made in the originating chat. The agent that posted the card relays it as `[card <card-id> <YYYY-MM-DD HH:MM AWST>] <card question> -> <chosen option label>` (the platform verifies the tap came from his own client). The card must name the exact action and target (command hash, plan id and sha, or scope). The relaying thread quotes a real card id it posted and Josh answered; no agent fabricates a tap. `pc-shell-gate.mjs --decide`/`--always` read the chosen option label like typed words (a quote starting `[card` without card id, time, question or option is refused); the other routes record the quote as given. Hard lines are unchanged: only the form of his answer widens.
