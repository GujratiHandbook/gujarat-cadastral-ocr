#!/usr/bin/env python3
"""Year-wise Handwritten Line, Word/Number, and Akshar Crop Extractor.

Combines:
1. Stage-0 optical cleanup (chrome strip + shadow/CLAHE clean via `optical_stage0.py`).
2. Morphological ruled-line suppression (horizontal/vertical register grid removal).
3. Multi-level segmentation: Lines -> Word/Number Tokens -> Character/Digit Clusters (Akshar).
4. Clusters output under `writer_datasets/<era>/<doc_id>/` for Talati writer-style 4-bit LoRA training.
"""
import argparse
import json
import os
import sys
from typing import Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import optical_stage0 as os0


def suppress_ruled_lines(gray: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Produce clean ink binary mask with long vertical/horizontal register lines suppressed."""
    # Adaptive threshold captures both faded pencil and ballpoint/fountain ink
    bin_inv = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 12
    )
    h, w = bin_inv.shape
    # Only long continuous ruled lines (>80px H or >70px V) are treated as register borders
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(55, int(w * 0.06)), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(55, int(h * 0.06))))
    h_lines = cv2.morphologyEx(bin_inv, cv2.MORPH_OPEN, hk, iterations=1)
    v_lines = cv2.morphologyEx(bin_inv, cv2.MORPH_OPEN, vk, iterations=1)
    grid_mask = cv2.bitwise_or(h_lines, v_lines)
    grid_mask = cv2.dilate(grid_mask, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)), iterations=1)
    ink_only = cv2.bitwise_and(bin_inv, cv2.bitwise_not(grid_mask))
    # Despeckle 1-2px noise
    ink_only = cv2.morphologyEx(ink_only, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return ink_only, grid_mask


def extract_word_and_akshar_boxes(ink_mask: np.ndarray, gray: np.ndarray, min_area: int = 36) -> Tuple[List[Dict], List[Dict]]:
    """Segment ink mask into clean Word/Number boxes (filtering paper stains & line remnants) + Akshar sub-boxes."""
    h, w = ink_mask.shape
    k_word = cv2.getStructuringElement(cv2.MORPH_RECT, (13, 2))
    word_dil = cv2.dilate(ink_mask, k_word, iterations=1)
    n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(word_dil, connectivity=8)

    words = []
    for lbl in range(1, n_lbl):
        x, y, bw, bh, area = [int(v) for v in stats[lbl]]
        if bw < 11 or bh < 11 or area < min_area:
            continue
        if bw > w * 0.28 or bh > h * 0.14:
            continue
        # Drop pure horizontal/vertical thin border line remnants
        if (bw / max(1, bh) > 7.5 and bh < 16) or (bh / max(1, bw) > 5.5 and bw < 16):
            continue

        sub_mask = ink_mask[y : y + bh, x : x + bw]
        nz = cv2.findNonZero(sub_mask)
        if nz is None or len(nz) < 18:
            continue
        rx, ry, rw, rh = cv2.boundingRect(nz)
        tx0, ty0 = max(0, x + rx - 4), max(0, y + ry - 4)
        tx1, ty1 = min(w, x + rx + rw + 4), min(h, y + ry + rh + 4)
        cw, ch = tx1 - tx0, ty1 - ty0
        if cw < 12 or ch < 12:
            continue
        if (cw / max(1, ch) > 7.5 and ch < 16) or (ch / max(1, cw) > 5.5 and cw < 16):
            continue

        # Reject paper smudges / faint coffee stains: real pen ink has clear local contrast against crop paper
        g_patch = gray[ty0:ty1, tx0:tx1]
        p5, p90 = float(np.percentile(g_patch, 5)), float(np.percentile(g_patch, 90))
        dark_px = int(np.sum(g_patch < max(150.0, p90 - 42.0)))
        if (p90 - p5) < 48.0 or dark_px < 16:
            continue

        sub_ink = ink_mask[ty0:ty1, tx0:tx1]
        sub_d = cv2.dilate(sub_ink, np.ones((2, 2), np.uint8), iterations=1)
        an, _, astats, _ = cv2.connectedComponentsWithStats(sub_d, connectivity=8)
        akshar_boxes = []
        for al in range(1, an):
            ax, ay, aw, ah, aarea = [int(v) for v in astats[al]]
            if aw >= 4 and ah >= 5 and aarea >= 10:
                akshar_boxes.append([tx0 + ax, ty0 + ay, tx0 + ax + aw, ty0 + ay + ah])
        akshar_boxes.sort(key=lambda b: b[0])
        if not akshar_boxes or len(akshar_boxes) > 35:
            continue

        words.append({
            "box_px": [tx0, ty0, tx1, ty1],
            "bbox_1000": [
                round(ty0 * 1000 / h),
                round(tx0 * 1000 / w),
                round(ty1 * 1000 / h),
                round(tx1 * 1000 / w),
            ],
            "akshar_count": len(akshar_boxes),
            "akshar_boxes_px": akshar_boxes,
        })

    words.sort(key=lambda d: (d["box_px"][1] // 26, d["box_px"][0]))
    for idx, wd in enumerate(words, 1):
        wd["id"] = f"w_{idx:03d}"
    return words, []


def build_contact_sheet(words: List[Dict], src_rgb: np.ndarray, out_sheet: str, max_items: int = 84) -> None:
    """Render a clean labeled grid of cropped handwritten words & digits for human inspection."""
    items = words[:max_items]
    cols = 6
    cell_w, cell_h = 220, 96
    rows = max(1, (len(items) + cols - 1) // cols)
    canvas = Image.new("RGB", (cols * cell_w + 20, rows * cell_h + 64), (248, 250, 252))
    d = ImageDraw.Draw(canvas)
    try:
        f_title = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 22)
        f_lbl = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 13)
    except Exception:
        f_title = f_lbl = ImageFont.load_default()
    d.rectangle([0, 0, canvas.width, 44], fill=(15, 23, 42))
    d.text((16, 10), f"Auto-Segmented Word / Number / Akshar Crops ({len(words)} detected; showing {len(items)})", fill=(255, 255, 255), font=f_title)

    pil_src = Image.fromarray(src_rgb)
    for i, wd in enumerate(items):
        r, c = divmod(i, cols)
        x0, y0 = 10 + c * cell_w, 54 + r * cell_h
        d.rectangle([x0 + 3, y0 + 3, x0 + cell_w - 5, y0 + cell_h - 5], fill=(255, 255, 255), outline=(148, 163, 184), width=1)
        bx0, by0, bx1, by1 = wd["box_px"]
        crop = pil_src.crop((bx0, by0, bx1, by1))
        sc = min((cell_w - 20) / max(1, crop.width), (cell_h - 32) / max(1, crop.height), 2.5)
        nw, nh = max(1, int(crop.width * sc)), max(1, int(crop.height * sc))
        crop_r = crop.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas.paste(crop_r, (x0 + (cell_w - nw) // 2, y0 + 22 + (cell_h - 28 - nh) // 2))
        d.text((x0 + 8, y0 + 6), f"{wd['id']} (ak:{wd['akshar_count']})", fill=(30, 58, 138), font=f_lbl)
    canvas.save(out_sheet, quality=92)


def process_doc(doc_id: str, year: str, max_sheet: int = 84, save_akshars: bool = True) -> Dict:
    raw_jpg = os.path.join(ROOT, "raw_pages", f"{doc_id}.jpg")
    if not os.path.exists(raw_jpg):
        raise FileNotFoundError(raw_jpg)
    era = year or "unknown_era"
    out_dir = os.path.join(ROOT, "writer_datasets", era, doc_id)
    words_dir = os.path.join(out_dir, "words")
    ak_dir = os.path.join(out_dir, "akshars")
    os.makedirs(words_dir, exist_ok=True)
    if save_akshars:
        os.makedirs(ak_dir, exist_ok=True)

    with Image.open(raw_jpg) as orig:
        rgb_pil = orig.convert("RGB")
        stripped, chrome_box = os0.strip_browser_chrome_v11(rgb_pil)
        quality = os0.probe_image_quality(stripped)
        clean_pil, quality = os0.apply_adaptive_enhancement(stripped, quality=quality)

    rgb_np = np.array(clean_pil)
    gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
    ink_mask, _ = suppress_ruled_lines(gray)
    words, _ = extract_word_and_akshar_boxes(ink_mask, gray)

    ak_saved = 0
    for wd in words:
        bx0, by0, bx1, by1 = wd["box_px"]
        crop = clean_pil.crop((bx0, by0, bx1, by1))
        wp = os.path.join(words_dir, f"{wd['id']}.jpg")
        crop.save(wp, quality=94)
        wd["crop_rel"] = os.path.relpath(wp, ROOT).replace("\\", "/")
        if save_akshars:
            ak_rels = []
            for ai, (ax0, ay0, ax1, ay1) in enumerate(wd.get("akshar_boxes_px") or [], 1):
                if (ax1 - ax0) < 6 or (ay1 - ay0) < 6:
                    continue
                ac = clean_pil.crop((max(0, ax0 - 2), max(0, ay0 - 2), min(clean_pil.width, ax1 + 2), min(clean_pil.height, ay1 + 2)))
                ap_p = os.path.join(ak_dir, f"{wd['id']}_a{ai:02d}.jpg")
                ac.save(ap_p, quality=92)
                ak_rels.append(os.path.relpath(ap_p, ROOT).replace("\\", "/"))
                ak_saved += 1
            wd["akshar_rels"] = ak_rels

    sheet_p = os.path.join(out_dir, "word_crops_preview.jpg")
    build_contact_sheet(words, rgb_np, sheet_p, max_items=max_sheet)

    idx_p = os.path.join(out_dir, "crops_index.json")
    summary = {
        "doc_id": doc_id,
        "era_year": era,
        "chrome_box": list(chrome_box),
        "clean_size": list(clean_pil.size),
        "word_count": len(words),
        "akshar_total": sum(w["akshar_count"] for w in words),
        "akshar_crops_saved": ak_saved,
        "preview_sheet": os.path.relpath(sheet_p, ROOT).replace("\\", "/"),
        "words": words,
    }
    with open(idx_p, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract year-clustered word/number/akshar handwriting crops.")
    ap.add_argument("doc_id", nargs="?", default="", help="Single doc_id or omit with --all")
    ap.add_argument("--all", action="store_true", help="Process all 48 docs from CORPUS_MANIFEST.json + extracted_json inferred_year")
    ap.add_argument("--year", default="1971")
    ap.add_argument("--preview-max", type=int, default=84)
    ap.add_argument("--no-akshars", action="store_true")
    args = ap.parse_args()

    if args.all:
        manifest = json.load(open(os.path.join(ROOT, "CORPUS_MANIFEST.json"), encoding="utf-8"))
        era_stats = {}
        all_docs = []
        for item in manifest:
            did = item["doc_id"]
            yr = item.get("year", "")
            ej = os.path.join(ROOT, "extracted_json", f"{did}.json")
            if not yr and os.path.exists(ej):
                try:
                    yr = str(json.load(open(ej, encoding="utf-8")).get("_meta", {}).get("inferred_year") or "").strip()
                except Exception:
                    pass
            res = process_doc(did, yr or "unknown_era", max_sheet=args.preview_max, save_akshars=not args.no_akshars)
            e = res["era_year"]
            st = era_stats.setdefault(e, {"docs": 0, "words": 0, "akshars": 0})
            st["docs"] += 1
            st["words"] += res["word_count"]
            st["akshars"] += res["akshar_crops_saved"]
            all_docs.append({"doc_id": did, "era": e, "words": res["word_count"], "akshars": res["akshar_crops_saved"]})
            print(f"OK [{e}] {did[:58]} words={res['word_count']} akshars={res['akshar_crops_saved']}")
        ds_sum = os.path.join(ROOT, "writer_datasets", "DATASET_SUMMARY.json")
        with open(ds_sum, "w", encoding="utf-8") as sf:
            json.dump({"era_stats": era_stats, "docs": all_docs}, sf, indent=2, ensure_ascii=False)
        print("ALL_DONE_ERA_STATS:", json.dumps(era_stats, ensure_ascii=False))
        return 0

    if not args.doc_id:
        ap.error("Provide doc_id or --all")
    res = process_doc(args.doc_id, args.year, max_sheet=args.preview_max, save_akshars=not args.no_akshars)
    print(f"CROPPED_OK doc={res['doc_id']} era={res['era_year']} words={res['word_count']} akshar_crops={res['akshar_crops_saved']} sheet={res['preview_sheet']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
