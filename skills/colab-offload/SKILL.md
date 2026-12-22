---
name: colab-offload
description: "Quick start for sending heavy compute (OCR, embeddings, index rebuilds, big batch jobs) to a Colab GPU from Josh's PC with colab.cmd, verified end to end, with output and cleanup rules. Use when a job would be meaningfully faster on a GPU than locally."
metadata:
  owner: ai-rules
  version: "1.0.1"
  last-verified: "2026-12-21 grok-bot: ran colab.cmd run --gpu T4 on Josh's PC (Tesla T4, torch cuda True), session stopped, usage back to 0 active assignments; cascade stepping seen on a refused L4 run"
---

# Skill: Colab offload quick start

Short, tested how-to. Deeper detail (routes, GPU cascade, caps, recovery) lives in
[colab-operator](../colab-operator/SKILL.md). Read that for MCP tools and cloud callers.

## When to use it

Use Colab for heavy compute (OCR, embeddings, index rebuilds, big batch jobs, GPU
models) whenever it is meaningfully faster than running locally. Do not ask first, except for
private library documents (below).

- Without asking, use only verified non-patient, non-confidential or synthetic inputs.
  Never send patient or work-mail content, even masked, to Colab.
- Private library documents (B2 and B3) may be processed here, but each run that uploads
  them needs Josh's yes first (Josh, 22 Dec 2026). Delete the uploaded copies afterwards.
  B3 stays out of cloud sync, and the library's own text is never masked or changed.
- Name + UMRN masking stays on, and the PC wrapper's guards (patient filter, secret
  scan, ESTOP) still run. Never put secrets, keys or tokens in a Colab script.

## The one-shot route (preferred, tested)

`colab.cmd` is `C:\Users\joshs\AppData\Local\hermes\bin\colab.cmd` (on PATH as `colab`).
Run it on the PC (machine-targeted shell for cloud agents).

1. Check nothing else is running (read-only, free). Another agent's batch may be live:
   ```
   colab.cmd sessions
   colab.cmd usage        # note "Active assignments" before you start
   ```
2. Run the script. It rents a GPU VM, runs the script, then stops the VM itself:
   ```
   colab.cmd run --gpu L4 --timeout 120 D:\Temp\<job>\script.py [args] > D:\Temp\<job>\out.txt
   ```
   - Start with `--gpu L4`, the default tier. On a capacity refusal or HTTP 503 the wrapper steps down on its own
     (stronger-first `L4 -> G4 -> A100 -> H100 -> T4`, see colab-operator) and prints `Retrying with cascade tier ...`.
     Add `--no-auto-fallback` only to pin one tier. Valid GPUs: `T4 L4 G4 A100 H100` (never any other string).
     No `--gpu` means CPU.
   - `--timeout` is seconds without output (default 30). Raise it for slow installs or model loads.
   - `[colab] ...` status lines go to stderr. The script's stdout is the result.
3. Verify the GPU really ran: print `nvidia-smi` and `torch.cuda.is_available()` from the script. The 21 Dec 2026 test
   (run with `--gpu T4`) printed `Tesla T4, 15360 MiB` and `cuda_available True`, and the log ended with `Session terminated.`.

## Where outputs go

- `run` returns the script's stdout/stderr to your shell. Redirect it to `D:\Temp\<job>\`
  (a job folder outside any repo), then move the finished results where they belong.
- The VM and its `/content` are deleted when the session stops. Print results, or use the
  MCP route (`colab_session_download`) before stopping. For big outputs write chunked lines
  (for example JSONL) to stdout rather than one huge print.
- Inputs: small files can be embedded in the script. Large inputs or multi-step jobs: use the
  persistent-session MCP tools in colab-operator (Pattern B).

## Known gotchas (seen on 21 Dec 2026)

- `colab.cmd new -s <name>` followed by `exec`/`download` fails with "Session not found": the
  wrapper keeps a private lease config per session. Passing your own `--config` file is refused by the
  guard because that JSON contains a session token. For multi-step jobs use the MCP tools, not raw `new`.
- If you did create a session by hand, stop it by name or endpoint: `colab.cmd stop -s <name-or-endpoint>`
  (the endpoint is the `gpu-...` id shown by `colab.cmd sessions`).
- While another agent's GPU batch is live, a second run can be refused on every tier ("Allocation refused" then 503s). That is
  capacity, not a bug: wait for the other job to finish, then retry. Check `colab.cmd usage` first.
- Colab can take up to about a minute to show a stopped session as released. If `sessions` still lists
  one right after `Session terminated.`, wait 60 s and recheck before calling it a leak. A new run in that
  window may be refused ("Allocation refused (precondition failed)"); wait and retry.
- Never use `stop --all`, and never stop a session you did not start. Other agents share the account.
  Never paste or log session tokens or the config JSON.

## Clean up (always)

1. Prefer `run` (self-cleaning). If it was killed or errored, run `colab.cmd sessions`.
2. Stop only your own leftovers with `colab.cmd stop -s <name-or-endpoint>`.
3. Wait 60 s, then `colab.cmd usage` must show `Active assignments:` back to what it was before you
   started (0 when nobody else is running) and `colab.cmd sessions` must not list yours.
4. Delete your `D:\Temp\<job>\` scratch folder when the results are safely moved.
