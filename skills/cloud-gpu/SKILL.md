---
name: cloud-gpu
description: "Run $0-idle Google Cloud Run L4 GPUs (3 Singapore slots) or Colab Enterprise on 'turn cloud GPU on' / 'use cloud GPU'."
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-23 antigravity: verified gpu-runner-l4 PyTorch CUDA on asia-southeast1 L4 and sync_delivery"
---

# Cloud GPU (Google Cloud Run L4 + Colab Enterprise)

Use `cloud-gpu` (on Windows `PATH`) whenever Josh says `"turn cloud GPU on"`, `"use cloud GPU"`, `"run on cloud GPU"`, or `"cloud GPU"`. When consumer Colab Pro+ slots are denied or full, flag this lane to Josh in a line instead of starting a run.

## Primary Lane: Cloud Run L4 GPUs (Ready Now, $0 Idle)
- **Project / Region / Job:** `gen-lang-client-0689052844` / `asia-southeast1` (Singapore) / `gpu-runner-l4`.
- **Hardware & Quota:** `3` concurrent **NVIDIA L4 (24 GB VRAM)** slots auto-granted (`4 vCPU / 16 GiB RAM`, PyTorch CUDA image, max `30m` default timeout, auto-stops to `$0`).
- **Commands:**
  ```powershell
  # Check live Singapore L4 quota, recent runs, and Stoicable Colab Enterprise status ($0)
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
- Usable once `GPUS_ALL_REGIONS >= 1` (check via `cloud-gpu -Mode status`).

## Hard Rules
- **Never create or start a paid Compute Engine VM.** Use `$0`-idle Cloud Run GPU jobs (or Colab Enterprise templates once quota is approved).
- **Data boundary:** Public, synthetic, or clean non-patient data only (no raw WA Health patient mail, no UMRN+name, no secrets/keys/tokens).
- **Cost & lifecycle:** Draws from Josh's US$100/mo GCP credits (~US$0.70–$0.95/hr per active L4, `$0` idle). Josh's trigger phrase is his yes for that task's runs (at most 3 L4 x 30 min, about US$1.50 a run); without it, start no paid GPU run (`status` is `$0`). Report actual use. Never delete Cloud Run jobs or Colab Enterprise templates without Josh's yes.
