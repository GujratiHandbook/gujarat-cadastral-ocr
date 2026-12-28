---
name: memory-sync
description: >
  Maintains the project memory stack (MEMORY_STATE.json, PROJECT_CONTEXT_FOR_NEW_AGENT.md,
  MEMORY_FAILURES.md, .agents/rules/) so any model can onboard in one read. Use at the start
  of every session and at the end of every work batch. Also use when a failure, dead end, or
  new environment fact is discovered.
---

# Memory Sync

Keeps the memory stack current so context is never lost to compaction, model swap, or
session restart. This is the mechanism that makes long-running work reliable.

## When to Run

| Trigger | Action |
|---|---|
| Session start | **Load** (step 1) — before any other tool call |
| End of a work batch | **Commit** (step 2) |
| A failure or dead end occurs | **Log failure** (step 3) immediately |
| A new environment fact is discovered | **Log fact** (step 3) immediately |
| Before `git push` | **Verify privacy** (step 4) |

---

## Step 1 — Load (session start)

Read in this order, and do not re-explore what they already answer:

1. `MEMORY_STATE.json` — compact machine-readable status
2. `PROJECT_CONTEXT_FOR_NEW_AGENT.md` — narrative, blockers, next action
3. `MEMORY_FAILURES.md` — dead ends; never repeat these
4. `.agents/rules/project-rules.md` — hard constraints

Then state the active goal in one line before acting.

---

## Step 2 — Commit (end of batch)

Append to `PROJECT_CONTEXT_FOR_NEW_AGENT.md`:

```
## <YYYY-MM-DD HH:MM IST> - <topic>
- DONE: <what finished, with proof>
- STATE: <VERIFIED / WRITTEN-NOT-TESTED / QUEUED / BLOCKED>
- NEXT: <the single next action>
```

Update `MEMORY_STATE.json` fields that changed. Then commit:

```powershell
cd <lab>; git add -A; git commit -m "<batch summary>"; git push
```

---

## Step 3 — Log a failure or fact (immediately, not later)

Append to `MEMORY_FAILURES.md`:

```
## <YYYY-MM-DD> - <topic>
- FACT: <what is now known to be true>
- PROOF: <the command or output that proves it>
- ACTION: <what to do next time>
```

The `PROOF` line is mandatory. A failure log without proof is a guess, and guesses
cause repeat failures.

---

## Step 4 — Privacy verification (before every push)

```powershell
cd <lab>; git status --short
```

Confirm **no** data paths appear: `original_docs/`, `raw_pages/`, `extracted_json/`,
`rebuilt_pdfs/`, `vision_packets/`, `*.db`, `*.xlsx`, `.env`, `scratch/`, `kaggle_output/`.
If any appear, stop and fix `.gitignore` first.

---

## Status Labels (use exactly these)

| Label | Meaning |
|---|---|
| `VERIFIED` | Ran and produced the claimed result |
| `WRITTEN, NOT TESTED` | Exists on disk, never executed |
| `QUEUED / PENDING` | Waiting on an external system |
| `BLOCKED` | Cannot proceed; the blocker is named |

Never report `VERIFIED` without a command output to back it.

---

## Anti-Drift Checklist

Before ending any turn, confirm:
- [ ] The active goal is still stated correctly
- [ ] Every claim has a proof artifact
- [ ] New facts and failures are written to files, not just said
- [ ] No dead resource was retried a third time
- [ ] Nothing personal is staged for commit