#!/usr/bin/env python3
"""
Import human-reviewed Tab 4 ('Step3_Clusters') labels from INTELDOC_HUMAN_REVIEW.xlsx
into step3_out/step3_crops.db (table: human_labels) and step3_out/step3_human_gold.jsonl.

Preserves:
  - Gold transcriptions (Akshar / Word / Line / Guj Digit / ENG Digit)
  - Negative / Noise labels ('કચરો (Noise/Skip)') to filter junk crops
  - Unreadable & Phase-2 flags
"""
import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
XLSX = ROOT / "INTELDOC_HUMAN_REVIEW.xlsx"
DB_PATH = ROOT / "step3_out" / "step3_crops.db"
OUT_JSONL = ROOT / "step3_out" / "step3_human_gold.jsonl"
PREVIEW_DIR = ROOT / "review_media" / "step3_clusters" / "crops"


def norm_status(raw: str) -> str:
    s = (raw or "").strip().lower()
    if "સુધારેલ" in s or "corrected" in s:
        return "CORRECTED"
    if "સાચું" in s or "confirmed" in s:
        return "CONFIRMED"
    if "કચરો" in s or "noise" in s or "skip" in s:
        return "NOISE"
    if "અવાચ્ય" in s or "unreadable" in s:
        return "UNREADABLE"
    return "PENDING"


def main():
    wb = openpyxl.load_workbook(XLSX, data_only=True, read_only=True)
    if "Step3_Clusters" not in wb.sheetnames:
        raise RuntimeError("Sheet 'Step3_Clusters' not found in workbook")
    ws = wb["Step3_Clusters"]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    now = datetime.now().isoformat(timespec="seconds")
    con = sqlite3.connect(DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS human_labels (
            crop_id TEXT PRIMARY KEY,
            row_id TEXT,
            cluster_id TEXT,
            source_file TEXT,
            status TEXT,
            status_raw TEXT,
            unit_type TEXT,
            human_text TEXT,
            script TEXT,
            phase2 TEXT,
            notes TEXT,
            preview_img TEXT,
            imported_at TEXT
        )
    """)

    # Map known crop_ids from crops table to verify joins
    known_crops = {r[0] for r in con.execute("SELECT crop_id FROM crops").fetchall()}
    stats = Counter()
    gold_records = []
    matched = 0
    unmatched = []

    for r in rows[2:]:
        if not r or not any(r):
            continue
        vals = list(r) + [None] * (14 - len(r))
        row_id = str(vals[0] or "").strip()
        key = str(vals[13] or "").strip()
        parts = key.split("|")
        if len(parts) < 4:
            continue
        _, cluster_tag, crop_id, src_file = parts[0], parts[1], parts[2], parts[3]
        st_raw = str(vals[7] or "").strip()
        st = norm_status(st_raw)
        unit_type = str(vals[8] or "").strip()
        human_text = str(vals[9] or "").strip()
        script = str(vals[10] or "").strip()
        phase2 = str(vals[11] or "").strip()
        notes = str(vals[12] or "").strip()

        preview = PREVIEW_DIR / f"{row_id}.jpg"
        preview_rel = str(preview.relative_to(ROOT)).replace("\\", "/") if preview.exists() else None

        con.execute("""
            INSERT OR REPLACE INTO human_labels (
                crop_id, row_id, cluster_id, source_file, status, status_raw,
                unit_type, human_text, script, phase2, notes, preview_img, imported_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            crop_id, row_id, cluster_tag, src_file, st, st_raw,
            unit_type, human_text, script, phase2, notes, preview_rel, now
        ))

        stats[st] += 1
        if crop_id in known_crops:
            matched += 1
        else:
            unmatched.append(crop_id)

        if st in ("CORRECTED", "CONFIRMED") and human_text:
            gold_records.append({
                "row_id": row_id,
                "cluster_id": cluster_tag,
                "crop_id": crop_id,
                "source_file": src_file,
                "image": preview_rel,
                "unit_type": unit_type,
                "script": script,
                "text": human_text,
                "notes": notes,
                "source": "loop_b_step3_human_verified",
            })

    con.commit()
    total_db = con.execute("SELECT COUNT(*) FROM human_labels").fetchone()[0]
    con.close()

    OUT_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with OUT_JSONL.open("w", encoding="utf-8") as f:
        for rec in gold_records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(json.dumps({
        "db_path": str(DB_PATH),
        "out_jsonl": str(OUT_JSONL),
        "human_labels_in_db": total_db,
        "matched_crops_table": matched,
        "unmatched_crops": len(unmatched),
        "status_counts": dict(stats),
        "gold_jsonl_rows": len(gold_records),
        "gold_with_image": sum(1 for g in gold_records if g["image"]),
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
