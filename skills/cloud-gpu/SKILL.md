---
name: cloud-gpu
description: "On 'start Cloud GPU' / 'use cloud GPU', queue first GPU on usual Colab Pro+ then route extra/overflow jobs to Cloud Run L4 (3 slots) or Colab Enterprise. Also when Colab has no GPU and Google Cloud credit is confirmed."
metadata:
  owner: ai-rules
  version: "1.2.0"
  last-verified: "2026-12-24 claude: credit rule from Josh, 24 Dec 20:26 AWST; pc bridge checked by antigravity"
---

# Cloud GPU (Google Cloud Run L4 + Colab Enterprise)

Use `cloud-gpu` (on Windows `PATH`) whenever Josh says `"start Cloud GPU"`, `"turn cloud GPU on"`, `"use cloud GPU"`, `"run on cloud GPU"`, or `"cloud GPU"`. When consumer Colab Pro+ has no GPU, or will not give any more, use this lane **without** a trigger phrase only if you have just confirmed that the remaining Google Cloud credit covers the run. No credit left, or you cannot confirm it: bring Josh the price and wait for his yes, trigger phrase or not. Ask first too if a job would use lots and lots (Josh, 24 Dec 2026).

## Queue Order (Usual Colab Pro+ First, Then Cloud GPU)
1. **Queue the first GPU job on usual consumer Colab Pro+ first** (`$0` GCP spend): check `colab_status` / `colab usage` (also shown by `cloud-gpu -Mode status`). If no usual Colab Pro+ GPU job is already running or queued, start/queue the **first** job there via `colab-headless` MCP or `colab.cmd` (cascade `L4 -> G4 -> A100 -> H100 -> T4`, see `colab-operator`).
2. **Route any more / overflow jobs to guaranteed Cloud GPU (`cloud-gpu`):** send **any additional concurrent GPU jobs (2nd+)** — or any job refused, 503'd, or full on consumer Colab Pro+ — straight to the guaranteed Cloud GPU lane below.

## Primary Lane: Cloud Run L4 GPUs (Ready Now, $0 Idle)
- **Project / Region / Job:** `gen-lang-client-0689052844` / `asia-southeast1` (Singapore) / `gpu-runner-l4`.
- **Hardware & Quota:** `3` concurrent **NVIDIA L4 (24 GB VRAM)** slots auto-granted (`4 vCPU / 16 GiB RAM`, PyTorch CUDA image, max `30m` default timeout, auto-stops to `$0`).
- **Commands:**
  ```powershell
  # Check usual Colab Pro+ usage, Singapore L4 quota, recent runs, and Colab Enterprise status ($0)
  cloud-gpu -Mode status

  # Quick GPU + PyTorch CUDA check (exits straight back to $0)
  cloud-gpu -Mode test -ReadLogs

  # Run a Python script (<=24 KB inline) on 1-3 parallel L4 slots ($CLOUD_RUN_TASK_INDEX)
  cloud-gpu -Mode py -ScriptPath "<path-to-script.py>" -Tasks 1 -ReadLogs

  # Run a shell command on 1-3 parallel L4 slots
  cloud-gpu -Mode shell -Cmd "<command>" -Tasks 1 -ReadLogs
  ```
- For scripts or datasets larger than `24 KB`, stage them in Google Cloud Storage (or use Colab via `colab-offload`).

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
- While `GPUS_ALL_REGIONS` is `0`, `cloud-gpu -Mode colab-start` exits without creating a VM or spending credits — fall back immediately to Primary Lane Cloud Run L4 (`cloud-gpu -Mode py|shell`).

## Cloud Agents (Hermes Cloud / OpenClaw Cloud)
`cloud-gpu` runs on Josh's Windows PC (`cloud-gpu.cmd`), not on the cloud host itself. When the PC is awake/online, invoke it over the PC SSH bridge (same `pc` helper as `colab-operator`; `/opt/data/bin/pc` if not on `PATH`):
```bash
# Check status ($0; allow ~2 min for Colab + gcloud checks)
pc 'cloud-gpu -Mode status'

# Run a PC-local script on Cloud Run L4 (credit confirmed first, or Josh's yes to the price)
pc 'cloud-gpu -Mode py -ScriptPath "<pc-path>" -Tasks 1 -ReadLogs'
```
- Verified 24 Dec 2026 from Hermes Cloud (`cloudflare` then `tailscale` route order).
- If the PC is offline or the bridge cannot open a route, report that plainly — do not claim a GPU run started or succeeded.

## Hard Rules
- **Never create or start a paid Compute Engine VM.** Use `$0`-idle Cloud Run GPU jobs (or Colab Enterprise templates once quota is approved).
- **Data boundary:** Public, synthetic, or clean non-patient data only (no raw WA Health patient mail, no UMRN+name, no secrets/keys/tokens).
- **Cost & lifecycle:** Draws from Josh's confirmed prepaid/free GCP credits (~US$0.70–$0.95/hr per active L4, `$0` idle; Josh, 24 Dec 20:23–20:37 AWST: use confirmed credit without asking, trigger phrase or not). Ask Josh first with the price only when no credit is left, credit cannot be confirmed, or a job would use lots and lots (`status` is `$0`). Report actual use. Never delete Cloud Run jobs or Colab Enterprise templates without Josh's yes.
