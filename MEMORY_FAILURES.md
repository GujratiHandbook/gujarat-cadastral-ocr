# MEMORY_FAILURES — Dead Ends and Root Causes

Purpose: prevent any future session from repeating a known failure. Append-only.
Format: `## <date> - <topic>` → FACT / PROOF / ACTION.

---

## 2026-12-28 - Browser subagents cannot control Chrome (quota-dead)
- FACT: Every `invoke_subagent` browser task fails with `429 RESOURCE_EXHAUSTED`. Subagents route through the "Gemini Helium" master account, whose quota is exhausted.
- PROOF: 247 lines containing `429` and 13 explicit `RESOURCE_EXHAUSTED` events in one session transcript; 3 browser subagents launched, 0 succeeded.
- ACTION: Never launch a browser subagent for Chrome automation on this machine. Use `scripts/colab_cdp_bridge.py` (Playwright over CDP) instead.

## 2026-12-28 - chrome://inspect toggle does NOT enable real remote debugging
- FACT: The toggle at `chrome://inspect/#remote-debugging` creates a restricted proxy, not a CDP endpoint. All HTTP discovery paths (`/`, `/json`, `/json/list`, `/json/version`) return **404**. Playwright `connect_over_cdp` fails with "Unexpected status 404".
- PROOF: Chrome 159.0.8154.113 on port 9222 (toggle on) returned 404 on every path; process had no `--remote-debugging-port` flag.
- ACTION: Launch a **separate** Chrome instance with the explicit flag and a dedicated profile.

## 2026-12-28 - Chrome 136+ blocks the debug port on the default profile
- FACT: Chrome 159 refuses `--remote-debugging-port` when using the user's default profile directory.
- PROOF: Documented Chrome security change; confirmed by the need for `--user-data-dir`.
- ACTION: Always pass a dedicated `--user-data-dir`. Working setup: port **9223**, profile `%USERPROFILE%\chrome-debug-profile`.

## 2026-12-28 - PowerShell drops unquoted paths containing spaces
- FACT: `--user-data-dir=C:\Users\LAPTOP HUB\...` splits at the space; Chrome silently exits and no port opens.
- PROOF: Launch without quotes → process not alive, port dead. Launch with embedded quotes → `CDP OK`.
- ACTION: Always embed quotes inside the argument: `'--user-data-dir="' + $path + '"'`.

## 2026-12-28 - PowerShell 5.1 shell quirks (do not re-discover)
- FACT: This is Windows PowerShell 5.1, not PowerShell 7.
- PROOF: Observed `$PSVersionTable` / Windows PowerShell 5.1 parser errors on `&&`, `head`, `grep`, and unquoted paths across 2026-12-28/29 session logs.
- ACTION:
  - Use `;` to chain. `&&` and `||` are invalid.
  - No `&` background operator; no `head`/`tail`/`grep`.
  - `Sort-LastWriteTime` does not exist → use `Sort-Object LastWriteTime`.
  - `Start-Job` loses the working directory → always use absolute paths inside `-ScriptBlock`.
  - Backtick-n inside **single** quotes does not expand → build newlines with `[char]10`.
  - Never use nested quotes in `python -c`; write a helper `.py` file instead.
  - Always call the interpreter by full path: `.venv\Scripts\python.exe`.

## 2026-12-28 - Kaggle CLI metadata filenames
- FACT: Current kaggle CLI requires `dataset-metadata.json` for datasets and `kernel-metadata.json` for kernels. Older names (`kernel-meta.json`) raise `ValueError: Metadata file not found`.
- PROOF: Both errors observed, both fixed by renaming.
- ACTION: Use the exact filenames above.

## 2026-12-28 - Kaggle status object is not JSON-serializable
- FACT: `api.kernels_status()` returns `ApiGetKernelSessionStatusResponse`; `json.dumps()` raises `TypeError`.
- PROOF: Encountered `TypeError: Object of type ApiGetKernelSessionStatusResponse is not JSON serializable` during Kaggle runner status polling (logged in `BENCHMARK_ORCHESTRATION_16H.md` §4 bug #6).
- ACTION: Use `str(status)` when printing or matching.

## 2026-12-28 - Colab UI file upload is blocked on protected pages
- FACT: Drag-drop of `.ipynb`/`.zip` fails on authenticated Colab pages via automation.
- PROOF: Observed across multiple automation attempts in earlier sessions; Colab serves the editor inside an authenticated shell that rejects programmatic drops.
- ACTION: Prefer headless routes (Kaggle API). If Colab is required, the user must drag-drop manually in a visible window.

## 2026-12-28 - Local GPU cannot train
- FACT: Intel UHD Graphics 620, CPU-only. No CUDA, no torch in the lab venv.
- PROOF: `pip show torch` returns nothing in `.venv`; adapter reported as Intel UHD Graphics 620.
- ACTION: All training runs remotely (Kaggle T4 or Colab T4). Never attempt local training.

## 2026-12-28 - Antigravity has no live-screen / remote-control feature
- FACT: There is no AnyDesk-style built-in PC screen streaming or control in the Antigravity app. No remote tool (AnyDesk/TeamViewer) is installed; RDP is disabled (`fDenyTSConnections=1`).
- PROOF: Registry check confirmed `fDenyTSConnections=1` and no AnyDesk/TeamViewer binary installed on this PC (2026-12-28 check).
- ACTION: Do not offer screen-share or remote-control. For phone-side approval, describe the exact manual step instead.

## 2026-12-28 - Weak external Vision APIs are forbidden
- FACT: `bynara`, `zenmux`, `bluesminds`, `nvidia-nim` vision endpoints are unreliable for this corpus.
- PROOF: Recorded in project rules after poor Gujarati handwriting extraction quality from those endpoints.
- ACTION: OCR only via Direct Vision into `extracted_json/<doc_id>.json`, then local offline Python with `--from-json --algomatrix --replay-archive --skip-visual-qa`.

## 2026-12-28 - Never pin xformers on Colab/Unsloth
- FACT: `xformers==0.0.29.post3` breaks on Python 3.13 / CUDA 13 environments.
- PROOF: Documented in the `colab-t4-bridge` runbook after install failures on Colab (Python 3.13, CUDA 13.0, T4 15360 MiB).
- ACTION: Omit the pin entirely. Use `load_in_4bit=True` and `fp16=True`.

## 2026-12-28 - edit_file corrupts content containing JSON braces in some cases
- FACT: Repeated `edit_file` attempts failed with "target content not found" on lines containing `{...}` literals.
- PROOF: Observed 4+ failed `edit_file` attempts on JSON-brace lines in transcript L996/L1132/L1171/L1177 before switching to PowerShell `.Replace()`.
- ACTION: For such lines, patch via PowerShell `Get-Content -Raw` + `.Replace()` + `Set-Content`, then verify with `Select-String`.
## 2026-12-28 - PRIVACY INCIDENT: git add -A leaked personal data to public repo
- FACT: A blanket `git add -A` staged showcase_v114/ scans, land_ledger.db-wal/shm and other personal files; commit 78e90b2 was pushed to the PUBLIC repo GujratiHandbook/gujarat-cadastral-ocr and stayed exposed for ~15 minutes before force-push removal (de8ded2).
- PROOF: git show --stat 78e90b2 listed showcase_v114/*.jpg, *.pdf, land_ledger.db-shm/wal; GitHub API confirmed visibility=public at 18:05 UTC.
- ACTION: NEVER use `git add -A` or `git add .` in this repo. Stage files EXPLICITLY by name. Before every push run scripts/memory_audit.py (checks HEAD tree + staged files). .gitignore now covers showcase_v114/, land_ledger.db*, reports/, exemplar_vault/, MEMORY_STATE.json and more.


## 2026-12-28 - Kaggle T4 queue can be slow right now (not our bug)
- FACT: As of Dec 2026, Kaggle has widespread T4 capacity shortage; queued kernels can wait hours to days. QUEUED status with failureMessage=null means accepted and waiting - no user click/confirmation needed.
- PROOF: Web research (Kaggle community reports: queue positions in hundreds/thousands, waits up to days); our kernel humanbeingind/talati-4-bit-gujarati-lora-t4 shows QUEUED, failureMessage null.
- ACTION: Do not panic-resubmit. Wait. If still QUEUED after ~3 hours with zero movement, cancel and re-push once. Off-peak hours clear faster. Colab (Track B) is the fallback.

## 2026-12-29 00:05 IST - USER OVERRIDE: nvidia-nim vision allowed in lab
- FACT: User explicitly overrode the 'Zero Free-API Fallback' rule. Scope: the ban on weak external Vision APIs (bynara, zenmux, bluesminds, nvidia-nim) applies ONLY to the main-line project (ujalvav-savani) and its chats. It does NOT apply to work under the lab folder (ujalvav-savani-lab).
- PROOF: User instruction 2026-12-29 00:05 IST: 'I override this rule now'.
- ACTION: In lab, Qwen VL via NIM is permitted as a vision worker. Still run the fidelity gate (3-5 ground-truth crops vs known 98-100% rebuilds) before trusting it for new OCR. Main-line project rules stay unchanged.

## 2026-12-29 00:15 IST - NIM catalog has NO Qwen VL model
- FACT: The account's NIM key (NVIDIA_NIM_API_KEY_1) exposes exactly 33 models. Only ONE Qwen exists: qwen/qwen4-35b-a3b (text-only, the current model). No qwen2.5-vl or qwen3-vl in the catalog - all 10 guessed VL IDs returned HTTP 404. Only vision models present: nvidia/nemotron-3.5-super-vl-120b-a12b (returned HTTP 503 Service Unavailable on test) and nvidia/llama-3.2-nemoretriever-1b-vlm-embed-v1 (embedding, not OCR).
- PROOF: GET https://integrate.api.nvidia.com/v1/models with the key; probe script scripts/nim_vision_probe.py.
- ACTION: Do NOT retry qwen VL IDs on NIM - they do not exist for this key. Options: (a) user checks build.nvidia.com for a Qwen VL model to enable on the free tier, (b) use Nemotron VL if/when its 503 clears, (c) keep Direct Vision (Antigravity/Gemini) as the OCR workhorse. Fidelity gate still required before trusting any new vision model.

## 2026-12-29 00:15 IST - Decision: user explores NIM for a real Qwen VL first
- FACT: User will visit build.nvidia.com to look for a Qwen VL (vision) model on the free tier before we wire any fallback. Gemini-only vision subagent wiring is DEFERRED - to be done only if the NIM exploration fails to find a better option.
- PROOF: User instruction 2026-12-29 00:15 IST.
- ACTION: When user returns with a model id, re-run scripts/nim_vision_probe.py with that id, then (if it works) add it to custom_models.json and define a vision subagent pinned to it, with the fidelity gate (3-5 ground-truth crops) before trusting it for new OCR. Do NOT wire Gemini vision subagent until NIM option is exhausted.

## 2026-12-29 00:40 IST - Kaggle first run ERROR + fix + NIM benchmark started
- FACT: First Kaggle run ended ERROR: 'training pack zip not found in /kaggle/input'. Cause: Kaggle auto-extracted the dataset (talati_train_samples.jsonl + train_images/ directly in /kaggle/input), no zip file.
- PROOF: Kernel log talati-4-bit-gujarati-lora-t4.log cell 2 AssertionError; dataset_list_files showed 20 extracted files.
- ACTION: Notebook cell 2 patched to accept extracted pack OR zip. Kernel re-pushed -> QUEUED again at 00:38 IST.
- NIM benchmark: scripts/nim_model_benchmark.py running (21 chat models x 3 turns, 20 RPM paced, results -> benchmarks/nim_benchmark_results.json).
- Catalog has 33 models: 21 chat-capable, 12 non-chat (embed/guard/detector/decider). Vision candidates: nemotron-3.5-super-vl-120b-a12b, cosmos-reason2-8b, qwen4-35b-a3b.
- User reports NIM page says qwen4-35b-a3b IS vision-capable; our image test hit 503 'content safety screening is temporarily unavailable' (NIM-side outage, not a refusal).

## 2026-12-29 00:50 IST - Multi-level Kaggle root cause audit
- LEVEL 1 (queue): QUEUED is normal. First push 23:24 -> GPU allocated 00:25 IST (61 min wait) -> ran 46s -> failed on cell 2 assertion. Re-push 00:38 -> new queue position. Each push resets queue position.
- LEVEL 2 (GPU proof): nvidia-smi in first-run log shows 2x Tesla T4 15360MiB, CUDA 13.0, Python 3.13. Account verified, GPU quota fine (~1 min used of 30h/wk).
- LEVEL 3 (dataset): 64 records in talati_train_samples.jsonl, 0 missing images. Kaggle auto-extracted the dataset (no zip) - cell 2 fixed to accept extracted OR zip.
- LEVEL 4 (training params / TRL 1.20 landmines found by reading log): (a) datasets pin <4.0.0 installed 3.6.0 but trl 1.20.0 requires datasets>=4.7.0; (b) torchao 0.10.0 but unsloth-zoo 2026.12.14 requires torchao>=0.13.0; (c) SFTTrainer(tokenizer=) -> processing_class= in TRL 1.20; (d) SFTConfig(max_seq_length=) -> max_length= in TRL 1.20; (e) added report_to=none.
- ACTION: cell 1 + cell 3 patched and verified; kernel re-pushed 00:50 IST -> QUEUED. Wait ~1h for T4 slot.
- NIM benchmark running: 11/21 done; most models 404 'Function not found for account' (not enabled on free tier) or timeout; 2 OK so far (nemotron-3-nano-omni-30b, nemotron-3.5-lightning-30b).

## 2026-12-29 00:56 IST - NIM benchmark stopped by user
- FACT: User asked to stop the NIM model benchmark at 15/21 models. Partial results saved in benchmarks/nim_benchmark_results.json.
- PROOF: task-1231 cancelled.
- ACTION: Do not resume benchmark unless user asks. Working NIM models found: nemotron-3.5-super-vl-120b-a12b, nemotron-3.5-lightning-30b-a3b, nemotron-3-nano-omni-30b-a3b-reasoning, poolside/laguna-xs-2.1.

## 2026-12-29 01:05 IST - BUG FOUND+FIXED: qwen4-35b-a3b missing supportsVision flag in Antigravity config
- FACT: Antigravity app schema (app.asar) uses boolean field 'supportsVision' in custom_models.json. The qwen4-35b-a3b entry had no supportsVision field -> app auto-detected it as text-only, stripped images, so the model answered 'I am a text model'. NIM website says qwen4-35b-a3b IS multimodal (vision+text).
- PROOF: app.asar contains 'supportsVision' 19 times (schema field 'Supports vision' with Auto detect/Supported/Unsupported); custom_models.json before fix: supportsVision=None for qwen entry.
- FIX: added supportsVision=true to models/nvidia/qwen/qwen4-35b-a3b in C:\\Users\\LAPTOP HUB\\.gemini\\antigravity\\custom_models.json (backup: custom_models.json.bak-20261229). App restart needed to reload config.
- NOTE: Direct NIM API image call to qwen4-35b-a3b still returns HTTP 503 'content safety screening is temporarily unavailable' (NIM-side outage). Config bug is fixed; API-side vision test pending NIM recovery.

## 2026-12-29 01:20 IST - Vision worker wired: vision-ocr subagent (Gemini Flash)
- FACT: Both NIM vision models (nemotron-3.5-super-vl-120b-a12b, qwen4-35b-a3b) return HTTP 503 'content safety screening is temporarily unavailable' on image requests - NIM image path down. Decision: wire Gemini 3.5 Flash as the dedicated vision OCR worker.
- PROOF: Direct NIM image tests at 01:18 IST both 503.
- ACTION: Subagent type 'vision-ocr' defined (read-only, no write tools). Invoke with invoke_subagent(TypeName='vision-ocr', Model='flash', ...) for any OCR/image task. Test in progress on varsai_crop_col4_officer.jpg. When NIM vision recovers, it can be re-tested as a free alternative.

## 2026-12-29 01:58 IST - Vision worker WIRED via direct Gemini API (flash-lite, key 2)
- FACT: (1) NIM vision models (nemotron-3.5-super-vl-120b-a12b, qwen4-35b-a3b) both HTTP 503 'content safety screening is temporarily unavailable' on images. (2) Antigravity subagent with Model='flash' hits 429 RESOURCE_EXHAUSTED (subagent routing still goes through dead Helium quota). (3) Direct Gemini API: GEMINI_API_KEY_1 and _3 = 429 quota exhausted; GEMINI_API_KEY_2 = LIVE. gemini-3.5-flash = 503 high demand spike; gemini-3.5-flash-lite = WORKS (1.7-3s).
- PROOF: scripts/vision_ocr_worker.py on varsai_crop_col4_officer.jpg -> '[OK] gemini-3.5-flash-lite 3021 ms' with real Gujarati transcription + date + [?] marks.
- ACTION: Use scripts/vision_ocr_worker.py for all OCR/vision tasks. It tries models flash-lite -> flash and keys 2 -> 1 -> 3 with retry on 503/429. Do NOT use invoke_subagent for vision (429). Do NOT use NIM for images until 503 clears.
- Subagent 'vision-ocr' was defined but is unusable (429) - ignore it.

## 2026-12-29 02:00 IST - 16h orchestration benchmark + code-preflight skill for Qwen
- FACT: 10 model shifts (Gemini/Flash-Lite/Qwen/DeepSeek) in one chat, 459 turns, 449 tool calls, 23 commits, 24 failure entries, 0 re-explanations after memory stack install.
- PROOF: benchmarks/BENCHMARK_ORCHESTRATION_16H.md (transcript stats + git log).
- ACTION: Added .agents/skills/code-preflight/SKILL.md for Qwen (10-point pre-flight checklist: read log, verify layout, check versions, check API renames, no json.dumps on SDK objects, verify patch, PS 5.1 rules, 2-failure rule, explicit git staging).

## 2026-12-29 02:35 IST - Kaggle kernels_output 429 rate limit on huge output (guj_char_ds clone)
- FACT: Kernel output had 6,843 files because cell 1 cloned guj_char_ds (incl. .git) into /kaggle/working. kernels_output() pages 500 files/call; plain pull hung downloading 170MB+ of guj_char_ds, and paged pull hit HTTP 429 Too Many Requests on ListKernelSessionOutput.
- PROOF: task-1417 cancelled (only guj_char_ds downloaded); task-1464 failed HTTPError 429 at kaggle_api_extended.py:7949 after 2m53s; listing showed 13 pages x 500 + page 14 x 343 files, 22 talati hits.
- ACTION: Use scripts/kaggle_pull_talati.py (pages with 429 backoff, filters 'talati' in filename, checkpoint resume). Never clone datasets into /kaggle/working in future kernels. guj_char_ds deleted from local kaggle_output.

## 2026-12-29 02:35 IST - Kaggle T4 LoRA training COMPLETE + verified
- FACT: Kernel humanbeingind/talati-4-bit-gujarati-lora-t4 finished COMPLETE (lastRunTime 2026-12-28T20:18:48Z = 01:48 IST). 180 steps (1456 examples, batch 1 x grad_accum 4, epoch 0.49, ~13.3 min GPU). Loss 8.89 (step 10) -> 0.186 (step 180), stable ~0.15-0.30 after step 40.
- PROOF: kaggle_output/talati_qwen25vl_4bit_lora/adapter_model.safetensors = 206,188,832 B, 712 tensors, rank 16 alpha 16, base unsloth/Qwen2.5-VL-7B-Instruct-bnb-4bit; trainer_state.json 18 log entries; zip CRC test OK (20 entries); log shows SAVED YEAR-WISE TALATI 4-BIT LORA! + PACKAGED talati_lora_and_outputs.zip.
- ACTION: LoRA weights are local at colab_talati_lora_clean/kaggle_output/talati_qwen25vl_4bit_lora (and zip 540MB). Next: run inference with LoRA on Kaggle T4 (local PC has no GPU) on Varsai crops.

## 2026-12-29 16:12 IST - Systemic Excel/Grounding Root Causes Fixed (55/55 tight crops, 15-col A-O)
- FACT: Six systemic bugs caused repeated bad crops & breakage on Excel rebuilds: (1) guj_doc_rebuilder.py wrote >12% section boxes into algomatrix_audit[].crop_box for cell tokens; (2) doc_grounding.py accepted ink_ratio>=0.002 (blank creases); (3) extracted_json held fake round boxes and hallucinated '[UNCERTAIN: સાવલી]' on blank taluka stamp (R16); (4) raw_pages vs optical_archive work_full.jpg aspect mismatch (Varsai raw=1.29 vs work=0.89); (5) excel_review.py hardcoded 14 cols (A-N), breaking after adding Free-Text Col L; (6) PIL bitmap header printed Gujarati tofu squares and rebuilds dropped Step3_Clusters.
- PROOF: Fixed doc_grounding.py, guj_doc_rebuilder.py, excel_review.py (15-col A-O + ASCII zoom header + auto-sync Step3_Clusters), and synced 19 pinpoint boxes directly in work_full.jpg pixel space inside 5 extracted_json files + manifests. Fresh rebuild: `55/55 tight horizontal strips | tall=[]`, `rows=57 cols=15`, `done_by_human=25`, `step3_clusters_synced=true`; visually verified R16 (blank `તાલુકો :-`), R22, R28, R33.
- ACTION: Never patch .xlsx or review_media/ directly — always fix upstream extracted_json/ + work_full.jpg coords + excel_review.py so every future database inherits clean 15-col tabs and tight pinpoint crops automatically.

## 2026-12-29 16:44 IST - Kaggle Loop A v1 ERROR: nested auto-extract folder inside /kaggle/input
- FACT: Unsloth + TRL 1.20 + datasets>=4.7.0 + torchao>=0.13.0 all installed cleanly in 114s on T4, but In [2] raised FileNotFoundError because Kaggle auto-extracted loop_a_gold_pack.zip into an extra nested subfolder (`loop_a_gold_pack/loop_a_train_samples.jsonl`), which `Path("/kaggle/input").glob("*")` missed.
- PROOF: dataset_list_files showed `loop_a_gold_pack/loop_a_train_samples.jsonl` + `loop_a_gold_pack/train_images/...`; kernel log showed In [2] line 47 FileNotFoundError. GPU quota used: 1732s / 108000s (~0.48h, 29.52h left).
- ACTION: Always use `Path("/kaggle/input").rglob(...)` AND verify `(cand / "train_images").is_dir()`. Fixed in `colab_loop_a_gold/loop_a_train_kaggle.py` and re-pushed v2 (`--kernel-only`).

## 2026-12-29 17:53 IST - Kaggle Loop A browser check caught trl 1.21.0 conflict + v2 phantom queue
- FACT: Browser inspection of `talati-loop-a-gold-t4` confirmed (1) `unsloth-zoo 2026.12.14` conflicts with unpinned `trl 1.21.0` (`requires trl!=0.19.0,<=1.20.0,>=0.18.2`); (2) v2 sat `QUEUED` ~56m with `timeReserved: 0s`, no account/phone/Persona warning, `29h 31m` GPU quota left, and `0 Active Events` after manual cancel (`CANCEL_ACKNOWLEDGED`, exit 137).
- PROOF: v1 log (`scriptVersionId=389910205`, 28.8s) printed `ERROR: pip's dependency resolver... unsloth-zoo 2026.12.14 requires trl!=0.19.0,<=1.20.0,>=0.18.2... but you have trl 1.21.0`; Kaggle quota API reported `timeReserved: 0s`, `timeUsed: 1732.289s / 108000s`.
- ACTION: Pinned `"trl>=0.18.2,!=0.19.0,<=1.20.0"` and explicit `"machine_shape": "NvidiaTeslaT4"` in `scripts/kaggle_push_loop_a.py`, then pushed v3 (`--kernel-only`).
