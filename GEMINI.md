---
description: Token-efficient workflow & persistence rules for the ujalvav-savani Gujarati land-revenue OCR & forensic ledger project.
---

# ujalvav-savani — Standalone Project Rules

1. **Zero Free-API Fallback:** NEVER re-enable weak external Vision APIs (`bynara`, `zenmux`, `bluesminds`, `nvidia-nim`). All OCR happens via Direct Vision (Antigravity) into `extracted_json/<doc_id>.json`, followed by local offline Python (`--from-json --algomatrix --replay-archive --skip-visual-qa`).
2. **Low-Token Batching:**
   - NEVER dump all 48 pages or long JSONs into one turn.
   - Start every session by reading ONLY `MEMORY_STATE.json` (compact status of Waves 1–4).
   - Process **3–5 `doc_id`s per batch** using compact CLAHE-cleaned tiles from `scripts/prep_vision_packet.py`.
3. **Preserve Human Work (`HUMAN-VERIFIED` Lock):**
   - Docs with locked human edits (`1981 Canal p1`, `IMG_4991`, `IMG_4992`, `IMG_5003`) MUST retain every `HUMAN-VERIFIED` / `HUMAN-PHASE2-PARTIAL` row and Phase-2 note; update ONLY missing fields, headers, years, or broken layout around them.
   - NEVER leave raw `[EYE: ...]` analyst notes inside rendered PDF table cells; keep them in `human_notes`.
4. **Canonical Directories (`ujalvav-savani/` root):**
   - `raw_pages/` (48 rendered JPEGs from `original_docs/`)
   - `extracted_json/` (`<doc_id>.json` — source of truth for health, fidelity, Excel, and PDF rebuild)
   - `rebuilt_pdfs/` (`<doc_id>.pdf`, `.jpg`, `.json`)
   - `vision_packets/` (compact Stage-0 enhanced images/crops per doc)
   - `land_ledger.db`, `inteldoc.json`, `INTELDOC_HUMAN_REVIEW.xlsx`
5. **PC & Colab Known Environment Facts (Do Not Re-Discover):**
   - Local PC GPU: `Intel UHD Graphics 620` (CPU-only; no local CUDA training).
   - Browser automation requires Chrome running with `chrome://inspect/#remote-debugging` ON (`127.0.0.1:9222`).
   - Google Colab file uploads (`.ipynb` / `.zip`) are blocked on protected auth pages — ask the user to drag-drop them directly in the open tab first, then run cells.
6. **Mandatory Verification After Edits:**
   Run via `.venv\Scripts\python.exe`:
   - `tools\guj_doc_rebuilder.py` with `--from-json` + `--algomatrix` + `--replay-archive` + `--skip-visual-qa`
   - `scripts\corpus_health_check.py .`
   - `scripts\fidelity_eval.py . --out reports\PAGE_FIDELITY_V11.md`
   - Update `MEMORY_STATE.json` before ending every work batch.
