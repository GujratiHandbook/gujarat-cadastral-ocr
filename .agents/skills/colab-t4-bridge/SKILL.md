---
name: colab-t4-bridge
description: >-
  Use this skill whenever connecting to Google Colab T4 GPU, fixing Colab Python
  3.13 / Unsloth / VRAM errors, mounting Google Drive for persistent LoRA
  weights, or calling a live Colab FastAPI tunnel from the local PC.
---

# colab-t4-bridge

Zero-repeat-error runbook for Google Colab Free T4 (`15360 MiB`, Python `3.13`, CUDA `13.0`).

## Known Verified Facts (Do Not Re-Discover)
- **Local PC:** `Intel UHD Graphics 620` (CPU-only, no CUDA).
- **Colab Runtime:** `Tesla T4` (`15360 MiB`), **Python `3.13`**, **CUDA `13.0`**. No native BF16 tensor cores — always use `load_in_4bit=True` + `fp16=True` (never BF16 full models like Chandra-2 10.6 GB, which OOM).
- **Chrome Debugging:** Requires Chrome open + `chrome://inspect/#remote-debugging` ON (`127.0.0.1:9222`).
- **Upload Guard:** Protected auth pages block automated `.ipynb`/`.zip` upload — ask user to drag-drop `.ipynb` & `.zip` once in the open tab, then automate cell runs.

## Verified Install Line (Python 3.13 + CUDA 13.0)
NEVER pin `xformers==0.0.29.post3` (fails wheel build on Python 3.13). Always run:
```python
!nvidia-smi
!pip install -q unsloth unsloth_zoo bitsandbytes accelerate peft trl
```

## Error Auto-Fix Table
| Error | Root Cause | Immediate Fix |
|---|---|---|
| `Failed to build 'xformers'` | Pinned old `xformers` on Py 3.13 | Drop `xformers` pin; install `unsloth unsloth_zoo bitsandbytes accelerate peft trl` |
| `Please install unsloth_zoo` | Prior pip line aborted | Run `!pip install -q unsloth_zoo` then restart runtime if needed |
| `CUDA out of memory` | BF16 weights or large image batch | Use `load_in_4bit=True`, `per_device_train_batch_size=1`, `max_seq_length=1024`, `fp16=True` |
| `files.upload()` hangs | Headless/automated run | Check `os.path.exists('colab_talati_training_pack.zip')` before calling `files.upload()` |

## Fast Custom API Mode (Skip Browser Clicks!)
Instead of using browser clicks for every inference call:
1. Run [colab_fastapi_server_cell.py](../../../colab_talati_lora/colab_fastapi_server_cell.py) in one Colab cell after LoRA loads — starts FastAPI (`GET /health`, `POST /infer`) + free `cloudflared` tunnel URL.
2. Call it directly from local PC Python with zero browser tokens:
   ```powershell
   .\.venv\Scripts\python.exe scripts\colab_api_client.py https://<tunnel-url> health
   .\.venv\Scripts\python.exe scripts\colab_api_client.py https://<tunnel-url> infer <crop.jpg> --era 1971
   ```
3. Mount Google Drive (`/content/drive/MyDrive/ujalvav-savani/`) when saving trained LoRA weights so session disconnects never lose training progress.
