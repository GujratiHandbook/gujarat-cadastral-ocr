---
name: kaggle-t4-ops
description: >
  Complete verified operating map of Kaggle Notebook Editor (/edit) and headless kagglesdk
  controller (`scripts/kaggle_smart_ctl.py`). Use whenever pushing, debugging, starting,
  monitoring, or pulling T4 GPU training runs on Track A (Kaggle default runner).
---

# Kaggle T4 Operations Runbook (UI + Headless)

## 1. Key Truths Learned Live (Do Not Re-Discover)
- **Batch push vs Interactive Draft Session:**
  - `kernels_push` (`SAVE_AND_RUN_ALL`) runs in Kaggle's batch queue and can sit `QUEUED` or cancel (`Exit code: 137`) during peak hours.
  - Clicking **`Start Session`** in the Editor (`/edit`) provisions a live **`GPU T4 x2`** Draft Session (`12h` max, `2 × 15 GiB VRAM`, `30 GiB RAM`, `57.6 GiB Disk`) immediately.
- **Stale status trap:** Version History can display `Starting...` even after a version is already **`CANCEL_ACKNOWLEDGED` (exit 137)**. Always verify BOTH **`View Active Events`** (bottom-left) AND Viewer **`/log`** — never trust Version History alone.
- **Quota billing trap:** Interactive Draft Sessions bill directly into `gpuQuota.timeUsed` in real time while **`timeReserved` stays `0s`**. Always stop idle Draft Sessions (`Stop session` power icon) when done.
- **Dataset nesting trap:** Kaggle auto-extracts uploaded zips into a subfolder (`loop_a_gold_pack/loop_a_train_samples.jsonl`). Always locate files with `Path("/kaggle/input").rglob(...)` AND verify `(cand / "train_images").is_dir()`.
- **Output size trap:** `/kaggle/working` has a `19.5 GiB` cap and thousands of files trigger Kaggle API `429` during download. Always clone external repos (`guj_char_ds`) into **`/tmp/`**, NOT `/kaggle/working`, and pull outputs as one zip (`download_kernel_output_zip`).
- **TRL version trap:** `unsloth-zoo 2026.12.14` requires **`trl>=0.18.2,!=0.19.0,<=1.20.0`** (unpinned installs `trl 1.21.0` and fails dependency checks). NEVER pin `xformers`.

## 2. Kaggle Notebook Editor (`/edit`) Complete UI Map

| Area | Controls | Project Use |
|---|---|---|
| **Top-right session bar** | `Draft Session (Nm)`, green dot, meters (`HDD` `57.6GiB`, `CPU`, `RAM` `30GiB`, `GPU0` `15GiB`, `GPU1` `15GiB`), `Stop session`, `Factory reset`, `More` (`Restart & Clear`, `Restart & Run All`, `Interrupt`, `View Session Metrics`) | Check live GPU VRAM/util; kill idle sessions to save 30h/wk quota |
| **Right sidebar → Input** | `+ Add Input`, `Upload`, `DATASETS` (`Copy file path`, `Pin to version`, `Check for updates`, `Remove`) | Confirm `Talati Loop A Gold Pack` is attached and readable |
| **Right sidebar → Output** | `/kaggle/working` (`19.5 GiB`), `Refresh directory contents` | Confirm `talati_qwen25vl_4bit_lora_loop_a.zip` appears before download |
| **Right sidebar → Session options** | `Accelerator` (`None`, `GPU T4 x2`, `TPU v5e-8`), `Quota`, `Persistence` (`No persistence`, `Variables and Files`, `Variables only`, `Files only`), `Environment` (`Pin to original` vs `Always use latest`), `Internet` | Keep `GPU T4 x2`, `Internet on`, and `Pin to original environment` |
| **Right sidebar → Schedule** | `Trigger` (`Frequency`, `Data updates once daily`) | Optional off-peak runs |
| **Bottom-left rail** | `1 View Active Events` (`Edit`, `Stop Session`) | Ground truth for live GPU sessions |
| **Bottom bar** | `Open console` (terminal), `Open command palette` | Live `nvidia-smi`, `ls /kaggle/input`, `tail` logs |
| **Top menus** | `File` (`Editor Type: Notebook/Script`, `Save Version`, `Link to Colab`, `Link to GitHub`), `Run` (`Run all`, `Run selected`, `Factory reset`, `Stop session`), `Settings` (`Internet`, `Accelerator`, `Environment`), `Add-ons` (`Secrets`, `GCS`, `Install Dependencies`) | Use `Run All` inside warm Draft Session; use `Quick Save` when saving code without running batch queue |

## 3. Smart Headless Commands (`scripts/kaggle_smart_ctl.py`)

```powershell
.venv\Scripts\python.exe scripts\kaggle_smart_ctl.py doctor          # Full audit: quota, remote metadata, source checks, dataset files
.venv\Scripts\python.exe scripts\kaggle_smart_ctl.py build           # Build .ipynb with metadata.kaggle + TRL pin + rglob
.venv\Scripts\python.exe scripts\kaggle_smart_ctl.py push --kernel-only --quick-save   # Upload code safely without batch queue
.venv\Scripts\python.exe scripts\kaggle_smart_ctl.py push --kernel-only                # Batch Save & Run All + round-trip verify
.venv\Scripts\python.exe scripts\kaggle_smart_ctl.py start-session   # Test interactive T4 session via API
.venv\Scripts\python.exe scripts\kaggle_smart_ctl.py status          # Status + quota + output files + log tail
.venv\Scripts\python.exe scripts\kaggle_smart_ctl.py pull            # Single-zip output download + CRC test
```

## 4. Decision Flow When Training Needs T4
1. Run `kaggle_smart_ctl.py doctor` first (check quota, dataset `0` missing, remote `has_rglob` + `has_trl_pin`).
2. Try **Track A headless** (`push --kernel-only`) during off-peak hours.
3. If batch run stays `QUEUED` (`timeReserved: 0s`) or cancels (`Exit code: 137`), push with `--quick-save` and run inside an **interactive Editor Draft Session** (`Start Session` → `Run All` → verify logs → download zip → **`Stop session`**!).
4. Backup only: **Track B** (`scripts/colab_cdp_bridge.py` on port `9223`).
