#!/usr/bin/env python3
"""V11 True Page-Fidelity Benchmark & Zone Completeness Auditor.

Measures whether reconstructed documents preserve ALL corners, press serials, stamps,
14 Form-12 columns, Form-6 officer endorsements, synced HUMAN edits, and Visual Diff QA
instead of relying on shallow `clean_docs` counts.
"""
import argparse
import json
import os
import sys
from collections import Counter
from typing import Dict, List

TOOLS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS_DIR)

import doc_grounding as dg
import domain_schema_v11 as ds11


def evaluate_project_fidelity(project_dir: str) -> Dict:
    jdir = os.path.join(project_dir, "extracted_json")
    rows: List[Dict] = []
    flag_counts: Counter = Counter()
    by_kind: Dict[str, List[int]] = {}

    if os.path.isdir(jdir):
        for fn in sorted(os.listdir(jdir)):
            if not fn.endswith(".json"):
                continue
            did = fn[:-5]
            p = os.path.join(jdir, fn)
            try:
                data = json.load(open(p, encoding="utf-8"))
            except Exception:
                continue
            meta = data.get("_meta") or {}
            dk = str(meta.get("doc_kind") or dg.classify_doc_kind(data, did))
            qa = str(meta.get("qa") or "SKIPPED")
            rep = ds11.compute_page_fidelity(data, dk, qa_verdict=qa)
            sc = int(rep.get("score") or 0)
            by_kind.setdefault(dk, []).append(sc)
            for fl in (rep.get("flags") or []):
                flag_counts[fl] += 1
            rows.append({
                "doc_id": did,
                "doc_kind": dk,
                "score": sc,
                "qa": qa,
                "flags": rep.get("flags") or [],
            })

    avg = round(sum(r["score"] for r in rows) / float(max(1, len(rows))), 1) if rows else 0.0
    high_cnt = sum(1 for r in rows if r["score"] >= 85)
    return {
        "total_docs": len(rows),
        "avg_fidelity": avg,
        "high_fidelity_85plus": high_cnt,
        "by_kind_avg": {k: round(sum(v) / float(len(v)), 1) for k, v in sorted(by_kind.items())},
        "flag_histogram": dict(flag_counts),
        "docs": rows,
    }


def format_fidelity_md(rep: Dict) -> str:
    lines = [
        "# V11 True Page-Fidelity Benchmark Report",
        f"- Docs audited: **{rep['total_docs']}**",
        f"- Average Page-Fidelity Score: **{rep['avg_fidelity']}%** (`>=85%` docs: **{rep['high_fidelity_85plus']}/{rep['total_docs']}**)",
        "\n## Average Score by Document Kind",
    ]
    for dk, sc in sorted(rep["by_kind_avg"].items()):
        lines.append(f"- `{dk}`: **{sc}%**")
    lines.append("\n## Missing-Zone & Fidelity Defect Histogram")
    if not rep["flag_histogram"]:
        lines.append("- None (0 zone/column/sync defects!)")
    else:
        for k, v in sorted(rep["flag_histogram"].items(), key=lambda x: -x[1]):
            lines.append(f"- `{k}`: **{v}** docs")
    lines.append("\n## Lowest-Scoring Docs Requiring Attention")
    for r in sorted(rep["docs"], key=lambda x: x["score"])[:12]:
        fl_s = ", ".join(r["flags"]) if r["flags"] else "CLEAN"
        lines.append(f"- `{r['doc_id'][-50:]}` ({r['doc_kind']}): **{r['score']}%** | {fl_s}")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Compute honest V11 Full-Page Fidelity Scorecard across extracted docs")
    ap.add_argument("project_dir")
    ap.add_argument("--out", default="", help="Optional markdown report path")
    args = ap.parse_args()
    rep = evaluate_project_fidelity(args.project_dir)
    md = format_fidelity_md(rep)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        open(args.out, "w", encoding="utf-8").write(md)
    print(md)


if __name__ == "__main__":
    main()
