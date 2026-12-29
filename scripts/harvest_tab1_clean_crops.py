#!/usr/bin/env python3
"""
Harvest ALL clean, unmarked, human-verified Tab 1 crops from INTELDOC_HUMAN_REVIEW.xlsx
by cropping directly from optical_archive/<doc_id>/work_full.jpg using exact row_idx -> crop_box
from extracted_json/<doc_id>.json (ZERO red review borders!).

Appends harvested records (deduplicated against existing Round-5+ rows) into:
  - colab_round5_gold/round5_train_samples.jsonl
  - colab_round5_gold/round5_gold_pack.zip
  - colab_round5_gold/round5_audit.json
"""
import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from PIL import Image
import openpyxl

ROOT = Path(__file__).resolve().parent.parent
XLSX = ROOT / "INTELDOC_HUMAN_REVIEW.xlsx"
EJ_DIR = ROOT / "extracted_json"
OA_DIR = ROOT / "optical_archive"
R5_DIR = ROOT / "colab_round5_gold"
R5_IMG = R5_DIR / "train_images"
R5_JSONL = R5_DIR / "round5_train_samples.jsonl"
R5_NOISE = R5_DIR / "step3_noise_filter.json"
R5_AUDIT = R5_DIR / "round5_audit.json"
R5_ZIP = R5_DIR / "round5_gold_pack.zip"

ASC_TO_GUJ = str.maketrans("0123456789", "૦૧૨૩૪૫૬૭૮૯")


def year_from_doc_id(did: str) -> str:
    m = re.search(r"(19[5-9]\d|20[0-2]\d)", did)
    return m.group(1) if m else "1971-2026"


def clean_target(surv: str, ha: str, aak: str, ft: str, sys_read: str, status: str) -> tuple[str, str]:
    """Return (target_text, kind_label) or ('', '') if unusable."""
    segs = []
    if surv and surv not in ("-", "?", "None"):
        segs.append(f"Survey: {surv}")
    if ha and ha not in ("-", "?", "None"):
        segs.append(f"HA: {ha}")
    if aak and aak not in ("-", "?", "None"):
        segs.append(f"Aakar: {aak}")
    if ft and ft not in ("-", "?", "None"):
        segs.append(ft)
    if segs:
        kind = "revenue_row" if len(segs) >= 2 or surv or ha or aak else "free_text"
        return " | ".join(segs).strip(), kind

    if "સાચું" in status or "Confirmed" in status:
        s = re.sub(r"\[ALGO[^\]]*\]", "", sys_read or "").strip()
        s = re.sub(r"\s+", " ", s)
        # Strip Excel comparison wrapper: 'મૂળ: X AI: Y વિકલ્પ: Z' -> pick clean X/Y
        m_ai = re.search(r"AI:\s*([^\n|]+?)(?:\s+વિકલ્પ:|$)", s)
        m_orig = re.search(r"મૂળ:\s*([^\n|]+?)(?:\s+AI:|\s+વિકલ્પ:|$)", s)
        if m_ai:
            s = m_ai.group(1).strip()
        elif m_orig:
            s = m_orig.group(1).strip()
        # Drop pure placeholder / blank / uncertain
        if s and not any(tok in s.upper() for tok in ("BLANK", "UNCERTAIN", "[EYE", "EMPTY")):
            return s, "confirmed_read"
    return "", ""


def make_prompt(era: str, kind: str, scope: str = "") -> str:
    sc = (scope or "").lower()
    if kind == "revenue_row":
        return f"Era/Year: {era}. Transcribe the Gujarati handwritten revenue row accurately (Survey, HA, Aakar):"
    if "digit" in sc:
        return f"Era/Year: {era}. Read the handwritten Gujarati digit(s) accurately:"
    if "word" in sc:
        return f"Era/Year: {era}. Transcribe the handwritten Gujarati word/field accurately:"
    return f"Era/Year: {era}. Transcribe the Gujarati handwritten revenue text accurately:"


def find_crop_box(did: str, row_idx_str: str) -> tuple[list[int] | None, str, str]:
    """Return (crop_box_xyxy, scope, field_name) from extracted_json algomatrix_audit."""
    ej = EJ_DIR / f"{did}.json"
    if not ej.exists():
        return None, "", ""
    d = json.loads(ej.read_text(encoding="utf-8"))
    try:
        ridx = int(row_idx_str)
    except ValueError:
        ridx = None

    audit = d.get("algomatrix_audit", []) or []
    # 1. Exact row_idx match with valid crop_box
    for a in audit:
        if ridx is not None and a.get("row_idx") == ridx and isinstance(a.get("crop_box"), list) and len(a["crop_box"]) == 4:
            return [int(v) for v in a["crop_box"]], str(a.get("target_scope", "")), str(a.get("field", ""))
    # 2. Check crop_rows / rows arrays if row_idx < 100
    for key_arr in ("rows", "entries", "form7_rows", "nondh_rows"):
        arr = d.get(key_arr)
        if isinstance(arr, list) and ridx is not None and 0 <= ridx < len(arr):
            it = arr[ridx]
            if isinstance(it, dict):
                cb = it.get("crop_box") or it.get("bbox")
                if isinstance(cb, list) and len(cb) == 4:
                    return [int(v) for v in cb], "line", key_arr
    return None, "", ""


def main():
    wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    # Load existing Round-5+ (keep only loop_a + step3 base rows so re-runs are idempotent!)
    base_records = [
        json.loads(l) for l in R5_JSONL.read_text(encoding="utf-8").splitlines()
        if l.strip() and not json.loads(l).get("source", "").startswith("loop_b_tab1_")
    ]
    # Remove old t1_*.jpg before regenerating cleanly
    for old_t1 in R5_IMG.glob("t1_*.jpg"):
        old_t1.unlink()

    # Build dedup set of existing normalized (text) from same doc hint
    seen_texts = set()
    for r in base_records:
        nt = re.sub(r"\s+", " ", r["text"].translate(ASC_TO_GUJ)).strip()
        seen_texts.add((r.get("era_year", ""), nt))

    added = []
    skipped = Counter()
    skip_details = []
    for r in rows[2:]:
        if not r or not any(r):
            continue
        vals = list(r) + [None] * (15 - len(r))
        rid = str(vals[0] or "").strip()
        sys_read = str(vals[6] or "").strip()
        st = str(vals[7] or "").strip()
        surv = str(vals[8] or "").strip()
        ha = str(vals[9] or "").strip()
        aak = str(vals[10] or "").strip()
        ft = str(vals[11] or "").strip()
        key = str(vals[14] or "").strip()

        if "Phase 2" in st or "અસ્પષ્ટ" in st:
            skipped["phase2_unresolved"] += 1
            continue
        if rid == "R16" or ft.strip() == "તાલુકો :-":
            skipped["blank_stamp_on_scan"] += 1
            continue

        parts = key.split("|")
        if len(parts) < 3:
            skipped["bad_key"] += 1
            continue
        did = parts[1].strip()
        ridx_str = parts[2].strip()

        target, kind = clean_target(surv, ha, aak, ft, sys_read, st)
        if not target:
            skipped["empty_or_uncertain"] += 1
            skip_details.append((rid, "empty_or_uncertain"))
            continue

        # Dedup against Loop A exact era + Gujarati-normalized target
        era = year_from_doc_id(did)
        nt_key = (era, re.sub(r"\s+", " ", target.translate(ASC_TO_GUJ)).strip())
        if nt_key in seen_texts and kind == "revenue_row":
            skipped["dup_already_in_loop_a"] += 1
            continue

        wf = OA_DIR / did / "work_full.jpg"
        if not wf.exists():
            skipped["missing_work_full"] += 1
            skip_details.append((rid, "missing_work_full"))
            continue

        box, scope, field_name = find_crop_box(did, ridx_str)
        if not box:
            skipped["no_grounded_bbox"] += 1
            skip_details.append((rid, f"no_bbox({did[-18:]}|{ridx_str})"))
            continue

        with Image.open(wf) as im:
            im = im.convert("RGB")
            pw, ph = im.size
            x0, y0, x1, y1 = box
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(pw, x1), min(ph, y1)
            area_pct = ((x1 - x0) * (y1 - y0)) / max(1, pw * ph) * 100
            if x1 <= x0 + 6 or y1 <= y0 + 6 or area_pct > 20.0:
                skipped["oversized_or_degenerate_box"] += 1
                skip_details.append((rid, f"bad_box({area_pct:.1f}%)"))
                continue
            pad = 12
            crop = im.crop((max(0, x0 - pad), max(0, y0 - pad), min(pw, x1 + pad), min(ph, y1 + pad)))
            short_did = re.sub(r"[^A-Za-z0-9_-]", "", did[-16:])
            out_name = f"t1_{rid}_{short_did}.jpg"
            crop.save(R5_IMG / out_name, quality=95)

        # Normalize ASCII digits only when target has no ASCII letters
        has_eng = any(ch.isascii() and ch.isalpha() for ch in target.replace("Survey:", "").replace("HA:", "").replace("Aakar:", ""))
        final_target = target if (has_eng or kind == "free_text") else target.translate(ASC_TO_GUJ)

        rec = {
            "image": f"train_images/{out_name}",
            "era_year": era,
            "source": f"loop_b_tab1_{kind}",
            "row_id": rid,
            "unit_type": kind,
            "prompt": make_prompt(era, kind, scope),
            "text": final_target,
        }
        added.append(rec)
        seen_texts.add(nt_key)

    all_records = base_records + added
    with R5_JSONL.open("w", encoding="utf-8") as f:
        for r in all_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Rebuild round5_gold_pack.zip
    if R5_ZIP.exists():
        R5_ZIP.unlink()
    with zipfile.ZipFile(R5_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(R5_JSONL, R5_JSONL.name)
        if R5_NOISE.exists():
            z.write(R5_NOISE, R5_NOISE.name)
        for p in sorted(R5_IMG.glob("*.jpg")):
            z.write(p, f"train_images/{p.name}")

    audit = {
        "base_records_kept": len(base_records),
        "tab1_harvested_added": len(added),
        "tab1_skipped_counts": dict(skipped),
        "tab1_skip_details": skip_details,
        "total_round5_gold": len(all_records),
        "zip_path": str(R5_ZIP),
        "zip_bytes": R5_ZIP.stat().st_size,
        "zero_red_overlays": True,
        "sample_harvested": [(a["row_id"], a["unit_type"], a["text"][:55]) for a in added[:10]],
    }
    R5_AUDIT.write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(audit, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
