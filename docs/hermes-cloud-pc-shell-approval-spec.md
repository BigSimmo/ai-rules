# Hermes Cloud PC shell: approve every command (spec, 12 Dec 2026)

Status: proposed, not built. Lane 2 (it changes a guard and a permission), so Josh merges it himself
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
   - **Approval card:** sent by a PC-side Telegram bot whose token Hermes Cloud never holds, so a
     compromised cloud cannot approve its own request. The card shows the exact command in full, the
     folder it runs in, a short hash, and a warning line for risky actions (delete, move, install,
     registry, services, network, scheduled tasks). Buttons: Approve and Decline.
   - **Approval rules:** accepted only from Josh's Telegram user ID, only for that card's one-time
     code, once. No answer within 5 minutes counts as Decline. A changed command needs a new card.
   - **Run:** `powershell -NoProfile -NonInteractive -Command <exactly the approved text>`, with a
     10-minute time limit.
   - **Output:** passed through `patient_filter.py` at the store/send tier and capped in size before it
     goes back to the cloud.
   - **Log:** one JSON line per request (time, hash, command text after the patient filter, approved,
     declined or refused, exit code, run time). Never the output.
3. **Off switch for Josh:** a flag file plus a `/shelloff` and `/shellon` command on the PC bot.

## What changes for Josh

- Every job Hermes Cloud starts on the PC waits for his tap, including hand-offs to PC Hermes, coding
  CLIs in `D:\Worktrees`, and anything it does overnight. Untapped jobs are declined after 5 minutes.
- Hermes Cloud can no longer copy files to or from the PC or forward ports through this key.

## Tests (made-up data only, on the PC)

Refused path and refused command cases; hidden-command cases; approval from another Telegram user is
ignored; a reused approval is ignored; timeout declines; off switch and ESTOP refuse with no card;
port forwarding and SFTP fail for the key; a made-up UMRN next to a made-up name is masked in the
output; the log holds no output. Add them as `test-pc-shell-gate.mjs` and run with `node --test`.

## Rollout

1. Back up the authorized_keys file and `sshd_config`. Keep Josh's own console access as the undo route.
2. Build the gate, its PC bot wiring and tests on this branch. Push to the same draft PR.
3. With Josh's exact words in the PC chat, add the forced command to the Hermes Cloud key. No sshd
   restart is needed for an authorized_keys change.
4. Do one live end-to-end check with a harmless command (`Get-Date`) approved, and one declined.
5. After it is live, update the Cloud Hermes paragraph in `global-rules.md` and regenerate, following
   README "Changing a rule", then refresh the manifest.
