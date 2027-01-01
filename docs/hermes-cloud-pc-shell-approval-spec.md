> **Superseded 19 Dec 2026 (full autonomy, guard strip):** Josh removed this approval step. Kept for history only (see the 19 Dec 2026 entry in the standing decisions).

# Hermes Cloud PC shell: approve every risky command (spec, 12 Dec 2026)

Status: built on this branch (pc-shell-gate.mjs, pc-shell-gate.cmd, pc-shell-gate-keys.ps1, pc-shell-gate.config.default.json,
cloud-intake.mjs, cloud-origin-shell-guard.mjs and their tests); not switched on. Lane 2 (it changes a guard and a permission), so it needed Josh's own merge when written (historical; since 19 Dec 2026 agents merge Lane 2 after independent review)
and the PC session applies nothing until Josh gives his exact words in that PC chat (typed, or a card tap in his Claude app relayed as `[card <card-id> <time AWST>] <question> -> <option>`, 14 Dec 2026).

Josh's ask (Claude chat, 12 Dec 2026): "Please give a full terminal connector for Hermes' cloud but it
asks me always before use".

## Where things stand today

**Live since 12 Dec 2026.** The Hermes Cloud key is forced through `pc-shell-gate.cmd` (Tailscale `from=` kept).
Low-risk reads run at once; risky commands get a card; SFTP, scp and port forwarding are refused (confirmed live:
every Cloud SFTP attempt since then was refused). Before this, the key had full PowerShell, file copy and port
forwarding with nothing asking Josh first. The gate sits on that existing route; it adds no second way in.

**Standing approvals (PR 341).** Josh can answer a card with "yes, always". The relaying agent runs
`pc-shell-gate.mjs --always <id> --code <code> --by <claude|codex> --chat <chat> --words "<Josh's words>"`: the
command text is taken from that live card (never from the caller), the same answer approves the card, and from then
on that exact text (SHA-256, byte for byte) runs with no card. It never skips ESTOP, the off switch or any refusal
check, and it waits while a carded command runs. `--standing` lists them; `--forget <hash>` removes one. Only Claude
or Codex can record one, never from Cloud-origin work. "Always" is recorded only for inline PowerShell built from a fixed list of built-in commands. It is refused for any
command that runs a script, module, program file or a tool that runs files (node, python, git, `& file.ps1`, `-File`,
`Import-Module`, `iex`, any unlisted program...), because the file could change while the text stays the same (Josh,
13 Dec 2026). Such a command is then judged as if no "always" existed: a card if it is risky, or no card if it is one of
the low-risk reads Josh allowed separately (for example `git status`).

The opposite direction (PC agents handing work to Hermes Cloud with `dispatch-cloud.ps1` over SSH to
the cloud's `:8642`) is not changed by this spec.

## Design

1. **Forced command on the Hermes Cloud key only.** In the authorized_keys file that holds the Hermes
   Cloud key (on an admin account that is `C:\ProgramData\ssh\administrators_authorized_keys`), prefix
   that one key with `restrict,command="<path to pc-shell-gate launcher>"`. `restrict` turns off port,
   agent and X11 forwarding and the terminal. SFTP and scp stop working for this key as a result,
   because file copy could skip the approval. Other keys stay as they are.
2. **The gate** (`pc-shell-gate.mjs`, next to `shared-guard-adapter.mjs`) reads `SSH_ORIGINAL_COMMAND`
   and, in this order:
   - **Off switch:** if the gate's off flag is set or ESTOP is active, refuse with no card.
   - **Always refused, even with Josh's yes:** the WA Health mail store (OST/PST), the mail archive
     index, clinical folders (clinical OCR and RAG data, clinical Drive folders), guards and hooks
     (this repo's guards, client hook files, `hardstops`, the gate itself, authorized_keys,
     `sshd_config`), ESTOP files, SSH keys, DPAPI token files and other credential stores, and
     commands that switch off Defender, the firewall or Tailscale. Reuse `hardstops.mjs` and the
     classifiers in `shared-guard-adapter.mjs` rather than writing new lists.
   - **Refuse hidden commands:** `-EncodedCommand`, base64 or download piped into `Invoke-Expression`,
     and anything over 1,500 characters, because the card could not show what would really run.
   - **Approval card (changed 12 Dec 2026):** Josh: "For approval… it should be whatever agent I am talking
     to!" The gate writes a one-time card (`pending/<id>.json`: exact command in full, folder, short hash, a
     warning line for risky actions such as delete, move, install, registry, services, network, scheduled tasks).
     The PC agent Josh is talking to (Claude or Codex) shows him the card (`--pending`) and passes on
     his answer (`--decide <id> --code <code> --by <agent> --chat <chat> --words "<his exact words, or a card tap: [card <card-id> <YYYY-MM-DD HH:MM AWST>] <question> -> <option label>>"
     --said-at <time>`). No Telegram bot.
   - **Approval rules (changed 12 Dec 2026):** Josh: "Claude and Codex are the only agents that may pass on my yes or
     no." The gate ships with `relayAgents` `["claude", "codex"]` (`pc-shell-gate.config.default.json`, and the same
     list built into the gate when `config.json` is missing). `config.json` can narrow that list but never add to it,
     so PC Hermes, OpenClaw, Grok and every other agent stay off even if someone lists them. An agent doing Hermes
     Cloud's work (see "Other routes in") cannot pass on an answer or switch the shell back on, even as Claude or
     Codex. Hermes Cloud is never listed: Josh chose "Keep it blocked" (12 Dec 10:00 AWST), so the requester cannot approve itself, and
     the gate refuses any command that names the gate. His words must be a clear yes or no, said after the card
     was made and before it expired. Each card's code works once and a decision file is consumed when read. No
     answer within 24 hours counts as Decline (josh, 31 Dec 2026; it was 5 minutes). A changed command needs a new card.
   - **How the 24 hours work:** one call stays connected for at most 5 minutes. With no answer by then it ends with exit
     75 (`WAITING`), nothing run, and the card stays open. Josh's yes starts nothing by itself: Hermes Cloud sends exactly
     the same command again (same text, folder and route), the gate finds the open card, checks the off switch, ESTOP and
     every refusal again, and runs it once. He can take back a yes that has not been used. The off switch, or a refusal
     when the command is sent again, closes the card and drops the yes.
   - **Run:** `powershell -NoProfile -NonInteractive -Command <exactly the approved text>`, with a
     10-minute time limit. One approved command at a time: while it runs, no new card is made and every other waiting
     card is taken off the disk, so nothing it starts can find a card and pass on an answer; they come back when it ends. When it finishes, anything
     it started that is still running is stopped (the card says so).
   - **Output:** passed through the store/send tier of the shared patient filter (`patient-filter.mjs`, same
     `sensitive-patterns.json` spec as `patient_filter.py`) and capped in size before it
     goes back to the cloud.
   - **Log:** one JSON line per request (time, hash, command text after the patient filter, approved,
     declined or refused, exit code, run time). Never the output.
3. **Off switch for Josh:** a flag file plus `/shelloff` and `/shellon` passed on by a relay agent, or the gate's own
   switches on the PC: `--off` by anyone, `--on --by claude|codex` only (never from Hermes Cloud's work).

4. **Low-risk commands run without a card** (Josh, 12 Dec 2026: "Ask only for risky ones"). After every refusal
   check above has passed, a command runs straight away, still marked as Hermes Cloud's work, with output filtered
   and the log line marked `low-risk`, when every part of it is one of these:
   - a plain read: listing, reading or searching files, processes, services, disks or the date;
   - a git read (`status`, `log`, `diff`, `show` and similar, with no `-c`, `--output` or `--ext-diff`);
   - a version check;
   - a plain edit of an ordinary file inside a worktree under `D:\Worktrees` (`Set-Content`, `Add-Content`,
     `New-Item` for a file or folder, never links).

   Variables, `$( )`, script blocks, type calls, redirection, `&`, `..`, wildcards before the last part of a path,
   and recursive listings outside worktrees all mean a card. Running tests or scripts also always gets a card,
   because they run code Hermes Cloud may have written. The same rule applies to Cloud work handed to PC agents
   (`isLowRisk` in `cloud-intake.mjs`).
5. **State folder:** `%USERPROFILE%\.pc-shell-gate`. Not `%LOCALAPPDATA%`, because the Claude desktop app sees a
   private copy of that folder, so a relay running inside the app and the gate running under sshd would never see
   each other's files.

## Other routes in (12 Dec 2026)

Josh: "the gate covers SSH only." Hermes Cloud can also get work done on the PC by handing it to a PC agent. Each
route below is covered by one of two fixes: **gate** (the command goes to the same approval card) or **refuse**.
`cloud-intake.mjs` holds the same list (`ROUTES`) and the rules; `test-cloud-intake.mjs` checks that every route has
a fix and appears here.

| Route | How Hermes Cloud could use it | Fix | What covers it |
|---|---|---|---|
| `ssh-command` | The cloud helper `pc '<PowerShell>'` over the SSH key, including `hermes chat --oneshot`, coding CLIs in worktrees, `pc-tools control`, the `drive-store` fallback and staging admin proposals | gate | Forced command on the key: every command except the low-risk ones in point 4 waits for a card |
| `ssh-copy-forward` | SFTP, scp, port forwarding, agent forwarding, an interactive terminal | refuse | `restrict` on the key; the gate also refuses scp, sftp and rsync text |
| `approved-run-children` | Something an approved command starts (PC Hermes, a coding CLI) trying to approve its own next step or reopen the shell | refuse | One approved command at a time with no card open while it runs, and leftovers stopped when it ends; it runs with `PC_TASK_ORIGIN=hermes-cloud`, so it cannot relay an answer or switch the shell back on |
| `paperclip` | A Paperclip issue Hermes Cloud creates or assigns to a PC agent (Hermes Local, Codex, Grok, Claude), started through the PC Paperclip adapters | gate | The adapter adds `originEnv()` from the issue; the shell guard sends each command to the card and refuses other execution |
| `cloud-handoff-receiver` | The local cloud-to-PC hand-off receiver (loopback HTTP) and its pick-up queue, which start Antigravity, Hermes Local, Grok or OpenClaw workers on the PC | gate | The receiver starts workers with `originEnv()` (a hand-off with no creator counts as Hermes Cloud's); OpenClaw targets get Cloud-origin hand-offs marked and refuse only a vital-set or unreadable task, as for `openclaw-node` |
| `hermes-local-handoff` | Hermes Cloud to Hermes Local routing (specialist routing, up to 3 hops) and the `hermes_ask` bridge | gate | Hermes' session origin names Hermes Cloud: commands go to the card |
| `hermes-bridge` | A message through the Hermes messaging bridge (Telegram, Discord and so on) that a PC agent acts on | gate | Counted as Hermes Cloud's when the sender or relay chain names it; the [Agent contract](../AGENT-CONTRACT.md#rules) governs verified owner approvals |
| `openclaw-node` | Hermes Cloud hands work to OpenClaw, whose Windows node runs commands here (`tools.exec`) | refuse | The node cannot show the card, so Cloud-origin raw exec on it is refused and OpenClaw stays off the relay list. Cloud-origin tasks handed to OpenClaw by the PC launchers run marked and are refused only for a vital-set request (Josh, 13 Dec 2026 03:49Z card; see Origin marking below). The hosted gateway path is still open: its plugin check, once deployed, refuses only vital-set or unreadable commands and lets other commands run |
| `other-agents` | Hermes Cloud asks Grok Bot, Antigravity, Gemini or Copilot on the PC, directly or through the bridge launcher | gate | The same shell guard |
| `handoff-data` | Hand-off files and notes: the Hermes Cloud inbox folder, `drive-store` handoff and receive, Notion tasks, Supermemory notes, `dispatch-cloud.ps1` replies | gate | Data only; an agent that acts on one is doing Hermes Cloud's work and its commands go to the card |
| `git` | A branch or pull request Hermes Cloud wrote, whose scripts or tests a PC agent runs | gate | Running Cloud-written code is Hermes Cloud's work: through the card |
| `admin-once` | Admin proposals staged for `approve-cloud.ps1` and `admin-once.cmd` | gate | Staging goes over the gated key; running still needs Josh's exact words on the PC and a UAC prompt |
| `gateway-pc-door` | The gateway's `pc-door` scope (Dot's PC door: any PowerShell as `dot-agent`, no per-command card) | refuse | The gateway grants `pc-door` to owner OAuth only, never a service token, so Hermes Cloud's agent keys cannot use it. Josh must never consent to `pc-door` for a Hermes Cloud connection |
| `pc-monitor` | The planned PC monitor connector (PR #301): open programs from a list, close them after a card | gate | Readings only by default; its open and close for Hermes Cloud must follow this gate's relay rules (Claude or Codex pass on Josh's answer), not a separate bot |
| `scheduled` | PC scheduled tasks or `jobs.yaml` jobs Hermes Cloud creates or owns | gate | Creating one needs a command (gated); jobs owned by `hermes-cloud` run marked as its work |

**How a PC agent handles Cloud work.** Reading it, replying, planning and taking notes are fine: it is data, not an
instruction from Josh. File changes are allowed only inside a worktree under `D:\Worktrees`, never to the gate, and
never to files something runs later as Josh (agent, editor and git settings and hooks such as `.claude\`, `.codex\`,
`.git\`, `.vscode\`, `.husky\`, `.npmrc`, or a `node.cmd`-style stand-in); short names, device paths and alternate
data streams are refused. A command goes to the card with one line, which the shell guard prints for the agent:
`& "<node.exe>" <ai-rules>/pc-shell-gate.mjs --submit --via <route> --command-b64 <base64 of the command>` (the `&` is
dropped in bash). The line must name this PC's own node and the gate beside the guard, exactly, with no other shell
syntax; a copy of the gate from a worktree is refused. Base64 only carries the text past the agent's own shell, so
nothing else can run alongside it; the card shows the decoded text
in full and names the route ("Hermes Cloud (through a Paperclip task) wants to run this on your PC"), and every
check runs on the decoded text. Routes: `paperclip`, `hermes-local`, `hermes-bridge`, `handoff`, `git`,
`agent`.

Crosswalk task pickup is retired. Legacy records keep their `crosswalk` origin and go through the same gate.

**The shell guard** (`cloud-origin-shell-guard.mjs <host>`, a pre-tool hook for Claude, Codex, PC Hermes, Grok,
Gemini, Copilot and Antigravity) leaves Josh's own work alone, except that only Claude and Codex may touch the gate
(any agent may run the submit line). For Cloud work it refuses every tool not on a short list: reading and searching,
replying on the Crosswalk or Paperclip board, worktree file changes as above, and the submit line. So execution tools
that cannot show a card (desktop control, terminal tools, `Monitor`, `agentvault run`, starting a new session or a
scheduled task, subagents) are refused, and so is any new tool until it is added. Its block format
matches each host (`action: block` with exit 2; Antigravity and Copilot block through stdout only). Unreadable input
from Cloud work fails closed.

**Where origin comes from.** `PC_TASK_ORIGIN` (set by the gate for approved runs, and by the pick-up step for board
work, with `PC_TASK_VIA`), Hermes' own `extra.session_origin`, or the task's recorded creator. Any value other than
Josh counts as Hermes Cloud's, and an empty marker does not hide another one.

**Live (PR 341):** the shell guard runs in every PC agent's pre-tool hook (`run-ward-shell-hook.mjs` for Claude and
Codex, `shared-guard-adapter.mjs` for the rest), before any other early exit.

**Origin marking (13 Dec 2026; Josh, relayed from his PC chat: "go ahead and complete all of this for me", and "you go
ahead and do this for me and merge both" for this PR and #341).** The five routes below that start a PC agent now mark
Cloud work or refuse it. Scheduled jobs (`scheduled`) and direct launches of other agents (`other-agents`) are not
covered here: they still rely on the gated command that creates them. The launchers live outside this repo, so `implementation/cloud-origin-marking/` keeps a patch of each live edit, and
`test-cloud-origin-routes.mjs` checks the route contracts offline with synthetic tasks and a fake transport.
The suite never starts installed launchers. See the [coverage limits](../implementation/cloud-origin-marking/README.md).

| Route | Launcher | What it does |
|---|---|---|
| `paperclip` | PC worker `paperclip-pc-worker.mjs` (`originForLease`) | Any issue an agent made (`createdByAgentId`), or one with no issue details, starts its agent with `PC_TASK_ORIGIN=hermes-cloud`, `PC_TASK_VIA=paperclip`. Only an issue Josh made (`createdByUserId`; he is the board's only user) runs unmarked. The mark is set last, so nothing in the lease can clear it, and a Cloud task never inherits an approved-run id. If `cloud-intake.mjs` cannot be loaded, the task is marked anyway |
| `hermes-local-handoff` | Shell gate (`approvedRunEnv`) for `hermes chat --oneshot` over the key; Hermes bridge `external_agents_mcp.py` (`_clean_child_env`) | Gate runs are marked as before, and a `hermes chat` run is tagged `PC_TASK_VIA=hermes-local`. The bridge keeps the mark (and `HERMES_TASK_ORIGIN`) on every agent it starts, adds it when the route chain names Hermes Cloud, and drops `PC_TASK_APPROVED_ID` |
| `cloud-handoff-receiver` | The hand-off receiver's worker (`pc_worker.py`, `_handle_ask_local_hermes`) | Always marked (`PC_TASK_VIA=handoff`), because every request there comes from the cloud. The receiver starts no other agent |
| `openclaw-node` | PC worker (OpenClaw seats), `run-openclaw.mjs`, the bridge's `openclaw_run`, `openclaw-task.ps1` | Since Josh's 13 Dec decision card (03:49Z, "Yes, all four": agent-sent PC tasks allowed) Cloud-marked tasks reach OpenClaw marked. The PC worker no longer refuses them; `run-openclaw.mjs`, the bridge's `openclaw_run`, `openclaw-task.ps1` and `startForTask()` refuse only a vital-set action (deleting, secrets, WA Health mail, money, ESTOP), and `openclaw-task.ps1` and `startForTask()` also refuse an unreadable task |

Python and PowerShell launchers can call `node cloud-intake.mjs --origin-env --board <board> --via <route>` (or
`cloud_origin_env.py`); `startForTask()` is the same check for Node. OpenClaw's own gateway (cloud-side) can send
`system.run` to the Windows node for a session that Hermes Cloud starts there directly, without going through these
PC launchers, and the node runs with `security: full, ask: off`. The gateway plugin `openclaw/estop-guard-plugin`
now carries a second `before_tool_call` check for that (`cloud-origin-core.mjs`, 13 Dec 2026; Josh: "go ahead ai
give full permission"): in a run OpenClaw does not prove is Josh's (`ctx.requester.senderIsOwner`, an optional
device allowlist, no Hermes Cloud name), `exec` aimed at the node is refused when it asks for a vital-set action
(deleting, secrets, mail sends, money, ESTOP) or cannot be read (encoded or evaluated); the refusal names the gate
submit line. Other commands run, as Josh chose for OpenClaw on 13 Dec 2026 (decision card 03:49Z, "Yes, all four":
agent-sent PC tasks allowed, keeping the vital set; the PC adapter `run-openclaw.mjs` refuses the same set by task
text). Since 14 Dec the same check also covers the node's file-transfer tools, raw `nodes` invoke, node MCP tools and agent CLI runs: a secrets, ESTOP or guard file path, or a vital-set MCP call or agent prompt, is refused; whole-folder copies and node commands not on its allow list fail closed, paths are resolved (dot segments, NTFS streams) before matching, an 8.3 short name under a working folder fails closed, and credential files (agent CLI sign-ins, GitHub CLI `hosts.yml`, `.netrc`, `.npmrc`, Docker config, Chrome/Edge `Login Data`/`Cookies`/`Local State`) count as secrets (plugin README). **Not live until the plugin is deployed
on the Hostinger gateway** (its README, Rollout); until then the gap stays open. PR 341's wiring makes each PC
agent's hooks run `cloud-origin-shell-guard.mjs`, so the mark now has effect on those agents.

**What it cannot stop (independent review, 12 Dec 2026).** Every agent runs as the same Windows user, and the relaying
agent names itself (`--by`), so the gate cannot prove an answer came from Claude or Codex: an agent that ignores its
hooks, or a program Josh approved, could write a forged answer into the gate's folder. What limits that: the card
shows the exact command first; only one approved command runs at a time and no card is open meanwhile; its leftovers
are stopped when it ends; and the guard refuses the plain ways in. Inside a command Josh approved, the guard's text
checks can be dodged (a name built from pieces, a wildcard), which is why the one-at-a-time rule, not text matching,
is the barrier there. Something an approved command hands to Windows itself (a scheduled task, a service) is not its
child and is not stopped; the card warns when a command changes scheduled tasks or services. The full fix is a
separate Windows account for the gate's folder and the relay (as Dot's door uses `dot-agent`); that is a follow-up and
needs Josh's OK.

## What changes for Josh

- Every job Hermes Cloud starts on the PC waits for his tap, including hand-offs to PC Hermes, coding
  CLIs in `D:\Worktrees`, and anything it does overnight. Untapped jobs are declined after 24 hours.
- Hermes Cloud can no longer copy files to or from the PC or forward ports through this key.

## Tests (made-up data only, on the PC)

Refused path and refused command cases; hidden-command cases; approval passed on by an agent that is not a listed relay is
ignored; a decision, forged decision file, `/shellon` or `/shelloff` from any agent other than Claude or Codex (PC
Hermes, Hermes Cloud, OpenClaw, Grok and others) is refused, even when `config.json` lists them; an agent doing Hermes
Cloud's work cannot relay or switch the shell on; every route below "Other routes in" has a fix; submit lines cannot
carry a second command; a reused approval is ignored; timeout declines; off switch and ESTOP refuse with no card;
port forwarding and SFTP fail for the key; a made-up UMRN next to a made-up name is masked in the
output; the log holds no output. They are `test-pc-shell-gate.mjs` and `test-cloud-intake.mjs`; run with `node --test`.

## Rollout

1. Back up the authorized_keys file and `sshd_config`. Keep Josh's own console access as the undo route.
2. Build the gate, its PC bot wiring and tests on this branch. Push to the same draft PR.
3. With Josh's exact words in the PC chat, add the forced command to the Hermes Cloud key. No sshd
   restart is needed for an authorized_keys change.
4. Do one live end-to-end check with a harmless command (`Get-Date`) approved, and one declined.
5. After it is live, update the Cloud Hermes paragraph in `global-rules.md` and regenerate, following
   README "Changing a rule", then refresh the manifest.
