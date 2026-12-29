#!/usr/bin/env python3
"""
Build Round-5+ Clean Gold Pack (colab_round5_gold/round5_gold_pack.zip)
Combines:
  1. All 77 verified Loop A gold rows + clean unmarked images
  2. All 31 human-verified Step-3 gold crops (30 CORRECTED + S14 typed text)
     cut FRESH from unmarked step2_clean/ source images using exact bbox (ZERO red borders!)
  3. Clean noise filter manifest (22 human-marked NOISE crop_ids) to suppress junk in future Step 3 passes

Safety:
  - Never trains on red-annotated review_media/crops/*.jpg!
  - Never modifies colab_loop_a_gold/ or INTELDOC_HUMAN_REVIEW.xlsx.
  - Skips blank/unreadable rows honestly.
"""
import json
import shutil
import sqlite3
import zipfile
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
LOOP_A = ROOT / "colab_loop_a_gold"
DB_PATH = ROOT / "step3_out" / "step3_crops.db"
OUT_DIR = ROOT / "colab_round5_gold"
OUT_IMG = OUT_DIR / "train_images"
OUT_JSONL = OUT_DIR / "round5_train_samples.jsonl"
OUT_NOISE = OUT_DIR / "step3_noise_filter.json"
OUT_AUDIT = OUT_DIR / "round5_audit.json"
OUT_ZIP = OUT_DIR / "round5_gold_pack.zip"

ASC_TO_GUJ = str.maketrans("0123456789", "૦૧૨૩૪૫૬૭૮૯")


def find_clean_source(source_kind: str, source_file: str) -> Path | None:
    if source_kind == "talati":
        cands = [ROOT / "step2_clean" / "talati" / source_file, ROOT / "talati_archive" / "1971_1975" / "ujalvav" / source_file]
    else:
        cands = [ROOT / "step2_clean" / "color" / source_file, ROOT / "raw_pages" / source_file]
    for c in cands:
        if c.exists():
            return c
    return None


def make_step3_prompt(unit_type: str, script: str) -> str:
    ut = (unit_type or "").lower()
    sc = (script or "").lower()
    if "akshar" in ut or "અક્ષર" in ut:
        return "Identify the single handwritten Gujarati character accurately:"
    if "digit" in ut or "અંક" in ut or "eng" in sc:
        if "eng" in sc:
            return "Read the handwritten number/digit accurately:"
        return "Read the handwritten Gujarati digit(s) accurately:"
    if "line" in ut or "લાઈન" in ut:
        return "Transcribe the handwritten Gujarati revenue document line accurately:"
    return "Transcribe the handwritten Gujarati word accurately:"


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if OUT_IMG.exists():
        shutil.rmtree(OUT_IMG)
    OUT_IMG.mkdir(parents=True, exist_ok=True)

    records = []
    # 1. Copy all 77 verified Loop A rows
    la_rows = [
        json.loads(l)
        for l in (LOOP_A / "loop_a_train_samples.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    la_copied = 0
    for r in la_rows:
        src = LOOP_A / r["image"]
        if not src.exists():
            continue
        dst = OUT_IMG / Path(r["image"]).name
        shutil.copy2(src, dst)
        rec = dict(r)
        rec["image"] = f"train_images/{dst.name}"
        records.append(rec)
        la_copied += 1

    # 2. Cut clean unmarked Step-3 human-verified gold crops (30 CORRECTED + S14)
    con = sqlite3.connect(DB_PATH)
    s3_rows = con.execute("""
        SELECT h.row_id, h.crop_id, h.status, h.unit_type, h.script, h.human_text,
               c.source_kind, c.source_file, c.bbox
        FROM human_labels h JOIN crops c ON h.crop_id = c.crop_id
        WHERE (h.status IN ('CORRECTED','CONFIRMED') AND h.human_text != '') OR h.row_id = 'S14'
        ORDER BY h.row_id
    """).fetchall()
    noise_rows = con.execute("""
        SELECT row_id, crop_id, cluster_id, source_file, notes
        FROM human_labels WHERE status = 'NOISE' ORDER BY row_id
    """).fetchall()
    con.close()

    s3_added = 0
    s3_skipped = []
    for row_id, crop_id, st, unit_type, script, text, sk, sf, bbox_json in s3_rows:
        clean_txt = (text or "").strip()
        if not clean_txt or clean_txt in ("\\", "-", "?"):
            s3_skipped.append({"row_id": row_id, "reason": "empty_or_symbol"})
            continue
        src_p = find_clean_source(sk, sf)
        if not src_p:
            s3_skipped.append({"row_id": row_id, "reason": "missing_source"})
            continue
        x0, y0, x1, y1 = json.loads(bbox_json)
        with Image.open(src_p) as im:
            im = im.convert("RGB")
            w, h = im.size
            pad = 6
            crop = im.crop((max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad)))
            out_name = f"s3_{row_id}_{crop_id}.jpg"
            crop.save(OUT_IMG / out_name, quality=95)

        # Normalize ASCII digits only for explicit Gujarati-digit rows (preserve printed headers like S14 '314' and ENG words like 'IGiS')
        is_eng_word = any(ch.isascii() and ch.isalpha() for ch in clean_txt)
        is_guj_digit_row = ("ગુજરાતી અંક" in (unit_type or "")) or ("guj" in (unit_type or "").lower())
        final_txt = clean_txt.translate(ASC_TO_GUJ) if (is_guj_digit_row and not is_eng_word) else clean_txt

        records.append({
            "image": f"train_images/{out_name}",
            "era_year": "1971-2026" if sk == "talati" else "step3_color",
            "source": "loop_b_step3_clean_unmarked",
            "row_id": row_id,
            "crop_id": crop_id,
            "unit_type": unit_type,
            "prompt": make_step3_prompt(unit_type, script),
            "text": final_txt,
        })
        s3_added += 1

    # Save JSONL, noise filter & audit
    with OUT_JSONL.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    noise_data = {
        "count": len(noise_rows),
        "crop_ids": [r[1] for r in noise_rows],
        "rows": [
            {"row_id": r[0], "crop_id": r[1], "cluster_id": r[2], "source_file": r[3], "notes": r[4]}
            for r in noise_rows
        ],
    }
    OUT_NOISE.write_text(json.dumps(noise_data, indent=2, ensure_ascii=False), encoding="utf-8")

    # Package clean zip
    if OUT_ZIP.exists():
        OUT_ZIP.unlink()
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(OUT_JSONL, OUT_JSONL.name)
        z.write(OUT_NOISE, OUT_NOISE.name)
        for img_p in sorted(OUT_IMG.glob("*.jpg")):
            z.write(img_p, f"train_images/{img_p.name}")

    audit = {
        "loop_a_copied": la_copied,
        "step3_clean_added": s3_added,
        "step3_skipped": s3_skipped,
        "noise_filter_count": len(noise_rows),
        "total_gold_records": len(records),
        "zip_path": str(OUT_ZIP),
        "zip_bytes": OUT_ZIP.stat().st_size,
        "zero_red_overlays": True,
    }
    OUT_AUDIT.write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(audit, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
