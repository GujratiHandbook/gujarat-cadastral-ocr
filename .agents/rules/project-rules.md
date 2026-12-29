---
description: >
  Environment facts and hard constraints for the ujalvav-savani-lab project.
  Always-on. Prevents re-discovery and prevents data leakage.
---

# ujalvav-savani-lab — Operating Rules

## 0. Language
Reply in **simple English only**. No Gujarati or Hinglish, even if the user writes that way.

## 1. Workspace Isolation (highest priority)
- **Original folder** `..\ujalvav-savani` is FROZEN. Never write to it. Read-only reference at most.
- **All work happens in** `ujalvav-savani-lab` (git repo, remote `GujratiHandbook/gujarat-cadastral-ocr`).
- Locked human-verified documents (`1981 Canal p1`, `IMG_4991`, `IMG_4992`, `IMG_5003`) are read-only. Preserve every `HUMAN-VERIFIED` / `HUMAN-PHASE2-PARTIAL` row and Phase-2 note.

## 2. Privacy Firewall
- Public repo contains **code, scripts, and docs only**.
- Never commit: `original_docs/`, `raw_pages/`, `extracted_json/`, `rebuilt_pdfs/`, `vision_packets/`, `optical_archive/`, `talati_archive/`, `review_media/`, `showcase_v114/`, `scratch/`, `kaggle_output/`, `kaggle_kernel/`, `*.db`, `*.xlsx`, `.env`, `vendor_repos/`.
- Before `git push`: verify `git status` shows no data files.

## 3. Training Routes (in priority order)
| Route | Tool | Status |
|---|---|---|
| **A — Kaggle T4** | `scripts/kaggle_t4_runner.py` + `scripts/kaggle_pull_talati.py` | **DEFAULT / PRIMARY.** Headless, no browser, no user action. Kernel `humanbeingind/talati-4-bit-gujarati-lora-t4` (180 steps complete, loss 0.186) |
| **B — Colab T4** | `scripts/colab_cdp_bridge.py` (port 9223) | **BACKUP ONLY.** Workflow: `connect` → `probe` → `run_all` (verify `runtime=CONNECTED` before running cells) |
| Local | — | Impossible (Intel UHD 620, CPU only) |

## 4. OCR Pipeline & Master Vision Fallback Hook
- **PRIMARY Vision & OCR Authority:** **Gemini Helium (master model, Direct Vision)** whenever online with quota.
- **FALLBACK ONLY (`scripts/vision_ocr_worker.py` — Gemini 3.5 Flash / Flash-Lite):** Use **strictly** when Helium quota is exhausted, unavailable, or offline.
- **MANDATORY Re-Audit Hook on Helium Return:** Every time Helium comes back onboard, it MUST audit, cross-check, and (if needed) fix ALL OCR guesses, pinpoint boxes, labels, and downstream branches created temporarily by Gemini 3.5 Flash / Flash-Lite — so temporary fallback work never lowers final benchmark accuracy.
- **Main-line project (`ujalvav-savani`):** Direct Vision only → `extracted_json/<doc_id>.json`. The ban on weak external Vision APIs (bynara, zenmux, bluesminds, nvidia-nim) stays in force here.
- **Lab folder (`ujalvav-savani-lab`):** USER OVERRIDE 2026-12-29 — the ban does NOT apply. Qwen VL via NVIDIA NIM is permitted as a vision worker, but must first pass the fidelity gate (3–5 ground-truth crops compared against known 98–100% rebuilds) before being trusted for new OCR.
- Then local offline: `tools\guj_doc_rebuilder.py --from-json --algomatrix --replay-archive --skip-visual-qa`.
- Batch size: 3–5 documents per batch. Never dump all 48 pages into one turn.

## 5. Mandatory Verification After Any Rebuild
Run with `.venv\Scripts\python.exe`:
1. `tools\guj_doc_rebuilder.py --from-json --algomatrix --replay-archive --skip-visual-qa`
2. `scripts\corpus_health_check.py .`
3. `scripts\fidelity_eval.py . --out reports\PAGE_FIDELITY_V11.md`
4. Update `MEMORY_STATE.json` before ending the batch.

## 6. Memory Stack (update every batch)
- `MEMORY_STATE.json` — machine-readable status
- `PROJECT_CONTEXT_FOR_NEW_AGENT.md` — narrative handoff
- `MEMORY_FAILURES.md` — dead ends, root causes, forbidden retries
- `.agents/rules/` — durable environment facts

## 7. Kaggle Facts (do not re-discover)
- Auth: `~/.kaggle/kaggle.json` present. Account: `humanbeingind`.
- Private dataset: `humanbeingind/talati-training-pack` (1.88 MB, 65 items).
- Private GPU kernel: `humanbeingind/talati-4-bit-gujarati-lora-t4` (T4 enabled, internet on).
- Metadata filenames: `dataset-metadata.json`, `kernel-metadata.json`.
- Status object needs `str()`, not `json.dumps()`.

## 8. Chrome Facts (do not re-discover)
- Main Chrome: version 159.0.8154.113, toggle on port 9222 — **useless for automation** (404).
- Debug Chrome: port **9223**, profile `%USERPROFILE%\chrome-debug-profile`, launched with quoted `--user-data-dir`.
- Browser subagents: permanently unusable (quota-dead routing).

## 9. Roadmap Status
| Step | Item | Status |
|---|---|---|
| 🔵 1 | PC↔Colab bridge (`pc_colab_bridge.py`) | DONE, mock-tested live |
| 🟣 2 | Color-Deconv / Sauvola / Line-Removal | NEXT |
| 🟠 3 | 3-tier crops + DINOv2/Gabor | Pending |
| 🟢 4 | R3→R4 training | Blocked on green-banner strip (22 banners in R3 pack) |
| 🔴 — | CER gate | Pending |
| 🟡 — | Page #4 lock | Pending |

## 10. Permanent Keyword Triggers (`Fanchart` / `Fanprint` & Reading Engine HTML)
- **`"Fanchart"` / `"Fanprint"`:** ALWAYS means the **Datylon warm-editorial pure-SVG PC telemetry / CPU / GPU / RAM / Thermal / Fan-control dashboard** at `C:\Users\LAPTOP HUB\.gemini\antigravity\scratch\datylon_vector_charts\` (`collect_telemetry.py` → `build_fanprint_universe.py` → `charts\fanprint_universe.html`). Capture a fresh telemetry sample and add a new date tab; NEVER substitute a Mermaid OCR diagram.
- **Gujarati Reading Engine HTML reference:** `C:\Users\LAPTOP HUB\.gemini\antigravity\brain\727e2977-439f-462a-ad11-da687cf3c238\reading_engine_tree_guj.html` (plus `datylon_pc_charts.html`, `datylon_airflow_blueprint.html`).