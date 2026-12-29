#!/usr/bin/env python3
"""
Step 4 Prep: Detect and strip green answer banners from colab_talati_round3/.
Saves a clean copy into colab_talati_round3_clean/ (never overwrites original pack!).
Also builds colab_talati_round3_clean_pack.zip ready for Track A Kaggle T4.
"""
import json
import shutil
import zipfile
from pathlib import Path
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
R3_DIR = ROOT / "colab_talati_round3"
R3_IMG = R3_DIR / "train_images"
OUT_DIR = ROOT / "colab_talati_round3_clean"
OUT_IMG = OUT_DIR / "train_images"


def detect_green_banner_bottom(rgb: np.ndarray) -> int | None:
    """
    Detect the exact dark-green answer banner bar at the TOP of Round-3 crops
    (measured RGB ≈ [22, 101, 53], height ≈ 24-25 px).
    Returns the bottom row y (crop from y onward), or None if no banner exists.
    """
    r = rgb[:, :, 0].astype(np.int16)
    g = rgb[:, :, 1].astype(np.int16)
    b = rgb[:, :, 2].astype(np.int16)
    # Dark green banner: G dominates both R and B strongly, average around [22, 101, 53]
    green_mask = (g - r >= 40) & (g - b >= 25) & (g >= 75) & (g <= 145)
    row_frac = green_mask.mean(axis=1)
    h = rgb.shape[0]
    top_zone = row_frac[: min(h, 60)]
    banner_rows = np.where(top_zone > 0.35)[0]
    if len(banner_rows) < 6:
        return None
    # Contiguous band from top down
    last_y = int(banner_rows[-1])
    # Trim 1 safety pixel below banner border
    cut_y = last_y + 2
    if cut_y >= h - 10:
        return None
    return cut_y


def main():
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_IMG.mkdir(parents=True, exist_ok=True)

    jsonl_in = R3_DIR / "talati_round3_samples.jsonl"
    records = [json.loads(l) for l in jsonl_in.read_text(encoding="utf-8").splitlines() if l.strip()]
    imgs = sorted(R3_IMG.glob("*"))

    print(f"=== ROUND-3 BANNER SCAN ({len(imgs)} images, {len(records)} jsonl rows) ===")
    stripped = 0
    kept_clean = 0
    report = []

    for ip in imgs:
        if ip.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            continue
        im = Image.open(ip).convert("RGB")
        arr = np.array(im)
        cut_y = detect_green_banner_bottom(arr)
        dst = OUT_IMG / ip.name
        if cut_y is not None:
            im.crop((0, cut_y, im.width, im.height)).save(dst, quality=95)
            stripped += 1
            report.append({"file": ip.name, "orig_h": im.height, "new_h": im.height - cut_y, "cut_top_px": cut_y})
            print(f"  [STRIP] {ip.name} | {im.height}px -> {im.height - cut_y}px (cut top {cut_y}px)")
        else:
            shutil.copy2(ip, dst)
            kept_clean += 1

    # Verify all JSONL image references exist in clean output
    missing = 0
    for rec in records:
        p = OUT_DIR / rec["image"]
        if not p.exists():
            missing += 1
            print(f"  [MISSING] {rec['image']}")

    # Copy jsonl + train script
    shutil.copy2(jsonl_in, OUT_DIR / jsonl_in.name)
    train_cell = R3_DIR / "round3_train_cell.py"
    if train_cell.exists():
        shutil.copy2(train_cell, OUT_DIR / train_cell.name)

    # Save clean zip
    zip_path = OUT_DIR / "colab_talati_round3_clean_pack.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(OUT_DIR / jsonl_in.name, arcname=jsonl_in.name)
        for ip in sorted(OUT_IMG.glob("*")):
            z.write(ip, arcname=f"train_images/{ip.name}")

    # Re-scan output images to prove 0 green banners remain!
    remaining = 0
    for ip in sorted(OUT_IMG.glob("*")):
        arr = np.array(Image.open(ip).convert("RGB"))
        if detect_green_banner_bottom(arr) is not None:
            remaining += 1
            print(f"  [WARN] banner still detected in {ip.name}")

    summary = {
        "total_images": len(imgs),
        "banners_stripped": stripped,
        "already_clean": kept_clean,
        "missing_refs": missing,
        "remaining_after_strip": remaining,
        "zip_path": str(zip_path),
        "zip_bytes": zip_path.stat().st_size,
        "stripped_details": report,
    }
    (OUT_DIR / "strip_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[DONE] stripped={stripped} clean={kept_clean} missing={missing} remaining={remaining} zip={zip_path.stat().st_size:,} B")


if __name__ == "__main__":
    main()
