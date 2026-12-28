#!/usr/bin/env python3
"""Compact CPU-Only Document Vision Strategy Engine.

Distills the verified core strategies & metrics from:
- `datalab-to/surya` (0.24.1): 28px grid alignment (`scale_to_fit`), `is_blank_region()`,
  reading-order layout zone slicing before block OCR.
- `datalab-to/chandra` (0.3.0): `MIN_IMAGE_DIM` floor, `detect_repeat_token()` loop guard,
  strict box-normalized `[ymin, xmin, ymax, xmax]` output contract.
- `clovaai/CRAFT-pytorch`: local character-region & horizontal affinity density scoring
  (approximated via directional morphological energy on adaptive ink masks).

Also extracts authentic **vintage paper & ink color palettes** from original scans so
PyMuPDF vector reconstructions preserve the original paper's aged shade cleanly.
"""
import json
import os
import re
from typing import Dict, List, Tuple

import cv2
import numpy as np
from PIL import Image


def scale_to_fit_28(img: Image.Image, max_size: Tuple[int, int] = (2048, 2048), min_dim: int = 1024, grid: int = 28) -> Image.Image:
    """Surya/Chandra-style resize preserving aspect ratio with sides snapped to multiples of 28px."""
    w, h = img.size
    if min(w, h) < min_dim:
        sc_up = min_dim / max(1, min(w, h))
        w, h = int(w * sc_up), int(h * sc_up)
    if w > max_size[0] or h > max_size[1]:
        sc_dn = min(max_size[0] / max(1, w), max_size[1] / max(1, h))
        w, h = int(w * sc_dn), int(h * sc_dn)
    nw = max(grid, round(w / grid) * grid)
    nh = max(grid, round(h / grid) * grid)
    if (nw, nh) == img.size:
        return img
    return img.resize((nw, nh), Image.Resampling.LANCZOS)


def is_blank_region(crop_rgb: np.ndarray, std_thresh: float = 9.0, ink_ratio_thresh: float = 0.004) -> bool:
    """Surya `common/blank.py`-inspired guard: drop empty white/uniform margins before OCR."""
    if crop_rgb.size == 0:
        return True
    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY)
    if float(np.std(gray)) < std_thresh:
        return True
    p85 = float(np.percentile(gray, 85))
    ink = np.sum(gray < max(140.0, p85 - 38.0))
    return bool((ink / max(1, gray.size)) < ink_ratio_thresh)


def craft_like_affinity_score(crop_rgb: np.ndarray) -> Dict[str, float]:
    """Approximate CRAFT character-region & word-affinity density scores using pure OpenCV."""
    if crop_rgb.size == 0:
        return {"char_energy": 0.0, "affinity_score": 0.0, "ink_ratio": 0.0}
    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY)
    bin_inv = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 11)
    # Remove long pure straight borders
    h, w = bin_inv.shape
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, int(w * 0.12)), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(40, int(h * 0.12))))
    grid = cv2.bitwise_or(cv2.morphologyEx(bin_inv, cv2.MORPH_OPEN, hk), cv2.morphologyEx(bin_inv, cv2.MORPH_OPEN, vk))
    ink = cv2.bitwise_and(bin_inv, cv2.bitwise_not(cv2.dilate(grid, np.ones((3, 3), np.uint8))))

    ink_ratio = float(np.count_nonzero(ink)) / max(1, ink.size)
    # Character energy = normalized count of small/medium text strokes
    n_lbl, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    char_blobs = sum(1 for i in range(1, n_lbl) if 4 <= stats[i, 2] <= 180 and 5 <= stats[i, 3] <= 120 and stats[i, 4] >= 10)
    # Horizontal affinity = connected text-line mass after mild horizontal dilation
    h_aff = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 2)), iterations=1)
    n_w, _, wstats, _ = cv2.connectedComponentsWithStats(h_aff, connectivity=8)
    word_groups = sum(1 for i in range(1, n_w) if wstats[i, 2] >= 14 and wstats[i, 3] >= 8 and wstats[i, 4] >= 40)
    aff_ratio = round(char_blobs / max(1.0, word_groups), 2)
    return {
        "char_blobs": int(char_blobs),
        "word_groups": int(word_groups),
        "char_per_word_affinity": aff_ratio,
        "ink_ratio": round(ink_ratio, 4),
    }


def extract_paper_palette(img_rgb: np.ndarray) -> Dict[str, str]:
    """Sample authentic aged paper shade, header tint, border, and ink hex colors from the scan."""
    h, w, _ = img_rgb.shape
    # Sample interior pixels (avoid black scanner edges)
    inner = img_rgb[int(h * 0.08) : int(h * 0.92), int(w * 0.08) : int(w * 0.92)]
    gray = cv2.cvtColor(inner, cv2.COLOR_RGB2GRAY)

    # Background paper = pixels in 70th–94th brightness percentile (warm aged cream/yellow/blue-gray paper)
    p70, p94 = np.percentile(gray, 70), np.percentile(gray, 94)
    paper_mask = (gray >= p70) & (gray <= p94)
    if np.any(paper_mask):
        paper_rgb = np.median(inner[paper_mask], axis=0)
    else:
        paper_rgb = np.array([247, 243, 232], dtype=float)

    # Soften extreme harsh scan casts while preserving authentic aged tint (keep luma >= 224 for crisp reading)
    paper_luma = 0.299 * paper_rgb[0] + 0.587 * paper_rgb[1] + 0.114 * paper_rgb[2]
    if paper_luma < 224:
        boost = 236.0 / max(1.0, paper_luma)
        paper_rgb = np.clip(paper_rgb * boost, 0, 250)
    # Blend 55% sampled vintage tint + 45% warm archival ivory (#FAF6EC)
    paper_final = np.clip(paper_rgb * 0.55 + np.array([250, 246, 236]) * 0.45, 222, 252).astype(int)
    hdr_tint = np.clip(paper_final - np.array([14, 15, 17]), 195, 240).astype(int)
    row_alt = np.clip(paper_final - np.array([6, 6, 8]), 210, 248).astype(int)

    # Ink color = darkest 5% pixels (distinguishes vintage blue-black vs charcoal ink)
    p05 = np.percentile(gray, 5)
    ink_mask = gray <= max(p05, 95)
    if np.any(ink_mask):
        ink_rgb = np.median(inner[ink_mask], axis=0)
        ink_final = np.clip(ink_rgb * 0.65 + np.array([24, 28, 36]) * 0.35, 15, 72).astype(int)
    else:
        ink_final = np.array([28, 32, 42])

    border_rgb = np.clip(ink_final + np.array([28, 28, 30]), 40, 95).astype(int)

    def hx(c): return f"#{int(c[0]):02x}{int(c[1]):02x}{int(c[2]):02x}"
    return {
        "paper_bg_hex": hx(paper_final),
        "header_tint_hex": hx(hdr_tint),
        "row_alt_hex": hx(row_alt),
        "ink_hex": hx(ink_final),
        "border_hex": hx(border_rgb),
        "raw_paper_rgb": [int(v) for v in np.median(inner[paper_mask], axis=0)] if np.any(paper_mask) else [247, 243, 232],
    }


def detect_repeat_or_placeholder(text: str) -> Dict[str, bool]:
    """Chandra `detect_repeat_token()`-inspired guard + placeholder ruler detection."""
    s = (text or "").strip()
    tokens = re.findall(r"[^\s|]+", s)
    has_repeat = False
    if len(tokens) >= 8:
        for i in range(len(tokens) - 5):
            if len(set(tokens[i : i + 6])) == 1:
                has_repeat = True
                break
    only_ruler = bool(re.fullmatch(r"[\s0-9૦-૯|/,-]+", s)) and len(tokens) >= 6 and ("1 2 3 4" in s or "૧ ૨ ૩ ૪" in s)
    return {"repeat_loop": has_repeat, "ruler_placeholder": only_ruler}


def slice_form7_12_zones(raw_jpg: str, out_dir: str) -> Dict:
    """Slice a 7/12 page into crisp 28px-aligned layout blocks + extract palette & CRAFT-lite scores."""
    os.makedirs(out_dir, exist_ok=True)
    with Image.open(raw_jpg) as orig:
        rgb = orig.convert("RGB")
        aligned = scale_to_fit_28(rgb, max_size=(2240, 2240), min_dim=1280)
    rgb_np = np.array(aligned)
    w, h = aligned.size
    palette = extract_paper_palette(rgb_np)

    # 7/12 physical reading-order zone map (normalized x0, y0, x1, y1)
    zones_spec = [
        ("z_top_corners", (0.0, 0.0, 1.0, 0.20)),
        ("z_form7_left", (0.0, 0.14, 0.56, 0.56)),
        ("z_form7_right_rights", (0.48, 0.14, 1.0, 0.56)),
        ("z_form12_upper", (0.0, 0.48, 1.0, 0.78)),
        ("z_form12_lower", (0.0, 0.72, 1.0, 1.0)),
    ]
    zones_out = []
    for zname, (x0, y0, x1, y1) in zones_spec:
        px = (int(w * x0), int(h * y0), int(w * x1), int(h * y1))
        crop = aligned.crop(px)
        c_np = np.array(crop)
        blank = is_blank_region(c_np)
        metrics = craft_like_affinity_score(c_np) if not blank else {"char_blobs": 0, "word_groups": 0, "char_per_word_affinity": 0.0, "ink_ratio": 0.0}
        cp = os.path.join(out_dir, f"{zname}.jpg")
        if not blank:
            crop.save(cp, quality=94)
        zones_out.append({
            "zone": zname,
            "bbox_1000": [round(y0 * 1000), round(x0 * 1000), round(y1 * 1000), round(x1 * 1000)],
            "blank_skipped": blank,
            "metrics": metrics,
            "path": cp.replace("\\", "/") if not blank else "",
        })

    report = {
        "source": raw_jpg.replace("\\", "/"),
        "aligned_size_28": [w, h],
        "palette": palette,
        "zones": zones_out,
    }
    with open(os.path.join(out_dir, "surya_chandra_lite_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    return report


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 3:
        rep = slice_form7_12_zones(sys.argv[1], sys.argv[2])
        print(json.dumps(rep, indent=2, ensure_ascii=False))
