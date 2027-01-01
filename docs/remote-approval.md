> **Superseded 19 Dec 2026 (full autonomy, guard strip):** Josh removed this approval step. Kept for history only, except step 4 (PC admin commands), which is current. Follow the [Agent contract](../AGENT-CONTRACT.md#rules) for current authority and verified-account approvals.

# Approving PC terminal steps remotely (Josh, 12 Dec 2026)

_Last updated: 2026-12-31 by Claude. Last checked: 2027-01-01 by Claude (partly: the installed PC helper)._

Josh should never need to type into a terminal on his PC. Steps that used to be "Josh runs this himself"
(git pull + `sync.sh`, `guard-tripwire.ps1 -Accept`, OpenClaw settings, Hermes config) are run by an agent
after Josh approves the exact command where he is. The ai-rules hooks still check every call, so the vital
set (patient UMRN+name, WA Health send, money, secrets, irreversible deletes, ESTOP, push to main) is
unchanged.

## How it works

1. **Claude Code on the PC, driven from the Claude app (Remote Control).** A thread starts a Remote Control
   session on the PC, or Josh runs `/remote-control` in an open session. When a guard returns "ask" (Backups
   overwrite, provider writes or config changes under the former policy), Claude Code shows its
   permission prompt in the Claude app; Josh taps Allow or Deny there. Lane 2 steps (guard-file edits,
   tripwire `-Accept`) need Josh's exact words for that guard change, given once (24 Dec 2026); steps that touch a hard line still need his exact words (or a card tap in the originating chat, see below) first, then the prompt tap runs the step. With
   `"inputNeededNotifEnabled": true` in `C:\Users\joshs\.claude\settings.json` he gets a push notification.
   Claude Code's own auto-mode checker is separate: its `autoMode` block (`docs/claude-code-automode.json`)
   lists Josh's own systems so routine admin isn't refused before the hooks see it.
2. **Direct approval in any of his own chats (Josh, 16 and 31 Dec 2026).**
   Ask Josh once. His written yes then counts for every agent (Agent contract, One written yes). No separate approval channel or agent is required. The 13 Dec `[JOSH-APPROVAL v1]` Paperclip route was
   declined by Hermes and replaced by PC-signed proofs (`hermes-pc-control/approve-cloud.ps1`, Ed25519; live since
   14 Dec 15:07 AWST). Staging on Hermes Cloud is review-only and needs no Josh step: any project agent asks it directly
   (API :8642, Paperclip issue or cloud inbox). The acting agent or subagent checks and activates routine skills and
   instructions automatically. Hermes Cloud's config bundles take one card tap or plain yes from Josh in the originating
   chat; a bundle that contains or changes a guard takes his typed words (1 Jan 2027). Either way it is given in the chat naming the plan id and sha; the thread builds the canonical line (`Apply bundle PLAN-x <sha>`,
   `Confirm PLAN-x`) and runs the signed proof itself (`--canonical-words --approval-ref`, or `--apply-and-confirm`), one
   tap per plan id and sha. Other hard lines keep their own rules. No agent impersonates Josh: quote the real tap, time and target.
   See `cloud/PLAN-HERMES-NO-PASTE.md`. Retired: the Telegram `/prod` and `/admin` plugins and the bound PC signer (v2).
   **Josh, 19 Dec 2026, 18:09 AWST (JOSA-993): any chat he is using takes his approval, Telegram included** (numeric user id on a config allowlist; one signed record from `channel_approval.py`; hard lines need explicit typed words; no self-approval; forwards, group chats and non-owner text never count; only he clears ESTOP, and this signed route never resumes an agent; for Paperclip's own pause see the Agent contract). Supersedes the 12 Dec text below, kept for history: **no Telegram requirement.** Approval comes from whatever agent Josh is talking to at the time; Telegram counts only when he is already talking to Hermes there, and is never a separate required step. Hermes's confirm-code route is
   retired. Hermes's remote ask still works when Josh is chatting with Hermes in Telegram; when he is talking to
   another agent, that agent asks and relays his exact words with `approve-cloud.ps1` or the cloud inbox. The weekly rules batch takes an answer given to any other agent with
   `rules-batch.py collect --relay`.
3. **Unattended agents.** Continue routine work automatically. If only Josh can authorise a step, record the blocker and request his decision in the originating chat. Never delegate consent to another agent.

4. **Admin (elevated) PowerShell from any agent.** UAC cannot be safely switched off for agents, so a one-time
   elevated helper does it instead (`scripts/admin-broker/`). The agent files the exact command (at most 1,500
   characters): `node scripts/admin-broker/admin.mjs request "<PowerShell command>" --reason "why" --by "<agent>"`,
   which prints the id and `request_sha256` (the sha256 of the request file's exact bytes; `admin.mjs show <id>`
   prints the command and the same hash from one read). It shows Josh the exact command in the chat he is using
   (with the first 12 characters of the hash) and asks for his yes. On his yes it records his words and that hash:
   `node scripts/admin-broker/admin.mjs approve-in-chat <id> --sha256 <request_sha256> --quote "<his words>" --where "<chat, time>" --by <approving agent>`
   (see the Agent contract for current owner approval rules). Josh does nothing extra; if the request changed after
   it was shown, approve-in-chat refuses and the agent shows it to him again. The approving agent must be a different agent from the one that filed the request (F230); the same name is refused as self-approval. The broker accepts chat approvals while the admin-only
   marker `C:\ProgramData\AgentAdminBroker\chat-approvals.on` exists (the installer writes it; `-NoChatApprovals`
   removes it). A chat approval rests on the agent relaying Josh's yes honestly, like every other chat approval.

   **Who may say yes (Josh, 1 Jan 2027, 23:30 AWST: "PC admin commands that aren't everyday need a second agent's yes or my Face ID."):** the short everyday list runs by itself. Everything else waits for one of two: a different agent's `approve-by-agent`, or Josh's Face ID on his iPhone. For Face ID, run `node "C:\ProgramData\AgentAdminBroker\face-id\pc\face-id.mjs" ask` with the command and a plain-English `--explain`, send him the link it prints, then run `wait` (link and answer last 10 minutes). Face ID covers plain Windows commands on a fixed list; deletes and protected settings also need the words the page shows. It never covers disks, boot, encryption, the emergency stop, keys, the helper or Face ID itself, scripts, shells, installers, other programs, other computers, or starting a scheduled task: those the helper allows at all go to a second agent. Lost phone: `face-id.mjs off`, which any agent may run and only an administrator can undo. This replaces "a routine command passes the automatic checker" in the older tiers below.

   Tiers (Josh, 19 Dec 2026 17:51 AWST, plan Q25 "yes, automatic checker"): a routine command passes the automatic rule checker with no wait and no second agent. A risky command (security settings, accounts, remote access) waits until a *different* agent runs `admin.mjs approve-by-agent <id> --sha256 <request_sha256> --by <agent> --where "<Paperclip task or comment>"`, or until a signed record of Josh's typed words arrives through `approve-by-record`. A disk, boot, BitLocker, restore-point or shadow-copy command takes only that signed record (Josh, 22 Dec 2026: another agent can never approve it). Nobody approves their own request; the broker re-checks this when it runs. The auto-approve helper stays uninstalled.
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
   (a guard change is a reviewed pull request since 19 Dec 2026, and needs Josh's exact words since 24 Dec 2026; a hard-line step still needs Josh's exact words through the normal route). The real safeguard is that Josh reads
   the exact command before saying yes. Josh's yes lasts 24 hours for the exact command he was shown (Josh, 31 Dec 2026, 21:41 AWST; disk and boot commands left out); an automatic check or another agent's approval lasts 15 minutes. Code and state live in admin-owned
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

5. **Production on, from any agent: deleted (19 Dec 2026, Josh).** There is no production window or `scripts/prod.mjs` any more; agents write to production directly and each write is logged.

## Still Josh-only, by design

- Releasing an ESTOP (`node scripts/estop.mjs release`): the stop must be something an agent cannot undo.
- The production and admin signing key files (`prod-approval.key`, `admin-approval.key`): created on the PC, never read by agents.
- Guard, hook and hardstop changes need Josh's exact words for that change, given once in his chat (24 Dec 2026 21:25 AWST, replacing 19 Dec); agents then do the rest, including the merge. One line covers that exact file everywhere it is used, never the emergency stop or patient filter (26 Dec 2026 19:57 AWST).

## Card taps for everyday choices (Josh, 14 Dec 2026, narrowed 1 Jan 2027)

Josh: "I want the PC to accept cards as well as long as they are available on the phone." PC-side approval routes for everyday choices accept a decision-card tap he made in the originating chat. Safety guards, the emergency stop, the patient filter, clinical sign-off and permanent deletes need his typed words, whatever a tool accepts (1 Jan 2027). The agent that posted the card relays it as `[card <card-id> <YYYY-MM-DD HH:MM AWST>] <card question> -> <chosen option label>` (the platform verifies the tap came from his own client). The card must name the exact action and target (command hash, plan id and sha, or scope). The relaying thread quotes a real card id it posted and Josh answered; no agent fabricates a tap. `pc-shell-gate.mjs --decide`/`--always` read the chosen option label like typed words (a quote starting `[card` without card id, time, question or option is refused); the other routes record the quote as given. Hard lines are unchanged: only the form of his answer widens.
