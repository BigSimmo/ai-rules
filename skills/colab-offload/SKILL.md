---
name: colab-offload
description: "Quick start for offloading heavy GPU/OCR/embedding/batch jobs to Colab with colab.cmd, verified & cleaned up."
metadata:
  owner: ai-rules
  version: "1.1.0"
  last-verified: "2026-12-28 antigravity: largest-to-smallest H100->G4->A100->L4->T4 cascade (supersedes PR #962)"
---

# Skill: Colab offload quick start

Short, tested how-to. Deeper detail (routes, GPU cascade, caps, recovery) lives in
[colab-operator](../colab-operator/SKILL.md). Read that for MCP tools and cloud callers.

## When to use it

Use Colab for heavy compute (OCR, embeddings, index rebuilds, big batch jobs, GPU
models) whenever it is meaningfully faster than running locally. Do not ask first (scope below).

- Without asking, you may use non-patient, synthetic, or **any clinical library document (`B1`, `B2`, `B3`)** on Josh's own Google Colab account with **no per-run yes**, except one that clearly names a patient (a labelled UMRN, MRN or URN beside a name, or a UMRN-style number beside a name in a `Patient:` or `Name:` line). Hold those, finish the job, then list them once for Josh by title and library ID. His "false alarm" releases one (release list on his PC) (Josh, 23 Dec 2026 18:02 AWST). Never change the library's own text.
- **Raw WA Health patient emails** and secrets/keys/tokens stay off Colab. Never put secrets, keys or tokens in a Colab script.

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
   colab.cmd run --gpu H100 --timeout 120 D:\Temp\<job>\script.py [args] > D:\Temp\<job>\out.txt
   ```
   - Start with `--gpu H100`, the default maximal-GPU tier. On a capacity refusal or HTTP 503 the wrapper steps down largest-to-smallest on its own
     (`H100 -> G4 -> A100 -> L4 -> T4`, see colab-operator) and prints `Retrying with cascade tier ...`.
     Add `--no-auto-fallback` only to pin one tier. Valid GPUs: `H100 G4 A100 L4 T4` (never any other string).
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
- When Josh says `"start Cloud GPU"` (or `"turn cloud GPU on"` / `"use cloud GPU"`), queue the first GPU job on usual consumer Colab Pro+ first, then send any additional concurrent jobs (2nd+) or capacity-refused/503 overflow to the guaranteed Cloud GPU lane (`cloud-gpu` skill). When Colab has no GPU, or will not give any more, use that lane without a trigger phrase once you have confirmed that Google Cloud credit covers the run. No credit left or none confirmed, or a job that would use lots and lots: bring Josh the price and wait for his yes, trigger phrase or not (Josh, 24 Dec 2026).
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
