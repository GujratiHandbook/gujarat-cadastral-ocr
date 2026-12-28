#!/usr/bin/env python3
"""Algomatrix v8 — Multi-Layer Optical, Handwriting Exemplar & Probabilistic Forensic Solver.

Combines 4 independent evidence channels on hard handwritten Gujarat revenue docs (7/12, 8A, Varsai):
1. OpticalSplitter: Splits one row/cell into 5 parallel views:
   [A] Native RGB 3x (preserves blue pen vs black print vs red ink)
   [B] Blue/Violet Ink Channel Isolation + CLAHE (strips yellowed paper & grey borders)
   [C] Morphological Grid-Line Removal + Adaptive Contrast (clears ledger lines cutting digits)
   [D] Micro-Slant -2.5deg & [E] Micro-Slant +2.5deg (normalizes cursive slant)
2. ExemplarBank: Builds an intra-page & cross-corpus Writer Handwriting Reference Strip
   plus Statistical Survey/Area Priors from `land_ledger.db` & `INTELDOC`.
3. AlgomatrixSolver: Scores Top-K hypotheses per doubtful row across:
   - Multi-frame / multi-model vision votes
   - Cursive Gujarati digit/survey confusion proximity (`CONFUSION`)
   - Horizontal conservation (`એ.ગુ.` <-> `હેક.આર` within `101.171` sqm/guntha)
   - Reverse Vertical Closure (`Missing = ColumnTotal - Sum(CleanRows)`)
   - Longitudinal Savani Corpus Priors (without overwriting historical titles)
4. Produces explicit `[RAW]`, `[Top-1 Solved + Prob %]`, `[Runner-Up]`, and `[Audit Trail]`.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
WS = os.environ.get("INTEL_WORKSPACE", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, TOOLS_DIR)

import inteldoc
import land_math_solver as lms
import doc_grounding as dg

try:
    import reading_learner
except ImportError:
    reading_learner = None

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
except ImportError:
    Image = ImageDraw = ImageEnhance = ImageFilter = ImageFont = ImageOps = None

try:
    import numpy as np
except ImportError:
    np = None

try:
    import cv2
except ImportError:
    cv2 = None


def _draw_panel_label(pil_img, text: str):
    if ImageDraw is None:
        return pil_img
    d = ImageDraw.Draw(pil_img)
    box_w = min(pil_img.width, max(90, len(text) * 8 + 12))
    d.rectangle([0, 0, box_w, 22], fill=(20, 35, 70))
    d.text((6, 4), text, fill=(255, 255, 255))
    return pil_img


def analyze_chek_chak(rgb_patch) -> Dict:
    """Estimate pen strike-through probability on a cell crop using edge orientation & density."""
    if cv2 is not None and np is not None:
        arr = np.array(rgb_patch)
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        inv = cv2.bitwise_not(gray)
        edges = cv2.Canny(inv, 45, 130)
        lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=18, minLineLength=max(12, int(arr.shape[1] * 0.28)), maxLineGap=6)
        horiz_or_diag = 0
        if lines is not None:
            for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
                angle = abs(np.degrees(np.arctan2(y2 - y1, max(1, abs(x2 - x1)))))
                if angle <= 38.0:
                    horiz_or_diag += 1
        dark_ratio = float(np.mean(gray < 140))
        return {
            "strike_lines": horiz_or_diag,
            "dark_ratio": round(dark_ratio, 3),
            "likely_struck": bool(horiz_or_diag >= 1 and dark_ratio > 0.05),
        }
    return {"strike_lines": 0, "dark_ratio": 0.0, "likely_struck": False}


def make_multiview_strip(img_or_path, bbox: Optional[Tuple[int, int, int, int]], label: str, out_path: str, scale: int = 3, meta_cache: Optional[Dict] = None) -> Dict:
    """Generate (or reuse cached) 5-panel optical strip `[A:RGB, B:InkLayer, C:NoGrid, D:-2.5, E:+2.5]`."""
    if meta_cache and os.path.exists(out_path) and os.path.getsize(out_path) > 512:
        if meta_cache.get("bbox") == (list(bbox) if bbox else None):
            return {
                "strip_path": out_path,
                "size": tuple(meta_cache.get("size") or (0, 0)),
                "chek_chak": meta_cache.get("chek_chak") or {"likely_struck": False},
                "bbox": meta_cache.get("bbox"),
                "cache_hit": True,
            }
    if Image is None:
        raise RuntimeError("PIL unavailable for optical splitting")
    base_img = Image.open(img_or_path).convert("RGB") if isinstance(img_or_path, str) else img_or_path.convert("RGB")
    if bbox is not None:
        x0, y0, x1, y1 = bbox
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(base_img.width, x1), min(base_img.height, y1)
        patch = base_img.crop((x0, y0, max(x0 + 10, x1), max(y0 + 10, y1)))
    else:
        patch = base_img

    chek_info = analyze_chek_chak(patch)
    tw, th = max(60, patch.width * scale), max(40, patch.height * scale)
    up_rgb = patch.resize((tw, th), Image.LANCZOS)

    if cv2 is not None and np is not None:
        arr = np.array(up_rgb)
        r_ch, g_ch, b_ch = arr[:, :, 0].astype(np.float32), arr[:, :, 1].astype(np.float32), arr[:, :, 2].astype(np.float32)

        # Panel B: Smooth RGB difference ink isolation (avoids LAB 4:2:0 JPEG 8x8 blockiness)
        r_s = cv2.GaussianBlur(r_ch, (3, 3), 0)
        g_s = cv2.GaussianBlur(g_ch, (3, 3), 0)
        b_s = cv2.GaussianBlur(b_ch, (3, 3), 0)
        lum = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY).astype(np.float32)
        blue_pop = np.clip(b_s - np.maximum(r_s, g_s) * 0.85, 0, 140) * 2.0
        ink_strength = np.clip((242.0 - lum) * 0.65 + blue_pop, 0, 255).astype(np.uint8)
        clahe_b = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(4, 4))
        ink_inv = cv2.normalize(255 - clahe_b.apply(ink_strength), None, 0, 255, cv2.NORM_MINMAX)
        p_ink = Image.fromarray(np.stack([ink_inv] * 3, axis=-1))

        # Panel C: Morphological grid-line removal + boosted charcoal ink strokes on clean white
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
        g_clahe = clahe.apply(gray)
        inv = 255 - g_clahe
        h_k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, tw // 10), 1))
        v_k = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, th // 3)))
        lines_h = cv2.morphologyEx(inv, cv2.MORPH_OPEN, h_k)
        lines_v = cv2.morphologyEx(inv, cv2.MORPH_OPEN, v_k)
        no_grid = np.clip(inv.astype(np.int16) - (lines_h.astype(np.int16) + lines_v.astype(np.int16)), 0, 255).astype(np.uint8)
        # Mild contrast gain so strokes stay crisp dark without erasing faint handwritten digits
        no_grid_boost = np.clip(no_grid.astype(np.float32) * 1.85 - 22.0, 0, 255).astype(np.uint8)
        no_grid_rgb = 255 - no_grid_boost
        p_nogrid = Image.fromarray(np.stack([no_grid_rgb] * 3, axis=-1))
    else:
        gray = ImageOps.grayscale(up_rgb)
        p_ink = ImageOps.autocontrast(gray, cutoff=2).convert("RGB")
        p_nogrid = ImageOps.autocontrast(gray.filter(ImageFilter.UnsharpMask(radius=2, percent=150)), cutoff=1).convert("RGB")

    p_m25 = up_rgb.rotate(-2.5, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
    p_p25 = up_rgb.rotate(2.5, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))

    panels = [
        _draw_panel_label(up_rgb.copy(), f"A:RGB {label}"),
        _draw_panel_label(p_ink, "B:BlueInk"),
        _draw_panel_label(p_nogrid, "C:NoGrid+CLAHE"),
        _draw_panel_label(p_m25, "D:Slant -2.5deg"),
        _draw_panel_label(p_p25, "E:Slant +2.5deg"),
    ]

    pad = 8
    strip_w = tw
    strip_h = len(panels) * th + (len(panels) + 1) * pad
    canvas = Image.new("RGB", (strip_w, strip_h), (242, 244, 248))
    y = pad
    for pnl in panels:
        canvas.paste(pnl, (0, y))
        y += th + pad
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, quality=94)
    return {
        "strip_path": out_path,
        "size": (strip_w, strip_h),
        "chek_chak": chek_info,
        "bbox": list(bbox) if bbox else None,
        "cache_hit": False,
    }


def detect_ledger_body_band(img) -> Tuple[float, float]:
    """Detect data rows vertical span [y_start_frac, y_end_frac] using printed header/total horizontal rules."""
    if cv2 is not None and np is not None:
        try:
            g = np.array(img.convert("L"))
            h, w = g.shape
            inv = (g < 135).astype(np.uint8)
            row_frac = inv[:, int(w * 0.08):int(w * 0.90)].mean(axis=1)
            # Column header bottom border usually sits between 24% and 62% height
            hdr_cands = [y for y in range(int(h * 0.24), int(h * 0.62)) if row_frac[y] > 0.38]
            top_f = (hdr_cands[-1] / float(h)) + 0.015 if hdr_cands else 0.385
            # Bottom ledger border / Total line sits below header+15% up to 90% height
            min_bot = max(int(h * 0.64), int(h * (top_f + 0.15)))
            bot_cands = [y for y in range(min_bot, int(h * 0.90)) if row_frac[y] > 0.35]
            bot_f = (bot_cands[0] / float(h)) - 0.01 if bot_cands else 0.77
            if 0.24 <= top_f <= 0.66 and (bot_f - top_f) >= 0.15:
                return round(top_f, 3), round(bot_f, 3)
        except Exception:
            pass
    return 0.39, 0.77


def build_exemplar_strip(img_or_path, rows: List[Dict], audit: Dict, out_path: str) -> Dict:
    """Harvest verified clean (or fallback non-uncertain + total) rows into a Writer Reference Strip."""
    if Image is None or not rows or (isinstance(img_or_path, str) and not os.path.exists(img_or_path)):
        return {"exemplar_path": "", "verified_rows": []}
    issue_idxs = {iss["row_idx"] for iss in (audit.get("row_issues") or [])}
    clean_idxs = []
    for i, r in enumerate(rows):
        blob = json.dumps(r, ensure_ascii=False)
        if i not in issue_idxs and "[UNCERTAIN" not in blob and "[STRUCK" not in blob and not r.get("struck") and (r.get("survey") or r.get("ag")):
            clean_idxs.append(i)
    # Fallback when ALL rows had minor math drift: still sample non-uncertain clean rows so Vision sees Talati's strokes
    if not clean_idxs:
        for i, r in enumerate(rows):
            if "[UNCERTAIN" not in json.dumps(r, ensure_ascii=False) and not r.get("struck") and (r.get("survey") or r.get("ag")):
                clean_idxs.append(i)
        if not clean_idxs:
            clean_idxs = [0]

    img = Image.open(img_or_path).convert("RGB") if isinstance(img_or_path, str) else img_or_path.convert("RGB")
    w, h = img.size
    n_rows = max(1, len(rows))
    top_f, bot_f = detect_ledger_body_band(img)
    span_f = bot_f - top_f
    crops = []
    used = []
    for idx in clean_idxs[:3]:
        rel_y = top_f + ((idx + 0.5) / float(n_rows)) * span_f
        y0, y1 = max(0, int((rel_y - 0.048) * h)), min(h, int((rel_y + 0.052) * h))
        patch = img.crop((int(w * 0.02), y0, int(w * 0.65), y1))
        patch = patch.resize((max(120, patch.width * 2), max(48, patch.height * 2)), Image.LANCZOS)
        r = rows[idx]
        tag = "REF" if idx in issue_idxs else "CLEAN"
        lbl = f"{tag} R{idx + 1}: S={lms.normalize_digits(r.get('survey',''))} AG={lms.normalize_digits(r.get('ag',''))} HA={lms.normalize_digits(r.get('ha',''))}"
        _draw_panel_label(patch, lbl[:48])
        crops.append(patch)
        used.append({"row_idx": idx, "survey": r.get("survey", ""), "ag": r.get("ag", ""), "ha": r.get("ha", ""), "aakar": r.get("aakar", "")})

    cw = max(c.width for c in crops)
    ch = sum(c.height + 6 for c in crops) + 6
    canvas = Image.new("RGB", (cw, ch), (245, 250, 245))
    y = 6
    for c in crops:
        canvas.paste(c, (0, y))
        y += c.height + 6
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, quality=93)
    return {"exemplar_path": out_path, "verified_rows": used}


def load_corpus_priors(project: str) -> Dict:
    """Gather statistical survey/area/owner priors from INTELDOC + SQLite `land_ledger.db`."""
    priors = {"surveys": Counter(), "areas_by_survey": defaultdict(list), "owners": Counter(), "anchors": []}
    if not project:
        return priors
    if os.path.exists(inteldoc.json_path(project)):
        feed = inteldoc.load_feed(project)
        for a in feed.get("anchors", []):
            sv = lms.normalize_digits(a.get("survey", "")).lower().replace(" ", "")
            if sv:
                priors["surveys"][sv] += 3
                priors["areas_by_survey"][sv].append({"ag": a.get("ag", ""), "ha": a.get("ha", ""), "aakar": a.get("aakar", ""), "year": a.get("year", ""), "role": a.get("role", "original_title")})
        priors["anchors"] = feed.get("anchors", [])
    dbp = inteldoc.db_path(project)
    if os.path.exists(dbp):
        try:
            con = sqlite3.connect(dbp)
            for sv, ag, ha, ak, own, yr in con.execute("SELECT survey_solved, ag_solved, ha_solved, aakar_solved, owner_solved, doc_year FROM land_rows").fetchall():
                svn = lms.normalize_digits(sv or "").lower().replace(" ", "")
                if svn:
                    priors["surveys"][svn] += 1
                    if ag or ha or ak:
                        priors["areas_by_survey"][svn].append({"ag": ag or "", "ha": ha or "", "aakar": ak or "", "year": yr or "", "role": "ledger"})
                if own:
                    priors["owners"][own] += 1
            con.close()
        except Exception:
            pass
    return priors


def deduce_missing_from_total(rows: List[Dict], totals: Dict, target_idx: int) -> Dict:
    """Algebraically deduce what row `target_idx` MUST be so `Sum(all rows) == અનું કુલ`."""
    out = {}
    if not totals or target_idx < 0 or target_idx >= len(rows):
        return out
    others = [r for i, r in enumerate(rows) if i != target_idx]

    # 1. Acre-Guntha base-40 deduction
    tot_ag = lms.parse_ag(totals.get("ag", ""))
    other_ags = [lms.parse_ag(r.get("ag", "")) for r in others]
    if tot_ag and all(x is not None for x in other_ags):
        diff_g = lms.ag_to_guntha(*tot_ag) - sum(lms.ag_to_guntha(*x) for x in other_ags)
        if 0 < diff_g < 4000:
            da, dg = lms.guntha_to_ag(diff_g)
            out["ag"] = f"{da}/{dg:02d}"
            out["ag_guntha"] = diff_g

    # 2. Hectare-Are-Sqm base-100 deduction
    tot_ha = lms.parse_ha(totals.get("ha", ""))
    other_has = [lms.parse_ha(r.get("ha", "")) for r in others]
    if tot_ha and all(x is not None for x in other_has):
        diff_sqm = tot_ha[3] - sum(x[3] for x in other_has)
        if 50 < diff_sqm < 200000:
            eh, rem = diff_sqm // 10000, diff_sqm % 10000
            out["ha"] = f"{eh}-{rem // 100:02d}-{rem % 100:02d}"
            out["ha_sqm"] = diff_sqm

    # 3. Aakar decimal deduction
    tot_ak = lms.parse_decimal(totals.get("aakar", ""))
    other_aks = [lms.parse_decimal(r.get("aakar", "")) for r in others]
    if tot_ak is not None and all(x is not None for x in other_aks):
        diff_ak = round(tot_ak - sum(other_aks), 2)
        if 0 < diff_ak < 500:
            out["aakar"] = f"{diff_ak:.2f}"

    return out


def _clean_cand(val: str) -> str:
    return lms.normalize_digits(lms.active_only(str(val or ""))).strip()


def score_row_candidate(
    raw_row: Dict,
    cand: Dict,
    priors: Dict,
    deduced: Dict,
    is_premetric: bool = False,
    pure_reading: bool = True,
    learned_subs: Optional[Dict[Tuple[str, str], float]] = None,
) -> Dict:
    """Compute probabilistic posterior confidence [0..0.99] + exact itemized evidence trail."""
    ev = []
    # Weights shift dynamically when Hectare column doesn't exist OR when Phase-1 pure_reading disables cross-year priors
    if pure_reading:
        w_vis = 0.40 if not is_premetric else 0.50
        w_conf = 0.15 if not is_premetric else 0.17
        w_hz = 0.25 if not is_premetric else 0.0
        w_vert = 0.20 if not is_premetric else 0.33
        w_prior = 0.0
    else:
        w_vis = 0.35 if not is_premetric else 0.40
        w_conf = 0.15 if not is_premetric else 0.15
        w_hz = 0.20 if not is_premetric else 0.0
        w_vert = 0.20 if not is_premetric else 0.30
        w_prior = 0.10 if not is_premetric else 0.15

    # 1. Optical multi-frame ensemble vote
    v_prob = max(0.05, min(0.99, float(cand.get("vision_prob", 0.55))))
    s_vis = w_vis * v_prob
    ev.append(f"vis={v_prob:.2f}")

    # 2. Cursive confusion fit against raw read
    raw_ag, c_ag = _clean_cand(raw_row.get("ag")), _clean_cand(cand.get("ag"))
    raw_ha, c_ha = _clean_cand(raw_row.get("ha")), _clean_cand(cand.get("ha"))
    raw_sv, c_sv = _clean_cand(raw_row.get("survey")), _clean_cand(cand.get("survey"))
    sim_parts = []
    if raw_ag and c_ag:
        sim_parts.append(1.0 if raw_ag == c_ag else max(0.25, lms.confusion_score(raw_ag, c_ag)))
    if not is_premetric and raw_ha and c_ha:
        sim_parts.append(1.0 if raw_ha == c_ha else max(0.25, lms.confusion_score(raw_ha, c_ha)))
    if raw_sv and c_sv:
        sim_parts.append(1.0 if raw_sv.lower() == c_sv.lower() else max(0.2, lms.confusion_score(raw_sv, c_sv)))
    sim = sum(sim_parts) / len(sim_parts) if sim_parts else 0.5
    if learned_subs and sim < 0.99:
        r_digits = re.sub(r"\D", "", raw_ag or raw_ha or raw_sv)
        c_digits = re.sub(r"\D", "", c_ag or c_ha or c_sv)
        if r_digits and len(r_digits) == len(c_digits):
            l_hits = [learned_subs[(rc, cc)] for rc, cc in zip(r_digits, c_digits) if rc != cc and (rc, cc) in learned_subs]
            if l_hits:
                sim = min(1.0, sim + 0.06)
                ev.append(f"learned_writer_sub(+0.06)")
    s_conf = w_conf * sim
    ev.append(f"cursive={sim:.2f}")

    # 3. Horizontal physical area conservation (એ.ગુ. <-> હેક.આર) + impossibility guard
    s_hz = 0.0
    hz_status = ""
    hz_dp = 0.0
    if not is_premetric:
        if c_ag and c_ha:
            hz = lms.horizontal_check(c_ag, c_ha, tol_pct=8.0)
            hz_status = hz.get("status", "")
            hz_dp = float(hz.get("diff_pct", 0.0) or 0.0)
            if hz_status == "PASS":
                hz_fit = 1.0 if hz_dp <= 2.0 else (0.9 if hz_dp <= 5.0 else 0.78)
                s_hz = w_hz * hz_fit
                ev.append(f"hz=PASS({hz_dp}%)")
            elif hz_status == "MISMATCH":
                s_hz = w_hz * 0.02
                ev.append(f"hz=MISMATCH({hz_dp}%)")
        else:
            s_hz = w_hz * 0.35

    # 4. Vertical column closure deduction match
    s_vert = 0.0
    vert_hits = []
    if deduced.get("ag") and c_ag:
        pa, pd = lms.parse_ag(c_ag), lms.parse_ag(deduced["ag"])
        if pa and pd:
            dg = abs(lms.ag_to_guntha(*pa) - lms.ag_to_guntha(*pd))
            if dg == 0:
                vert_hits.append(1.0)
                ev.append(f"vert_ag=EXACT({deduced['ag']})")
            elif dg <= 2:
                vert_hits.append(0.75)
                ev.append(f"vert_ag~={deduced['ag']}(+-{dg}g)")
            else:
                vert_hits.append(0.1)
    if deduced.get("ha_sqm") and c_ha:
        ph = lms.parse_ha(c_ha)
        if ph:
            dsq = abs(ph[3] - deduced["ha_sqm"])
            if dsq <= 10:
                vert_hits.append(1.0)
                ev.append(f"vert_ha=EXACT({deduced['ha']})")
            elif dsq <= 150:
                vert_hits.append(0.7)
            else:
                vert_hits.append(0.1)
    if deduced.get("aakar") and _clean_cand(cand.get("aakar")):
        da = abs((lms.parse_decimal(cand.get("aakar")) or 0) - float(deduced["aakar"]))
        if da <= 0.05:
            vert_hits.append(1.0)
            ev.append(f"vert_ak=EXACT({deduced['aakar']})")
    s_vert = w_vert * (sum(vert_hits) / len(vert_hits) if vert_hits else 0.72)

    # 5. Cross-Corpus Savani DB Prior (ONLY in Phase-2 when pure_reading=False)
    s_prior = 0.0
    if not pure_reading:
        sv_key = c_sv.lower().replace(" ", "").replace(".", "/")
        known_surveys = {k.replace(".", "/"): v for k, v in priors.get("surveys", {}).items()}
        if sv_key and sv_key in known_surveys:
            p_fit = 0.75
            areas = priors["areas_by_survey"].get(sv_key, []) + priors["areas_by_survey"].get(sv_key.replace("/", "."), [])
            for hist in areas:
                h_ag, h_ha = _clean_cand(hist.get("ag")), _clean_cand(hist.get("ha"))
                if c_ag and h_ag and c_ag == h_ag:
                    p_fit = 1.0
                    ev.append(f"db_exact_ag({hist.get('year','?')})")
                    break
                if not is_premetric and c_ha and h_ha and c_ha == h_ha:
                    p_fit = 1.0
                    ev.append(f"db_exact_ha({hist.get('year','?')})")
                    break
            if p_fit == 0.75:
                ev.append(f"db_survey_known(n={known_surveys[sv_key]})")
            s_prior = w_prior * p_fit
        elif sv_key and lms.validate_numeric_cell(sv_key, allow_p=True):
            s_prior = w_prior * 0.35

    # Normalize common pipe '|' survey separator typos -> '/' inside survey compare
    raw_sv_clean = _clean_cand(raw_row.get("survey")).replace(".", "/").replace("|", "/")
    c_sv_clean = c_sv.replace(".", "/").replace("|", "/")
    raw_ak, c_ak = _clean_cand(raw_row.get("aakar")), _clean_cand(cand.get("aakar"))

    # Add aakar similarity inside cursive score so wild column closure totals cannot hallucinate unrelated Aakar
    if raw_ak and c_ak:
        sim_parts.append(1.0 if raw_ak == c_ak else max(0.15, lms.confusion_score(raw_ak, c_ak)))
        sim = sum(sim_parts) / len(sim_parts)
        s_conf = w_conf * sim
        ev = [x for x in ev if not x.startswith("cursive=")] + [f"cursive={sim:.2f}"]

    prob_raw = s_vis + s_conf + s_hz + s_vert + s_prior
    # Column-shift guard: survey tokens inside `ag` (e.g. '100 P 31/2') MUST stay human-check
    if "p" in raw_ag.lower() or "p" in c_ag.lower():
        prob_raw = min(prob_raw, 0.58)
        ev.append("column_shift_in_ag")
    # Aakar drift guard: never let deduced decimal override crisp read with unrelated digits
    if raw_ak and c_ak and raw_ak != c_ak and lms.confusion_score(raw_ak, c_ak) < 0.55 and "[UNCERTAIN" not in str(raw_row.get("aakar", "")):
        prob_raw -= 0.22
        ev.append("aakar_drift_guard(-0.22)")
    if raw_sv_clean and c_sv_clean and raw_sv_clean != c_sv_clean and lms.validate_numeric_cell(raw_sv_clean, allow_p=True):
        if lms.confusion_score(raw_sv_clean, c_sv_clean) < 0.72 and "[UNCERTAIN" not in str(raw_row.get("survey", "")):
            prob_raw -= 0.24
            ev.append("survey_drift_guard(-0.24)")
    if not is_premetric and hz_status == "MISMATCH" and hz_dp > 25.0:
        prob_raw -= 0.26
        ev.append(f"phys_imposs_penalty(-0.26)")
    elif not is_premetric and hz_status == "PASS" and hz_dp <= 2.5 and sim >= 0.80:
        prob_raw += 0.11
        ev.append("hz_cursive_lock(+0.11)")

    exact_vert_count = sum(1 for x in ev if x.startswith("vert_") and "=EXACT" in x)
    if exact_vert_count >= 2 and (not is_premetric and hz_status == "PASS") and sim >= 0.65:
        prob_raw += 0.12
        ev.append("math_triple_lock(+0.12)")
    elif is_premetric and exact_vert_count >= 2 and (sim >= 0.60 or "[UNCERTAIN" in str(raw_row.get("ag", ""))):
        prob_raw += 0.12
        ev.append("premetric_dual_closure(+0.12)")
    elif not pure_reading and exact_vert_count >= 1 and any(x.startswith("db_exact") for x in ev):
        prob_raw += 0.10
        ev.append("closure_plus_db(+0.10)")

    # Unparsed guard: garbled / unparseable tokens (like '૦૧૨૨', 'ઓ/૭', 'બ્રોપ') MUST stay <75% so Human Review catches them!
    if (
        (c_sv and not lms.validate_numeric_cell(c_sv, allow_p=True))
        or (c_ag and c_ag not in ("-", "—", "0") and lms.parse_ag(c_ag) is None)
        or (c_ha and c_ha not in ("-", "—", "0") and lms.parse_ha(c_ha) is None)
        or (c_ak and c_ak not in ("-", "—") and (lms.parse_decimal(c_ak) is None or (lms.parse_decimal(c_ak) or 0) > 250.0))
    ):
        prob_raw = min(prob_raw, 0.68)
        ev.append("unparsed_guard(<=0.68)")

    prob = round(min(0.99, max(0.05, prob_raw)), 3)
    return {
        "survey": cand.get("survey", raw_row.get("survey", "")),
        "ag": cand.get("ag", raw_row.get("ag", "")),
        "ha": cand.get("ha", raw_row.get("ha", "")),
        "aakar": cand.get("aakar", raw_row.get("aakar", "")),
        "struck": cand.get("struck", raw_row.get("struck", [])),
        "prob": prob,
        "evidence": ev,
    }


def _stitch_exemplar_and_strip(ex_path: str, strip_path: str) -> str:
    """Stitch verified Writer Exemplar Strip directly above Optical Strip so Vision sees Talati's real strokes."""
    if Image is None or not ex_path or not os.path.exists(ex_path) or not os.path.exists(strip_path):
        return strip_path
    try:
        ex = Image.open(ex_path).convert("RGB")
        st = Image.open(strip_path).convert("RGB")
        w = max(ex.width, st.width)
        if ex.width != w:
            ex = ex.resize((w, max(20, int(ex.height * w / max(1, ex.width)))), Image.LANCZOS)
        if st.width != w:
            st = st.resize((w, max(20, int(st.height * w / max(1, st.width)))), Image.LANCZOS)
        combo = Image.new("RGB", (w, ex.height + st.height + 12), (245, 250, 245))
        combo.paste(ex, (0, 0))
        combo.paste(st, (0, ex.height + 12))
        out_p = os.path.splitext(strip_path)[0] + "_vlm_probe.jpg"
        combo.save(out_p, quality=93)
        return out_p
    except Exception:
        return strip_path


def _vision_multiview_candidates(strip_path: str, ex_path: str, raw_row: Dict, deduced: Dict, priors: Dict, row_idx: int, pure_reading: bool = True, project: str = "", provider_pref: str = "auto") -> List[Dict]:
    """Query Vision models across Writer Exemplar + 5-panel optical strip using adaptive lane health."""
    import vision_bridge as vb
    from vision_bridge import call as vision_call
    import guj_doc_rebuilder as gdr

    probe_img = _stitch_exemplar_and_strip(ex_path, strip_path)
    survey_pool = "" if pure_reading else ", ".join(k for k, _ in priors.get("surveys", Counter()).most_common(12))
    ded_hint = f"Same-sheet column closure suggests: {json.dumps(deduced, ensure_ascii=False)}" if deduced else ""
    learned_txt = reading_learner.get_reading_prompt_lessons(project, max_chars=700) if (project and reading_learner is not None) else ""
    has_ex = "TOP section shows CLEAN VERIFIED ROWS written by THIS SAME Talati (and any User-Verified stroke cards) — compare stroke style directly!\n" if probe_img != strip_path else ""
    pool_line = f"Known village/family surveys (reference ONLY): [{survey_pool}]\n" if survey_pool else ""
    prompt = (
        f"You are analyzing an optical forensic strip for Row {row_idx + 1} of a Gujarat revenue ledger:\n"
        f"{has_ex}"
        "Optical frames: A (RGB 3x), B (Blue-Ink isolation), C (Grid-line removed), D (-2.5deg), E (+2.5deg).\n"
        f"Initial noisy read: {json.dumps(raw_row, ensure_ascii=False)}\n"
        f"{pool_line}"
        f"{learned_txt}\n"
        f"{ded_hint}\n"
        "CRITICAL RULES:\n"
        "1. ONLY read what is visible in the ink on THIS page — never guess or import numbers from other years/documents.\n"
        "2. Crossed-out/bracketed digits go in `struck`, clear replacement goes in active `ag`/`aakar`.\n"
        "3. When Hectare column exists on this row, check physical law: 1 Acre ~ 0.405 Ha (e.g. 0-44-52 must be ~1/04 NEVER 2/04).\n"
        "4. Return JSON with `candidates`: top 2-3 ranked possibilities sorted best-first, each having "
        "`{survey, ag, ha, aakar, struck, vision_prob (0..1), stroke_note}`.\n"
        "Output ONLY valid JSON."
    )
    cands = []
    try:
        prov_chain = vb.rank_providers(role="handwriting", provider_pref=provider_pref)
    except Exception:
        prov_chain = ["gemini", "nim"]
    for prov in prov_chain:
        try:
            raw = vision_call(prov, probe_img, prompt)
            parsed = gdr.sanitize_json_obj(gdr.parse_json_tolerant(raw))
            if isinstance(parsed.get("candidates"), list):
                for c in parsed["candidates"][:3]:
                    if isinstance(c, dict):
                        c["provider"] = prov
                        cands.append(c)
            elif isinstance(parsed, dict) and any(k in parsed for k in ("survey", "ag", "ha", "aakar")):
                parsed["provider"] = prov
                cands.append(parsed)
            if cands:
                break
        except Exception:
            continue
    return cands


def _clean_critic_note(raw_txt: str) -> str:
    txt = re.sub(r"[*_`#]+", "", str(raw_txt or "")).replace("\n", " ")
    txt = re.sub(r"\s+", " ", txt).strip()
    if len(txt) <= 105:
        return txt
    cut = txt[:105].rsplit(" ", 1)[0]
    return cut.rstrip(":,- ") + "..."


def _critic_verify_candidates(ranked: List[Dict], raw_row: Dict, deduced: Dict) -> str:
    """Optional high-tier reasoning verification via router.py on borderline probabilities."""
    router = os.path.join(WS, "organisation", "router.py")
    if not os.path.exists(router) or not ranked:
        return ""
    msg = (
        "Plain-text ONLY (no markdown/bold/asterisks, max 18 words): pick best candidate or flag ambiguity.\n"
        f"Raw={raw_row} | Deduced={deduced} | Top2={ranked[:2]}"
    )
    try:
        p = subprocess.run([sys.executable, router, "standby", msg, "--task-type", "verify", "--min-tier", "4", "--redact", "--no-packet"], capture_output=True, text=True, timeout=60)
        if p.returncode == 0 and p.stdout.strip():
            return _clean_critic_note(p.stdout.strip().splitlines()[0])
    except Exception:
        pass
    return ""


def _is_ledger_header_row(rtxt: str) -> bool:
    """Detect column header rows even with variable spaces/dots (e.g. 'સ. નં.', 'એ. ગું.') — NEVER match inside long `[EYE:]` essays."""
    clean = re.sub(r"\[(?:EYE|PHASE2-NOTE)\s*:[^\]]*\]", "", str(rtxt or ""), flags=re.I).strip()
    if not clean:
        return "[EYE:" not in str(rtxt or "").upper() and bool(str(rtxt or "").strip())
    comp = re.sub(r"[\s.\-:|]+", "", clean)
    if len(comp) > 140:
        return False
    if any(k in comp for k in ("સનં", "ખેતર", "એગ", "હેકઆર", "આકાર", "સત્તાપ્રકાર", "તલાટી")):
        return True
    return bool(re.fullmatch(r"[\s૦-૯0-9]+", clean))


def _is_ledger_total_row(rtxt: str) -> bool:
    comp = re.sub(r"[\s.\-:|]+", "", rtxt)
    return "અનુંકુલ" in comp or "કુલ" in comp or "અનું" in comp


def _trim_margin_rows_after_total(data: Dict, rows: List[Dict]) -> List[Dict]:
    """Ensure trailing margin notes printed BELOW 'અનું કુલ' never pollute ledger row count or totals."""
    tbls = data.get("tables") or []
    flat_rows = tbls[0] if (tbls and isinstance(tbls[0], list) and tbls[0] and isinstance(tbls[0][0], list)) else (tbls if isinstance(tbls, list) else [])
    if flat_rows:
        body_cnt = 0
        found_total = False
        for r in flat_rows:
            if not isinstance(r, list):
                continue
            rtxt = " ".join((c.get("text", "") if isinstance(c, dict) else str(c or "")) for c in r).strip()
            if _is_ledger_header_row(rtxt):
                continue
            if _is_ledger_total_row(rtxt):
                found_total = True
                break
            body_cnt += 1
        if found_total and 1 <= body_cnt < len(rows):
            data["margin_rows"] = rows[body_cnt:]
            return rows[:body_cnt]
    return rows


def _sync_solved_rows_to_tables(data: Dict, rows: List[Dict]):
    """Reflect solved `structured_rows` AND verified `totals` back into `tables`, preserving solver badges while keeping `[EYE:]` out of paper cells."""
    def _strip_eye(s: str) -> str:
        out = re.sub(r"\[(?:EYE|PHASE2-NOTE)\s*:[^\]]*\]", "", str(s or ""), flags=re.I)
        return re.sub(r"\s{2,}", " ", out).strip()

    tbls = data.get("tables") or []
    if not tbls or not rows:
        return
    target_tbl = tbls[0] if (isinstance(tbls[0], list) and tbls[0] and isinstance(tbls[0][0], list)) else tbls
    if not isinstance(target_tbl, list) or not isinstance(target_tbl[0], list):
        return

    # Detect exact column indices from table header rows so Grass Card / Canal / 6-col / 9-col tables never column-shift
    hdr_sv = hdr_ag = hdr_ha = hdr_ak = hdr_note = hdr_name = None
    for hr_idx, hr in enumerate(target_tbl[:3]):
        if not isinstance(hr, list):
            continue
        rtxt = " ".join((c.get("text", "") if isinstance(c, dict) else str(c or "")) for c in hr).strip()
        if not (_is_ledger_header_row(rtxt) or any(w in rtxt for w in ("નામ", "ક્ષેત્રફળ", "ખા.દ", "શેરો"))):
            continue
        ci = 0
        for cell in hr:
            span = cell.get("colspan", 1) if isinstance(cell, dict) else 1
            ct = re.sub(r"[\s.\-:|]+", "", str(cell.get("text", "") if isinstance(cell, dict) else (cell or "")))
            if hdr_name is None and any(k in ct for k in ("નામ", "ખાતેદાર", "ખેડૂત")):
                hdr_name = ci
            if hdr_sv is None and any(k in ct for k in ("સન", "સર્વ", "સર્વે", "બ્લોક")):
                hdr_sv = ci
            if hdr_ag is None and "એગ" in ct:
                hdr_ag = ci
            if hdr_ha is None and any(k in ct for k in ("હેક", "હેઆર", "ક્ષેત્રફળ")) and ci != hdr_name:
                if "હેક" in ct or "હેઆર" in ct:
                    hdr_ha = ci
            if hdr_ak is None and "આકાર" in ct and (hdr_ag is None or ci > hdr_ag):
                hdr_ak = ci
            if hdr_note is None and any(k in ct for k in ("નોંધ", "શેરો", "સત્તા")):
                hdr_note = ci
            ci += span
    # Guard: narrative mutation tables (Form 6) without any area/survey headers must never be synced by row index
    if hdr_sv is None and hdr_ag is None and hdr_ak is None and any(len(r) == 6 and any("ફેરફાર" in str(c) for c in r) for r in target_tbl[:2]):
        return

    body_idx = 0
    has_ha_vals = any(lms.is_true_ha_format(r.get("ha", "")) for r in rows)
    total_row_ref = None
    for tr in target_tbl:
        if not isinstance(tr, list):
            continue
        rtxt_raw = " ".join((c.get("text", "") if isinstance(c, dict) else str(c or "")) for c in tr).strip()
        rtxt_clean = _strip_eye(rtxt_raw)
        if not rtxt_clean and not rtxt_raw:
            continue
        if tr and not _is_ledger_header_row(rtxt_clean) and not _is_ledger_total_row(rtxt_clean) and (len(rtxt_clean) <= 180 and any(w in rtxt_clean for w in ("ખા.દ નંબર", "તપાસનારની સહી"))):
            continue
        if _is_ledger_header_row(rtxt_clean):
            continue
        if _is_ledger_total_row(rtxt_clean):
            total_row_ref = tr
            break
        if body_idx >= len(rows):
            if total_row_ref is None:
                total_row_ref = tr
            break
        sr = rows[body_idx]
        pstat = str(sr.get("proof_status", ""))
        should_sync = (
            "[ALGO " in pstat
            or "[HUMAN-CHECK" in pstat
            or "[HUMAN-VERIFIED" in pstat
            or "[HUMAN+ALGO" in pstat
            or bool(sr.get("algo_raw"))
        )
        n_c = len(tr)
        # Never overwrite Col 1 (`નામ` on Canal tables!) with `survey` when Col 1 holds holder names
        if hdr_sv is not None:
            sv_ci = hdr_sv
        elif hdr_name == 1:
            sv_ci = 0
        else:
            sv_ci = 1 if n_c >= 6 else 0
        if sv_ci == hdr_name:
            sv_ci = 0 if hdr_name != 0 else None
        def_start = (sv_ci if sv_ci is not None else 0) + 1
        if hdr_name == def_start and def_start + 1 < n_c:
            def_start += 1
        ag_ci = hdr_ag if hdr_ag is not None else (None if hdr_name == 1 and has_ha_vals else def_start)
        ha_ci = hdr_ha if hdr_ha is not None else (((ag_ci + 1) if (ag_ci is not None and has_ha_vals) else (def_start if has_ha_vals else None)))
        if hdr_ha is None and hdr_ak is not None and ag_ci is not None and hdr_ak == (ag_ci + 1) and has_ha_vals and ag_ci + 2 < n_c:
            nxt_s = tr[ag_ci + 1].get("text", "") if isinstance(tr[ag_ci + 1], dict) else str(tr[ag_ci + 1] or "")
            ak_ci = (ag_ci + 2) if lms.is_true_ha_format(nxt_s) else hdr_ak
        else:
            ak_ci = hdr_ak if (hdr_ak is not None and (ag_ci is None or hdr_ak > ag_ci)) else ((ha_ci + 1) if ha_ci is not None else ((ag_ci + 1) if ag_ci is not None else None))

        def _set_cell(ci, val):
            if ci is not None and ci < n_c and ci != hdr_name and val is not None and str(val).strip():
                clean_v = _strip_eye(str(val))
                if isinstance(tr[ci], dict):
                    tr[ci]["text"] = clean_v
                else:
                    tr[ci] = clean_v

        if should_sync:
            for col_i, key in ((sv_ci, "survey"), (ag_ci, "ag"), (ha_ci, "ha"), (ak_ci, "aakar")):
                _set_cell(col_i, sr.get(key, ""))
        # Scrub `[EYE: ...]` analyst notes from ALL paper table cells & move human essays into `sr["human_notes"]`
        if isinstance(sr.get("notes"), str) and "[EYE:" in sr.get("notes", "").upper():
            found_e = re.findall(r"\[(?:EYE|PHASE2-NOTE)\s*:[^\]]*\]", sr["notes"], flags=re.I)
            sr["notes"] = _strip_eye(sr["notes"])
            if found_e:
                sr["human_notes"] = " ".join(x for x in [str(sr.get("human_notes") or "").strip()] + found_e if x).strip()
        for ci in range(n_c):
            raw_c = tr[ci].get("text", "") if isinstance(tr[ci], dict) else str(tr[ci] or "")
            cleaned_c = _strip_eye(raw_c)
            if cleaned_c != raw_c:
                if isinstance(tr[ci], dict):
                    tr[ci]["text"] = cleaned_c
                else:
                    tr[ci] = cleaned_c
        body_idx += 1

    # Also scrub `[EYE:]` from EVERY remaining cell of EVERY table in `data["tables"]` (even after `body_idx`)
    for any_tbl in tbls:
        if isinstance(any_tbl, list):
            for any_tr in any_tbl:
                if isinstance(any_tr, list):
                    for any_ci, any_c in enumerate(any_tr):
                        rc = any_c.get("text", "") if isinstance(any_c, dict) else str(any_c or "")
                        cc = _strip_eye(rc)
                        if cc != rc:
                            if isinstance(any_c, dict):
                                any_c["text"] = cc
                            else:
                                any_tr[any_ci] = cc

    # Clear garbled stale `totals_raw` artifact (like `૨૭૧૦૫` when `totals["ag"]` is verified `21/05`)
    tot = data.get("totals") or {}
    if data.get("totals_human_verified") and isinstance(data.get("totals_raw"), dict):
        traw_ag = str(data["totals_raw"].get("ag") or "")
        if lms.normalize_digits(traw_ag) == "27105" and str(tot.get("ag") or "").strip():
            data["totals_raw"]["ag"] = str(tot["ag"]).strip()

    # Sync verified totals back into the Total row so stale OCR like `૨૭૧૦૫ | ૧૭/૦૦` never renders over human-verified totals
    tot = data.get("totals") or {}
    if total_row_ref is not None and any(str(tot.get(k) or "").strip() for k in ("ag", "ha", "aakar")):
        n_t = len(total_row_ref)
        sv_ci = hdr_sv if hdr_sv is not None else (1 if n_t >= 6 else 0)
        ag_ci = hdr_ag if hdr_ag is not None else (sv_ci + 1)
        ha_ci = hdr_ha if hdr_ha is not None else ((ag_ci + 1) if has_ha_vals else None)
        if hdr_ha is None and hdr_ak == (ag_ci + 1) and has_ha_vals and ag_ci + 2 < n_t:
            ak_ci = ag_ci + 2
        else:
            ak_ci = hdr_ak if (hdr_ak is not None and hdr_ak > ag_ci) else ((ha_ci + 1) if ha_ci is not None else (ag_ci + 1))

        def _set_tot(ci, val):
            if ci is not None and ci < n_t and str(val or "").strip():
                cv = _strip_eye(str(val))
                if isinstance(total_row_ref[ci], dict):
                    total_row_ref[ci]["text"] = cv
                else:
                    total_row_ref[ci] = cv

        _set_tot(sv_ci, "અનું કુલ")
        _set_tot(ag_ci, tot.get("ag"))
        _set_tot(ha_ci, tot.get("ha"))
        _set_tot(ak_ci, tot.get("aakar"))


def solve_cell_patch_5panel(
    full_img_path: str,
    cell_bbox: Optional[List[int]],
    label: str,
    hint: str = "",
    provider_pref: str = "auto",
) -> Optional[Dict]:
    """Universal V11 5-panel optical cell reader usable on Form 7/12, Form 6, E-Dhara, or Random docs."""
    if Image is None or not full_img_path or not os.path.exists(full_img_path) or not cell_bbox or len(cell_bbox) != 4:
        return None
    import vision_bridge as vb
    import guj_doc_rebuilder as gdr

    base_p = os.path.splitext(full_img_path)[0]
    strip_p = f"{base_p}_cell5p_{re.sub(r'[^a-zA-Z0-9_-]', '', label)[:24]}.jpg"
    meta = make_multiview_strip(full_img_path, tuple(int(v) for v in cell_bbox), label, strip_p, scale=3)
    sp = meta.get("strip_path")
    if not sp or not os.path.exists(sp):
        return None
    prompt = (
        f"5-view optical forensic strip for ONE specific cell/token (`{label}`):\n"
        "[A] Native 3x | [B] Blue-Ink Boost | [C] Line-Removed | [D] -2.5° | [E] +2.5°.\n"
        + (f"Context hint: {hint}\n" if hint else "")
        + "Inspect pen strokes across ALL 5 panels (especially C without printed grid lines).\n"
        'Return ONLY JSON: {"text": "...", "alt": "...", "confidence": 0.0}'
    )
    try:
        pairs = vb.call_dual_consensus("handwriting", sp, prompt, provider_pref=provider_pref, tier="strong", max_lanes=2)
        for _, raw in pairs:
            try:
                parsed = gdr.parse_json_tolerant(raw, allow_flat=True)
                if isinstance(parsed, dict) and str(parsed.get("text") or "").strip():
                    parsed["strip_path"] = sp
                    return parsed
            except Exception:
                continue
    except Exception:
        pass
    return None


def is_sheet_premetric(data: Dict, rows: List[Dict]) -> bool:
    """Detect whether the physical sheet lacks a Hectare column (preserving non-numeric text into notes)."""
    tbls = data.get("tables") or []
    flat = tbls[0] if (tbls and isinstance(tbls[0], list) and tbls[0] and isinstance(tbls[0][0], list)) else tbls
    hdrs = " ".join(
        " ".join((c.get("text", "") if isinstance(c, dict) else str(c or "")) for c in r)
        for r in (flat[:3] if isinstance(flat, list) else []) if isinstance(r, list)
    )
    comp = re.sub(r"[\s.\-:|]+", "", hdrs)
    if ("સનં" in comp or "સર્વે" in comp) and "એગ" in comp and not any(k in comp for k in ("હેક", "હેઆર", "ચોમી", "hectare")):
        for r in rows:
            hv = str(r.get("ha", "") or "").strip()
            if hv:
                if lms.validate_numeric_cell(hv, allow_p=False) and not r.get("ag"):
                    r["ag"] = hv
                elif not lms.validate_numeric_cell(hv, allow_p=False) and hv not in str(r.get("notes", "")):
                    r["notes"] = (str(r.get("notes", "")) + " " + hv).strip()
            r["ha"] = ""
        return True
    if not any(lms.is_true_ha_format(r.get("ha", "")) for r in rows):
        for r in rows:
            hv = str(r.get("ha", "") or "").strip()
            if hv and not lms.validate_numeric_cell(hv, allow_p=False):
                if hv not in str(r.get("notes", "")):
                    r["notes"] = (str(r.get("notes", "")) + " " + hv).strip()
                r["ha"] = ""
        return True
    return False


def vault_dir(project: str) -> str:
    d = os.path.join(inteldoc.proj_dir(project), "exemplar_vault")
    os.makedirs(d, exist_ok=True)
    return d


def build_corpus_vault(project: str, max_docs: int = 30) -> Dict:
    """Harvest verified clean handwriting patches across ALL project docs into shared Exemplar Vault."""
    if Image is None or not project:
        return {"indexed_patches": 0, "surveys": []}
    pdir = inteldoc.proj_dir(project)
    jdir = os.path.join(pdir, "extracted_json")
    vdir = vault_dir(project)
    if not os.path.isdir(jdir):
        return {"indexed_patches": 0, "surveys": []}

    import batch_project
    jobs_by_id = {j["doc_id"]: j for j in batch_project.discover_jobs(project)}
    vault_index = defaultdict(list)
    total_saved = 0

    for jf in sorted(os.listdir(jdir)):
        if not jf.endswith(".json") or total_saved >= 45:
            continue
        did = jf[:-5]
        try:
            d = json.load(open(os.path.join(jdir, jf), encoding="utf-8"))
        except Exception:
            continue
        if str(d.get("_meta", {}).get("qa", "")).upper().startswith(("FAIL", "QA_ERROR")):
            continue
        title_str = str(d.get("title") or "")
        if re.search(r"નમૂન[ાો]\s*નં(?:બર)?\.?\s*૧૨", title_str) and "૭" not in title_str:
            continue
        rows = d.get("structured_rows") or []
        if not rows:
            continue
        job = jobs_by_id.get(did)
        src_path = job["file"] if job else ""
        if not src_path or not os.path.exists(src_path):
            continue

        # Render/load source image cleanly once per doc
        try:
            if src_path.lower().endswith(".pdf"):
                import fitz
                pdf_doc = fitz.open(src_path)
                pix = pdf_doc[min(max(0, job["page"] - 1), pdf_doc.page_count - 1)].get_pixmap(dpi=160)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            else:
                if src_path.lower().endswith((".heic", ".heif")):
                    try:
                        import pillow_heif
                        pillow_heif.register_heif_opener()
                    except ImportError:
                        continue
                img = Image.open(src_path).convert("RGB")
        except Exception:
            continue

        audit = lms.audit_8a_rows(rows, d.get("totals") or {})
        bad_idxs = {iss["row_idx"] for iss in (audit.get("row_issues") or [])}
        top_f, bot_f = detect_ledger_body_band(img)
        n_r = max(1, len(rows))
        for i, r in enumerate(rows):
            sv_norm = _clean_cand(r.get("survey", "")).lower().replace(" ", "").replace("|", "/").replace(".", "/")
            if not sv_norm or len(vault_index[sv_norm]) >= 3:
                continue
            blob = json.dumps(r, ensure_ascii=False)
            if i in bad_idxs or "[UNCERTAIN" in blob or "[HUMAN-CHECK" in blob or r.get("struck"):
                continue
            if not lms.validate_numeric_cell(sv_norm, allow_p=True):
                continue
            if not ((r.get("ag") and lms.parse_ag(r["ag"])) or (r.get("ha") and lms.is_true_ha_format(r["ha"]))):
                continue
            rel_y = top_f + ((i + 0.5) / float(n_r)) * (bot_f - top_f)
            y0, y1 = max(0, int((rel_y - 0.045) * img.height)), min(img.height, int((rel_y + 0.05) * img.height))
            patch = img.crop((int(img.width * 0.02), y0, int(img.width * 0.65), y1))
            if patch.width > 800:
                patch.thumbnail((800, 400), Image.LANCZOS)
            safe_sv = re.sub(r"[^a-z0-9]+", "_", sv_norm).strip("_") or "row"
            pname = f"vx_{safe_sv}_{len(vault_index[sv_norm]) + 1}.jpg"
            ppath = os.path.join(vdir, pname)
            _draw_panel_label(patch, f"VAULT({did[-18:]}): S={sv_norm} AG={_clean_cand(r.get('ag'))} HA={_clean_cand(r.get('ha'))}"[:54])
            patch.save(ppath, quality=90)
            vault_index[sv_norm].append({"path": ppath, "doc_id": did, "ag": r.get("ag", ""), "ha": r.get("ha", "")})
            total_saved += 1
        max_docs -= 1
        if max_docs <= 0:
            break

    idx_path = os.path.join(vdir, "vault_index.json")
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(dict(vault_index), f, indent=2, ensure_ascii=False)
    return {"indexed_patches": total_saved, "surveys": sorted(vault_index.keys()), "vault_index": idx_path}


def _merge_cross_corpus_exemplars(project: str, rows: List[Dict], same_page_ex: str, out_path: str) -> Tuple[str, int]:
    """Attach verified patches for matching surveys from OTHER project docs alongside same-page strip."""
    if Image is None or not project:
        return same_page_ex, 0
    idx_path = os.path.join(vault_dir(project), "vault_index.json")
    if not os.path.exists(idx_path):
        build_corpus_vault(project, max_docs=18)
    if not os.path.exists(idx_path):
        return same_page_ex, 0
    try:
        v_idx = json.load(open(idx_path, encoding="utf-8"))
    except Exception:
        return same_page_ex, 0

    wanted = []
    seen_p = set()
    for r in rows:
        sv = _clean_cand(r.get("survey", "")).lower().replace(" ", "").replace("|", "/").replace(".", "/")
        for item in v_idx.get(sv, [])[:1]:
            if item.get("path") and os.path.exists(item["path"]) and item["path"] not in seen_p:
                wanted.append(item["path"])
                seen_p.add(item["path"])
        if len(wanted) >= 2:
            break
    if not wanted:
        # Take up to 2 general Talati digit patches from vault
        for items in v_idx.values():
            for item in items[:1]:
                if item.get("path") and os.path.exists(item["path"]) and item["path"] not in seen_p:
                    wanted.append(item["path"])
                    seen_p.add(item["path"])
                if len(wanted) >= 2:
                    break
            if len(wanted) >= 2:
                break
    if not wanted:
        return same_page_ex, 0

    imgs = ([Image.open(same_page_ex).convert("RGB")] if same_page_ex and os.path.exists(same_page_ex) else [])
    imgs.extend(Image.open(p).convert("RGB") for p in wanted)
    max_w = max(im.width for im in imgs)
    resized = [im.resize((max_w, max(24, int(im.height * max_w / max(1, im.width)))), Image.LANCZOS) if im.width != max_w else im for im in imgs]
    combo = Image.new("RGB", (max_w, sum(im.height + 6 for im in resized) + 6), (242, 248, 245))
    y = 6
    for im in resized:
        combo.paste(im, (0, y))
        y += im.height + 6
    merged_p = out_path or (same_page_ex or os.path.join(vault_dir(project), "merged_exemplar.jpg"))
    combo.save(merged_p, quality=92)
    return merged_p, len(wanted)


def export_human_review_queue(project: str, extra_jsons: Optional[List[str]] = None) -> Dict:
    """Compile ALL unresolved [HUMAN-CHECK] rows across docs into HUMAN_REVIEW_CARD.jpg + INTELDOC_HUMAN_REVIEW.md."""
    pdir = inteldoc.proj_dir(project)
    jdir = os.path.join(pdir, "extracted_json")
    json_files = [os.path.join(jdir, f) for f in sorted(os.listdir(jdir)) if f.endswith(".json")] if os.path.isdir(jdir) else []
    for ej in (extra_jsons or []):
        if ej and os.path.exists(ej) and ej not in json_files:
            json_files.append(ej)

    queue = []
    crop_cards = []
    for jp in json_files:
        did = os.path.basename(jp)[:-5]
        try:
            d = json.load(open(jp, encoding="utf-8"))
        except Exception:
            continue
        for ar in (d.get("algomatrix_audit") or []):
            top1 = str(ar.get("top1", ""))
            m = re.search(r"\((\d+)%\)", top1)
            pct = int(m.group(1)) if m else 0
            if pct < 85 or "[UNCERTAIN" in str(ar.get("raw", "")):
                queue.append({"doc_id": did, **ar, "prob_pct": pct})
                sp = ar.get("strip_path", "")
                if Image and sp and os.path.exists(sp) and len(crop_cards) < 8:
                    try:
                        im = Image.open(sp).convert("RGB")
                        # Top panel (~first 22% = Panel A RGB crop) for clean compact human glance
                        panel_a = im.crop((0, 0, im.width, max(60, int(im.height * 0.22))))
                        _draw_panel_label(panel_a, f"#{len(crop_cards)+1} {did[-22:]} R{ar.get('row_idx')}: {top1[:38]}")
                        crop_cards.append(panel_a)
                    except Exception:
                        pass

    md_path = os.path.join(pdir, "INTELDOC_HUMAN_REVIEW.md")
    card_path = os.path.join(pdir, "HUMAN_REVIEW_CARD.jpg")
    lines = [
        f"# INTELDOC Human-Eye Review Queue: {inteldoc.safe_slug(project)}",
        f"Unresolved `<85%` cells: **{len(queue)}** (feed your eye-reading via `INTELDOC-{inteldoc.safe_slug(project)}`)\n",
        "| # | Doc | Row | OCR Raw | Algo Top-1 (Prob) | Runner-Up | Why Unresolved |",
        "|---:|---|---:|---|---|---|---|",
    ]
    for idx, q in enumerate(queue[:20], 1):
        lines.append(f"| {idx} | `{q['doc_id'][-28:]}` | {q.get('row_idx')} | `{str(q.get('raw','')).replace(chr(10),' ')[:36]}` | **{q.get('top1')}** | {q.get('runner_up')} | {str(q.get('evidence',''))[:65]} |")
    if queue:
        ex_q = queue[0]
        lines.append("\n## Ready Copy-Paste Human Feed Example")
        lines.append(f'```text\nINTELDOC-{inteldoc.safe_slug(project)}: In {ex_q["doc_id"][-28:]} Row {ex_q.get("row_idx")}, exact survey=<...>, AG=<...>, Ha=<...>, Aakar=<...>\n```')
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    if Image and crop_cards:
        w = max(c.width for c in crop_cards)
        resized = [c.resize((w, max(40, int(c.height * w / max(1, c.width)))), Image.LANCZOS) if c.width != w else c for c in crop_cards]
        canvas = Image.new("RGB", (w, sum(c.height + 8 for c in resized) + 8), (248, 249, 252))
        y = 8
        for c in resized:
            canvas.paste(c, (0, y))
            y += c.height + 8
        canvas.save(card_path, quality=92)
    else:
        card_path = ""

    xlsx_path = ""
    try:
        import excel_review
        x_res = excel_review.export_review_xlsx(project, extra_jsons=extra_jsons)
        xlsx_path = x_res.get("review_xlsx", "")
    except Exception:
        pass

    return {"project": inteldoc.safe_slug(project), "review_items": len(queue), "review_md": md_path, "review_card": card_path, "review_xlsx": xlsx_path}


def archive_dir(project: str, doc_id: str) -> str:
    """Persistent per-doc optical archive directory inside `projects/<proj>/optical_archive/<doc_id>/`."""
    safe_did = re.sub(r"[^a-zA-Z0-9_-]+", "-", (doc_id or "doc").strip()).strip("-") or "doc"
    d = os.path.join(inteldoc.proj_dir(project), "optical_archive", safe_did)
    os.makedirs(d, exist_ok=True)
    return d


def file_sha256_fast(path: str) -> str:
    if not path or not os.path.exists(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(adir: str) -> Dict:
    mp = os.path.join(adir, "optical_manifest.json")
    if os.path.exists(mp):
        try:
            return json.load(open(mp, encoding="utf-8"))
        except Exception:
            pass
    return {"src_sha256": "", "body_band": None, "strips": {}, "vision_cands": {}}


def save_manifest(adir: str, manifest: Dict):
    mp = os.path.join(adir, "optical_manifest.json")
    manifest["updated_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def archive_stats(project: str) -> Dict:
    """Report persisted optical archive stats (docs, strips, cached vision rows, disk MB)."""
    root = os.path.join(inteldoc.proj_dir(project), "optical_archive")
    if not os.path.isdir(root):
        return {"project": inteldoc.safe_slug(project), "docs": 0, "strips": 0, "cached_vision_rows": 0, "size_mb": 0.0}
    docs, strips, vc_rows, total_b = 0, 0, 0, 0
    for dp, _, fs in os.walk(root):
        for fn in fs:
            total_b += os.path.getsize(os.path.join(dp, fn))
        if "optical_manifest.json" in fs:
            docs += 1
            try:
                m = json.load(open(os.path.join(dp, "optical_manifest.json"), encoding="utf-8"))
                strips += len(m.get("strips") or {})
                vc_rows += len(m.get("vision_cands") or {})
            except Exception:
                pass
    return {
        "project": inteldoc.safe_slug(project),
        "docs": docs,
        "strips": strips,
        "cached_vision_rows": vc_rows,
        "size_mb": round(total_b / (1024 * 1024), 2),
        "archive_root": root,
    }


def solve_handwritten_rows(
    full_img_path: str,
    data: Dict,
    totals: Dict,
    project: str = "",
    work_prefix: str = "",
    offline: bool = False,
    doc_id: str = "",
    refresh_vision: bool = False,
    pure_reading: bool = True,
    provider_pref: str = "auto",
) -> Tuple[Dict, List[Dict], List[str]]:
    """Run Algomatrix v10 persistent optical + grounded-bbox + same-page math solver."""
    did = doc_id or os.path.basename(work_prefix or full_img_path or "doc")
    doc_kind = str((data.get("_meta") or {}).get("doc_kind") or dg.classify_doc_kind(data, did))
    if doc_kind in ("FORM_7_12", "PROMULGATION_HYBRID") or (doc_kind == "FORM_6_MUTATION" and not data.get("structured_rows")):
        data["algomatrix_audit"] = []
        return data, [], [f"Algomatrix skipped cleanly for doc_kind={doc_kind}"]

    rows = data.get("structured_rows") or []
    if not rows:
        return data, [], []
    # Unwrap any nested algo_raw chains cleanly, NEVER reverting human-verified or partial human edits!
    for ui in range(len(rows)):
        unw = dg.unwrap_raw_row(rows[ui])
        pst = str(rows[ui].get("proof_status", ""))
        if not any(tag in pst for tag in ("[HUMAN-VERIFIED", "[UNREADABLE-", "[HUMAN-PHASE2")):
            for fld in ("survey", "ag", "ha", "aakar"):
                rows[ui][fld] = unw.get(fld, "")
        rows[ui]["algo_raw"] = unw
    rows = _trim_margin_rows_after_total(data, rows)

    is_premetric = is_sheet_premetric(data, rows)
    audit = lms.audit_8a_rows(rows, totals or {})
    priors = {"surveys": Counter(), "areas_by_survey": defaultdict(list), "owners": Counter(), "anchors": []} if pure_reading else load_corpus_priors(project)

    adir = archive_dir(project, did) if project else ""
    base_pref = os.path.join(adir, "doc") if adir else (work_prefix or os.path.splitext(full_img_path)[0])
    manifest = load_manifest(adir) if adir else {"strips": {}, "vision_cands": {}}

    # Same-sheet Writer Reference Exemplar Strip + User-Verified Phase-1 Stroke Patches (never area priors!)
    ex_info = build_exemplar_strip(full_img_path, rows, audit, base_pref + "_algo_exemplars.jpg")
    learned_subs = reading_learner.get_learned_sub_pairs(project) if (project and reading_learner is not None) else {}
    if pure_reading:
        merged_ex, vault_hits = ex_info.get("exemplar_path", ""), 0
        if project and reading_learner is not None:
            l_strip = reading_learner.get_verified_stroke_strip(project, base_pref + "_learned_strokes.jpg")
            if l_strip:
                merged_ex = _stitch_exemplar_and_strip(l_strip, merged_ex) if merged_ex else l_strip
    else:
        merged_ex, vault_hits = _merge_cross_corpus_exemplars(project, rows, ex_info.get("exemplar_path", ""), base_pref + "_algo_exemplars_merged.jpg")
    strips = []
    audit_rows = []
    strip_hits, vis_hits = 0, 0
    mode_lbl = "pure_reading" if pure_reading else f"corpus_priors={len(priors['surveys'])}"
    notes = [f"Algomatrix v10 ({mode_lbl}, kind={doc_kind}) premetric={is_premetric}, exemplars={len(ex_info.get('verified_rows', []))}+vault={vault_hits}, learned_subs={len(learned_subs)}"]

    # Identify rows needing probabilistic resolution (protect ALL human edits, only re-solve unverified fields!)
    human_by_row = {}
    if project:
        try:
            for hr in inteldoc.load_feed(project).get("human_eye_reviews", []):
                if str(hr.get("doc_id", "")) == did and int(hr.get("row_idx", 0) or 0) > 0:
                    human_by_row[int(hr["row_idx"]) - 1] = hr
        except Exception:
            pass

    target_indices = set()
    human_locked = set()
    partial_lock_fields = {}
    for idx, r in enumerate(rows):
        pst = str(r.get("proof_status", ""))
        if "[UNREADABLE-" in pst or "[HUMAN-PHASE2" in pst:
            human_locked.add(idx)
        elif "[HUMAN-VERIFIED" in pst:
            hr = human_by_row.get(idx) or {}
            # If user verified Ha & left AG blank in Excel while stale OCR AG still mismatches Ha, re-solve AG ONLY
            if (
                hr and not str(hr.get("ag") or "").strip() and str(hr.get("ha") or "").strip()
                and r.get("ag") and r.get("ha")
                and lms.horizontal_check(r.get("ag", ""), r.get("ha", "")).get("status") == "MISMATCH"
            ):
                partial_lock_fields[idx] = {f for f, hf in (("survey", "survey"), ("ha", "ha"), ("aakar", "aakar")) if hr.get(hf) or r.get(f)}
                target_indices.add(idx)
            else:
                human_locked.add(idx)

    for iss in audit.get("row_issues", []):
        if iss["row_idx"] not in human_locked:
            target_indices.add(iss["row_idx"])
    tot_ag_p = lms.parse_ag((totals or {}).get("ag", ""))
    tot_guntha = lms.ag_to_guntha(*tot_ag_p) if tot_ag_p else 0
    has_vert_mismatch = any(audit["vertical"][k].get("status") in ("MISMATCH", "UNPARSED") for k in ("ag", "ha", "aakar"))
    for idx, r in enumerate(rows):
        if idx in human_locked:
            continue
        blob_r = json.dumps(r, ensure_ascii=False)
        if "[UNCERTAIN" in blob_r or "[STRUCK" in blob_r or r.get("struck"):
            target_indices.add(idx)
        sv_act = lms.active_only(r.get("survey", "")).strip()
        if sv_act and re.search(r"[\d૦-૯]\s+[\d૦-૯]", sv_act):
            target_indices.add(idx)
        ag_act = lms.active_only(r.get("ag", "")).strip()
        if ag_act and re.search(r"[\d૦-૯]\s+[\d૦-૯]", ag_act):
            target_indices.add(idx)
        pa = lms.parse_ag(ag_act)
        if pa and len(rows) > 1 and tot_guntha > 0 and lms.ag_to_guntha(*pa) >= tot_guntha:
            target_indices.add(idx)
        if has_vert_mismatch:
            target_indices.add(idx)

    n_rows = max(1, len(rows))
    if Image and os.path.exists(full_img_path):
        full_img_obj = Image.open(full_img_path).convert("RGB")
        img_w, img_h = full_img_obj.size
        fences = manifest.get("tsv_fences") if isinstance(manifest.get("tsv_fences"), dict) else dg.detect_tsv_fences(full_img_path)
        manifest["tsv_fences"] = fences
        body_top_f, body_bot_f = tuple(manifest["body_band"]) if manifest.get("body_band") else detect_ledger_body_band(full_img_obj)
        # Enforce Grass Card boundary strictly ABOVE `નમુનો નંબર ૧૫ / ઢોર`!
        if doc_kind == "GRASS_CARD_8A" and fences.get("form15_dhor_y"):
            dhor_f = fences["form15_dhor_y"] / float(img_h)
            if 0.50 <= dhor_f <= 0.85:
                body_bot_f = min(body_bot_f, round(dhor_f - 0.025, 3))
        if body_bot_f - body_top_f < 0.10:
            body_top_f, body_bot_f = 0.44, min(0.65, body_bot_f)
        manifest["body_band"] = [body_top_f, body_bot_f]
        if data.get("totals_bbox_1000"):
            tpx = dg.bbox1000_to_px(data["totals_bbox_1000"], img_w, img_h)
            if tpx:
                manifest["totals_bbox"] = tpx
    else:
        full_img_obj = None
        img_w, img_h, body_top_f, body_bot_f = 1200, 1600, 0.39, 0.77
    body_span_f = body_bot_f - body_top_f
    grounded_map = manifest.get("grounded_bboxes") or {}

    for idx in sorted(target_indices):
        raw_row = dg.unwrap_raw_row(rows[idx])
        deduced = deduce_missing_from_total(rows, totals or {}, idx)

        rkey = str(idx + 1)
        g_bbox = grounded_map.get(rkey) or dg.bbox1000_to_px(raw_row.get("bbox_1000"), img_w, img_h)
        is_grounded = bool(g_bbox and len(g_bbox) == 4)
        if is_grounded:
            if not grounded_map.get(rkey) and full_img_obj is not None:
                snapped = dg.snap_boxes_with_cv_rules(full_img_obj, {f"R{rkey}": list(g_bbox)}, doc_kind=doc_kind)
                if snapped.get(f"R{rkey}"):
                    g_bbox = snapped[f"R{rkey}"]
            bbox = tuple(int(v) for v in g_bbox)
            manifest.setdefault("grounded_bboxes", {})[rkey] = list(bbox)
        else:
            rel_y = body_top_f + ((idx + 0.5) / float(n_rows)) * body_span_f
            bbox = (int(img_w * 0.02), max(0, int((rel_y - 0.055) * img_h)), int(img_w * 0.72), min(img_h, int((rel_y + 0.06) * img_h)))
        ink_r = dg.ink_ratio_in_bbox(full_img_obj, list(bbox)) if full_img_obj is not None else 1.0
        strip_p = os.path.join(adir, f"row_{idx + 1}_strip.jpg") if adir else f"{base_pref}_algo_row{idx + 1}.jpg"
        strip_meta = {"strip_path": "", "chek_chak": {"likely_struck": False}}
        if Image and os.path.exists(full_img_path):
            strip_meta = make_multiview_strip(full_img_path, bbox, f"R{idx + 1}", strip_p, meta_cache=manifest.get("strips", {}).get(rkey))
            if strip_meta.get("cache_hit"):
                strip_hits += 1
            manifest.setdefault("strips", {})[rkey] = {
                "bbox": strip_meta.get("bbox"),
                "size": list(strip_meta.get("size") or []),
                "chek_chak": strip_meta.get("chek_chak"),
                "strip_path": strip_p,
                "grounded": is_grounded,
                "ink_ratio": ink_r,
            }
            strips.append(strip_meta["strip_path"])

        # Candidate pool
        pool = [{**raw_row, "vision_prob": 0.55}]
        if not is_premetric and raw_row.get("ag") and raw_row.get("ha"):
            hz = lms.horizontal_check(raw_row["ag"], raw_row["ha"])
            if hz.get("status") == "MISMATCH":
                pool.append({**raw_row, "ag": hz["target_ag_ascii"], "vision_prob": 0.45})
                pool.append({**raw_row, "ha": hz["target_ha_ascii"], "vision_prob": 0.45})
        if deduced:
            pool.append({
                "survey": raw_row.get("survey", ""),
                "ag": deduced.get("ag", raw_row.get("ag", "")),
                "ha": deduced.get("ha", raw_row.get("ha", "")),
                "aakar": deduced.get("aakar", raw_row.get("aakar", "")),
                "struck": raw_row.get("struck", []),
                "vision_prob": 0.55,
            })
        sv_clean = _clean_cand(raw_row.get("survey")).lower().replace(" ", "")
        if not pure_reading:
            for hist in priors["areas_by_survey"].get(sv_clean, [])[:2]:
                pool.append({
                    "survey": raw_row.get("survey", ""),
                    "ag": hist.get("ag") or raw_row.get("ag", ""),
                    "ha": hist.get("ha") or raw_row.get("ha", ""),
                    "aakar": hist.get("aakar") or raw_row.get("aakar", ""),
                    "struck": raw_row.get("struck", []),
                    "vision_prob": 0.50,
                })

        cached_vc = manifest.get("vision_cands", {}).get(rkey)
        if cached_vc and not refresh_vision:
            pool.extend(cached_vc)
            vis_hits += 1
        elif not offline and strip_meta.get("strip_path"):
            vc = _vision_multiview_candidates(strip_meta["strip_path"], merged_ex, raw_row, deduced, priors, idx, pure_reading=pure_reading, project=project, provider_pref=provider_pref)
            if vc:
                manifest.setdefault("vision_cands", {})[rkey] = vc
                pool.extend(vc)

        # Pin human-verified fields on partial locks BEFORE candidate ranking
        locked_f = partial_lock_fields.get(idx, set())
        if locked_f:
            for c in pool:
                for lf in locked_f:
                    c[lf] = rows[idx].get(lf, "")

        # Deduplicate candidate keys while preserving highest vision_prob
        best_by_key = {}
        for c in pool:
            key = (_clean_cand(c.get("survey")), _clean_cand(c.get("ag")), _clean_cand(c.get("ha")), _clean_cand(c.get("aakar")))
            if key not in best_by_key or float(c.get("vision_prob", 0)) > float(best_by_key[key].get("vision_prob", 0)):
                best_by_key[key] = c

        ranked = [score_row_candidate(raw_row, c, priors, deduced, is_premetric=is_premetric, pure_reading=pure_reading, learned_subs=learned_subs) for c in best_by_key.values()]
        ranked.sort(key=lambda x: x["prob"], reverse=True)
        top1 = ranked[0]
        runner_up = ranked[1] if len(ranked) > 1 else None

        critic_note = ""
        if not offline and 0.62 <= top1["prob"] < 0.85:
            critic_note = _critic_verify_candidates(ranked, raw_row, deduced)

        pct = int(round(top1["prob"] * 100))
        changed = any(_clean_cand(top1[k]) != _clean_cand(raw_row.get(k)) for k in ("survey", "ag", "ha", "aakar") if top1[k] and k not in locked_f)
        badge = f"[HUMAN+ALGO {pct}%]" if locked_f else (f"[ALGO {pct}%]" if changed else f"[PROB {pct}%]")
        if not locked_f and pct < 75:
            badge = f"[HUMAN-CHECK {pct}%]"

        # Update working row WITHOUT erasing original raw trace or overwriting locked human fields
        rows[idx]["algo_raw"] = raw_row
        if locked_f:
            cell_badge = f"[ALGO {pct}%]"
            if changed and top1["prob"] >= 0.72:
                for fld in ("survey", "ag", "ha", "aakar"):
                    if fld not in locked_f and top1.get(fld) and _clean_cand(top1[fld]) != _clean_cand(raw_row.get(fld)):
                        rows[idx][fld] = f"{top1[fld]} {cell_badge}"
                rows[idx]["proof_status"] = badge
                rows[idx]["algo_prob"] = top1["prob"]
                notes.append(f"R{idx + 1} partial-solved {badge}: {top1['ag']} | {rows[idx].get('ha','')}")
            else:
                notes.append(f"R{idx + 1} partial human kept: {rows[idx].get('ag','')} | {rows[idx].get('ha','')}")
        else:
            rows[idx]["proof_status"] = badge
            rows[idx]["algo_prob"] = top1["prob"]
            if changed and top1["prob"] >= 0.78:
                for fld in ("survey", "ag", "ha", "aakar"):
                    if top1.get(fld) and _clean_cand(top1[fld]) != _clean_cand(raw_row.get(fld)):
                        rows[idx][fld] = f"{top1[fld]} {badge}"
                notes.append(f"R{idx + 1} solved {badge}: {top1['ag']} | {top1['ha']} ({'; '.join(top1['evidence'][:3])})")
            else:
                notes.append(f"R{idx + 1} kept {badge}: {top1['ag']} | {top1['ha']}")

        ink_warn = " | [LOW_INK_BOX]" if (is_grounded is False and ink_r < 0.0025) else ""
        audit_rows.append({
            "row_idx": idx + 1,
            "raw": f"{raw_row.get('survey','')} | {raw_row.get('ag','')} | {raw_row.get('ha','')} | {raw_row.get('aakar','')}",
            "top1": f"{top1['survey']} | {top1['ag']} | {top1['ha']} ({pct}%)",
            "runner_up": (f"{runner_up['survey']} | {runner_up['ag']} | {runner_up['ha']} ({int(round(runner_up['prob']*100))}%)" if runner_up else "-"),
            "chek_chak": "YES" if strip_meta["chek_chak"].get("likely_struck") else "no",
            "evidence": "; ".join(top1["evidence"]) + ink_warn + (f" | Critic: {critic_note}" if critic_note else ""),
            "strip_path": strip_meta.get("strip_path", ""),
            "grounded": is_grounded,
            "ink_ratio": ink_r,
        })

    _sync_solved_rows_to_tables(data, rows)
    if adir:
        save_manifest(adir, manifest)
    if strip_hits or vis_hits:
        notes[0] += f", archive_hits=(strips={strip_hits}, vision={vis_hits})"
    data["structured_rows"] = rows
    data["algomatrix_audit"] = audit_rows
    data["algomatrix_exemplar_strip"] = merged_ex or ex_info.get("exemplar_path", "")
    data["algomatrix_strips"] = strips
    return data, audit_rows, notes


def main():
    ap = argparse.ArgumentParser(description="Algomatrix v8.5 Persistent Optical + Cross-Corpus Probabilistic Forensic Solver")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_opt = sub.add_parser("optical-test", help="Generate 5-panel optical strip on a doc image without API calls")
    p_opt.add_argument("image")
    p_opt.add_argument("out_png")
    p_opt.add_argument("--row-frac", default="0.33,0.44", help="y0,y1 fractional band e.g. 0.33,0.44")

    p_vault = sub.add_parser("build-vault", help="Build cross-corpus clean handwriting ExemplarVault across all project docs")
    p_vault.add_argument("project")

    p_rev = sub.add_parser("review-card", help="Generate Human-Eye INTELDOC review card for <85% unresolved rows")
    p_rev.add_argument("project")
    p_rev.add_argument("--extra-json", nargs="*", default=[])

    p_arch = sub.add_parser("archive-stats", help="Inspect persistent optical archive cache stats")
    p_arch.add_argument("project")

    p_solve = sub.add_parser("solve", help="Run full Algomatrix v8.5 pipeline via guj_doc_rebuilder --algomatrix")
    p_solve.add_argument("inp")
    p_solve.add_argument("prefix")
    p_solve.add_argument("--project", default="ujalvav-savani")
    p_solve.add_argument("--year", default="")
    p_solve.add_argument("--offline", action="store_true")

    args = ap.parse_args()
    if args.cmd == "optical-test":
        img = Image.open(args.image).convert("RGB")
        yf0, yf1 = [float(x) for x in args.row_frac.split(",")]
        bbox = (int(img.width * 0.03), int(img.height * yf0), int(img.width * 0.68), int(img.height * yf1))
        res = make_multiview_strip(img, bbox, "ROW_TEST", args.out_png, scale=2)
        print(json.dumps(res, indent=2))
    elif args.cmd == "build-vault":
        print(json.dumps(build_corpus_vault(args.project), indent=2, ensure_ascii=False))
    elif args.cmd == "review-card":
        print(json.dumps(export_human_review_queue(args.project, args.extra_json), indent=2, ensure_ascii=False))
    elif args.cmd == "archive-stats":
        print(json.dumps(archive_stats(args.project), indent=2, ensure_ascii=False))
    elif args.cmd == "solve":
        cmd = [sys.executable, os.path.join(TOOLS_DIR, "guj_doc_rebuilder.py"), args.inp, args.prefix, "--project", args.project, "--algomatrix"]
        if args.year:
            cmd.extend(["--year", args.year])
        if args.offline:
            cmd.append("--skip-visual-qa")
        subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
