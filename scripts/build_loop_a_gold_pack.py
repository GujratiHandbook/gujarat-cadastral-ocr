#!/usr/bin/env python3
"""
Loop A — Clean Gold-Only Training Pack Builder
  1. Reads colab_talati_round3_clean/ (72 verified rows, green banners already stripped)
  2. Strips [ALGO XX%] / debug tags from target labels
  3. Normalizes ALL digits uniformly to Gujarati script (૦-૯) to stop script-flip hallucinations
  4. Audits colab_talati_round4/ — keeps ONLY rows with real existing image files (skips image=null)
  5. Writes colab_loop_a_gold/loop_a_train_samples.jsonl, loop_a_gold_pack.zip, loop_a_audit.json
"""
import json
import re
import shutil
import zipfile
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
R3_DIR = ROOT / "colab_talati_round3_clean"
R4_DIR = ROOT / "colab_talati_round4"
OUT_DIR = ROOT / "colab_loop_a_gold"
OUT_IMG = OUT_DIR / "train_images"

ASCII_TO_GUJ = str.maketrans("0123456789", "૦૧૨૩૪૫૬૭૮૯")
TAG_RE = re.compile(r"\s*\[(?:ALGO|UNCERTAIN|EYE|HUMAN|CONF)[^\]]*\]\s*", re.IGNORECASE)


def clean_target_text(text: str) -> tuple[str, int, int]:
    """Strip inline meta tags and convert all ASCII digits to Gujarati script."""
    tags_removed = len(TAG_RE.findall(text))
    cleaned = TAG_RE.sub(" ", text)
    ascii_digits = sum(1 for ch in cleaned if ch.isdigit() and "0" <= ch <= "9")
    cleaned = cleaned.translate(ASCII_TO_GUJ)
    cleaned = re.sub(r"\s*\|\s*", " | ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" |")
    return cleaned, tags_removed, ascii_digits


def main():
    if OUT_IMG.exists():
        shutil.rmtree(OUT_IMG)
    OUT_IMG.mkdir(parents=True, exist_ok=True)

    final_records = []
    tags_total = 0
    digits_norm_total = 0
    r3_kept = 0
    r3_skipped = 0
    r4_kept = 0
    r4_skipped_no_img = 0

    # --- 1. Round-3 Clean (72 verified rows) ---
    r3_jsonl = R3_DIR / "talati_round3_samples.jsonl"
    for line in r3_jsonl.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        src_img = R3_DIR / rec["image"]
        if not src_img.exists():
            r3_skipped += 1
            continue
        # Verify image opens cleanly
        Image.open(src_img).verify()
        dst_name = src_img.name
        shutil.copy2(src_img, OUT_IMG / dst_name)
        cleaned_txt, n_tags, n_dig = clean_target_text(str(rec.get("text", "")))
        tags_total += n_tags
        digits_norm_total += n_dig
        final_records.append({
            "image": f"train_images/{dst_name}",
            "era_year": str(rec.get("era_year", "")),
            "source": "r3_human_verified",
            "prompt": str(rec.get("prompt", "Transcribe the Gujarati handwritten revenue row accurately:")),
            "text": cleaned_txt,
        })
        r3_kept += 1

    # --- 2. Round-4 Excel Locked (keep ONLY rows with real existing image files) ---
    r4_jsonl = R4_DIR / "verified_excel_lora_samples.jsonl"
    if r4_jsonl.exists():
        for line in r4_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            img_rel = rec.get("image")
            if not img_rel:
                r4_skipped_no_img += 1
                continue
            src_img = R4_DIR / img_rel
            if not src_img.exists():
                r4_skipped_no_img += 1
                continue
            Image.open(src_img).verify()
            dst_name = f"r4_{src_img.name}"
            shutil.copy2(src_img, OUT_IMG / dst_name)
            raw_txt = str(rec.get("target") or rec.get("text") or "")
            cleaned_txt, n_tags, n_dig = clean_target_text(raw_txt)
            tags_total += n_tags
            digits_norm_total += n_dig
            final_records.append({
                "image": f"train_images/{dst_name}",
                "era_year": str(rec.get("era_year", "")),
                "source": "r4_excel_human_verified",
                "prompt": f"Era/Year: {rec.get('era_year', '')}. Transcribe the Gujarati handwritten revenue row accurately (Survey, AG, HA, Aakar):",
                "text": cleaned_txt,
            })
            r4_kept += 1

    # --- 3. Write clean JSONL + Zip + Verify zero leaks ---
    out_jsonl = OUT_DIR / "loop_a_train_samples.jsonl"
    with out_jsonl.open("w", encoding="utf-8") as f:
        for r in final_records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    zip_path = OUT_DIR / "loop_a_gold_pack.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(out_jsonl, arcname=out_jsonl.name)
        for ip in sorted(OUT_IMG.glob("*")):
            z.write(ip, arcname=f"train_images/{ip.name}")

    # Strict post-build audit
    leak_algo = sum(1 for r in final_records if "[ALGO" in r["text"].upper() or "[UNCERTAIN" in r["text"].upper())
    leak_ascii_digits = sum(1 for r in final_records if any("0" <= c <= "9" for c in r["text"]))
    missing_imgs = sum(1 for r in final_records if not (OUT_DIR / r["image"]).exists())

    audit = {
        "r3_kept": r3_kept,
        "r3_skipped": r3_skipped,
        "r4_kept_with_image": r4_kept,
        "r4_skipped_no_image": r4_skipped_no_img,
        "total_gold_records": len(final_records),
        "meta_tags_stripped": tags_total,
        "ascii_digits_normalized_to_gujarati": digits_norm_total,
        "post_audit_algo_leaks": leak_algo,
        "post_audit_ascii_digit_rows": leak_ascii_digits,
        "post_audit_missing_images": missing_imgs,
        "zip_path": str(zip_path),
        "zip_bytes": zip_path.stat().st_size,
        "sample_rows": final_records[:3],
    }
    (OUT_DIR / "loop_a_audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(audit, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
