#!/usr/bin/env python3
"""Create compact, CLAHE/shadow-cleaned optical packets in vision_packets/<doc_id>/ for low-token Direct Vision."""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from PIL import Image, ImageEnhance
import cv2
import numpy as np

import optical_stage0 as os0


def save_crop(img: Image.Image, box_norm: tuple[float, float, float, float], out_path: str, max_side: int = 1600, clahe: bool = False) -> None:
    w, h = img.size
    x0 = max(0, int(w * box_norm[0]))
    y0 = max(0, int(h * box_norm[1]))
    x1 = min(w, int(w * box_norm[2]))
    y1 = min(h, int(h * box_norm[3]))
    if x1 - x0 < 20 or y1 - y0 < 20:
        return
    crop = img.crop((x0, y0, x1, y1))
    if clahe:
        bgr = cv2.cvtColor(np.array(crop), cv2.COLOR_RGB2BGR)
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        cl = cv2.createCLAHE(clipLimit=2.6, tileGridSize=(8, 8)).apply(lab[:, :, 0])
        lab[:, :, 0] = cl
        crop = Image.fromarray(cv2.cvtColor(cv2.cvtColor(lab, cv2.COLOR_LAB2BGR), cv2.COLOR_BGR2RGB))
        crop = ImageEnhance.Contrast(crop).enhance(1.15)
    if max(crop.size) > max_side:
        crop.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    crop.save(out_path, format="JPEG", quality=90, optimize=True)


def prep_doc(doc_id: str) -> dict:
    raw_jpg = os.path.join(ROOT, "raw_pages", f"{doc_id}.jpg")
    if not os.path.exists(raw_jpg):
        raise FileNotFoundError(f"Missing raw page: {raw_jpg}")
    out_dir = os.path.join(ROOT, "vision_packets", doc_id)
    os.makedirs(out_dir, exist_ok=True)

    with Image.open(raw_jpg) as orig:
        rgb = orig.convert("RGB")
        stripped, chrome_box = os0.strip_browser_chrome_v11(rgb)
        quality = os0.probe_image_quality(stripped)
        clean, quality = os0.apply_adaptive_enhancement(stripped, quality=quality)

    grid = os0.detect_table_grid_geometry(clean)
    clean_p = os.path.join(out_dir, "clean_full.jpg")
    full_save = clean.copy()
    if max(full_save.size) > 1800:
        full_save.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    full_save.save(clean_p, format="JPEG", quality=90, optimize=True)

    # Compact overlapping zone bands for crisp Gujarati handwriting reading
    save_crop(clean, (0.0, 0.0, 1.0, 0.38), os.path.join(out_dir, "zone_top_header.jpg"), clahe=(quality.get("recipe") == "faded_ink"))
    save_crop(clean, (0.0, 0.30, 1.0, 0.72), os.path.join(out_dir, "zone_mid_table.jpg"))
    save_crop(clean, (0.0, 0.62, 1.0, 1.0), os.path.join(out_dir, "zone_bottom_crops.jpg"))
    save_crop(clean, (0.62, 0.12, 1.0, 0.90), os.path.join(out_dir, "zone_right_col_clahe.jpg"), clahe=True)

    meta = {
        "doc_id": doc_id,
        "chrome_box": list(chrome_box),
        "quality": quality,
        "grid_counts": {"v_cols": len(grid.get("v_cols", [])), "h_rows": len(grid.get("h_rows", []))},
        "packet_dir": os.path.relpath(out_dir, ROOT).replace("\\", "/"),
    }
    with open(os.path.join(out_dir, "packet_meta.json"), "w", encoding="utf-8") as mf:
        json.dump(meta, mf, indent=2, ensure_ascii=False)
    return meta


def main() -> int:
    ap = argparse.ArgumentParser(description="Build compact optical packets for Direct Vision batches.")
    ap.add_argument("doc_ids", nargs="+", help="One or more doc_ids from CORPUS_MANIFEST.json")
    args = ap.parse_args()
    for did in args.doc_ids:
        m = prep_doc(did)
        print(f"OK {did} | recipe={m['quality']['recipe']} | v={m['grid_counts']['v_cols']} h={m['grid_counts']['h_rows']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
