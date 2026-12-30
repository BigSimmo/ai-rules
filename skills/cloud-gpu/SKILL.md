---
name: cloud-gpu
description: "On 'start Cloud GPU' / 'use cloud GPU' / 'use Cloud G4', queue first GPU on usual Colab Pro+ then route extra/overflow jobs to Cloud Run L4 or G4 (RTX PRO 6000, 96 GB; 3 slots each) or Colab Enterprise. Also when Colab has no GPU and Google Cloud credit is confirmed."
metadata:
  owner: ai-rules
  version: "1.4.1"
  last-verified: "2026-12-28 antigravity: permit colab_privacy_guard-clean non-patient B1+B2+B3 clinical library pages on private Cloud Run G4/L4 & Colab Enterprise L4 up to US$125 GCP cap (ephemeral GCS wiped per job)"
---

# Cloud GPU (Google Cloud Run L4 & G4 + Colab Enterprise)

Use `cloud-gpu` (on Windows `PATH`) whenever Josh says `"start Cloud GPU"`, `"turn cloud GPU on"`, `"use cloud GPU"`, `"run on cloud GPU"`, `"cloud GPU"`, `"use Cloud G4"`, `"run on Cloud G4"`, `"start Cloud G4"`, or `"use RTX PRO 6000"`. When consumer Colab Pro+ has no GPU, or will not give any more, use this lane **without** a trigger phrase only if you have just confirmed that the remaining Google Cloud credit covers the run. No credit left, or you cannot confirm it: bring Josh the price and wait for his yes, trigger phrase or not. Ask first too if a job would use lots and lots (Josh, 24 Dec 2026).

## Queue Order (Usual Colab Pro+ First, Then Cloud GPU)
1. **Queue the first GPU job on usual consumer Colab Pro+ first** (`$0` GCP spend): check `colab_status` / `colab usage` (also shown by `cloud-gpu -Mode status`). If no usual Colab Pro+ GPU job is already running or queued, start/queue the **first** job there via `colab-headless` MCP or `colab.cmd` (default maximal-GPU cascade `H100 -> G4 -> A100 -> L4 -> T4`, see `colab-operator`). If Josh explicitly asks for **G4 / RTX PRO 6000** or the job needs **>80 GB VRAM**, request `G4` on Colab Pro+ first.
2. **Route any more / overflow jobs to guaranteed Cloud GPU (`cloud-gpu`):** send **any additional concurrent GPU jobs (2nd+)** — or any job refused, 503'd, or full on consumer Colab Pro+ — straight to the guaranteed Cloud GPU lane below. For maximal-GPU jobs, prefer **`-Gpu g4` (`96 GB`, ~US$3.20–$4.00/hr)** ahead of **`l4` (`24 GB`, ~US$0.70–$0.95/hr)** when confirmed GCP credit covers the run (still ask Josh first with the price if no credit is left, credit cannot be confirmed, or the job would use lots and lots); use `l4` for lightweight overflow.

## Primary Lane: Cloud Run GPUs — L4 & G4 / RTX PRO 6000 (Ready Now, $0 Idle)
- **Project / Region:** `gen-lang-client-0689052844` / `asia-southeast1` (Singapore).
- **L4 Job (CLI flag default):** `gpu-runner-l4` — `3` concurrent **NVIDIA L4 (24 GB VRAM)** slots (`4 vCPU / 16 GiB RAM`, PyTorch CUDA image, max `30m` default timeout, auto-stops to `$0`, `~US$0.70–$0.95/hr` active).
- **G4 / RTX PRO 6000 Job (`-Gpu g4`):** `gpu-runner-g4` — `3` concurrent **NVIDIA RTX PRO 6000 Blackwell Server Edition (96 GB VRAM)** slots (`20 vCPU / 80 GiB RAM`, `mirror.gcr.io/vllm/vllm-openai:latest`, max `30m` default timeout, auto-stops to `$0`, `~US$3.20–$4.00/hr` est. active including GPU + 20 vCPU + 80 GiB; Tier 1 baseline `~$3.19/hr`). Aliases: `-Gpu g4`, `-Gpu rtx`, `-Gpu rtx6000`. Live check: `-Mode test` verified `2026-12-28` (`gpu-runner-g4-2f76t`, `RC=0`); `-Mode py`/`-Mode shell` pending first run.
- **Commands:**
  ```powershell
  # Check usual Colab Pro+ usage, Singapore L4 & G4/RTX quotas, recent runs, and Colab Enterprise status ($0)
  cloud-gpu -Mode status

  # Quick GPU + PyTorch CUDA check (exits straight back to $0)
  cloud-gpu -Mode test -ReadLogs          # L4 (24 GB)
  cloud-gpu -Gpu g4 -Mode test -ReadLogs  # G4 / RTX PRO 6000 (96 GB)

  # Run a Python script (<=24 KB inline) on 1-3 parallel L4 or G4 slots ($CLOUD_RUN_TASK_INDEX)
  cloud-gpu -Mode py -ScriptPath "<path-to-script.py>" -Tasks 1 -ReadLogs
  cloud-gpu -Gpu g4 -Mode py -ScriptPath "<path-to-script.py>" -Tasks 1 -ReadLogs

  # Run a shell command on 1-3 parallel L4 or G4 slots
  cloud-gpu -Mode shell -Cmd "<command>" -Tasks 1 -ReadLogs
  cloud-gpu -Gpu g4 -Mode shell -Cmd "<command>" -Tasks 1 -ReadLogs
  ```
- For scripts or datasets larger than `24 KB`, stage them in Google Cloud Storage (or use Colab via `colab-offload`).
- Do **not** touch `libread-rtx` (dedicated job for another workflow); use `gpu-runner-g4` for general on-demand G4 runs.

## Secondary Lane: Colab Enterprise (Stoicable GCP project)
- Pre-built `$0` runtime templates with `30m` idle auto-shutdown:
  - `singapore-l4-colab` (`asia-southeast1`, `g2-standard-4`, `NVIDIA_L4` x1)
  - `sydney-t4-colab` (`australia-southeast1`, `n1-standard-4`, `NVIDIA_TESLA_T4` x1)
- Usable once `GPUS_ALL_REGIONS >= 1` (check via `cloud-gpu -Mode status`):
  ```powershell
  # Start/create a Colab Enterprise runtime (exits safely with guidance if quota is still 0)
  cloud-gpu -Mode colab-start -Template singapore-l4-colab

  # Stop any running Colab Enterprise runtimes (keeps templates intact)
  cloud-gpu -Mode colab-stop
  ```
- While `GPUS_ALL_REGIONS` is `0`, `cloud-gpu -Mode colab-start` exits without creating a VM or spending credits — fall back immediately to Primary Lane Cloud Run (`cloud-gpu -Gpu g4 -Mode py|shell` for maximal-GPU jobs when confirmed credit covers it, or `cloud-gpu -Mode py|shell` for `L4`).

## Cloud Agents (Hermes Cloud / OpenClaw Cloud)
`cloud-gpu` runs on Josh's Windows PC (`cloud-gpu.cmd`), not on the cloud host itself. When the PC is awake/online, invoke it over the PC SSH bridge (same `pc` helper as `colab-operator`; `/opt/data/bin/pc` if not on `PATH`):
```bash
# Check status ($0; allow ~2 min for Colab + gcloud checks)
pc 'cloud-gpu -Mode status'

# Run a PC-local script on Cloud Run L4 or G4 (credit confirmed first, or Josh's yes to the price)
pc 'cloud-gpu -Mode py -ScriptPath "<pc-path>" -Tasks 1 -ReadLogs'
pc 'cloud-gpu -Gpu g4 -Mode py -ScriptPath "<pc-path>" -Tasks 1 -ReadLogs'
```
- Verified 24 Dec 2026 from Hermes Cloud (`cloudflare` then `tailscale` route order) for L4; `-Gpu g4` over the `pc` bridge is pending first run.
- If the PC is offline or the bridge cannot open a route, report that plainly — do not claim a GPU run started or succeeded.

## Hard Rules
- **Never create or start a paid Compute Engine VM.** Use `$0`-idle Cloud Run GPU jobs (or Colab Enterprise templates once quota is approved).
- **Data boundary:** Public, synthetic, or `colab_privacy_guard`-clean non-patient clinical library pages (`BUCKET_1 + BUCKET_2 + BUCKET_3`, `0` clearly patient-named docs, not original PDFs) on Josh's private Cloud Run `G4`/`L4` and `Colab Enterprise L4`, with ephemeral GCS staging wiped immediately after each job (`0` objects remaining). Keep held/off-cloud: patient-name+UMRN (`4` Batch 1 `#183` keys), raw WA Health patient mail, secrets/keys/DPAPI tokens, card/bank/TFN/Medicare/passport hits, original PDFs/live DB/hide files, and keep Cloudflare R2 cloud serving at `B1+B2` clean only.
- **Cost & lifecycle:** Draws from Josh's confirmed prepaid/free GCP credits up to the **`US$125`** total GCP spend cap (`~US$0.70–$0.95/hr` per active L4, `~US$3.20–$4.00/hr` est. per active G4/RTX PRO 6000 including 20 vCPU + 80 GiB RAM, `$0` idle; Josh, 24 Dec 20:23–20:37 & 28 Dec 23:15/23:50 AWST: use confirmed credit within cap without asking, trigger phrase or not). Ask Josh first with the price only when no credit is left, credit cannot be confirmed, the `US$125` cap would be exceeded, or a job would use lots and lots (`status` is `$0`). Report actual use. Never delete Cloud Run jobs or Colab Enterprise templates without Josh's yes.
