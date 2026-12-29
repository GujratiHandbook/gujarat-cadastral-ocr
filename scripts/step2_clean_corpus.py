#!/usr/bin/env python3
"""
Step 2 Full Corpus Cleaner — Color-Deconvolution + Sauvola + Gap-Bridging Line Removal
Pure NumPy + Pillow (zero extra dependencies). Non-destructive: writes ONLY to step2_clean/.

Outputs:
  step2_clean/color/<stem>.png            (48 clean binary scans)
  step2_clean/color_deconv/<stem>.png     (48 grayscale ink-deconvolved scans, best for VLMs/DINOv2!)
  step2_clean/talati/<stem>.png           (99 clean binary Talati PNGs)
  step2_clean/verify_sheets/              (spot-check before/after sheets)
  step2_clean/step2_manifest.json         (per-file stats)
"""
import json
import time
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "raw_pages"
TALATI_DIR = ROOT / "talati_archive" / "1971_1975" / "ujalvav"
OUT_DIR = ROOT / "step2_clean"


def color_deconv_ink(rgb: np.ndarray) -> np.ndarray:
    f = rgb.astype(np.float32)
    white = np.percentile(f.reshape(-1, 3), 95, axis=0)
    white = np.clip(white, 180.0, 255.0)
    od = -np.log(np.clip(f / white, 1e-3, 1.0))

    basis = np.array([
        [0.65, 0.55, 0.52],  # blue/black ink
        [0.18, 0.72, 0.67],  # red/purple stamp
        [0.15, 0.35, 0.92],  # yellowed paper tint
    ], dtype=np.float32)
    basis /= np.linalg.norm(basis, axis=1, keepdims=True)
    inv_basis = np.linalg.inv(basis)

    conc = od.reshape(-1, 3) @ inv_basis
    ink = np.clip(conc[:, 0].reshape(rgb.shape[:2]), 0.0, None)
    hi = float(np.percentile(ink, 99.5))
    if hi < 1e-4:
        hi = 1.0
    gray = 255.0 * (1.0 - np.clip(ink / hi, 0.0, 1.0))
    return gray.astype(np.uint8)


def sauvola_threshold(gray: np.ndarray, window: int = 33, k: float = 0.21, r: float = 128.0) -> np.ndarray:
    w = max(5, window | 1)
    pad = w // 2
    img = gray.astype(np.float64)
    padded = np.pad(img, pad, mode="edge")
    ii = np.pad(padded, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    ii2 = np.pad(padded * padded, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)

    h, wd = gray.shape
    s = ii[w:w + h, w:w + wd] - ii[0:h, w:w + wd] - ii[w:w + h, 0:wd] + ii[0:h, 0:wd]
    s2 = ii2[w:w + h, w:w + wd] - ii2[0:h, w:w + wd] - ii2[w:w + h, 0:wd] + ii2[0:h, 0:wd]

    area = float(w * w)
    mean = s / area
    var = np.maximum(s2 / area - mean * mean, 0.0)
    std = np.sqrt(var)
    thresh = mean * (1.0 + k * (std / r - 1.0))
    return np.where(img > thresh, 255, 0).astype(np.uint8)


def _dilate_1d(mask: np.ndarray, radius: int) -> np.ndarray:
    """Fast vectorized 1D horizontal dilation (bridges dashed/broken table lines)."""
    if radius <= 0:
        return mask
    pad = np.pad(mask, ((0, 0), (radius, radius)), mode="constant", constant_values=False)
    out = np.zeros_like(mask, dtype=bool)
    w = mask.shape[1]
    for offset in range(2 * radius + 1):
        out |= pad[:, offset:offset + w]
    return out


def _find_long_runs(mask: np.ndarray, min_len: int) -> np.ndarray:
    h = mask.shape[0]
    out = np.zeros_like(mask, dtype=bool)
    padded = np.pad(mask, ((0, 0), (1, 1)), mode="constant", constant_values=False)
    diff = np.diff(padded.astype(np.int8), axis=1)
    for r in range(h):
        starts = np.where(diff[r] == 1)[0]
        ends = np.where(diff[r] == -1)[0]
        for s, e in zip(starts, ends):
            if (e - s) >= min_len:
                out[r, s:e] = True
    return out


def remove_table_lines(binary: np.ndarray, h_frac: float = 0.25, v_frac: float = 0.20, gap: int = 4) -> tuple[np.ndarray, int]:
    """
    Gap-bridging line removal: detects solid AND broken/dashed H/V table rulings
    while protecting crossing Gujarati strokes/digits.
    """
    ink = binary == 0
    h, w = ink.shape
    h_min = max(60, int(w * h_frac))
    v_min = max(60, int(h * v_frac))

    # Bridge gaps up to 2*gap px for detection only
    h_bridged = _dilate_1d(ink, gap)
    v_bridged = _dilate_1d(ink.T, gap).T

    h_mask = _find_long_runs(h_bridged, h_min) & ink
    v_mask = _find_long_runs(v_bridged.T, v_min).T & ink

    cleaned = ink.copy()
    if h_mask.any():
        pad_y = np.pad(ink, ((4, 4), (0, 0)), mode="constant", constant_values=False)
        crossing_h = pad_y[:-8, :] & pad_y[8:, :]
        cleaned[h_mask & (~crossing_h)] = False
    if v_mask.any():
        pad_x = np.pad(ink, ((0, 0), (4, 4)), mode="constant", constant_values=False)
        crossing_v = pad_x[:, :-8] & pad_x[:, 8:]
        cleaned[v_mask & (~crossing_v)] = False

    removed = int(ink.sum() - cleaned.sum())
    return np.where(cleaned, 0, 255).astype(np.uint8), removed


def make_sheet(panels: list[tuple[str, Image.Image]], max_w: int = 620) -> Image.Image:
    resized = []
    for label, im in panels:
        rgb = im.convert("RGB")
        scale = min(1.0, max_w / float(rgb.width))
        resized.append((label, rgb.resize((max(1, int(rgb.width * scale)), max(1, int(rgb.height * scale))), Image.Resampling.LANCZOS)))
    pad, hdr = 12, 32
    canvas = Image.new("RGB", (sum(i.width for _, i in resized) + pad * (len(resized) + 1), max(i.height for _, i in resized) + hdr + pad), (242, 244, 248))
    draw = ImageDraw.Draw(canvas)
    x = pad
    for label, im in resized:
        draw.text((x + 6, 8), label, fill=(20, 30, 50))
        canvas.paste(im, (x, hdr))
        x += im.width + pad
    return canvas


def main():
    t_all = time.time()
    c_out = OUT_DIR / "color"
    d_out = OUT_DIR / "color_deconv"
    t_out = OUT_DIR / "talati"
    v_out = OUT_DIR / "verify_sheets"
    for d in (c_out, d_out, t_out, v_out):
        d.mkdir(parents=True, exist_ok=True)

    manifest = {"color": [], "talati": []}
    color_files = sorted(RAW_DIR.glob("*.jpg")) + sorted(RAW_DIR.glob("*.png"))
    talati_files = sorted(TALATI_DIR.glob("*.png"))

    print(f"=== STEP 2 FULL CORPUS ({len(color_files)} color + {len(talati_files)} Talati) ===", flush=True)
    saved_v_color = 0
    for idx, src in enumerate(color_files, 1):
        t0 = time.time()
        orig = Image.open(src).convert("RGB")
        rgb = np.array(orig)
        deconv = color_deconv_ink(rgb)
        bin_im = sauvola_threshold(deconv, window=35, k=0.22)
        clean_im, removed = remove_table_lines(bin_im, h_frac=0.25, v_frac=0.20, gap=4)
        ms = int((time.time() - t0) * 1000)

        stem = src.stem
        Image.fromarray(deconv).save(d_out / f"{stem}.png")
        Image.fromarray(clean_im).save(c_out / f"{stem}.png")
        ink_pct = round(100.0 * float((clean_im == 0).mean()), 2)
        manifest["color"].append({
            "file": src.name, "size": f"{rgb.shape[1]}x{rgb.shape[0]}",
            "ink_pct": ink_pct, "lines_px_removed": removed, "ms": ms,
        })
        if saved_v_color < 2 or "IMG_4991" in src.name:
            make_sheet([
                (f"ORIG ({src.name[-28:]})", orig),
                ("COLOR-DECONV (INK)", Image.fromarray(deconv)),
                ("SAUVOLA + GAP-LINE-REMOVED", Image.fromarray(clean_im)),
            ]).save(v_out / f"verify_color_{idx:02d}_{stem[-24:]}.png")
            saved_v_color += 1
        if idx % 12 == 0 or idx == len(color_files):
            print(f"  [COLOR] {idx}/{len(color_files)} done ({int(time.time()-t_all)}s elapsed)", flush=True)

    for idx, src in enumerate(talati_files, 1):
        t0 = time.time()
        orig = Image.open(src).convert("RGB")
        gray = np.array(orig.convert("L"))
        bin_im = sauvola_threshold(gray, window=31, k=0.20)
        clean_im, removed = remove_table_lines(bin_im, h_frac=0.25, v_frac=0.20, gap=4)
        ms = int((time.time() - t0) * 1000)

        stem = src.stem
        Image.fromarray(clean_im).save(t_out / f"{stem}.png")
        ink_pct = round(100.0 * float((clean_im == 0).mean()), 2)
        manifest["talati"].append({
            "file": src.name, "size": f"{gray.shape[1]}x{gray.shape[0]}",
            "ink_pct": ink_pct, "lines_px_removed": removed, "ms": ms,
        })
        if "nondh_124" in src.name:
            make_sheet([
                (f"ORIG ({src.name})", orig),
                ("SAUVOLA", Image.fromarray(bin_im)),
                ("SAUVOLA + GAP-LINE-REMOVED", Image.fromarray(clean_im)),
            ]).save(v_out / f"verify_talati_{stem}.png")
        if idx % 33 == 0 or idx == len(talati_files):
            print(f"  [TALATI] {idx}/{len(talati_files)} done ({int(time.time()-t_all)}s elapsed)", flush=True)

    total_s = round(time.time() - t_all, 1)
    manifest["summary"] = {
        "color_count": len(manifest["color"]),
        "talati_count": len(manifest["talati"]),
        "total_color_lines_px_removed": sum(r["lines_px_removed"] for r in manifest["color"]),
        "total_talati_lines_px_removed": sum(r["lines_px_removed"] for r in manifest["talati"]),
        "total_seconds": total_s,
    }
    (OUT_DIR / "step2_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[DONE] {manifest['summary']}", flush=True)


if __name__ == "__main__":
    main()
