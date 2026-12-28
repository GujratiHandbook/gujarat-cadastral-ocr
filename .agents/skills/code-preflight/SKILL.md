---
name: code-preflight
description: >
  Mandatory pre-flight checklist before running or patching any code, script, notebook,
  or API call. Prevents the bug classes found during the Kaggle T4 debugging session
  (wrong dataset layout assumption, library version conflicts, renamed API args, SDK
  serialization errors, wrong metadata filenames). Use before every code run or fix.
---

# Code Pre-Flight Checklist (for Qwen and any model)

Run this **before** executing code or pushing a fix. Most failures today came from
running first and reading the error later. Read the evidence first.

## 1. Read the Evidence Before Patching

- Open the **actual error log** (full traceback, not the last line).
- Find the exact failing line and the exact variable value at that point.
- Never guess the cause. If you cannot name the root cause in one sentence, do not patch.

## 2. Verify Data Layout, Never Assume

- List the real directory contents before writing a path:
  `os.walk('/kaggle/input')` / `ls` / `dir`.
- Real example: Kaggle **auto-extracts** datasets (`talati_train_samples.jsonl` + `train_images/`
  directly), there is no `.zip`. Code that asserted a zip failed after a 1-hour queue wait.
- Check record count and missing files before training:
  `len(records)`, `missing = [r for r in records if not exists(r['image'])]`.

## 3. Check Installed Versions Against Requirements

- Read the pip resolver warnings in the install log. They are not noise — they are the next bug.
- Real examples from Kaggle (Python 3.13):
  - `trl 1.20.0 requires datasets>=4.7.0` but `datasets 3.6.0` was installed.
  - `unsloth-zoo 2026.12.14 requires torchao>=0.13.0` but `torchao 0.10.0` was installed.
- Fix the pin in the install cell, not the symptom.

## 4. Check API Deprecations on Major Version Jumps

- When a library is at 1.x or newer, verify the argument names in the current docs.
- Real examples (TRL 1.20):
  - `SFTTrainer(tokenizer=...)` → `processing_class=...`
  - `SFTConfig(max_seq_length=...)` → `max_length=...`
  - add `report_to='none'` to avoid wandb prompts.
- Search the web for the exact library + version + argument before running.

## 5. Never Serialize SDK Objects Directly

- `json.dumps(api_response)` fails when the SDK returns a model object.
- Real example: `api.kernels_status()` returns `ApiGetKernelSessionStatusResponse`;
  `json.dumps()` raised `TypeError`. Use `str(status)` or `.to_dict()`.

## 6. Use Exact CLI / Metadata Filenames

- Kaggle CLI requires `dataset-metadata.json` for datasets and `kernel-metadata.json`
  for kernels. Wrong names raise `ValueError: Metadata file not found`.
- Check the tool's error message for the exact filename it wants.

## 7. Verify the Artifact After Every Patch

- After editing a notebook builder or script, **rebuild and inspect** the output:
  print cell count, check the patched strings exist, check no old string remains.
- Real example: after patching `kaggle_t4_runner.py`, verified `processing_class=tokenizer`
  present and `max_seq_length` absent before re-pushing.

## 8. PowerShell 5.1 Rules (this machine)

- Use `;` to chain. `&&` / `||` are invalid.
- No `&` background operator; no `head`/`tail`/`grep`.
- `Sort-LastWriteTime` does not exist → `Sort-Object LastWriteTime`.
- Backtick-n inside single quotes does not expand → use `[char]10`.
- `edit_file` can fail on lines containing JSON braces → patch with
  `Get-Content -Raw` + `.Replace()` + `Set-Content`, then verify with `Select-String`.
- Always call `.venv\Scripts\python.exe` by full path.

## 9. Failure Discipline

- Two identical failures = stop, change strategy.
- 429 / 401 / 403 / 503 = dead or overloaded resource. Log it, reroute, do not retry-loop.
- Record every dead end in `MEMORY_FAILURES.md` with FACT / PROOF / ACTION.

## 10. Before Pushing to Git

- Stage files **explicitly by name** — never `git add -A` (it leaked personal data once).
- Run `scripts/memory_audit.py` — it checks the HEAD tree and staged files for personal data.