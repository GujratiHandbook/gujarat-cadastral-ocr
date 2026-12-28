#!/usr/bin/env python3
"""Human-in-the-Loop AnyROR Training Collector (Zero CAPTCHA Bypass).

You browse AnyROR manually in Chrome/Edge and solve every CAPTCHA yourself.
Whenever you take a screenshot to clipboard (Win+Shift+S / PrintScreen) or save
a PDF/PNG/JPG into Downloads, this helper automatically:
  1. Archives the original file under `talati_archive/<era>/<village>/raw/`.
  2. Strips browser chrome & saves a clean 28px-aligned scan.
  3. Extracts word, number, and akshar crops via `word_crop_extractor`.
  4. Logs it into `talati_archive/COLLECTOR_INDEX.json`.
"""
import datetime
import hashlib
import json
import os
import sys
import time
from typing import Set

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from PIL import Image, ImageGrab
import cv2
import numpy as np

import optical_stage0 as os0
import surya_chandra_lite as scl
import word_crop_extractor as wce

try:
    import pymupdf
except ImportError:
    pymupdf = None

ARCHIVE_ROOT = os.path.join(ROOT, "talati_archive")
INDEX_PATH = os.path.join(ARCHIVE_ROOT, "COLLECTOR_INDEX.json")
DOWNLOADS_DIR = os.path.join(os.path.expanduser("~"), "Downloads")
VALID_EXTS = (".png", ".jpg", ".jpeg", ".pdf", ".webp")


def load_index() -> dict:
    if os.path.exists(INDEX_PATH):
        try:
            return json.load(open(INDEX_PATH, encoding="utf-8"))
        except Exception:
            pass
    return {"items": [], "seen_sha": []}


def save_index(idx: dict) -> None:
    os.makedirs(ARCHIVE_ROOT, exist_ok=True)
    with open(INDEX_PATH, "w", encoding="utf-8") as f:
        json.dump(idx, f, indent=2, ensure_ascii=False)


def file_sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def pil_from_source(src_path: str) -> Image.Image:
    if src_path.lower().endswith(".pdf"):
        if pymupdf is None:
            raise RuntimeError("PyMuPDF missing for PDF rendering")
        doc = pymupdf.open(src_path)
        pix = doc[0].get_pixmap(dpi=200, alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        doc.close()
        return img
    return Image.open(src_path).convert("RGB")


def ingest_image(img: Image.Image, era: str, village: str, label: str, idx: dict, raw_sha: str) -> None:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_lbl = "".join(c if c.isalnum() or c in "-_" else "_" for c in (label or "entry"))[:40]
    doc_id = f"{village}_{era}_{safe_lbl}_{ts}"

    base_dir = os.path.join(ARCHIVE_ROOT, era, village, doc_id)
    words_dir = os.path.join(base_dir, "words")
    ak_dir = os.path.join(base_dir, "akshars")
    os.makedirs(words_dir, exist_ok=True)
    os.makedirs(ak_dir, exist_ok=True)

    raw_p = os.path.join(base_dir, "raw_original.png")
    img.save(raw_p)

    stripped, chrome_box = os0.strip_browser_chrome_v11(img)
    aligned = scl.scale_to_fit_28(stripped, max_size=(2240, 2240), min_dim=1280)
    quality = os0.probe_image_quality(aligned)
    clean_pil, _ = os0.apply_adaptive_enhancement(aligned, quality=quality)
    clean_p = os.path.join(base_dir, "clean_aligned.jpg")
    clean_pil.save(clean_p, quality=94)

    palette = scl.extract_paper_palette(np.array(aligned))
    gray = cv2.cvtColor(np.array(clean_pil), cv2.COLOR_RGB2GRAY)
    ink_mask, _ = wce.suppress_ruled_lines(gray)
    words, _ = wce.extract_word_and_akshar_boxes(ink_mask, gray)

    ak_saved = 0
    for wd in words:
        bx0, by0, bx1, by1 = wd["box_px"]
        clean_pil.crop((bx0, by0, bx1, by1)).save(os.path.join(words_dir, f"{wd['id']}.jpg"), quality=94)
        for ai, (ax0, ay0, ax1, ay1) in enumerate(wd.get("akshar_boxes_px") or [], 1):
            if (ax1 - ax0) < 6 or (ay1 - ay0) < 6:
                continue
            clean_pil.crop((max(0, ax0 - 2), max(0, ay0 - 2), min(clean_pil.width, ax1 + 2), min(clean_pil.height, ay1 + 2))).save(
                os.path.join(ak_dir, f"{wd['id']}_a{ai:02d}.jpg"), quality=92
            )
            ak_saved += 1

    rec = {
        "doc_id": doc_id,
        "era": era,
        "village": village,
        "label": label,
        "words": len(words),
        "akshars": ak_saved,
        "palette": palette,
        "chrome_box": list(chrome_box),
        "dir": os.path.relpath(base_dir, ROOT).replace("\\", "/"),
        "saved_at": ts,
    }
    idx["items"].append(rec)
    idx["seen_sha"].append(raw_sha)
    save_index(idx)
    print(f"\a[SAVED] {doc_id} | words={len(words)} | akshars={ak_saved} | bg={palette['paper_bg_hex']}")


def main() -> int:
    os.makedirs(ARCHIVE_ROOT, exist_ok=True)
    print("=" * 60)
    print("  ANYROR MANUAL-CAPTCHA COLLECTOR (100% Sanctioned Local)")
    print("=" * 60)
    era = input("Era/Year folder (default 1971_1975): ").strip() or "1971_1975"
    village = input("Village/Taluka tag (default ujalvav): ").strip().lower() or "ujalvav"
    idx = load_index()
    seen: Set[str] = set(idx.get("seen_sha", []))

    print("\nWorkflow:")
    print("  1. Solve CAPTCHA manually in your browser and open a mutation / 7-12.")
    print("  2. Screenshot with Win+Shift+S (to clipboard) OR Download PDF/PNG/JPG.")
    print("  3. Press ENTER here to save clipboard image (optional label before ENTER),")
    print("     OR type 'd' + ENTER to ingest newest Downloads file, 'q' to quit.\n")

    while True:
        cmd = input(f"[{era}/{village} | total={len(idx['items'])}] Label/ENTER (d=Downloads, q=Quit): ").strip()
        if cmd.lower() == "q":
            print("Done! Index:", INDEX_PATH)
            break
        if cmd.lower() == "d":
            cands = [
                os.path.join(DOWNLOADS_DIR, fn)
                for fn in os.listdir(DOWNLOADS_DIR)
                if fn.lower().endswith(VALID_EXTS)
            ] if os.path.isdir(DOWNLOADS_DIR) else []
            if not cands:
                print("  No PDF/PNG/JPG found in Downloads.")
                continue
            newest = max(cands, key=os.path.getmtime)
            sha = file_sha(newest)
            if sha in seen:
                print("  Already ingested:", os.path.basename(newest))
                continue
            lbl = os.path.splitext(os.path.basename(newest))[0]
            ingest_image(pil_from_source(newest), era, village, lbl, idx, sha)
            seen.add(sha)
            continue

        # Clipboard capture mode
        clip = ImageGrab.grabclipboard()
        if isinstance(clip, Image.Image):
            rgb = clip.convert("RGB")
            sha = hashlib.sha256(rgb.tobytes()).hexdigest()
            if sha in seen:
                print("  Clipboard image already saved — take a new Win+Shift+S screenshot first.")
                continue
            ingest_image(rgb, era, village, cmd or "clip", idx, sha)
            seen.add(sha)
        else:
            print("  No image in clipboard. Use Win+Shift+S first, or type 'd' for Downloads.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
