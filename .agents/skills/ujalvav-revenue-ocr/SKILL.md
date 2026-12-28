---
name: ujalvav-revenue-ocr
description: >-
  Use this skill when inspecting, extracting, repairing, rebuilding PDFs, or
  auditing the 48 Gujarati land-revenue documents (7/12, 8-A, Form-6 Mutation,
  Varsai, Canal Kapaat, Grass Card, Promulgation) in ujalvav-savani.
---

# ujalvav-revenue-ocr

Token-saving runbook for Phase-1 Direct Vision extraction and Phase-2 ledger preparation without calling external free Vision APIs.

## Reference Guide (Read On Demand Only)
- Full Gujarati `doc_kind` schemas, 14-col Form-12 layout, Form-6 4-column forensic layout, and locked `HUMAN-VERIFIED` / `CROSS_CONFIRMED` Phase-2 notes: [DOMAIN_RULES.md](./references/DOMAIN_RULES.md)

## Per-Batch Workflow (3–5 Docs Max per Turn)

1. **Check Next Wave:** Read `MEMORY_STATE.json` to pick the next 3–5 pending `doc_id`s from `wave_1` -> `wave_4`.
2. **Generate Compact Optical Crops (0 API tokens):**
   ```powershell
   .\.venv\Scripts\python.exe scripts\prep_vision_packet.py <doc_id_1> <doc_id_2> ...
   ```
   This uses `tools/optical_stage0.py` (`strip_browser_chrome_v11`, `probe_image_quality`, `apply_adaptive_enhancement`, `detect_table_grid_geometry`) to create `vision_packets/<doc_id>/clean.jpg` plus top/body/right-col crops (and CLAHE date strip if faded).
3. **Read Visually & Write Verified JSON:**
   - Read the compact `vision_packets/<doc_id>/` images with `read_file` (`MediaResolution="high"` only where handwriting is dense).
   - Write complete V11 schema JSON to `extracted_json/<doc_id>.json` (`_meta.provider = "antigravity-direct-vision"`), obeying type-specific rules in `DOMAIN_RULES.md`.
   - For locked human docs (`1981 Canal p1`, `IMG_4991`, `IMG_4992`, `IMG_5003`), merge carefully and preserve all `HUMAN-VERIFIED` rows + `human_notes`.
4. **Rebuild PDF + Run Algomatrix Math + Update SQLite (0 API calls):**
   ```powershell
   .\.venv\Scripts\python.exe tools\guj_doc_rebuilder.py raw_pages\<doc_id>.jpg rebuilt_pdfs\<doc_id> `
     --project ujalvav-savani --doc-id <doc_id> --year <YYYY> `
     --from-json extracted_json\<doc_id>.json `
     --algomatrix --replay-archive --skip-visual-qa --skip-review-xlsx --pii-policy allow
   Copy-Item rebuilt_pdfs\<doc_id>.json extracted_json\<doc_id>.json -Force
   ```
5. **Visually Verify Rebuilt Page & Refresh Corpus Telemetry:**
   - Inspect `rebuilt_pdfs\<doc_id>.jpg` (ensure 0 tofu glyphs, 0 ruler placeholders `1..14`, no `FORM6` table leak on `8-A`, and accurate sums).
   - Refresh reports & state:
     ```powershell
     .\.venv\Scripts\python.exe scripts\corpus_health_check.py .
     .\.venv\Scripts\python.exe scripts\fidelity_eval.py . --out reports\PAGE_FIDELITY_V11.md
     ```
   - Update `MEMORY_STATE.json` (`status: "VERIFIED"`, `fidelity`, `year`, `notes`).
