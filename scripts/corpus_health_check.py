#!/usr/bin/env python3
"""Whole-Corpus Structural & Quality Health Gate (Prevents silent partial drops or rendering leaks)."""
import argparse
import json
import os
import sys
import zipfile
from collections import Counter
from typing import Dict, Tuple


def inspect_corpus_records(records: Dict[str, Tuple[dict, str]], pdf_set: set) -> Dict:
    """Audit extracted doc JSON dicts + raw text against invariant rules across ANY corpus size."""
    issues = {}

    def flag(did: str, msg: str):
        issues.setdefault(did, []).append(msg)

    for did, (d, raw) in sorted(records.items()):
        meta = d.get("_meta") or {}
        dk = str(meta.get("doc_kind") or "")
        if pdf_set and did not in pdf_set:
            flag(did, "MISSING_PDF")
        if "None" in json.dumps(d.get("form12_crops") or []):
            flag(did, "LITERAL_NONE_IN_FORM12")
        has_any = any([
            str(d.get("title") or "").strip(),
            str(d.get("holder_name") or "").strip(),
            d.get("paragraphs"), d.get("tables"), d.get("structured_rows"),
            d.get("form7"), d.get("form12_crops"), d.get("affected_surveys"),
            d.get("meta_table"), d.get("new_area_table"),
        ])
        if not has_any or len(raw) < 350:
            flag(did, f"SPARSE_OR_EMPTY({len(raw)}B)")
        if dk == "FORM_7_12":
            f7 = d.get("form7") or {}
            if not f7 and not d.get("form12_crops") and not d.get("tables"):
                flag(did, "FORM7_12_NO_DATA")
            if isinstance(f7, dict):
                for hk, ak in (("cultivable_ha", "cultivable_ag"), ("total_ha", "total_ag")):
                    ha_v = str(f7.get(hk) or "").strip()
                    ag_v = str(f7.get(ak) or "").strip()
                    if ha_v in ("0", "1", "2", "૦", "૧", "૨") and ag_v:
                        flag(did, f"F7_SPLIT_HA({ha_v}|{ag_v})")
                        break
            if not d.get("form12_crops") and len(d.get("tables") or []) == 0:
                flag(did, "FORM7_12_NO_CROP_TABLE")
        if dk == "FORM_6_MUTATION" and not d.get("affected_surveys") and not d.get("tables") and not d.get("structured_rows"):
            flag(did, "FORM6_NO_SURVEY_TABLE")
        if dk == "PROMULGATION_HYBRID" and not d.get("meta_table") and not d.get("new_area_table"):
            flag(did, "PROMULGATION_NO_TABLES")
        if not meta.get("inferred_year"):
            flag(did, "MISSING_YEAR")
        if dk in ("FORM_8A_LEDGER", "GRASS_CARD_8A") and (meta.get("cross_confirm") or {}).get("status") == "NEEDS_TALATI_CONFIRM":
            flag(did, "TALATI_MATH_UNRESOLVED")
        qa_st = str(meta.get("qa") or "NONE")
        if qa_st.startswith(("FAIL", "QA_ERROR")):
            flag(did, f"QA_{qa_st[:24]}")

    cnt = Counter(m.split("(")[0] for v in issues.values() for m in v)
    return {
        "total_docs": len(records),
        "total_pdfs": len(pdf_set),
        "clean_docs": len(records) - len(issues),
        "histogram": dict(cnt),
        "issues": issues,
    }


def audit_project_dir(pdir: str) -> Dict:
    jdir = os.path.join(pdir, "extracted_json")
    rdir = os.path.join(pdir, "rebuilt_pdfs")
    records = {}
    if os.path.isdir(jdir):
        for fn in sorted(os.listdir(jdir)):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(jdir, fn)
            try:
                raw = open(p, encoding="utf-8").read()
                records[fn[:-5]] = (json.loads(raw), raw)
            except Exception:
                continue
    pdfs = {
        fn[:-4] for fn in (os.listdir(rdir) if os.path.isdir(rdir) else [])
        if fn.endswith(".pdf") and not fn.endswith(".qa_failed.pdf")
    }
    return inspect_corpus_records(records, pdfs)


def audit_bundle_zips(part1_or_single: str, part2_zip: str = "") -> Dict:
    z1 = zipfile.ZipFile(part1_or_single)
    z2 = zipfile.ZipFile(part2_zip) if (part2_zip and os.path.exists(part2_zip)) else z1
    records = {}
    for n in sorted(z1.namelist()):
        if n.startswith("extracted_json/") and n.endswith(".json"):
            raw = z1.read(n).decode("utf-8", "ignore")
            records[n.split("/")[-1][:-5]] = (json.loads(raw), raw)
    pdfs = {
        n.split("/")[-1][:-4] for n in z2.namelist()
        if n.endswith(".pdf") and not n.endswith(".qa_failed.pdf")
    }
    return inspect_corpus_records(records, pdfs)


def format_health_md(rep: Dict) -> str:
    lines = [
        "# Whole-Corpus Health Audit",
        f"Docs: **{rep['total_docs']}** | PDFs: **{rep['total_pdfs']}** | Zero-Flag Clean Docs: **{rep['clean_docs']}**\n",
        "## Issue Histogram",
    ]
    if not rep["histogram"]:
        lines.append("- None (0 structural issues across corpus!)")
    else:
        for k, v in sorted(rep["histogram"].items(), key=lambda x: -x[1]):
            lines.append(f"- `{k}`: **{v}**")
    if rep["issues"]:
        lines.append("\n## Documents Flagged")
        for did, msgs in sorted(rep["issues"].items()):
            lines.append(f"- `{did[-52:]}`: {'; '.join(msgs)}")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Audit whole reconstructed revenue corpus for silent structural defects")
    ap.add_argument("target", help="Project dir OR bundle zip")
    ap.add_argument("--part2", default="", help="Optional part2 bundle zip containing rebuilt_pdfs")
    args = ap.parse_args()
    rep = audit_bundle_zips(args.target, args.part2) if zipfile.is_zipfile(args.target) else audit_project_dir(args.target)
    print(format_health_md(rep))


if __name__ == "__main__":
    main()
