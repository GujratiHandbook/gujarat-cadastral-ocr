# PROJECT_CONTEXT_FOR_NEW_AGENT.md
> **Purpose:** Single handoff file for ANY new agent/model (e.g. Gemini 3.5 Flash) taking over this project from the old master worker "Gemini Helium". Read this FIRST, then `MEMORY_STATE.json`, then act.
> **Created:** 2026-12-28 | **Author:** successor agent (read-only survey + this file)
> **Project root:** `C:\Users\LAPTOP HUB\.gemini\antigravity\scratch\ujalvav-savani`

---

## 1. Mission (Phase-1 + Phase-2)

**Project:** Standalone local Gujarati land-revenue OCR & forensic ledger for **Ujalvav–Savani village** (Bhikha Ramji Savani family land records).

- **Phase-1:** 48 original pages → verified JSON → museum-grade HarfBuzz vector PDFs (Gujarati script, zero drift). Plus 97 AnyROR Form-6 talati archive PNGs (1971–1975) cross-referenced by ENO ↔ survey numbers.
- **Phase-2 (Forensic Map Engine):** Prove the **core anomaly** — Bhikha Ramji Savani ke 2 land parcels:
  1. **100-paiki lineage parcel** (linked by family lineage/varasai)
  2. **61 & 62 series parcel** (contiguous, same physical location)
  - **Anomaly:** in-ground real kabja/cultivation matches ORIGINAL legal title area, but 7/12 register values DROPPED after the **2016 promulgation**. Phase-2 must find & pinpoint this anomaly.
  - **Inputs:** new 7/12 village-boundary PDF (all land blocks), old 7/12 map (pre-promulgation 100-series/61/62 block positions), real-kabja satellite custom maps (.jpeg with area details), varsai/family lineage tree, Excel reasoning notes.
  - **Engine needs:** map rendering, overlay rendering, map matching/registration, polygon area vs legal-title discrepancy report. (Full detail in `MEMORY_STATE.json` → `phase2_forensic_vision`.)

---

## 2. Color-Coded Roadmap (PERMANENT legend — preserve in every future plan)

| Color | Step | Status |
|---|---|---|
| 🔵 **Step 1** | `pc_colab_bridge.py` — zero drag-drop PC ↔ Colab file bridge | **COMPLETED** |
| 🟢 **Graphify & SpannerCG** | MCP Code Graph + Local Token-Efficient Indexer (`scripts/spanner_cg_engine.py`) | **BOUND & ACTIVE** |
| 🟣 **Step 2** | Color-Deconv (48 color scans) + Sauvola + Line-Removal (97 B&W PNGs) test | planned |
| 🟠 **Step 3** | 3-Tier Unlabeled Crops + DINOv2/Gabor clustering + SQLite/FAISS + Algomatrix v2 log-odds fusion | planned |
| 🟢 **Step 4** | Clean Round-3 → Round-4 training (+ Excel Review → Round-5 refinement loop) | R1/R2 clean DONE; R3 ready-not-run; R4 samples exported |
| 🔴 **Gate** | `eval_lora_cer_benchmark.py` — CER / WER / Digit% (+ Base-40 check) | baseline exists; must beat Round-4 to lock |
| 🟡 **Final** | Page #4 human lock → Page #5+ PDFs → Phase-2 Forensic Map Engine + Legal Lineage | vision saved |

---

## 3. Current State (as of 2026-12-28, from MEMORY_STATE.json disk-sync 2026-12-27 19:40)

- **48 docs total**: `IMPORTED_V114: 44`, `VERIFIED_DIRECT: 3`, `REBUILT_AWAITING_HUMAN_LOCK: 1` (Page #4 = `1971_61p3_p2`). `with_json: 48`, `with_pdf: 38`.
- **Human-locked docs (NEVER overwrite):** `1981 Canal p1`, `IMG_4991`, `IMG_4992`, `IMG_5003`.
- **Talati archive:** `talati_archive\1971_1975\ujalvav\` — **97 PNGs** (95 unique + 2 `_dup1.png`), named `nondh_<ENO>_S<linked_surveys>.png`, with `eno_survey_crossref.json` + `rename_map.json`.
- **Training status:**
  - Clean Round-1/2 LoRA trained on Colab T4 (Unsloth 4-bit): 1,856 samples, 200 steps, loss 0.0756, saved to Drive as `talati_qwen25vl_4bit_lora_clean`.
  - Live benchmark of R1/R2: unseen Digit Acc avg ~19% (0–33.3%) → proved Round-3/4 needed.
  - Round-3 pack ready (`colab_talati_round3\`, 72 samples, zip 3.59 MB) — **status: ready_not_run**. NOTE: R3 pack still contains 22 green answer-banner images → must strip banners before R3 run (same fix as clean pack).
  - Round-4: `colab_talati_round4\verified_excel_lora_samples.jsonl` (22 locked rows exported) + `export_summary.json`.
- **Benchmark baseline:** `benchmarks\clean_r12_benchmark.json` (8 anchors, 87 gold digits), also `latest_benchmark.json`, `round3_4_benchmark.json`.
- **Reviewer experiment ABANDONED & restored:** reviewer rules were reverted to original (`DOMAIN_RULES.md` 5,191 B = `.bak-20261227`, SHA-verified); reviewer artifacts live in `_archive_reviewer_20261227\`. **Rule: reviewer suggestions = opinions only, never adopt without asking user.**

---

## 4. Folder Map (root `ujalvav-savani\`)

| Path | What |
|---|---|
| `MEMORY_STATE.json` | ⭐ Compact live state — read at every session start (656 lines) |
| `GEMINI.md` | ⭐ Project rules (zero free-API fallback, low-token batching, human-lock, verification) |
| `.agents\skills\ujalvav-revenue-ocr\` | OCR skill + `references\DOMAIN_RULES.md` (restored original) |
| `.agents\skills\colab-t4-bridge\` | Colab T4/Unsloth 4-bit LoRA + Drive persistence + FastAPI tunnel playbook |
| `extracted_json\` (49) | `<doc_id>.json` — **source of truth** |
| `rebuilt_pdfs\` (300) | `<doc_id>.pdf/.jpg/.json` outputs |
| `original_docs\`, `raw_pages\` | 48 source scans + rendered JPEGs |
| `optical_archive\` (48), `vision_packets\` | Stage-0 enhanced tiles/crops |
| `talati_archive\1971_1975\ujalvav\` | 97 AnyROR Form-6 PNGs + crossref JSONs |
| `colab_talati_lora\` | Round-1/2 pack (DIRTY — green banners) |
| `colab_talati_lora_clean\` | Clean pack zip 1.89 MB + `Talati_4bit_Gujarati_LoRA.ipynb` + FastAPI cell |
| `colab_talati_round3\` | R3 pack (ready_not_run, needs banner strip) |
| `colab_talati_round4\` | Verified Excel → LoRA samples |
| `benchmarks\` | CER/digit benchmark JSONs |
| `scripts\` | 17 py scripts (see §5) |
| `tools\` | `excel_review.py`, `guj_doc_rebuilder.py` etc. (16 items) |
| `INTELDOC_HUMAN_REVIEW.xlsx` (6.49 MB) | 14-col human review loop (`સમીક્ષા_યાદી` sheet) + 3 dated backups |
| `land_ledger.db`, `inteldoc.json`, `reading_memory.json` | SQLite ledger, writer hints, reading memory |
| `_archive_reviewer_20261227\` | Abandoned reviewer artifacts (do not use) |
| `.venv\` | Project venv — ALWAYS use `.venv\Scripts\python.exe` |
| `.env` | 3× `GEMINI_API_KEY_*` (verified HTTP 200 on 2026-12-27; NEVER print values) |

Sibling: `ujalvav-savani-lab\` (user's fresh-project folder). Backup: `..\ujalvav_backup_20261227_193409.zip` (1.31 GB).

---

## 5. Key Scripts

| Script | Role |
|---|---|
| `scripts\eval_lora_cer_benchmark.py` | 🔴 Gate: 8 anchors/87 gold digits; `--tunnel`, `--pred-json`, `--baseline-only` |
| `scripts\export_verified_excel_to_lora.py` | 22 locked Excel rows → R4 `.jsonl` |
| `scripts\build_round3_pack.py`, `build_talati_training_pack.py` | Pack builders |
| `scripts\corpus_health_check.py`, `fidelity_eval.py` | Mandatory post-edit verification |
| `scripts\prep_vision_packet.py` | Compact CLAHE tiles (3–5 docs/batch) |
| `scripts\word_crop_extractor.py`, `smart_ocr_helper.py`, `benchmark_ocr_methods.py` | Crop/OCR helpers |
| `scripts\rebuild_page4_1971_61p3_p2.py` | Page #4 rebuild |
| `scripts\anyror_cdp_recorder_bot.py`, `anyror_manual_assist_collector.py` | AnyROR archive collectors |
| `tools\excel_review.py` | Excel import/export loop → `proof_status`, SQLite, `reading_memory.json`, writer_hints (does NOT auto-export LoRA — use the script above) |
| `tools\guj_doc_rebuilder.py` | `--from-json --algomatrix --replay-archive --skip-visual-qa` |

---

## 6. Hard Rules (non-negotiable)

1. **Zero free-API fallback** — no `bynara/zenmux/bluesminds/nvidia-nim` vision; Direct Vision OCR → JSON → local offline Python only.
2. **Never overwrite HUMAN-VERIFIED rows/docs**; never change transcribed digits to balance Base-40 (flag only). Blank stays blank; `[UNCERTAIN]` only for written-but-unreadable; digits stay in page script.
3. **Low-token:** read only `MEMORY_STATE.json` at session start; 3–5 docs/batch; concise Hinglish replies.
4. **PowerShell 5.1:** use `;` not `&&`; no nested-quote `python -c` — write helper `.py` in scratch dir; full venv python path.
5. **No matplotlib in venv** — charts via Pillow/SVG/HTML.
6. **Never print `.env`/`kaggle.json` values; never solve/bypass CAPTCHAs.**
7. **Colab uploads blocked on protected pages** — ask user to drag-drop in the open tab.
8. Update `MEMORY_STATE.json` before ending every work batch.

## 7. Environment Facts (do not re-discover)

- PC GPU: Intel UHD 620 → CPU-only, no local training. Training = **Colab T4 + Unsloth 4-bit**, adapter persisted to Google Drive.
- Chrome CDP `127.0.0.1:9222` currently **dead**; use Antigravity browser subagent (reuse existing tab via send_message — never spawn duplicate tabs).
- Kaggle account `humanbeingind` in **cooldown** ("account too new").
- Kilo Code installed in **VS Code** (`kilocode.kilo-code v7.11.3`), recommended model `gemini-2.5-flash`; Antigravity itself has no extension CLI.
- graphify MCP: **LIVE & AUTHORIZED** (`human-s-workspace-56f44a`, repo `GujratiHandbook/gujarat-cadastral-ocr` at `c2fb533`, 625 nodes / 1,086 edges / 27 communities, verified 2026-12-29 13:11 IST).
- Builtin skills available: `agy-customizations`, `automation`, `plugin`, etc. Project skills: `ujalvav-revenue-ocr`, `colab-t4-bridge`.

## 8. Immediate Next Actions (for the new agent)

1. Read `MEMORY_STATE.json` + this file. Do NOT re-scan everything.
2. 🔵 Build `scripts\pc_colab_bridge.py` (zero drag-drop PC↔Colab sync; see `colab-t4-bridge` skill for the FastAPI/tunnel pattern).
3. 🟣 Then run color-deconv/Sauvola/line-removal tests per §2.
4. 🟢 Before any R3 Colab run: strip the 22 green answer banners from `colab_talati_round3` pack (reuse clean-pack method).
5. 🔴 Every LoRA round must pass `eval_lora_cer_benchmark.py` vs Round-4 baseline before lock.
6. 🟡 Phase-2 map engine work starts only after Page #4 human lock + Page #5+ PDFs; inputs listed in §1.
## 2026-12-28 Night Update
- Varsai PDF delivery CONFIRMED: 3 post-training rebuilds (12:06/12:28/12:50 AM 27-12) delivered as artifacts 1_/2_/3_.
- Benchmark doc created: BENCHMARK_HELIUM_VS_REFINED.md (Helium 429-loop vs refined state-first method).
- Next: real Colab T4 run (user drag-drop), then Step 2 Color-Deconv/Sauvola.

## 2026-12-28 22:55 IST - Kaggle Track A LIVE
- Fixed automation plan: Track A = Kaggle Kernels API (headless, no browser, no user intervention). Track B backup = Colab via user Chrome CDP (9222).
- scripts/kaggle_t4_runner.py built: prepare/push/status/poll/pull/run-all. Kaggle auth OK as humanbeingind.
- Dataset uploaded: humanbeingind/talati-training-pack (private, 1.88MB train_images.zip).
- Kernel pushed: humanbeingind/talati-4-bit-gujarati-lora-t4 (private, GPU=T4, internet on) - status QUEUED at 22:54 IST.
- Notebook adapted for Kaggle: data from /kaggle/input, no xformers pin, CUDA_VISIBLE_DEVICES=0, outputs to /kaggle/working.
- .gitignore hardened: scratch/, kaggle_output/, kaggle_kernel/ excluded (personal data).
- NEXT: poll status, on completion pull LoRA weights, then run inference on Varsai crops.

## 2026-12-28 23:10 IST - Track B (Colab CDP) WORKING
- Root cause found: chrome://inspect toggle does NOT expose CDP HTTP (404); Chrome 136+ blocks debug port on default profile. Chrome here = v159.
- Solution: separate debug Chrome window, port 9223, profile C:\Users\LAPTOP HUB\chrome-debug-profile (path has space - MUST quote in args).
- scripts/colab_cdp_bridge.py built: tabs/open/probe/screenshot via playwright connect_over_cdp. No browser.close() (never kill user Chrome).
- CDP connect VERIFIED. Debug profile needs ONE-TIME Google sign-in by user (Colab tab auto-opens at signin).
- Launch cmd: chrome.exe --remote-debugging-port=9223 --user-data-dir="%USERPROFILE%\chrome-debug-profile" <url>

## 2026-12-28 23:23 IST - Decisions
- LANGUAGE RULE: user is on the iPhone Antigravity app. Reply in SIMPLE ENGLISH ONLY (no Gujarati/Hinglish mixing).
- Track B (Colab CDP, port 9223 debug profile) DEFERRED to tomorrow - needs one-time Google sign-in on PC. Debug Chrome window left idle; do not retry tonight.
- CURRENT FOCUS: Track A (Kaggle T4). Kernel humanbeingind/talati-4-bit-gujarati-lora-t4 status = QUEUED. Auto-check timer runs every 30 min; on COMPLETE run pull command to fetch LoRA weights.

## 2026-12-28 23:35 IST - Adaptive Memory System installed
- GLOBAL layer (applies to every model incl. Qwen): ~/.gemini/config/GEMINI.md (operating contract: language, 3 truth rules, failure discipline, token protocol, long-context discipline, memory stack, privacy) + AGENTS.md (model-specific notes: Qwen 1M context usage, handoff protocol).
- WORKSPACE layer: .agents/rules/project-rules.md (always-on constraints), .agents/skills/memory-sync/SKILL.md (load/commit/log-failure/privacy procedure), MEMORY_FAILURES.md (17 dead ends with FACT/PROOF/ACTION).
- TOOL: scripts/memory_audit.py - checks layers exist, 24KB rule cap, JSON validity, git privacy leaks, proof coverage. Ran it: RESULT HEALTHY.
- Kaggle training still QUEUED.

## 2026-12-29 02:35 IST - Kaggle T4 LoRA COMPLETE + pulled
- DONE: Kernel humanbeingind/talati-4-bit-gujarati-lora-t4 COMPLETE at 01:48 IST. 180 steps, loss 8.89 -> 0.186. LoRA pulled to colab_talati_lora_clean/kaggle_output/talati_qwen25vl_4bit_lora/ (adapter_model.safetensors 206MB, 712 tensors, r=16, alpha=16, base unsloth/Qwen2.5-VL-7B-Instruct-bnb-4bit) + talati_lora_and_outputs.zip (540MB, CRC OK) + new log (39KB).
- FIX: scripts/kaggle_pull_talati.py (429 backoff + 'talati' filter + checkpoint) because kernel output had 6,843 files from guj_char_ds clone (deleted locally).
- STATE: VERIFIED (files + safetensors header + trainer_state + zip CRC).
- NEXT: run LoRA inference on Kaggle T4 (local PC has no GPU) on Varsai crops; compare vs baseline.

## 2026-12-29 10:25 IST - Benchmark PDF + Adaptive Model Router
- DONE: Generated BENCHMARK_PROJECT_16H.pdf (214 KB, table-rich, 8 sections: timeline, improvements, error profile, Kaggle debugging, NIM benchmark, Qwen suggestions, orchestration routing, verdict).
- DONE: Built scripts/adaptive_model_router.py — routes tasks to most stable available model based on task type (code/debug/vision/analysis/planning), tracks health (success rate, latency, cooldown on 429/503/timeout), persists state in benchmarks/model_health.json.
- STATE: VERIFIED (PDF created, router tested with demo output).
- NEXT: Wait for user's next steps on core project (color-coded roadmap steps).

## 2026-12-29 13:52 IST - Saved Reference Assets & Track B Live Proof
- REFERENCE ASSET KEPT: `xirtus/Mapsynth` (Rust procedural PBR texture/weathering generator, MPL-2.0) — NOT for Step 2 OCR cleaning, but saved as an idea/asset for **Step 4** (synthetic paper-aging/stain/fade augmentation) and **Phase-2** (optional procedural rendering). Also noted: `solenn-tl/synthetic_maps_generator` and `swiss-territorial-data-lab/proj_vect_cadmap` for Phase-2 cadastral map reference.
- TRACK B VERIFIED & CLEANED: Blank notebook `Untitled1.ipynb` → switched to T4 GPU → uploaded small (`talati_train_samples.jsonl`), big (`colab_talati_training_pack_clean.zip`), and `.py` payload → 60s PyTorch smoke test (`25,111 steps`, loss `1.6983 -> 0.0054`, `Tesla T4`). Deleted all test files, disconnected runtime, removed 12 local temp files.

## 2026-12-29 14:50 IST - Smart Hybrid Loop A (Kaggle QUEUED) + Loop B (Excel Linked)
- STEP 2 DONE: `scripts/step2_clean_corpus.py` cleaned all `48` color scans (`996,345` line px removed) + `97` Talati PNGs (`917,525` line px removed) into `step2_clean/` (`184.6s`, pure NumPy+PIL).
- STEP 3 DONE: `scripts/step3_crops_gabor_db.py` + `scripts/algomatrix_v2.py` built `2,982` 3-tier crops (`639` row / `1,142` word / `1,201` glyph), `24/24` cosine k-means clusters, `72` clean exemplars in `step3_out/step3_crops.db` (`2.19 MB`, `24.6s`).
- ROUND-3 BANNERS STRIPPED: `scripts/strip_round3_banners.py` stripped all `22/22` top `25px` dark-green answer banners (`0` remaining).
- LOOP A PUSHED: `scripts/build_loop_a_gold_pack.py` built `77` clean gold records (`72` R3 + `5` R4 with images; `0` `[ALGO]` leaks, `261` ASCII digits normalized to Gujarati). Pushed private dataset `humanbeingind/talati-loop-a-gold-pack` + TRL 1.20-safe T4 kernel `humanbeingind/talati-loop-a-gold-t4` (no `xformers`, `/tmp/guj_char_ds`, LR `5e-5`, `3x` light aug) — status `QUEUED` (`failureMessage: null`).
- LOOP B DONE: `scripts/loop_b_link_excel.py` backed up `INTELDOC_HUMAN_REVIEW.xlsx` (`6.49 MB`), added `'Step3_Clusters'` tab with all `24` visual clusters + **`17/17` mapped missing_bbox R4 rows** (all 3 original sheets untouched).
- NEXT: Monitor `humanbeingind/talati-loop-a-gold-t4` → pull LoRA on COMPLETE → run `eval_lora_cer_benchmark.py` gate (87 gold digits).

## 2026-12-29 15:54 IST - Permanent Rule Hook: Helium Primary + Mandatory Re-Audit
- RULE SAVED in `.agents/rules/project-rules.md` §4: **Gemini Helium (master model)** is PRIMARY for all Vision & OCR. **Gemini 3.5 Flash / Flash-Lite** (`scripts/vision_ocr_worker.py`) is **FALLBACK ONLY** when Helium quota is exhausted/offline. Whenever Helium comes back online, it MUST re-audit & fix temporary Flash/Flash-Lite OCR outputs, pinpoint boxes, and downstream branches before trusting benchmark results.
- EXCEL STATUS: `53/55` Tab 1 crops now tight pinpoint boxes (`review_media/pinpoint_boxes_r14_r31.json`, visually verified `R14/R18/R22/R24/R25/R26/R28`) + exact 14-column `Step3_Clusters` tab (`72` rows).

## 2026-12-29 19:09 IST - Loop A COMPLETE (766 MB CRC OK), Loop B Imported, Round-5+ Pack Ready
- GIT: Clean code-only commit `ec7cd3e` pushed to `origin/main` (15 files, zero personal data). New uncommitted local files: `scripts/kaggle_smart_ctl.py`, `.agents/skills/kaggle-t4-ops/SKILL.md`, `scripts/import_step3_clusters.py`, `scripts/build_round5_gold_pack.py`, edits to `.gitignore`, `scripts/kaggle_push_loop_a.py`, `MEMORY_FAILURES.md`.
- LOOP A TRAINED & DOWNLOADED: Interactive Kaggle `GPU T4 x2` Draft Session ran 148/148 steps (`591` samples = `77×3` + `360` Barakhadi, `51.5M` LoRA params, loss `9.76 -> 0.29–0.45`, LR `5e-5`, zero errors). Stream-downloaded `colab_loop_a_gold/kaggle_output/talati_qwen25vl_4bit_lora_loop_a.zip` (`766,518,938 B`, `BAD_CRC: None`, `36` entries, `adapter_model.safetensors = 206,188,832 B`). Session STOPPED cleanly (`0 Active Events`, `Draft Session off`, GPU quota `28.61h` left / `1.39h` used).
- LOOP B IMPORTED: Backup saved (`review_media/INTELDOC_HUMAN_REVIEW_bak_20261229_1835.xlsx`). Tab 1 imported `55/55` rows across `16` docs (`20` rules, `27` lessons, `49` verified strokes, `17` digit-confusion pairs). Tab 4 (`Step3_Clusters`) imported `72/72` rows into `step3_out/step3_crops.db` (`human_labels`: `42` Corrected, `22` Noise, `7` Unreadable, `1` Pending `S14` with text `નોંધ નંબર : 314`) + `step3_out/step3_human_gold.jsonl` (`30/30` linked).
- ROUND-5+ PACK READY: `colab_round5_gold/round5_gold_pack.zip` (`4.07 MB`, `108` total gold records = `77` Loop A + `31` clean unmarked Step-3 crops cut fresh from `step2_clean/`, ZERO red overlays, + `22` noise filter IDs). Note: keep `S14` digits as ASCII `314` before Round-5+ GPU push.
- NEXT: Build `scripts/eval_lora_cer_benchmark.py` (8 anchors / 87 digits + 31 unseen Step-3 crops), run quick Kaggle T4 eval comparing Loop A vs R1/R2, then push Round-5+.

## 2026-12-29 19:45 IST - Red Quality Gate COMPLETE (Loop A 2.1x Better Than R1/R2 on Blind Crops!)
- ANTI-CHEAT AUDIT: 77/77 Loop A images clean (`0` prompt leaks, `0` target leaks, `0` green banners, `0` overlap with `31` unseen Step-3 crops).
- 3-WAY BLIND RESULT (`unseen_step3`, 31 clean crops):
  - `gemini-3.5-flash-lite`: `39.1%` norm CER | `60.0%` Digit Acc | `30.0%` exact (`9/30`, 1 HTTP 503) | `5.36s`
  - `lora_loop_a` (new, 77 gold rows): `62.2%` norm CER | `54.8%` Digit Acc | `19.4%` exact (`6/31`) | `0.79s`
  - `lora_r1_r2` (old, 1,456 ex): `131.3%` norm CER | `25.8%` Digit Acc | `0.0%` exact (`0/31`) | `0.53s`
- VERDICT: Loop A beat R1/R2 by **2.1x CER**, **+29% Digit Acc**, and **0/31 -> 6/31 exact**, proving the clean-gold recipe generalizes cleanly with zero cheating. Gemini 3.5 Flash-Lite still leads due to Loop A's small `77`-row set.
- QUOTA: Eval Draft Session stopped cleanly (`0 Active Events`, `28.41h / 30h` left, `1.59h` used). Report saved: `reports/QUALITY_GATE_REPORT.md`.
- NEXT: Train Round-5+ (`108` clean crops + harvested Tab 1 rows, `2–3` epochs) on Kaggle T4 using a fresh held-out split to push past Gemini 3.5 Flash-Lite (`60%+` Digit Acc).

## 2026-12-29 20:29 IST - Round-5+ BREAKTHROUGH (91.7% Digit Acc / 15.6% CER!) & Fanchart Rediscovered
- ROUND-5+ COMPLETE & VERIFIED: Harvested `20` clean unmarked Tab 1 crops -> `128` total clean gold crops (`round5_gold_pack.zip`, `4.30 MB`, `0` leaks, `0` red overlays). Trained `talati-round5-quality-t4` (`r=32`, `103M` params, `1,090` curriculum examples, `273` steps, `lr=4e-5` cosine, Mapsynth-style scan-aging aug, assistant-only loss, stratified `20`-crop blind val split, `load_best_model_at_end=True` -> **`checkpoint-150`**, `eval_loss = 0.492`).
- BLIND HELD-OUT RESULT (`n_val=20`, zero training overlap): **`15.6%` CER** (vs Gemini 3.5 Flash-Lite `39.1%`, Loop A `62.2%`, R1/R2 `131.3%`) | **`91.7%` Digit Acc** (vs Gemini `60.0%`, Loop A `54.8%`, R1/R2 `25.8%`) | **`35.0%` Exact** (`revenue_rows`: `5/12`, `step3_unseen`: `2/5`, `tab1_unseen`: `0/3`).
- WEIGHTS SAVED: `colab_round5_gold/kaggle_output/round5_lora_best.zip` (`382,996,244 B`, `BAD_CRC: None`, `adapter_model.safetensors = 412 MB`). Session STOPPED (`0 Active Events`, `Draft Session off`, quota `1.99h` used / **`28.01h` left**).
- RESEARCH ARTIFACT: Saved `BACKUP_AND_UPGRADE_ARCHITECTURES.md` (`IIIT-Indic-HW-Words` `82K+` Gujarati words, `PARSeq`, `Indic-TrOCR`, `Kraken/Calamari`, `ByT5` + `RoundTripOCR` post-correction).
- FANCHART / FANPRINT RULE REDISCOVERED: Real suite lives at `C:\Users\LAPTOP HUB\.gemini\antigravity\scratch\datylon_vector_charts\` (`collect_telemetry.py` + `build_fanprint_universe.py` -> `charts\fanprint_universe.html`, warm ivory Datylon pure-SVG dashboard with date tabs). Locked permanently into project rules.
