#!/usr/bin/env python3
"""Stage-0 Quality-Adaptive Optical Preprocessing, Grid Topology & Multi-Spectrum Cell Enhancement (V11).

Replaces fixed one-size-fits-all preprocessing with:
1. Image quality probing (illumination gradient, contrast spread, blur, chrome footers).
2. Adaptive illumination normalization + Chrome/print-footer isolation + shadow-free binarization aids.
3. OpenCV vertical/horizontal table grid geometry detection (used for column alignment AND tight cell boxes).
4. Universal 5-panel spectral cell enhancer callable across ALL doc kinds (not just 8-A ledgers).
5. Seamless Stage-0 Google Colab DocRes override (`work_colab_clean.jpg` in optical_archive).
"""
import json
import os
from typing import Dict, List, Optional, Tuple

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError:
    Image = ImageChops = ImageDraw = ImageFilter = ImageFont = ImageOps = None

try:
    import numpy as np
except ImportError:
    np = None

try:
    import cv2
except ImportError:
    cv2 = None


def strip_browser_chrome_v11(img) -> Tuple[object, Tuple[int, int, int, int]]:
    """Strip isolated webpage/browser sidebars & print footers while never clipping real ledger forms."""
    if Image is None:
        return img, (0, 0, 0, 0)
    w, h = img.size
    if w < 240 or h < 240:
        return img, (0, 0, 0, 0)
    sw = 220
    sh = max(64, int(h * sw / float(w)))
    g = img.convert("L").resize((sw, sh), Image.BILINEAR)
    px = g.load()

    def col_white_frac(x: int) -> float:
        return sum(1 for y in range(sh) if px[x, y] >= 240) / float(sh)

    def row_white_frac(y: int, xa: int = 0, xb: int = sw) -> float:
        span = max(1, xb - xa)
        return sum(1 for x in range(xa, xb) if px[x, y] >= 240) / float(span)

    def ink_sum(xa: int, ya: int, xb: int, yb: int) -> int:
        return sum(1 for yy in range(max(0, ya), min(sh, yb)) for xx in range(max(0, xa), min(xb, sw)) if px[xx, yy] < 188)

    tot_ink = max(1, ink_sum(0, 0, sw, sh))
    x0, y0, x1, y1 = 0, 0, sw, sh
    changed = False

    # Left webpage sidebar gutter (>= 3.5% inside x=[10%..45%])
    min_gap = max(6, int(0.035 * sw))
    run: List[int] = []
    for x in range(int(0.10 * sw), int(0.45 * sw)):
        if col_white_frac(x) >= 0.965:
            run.append(x)
        else:
            if len(run) >= min_gap:
                right_ink = ink_sum(run[-1], 0, sw, sh)
                if right_ink / float(tot_ink) >= 0.60 and (sw - run[-1]) >= int(0.40 * sw):
                    x0 = max(0, run[-1] - 2)
                    changed = True
                    break
            run = []

    # Right webpage/print sidebar (e.g. standalone `"Top"` button beyond right rule)
    run = []
    for x in range(sw - 1, int(0.60 * sw), -1):
        if col_white_frac(x) >= 0.965:
            run.append(x)
        else:
            if len(run) >= min_gap:
                body_ink = ink_sum(x0, 0, run[-1], sh)
                beyond_ink = ink_sum(run[-1], 0, sw, sh)
                if 2 <= beyond_ink <= int(0.12 * tot_ink) and body_ink / float(tot_ink) >= 0.60 and (run[-1] - x0) >= int(0.38 * sw):
                    x1 = min(sw, run[-1] + 2)
                    changed = True
                    break
            run = []

    # Thin browser print footer below a clean blank horizontal band (>= 12% of page height so ledger gaps stay intact)
    min_ygap = max(6, int(0.12 * sh))
    y_run: List[int] = []
    for y in range(int(0.55 * sh), int(0.95 * sh)):
        if row_white_frac(y, x0, x1) >= 0.962:
            y_run.append(y)
        else:
            if len(y_run) >= min_ygap:
                above_ink = ink_sum(x0, y0, x1, y_run[0])
                below_ink = ink_sum(x0, y_run[-1], x1, sh)
                below_frac = below_ink / float(tot_ink)
                band_h_frac = (sh - y_run[-1]) / float(sh)
                if below_ink >= 8 and below_frac <= 0.14 and band_h_frac <= 0.16 and above_ink / float(tot_ink) >= 0.58:
                    y1 = min(sh, y_run[0] + 2)
                    changed = True
                    break
            y_run = []

    if not changed:
        return img, (0, 0, 0, 0)
    cx0 = max(0, int(x0 / float(sw) * w))
    cy0 = max(0, int(y0 / float(sh) * h))
    cx1 = min(w, int(x1 / float(sw) * w))
    cy1 = min(h, int(y1 / float(sh) * h))
    if cx1 - cx0 < int(w * 0.35) or cy1 - cy0 < int(h * 0.35):
        return img, (0, 0, 0, 0)
    return img.crop((cx0, cy0, cx1, cy1)), (cx0, cy0, w - cx1, h - cy1)


def probe_image_quality(img_or_path) -> Dict:
    """Measure luminance spread, shadow gradient, blur, and density to select adaptive Stage-0 recipe."""
    default = {
        "recipe": "standard_scan",
        "mean_luma": 190.0,
        "contrast_span": 140.0,
        "shadow_gradient": 18.0,
        "ink_density": 0.05,
    }
    if Image is None or np is None:
        return default
    try:
        im = Image.open(img_or_path).convert("L") if isinstance(img_or_path, str) else img_or_path.convert("L")
        arr = np.array(im.resize((min(600, im.width), max(60, int(im.height * min(600, im.width) / max(1, im.width)))), Image.BILINEAR), dtype=np.float32)
        p05, p95 = float(np.percentile(arr, 5)), float(np.percentile(arr, 95))
        c_span = max(1.0, p95 - p05)
        h, w = arr.shape
        blocks = []
        for by in range(3):
            for bx in range(3):
                patch = arr[by * h // 3 : (by + 1) * h // 3, bx * w // 3 : (bx + 1) * w // 3]
                if patch.size:
                    blocks.append(float(np.percentile(patch, 80)))
        shad = round((max(blocks) - min(blocks)), 1) if len(blocks) >= 2 else 0.0
        ink_dens = round(float(np.mean(arr < (p05 + 0.35 * c_span))), 4)
        mean_luma = round(float(np.mean(arr)), 1)

        if shad >= 34.0:
            recipe = "shadow_norm"
        elif c_span < 105.0:
            recipe = "faded_ink"
        elif c_span >= 155.0 and mean_luma >= 210.0 and shad < 20.0:
            recipe = "clean_digital"
        else:
            recipe = "standard_scan"
        return {
            "recipe": recipe,
            "mean_luma": mean_luma,
            "contrast_span": round(c_span, 1),
            "shadow_gradient": shad,
            "ink_density": ink_dens,
        }
    except Exception:
        return default


def flatten_shadow_illumination(img):
    """Preserve dark/blue handwritten ink while removing uneven phone shadows & fold gradients."""
    if Image is None:
        return img
    try:
        if np is not None and cv2 is not None:
            rgb = np.array(img.convert("RGB"), dtype=np.float32)
            k = max(31, (min(rgb.shape[0], rgb.shape[1]) // 18) | 1)
            bg = cv2.GaussianBlur(rgb, (k, k), 0)
            norm = np.clip((rgb / np.maximum(bg, 12.0)) * 238.0, 0, 255).astype(np.uint8)
            return Image.fromarray(norm, "RGB")
        # Pure-PIL fallback using large BoxBlur luminance division
        w, h = img.size
        rad = max(18, min(w, h) // 28)
        bg = img.filter(ImageFilter.BoxBlur(rad)).convert("RGB")
        if ImageChops is not None:
            # Blend soft contrast-normalized variant cleanly
            inv_diff = ImageChops.difference(bg, img.convert("RGB"))
            clean = ImageChops.invert(inv_diff)
            return Image.blend(ImageOps.autocontrast(img, cutoff=0.4), ImageOps.autocontrast(clean, cutoff=0.4), 0.45)
    except Exception:
        pass
    return ImageOps.autocontrast(img, cutoff=0.5) if ImageOps is not None else img


def apply_adaptive_enhancement(img, quality: Optional[Dict] = None) -> Tuple[object, Dict]:
    """Apply Stage-0 recipe selected by `probe_image_quality` without corrupting crisp scans."""
    q = quality or probe_image_quality(img)
    if Image is None or ImageOps is None:
        return img, q
    recipe = q.get("recipe", "standard_scan")
    out = img.convert("RGB")
    if recipe == "shadow_norm":
        out = flatten_shadow_illumination(out)
        out = ImageOps.autocontrast(out, cutoff=0.5)
        out = out.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=4))
    elif recipe == "faded_ink":
        if cv2 is not None and np is not None:
            lab = cv2.cvtColor(np.array(out), cv2.COLOR_RGB2LAB)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            lab[:, :, 0] = clahe.apply(lab[:, :, 0])
            out = Image.fromarray(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), "RGB")
        out = ImageOps.autocontrast(out, cutoff=0.8)
        out = out.filter(ImageFilter.UnsharpMask(radius=1, percent=80, threshold=3))
    elif recipe == "clean_digital":
        out = ImageOps.autocontrast(out, cutoff=0.2)
    else:
        out = ImageOps.autocontrast(out, cutoff=0.5)
        out = out.filter(ImageFilter.UnsharpMask(radius=1, percent=65, threshold=4))
    return out, q


def detect_table_grid_geometry(
    img_or_path,
    y_band: Tuple[float, float] = (0.14, 0.92),
    surya_json: Optional[Dict] = None,
) -> Dict:
    """Detect all printed vertical column walls (`v_cols`) & horizontal row dividers (`h_rows`), optionally fused with Colab Surya layout."""
    if Image is None or np is None:
        v_s = list((surya_json or {}).get("col_walls") or [])
        h_s = list((surya_json or {}).get("row_walls") or [])
        return {"v_cols": v_s, "h_rows": h_s, "w": 0, "h": 0}
    try:
        im = Image.open(img_or_path).convert("L") if isinstance(img_or_path, str) else img_or_path.convert("L")
        gray = np.array(im)
        h, w = gray.shape
        ya, yb = max(0, int(y_band[0] * h)), min(h, int(y_band[1] * h))
        band = (gray[ya:yb, :] < 155).astype(np.uint8)
        if not band.size:
            return {"v_cols": [], "h_rows": [], "w": w, "h": h}

        def _cluster(idxs, gap: int = 8) -> List[int]:
            groups: List[List[int]] = []
            for p in idxs:
                ip = int(p)
                if not groups or ip - groups[-1][-1] > gap:
                    groups.append([ip])
                else:
                    groups[-1].append(ip)
            return [sum(g) // len(g) for g in groups]

        if cv2 is not None:
            vk = np.ones((max(22, (yb - ya) // 8), 1), np.uint8)
            hk = np.ones((1, max(30, w // 9)), np.uint8)
            v_score = cv2.morphologyEx(band, cv2.MORPH_OPEN, vk).mean(axis=0)
            h_score = cv2.morphologyEx(band, cv2.MORPH_OPEN, hk).mean(axis=1)
        else:
            v_score = band.mean(axis=0)
            h_score = band.mean(axis=1)

        v_cols = _cluster(np.where(v_score > 0.28)[0], gap=max(6, w // 140))
        h_rows = [ya + r for r in _cluster(np.where(h_score > 0.28)[0], gap=max(5, h // 220))]
        if isinstance(surya_json, dict):
            sv = [int(x) for x in (surya_json.get("col_walls") or []) if 0 <= int(x) <= w]
            sh = [int(y) for y in (surya_json.get("row_walls") or []) if 0 <= int(y) <= h]
            if sv:
                v_cols = _cluster(sorted(set(v_cols + sv)), gap=max(6, w // 140))
            if sh:
                h_rows = _cluster(sorted(set(h_rows + sh)), gap=max(5, h // 220))
        return {"v_cols": v_cols, "h_rows": h_rows, "w": w, "h": h}
    except Exception:
        return {"v_cols": [], "h_rows": [], "w": 0, "h": 0}


def snap_cell_bbox_to_columns(
    bbox_px: List[int],
    grid: Dict,
    img_w: int,
    img_h: int,
    tight_word_mode: bool = True,
) -> List[int]:
    """Keep red box centered on a specific doubtful word/cell, snapping edges to nearby printed column walls."""
    x0, y0, x1, y1 = [int(v) for v in bbox_px]
    v_cols = grid.get("v_cols") or []
    h_rows = grid.get("h_rows") or []
    if tight_word_mode and v_cols:
        cx = (x0 + x1) // 2
        left_walls = [vx for vx in v_cols if vx <= cx]
        right_walls = [vx for vx in v_cols if vx >= cx]
        # Snap only if column span is reasonable (1 word/cell width, not whole page!)
        if left_walls and right_walls:
            lw, rw = left_walls[-1], right_walls[0]
            if 28 <= (rw - lw) <= int(img_w * 0.42):
                # Do not blindly blow up tiny token boxes if tight box already fits well inside column
                if (x1 - x0) < 28 or (x0 < lw - 12 or x1 > rw + 12):
                    x0, x1 = max(0, lw + 2), min(img_w, rw - 2)
    if tight_word_mode and h_rows:
        cy = (y0 + y1) // 2
        top_walls = [hy for hy in h_rows if hy <= cy]
        bot_walls = [hy for hy in h_rows if hy >= cy]
        if top_walls and bot_walls and (bot_walls[0] - top_walls[-1]) <= int(img_h * 0.14):
            y0 = max(y0, top_walls[-1] + 2) if (top_walls[-1] - y0) > -24 else y0
            y1 = min(y1, bot_walls[0] - 2) if (y1 - bot_walls[0]) > -24 else y1
    return [
        max(0, min(img_w - 24, x0)),
        max(0, min(img_h - 18, y0)),
        min(img_w, max(x0 + 28, x1)),
        min(img_h, max(y0 + 20, y1)),
    ]


def build_colab_docres_hook(project_dir: str, queued_docs: List[Dict]) -> Optional[str]:
    """Write a Stage-0 Google Colab Free T4 (`DocRes + Surya + Chandra`) manifest when shadowed/faded/hard scans are found."""
    if not project_dir or not queued_docs:
        return None
    os.makedirs(project_dir, exist_ok=True)
    out_p = os.path.join(project_dir, "colab_stage0_queue.json")
    try:
        payload = {
            "stage": "STAGE_0_COLAB_DOCRES_SURYA_CHANDRA",
            "instructions": (
                "Drop outputs under optical_archive/<doc_id>/: "
                "`work_colab_clean.jpg` (DocRes), `surya_layout.json` (Surya 2.5 table/grid), "
                "`chandra_ocr.json` (Chandra-2 Consensus Voter)."
            ),
            "docs": queued_docs,
        }
        with open(out_p, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        return out_p
    except OSError:
        return None
