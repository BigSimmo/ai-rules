---
name: colab-operator
description: "Auto-offload heavy Python/GPU/ML/OCR/stats jobs to Colab."
metadata:
  owner: ai-rules
  version: "2.3.3"
  last-verified: "2027-01-01 claude: confidential and flagged library pages stay off Drive; false-alarm release covers the reviewed text only"
---

# Skill: Autonomous Colab Session Operator

> [!CAUTION]
> **Clinical & Colab library boundary (Josh, 23 Dec 2026 18:02 AWST, narrows `#40`; Cloud GPU activation updated 30 Dec 2026 22:31 AWST):** **Any clinical library document (`BUCKET_1`, `BUCKET_2`, `BUCKET_3`)** may go to Josh's own **prepaid consumer Google Colab Pro+ account** with **no per-run yes** (open datasets, synthetic data, Python stats/charts, and ML/GPU prototyping included), except one that **clearly names a patient**: a labelled UMRN, MRN or URN beside a person's name, or an unlabelled UMRN-style number directly beside a name in a `Patient:` or `Name:` line. Unknown `phi_flags`, a number with no name nearby, a staff or author name, a name more than a line away, or a template example number never holds a document back. Finish the job, then list held documents once for Josh by title and library ID with a short reason. His "false alarm" releases that document from then on (release list on his PC beside the library, never in a repo), only for the reviewed text: if the text changes, screen it again before it goes to Colab. This permission is for Colab only. `BUCKET_3` pages and any with `phi_flags` other than 0 stay off Google Drive, as do held documents, so never export them, or a notebook or result that contains them, there. Clean `B1` and `B2` output may be saved as usual. **Paid Google Cloud GPUs (`Cloud Run G4/L4`, `Colab Enterprise L4`) and expensive cloud environments are deactivated/locked off by default (`gcp-cloud-blocked.json`) and ALWAYS require Josh's express permission in his current chat before activating or unblocking** (even if GCP credit remains or Colab Pro+ has no GPU; when expressly approved, only `colab_privacy_guard`-clean non-patient `B1+B2+B3` pages, not original PDFs, with ephemeral GCS wiped immediately and within the existing US$125 total GCP cap for clinical-library work). The cloud MCP route `/colab/mcp` and Cloudflare R2 cloud serving remain `BUCKET_1`/`B1+B2` clean only. **Raw WA Health patient emails (`Outlook` mail) and secrets/credentials (`D:\secrets`, API keys, DPAPI tokens) stay 100% offline on Josh's Windows PC.** Never change the library's own text on disk.

## When to Auto-Delegate to Colab (Zero User Input)
Delegate **automatically without asking Josh first** whenever a task involves non-patient/public/synthetic data or any clinical library document (`B1+B2+B3`, Josh 23 Dec 2026) AND fits any of:
1. **GPU/TPU workloads:** All GPU workloads run on Google Colab GPUs — never Josh's local laptop RTX 3050 Ti (force CPU-only for local serving/evals/tests). Offload PyTorch/CUDA, Transformers, embeddings/rerankers, Whisper, OCR/VLM vision models, fine-tuning, or neural inference.
2. **Heavy CPU Python (>30–60s locally):** large Monte Carlo / bootstrap simulations, scikit-learn / statsmodels / Bayesian MCMC / meta-analysis pipelines, batch PDF/image/CSV transforms, or >50 MB datasets.
3. **Linux ML dependencies:** packages that install/run cleaner in Colab Linux/CUDA than Windows.

For every job, check whether a Colab GPU would help, and use it without asking when no other job is using it (Josh, 2 Jan 2027; global rules §1). Take the largest GPU that suits the job, queue useful jobs one after another, and turn it off when nothing is queued. Use only credits already on his account, and only data the boundary above allows; other private data still needs his yes. Ask him first, with the price, if none remain or a job would use a very large share of them. Tell Josh in a line that it is going to Colab. For the jobs above, including any clinical library document (patient-named ones are held and listed, as above), do **not** ask Josh "Should I run this on Colab?" or open interactive browser login/connect popups. Just run it headlessly, verify the result, clean up the VM, and report the outcome.

## Route Selection (One Primary, One Fallback)
1. **Primary for Local Agents (`colab-headless` MCP -> `http://127.0.0.1:8749/mcp`, Codex hub `:8746/colab-headless`):**
   - Tools: `colab_status` (balance/sessions, zero cost), `colab_run_script` (**default — ephemeral VM with automatic teardown**), `colab_session_start`, `colab_session_provision_browser`, `colab_session_exec`, `colab_session_install`, `colab_session_upload`, `colab_session_download`, `colab_session_ls`, `colab_session_stop`.
   - Zero browser popups, zero human clicks, automatic Windows-to-WSL path translation, SQLite WAL atomic lease caps (`leases.db`), isolated per-session `--config` files, and unified `colab_privacy_guard.py` (`store_send` tier).
2. **Async Cloud Route (Cloudflare Access `/colab/mcp` -> `http://127.0.0.1:8749`):**
   - Cloud callers use `colab_job_submit`, `colab_job_status`, `colab_job_cancel` (plus `colab_status`) with their cloud-scoped DPAPI auth token.
   - Cloud callers are strictly restricted to inline code, bounded base64 payloads, and allowlisted `BUCKET_1_PUBLIC_LITERATURE_COLAB_OK` (`phi_flags == 0`) refs — local PC paths, `drive.mount()`, and personal Drive paths are hard-refused.
3. **Fallback & SSH Route (`colab` CLI -> WSL2):**
   - Windows CLI: `colab` (`C:\Users\joshs\AppData\Local\hermes\bin\colab.cmd` -> `colab-win.py`), pre-authenticated to `examinedlearning@gmail.com`.
   - Automatically translates Windows drive paths (`C:\...`, `D:\...`) to `/mnt/<drive>/...`.
   - **Cloud Hermes / OpenClaw Cloud (if HTTP hub unavailable):** invoke over Tailscale SSH via `pc 'colab ...'`.
4. **Interactive Browser Notebook Editing ONLY (`colab-mcp` MCP):**
   - `colab-mcp` is disabled across headless/local configs by default. Use `open_colab_browser_connection` **only** when Josh explicitly asks to edit a notebook interactively in his browser — never for autonomous background jobs.
5. **Syncing Notebooks & Exports to Primary AI Storage (`gdrive` CLI -> `josh@stoicable.com`):**
   - Under `AI-Agent-Storage` (`1zPC7wt0BMqbJRE-SekxEaxUrNMnS_ckq`, shared `writer` with `examinedlearning@gmail.com`):
     - `Colab-Notebooks`: `1YqFt1njNzu9tvDI9EeMyLKbZ_cKEA0mk` (upload `.ipynb` with `--mime-type "application/vnd.google.colaboratory"`)
     - `Research-Exports`: `1gjYU9KXAls5dNMWgE2ENeyLwGsmC_sDr`
     - `Agent-Artifacts`: `18W7Y9Yic7ABL1eLZHYr11LuU1GG0Bxu1`
   - Bulky datasets / GGUF models / native `drive.mount()`: use `examinedlearning@gmail.com` (`1NkQRZMaNstGn7fkrolecpqp0IGy9kqLf`) with `AGY_ACCOUNT=examinedlearning@gmail.com`.
6. **Paid Cloud GPUs (`cloud-gpu` skill — OFF by default, express permission required):**
   - **Never auto-overflow to paid Cloud GPUs or expensive cloud environments** when consumer Colab Pro+ has no GPU or hits capacity (Josh, 30 Dec 2026 22:31 AWST; `gcp-cloud-blocked.json` fail-closed lock). Wait for consumer Colab capacity or ask Josh with the estimated cost and wait for his express permission in the current chat before activating or unblocking `cloud-gpu` — every time, even if GCP credit remains. Only after Josh expressly approves a Cloud GPU run in chat, queue the first GPU job on usual consumer Colab Pro+ first before routing approved overflow to `cloud-gpu`.

## Hardware Tier Selection & Quotas (Maximal-GPU Largest-to-Smallest Cascade)
- **GPU cascade order (MANDATORY, Josh 28 Dec 2026 21:08 & 21:44 AWST, supersedes 21:10 G4-first PR #962):** Always request the largest/strongest GPU first and step down only on per-type cap (`2`) or capacity refusal/timeout:
  **`H100 -> G4 -> A100 -> L4 -> T4`**
  - `H100` (80 GB VRAM): primary default GPU tier (`auto` starts here).
  - `G4` (RTX PRO 6000, 96 GB VRAM) / `A100` (40/80 GB VRAM): next largest tiers when `H100` hits cap (`2`) or HTTP 412/429/503.
  - `L4` (24 GB VRAM) / `T4` (16 GB VRAM): fallback GPU tiers only when `H100 -> G4 -> A100` are unavailable/at cap.
  - **No silent CPU fallback:** Never silently fall back to `"none"` (CPU) when a GPU is requested unless `allow_cpu_fallback=True` is explicitly passed.
  - `none` (CPU): only for explicitly CPU-intended lightweight Python scripts.
- **Maximal-GPU playbook (do everything within rules to get maximal GPUs):**
  - Default GPU selection to `H100` / `auto` — never default GPU workloads to `L4` or `T4`.
  - Use strict largest-first allocation (`spread_tiers=False`, the default) so top tiers (`H100`, `G4`, `A100`) fill up to `2` per type before dropping to `L4`/`T4`.
  - Request **High-RAM** (`high_mem=True`) where supported (auto-defaulted for `H100`/`auto` on `colab_session_start` and `colab_session_provision_browser`).
  - On Tunnel API HTTP 412/503 refusals on `H100`/`G4`/`A100`, automatically fall back to the isolated Colab Chrome profile (`colab_session_provision_browser`, port `9225`, never personal Chrome/`:9222`), which cascades `H100 -> G4 -> A100 -> L4 -> T4` through the web UI.
  - Release **your own** idle VMs before requesting top tiers (never stop another agent's live session), mix top tiers (`H100` + `G4` + `A100`) up to 2/type, and make one bounded retry of top tiers after the short cooldown (`45s`) rather than looping submissions (off-peak ~10:00–16:00 AWST and weekends have the best H100 availability in Singapore).
  - If consumer Colab Pro+ has no top-tier GPU, wait and retry rather than auto-launching paid Cloud GPUs — paid Cloud Run `G4`/`L4` and Colab Enterprise stay locked off by default and require Josh's express permission in chat every time before turning on (30 Dec 2026).
- **Account concurrency caps (enforced atomically across all agents):**
  - Max **2 concurrent sessions per GPU type** (at most 2 `H100`, 2 `G4`, 2 `A100`, 2 `L4`, 2 `T4`).
  - Max **5 active assignments total** across all GPU/CPU types and all agents.
  - On per-type cap (`2`) or capacity refusal, atomically release the attempted lease slot and step to the next largest tier in the cascade.
- **Critical gotcha:** never pass an unrecognised GPU string to raw `colab` CLI (it can fall back to `A100`). Valid GPUs: `H100`, `G4`, `A100`, `L4`, `T4`.
- **ONNX Runtime CUDA:** GPU runs auto-inject `nvidia/*/lib` directories into `LD_LIBRARY_PATH` (`inject_cuda_ld_path=True`) to avoid missing `libcublasLt.so.*`.

## Execution Patterns

### Pattern A: Ephemeral One-Shot Job (Preferred — Auto-Cleans VM!)
Use `colab_run_script` (MCP) or `colab run` (CLI). Provisions VM via the atomic lease manager, runs script, captures stdout/stderr/exit code, and releases VM automatically even on error:
```powershell
colab run --gpu H100 script.py arg1 arg2
```
- `[colab] ...` status goes to **stderr**; script output goes to **stdout**.
- Always pass isolated `--config` paths when using raw CLI so parallel agents never clobber `~/.config/colab-cli/sessions.json`.
- On the PC, redirect output to `D:\Temp\<job>\out.txt`, outside any repo. The VM and its `/content` go when the job ends, so print results; for big outputs print chunked lines such as JSONL. Move the results where they belong, then delete the scratch folder.
- `--timeout` is seconds without output (default 30). Raise it for slow installs or model loads.
- Prove the GPU really ran: print `nvidia-smi` and `torch.cuda.is_available()` from the script.

### Pattern B: Persistent Session (Multi-Step Upload -> Run -> Download -> Stop)
Use only when keeping packages/datasets/kernel state warm across steps:
1. Provision: `colab_session_start(session="job1", gpu="H100")` or `colab new -s job1 --gpu H100`
2. Install / Upload / Execute / Download (`colab_session_install`, `colab_session_upload`, `colab_session_exec`, `colab_session_download`)
3. **MANDATORY STOP + VERIFY:** `colab_session_stop(session="job1")` (or `colab stop -s job1`) AND check `colab_status` / `colab usage` confirms your session is gone and **`Active assignments`** is back to what it was before you started. Leave other agents' sessions running.

### Gotchas (seen 21 Dec 2026)
- With the PC wrapper `colab.cmd`, `new -s <name>` followed by `exec` or `download` can fail with "Session not found", and it refuses your own `--config` file because that JSON holds a session token. Use the MCP tools for multi-step jobs. Never paste or log that file.
- Check `colab_status` or `colab usage` first. While another agent's GPU batch is live, every tier can refuse a second run. That is capacity, not a fault: wait, then retry.
- A stopped session can stay listed for about a minute. Wait 60 seconds and recheck before calling it a leak or starting again.
- Stop a session you made by hand by its name, or by the `gpu-...` id that `colab sessions` shows.

### Never Run Interactively From an Agent
Never invoke bare `colab repl`, bare `colab ssh` (without `-- <cmd>`), `colab auth`, or `colab drivemount` from an agent shell — they require a TTY and hang or leak VMs.

## Recovery
### One expired reservation, no runtime (PC Hermes)
1. Hold new submissions for the affected workflow and make sure no launch is in flight before preview/apply. The lease lock protects the ledger, not a provider request already sent. Do not use bulk cleanup or runtime stop for this case.
2. Run `wsl.exe -d Ubuntu --exec python3 -B /mnt/c/Users/joshs/.agents/skills/colab-operator/scripts/lease_cleanup.py <reservation>` via `terminal`. Preview changes nothing. For `eligible`, ask Josh once in the main chat for approval of the exact reservation and task, unless already expressly approved and still in scope. A fingerprint is not approval. If a PC guard still refuses or times out, report that specific blocker; do not route around it or ask Josh to forward a message.
3. With approval and the existing guard checks satisfied, run the same command with `--apply <preview fingerprint>`. It rechecks identity, expiry, missing session configs and zero provider assignments/sessions under the existing lock before removing one entry. Require `removed`, then recheck `colab_status`. A changed fingerprint, busy lock or unclear inventory means stop and reconcile, not bulk cleanup. Do not create a real lease to test this; run `scripts/test_lease_cleanup.py` through WSL for fixture verification.
4. Send one verified receipt to Cloud Hermes through `dispatch-cloud.ps1 -From hermes-local` with a stable idempotency key per cleanup. Include the task, lease, point-in-time inventory and whether launch is authorised separately. Record its run ID, allow a bounded wait for acknowledgement, and don't resend an admitted run. Paperclip writes require valid run context; don't retry a refusal through another identity. Report cleanup, handoff and workload launch as separate outcomes.
5. If a GPU is rejected for capacity, distinguish that from cleanup failure. Record which jobs were rejected and which ran; do not loop submissions or assume leftover reservations are safe to remove. Use the same exact check and approval path if cleanup is needed.
- If a VM expires or returns 401/404 mid-session, run `colab_status` (or `/reap` on `:8749`) to prune stale state and recreate cleanly.
- If a kernel hangs, `colab restart-kernel -s <name>`, or stop and recreate.
- If `wsl.exe` hits transient resource pressure locally, retry once cleanly or stop your own idle sessions by name (`colab_session_stop(session="<name>")`). Never use `stop_all` or stop a session you did not start: other agents share the account.
