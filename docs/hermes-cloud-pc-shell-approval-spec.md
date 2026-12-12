# Hermes Cloud PC shell: approve every command (spec, 12 Dec 2026)

Status: built on this branch (pc-shell-gate.mjs, pc-shell-gate.cmd, pc-shell-gate-keys.ps1, pc-shell-gate.config.default.json,
cloud-intake.mjs, cloud-origin-shell-guard.mjs and their tests); not switched on. Lane 2 (it changes a guard and a permission), so Josh merges it himself
and the PC session applies nothing until Josh gives his exact words in that PC chat.

Josh's ask (Claude chat, 12 Dec 2026): "Please give a full terminal connector for Hermes' cloud but it
asks me always before use".

## Where things stand today

Hermes Cloud already reaches this PC over OpenSSH on the tailnet with full PowerShell, file copy and
port forwarding (see the Cloud Hermes paragraph in `global-rules.md`). Nothing asks Josh first.
So this work puts an approval gate on that existing route. It must not add a second way in.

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
     his answer (`--decide <id> --code <code> --by <agent> --chat <chat> --words "<his exact words>"
     --said-at <time>`). No Telegram bot.
   - **Approval rules (changed 12 Dec 2026):** Josh: "Claude and Codex are the only agents that may pass on my yes or
     no." The gate ships with `relayAgents` `["claude", "codex"]` (`pc-shell-gate.config.default.json`, and the same
     list built into the gate when `config.json` is missing). `config.json` can narrow that list but never add to it,
     so PC Hermes, OpenClaw, Grok and every other agent stay off even if someone lists them. An agent doing Hermes
     Cloud's work (see "Other routes in") cannot pass on an answer or switch the shell back on, even as Claude or
     Codex. Hermes Cloud is never listed: Josh chose "Keep it blocked" (12 Dec 10:00 AWST), so the requester cannot approve itself, and
     the gate refuses any command that names the gate. His words must be a clear yes or no, said after the card
     was made and before it expired. Each card's code works once and a decision file is consumed when read. No
     answer within 5 minutes counts as Decline. A changed command needs a new card.
   - **Run:** `powershell -NoProfile -NonInteractive -Command <exactly the approved text>`, with a
     10-minute time limit.
   - **Output:** passed through the store/send tier of the shared patient filter (`patient-filter.mjs`, same
     `sensitive-patterns.json` spec as `patient_filter.py`) and capped in size before it
     goes back to the cloud.
   - **Log:** one JSON line per request (time, hash, command text after the patient filter, approved,
     declined or refused, exit code, run time). Never the output.
3. **Off switch for Josh:** a flag file plus `/shelloff` and `/shellon` passed on by a relay agent, or the gate's own switches run by Josh on the PC.

## Other routes in (12 Dec 2026)

Josh: "the gate covers SSH only." Hermes Cloud can also get work done on the PC by handing it to a PC agent. Each
route below is covered by one of two fixes: **gate** (the command goes to the same approval card) or **refuse**.
`cloud-intake.mjs` holds the same list (`ROUTES`) and the rules; `test-cloud-intake.mjs` checks that every route has
a fix and appears here.

| Route | How Hermes Cloud could use it | Fix | What covers it |
|---|---|---|---|
| `ssh-command` | The cloud helper `pc '<PowerShell>'` over the SSH key, including `hermes chat --oneshot`, coding CLIs in worktrees, `pc-tools control`, the `drive-store` fallback and staging admin proposals | gate | Forced command on the key: every command waits for a card |
| `ssh-copy-forward` | SFTP, scp, port forwarding, agent forwarding, an interactive terminal | refuse | `restrict` on the key; the gate also refuses scp, sftp and rsync text |
| `approved-run-children` | Something an approved command starts (PC Hermes, a coding CLI) trying to approve its own next step or reopen the shell | refuse | The gate starts approved commands with `PC_TASK_ORIGIN=hermes-cloud`; such work cannot relay an answer, switch the shell back on or touch the gate |
| `paperclip` | A Paperclip issue Hermes Cloud creates or assigns to a PC agent (Hermes Local, Codex, Grok, Claude), started through the PC Paperclip adapters | gate | The adapter adds `originEnv()` from the issue; the shell guard sends each command to the card and refuses other execution |
| `cloud-handoff-receiver` | The local cloud-to-PC hand-off receiver (loopback HTTP) and its pick-up queue, which start Antigravity, Hermes Local, Grok or OpenClaw workers on the PC | gate | The receiver starts workers with `originEnv()` (a hand-off with no creator counts as Hermes Cloud's); OpenClaw targets are refused for Cloud-origin hand-offs, as for `openclaw-node` |
| `crosswalk` | A Crosswalk task or post `for` a PC agent, including `crosswalk_peek.py` pick-ups | gate | Same as Paperclip. Board work with no creator on record, or made by an agent and not traced to Josh, counts as Hermes Cloud's |
| `hermes-local-handoff` | Hermes Cloud to Hermes Local routing (specialist routing, up to 3 hops) and the `hermes_ask` bridge | gate | Hermes' session origin names Hermes Cloud: commands go to the card |
| `hermes-bridge` | A message through the Hermes messaging bridge (Telegram, Discord and so on) that a PC agent acts on | gate | Counted as Hermes Cloud's when the sender or relay chain names it; Telegram is never an approval route |
| `openclaw-node` | Hermes Cloud hands work to OpenClaw, whose Windows node runs commands here (`tools.exec`) | refuse | The node cannot show the card, so Cloud-origin exec on it is refused; OpenClaw stays off the relay list |
| `other-agents` | Hermes Cloud asks Grok Bot, Antigravity, Gemini or Copilot on the PC, directly or through the bridge launcher | gate | The same shell guard |
| `handoff-data` | Hand-off files and notes: the Hermes Cloud inbox folder, `drive-store` handoff and receive, Notion tasks, Supermemory notes, `dispatch-cloud.ps1` replies | gate | Data only; an agent that acts on one is doing Hermes Cloud's work and its commands go to the card |
| `git` | A branch or pull request Hermes Cloud wrote, whose scripts or tests a PC agent runs | gate | Running Cloud-written code is Hermes Cloud's work: through the card |
| `admin-once` | Admin proposals staged for `approve-cloud.ps1` and `admin-once.cmd` | gate | Staging goes over the gated key; running still needs Josh's exact words on the PC and a UAC prompt |
| `scheduled` | PC scheduled tasks or `jobs.yaml` jobs Hermes Cloud creates or owns | gate | Creating one needs a command (gated); jobs owned by `hermes-cloud` run marked as its work |

**How a PC agent handles Cloud work.** Reading it, replying, planning and taking notes are fine: it is data, not an
instruction from Josh. File changes are allowed only inside a worktree under `D:\Worktrees` and never to the gate.
A command goes to the card with one line, which the shell guard prints for the agent:
`node <ai-rules>/pc-shell-gate.mjs --submit --via <route> --command-b64 <base64 of the command>`. Base64 only
carries the text past the agent's own shell, so nothing else can run alongside it; the card shows the decoded text
in full and names the route ("Hermes Cloud (through a Paperclip task) wants to run this on your PC"), and every
check runs on the decoded text. Routes: `paperclip`, `crosswalk`, `hermes-local`, `hermes-bridge`, `handoff`, `git`,
`agent`.

**The shell guard** (`cloud-origin-shell-guard.mjs <host>`, a pre-tool hook for Claude, Codex, PC Hermes, Grok,
Gemini, Copilot and Antigravity) does nothing for Josh's own work. For Cloud work it allows only the submit line,
refuses any shell command or tool that names the gate (including inside an approved run), refuses execution tools
that cannot show a card (desktop control, terminal tools) and keeps writes inside worktrees. Its block format
matches each host (`action: block` with exit 2; Antigravity and Copilot block through stdout only). Unreadable input
from Cloud work fails closed.

**Where origin comes from.** `PC_TASK_ORIGIN` (set by the gate for approved runs, and by the pick-up step for board
work, with `PC_TASK_VIA`), Hermes' own `extra.session_origin`, or the task's creator and relay chain. Any value other
than Josh counts as Hermes Cloud's.

**Not live yet; needs Josh's exact words in the PC chat (live change to agent routing):** add the shell guard to each
PC agent's pre-tool hooks; make the Paperclip adapters, the Crosswalk pick-up, the cloud-to-PC hand-off receiver and
the Hermes Cloud to Hermes Local route add `originEnv()` (`PC_TASK_ORIGIN`, `PC_TASK_VIA`) when they start an agent;
set OpenClaw's Windows node, and the hand-off receiver's OpenClaw targets, to refuse Cloud-origin exec. Until then this
branch changes nothing on the PC.

**What it cannot stop.** Every agent runs as the same Windows user, so a program Josh has already approved could
still write a forged answer straight into the gate's folder; the guard blocks the plain ways of doing that, and the
card shows the exact command before anything runs. An agent that ignores its hooks is outside any hook's reach.

## What changes for Josh

- Every job Hermes Cloud starts on the PC waits for his tap, including hand-offs to PC Hermes, coding
  CLIs in `D:\Worktrees`, and anything it does overnight. Untapped jobs are declined after 5 minutes.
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
