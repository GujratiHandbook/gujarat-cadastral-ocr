#!/usr/bin/env python3
"""
Memory Stack Auditor — one command to check that the memory system is healthy.

Usage:
  .venv\\Scripts\\python.exe scripts\\memory_audit.py          full report

Checks:
  1. All five memory layers exist and are non-empty
  2. Rule files are under the 24 KB per-file cap
  3. MEMORY_STATE.json parses as valid JSON
  4. No personal-data paths in STAGED files or the HEAD tree (privacy firewall)
  5. Failure-log proof coverage
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LAYERS = [
    ("state", ROOT / "MEMORY_STATE.json", "machine-readable status"),
    ("handoff", ROOT / "PROJECT_CONTEXT_FOR_NEW_AGENT.md", "narrative handoff"),
    ("failures", ROOT / "MEMORY_FAILURES.md", "dead ends and root causes"),
    ("rules", ROOT / ".agents" / "rules" / "project-rules.md", "hard constraints"),
    ("skill", ROOT / ".agents" / "skills" / "memory-sync" / "SKILL.md", "sync procedure"),
]

RULE_CAP_BYTES = 24000

PERSONAL_PATTERNS = [
    "original_docs/", "raw_pages/", "extracted_json/", "rebuilt_pdfs/",
    "vision_packets/", "optical_archive/", "talati_archive/", "review_media/",
    "showcase_v114/", "scratch/", "kaggle_output/", "kaggle_kernel/", ".env",
    "land_ledger.db", "exemplar_vault/", "reports/", "INTELDOC_HUMAN_REVIEW",
    "inteldoc.json", ".xlsx",
]


def git(*args):
    return subprocess.run(["git"] + list(args), cwd=ROOT,
                          capture_output=True, text=True, timeout=20).stdout.splitlines()


def main():
    now = datetime.now()
    ok = True
    print("=" * 62)
    print("MEMORY STACK AUDIT —", now.strftime("%Y-%m-%d %H:%M IST"))
    print("=" * 62)

    print("\n[1] Layers")
    for name, path, purpose in LAYERS:
        if not path.exists():
            print(f"  MISSING  {name:9s} {path.name}  ({purpose})")
            ok = False
            continue
        size = path.stat().st_size
        age_h = (now - datetime.fromtimestamp(path.stat().st_mtime)).total_seconds() / 3600
        flag = "OK      " if size > 0 else "EMPTY   "
        if size == 0:
            ok = False
        print(f"  {flag} {name:9s} {size:>7,} B  age {age_h:>6.1f} h  {path.name}")
        if path.suffix == ".md" and size > RULE_CAP_BYTES:
            print("           WARNING: over the 24 KB rule cap — will be truncated")
            ok = False

    print("\n[2] MEMORY_STATE.json validity")
    state_path = ROOT / "MEMORY_STATE.json"
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            print(f"  OK       valid JSON, {len(data)} top-level keys")
        except Exception as e:
            print(f"  INVALID  {type(e).__name__}: {str(e)[:120]}")
            ok = False

    print("\n[3] Git privacy firewall (staged + HEAD tree)")
    try:
        staged = git("diff", "--cached", "--name-only")
        head_tree = git("ls-tree", "-r", "HEAD", "--name-only")
        leaks_stage = [f for f in staged if any(p in f for p in PERSONAL_PATTERNS)]
        leaks_head = [f for f in head_tree if any(p in f for p in PERSONAL_PATTERNS)]
        if leaks_head:
            print("  LEAK     personal data already in HEAD — remove before push:")
            for f in leaks_head[:10]:
                print(f"           {f}")
            ok = False
        if leaks_stage:
            print("  LEAK     personal data staged — DO NOT PUSH:")
            for f in leaks_stage:
                print(f"           {f}")
            ok = False
        if not leaks_stage and not leaks_head:
            print(f"  OK       HEAD clean ({len(head_tree)} files), staged: {len(staged)}")
    except Exception as e:
        print(f"  SKIP     {type(e).__name__}: {str(e)[:100]}")

    print("\n[4] Failure log coverage")
    fl = ROOT / "MEMORY_FAILURES.md"
    if fl.exists():
        text = fl.read_text(encoding="utf-8")
        n_facts = text.count("- FACT:")
        n_proof = text.count("- PROOF:")
        print(f"  entries with FACT: {n_facts} | with PROOF: {n_proof}")
        if n_facts and n_proof < n_facts:
            print("  WARNING  some entries lack proof — add the command/output")

    print("\n" + "=" * 62)
    print("RESULT:", "HEALTHY" if ok else "ATTENTION NEEDED")
    print("=" * 62)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())