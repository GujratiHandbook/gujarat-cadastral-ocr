#!/usr/bin/env python3
"""Cumulative Master Gujarati Interactive Excel (.xlsx) Human-Eye Review Builder & Importer.

Zero external Excel dependencies (pure Python stdlib OOXML `zipfile` + `xml.etree.ElementTree` + optional `PIL`).
Maintains ONE cumulative workbook (`INTELDOC_HUMAN_REVIEW.xlsx`) across 1-doc tests, 3-doc runs, and full
corpus batches WITHOUT overwriting previously filled human answers:
1. `સમીક્ષા_યાદી` (Master Review Queue): Cumulative row-by-row queue with clickable Original Doc link,
   zoomed RED-highlighted row crop, System Read vs AI guess, Gujarati/English/Hinglish yellow answer boxes,
   and dedicated Phase-2 Fixability dropdown + Reasoning Clue box.
2. `પૂરા_પાના_ફોટા` (Full_Pages): Full document scans with numbered RED boxes (`R01`, `R02`...) matching
   `સમીક્ષા_યાદી` + clickable source doc links.
3. `સારાંશ_અને_માર્ગદર્શન` (Summary & Gujarati Guide): Live review counts + simple usage steps.
"""
import datetime
import io
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
WS = os.environ.get("INTEL_WORKSPACE", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, TOOLS_DIR)

import inteldoc

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = ImageDraw = None

EMU_PER_PX = 9525
NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"

STATUS_CHOICES = [
    "બાકી (Pending)",
    "સુધારેલ (Corrected)",
    "AI સાચું (Confirmed)",
    "તલાટી ગણતરી ભૂલ (Talati Calc Error)",
    "મને અસ્પષ્ટ - Phase 2",
    "અવાચ્ય (Unreadable)",
]
PHASE2_CHOICES = [
    "નક્કી નથી",
    "હા - 1953-2016 અન્ય ડોક થી Phase 2",
    "હા - મોંઘી/વારસાઈ ટ્રી થી Phase 2",
    "હા - કેનાલ/પ્રમોલગેશન તપાસ",
    "ના - આ પાને ઉકેલાયું",
]

_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\r\xefF\xb8\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _xml_safe(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(s or ""))


def _col_letter(idx: int) -> str:
    out = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _col_index(col_letters: str) -> int:
    idx = 0
    for ch in col_letters.upper():
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _translate_doubt_gujarati(evidence: str, raw_s: str, top1: str) -> str:
    tags = []
    low = (evidence + " " + raw_s + " " + top1).lower()
    if "ag_unparsed" in low:
        tags.append("એ.ગુ. અંક અસ્પષ્ટ / ભૂલ")
    if "ha_unparsed" in low:
        tags.append("હેક.આર અંક અસ્પષ્ટ")
    if "aakar_anomaly" in low or "aakar" in low:
        tags.append("આકાર શંકાસ્પદ")
    if "column_shift" in low:
        tags.append("ખાના બદલાયા (Col Shift)")
    if "chek" in low or "[struck" in low:
        tags.append("છેકછાક (Pen Strike)")
    if "[uncertain" in low or "[human-check" in low:
        tags.append("અસ્પષ્ટ અક્ષર/અંક")
    if "mismatch" in low or "vert_" in low or "talati" in low:
        tags.append("ગણતરી / કુલ સરવાળો ખૂટે")
    base = " | ".join(tags) if tags else "ઓછો વિશ્વાસ (<85%)"
    return f"{base}\n({evidence[:75]})" if evidence else base


_ORIG_MAP_CACHE = None


def _get_orig_path_map(pdir: str) -> Dict[str, str]:
    global _ORIG_MAP_CACHE
    if _ORIG_MAP_CACHE is not None:
        return _ORIG_MAP_CACHE
    merged = {}
    for cand in (os.path.join(TOOLS_DIR, "savani_orig_paths.json"), os.path.join(pdir, "orig_paths.json")):
        if os.path.exists(cand):
            try:
                merged.update(json.load(open(cand, encoding="utf-8")))
            except Exception:
                pass
    _ORIG_MAP_CACHE = merged
    return merged


def _orig_doc_rel_link(source_path: str, doc_id: str, pdir: str = "") -> str:
    """Resolve exact Windows-relative link inside MINCHI FOLDER (`original_docs\\...` or direct filename)."""
    sp = (source_path or "").replace("\\", "/").strip()
    sp_clean = re.sub(r"^ખોલો:\s*", "", sp)
    rel = sp_clean.split("/raw_corpus/", 1)[1].lstrip("/") if "/raw_corpus/" in sp_clean else (os.path.basename(sp_clean) or doc_id)
    omap = _get_orig_path_map(pdir)
    if omap:
        did_base = re.sub(r"__?p\d+$", "", doc_id or "", flags=re.I)
        cands = (rel, os.path.basename(rel), os.path.splitext(rel)[0], os.path.splitext(os.path.basename(rel))[0], doc_id, did_base)
        for cand_s in cands:
            k = re.sub(r"[^a-z0-9]+", "", cand_s.lower())
            if k in omap:
                return omap[k]
    if "/raw_corpus/" in sp_clean:
        return "original_docs\\" + rel.replace("/", "\\")
    return rel


def _compute_mark_box(
    bbox: Optional[List[int]],
    row_idx: int,
    total_rows: int,
    orig_w: int,
    orig_h: int,
    body_band: Optional[List[float]] = None,
) -> Tuple[int, int, int, int]:
    if bbox and len(bbox) == 4:
        x0, y0, x1, y1 = [int(v) for v in bbox]
        return (
            max(0, min(orig_w - 10, x0)),
            max(0, min(orig_h - 10, y0)),
            min(orig_w, max(x0 + 16, x1)),
            min(orig_h, max(y0 + 16, y1)),
        )
    if row_idx == 0:
        cy = int(0.80 * orig_h)
        half_h = max(24, int(orig_h * 0.045))
        return (int(orig_w * 0.04), max(4, cy - half_h), int(orig_w * 0.78), min(orig_h - 4, cy + half_h))
    top_f, bot_f = (float(body_band[0]), float(body_band[1])) if (body_band and len(body_band) == 2 and body_band[1] > body_band[0]) else (0.39, 0.77)
    frac = (max(1, row_idx) - 0.5) / float(max(1, total_rows))
    cy = int((top_f + (bot_f - top_f) * frac) * orig_h)
    half_h = max(24, int(orig_h * max(0.028, min(0.055, (bot_f - top_f) / max(3.0, total_rows * 1.8)))))
    return (int(orig_w * 0.04), max(4, cy - half_h), int(orig_w * 0.78), min(orig_h - 4, cy + half_h))


def _draw_badge(draw, xy: Tuple[int, int], text: str, fill=(211, 47, 47), scale: float = 1.0):
    x, y = xy
    bw = max(int(44 * scale), int((len(text) * 10 + 14) * scale))
    bh = max(20, int(26 * scale))
    draw.rectangle([x, y, x + bw, y + bh], fill=fill)
    draw.text((x + int(7 * scale), y + int(6 * scale)), text, fill=(255, 255, 255))


def _rotated_rect_poly(box: Tuple[int, int, int, int], angle_deg: float, pad: int = 3) -> List[Tuple[float, float]]:
    import math
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    hw, hh = (x1 - x0) / 2.0 + pad, (y1 - y0) / 2.0 + pad
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return [(cx + dx * c - dy * s, cy + dx * s + dy * c) for dx, dy in corners]


def _draw_dynamic_highlight(
    draw,
    box: Tuple[int, int, int, int],
    target_scope: str = "row",
    angle_deg: float = 0.0,
    polygon: Optional[List[Tuple[float, float]]] = None,
    width: int = 4,
    color=(229, 57, 53),
):
    """
    Dynamic orientation-aware red highlighter:
      - akshar / digit / token -> tight red ellipse/circle strictly around that char/digit
      - word / cell            -> tight rounded red box (or rotated polygon if slanted)
      - line / row             -> tight oriented polygon / rounded band matching text slant
      - custom polygon         -> exact closed contour for tilted/non-straight citations
    """
    if polygon and len(polygon) >= 3:
        draw.polygon(polygon, outline=color, width=width)
        return
    if abs(angle_deg) > 0.5:
        pts = _rotated_rect_poly(box, angle_deg, pad=3)
        draw.polygon(pts, outline=color, width=width)
        return
    x0, y0, x1, y1 = box
    scope = (target_scope or "row").lower()
    if scope in ("akshar", "digit", "char", "token"):
        pad_x, pad_y = 4, 4
        draw.ellipse([x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y], outline=color, width=width)
    elif scope in ("word", "cell"):
        draw.rounded_rectangle([x0 - 2, y0 - 2, x1 + 2, y1 + 2], radius=6, outline=color, width=width)
    else:
        draw.rounded_rectangle([x0, y0, x1, y1], radius=4, outline=color, width=max(2, width - 1))


def _render_crop_assets(
    img_path: str,
    bbox: Optional[List[int]],
    rid: str,
    out_popup_jpg: str = "",
    from_strip: bool = False,
    row_idx: int = 1,
    total_rows: int = 1,
    body_band: Optional[List[float]] = None,
    target_scope: str = "row",
    target_label: str = "",
    angle_deg: float = 0.0,
    polygon: Optional[List[Tuple[float, float]]] = None,
) -> Tuple[bytes, int, int]:
    if Image is None or not img_path or not os.path.exists(img_path):
        if out_popup_jpg:
            os.makedirs(os.path.dirname(os.path.abspath(out_popup_jpg)), exist_ok=True)
            open(out_popup_jpg, "wb").write(_TINY_PNG)
        return _TINY_PNG, 240, 80
    im = Image.open(img_path).convert("RGB")
    inner_box: Optional[Tuple[int, int, int, int]] = None
    has_real_bbox = bool(bbox and len(bbox) == 4)
    has_poly = bool(polygon and len(polygon) >= 3)
    scope_low = (target_scope or "row").lower()
    is_targeted = scope_low in ("cell", "token", "word", "akshar", "digit", "char")
    oversized_bbox = False
    if has_real_bbox and is_targeted:
        bx0, by0, bx1, by1 = [int(v) for v in bbox]
        box_area = max(1, abs(bx1 - bx0) * abs(by1 - by0))
        page_area = max(1, im.width * im.height)
        if (box_area / float(page_area)) > 0.12:
            # Guardrail: refuse to draw a giant lazy box (>12% of page) for a single word/cell!
            oversized_bbox = True
            has_real_bbox = False
    if from_strip:
        crop = im.crop((0, 0, im.width, max(60, int(im.height * 0.22))))
    elif has_real_bbox:
        x0, y0, x1, y1 = [int(v) for v in bbox]
        bw, bh = max(24, x1 - x0), max(18, y1 - y0)
        if is_targeted:
            pad_x = max(120, int(bw * 1.15))
            pad_y = max(40, int(bh * 1.05))
            cx0 = max(0, x0 - pad_x)
            cy0 = max(0, y0 - pad_y)
            cx1 = min(im.width, x1 + pad_x)
            cy1 = min(im.height, y1 + pad_y)
        else:
            cx0 = max(0, x0 - 24)
            cy0 = max(0, y0 - 16)
            cx1 = min(im.width, max(x0 + 48, x1 + 28, int(im.width * 0.68) if (x0 < im.width * 0.45 and (x1 - x0) < im.width * 0.45) else x1 + 28))
            cy1 = min(im.height, max(y0 + 36, y1 + 18))
        crop = im.crop((cx0, cy0, cx1, cy1))
        inner_box = (max(4, x0 - cx0), max(4, y0 - cy0), min(crop.width - 4, x1 - cx0), min(crop.height - 4, y1 - cy0))
        if has_poly:
            polygon = [(px - cx0, py - cy0) for px, py in polygon]
    elif oversized_bbox:
        # Show the area for human context, but do NOT draw a misleading giant red rectangle
        x0, y0, x1, y1 = [int(v) for v in bbox]
        crop = im.crop((max(0, x0 - 20), max(0, y0 - 20), min(im.width, x1 + 20), min(im.height, y1 + 20)))
        inner_box = None
    else:
        # Honest fallback: crop the estimated band for human sight, but do NOT draw a fake red box!
        fx0, fy0, fx1, fy1 = _compute_mark_box(None, row_idx, max(1, total_rows), im.width, im.height, body_band=body_band)
        pad_y = max(30, int((fy1 - fy0) * 0.55))
        cx0 = max(0, fx0 - 20)
        cy0 = max(0, fy0 - pad_y)
        cx1 = min(im.width, fx1 + 36)
        cy1 = min(im.height, fy1 + pad_y)
        crop = im.crop((cx0, cy0, cx1, cy1))
        inner_box = None

    # High-res popup JPEG (~1120px wide) with dynamic oriented red highlight ONLY when real bbox/polygon exists
    if out_popup_jpg:
        os.makedirs(os.path.dirname(os.path.abspath(out_popup_jpg)), exist_ok=True)
        pop_w = 1120
        pop_h = max(160, int(crop.height * pop_w / max(1, crop.width)))
        head_h = 36
        pop_body = crop.resize((pop_w, pop_h), Image.LANCZOS)
        pop_im = Image.new("RGB", (pop_w, pop_h + head_h), (255, 255, 255))
        pop_im.paste(pop_body, (0, head_h))
        dp = ImageDraw.Draw(pop_im)
        hdr_color = (183, 28, 28) if (has_real_bbox or has_poly) else (180, 120, 0)
        dp.rectangle([0, 0, pop_w - 1, head_h - 1], fill=hdr_color)
        # Keep PIL bitmap-font banner strictly ASCII so Gujarati never renders as □□□ tofu boxes!
        safe_lbl = re.sub(r"[^\x20-\x7E]+", "", str(target_label or "")).strip()
        if oversized_bbox:
            lbl_txt = f"{rid} - OVERSIZED_BBOX (>12% PAGE) - NEEDS PINPOINT LOC" + (f" ({safe_lbl})" if safe_lbl else "")
        elif is_targeted and safe_lbl and (has_real_bbox or has_poly):
            lbl_txt = f"{rid} - TARGET ({safe_lbl}) - ZOOM"
        elif has_real_bbox or has_poly:
            lbl_txt = f"{rid} - ZOOM"
        else:
            lbl_txt = f"{rid} - NO-BBOX (NEEDS EXACT LOC)"
        dp.text((14, 11), lbl_txt, fill=(255, 255, 255))
        if inner_box:
            sx, sy = pop_w / float(max(1, crop.width)), pop_h / float(max(1, crop.height))
            ix0 = min(pop_w - 18, max(6, int(inner_box[0] * sx)))
            iy0 = min(pop_h + head_h - 18, head_h + max(4, int(inner_box[1] * sy)))
            ix1 = min(pop_w - 6, max(ix0 + 14, int(inner_box[2] * sx)))
            iy1 = min(pop_h + head_h - 6, max(iy0 + 14, int(inner_box[3] * sy)))
            spoly = [(px * sx, head_h + py * sy) for px, py in polygon] if polygon else None
            _draw_dynamic_highlight(dp, (ix0, iy0, ix1, iy1), target_scope=scope_low, angle_deg=angle_deg, polygon=spoly, width=5 if is_targeted else 4)
        pop_im.save(out_popup_jpg, format="JPEG", quality=94)

    # Compact Excel inline crop thumbnail — NO lazy full-border red box!
    target_w = 340
    target_h = max(62, min(102, int(crop.height * target_w / max(1, crop.width))))
    thumb = crop.resize((target_w, target_h), Image.LANCZOS)
    d = ImageDraw.Draw(thumb)
    d.rectangle([0, 0, target_w - 1, target_h - 1], outline=(180, 188, 198), width=1)
    if inner_box:
        sx_t, sy_t = target_w / float(max(1, crop.width)), target_h / float(max(1, crop.height))
        tx0 = max(4, int(inner_box[0] * sx_t))
        ty0 = max(4, int(inner_box[1] * sy_t))
        tx1 = min(target_w - 4, max(tx0 + 10, int(inner_box[2] * sx_t)))
        ty1 = min(target_h - 4, max(ty0 + 10, int(inner_box[3] * sy_t)))
        tpoly = [(px * sx_t, py * sy_t) for px, py in polygon] if polygon else None
        _draw_dynamic_highlight(d, (tx0, ty0, tx1, ty1), target_scope=scope_low, angle_deg=angle_deg, polygon=tpoly, width=3)
    else:
        badge_txt = "OVERSIZED" if oversized_bbox else "NO-BBOX"
        _draw_badge(d, (target_w - 98, 6), badge_txt, fill=(180, 120, 0), scale=0.85)
    _draw_badge(d, (6, 6), rid, fill=(211, 47, 47) if inner_box else (180, 120, 0))
    buf = io.BytesIO()
    thumb.save(buf, format="PNG")
    return buf.getvalue(), target_w, target_h


def _render_page_square_thumb(full_img_path: str, active_mark: Tuple[str, Optional[List[int]], int, int], size_px: int = 88) -> Tuple[bytes, int, int]:
    """Render an aspect-preserving small square (`88x88`) page thumbnail with the active row's RED box."""
    if Image is None or not full_img_path or not os.path.exists(full_img_path):
        return _TINY_PNG, size_px, size_px
    im = Image.open(full_img_path).convert("RGB")
    orig_w, orig_h = max(1, im.width), max(1, im.height)
    pad = 4
    avail = size_px - 2 * pad
    scale = min(avail / float(orig_w), avail / float(orig_h))
    nw, nh = max(20, int(orig_w * scale)), max(20, int(orig_h * scale))
    ox, oy = (size_px - nw) // 2, (size_px - nh) // 2
    resized = im.resize((nw, nh), Image.LANCZOS)
    card = Image.new("RGB", (size_px, size_px), (238, 242, 246))
    card.paste(resized, (ox, oy))
    d = ImageDraw.Draw(card)
    d.rectangle([0, 0, size_px - 1, size_px - 1], outline=(148, 163, 184), width=1)
    d.rectangle([ox - 1, oy - 1, ox + nw, oy + nh], outline=(203, 213, 225), width=1)
    _, bbox, ridx, trows = active_mark
    bx0, by0, bx1, by1 = _compute_mark_box(bbox, ridx, max(1, trows), orig_w, orig_h)
    rx0 = max(ox, min(size_px - 8, ox + int(bx0 * nw / orig_w)))
    ry0 = max(oy, min(size_px - 7, oy + int(by0 * nh / orig_h)))
    rx1 = min(size_px - 2, max(rx0 + 6, ox + int(bx1 * nw / orig_w)))
    ry1 = min(size_px - 2, max(ry0 + 5, oy + int(by1 * nh / orig_h)))
    d.rectangle([rx0, ry0, rx1, ry1], outline=(220, 38, 38), width=3)
    buf = io.BytesIO()
    card.save(buf, format="PNG")
    return buf.getvalue(), size_px, size_px


def _render_full_page_assets(
    full_img_path: str,
    marks: List[Tuple[str, Optional[List[int]], int, int]],
    out_popup_jpg: str = "",
) -> Tuple[bytes, int, int]:
    if Image is None or not full_img_path or not os.path.exists(full_img_path):
        if out_popup_jpg:
            os.makedirs(os.path.dirname(os.path.abspath(out_popup_jpg)), exist_ok=True)
            open(out_popup_jpg, "wb").write(_TINY_PNG)
        return _TINY_PNG, 500, 650
    base = Image.open(full_img_path).convert("RGB")
    orig_w, orig_h = max(1, base.width), max(1, base.height)
    n_fallback = max(1, len(marks))

    def _annotate(target_h_cap: int) -> Tuple[object, int, int]:
        th = min(target_h_cap, max(200, int(orig_h * (1400 if target_h_cap > 800 else 560) / orig_w)))
        tw = max(240, int(orig_w * th / orig_h))
        im_out = base.resize((tw, th), Image.LANCZOS)
        sx, sy = tw / float(orig_w), th / float(orig_h)
        d_out = ImageDraw.Draw(im_out)
        bscale = 1.4 if target_h_cap > 800 else 1.0
        bwidth = 6 if target_h_cap > 800 else 4
        for rid, bbox, row_idx, total_rows in marks:
            bx0, by0, bx1, by1 = _compute_mark_box(bbox, row_idx, max(1, total_rows, n_fallback), orig_w, orig_h)
            x0, y0, x1, y1 = int(bx0 * sx), int(by0 * sy), int(bx1 * sx), int(by1 * sy)
            x0, y0 = max(2, min(tw - 10, x0)), max(2, min(th - 10, y0))
            x1, y1 = min(tw - 2, max(x0 + 6, x1)), min(th - 2, max(y0 + 6, y1))
            d_out.rectangle([x0, y0, x1, y1], outline=(211, 47, 47), width=bwidth)
            bw = max(int(44 * bscale), int((len(rid) * 10 + 14) * bscale))
            bh = max(20, int(26 * bscale))
            if x0 >= bw + 8:
                bx, by = x0 - bw - 4, min(th - bh - 2, y0)
            else:
                bx, by = min(tw - bw - 2, max(2, x0)), max(2, y0 - bh - 2)
            _draw_badge(d_out, (bx, by), rid, scale=bscale)
        return im_out, tw, th

    if out_popup_jpg:
        os.makedirs(os.path.dirname(os.path.abspath(out_popup_jpg)), exist_ok=True)
        hi_im, _, _ = _annotate(1800)
        hi_im.save(out_popup_jpg, format="JPEG", quality=93)

    # Keep Sheet 2 inline image <= 480px tall so Excel row height ALWAYS stays <= 375 pt (< 409 pt limit!)
    lo_im, target_w, target_h = _annotate(480)
    buf = io.BytesIO()
    lo_im.save(buf, format="PNG")
    return buf.getvalue(), target_w, target_h


def _clean_excel_num_str(raw_v: str) -> str:
    """Clean Excel IEEE-754 float tails like '4.5999999999999996' -> '4.6' or '17.850000000000001' -> '17.85'."""
    s = (raw_v or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"-?\d+\.\d+(?:[eE][+-]?\d+)?", s):
        try:
            from decimal import Decimal
            frac = s.split(".", 1)[1].split("e")[0].split("E")[0]
            f = float(s)
            if len(frac) > 4 and abs(f) < 1e9:
                d = Decimal(f"{f:.6f}").normalize()
                out = format(d, "f")
                if "." in out:
                    out = out.rstrip("0").rstrip(".")
                return out
        except Exception:
            pass
    return s


class _OoxmlWorkbook:
    """Minimal strict-OOXML multi-sheet `.xlsx` writer with styles, hyperlinks, dropdowns, and PNG anchors."""

    def __init__(self):
        self.sheets = []
        self.strings = []
        self.str_idx = {}

    def _intern(self, text: str) -> int:
        val = _xml_safe(text)
        if val not in self.str_idx:
            self.str_idx[val] = len(self.strings)
            self.strings.append(val)
        return self.str_idx[val]

    def add_sheet(self, name: str, col_widths: List[float], freeze_row: int = 1, zoom_scale: int = 85, hidden_cols: Optional[set] = None):
        s = {
            "name": name[:31], "col_widths": col_widths, "rows": [], "images": [],
            "validations": [], "freeze_row": freeze_row, "zoom_scale": zoom_scale,
            "hidden_cols": set(hidden_cols or ()),
        }
        self.sheets.append(s)
        return s

    def set_row(self, sheet: Dict, row_num: int, cells: List[Tuple], height_pt: Optional[float] = None):
        indexed = []
        for cell in cells:
            col_0, val, st = cell[0], cell[1], cell[2]
            formula = cell[3] if len(cell) > 3 else ""
            if formula:
                indexed.append((col_0, _xml_safe(val), st, _xml_safe(formula)))
            else:
                indexed.append((col_0, self._intern(str(val or "")), st, ""))
        sheet["rows"].append((row_num, height_pt, indexed))

    def add_image(self, sheet: Dict, png_bytes: bytes, col_0: int, row_0: int, w_px: int, h_px: int, off_x_px: int = 4, off_y_px: int = 4, hlink: str = "", tooltip: str = ""):
        sheet["images"].append((png_bytes, col_0, row_0, w_px, h_px, off_x_px, off_y_px, hlink, tooltip))

    def add_dropdown(self, sheet: Dict, sqref: str, choices: List[str]):
        sheet["validations"].append((sqref, ",".join(choices)))

    def save(self, out_path: str):
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        media_files = []
        drawings = {}
        m_counter = 1
        for si, sh in enumerate(self.sheets, 1):
            if sh["images"]:
                d_items = []
                for di, (pb, c0, r0, wp, hp, ox, oy, hl, tt) in enumerate(sh["images"], 1):
                    mname = f"image{m_counter}.png"
                    m_counter += 1
                    media_files.append((f"xl/media/{mname}", pb))
                    d_items.append((f"rId{di}", f"../media/{mname}", c0, r0, wp, hp, ox, oy, hl, tt))
                drawings[si] = d_items

        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
            ct = [
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
                '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
                '  <Default Extension="xml" ContentType="application/xml"/>',
                '  <Default Extension="png" ContentType="image/png"/>',
                '  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
                '  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
                '  <Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>',
            ]
            for si in range(1, len(self.sheets) + 1):
                ct.append(f'  <Override PartName="/xl/worksheets/sheet{si}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
                if si in drawings:
                    ct.append(f'  <Override PartName="/xl/drawings/drawing{si}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>')
            ct.append("</Types>")
            z.writestr("[Content_Types].xml", "\n".join(ct))

            z.writestr("_rels/.rels", (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
                '  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>\n'
                '</Relationships>\n'
            ))

            wb = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                  f'<workbook xmlns="{NS_MAIN}" xmlns:r="{NS_REL}"><sheets>']
            wbr = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
            for si, sh in enumerate(self.sheets, 1):
                wb.append(f'  <sheet name="{escape(sh["name"])}" sheetId="{si}" r:id="rId{si}"/>')
                wbr.append(f'  <Relationship Id="rId{si}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{si}.xml"/>')
            ns = len(self.sheets) + 1
            wbr.append(f'  <Relationship Id="rId{ns}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
            wbr.append(f'  <Relationship Id="rId{ns + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>')
            wb.append("</sheets></workbook>")
            wbr.append("</Relationships>")
            z.writestr("xl/workbook.xml", "\n".join(wb))
            z.writestr("xl/_rels/workbook.xml.rels", "\n".join(wbr))

            # Styles: 0=default, 1=navy header, 2=yellow edit, 3=banner, 4=blush doubt, 5=info, 6=link, 7=lavender Phase2, 8=bottom link
            styles_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                f'<styleSheet xmlns="{NS_MAIN}">\n'
                '  <fonts count="5">\n'
                '    <font><sz val="10"/><name val="Nirmala UI"/></font>\n'
                '    <font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Nirmala UI"/></font>\n'
                '    <font><b/><sz val="11"/><color rgb="FF1B365D"/><name val="Nirmala UI"/></font>\n'
                '    <font><b/><sz val="11"/><color rgb="FF111111"/><name val="Nirmala UI"/></font>\n'
                '    <font><u/><sz val="10"/><color rgb="FF0563C1"/><name val="Nirmala UI"/></font>\n'
                '  </fonts>\n'
                '  <fills count="8">\n'
                '    <fill><patternFill patternType="none"/></fill>\n'
                '    <fill><patternFill patternType="gray125"/></fill>\n'
                '    <fill><patternFill patternType="solid"><fgColor rgb="FF1B365D"/></patternFill></fill>\n'
                '    <fill><patternFill patternType="solid"><fgColor rgb="FFFFF9C4"/></patternFill></fill>\n'
                '    <fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF5"/></patternFill></fill>\n'
                '    <fill><patternFill patternType="solid"><fgColor rgb="FFFFF0F0"/></patternFill></fill>\n'
                '    <fill><patternFill patternType="solid"><fgColor rgb="FFF7F9FC"/></patternFill></fill>\n'
                '    <fill><patternFill patternType="solid"><fgColor rgb="FFF3E8FF"/></patternFill></fill>\n'
                '  </fills>\n'
                '  <borders count="4">\n'
                '    <border><left/><right/><top/><bottom/><diagonal/></border>\n'
                '    <border><left style="thin"><color rgb="FFD0D7DE"/></left><right style="thin"><color rgb="FFD0D7DE"/></right><top style="thin"><color rgb="FFD0D7DE"/></top><bottom style="thin"><color rgb="FFD0D7DE"/></bottom><diagonal/></border>\n'
                '    <border><left style="medium"><color rgb="FFD4AC0D"/></left><right style="medium"><color rgb="FFD4AC0D"/></right><top style="medium"><color rgb="FFD4AC0D"/></top><bottom style="medium"><color rgb="FFD4AC0D"/></bottom><diagonal/></border>\n'
                '    <border><left style="medium"><color rgb="FF8E44AD"/></left><right style="medium"><color rgb="FF8E44AD"/></right><top style="medium"><color rgb="FF8E44AD"/></top><bottom style="medium"><color rgb="FF8E44AD"/></bottom><diagonal/></border>\n'
                '  </borders>\n'
                '  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>\n'
                '  <cellXfs count="9">\n'
                '    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>\n'
                '    <xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>\n'
                '    <xf numFmtId="49" fontId="3" fillId="3" borderId="2" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>\n'
                '    <xf numFmtId="0" fontId="2" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>\n'
                '    <xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>\n'
                '    <xf numFmtId="0" fontId="0" fillId="6" borderId="1" xfId="0" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>\n'
                '    <xf numFmtId="0" fontId="4" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>\n'
                '    <xf numFmtId="49" fontId="3" fillId="7" borderId="3" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>\n'
                '    <xf numFmtId="0" fontId="4" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="bottom"/></xf>\n'
                '  </cellXfs>\n'
                '</styleSheet>\n'
            )
            z.writestr("xl/styles.xml", styles_xml)

            ss = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                  f'<sst xmlns="{NS_MAIN}" count="{len(self.strings)}" uniqueCount="{len(self.strings)}">']
            for s in self.strings:
                ss.append(f'  <si><t xml:space="preserve">{escape(s)}</t></si>')
            ss.append("</sst>")
            z.writestr("xl/sharedStrings.xml", "\n".join(ss))

            for mp, mb in media_files:
                z.writestr(mp, mb)

            for si, sh in enumerate(self.sheets, 1):
                ws_lines = [
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                    f'<worksheet xmlns="{NS_MAIN}" xmlns:r="{NS_REL}">',
                ]
                zs = sh.get("zoom_scale", 85)
                if sh["freeze_row"] > 0:
                    ws_lines.append(
                        f'  <sheetViews><sheetView workbookViewId="0" zoomScale="{zs}"><pane ySplit="{sh["freeze_row"]}" topLeftCell="A{sh["freeze_row"] + 1}" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
                    )
                else:
                    ws_lines.append(f'  <sheetViews><sheetView workbookViewId="0" zoomScale="{zs}"/></sheetViews>')
                ws_lines.append('  <sheetFormatPr defaultRowHeight="22"/>')
                ws_lines.append("  <cols>")
                hcols = sh.get("hidden_cols", set())
                for ci, cw in enumerate(sh["col_widths"], 1):
                    h_attr = ' hidden="1"' if ci in hcols else ""
                    ws_lines.append(f'    <col min="{ci}" max="{ci}" width="{cw}" customWidth="1"{h_attr}/>')
                ws_lines.append("  </cols>")
                ws_lines.append("  <sheetData>")
                for rn, ht, cells in sorted(sh["rows"], key=lambda x: x[0]):
                    ht_safe = min(405.0, float(ht)) if ht else None
                    ht_attr = f' ht="{ht_safe}" customHeight="1"' if ht_safe else ""
                    ws_lines.append(f'    <row r="{rn}"{ht_attr}>')
                    for col_0, val_or_sid, st, formula in sorted(cells, key=lambda x: x[0]):
                        ref = f"{_col_letter(col_0)}{rn}"
                        if formula:
                            ws_lines.append(f'      <c r="{ref}" s="{st}" t="str"><f>{escape(formula)}</f><v>{escape(str(val_or_sid))}</v></c>')
                        else:
                            ws_lines.append(f'      <c r="{ref}" s="{st}" t="s"><v>{val_or_sid}</v></c>')
                    ws_lines.append("    </row>")
                ws_lines.append("  </sheetData>")
                if sh["validations"]:
                    ws_lines.append(f'  <dataValidations count="{len(sh["validations"])}">')
                    for sqref, csv_list in sh["validations"]:
                        ws_lines.append(f'    <dataValidation type="list" allowBlank="1" showErrorMessage="1" sqref="{escape(sqref)}"><formula1>"{escape(csv_list)}"</formula1></dataValidation>')
                    ws_lines.append("  </dataValidations>")
                if si in drawings:
                    ws_lines.append('  <drawing r:id="rId1"/>')
                ws_lines.append("</worksheet>")
                z.writestr(f"xl/worksheets/sheet{si}.xml", "\n".join(ws_lines))

                if si in drawings:
                    z.writestr(f"xl/worksheets/_rels/sheet{si}.xml.rels", (
                        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
                        f'  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing{si}.xml"/>\n'
                        '</Relationships>\n'
                    ))
                    dr_rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
                    dr_xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                              f'<xdr:wsDr xmlns:xdr="{NS_XDR}" xmlns:a="{NS_A}" xmlns:r="{NS_REL}">']
                    for pic_i, (rId, mrel, c0, r0, wp, hp, ox, oy, hlink, tooltip) in enumerate(drawings[si], 1):
                        dr_rels.append(f'  <Relationship Id="{rId}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="{mrel}"/>')
                        h_tag = ""
                        if hlink:
                            h_rid = f"rIdH{pic_i}"
                            dr_rels.append(
                                f'  <Relationship Id="{h_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="{escape(hlink)}" TargetMode="External"/>'
                            )
                            tt_attr = f' tooltip="{escape(_xml_safe(tooltip))}"' if tooltip else ""
                            h_tag = f'<a:hlinkClick r:id="{h_rid}"{tt_attr}/>'
                        cnv_pr = f'<xdr:cNvPr id="{pic_i + 1}" name="Pic{pic_i}">{h_tag}</xdr:cNvPr>'
                        dr_xml.append(
                            f'  <xdr:twoCellAnchor editAs="oneCell">'
                            f'<xdr:from><xdr:col>{c0}</xdr:col><xdr:colOff>{ox * EMU_PER_PX}</xdr:colOff><xdr:row>{r0}</xdr:row><xdr:rowOff>{oy * EMU_PER_PX}</xdr:rowOff></xdr:from>'
                            f'<xdr:to><xdr:col>{c0}</xdr:col><xdr:colOff>{(ox + wp) * EMU_PER_PX}</xdr:colOff><xdr:row>{r0}</xdr:row><xdr:rowOff>{(oy + hp) * EMU_PER_PX}</xdr:rowOff></xdr:to>'
                            f'<xdr:pic><xdr:nvPicPr>{cnv_pr}<xdr:cNvPicPr><a:picLocks noChangeAspect="1"/></xdr:cNvPicPr></xdr:nvPicPr>'
                            f'<xdr:blipFill><a:blip r:embed="{rId}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill>'
                            f'<xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{wp * EMU_PER_PX}" cy="{hp * EMU_PER_PX}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic>'
                            f'<xdr:clientData/></xdr:twoCellAnchor>'
                        )
                    dr_rels.append("</Relationships>")
                    dr_xml.append("</xdr:wsDr>")
                    z.writestr(f"xl/drawings/_rels/drawing{si}.xml.rels", "\n".join(dr_rels))
                    z.writestr(f"xl/drawings/drawing{si}.xml", "\n".join(dr_xml))


def _load_manifest(pdir: str, doc_id: str) -> Dict:
    mp = os.path.join(pdir, "optical_archive", doc_id, "optical_manifest.json")
    if os.path.exists(mp):
        try:
            return json.load(open(mp, encoding="utf-8"))
        except Exception:
            pass
    return {}


def _read_sheet_rows(xlsx_path: str, sheet_names: Tuple[str, ...] = ("સમીક્ષા_યાદી", "Review_Queue")) -> List[Dict[int, str]]:
    """Read target worksheet cells cleanly via pure stdlib zipfile+XML."""
    with zipfile.ZipFile(xlsx_path) as z:
        sst = []
        if "xl/sharedStrings.xml" in z.namelist():
            root_s = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root_s.findall(f"{{{NS_MAIN}}}si"):
                sst.append("".join(t.text or "" for t in si.iter(f"{{{NS_MAIN}}}t")))

        wb_xml = ET.fromstring(z.read("xl/workbook.xml"))
        wb_rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rel_map = {r.attrib["Id"]: r.attrib["Target"] for r in wb_rels}
        target_part = "xl/worksheets/sheet1.xml"
        wanted = {n.lower() for n in sheet_names}
        for sh in wb_xml.iter(f"{{{NS_MAIN}}}sheet"):
            if sh.attrib.get("name", "").lower() in wanted:
                rid = sh.attrib.get(f"{{{NS_REL}}}id")
                t = rel_map.get(rid, "").lstrip("/")
                target_part = t if t.startswith("xl/") else f"xl/{t}"
                break

        sh_root = ET.fromstring(z.read(target_part))
        out_rows = []
        for row_el in sh_root.iter(f"{{{NS_MAIN}}}row"):
            row_map = {}
            for c_el in row_el.findall(f"{{{NS_MAIN}}}c"):
                ref = c_el.attrib.get("r", "")
                m = re.match(r"([A-Z]+)(\d+)", ref)
                if not m:
                    continue
                ci = _col_index(m.group(1))
                ctype = c_el.attrib.get("t", "")
                val = ""
                if ctype == "s":
                    v_el = c_el.find(f"{{{NS_MAIN}}}v")
                    if v_el is not None and v_el.text is not None:
                        idx = int(v_el.text)
                        val = sst[idx] if 0 <= idx < len(sst) else ""
                elif ctype == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.iter(f"{{{NS_MAIN}}}t"))
                else:
                    v_el = c_el.find(f"{{{NS_MAIN}}}v")
                    if v_el is not None and v_el.text is not None:
                        val = _clean_excel_num_str(v_el.text) if ctype in ("", "n") else v_el.text
                row_map[ci] = val.strip()
            if row_map:
                out_rows.append(row_map)
        return out_rows


def _clean_doc_title_label(raw_lbl: str, doc_short: str = "") -> str:
    """Prevent repeated multiline stacking (`fname\n | fname\n | ...`) when reloading Excel Column B."""
    clean_bits = []
    for ln in str(raw_lbl or "").splitlines():
        s = ln.strip().lstrip("|").strip()
        if not s or (doc_short and doc_short in s):
            continue
        if re.match(r"^(?:urvay_|IMG_|Canal_|Varsai|19\d\d|20\d\d)", s, re.I) and "|" not in s:
            continue
        part = s.split("|")[-1].strip() if "|" in s else s
        if part and not (doc_short and doc_short in part) and len(part) <= 48:
            clean_bits.append(part[:36])
    return clean_bits[-1] if clean_bits else ""


def _load_existing_workbook_state(xlsx_path: str) -> Tuple[Dict[Tuple[str, int], Dict], List[Dict]]:
    """Preserve ALL existing rows & Hitul's typed human edits from cumulative workbook."""
    preserved = {}
    legacy_items = []
    if not xlsx_path or not os.path.exists(xlsx_path):
        return preserved, legacy_items
    try:
        rows = _read_sheet_rows(xlsx_path)
    except Exception:
        return preserved, legacy_items

    for rm in rows:
        # Support v12 15-col layout (Key in col 14, FreeText in col 11), v8.8 14-col (Key in 13), 13-col (Key in 12), 12-col (Key in 11)
        if "|" in rm.get(14, ""):
            _, did, ridx_s = rm[14].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 7, 8, 9, 10, 11, 12, 13
            doc_col, lnk_col, err_col, ocr_col = 1, 2, 3, 6
        elif "|" in rm.get(13, ""):
            _, did, ridx_s = rm[13].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 7, 8, 9, 10, -1, 11, 12
            doc_col, lnk_col, err_col, ocr_col = 1, 2, 3, 6
        elif "|" in rm.get(12, ""):
            _, did, ridx_s = rm[12].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 6, 7, 8, 9, -1, 10, 11
            doc_col, lnk_col, err_col, ocr_col = 1, 2, 3, 5
        elif "|" in rm.get(11, ""):
            _, did, ridx_s = rm[11].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 5, 6, 7, 9, -1, 10, 10
            doc_col, lnk_col, err_col, ocr_col = 1, 1, 2, 4
        else:
            continue
        try:
            ridx = int(ridx_s)
        except Exception:
            continue
        key = (did, ridx)
        ans = {
            "status": rm.get(st_col, STATUS_CHOICES[0]) or STATUS_CHOICES[0],
            "survey": rm.get(sv_col, ""),
            "area": rm.get(ar_col, ""),
            "aakar": rm.get(ak_col, ""),
            "free_text": rm.get(ft_col, "") if ft_col >= 0 else "",
            "phase2_scope": rm.get(p2s_col, PHASE2_CHOICES[0]) or PHASE2_CHOICES[0],
            "phase2_clue": rm.get(p2c_col, ""),
        }
        preserved[key] = ans
        raw_doc_lbl = rm.get(doc_col, "")
        parsed_title = _clean_doc_title_label(raw_doc_lbl)
        legacy_items.append({
            "doc_id": did,
            "row_idx": ridx,
            "doc_title": parsed_title,
            "doc_year": "",
            "orig_link": rm.get(lnk_col, did),
            "doubt_text": rm.get(err_col, ""),
            "ocr_text": rm.get(ocr_col, ""),
            "full_img": "",
            "strip_path": "",
            "bbox": None,
            "total_rows": ridx,
        })
    return preserved, legacy_items


def _resolve_item_media(
    pdir: str,
    did: str,
    d: Dict,
    man: Dict,
    ridx: int,
    extra_bbox: Optional[List[int]] = None,
    extra_strip: str = "",
    field_id: str = "",
) -> Tuple[str, Optional[List[int]], str, int, Optional[List[float]]]:
    """Unified pixel BBox + strip resolver across active audits, cross-confirm flags, and preserved legacy rows."""
    full_img = os.path.join(pdir, "optical_archive", did, "work_full.jpg")
    full_ok = full_img if os.path.exists(full_img) else ""
    orig_w, orig_h = int(man.get("work_w") or 1200), int(man.get("work_h") or 1600)
    if full_ok and Image is not None:
        try:
            with Image.open(full_ok) as _im:
                orig_w, orig_h = _im.size
        except Exception:
            pass

    srows = d.get("structured_rows") or []
    aff = d.get("affected_surveys") or []
    total_rows = max(1, len(srows) or len(aff), ridx)

    bbox = extra_bbox if (isinstance(extra_bbox, list) and len(extra_bbox) == 4) else None
    g_bboxes = man.get("grounded_bboxes") or {}
    strips_m = man.get("strips") or {}

    if bbox is None:
        if ridx == 0:
            bbox = man.get("totals_bbox")
            if bbox is None and d.get("totals_bbox_1000"):
                try:
                    import doc_grounding as dg
                    bbox = dg.bbox1000_to_px(d.get("totals_bbox_1000"), orig_w, orig_h)
                except Exception:
                    pass
        else:
            if field_id and g_bboxes.get(str(field_id)):
                bbox = g_bboxes.get(str(field_id))
            elif g_bboxes.get(str(ridx)):
                bbox = g_bboxes.get(str(ridx))
            elif (strips_m.get(str(ridx)) or {}).get("bbox"):
                bbox = strips_m[str(ridx)]["bbox"]
            else:
                src_list = srows if 1 <= ridx <= len(srows) else (aff if 1 <= ridx <= len(aff) else [])
                if 1 <= ridx <= len(src_list) and isinstance(src_list[ridx - 1], dict) and src_list[ridx - 1].get("bbox_1000"):
                    try:
                        import doc_grounding as dg
                        bbox = dg.bbox1000_to_px(src_list[ridx - 1]["bbox_1000"], orig_w, orig_h)
                    except Exception:
                        pass

    strip_p = ""
    for cand_sp in (
        extra_strip,
        str((strips_m.get(str(ridx)) or {}).get("strip_path") or ""),
        os.path.join(pdir, "optical_archive", did, f"row_{ridx}_strip.jpg") if ridx >= 1 else "",
    ):
        if cand_sp and os.path.exists(cand_sp):
            strip_p = cand_sp
            break

    return full_ok, bbox, strip_p, total_rows, man.get("body_band")


def export_review_xlsx(project: str, out_xlsx: Optional[str] = None, extra_jsons: Optional[List[str]] = None) -> Dict:
    """Cumulative UPSERT into ONE Master Gujarati `.xlsx` (`INTELDOC_HUMAN_REVIEW.xlsx`)."""
    pdir = inteldoc.proj_dir(project)
    jdir = os.path.join(pdir, "extracted_json")
    xlsx_path = out_xlsx or os.path.join(pdir, "INTELDOC_HUMAN_REVIEW.xlsx")

    preserved_edits, legacy_items = _load_existing_workbook_state(xlsx_path)

    # Also seed preserved answers from `inteldoc.json` (`human_eye_reviews`) if present
    feed = inteldoc.load_feed(project)
    for hr in feed.get("human_eye_reviews", []):
        k = (hr.get("doc_id", ""), int(hr.get("row_idx", -1)))
        if k[0] and k[1] > 0 and k not in preserved_edits:
            ar_cmb = " | ".join(x for x in (hr.get("ag", ""), hr.get("ha", "")) if x)
            preserved_edits[k] = {
                "status": hr.get("status", STATUS_CHOICES[1]),
                "survey": hr.get("survey", ""),
                "area": ar_cmb or hr.get("area", ""),
                "aakar": hr.get("aakar", ""),
                "phase2_scope": hr.get("phase2_scope", PHASE2_CHOICES[0]),
                "phase2_clue": hr.get("phase2_clue", ""),
            }

    json_files = [os.path.join(jdir, f) for f in sorted(os.listdir(jdir)) if f.endswith(".json")] if os.path.isdir(jdir) else []
    for ej in (extra_jsons or []):
        if ej and os.path.exists(ej) and ej not in json_files:
            json_files.append(ej)

    items_by_key = {}
    for jp in json_files:
        did = os.path.basename(jp)[:-5]
        try:
            d = json.load(open(jp, encoding="utf-8"))
        except Exception:
            continue
        audits = d.get("algomatrix_audit") or []
        total_rows = max(1, len(d.get("structured_rows") or []))
        man = _load_manifest(pdir, did)
        full_img = os.path.join(pdir, "optical_archive", did, "work_full.jpg")
        doc_title = str(d.get("title") or "")[:36]
        doc_year = str(man.get("year") or d.get("date") or "")[:12]
        orig_link = _orig_doc_rel_link(man.get("source_path", ""), did, pdir)

        for ar in audits:
            top1 = str(ar.get("top1", ""))
            m = re.search(r"\((\d+)%\)", top1)
            pct = int(m.group(1)) if m else 0
            ridx = int(ar.get("row_idx") or 1)
            raw_s = str(ar.get("raw", ""))
            ev_s = str(ar.get("evidence", ""))
            key = (did, ridx)
            if pct < 85 or "[UNCERTAIN" in raw_s or "[HUMAN-CHECK" in top1 or key in preserved_edits:
                full_ok, bbox, strip_p, t_rows, b_band = _resolve_item_media(
                    pdir, did, d, man, ridx,
                    extra_bbox=ar.get("crop_box"),
                    extra_strip=str(ar.get("strip_path") or ""),
                    field_id=str(ar.get("field_id") or ""),
                )
                low_ink = "[LOW_INK_BOX]" in ev_s or ar.get("ink_ratio", 1.0) < 0.0025
                ink_warn_txt = "\n⚠️ નોંધ: આ બોક્સ ખાલી લાઈનો પર હોઈ શકે છે (જમણી બાજુનું પૂરું પાનું જુઓ)" if low_ink else ""
                items_by_key[key] = {
                    "doc_id": did,
                    "doc_title": doc_title,
                    "doc_year": doc_year,
                    "orig_link": orig_link,
                    "row_idx": ridx,
                    "total_rows": t_rows,
                    "body_band": b_band,
                    "doubt_text": f"લાઈન {ridx}\n{_translate_doubt_gujarati(ev_s, raw_s, top1)}{ink_warn_txt}",
                    "ocr_text": f"મૂળ: {raw_s}\nAI: {top1}\nવિકલ્પ: {ar.get('runner_up', '')}",
                    "full_img": full_ok,
                    "strip_path": strip_p,
                    "bbox": bbox,
                    "target_scope": str(ar.get("target_scope") or ("cell" if ar.get("col") else "row")),
                    "target_label": str(ar.get("col") or ar.get("field") or ""),
                }

    # Also include Page-Level Cross-Confirmation / Talati Total Error flags (`row_idx == 0`) for the SAME Excel
    for jp in json_files:
        did = os.path.basename(jp)[:-5]
        try:
            d = json.load(open(jp, encoding="utf-8"))
        except Exception:
            continue
        flags = d.get("cross_confirm_flags") or []
        if not flags:
            continue
        man = _load_manifest(pdir, did)
        doc_title = str(d.get("title") or "")[:36]
        doc_year = str(man.get("year") or d.get("date") or "")[:12]
        orig_link = _orig_doc_rel_link(man.get("source_path", ""), did, pdir)
        for fl in flags:
            ridx = int(fl.get("row_idx", 0) or 0)
            full_ok, bbox, strip_p, t_rows, b_band = _resolve_item_media(
                pdir, did, d, man, ridx, extra_bbox=fl.get("bbox"),
            )
            key = (did, ridx)
            items_by_key[key] = {
                "doc_id": did,
                "doc_title": doc_title,
                "doc_year": doc_year,
                "orig_link": orig_link,
                "row_idx": ridx,
                "total_rows": t_rows,
                "body_band": b_band,
                "doubt_text": fl.get("doubt_text", "પાના-કુલ / તલાટી ગણતરી ચેક"),
                "ocr_text": fl.get("ocr_text", fl.get("raw", "")),
                "full_img": full_ok,
                "strip_path": strip_p,
                "bbox": bbox,
            }

    # Merge prior row_idx>=1 items ONLY for docs not refreshed in current json_files OR rows with genuine human edits
    # (`row_idx == 0` page-level Talati totals flags are regenerated purely from current `cross_confirm_flags`).
    json_dids = {os.path.basename(jp)[:-5] for jp in json_files}
    for leg in legacy_items:
        if int(leg.get("row_idx", 0) or 0) == 0:
            continue
        key = (leg["doc_id"], leg["row_idx"])
        saved_ed = preserved_edits.get(key) or {}
        st_s = str(saved_ed.get("status") or "").strip()
        has_user_edit = any((saved_ed.get("survey"), saved_ed.get("area"), saved_ed.get("aakar"), saved_ed.get("phase2_clue"))) or (
            bool(st_s) and "Pending" not in st_s and "બાકી" not in st_s
        )
        if leg["doc_id"] in json_dids and not has_user_edit:
            continue
        if key not in items_by_key:
            did = leg["doc_id"]
            jp = os.path.join(jdir, did + ".json")
            d_leg = {}
            if os.path.exists(jp):
                try:
                    d_leg = json.load(open(jp, encoding="utf-8"))
                except Exception:
                    d_leg = {}
            man = _load_manifest(pdir, did)
            full_ok, bbox, strip_p, t_rows, b_band = _resolve_item_media(pdir, did, d_leg, man, int(leg["row_idx"]))
            leg["full_img"] = full_ok
            leg["bbox"] = bbox
            leg["strip_path"] = strip_p
            leg["total_rows"] = t_rows
            leg["body_band"] = b_band
            if man.get("year") or d_leg.get("date"):
                leg["doc_year"] = str(man.get("year") or d_leg.get("date") or "")[:12]
            if d_leg.get("title"):
                leg["doc_title"] = str(d_leg.get("title") or "")[:36]
            leg["orig_link"] = _orig_doc_rel_link(man.get("source_path") or leg.get("orig_link", ""), did, pdir)
            items_by_key[key] = leg

    items = [items_by_key[k] for k in sorted(items_by_key.keys())]
    by_doc = {}
    doc_page_row = {}
    p_counter = 2
    for idx, it in enumerate(items, 1):
        rid = f"R{idx:02d}"
        if it["full_img"]:
            did = it["doc_id"]
            if did not in doc_page_row:
                doc_page_row[did] = p_counter
                p_counter += 1
            by_doc.setdefault(did, {"full_img": it["full_img"], "orig_link": it["orig_link"], "marks": []})["marks"].append(
                (rid, it["bbox"], it["row_idx"], it["total_rows"])
            )

    # Export high-res interactive JPEG popups beside workbook (`review_media/crops/` & `review_media/pages/`)
    media_root = os.path.join(os.path.dirname(os.path.abspath(xlsx_path)), "review_media")
    crops_dir = os.path.join(media_root, "crops")
    pages_dir = os.path.join(media_root, "pages")
    for _md in (crops_dir, pages_dir):
        if os.path.isdir(_md):
            for _old_f in os.listdir(_md):
                if _old_f.lower().endswith((".jpg", ".jpeg", ".png")):
                    try:
                        os.remove(os.path.join(_md, _old_f))
                    except Exception:
                        pass

    wb = _OoxmlWorkbook()
    # Sheet 1: સમીક્ષા_યાદી (15 cols A-O: Crop Zoom Col E + Square Page Thumb Col F + Free-Text Col L!)
    s1 = wb.add_sheet("સમીક્ષા_યાદી", [6, 18, 19, 19, 47, 15, 22, 16, 15, 17, 12, 26, 21, 27, 12], freeze_row=2, zoom_scale=78, hidden_cols={15})
    wb.set_row(s1, 1, [
        (0, "INTELDOC", 3),
        (1, f"{inteldoc.safe_slug(project)}", 3),
        (2, "મૂળ ફાઈલ ખોલો", 3),
        (3, "શંકા", 3),
        (4, "૧-ક્લિક = મોટો Crop ફોટો (JPEG)", 3),
        (5, "૧-ક્લિક = પાનું", 3),
        (6, "સિસ્ટમ વાંચન", 3),
        (7, "પસંદ કરો ->", 3),
        (8, "દા.ત. 62/1p1", 3),
        (9, "દા.ત. 1/04", 3),
        (10, "દા.ત. 3.26", 3),
        (11, "દા.ત. ઉજળવાવ / ૩૨૪, ૪૬૧", 3),
        (12, "Phase 2 શક્ય?", 3),
        (13, "નોંધ (Guj/Eng/Hinglish) -> Ctrl+S", 3),
        (14, "Key", 3),
    ], height_pt=26)

    headers = [
        (0, "ક્રમ", 1),
        (1, "દસ્તાવેજ અને વર્ષ\n(Doc & Year)", 1),
        (2, "મૂળ દસ્તાવેજ લિંક\n(Open Original)", 1),
        (3, "લાઈન અને શંકા\n(Row & Doubt)", 1),
        (4, "કાપેલો ફોટો (ક્લિક = મોટો ઝૂમ)\n(Click Crop -> JPEG Viewer)", 1),
        (5, "પૂરું પાનું\n(Click Square)", 1),
        (6, "સિસ્ટમે શું વાંચ્યું?\n(OCR & AI Guess)", 1),
        (7, "તમારો નિર્ણય\n(Status)", 1),
        (8, "સાચો સ.નં.\n(Guj / Eng / Hinglish)", 1),
        (9, "સાચું ક્ષેત્રફળ એ.ગુ./હે.આ.\n(Guj/Eng/Hinglish)", 1),
        (10, "સાચો આકાર / નોંધ\n(Aakar)", 1),
        (11, "સામાન્ય લખાઈ / નામ / નોંધ નં.\n(Free Text: Village/Name/Nondh)", 1),
        (12, "Phase-2 માં ઉકેલની શક્યતા?\n(Future Multi-Doc Fix)", 1),
        (13, "માનવ સમજ / Phase-2 નોંધ\n(Meaning, Monghi, Canal, Chek-chak)", 1),
        (14, "સંદર્ભ_કી", 1),
    ]
    wb.set_row(s1, 2, headers, height_pt=52)

    # Pre-assign crisp ASCII filenames & render high-res Full Page popup JPEGs once per document page
    doc_page_rel = {}
    doc_page_meta = {}
    for p_idx, (did, meta) in enumerate(by_doc.items(), 1):
        safe_tail = re.sub(r"[^a-zA-Z0-9_-]+", "_", did)[-28:].strip("_-") or f"doc{p_idx}"
        p_fname = f"P{p_idx:02d}_{safe_tail}.jpg"
        p_abs = os.path.join(pages_dir, p_fname)
        pg_png, p_w, p_h = _render_full_page_assets(meta["full_img"], meta["marks"], out_popup_jpg=p_abs)
        p_rel = f"review_media/pages/{p_fname}"
        doc_page_rel[did] = p_rel
        doc_page_meta[did] = (pg_png, p_w, p_h, p_rel)

    done_cnt = p2_cnt = pending_cnt = 0
    for idx, it in enumerate(items, 1):
        rid = f"R{idx:02d}"
        rn = idx + 2
        crop_rel = f"review_media/crops/{rid}.jpg"
        crop_abs = os.path.join(crops_dir, f"{rid}.jpg")
        if it["full_img"] and it.get("bbox"):
            png_b, wp, hp = _render_crop_assets(
                it["full_img"], it["bbox"], rid, out_popup_jpg=crop_abs,
                from_strip=False, row_idx=it["row_idx"], total_rows=it["total_rows"], body_band=it.get("body_band"),
                target_scope=str(it.get("target_scope") or "row"), target_label=str(it.get("target_label") or ""),
                angle_deg=float(it.get("angle_deg") or 0.0), polygon=it.get("polygon"),
            )
        elif it.get("strip_path") and os.path.exists(it["strip_path"]):
            png_b, wp, hp = _render_crop_assets(it["strip_path"], None, rid, out_popup_jpg=crop_abs, from_strip=True)
        elif it["full_img"]:
            png_b, wp, hp = _render_crop_assets(
                it["full_img"], None, rid, out_popup_jpg=crop_abs,
                from_strip=False, row_idx=it["row_idx"], total_rows=it["total_rows"], body_band=it.get("body_band"),
            )
        else:
            png_b, wp, hp = _TINY_PNG, 240, 80
            crop_rel = ""

        sq_size = 76 if it["full_img"] else 0
        row_ht = min(132.0, max(88.0, round(max(hp, sq_size) * 0.78 + 26, 1)))
        did = it["doc_id"]
        orig_rel = it.get("orig_link") or did
        fname_short = os.path.basename(orig_rel.replace("\\", "/"))[:28]
        doc_short = fname_short if "." in fname_short else did[-28:].lstrip("_- ")
        _yr_s = str(it.get("doc_year") or "").strip()
        _tt_s = str(it.get("doc_title") or "").strip().lstrip("| ").strip()
        if doc_short and doc_short in _tt_s:
            _tt_s = ""
        sub_lbl = " | ".join(x for x in (_yr_s, _tt_s[:36]) if x)
        doc_lbl = f"{doc_short}\n{sub_lbl}".strip() if sub_lbl else doc_short
        saved = preserved_edits.get((did, it["row_idx"]), {})
        st_val = saved.get("status") or STATUS_CHOICES[0]
        p2s_val = saved.get("phase2_scope") or PHASE2_CHOICES[0]
        if any((saved.get("survey"), saved.get("area"), saved.get("aakar"), saved.get("free_text"))) or ("સુધારેલ" in st_val or "સાચું" in st_val or "તલાટી" in st_val):
            done_cnt += 1
        elif p2s_val.startswith("હા") or "Phase 2" in st_val or saved.get("phase2_clue"):
            p2_cnt += 1
        else:
            pending_cnt += 1

        link_formula = f'HYPERLINK("{orig_rel}","ખોલો: {fname_short}")'
        link_disp = f"ખોલો: {fname_short}"
        crop_win = crop_rel.replace("/", "\\")
        crop_cell = (4, f"🔍 મોટું Crop ખોલો ({rid})", 8, f'HYPERLINK("{crop_win}","🔍 મોટું Crop ખોલો ({rid})")') if crop_win else (4, "", 0)
        page_win = (doc_page_rel.get(did, "") or "").replace("/", "\\")
        page_cell = (5, "🔍 પૂરું પાનું", 8, f'HYPERLINK("{page_win}","🔍 પૂરું પાનું")') if page_win else (5, "", 0)

        wb.set_row(s1, rn, [
            (0, rid, 3),
            (1, doc_lbl, 5),
            (2, link_disp, 6, link_formula),
            (3, it["doubt_text"], 4),
            crop_cell,
            page_cell,
            (6, it["ocr_text"], 4),
            (7, st_val, 2),
            (8, saved.get("survey", ""), 2),
            (9, saved.get("area", ""), 2),
            (10, saved.get("aakar", ""), 2),
            (11, saved.get("free_text", ""), 2),
            (12, p2s_val, 7),
            (13, saved.get("phase2_clue", ""), 2),
            (14, f"{rid}|{did}|{it['row_idx']}", 5),
        ], height_pt=row_ht)
        # Note: keep floating images without DrawingML hlinkClick (Excel 2019 sends DrawingML hlinks to Chrome; bottom =HYPERLINK opens XnView!)
        wb.add_image(s1, png_b, col_0=4, row_0=rn - 1, w_px=wp, h_px=hp, off_x_px=5, off_y_px=3)
        if it["full_img"]:
            sq_b, sw, sh = _render_page_square_thumb(it["full_img"], (rid, it["bbox"], it["row_idx"], it["total_rows"]), size_px=76)
            wb.add_image(s1, sq_b, col_0=5, row_0=rn - 1, w_px=sw, h_px=sh, off_x_px=13, off_y_px=3)

    if items:
        wb.add_dropdown(s1, f"H3:H{len(items) + 2}", STATUS_CHOICES)
        wb.add_dropdown(s1, f"M3:M{len(items) + 2}", PHASE2_CHOICES)
    else:
        wb.set_row(s1, 3, [(0, "-", 5), (1, "હજુ સુધી કોઈ અસ્પષ્ટ (<85%) મુદ્દો નથી.", 5)], height_pt=24)

    # Sheet 2: પૂરા_પાના_ફોટા (Full-Page Context Scans with ShellExecute =HYPERLINK below preview)
    s2 = wb.add_sheet("પૂરા_પાના_ફોટા", [24, 28, 78], freeze_row=1, zoom_scale=85)
    wb.set_row(s2, 1, [
        (0, "દસ્તાવેજ / મૂળ ફાઈલ લિંક", 1),
        (1, "આ પાના પરના લાલ બોક્સ નંબર", 1),
        (2, "પૂરું પાનું (નીચેની લિંક ક્લિક = XnView MP)", 1),
    ], height_pt=28)

    p_row = 2
    for did, meta in by_doc.items():
        pg_png, p_w, p_h, p_rel = doc_page_meta[did]
        id_list = ", ".join(m[0] for m in meta["marks"])
        orig_rel = meta.get("orig_link") or did
        fname_short = os.path.basename(orig_rel.replace("\\", "/"))[:30]
        p_win = p_rel.replace("/", "\\")
        wb.set_row(s2, p_row, [
            (0, f"{did}\n({fname_short})", 6, f'HYPERLINK("{orig_rel}","ખોલો: {fname_short}")'),
            (1, f"{len(meta['marks'])} મુદ્દા: {id_list}\nમૂળ અક્ષર, સહી, ટોટલ અને આજુબાજુની લાઈનો અહીં જુઓ.", 5),
            (2, f"🔍 મોટું પૂરું પાનું ખોલો ({fname_short})", 8, f'HYPERLINK("{p_win}","🔍 મોટું પૂરું પાનું ખોલો ({fname_short})")'),
        ], height_pt=min(408.0, round(p_h * 0.77 + 26, 1)))
        wb.add_image(s2, pg_png, col_0=2, row_0=p_row - 1, w_px=p_w, h_px=p_h, off_x_px=6, off_y_px=3)
        p_row += 1

    # Sheet 3: સારાંશ_અને_માર્ગદર્શન (Summary & simple Gujarati instructions)
    s3 = wb.add_sheet("સારાંશ_અને_માર્ગદર્શન", [32, 65], freeze_row=1)
    ts_now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    guide_rows = [
        (1, "INTELDOC માનવ સમીક્ષા અને Phase-2 માર્ગદર્શિકા", f"પ્રોજેક્ટ: {inteldoc.safe_slug(project)} | અપડેટ: {ts_now}", 1),
        (2, "કુલ અસ્પષ્ટ મુદ્દા (Master Queue)", f"{len(items)} (દરેક નવા/જૂના ટેસ્ટ આ એક જ ફાઈલમાં ભેગા થશે — જૂના જવાબ ક્યારેય ભૂંસાશે નહિ)", 3),
        (3, "તમે ઉકેલેલ / સુધારેલ મુદ્દા", f"{done_cnt}", 5),
        (4, "Phase-2 (બહુ-દસ્તાવેજ) માટે નિશાન કરેલ", f"{p2_cnt}", 7),
        (5, "હજુ બાકી (Pending)", f"{pending_cnt}", 4),
        (6, "પગલું ૧ — 1-ક્લિક મોટો ફોટો જુઓ", "Tab 1 માં Col E નીચે '🔍 મોટું Crop ખોલો' અથવા Col F નીચે '🔍 પૂરું પાનું' લિંક પર ક્લિક કરો — XnView MP માં મોટો ફોટો ખૂલશે!", 5),
        (7, "પગલું ૨ — પીળા ખાનામાં જવાબ લખો", "Col H માં સ્થિતિ પસંદ કરો અને Col I/J/K માં તમે જે વાંચો છો તે ગુજરાતી, English કે Hinglish માં લખો (દા.ત. 62/1p1 કે ૧/૦૪).", 2),
        (8, "પગલું ૩ — તમને પણ અસ્પષ્ટ લાગે તો?", "Col L માં પસંદ કરો કે આ મુદ્દો ૧૯૫૩-૨૦૧૬ ના બીજા દસ્તાવેજો / મોંઘી ટ્રી / કેનાલ ડેટા પરથી Phase 2 માં ઉકેલી શકાય છે, અને Col M માં તમારી નોંધ લખો.", 7),
        (9, "પગલું ૪ — Save (Ctrl+S) કરો", "ફાઈલ સેવ કરીને Minchi ને કહો — Phase 1 માં ફક્ત તમારું સાચું વાંચન સેવ થશે, અને Phase 2 માં તમારી નોંધ મુજબ આખું Reasoning Engine ચાલશે.", 5),
    ]
    for rn, col_a, col_b, st_i in guide_rows:
        wb.set_row(s3, rn, [(0, col_a, 1 if rn == 1 else 3), (1, col_b, st_i)], height_pt=46 if rn >= 6 else 30)

    wb.save(xlsx_path)
    return {
        "project": inteldoc.safe_slug(project),
        "review_items": len(items),
        "full_pages": p_row - 2,
        "done_by_human": done_cnt,
        "marked_phase2": p2_cnt,
        "pending": pending_cnt,
        "review_xlsx": xlsx_path,
    }


def _split_human_area(area_txt: str) -> Tuple[str, str]:
    """Best-effort extract AG (`1/04`, `9=5`, `21-5`) & Ha (`0-64-80`, `0-82-53`, `0.4452`) cleanly."""
    s = (area_txt or "").strip()
    if not s:
        return "", ""
    ha_m = re.search(r"(\d+\s*-\s*\d{1,2}\s*-\s*\d{1,2}|\d+\.\d{4})", s)
    ha = ha_m.group(1).replace(" ", "") if ha_m else ""
    rem = s.replace(ha_m.group(0), " ", 1) if ha_m else s
    ag_m = re.search(r"(?<![-\d/=])(\d{1,2}\s*[/=\-]\s*\d{1,2})(?![-\d/=])", rem)
    ag = ag_m.group(1).replace(" ", "") if ag_m else ""
    return ag, ha


def _parse_ocr_fallback_fields(ocr_cell: str) -> Tuple[str, str, str, str]:
    """Extract (survey, ag, ha, aakar) fallback from Col G ('મૂળ: ...') when structured_rows was wiped."""
    txt = str(ocr_cell or "")
    for ln in txt.splitlines():
        s = ln.strip()
        if s.startswith("મૂળ:"):
            raw_part = s[len("મૂળ:"):].strip()
            parts = [re.sub(r"\[UNCERTAIN[^\]]*\]", "", p).strip() for p in raw_part.split("|")]
            while len(parts) < 4:
                parts.append("")
            return parts[0], parts[1], parts[2], parts[3]
    return "", "", "", ""


def _ensure_fallback_table(d: Dict, srows: List[Dict]) -> None:
    """When structured_rows is restored on a doc whose tables became empty, build a clean renderable table."""
    if not srows:
        return
    tbls = d.get("tables") or []
    first_tbl = tbls[0] if (tbls and isinstance(tbls[0], list) and tbls[0] and isinstance(tbls[0][0], list)) else (tbls if (tbls and isinstance(tbls[0], list)) else None)
    data_cnt = 0
    if first_tbl:
        for tr in first_tbl:
            if not isinstance(tr, list):
                continue
            rtxt = " ".join((c.get("text", "") if isinstance(c, dict) else str(c or "")) for c in tr)
            if any(k in rtxt for k in ("સ.નં", "સર્વે", "કુલ", "total")):
                continue
            if any(str(c.get("text", "") if isinstance(c, dict) else (c or "")).strip() for c in tr):
                data_cnt += 1
    if data_cnt >= len(srows):
        return
    tot = d.get("totals") or {}
    built = [["સર્વે નં.", "એકર-ગુંઠા", "હે.આરે.ચો.મી.", "આકાર", "નોંધ"]]
    for sr in srows:
        built.append([
            str(sr.get("survey", "") or ""),
            str(sr.get("ag", "") or ""),
            str(sr.get("ha", "") or ""),
            str(sr.get("aakar", "") or ""),
            str(sr.get("notes", "") or ""),
        ])
    if any(str(tot.get(k, "") or "").strip() for k in ("ag", "ha", "aakar")):
        built.append(["અનું કુલ", str(tot.get("ag", "") or ""), str(tot.get("ha", "") or ""), str(tot.get("aakar", "") or ""), ""])
    d["tables"] = [built]


def import_review_xlsx(project: str, xlsx_path: str) -> Dict:
    """Import Hitul's edited Gujarati/English/Hinglish answers cleanly into INTELDOC, SQLite & JSONs."""
    if not os.path.exists(xlsx_path):
        raise FileNotFoundError(f"Review XLSX missing: {xlsx_path}")
    pdir = inteldoc.proj_dir(project)
    jdir = os.path.join(pdir, "extracted_json")
    rows = _read_sheet_rows(xlsx_path)

    imported = 0
    touched_docs = set()
    feed = inteldoc.load_feed(project)
    feed.setdefault("human_eye_reviews", [])

    for rm in rows:
        if "|" in rm.get(14, ""):
            rid, did, ridx_s = rm[14].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 7, 8, 9, 10, 11, 12, 13
        elif "|" in rm.get(13, ""):
            rid, did, ridx_s = rm[13].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 7, 8, 9, 10, -1, 11, 12
        elif "|" in rm.get(12, ""):
            rid, did, ridx_s = rm[12].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 6, 7, 8, 9, -1, 10, 11
        elif "|" in rm.get(11, ""):
            rid, did, ridx_s = rm[11].split("|", 2)
            st_col, sv_col, ar_col, ak_col, ft_col, p2s_col, p2c_col = 5, 6, 7, 9, -1, 10, 10
        else:
            continue
        try:
            ridx = int(ridx_s)
        except Exception:
            continue

        status = rm.get(st_col, "").strip()
        sv = rm.get(sv_col, "").strip()
        area_raw = rm.get(ar_col, "").strip()
        ag_p, ha_p = _split_human_area(area_raw)
        ag = ag_p or (area_raw if area_raw and not ha_p else "")
        ha = ha_p
        ak = rm.get(ak_col, "").strip()
        ft = rm.get(ft_col, "").strip() if ft_col >= 0 else ""
        p2_scope = rm.get(p2s_col, "").strip()
        p2_clue = rm.get(p2c_col, "").strip()

        is_pending = (not status or "Pending" in status or "બાકી" in status) and not p2_scope.startswith("હા")
        if is_pending and not any((sv, area_raw, ak, ft, p2_clue)):
            continue

        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        is_unreadable = "અવાચ્ય" in status or "UNREADABLE" in status.upper()
        is_talati_err = "તલાટી" in status or "TALATI" in status.upper()
        is_pending_raw = not status or "Pending" in status or "બાકી" in status
        is_explicit_p2 = "Phase 2" in status
        is_hard_p2 = is_explicit_p2 or p2_scope.startswith("હા")
        if is_talati_err:
            proof_lbl = "[HUMAN-VERIFIED TALATI-ERR]"
        elif is_unreadable:
            proof_lbl = "[UNREADABLE-PARTIAL]" if any((sv, area_raw, ak)) else "[UNREADABLE-EYE]"
        elif is_explicit_p2 or (is_hard_p2 and is_pending_raw):
            proof_lbl = "[HUMAN-PHASE2-PARTIAL]" if any((sv, area_raw, ak)) else "[HUMAN-PHASE2-DEFER]"
        else:
            proof_lbl = "[HUMAN-VERIFIED 100%]"

        rec = {
            "ts": ts, "review_id": rid, "doc_id": did, "row_idx": ridx,
            "status": status or "સુધારેલ (Corrected)", "proof_status": proof_lbl,
            "survey": sv, "area": area_raw,
            "ag": ag, "ha": ha, "aakar": ak, "free_text": ft, "phase2_scope": p2_scope, "phase2_clue": p2_clue,
        }
        feed["human_eye_reviews"] = [x for x in feed["human_eye_reviews"] if not (x.get("doc_id") == did and int(x.get("row_idx", -1)) == ridx)]
        feed["human_eye_reviews"].append(rec)
        if p2_clue or p2_scope.startswith("હા"):
            clue_tag = f"[HUMAN-EYE {did[-20:]} R{ridx} | {p2_scope}] {p2_clue}".strip()
            if clue_tag not in feed["writer_hints"]:
                feed["writer_hints"].append(clue_tag)

        jpath = os.path.join(jdir, did + ".json")
        if ridx == 0:
            if os.path.exists(jpath):
                d = json.load(open(jpath, encoding="utf-8"))
                d.setdefault("totals_raw", dict(d.get("totals") or {}))
                tot = d.setdefault("totals", {})
                if ag:
                    tot["ag"] = ag
                if ha:
                    tot["ha"] = ha
                if ak:
                    tot["aakar"] = ak
                if ag or ha or ak:
                    d["totals_human_verified"] = True
                if is_talati_err:
                    d["talati_math_error_confirmed"] = True
                    d["talati_math_note"] = p2_clue or status
                d["cross_confirm_flags"] = []
                # Sync updated totals into `અનું કુલ` row inside `tables` if present
                for tbl in (d.get("tables") or []):
                    if isinstance(tbl, list):
                        for trow in tbl:
                            if isinstance(trow, list) and trow and ("કુલ" in str(trow[0]) or "total" in str(trow[0]).lower()):
                                if len(trow) >= 4:
                                    if ag and len(trow) > 1:
                                        trow[1] = ag
                                    if ha and len(trow) > 2:
                                        trow[2] = ha
                                    if ak:
                                        trow[3 if len(trow) > 3 else 2] = ak
                with open(jpath, "w", encoding="utf-8") as jf:
                    json.dump(d, jf, indent=2, ensure_ascii=False)
                touched_docs.add(did)
            imported += 1
            continue

        ocr_raw_cell = rm.get(st_col - 1, "")
        fb_sv, fb_ag, fb_ha, fb_ak = _parse_ocr_fallback_fields(ocr_raw_cell)

        doc_year_val = ""
        if os.path.exists(jpath):
            d = json.load(open(jpath, encoding="utf-8"))
            doc_year_val = str(d.get("doc_year") or (d.get("_meta") or {}).get("year") or d.get("date") or "")
            srows = d.get("structured_rows") or []
            if ridx >= 1:
                was_missing_slot = ridx > len(srows)
                while len(srows) < ridx:
                    srows.append({"survey": "", "ag": "", "ha": "", "aakar": "", "struck": False, "notes": ""})
                target = srows[ridx - 1]
                if was_missing_slot:
                    d.setdefault("_meta", {})["restored_from_human_xlsx"] = True
                    if not target.get("survey") and fb_sv:
                        target["survey"] = fb_sv
                    if not target.get("ag") and fb_ag:
                        target["ag"] = fb_ag
                    if not target.get("ha") and fb_ha:
                        target["ha"] = fb_ha
                    if not target.get("aakar") and fb_ak:
                        target["aakar"] = fb_ak
                target.setdefault("algo_raw", {k: target.get(k, "") for k in ("survey", "ag", "ha", "aakar", "struck", "notes")})
                if sv:
                    target["survey"] = sv
                if ag:
                    target["ag"] = ag
                if ha:
                    target["ha"] = ha
                if ak:
                    target["aakar"] = ak
                if ft:
                    ft_tag = f"[FREE_TEXT: {ft}]"
                    if ft_tag not in str(target.get("notes", "")):
                        target["notes"] = (str(target.get("notes", "")) + " " + ft_tag).strip()
                if p2_clue or p2_scope.startswith("હા") or is_talati_err:
                    note_bit = f"[EYE: {p2_clue or (status if is_talati_err else p2_scope)}]"
                    if note_bit not in str(target.get("notes", "")):
                        target["notes"] = (str(target.get("notes", "")) + " " + note_bit).strip()
                target["proof_status"] = proof_lbl
                if proof_lbl in ("[HUMAN-VERIFIED 100%]", "[HUMAN-VERIFIED TALATI-ERR]"):
                    target["algo_prob"] = 1.0
                elif "PARTIAL" in proof_lbl:
                    target["algo_prob"] = 0.5
                else:
                    target["algo_prob"] = 0.0
                d["structured_rows"] = srows
                _ensure_fallback_table(d, srows)
                import algomatrix as am
                am._sync_solved_rows_to_tables(d, srows)
                with open(jpath, "w", encoding="utf-8") as jf:
                    json.dump(d, jf, indent=2, ensure_ascii=False)
                touched_docs.add(did)

        conn = inteldoc.init_db(project)
        existing_row = conn.execute(
            "SELECT id FROM land_rows WHERE doc_id = ? AND row_idx = ?",
            (did, ridx - 1),
        ).fetchone()
        ev_txt = f"human_eye:{rid} {p2_scope} {p2_clue[:60]}".strip()
        if existing_row:
            conn.execute(
                """UPDATE land_rows SET
                    survey_solved = COALESCE(NULLIF(?, ''), survey_solved),
                    ag_solved = COALESCE(NULLIF(?, ''), ag_solved),
                    ha_solved = COALESCE(NULLIF(?, ''), ha_solved),
                    aakar_solved = COALESCE(NULLIF(?, ''), aakar_solved),
                    proof_status = ?,
                    evidence = ?
                   WHERE doc_id = ? AND row_idx = ?""",
                (sv, ag, ha, ak, proof_lbl, ev_txt, did, ridx - 1),
            )
        else:
            sv_ins = sv or fb_sv
            ag_ins = ag or fb_ag
            ha_ins = ha or fb_ha
            ak_ins = ak or fb_ak
            conn.execute(
                """INSERT INTO land_rows
                   (doc_id, doc_year, row_idx, survey_raw, survey_solved, ag_raw, ag_solved,
                    ha_raw, ha_solved, aakar_raw, aakar_solved, owner_raw, owner_solved, struck_json, proof_status, evidence)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', '[]', ?, ?)""",
                (did, doc_year_val, ridx - 1, fb_sv or sv_ins, sv_ins, fb_ag or ag_ins, ag_ins, fb_ha or ha_ins, ha_ins, fb_ak or ak_ins, ak_ins, proof_lbl, ev_txt),
            )
        conn.commit()
        conn.close()
        imported += 1

    inteldoc.save_feed(project, feed)
    learned = {}
    try:
        import reading_learner as rl
        learned = rl.distill_from_human_reviews(project)
    except Exception:
        pass
    return {"project": inteldoc.safe_slug(project), "imported_rows": imported, "updated_docs": sorted(touched_docs), "learned": learned}


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Cumulative Gujarati Interactive Excel Human-Eye Review CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pe = sub.add_parser("export")
    pe.add_argument("project")
    pe.add_argument("--out", default="")
    pi = sub.add_parser("import")
    pi.add_argument("project")
    pi.add_argument("xlsx")
    args = ap.parse_args()
    if args.cmd == "export":
        res = export_review_xlsx(args.project, args.out or None)
        # Keep 'Step3_Clusters' visual tab synced automatically whenever step3_crops.db exists
        loop_b_py = os.path.join(WS, "scripts", "loop_b_link_excel.py")
        if os.path.exists(loop_b_py) and os.path.exists(os.path.join(WS, "step3_out", "step3_crops.db")):
            try:
                import subprocess
                subprocess.run([sys.executable, loop_b_py], cwd=WS, check=False)
                res["step3_clusters_synced"] = True
            except Exception as _lb_e:
                res["step3_clusters_synced"] = False
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.cmd == "import":
        print(json.dumps(import_review_xlsx(args.project, args.xlsx), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
