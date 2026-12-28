#!/usr/bin/env python3
"""Render all 37 original_docs (PDFs & HEIC/images) into standalone raw_pages/<doc_id>.jpg + CORPUS_MANIFEST.json."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import fitz
from PIL import Image, ImageOps
import pillow_heif

import batch_project as bp

pillow_heif.register_heif_opener()


def render_page_to_jpg(src_path: str, page_num: int, dst_jpg: str, max_side: int = 2600) -> tuple[int, int]:
    """Render 1-indexed PDF page or HEIC/image into an RGB JPEG cleanly."""
    os.makedirs(os.path.dirname(dst_jpg), exist_ok=True)
    if src_path.lower().endswith(".pdf"):
        doc = fitz.open(src_path)
        page = doc[page_num - 1]
        zoom = min(3.0, max_side / max(1.0, max(page.rect.width, page.rect.height)))
        zoom = max(zoom, 2.0)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    else:
        img = ImageOps.exif_transpose(Image.open(src_path)).convert("RGB")
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    img.save(dst_jpg, format="JPEG", quality=92, optimize=True)
    return img.size


def main() -> int:
    jobs = bp.discover_jobs("ujalvav-savani")
    raw_dir = os.path.join(ROOT, "raw_pages")
    os.makedirs(raw_dir, exist_ok=True)
    manifest = []
    rendered = 0
    for j in jobs:
        did = j["doc_id"]
        out_jpg = os.path.join(raw_dir, f"{did}.jpg")
        if not os.path.exists(out_jpg):
            w, h = render_page_to_jpg(j["file"], j["page"], out_jpg)
            rendered += 1
        else:
            with Image.open(out_jpg) as im:
                w, h = im.size
        manifest.append({
            "doc_id": did,
            "rel": j["rel"],
            "page": j["page"],
            "pages": j["pages"],
            "year": j["year"],
            "raw_jpg": os.path.relpath(out_jpg, ROOT).replace("\\", "/"),
            "width": w,
            "height": h,
        })
    man_path = os.path.join(ROOT, "CORPUS_MANIFEST.json")
    with open(man_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, indent=2, ensure_ascii=False)
    print(f"JOBS_TOTAL={len(jobs)} NEWLY_RENDERED={rendered} MANIFEST={man_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
