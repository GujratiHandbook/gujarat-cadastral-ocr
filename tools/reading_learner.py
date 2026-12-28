#!/usr/bin/env python3
"""Phase-1 Adaptive Reading Learner & Post-Review Cross-Confirmation Engine (v9.0).

Pure-reading adaptive capabilities (NO cross-year land area leakage into Phase-1 OCR):
1. Distills handwriting/stroke & digit-confusion lessons from Hitul's `[HUMAN-VERIFIED]`
   Excel corrections (`algo_raw -> verified`) and `INTELDOC` clues.
2. Saves labeled `[HUMAN-VERIFIED]` row crop patches into `learned_strokes/` so future
   hundreds/thousands of scans automatically see how this scribe's hard cursive digits
   decode — drastically reducing repeat manual interventions.
3. Post-Review Same-Page Cross-Confirmation (`cross_confirm_project`):
   Re-checks horizontal (`એ.ગુ.` <-> `હેક.આર`) and vertical (`Sum(rows)` vs `અનું કુલ`)
   math strictly within each page AFTER human Excel import. Any remaining discrepancy
   (including old Talati paper calculation mistakes) gets flagged back into the SAME
   `INTELDOC_HUMAN_REVIEW.xlsx` with a zoomed crop of `અનું કુલ`, and confirmed/clean
   pages reconstruct into updated PDFs via `--from-json`.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from typing import Dict, List, Optional, Tuple

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
WS = os.environ.get("INTEL_WORKSPACE", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, TOOLS_DIR)

import inteldoc
import land_math_solver as lms
import doc_grounding as dg

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = ImageDraw = None


def memory_path(project: str) -> str:
    return os.path.join(inteldoc.proj_dir(project), "reading_memory.json")


def lessons_md_path(project: str) -> str:
    return os.path.join(inteldoc.proj_dir(project), "READING_LESSONS.md")


def training_jsonl_path(project: str) -> str:
    d = os.path.join(inteldoc.proj_dir(project), "colab_talati_lora")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "talati_train_samples.jsonl")


_ALLOWED_TRAIN_PROOFS = {"[HUMAN-VERIFIED 100%]", "[HUMAN-VERIFIED TALATI-ERR]"}
_UNCERTAIN_PAT = re.compile(r"(\[uncertain|\[human-check|\[struck|અસ્પષ્ટ|\?{2,}|(?<!\w)\?(?!\w))", re.IGNORECASE)


_GUJ_DIGITS = "૦૧૨૩૪૫૬૭૮૯"
_ASC_DIGITS = "0123456789"
_TO_GUJ_TRANS = str.maketrans(_ASC_DIGITS, _GUJ_DIGITS)
_TO_ASC_TRANS = str.maketrans(_GUJ_DIGITS, _ASC_DIGITS)


def _detect_digit_script(txt: str) -> str:
    """Detect script of digits in text: 'gujarati', 'ascii', 'mixed', or 'none'."""
    t = txt or ""
    has_guj = any(ch in _GUJ_DIGITS for ch in t)
    has_asc = any(ch in _ASC_DIGITS for ch in t)
    if has_guj and has_asc:
        return "mixed"
    if has_guj:
        return "gujarati"
    if has_asc:
        return "ascii"
    return "none"


def _match_digit_script(txt: str, target_script: str) -> str:
    """Convert digits in a training label ONLY to match the crop's ink script (never modifies DB/Excel)."""
    if target_script == "gujarati":
        return (txt or "").translate(_TO_GUJ_TRANS)
    if target_script == "ascii":
        return (txt or "").translate(_TO_ASC_TRANS)
    return txt or ""


def _is_uncertain_text(txt: str) -> bool:
    t = (txt or "").strip()
    if not t:
        return True
    return bool(_UNCERTAIN_PAT.search(t))


def _format_row_text(sv: str, ag: str, ha: str, ak: str) -> str:
    parts = [
        f"Survey: {sv.strip()}" if (sv or "").strip() else "",
        f"AG: {ag.strip()}" if (ag or "").strip() else "",
        f"HA: {ha.strip()}" if (ha or "").strip() else "",
        f"Aakar: {ak.strip()}" if (ak or "").strip() else "",
    ]
    return " | ".join(p for p in parts if p)


def _load_existing_jsonl_keys(jsonl_p: str) -> set:
    keys = set()
    if not os.path.exists(jsonl_p):
        return keys
    with open(jsonl_p, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            did = str(obj.get("doc_id") or "")
            if not did:
                continue
            ridx = obj.get("row_idx")
            if ridx is not None:
                try:
                    keys.add((did, int(ridx)))
                    continue
                except Exception:
                    pass
            m = re.search(r"_R(\d+)\.(?:jpg|jpeg|png)$", str(obj.get("image") or ""), re.IGNORECASE)
            if m:
                keys.add((did, int(m.group(1))))
    return keys


def strokes_dir(project: str) -> str:
    d = os.path.join(inteldoc.proj_dir(project), "learned_strokes")
    os.makedirs(d, exist_ok=True)
    return d


def load_reading_memory(project: str) -> Dict:
    p = memory_path(project)
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return {
        "project": inteldoc.safe_slug(project),
        "updated_at": "",
        "digit_confusions": {},
        "learned_rules": [],
        "stroke_samples": [],
        "cross_confirm_summary": {},
    }


def save_reading_memory(project: str, mem: Dict) -> int:
    """Persist full reading_memory.json and APPEND-ONLY new entries to READING_LESSONS.md."""
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    mem["updated_at"] = ts
    with open(memory_path(project), "w", encoding="utf-8") as f:
        json.dump(mem, f, indent=2, ensure_ascii=False)

    md_p = lessons_md_path(project)
    sub_items = [
        f"- `{k}` (seen {cnt}x)"
        for k, cnt in sorted((mem.get("digit_confusions") or {}).items(), key=lambda x: -x[1])
    ]
    rule_items = [f"- {r}" for r in (mem.get("learned_rules") or [])]

    if not os.path.exists(md_p):
        lines = [
            f"# Phase-1 Adaptive Reading Memory: {mem['project']}",
            f"Updated: `{ts}` | Learned Rules: **{len(mem.get('learned_rules', []))}** | "
            f"Verified Stroke Crops: **{len(mem.get('stroke_samples', []))}**\n",
            "## Learned Digit & Separator Substitutions (`OCR Raw -> Human Verified`)",
        ]
        lines.extend(sub_items)
        lines.append("\n## Distilled Reading Rules (Auto-Injected Into Future Scans)")
        lines.extend(rule_items)
        cc = mem.get("cross_confirm_summary") or {}
        if cc:
            lines.append("\n## Last Post-Review Cross-Confirmation Summary")
            lines.append(f"- `{json.dumps(cc, ensure_ascii=False)}`")
        with open(md_p, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return len(sub_items) + len(rule_items)

    # Append-only: never overwrite existing historical lessons
    existing = open(md_p, "r", encoding="utf-8").read()
    new_subs = [ln for ln in sub_items if ln not in existing]
    new_rules = [ln for ln in rule_items if ln not in existing]
    if not new_subs and not new_rules:
        return 0
    append_lines = [f"\n## Added Lessons ({ts})"]
    if new_subs:
        append_lines.extend(new_subs)
    if new_rules:
        append_lines.extend(new_rules)
    with open(md_p, "a", encoding="utf-8") as f:
        f.write("\n".join(append_lines) + "\n")
    return len(new_subs) + len(new_rules)


def _extract_digit_diffs(raw_s: str, true_s: str, out_counts: Counter):
    """Extract aligned single-character OCR -> Human digit/separator fixes safely."""
    r = re.sub(r"\s+", "", lms.normalize_digits(lms.active_only(raw_s)))
    t = re.sub(r"\s+", "", lms.normalize_digits(lms.active_only(true_s)))
    if not r or not t or r == t:
        return
    if len(r) == len(t):
        diffs = [(rc, tc) for rc, tc in zip(r, t) if rc != tc]
        if 1 <= len(diffs) <= 2:
            for rc, tc in diffs:
                if (rc.isdigit() or rc in "|/") and (tc.isdigit() or tc in "p/"):
                    out_counts[f"{rc}->{tc}"] += 1
    elif "|" in r and ("p" in t.lower() or "/" in t):
        out_counts["|->/ or p"] += 1
    elif " " in lms.normalize_digits(raw_s) and ("p" in t.lower() or "/" in t):
        out_counts["space->/ or p"] += 1


def _save_clean_train_crop(pdir: str, did: str, ridx: int, bbox: Optional[List[int]], strips: Dict, out_dir: str) -> str:
    """Save a PURE, unmarked single-line training crop directly from the original scan.

    - NO banner, NO text overlay, NO red markings.
    - Uses neighbor bboxes + horizontal whitespace projection to trim bleed into adjacent rows.
    - Returns '' if a clean single-line crop cannot be separated (caller must skip).
    """
    if Image is None or not bbox or len(bbox) != 4:
        return ""
    src_candidates = [
        os.path.join(pdir, "optical_archive", did, "work_full.jpg"),
        os.path.join(pdir, "raw_pages", did + ".jpg"),
    ]
    src_p = next((p for p in src_candidates if os.path.exists(p)), "")
    if not src_p:
        return ""

    try:
        import numpy as np
        im = Image.open(src_p).convert("RGB")
        w, h = im.size
        x0, y0, x1, y1 = [int(v) for v in bbox]
        x0 = max(0, x0)
        x1 = min(w, max(x0 + 20, x1))
        y0 = max(0, y0)
        y1 = min(h, max(y0 + 20, y1))

        # Collect neighboring row boxes sorted by top y
        prev_y1 = None
        next_y0 = None
        for k, v in (strips or {}).items():
            try:
                nk = int(k)
            except Exception:
                continue
            nb = (v or {}).get("bbox")
            if not isinstance(nb, list) or len(nb) != 4 or nk == ridx:
                continue
            if nk == ridx - 1:
                prev_y1 = int(nb[3])
            elif nk == ridx + 1:
                next_y0 = int(nb[1])

        gray = np.asarray(im.convert("L"), dtype=np.float32)

        def _find_whitespace_cut(lo: int, hi: int, prefer_from_top: bool = False) -> Optional[int]:
            lo = max(0, min(h - 1, lo))
            hi = max(0, min(h - 1, hi))
            if hi - lo < 4:
                return None
            band = gray[lo:hi, x0:x1]
            # Fraction of dark ink pixels per horizontal row
            ink = (band < 185).mean(axis=1)
            # Smooth slightly over 3px window
            if len(ink) >= 3:
                ink_s = np.convolve(ink, np.ones(3) / 3.0, mode="same")
            else:
                ink_s = ink
            min_val = float(ink_s.min())
            if prefer_from_top:
                idx = int(np.argmin(ink_s))
            else:
                # Choose minimum-ink row closest to the middle of the search gap if tied
                cands = np.where(ink_s <= min_val + 0.004)[0]
                idx = int(cands[len(cands) // 2]) if len(cands) else int(np.argmin(ink_s))
            return lo + idx

        row_h = max(1, y1 - y0)
        # Trim top bleed if previous row overlaps
        if prev_y1 is not None and prev_y1 >= y0:
            cut_top = _find_whitespace_cut(y0, min(prev_y1 + 6, y0 + int(row_h * 0.45)), prefer_from_top=False)
            if cut_top is not None:
                y0 = cut_top
            else:
                return ""

        # Trim bottom bleed if next row overlaps OR if the box extends far past ink into next row
        if next_y0 is not None and y1 > next_y0 - 4:
            # Search for the blank gap between this row's main ink and next row start
            search_lo = y0 + max(24, int(row_h * 0.35))
            search_hi = min(h - 1, max(search_lo + 6, y1 - 2))
            cut_bot = _find_whitespace_cut(search_lo, search_hi, prefer_from_top=False)
            if cut_bot is not None and cut_bot > y0 + 24:
                y1 = cut_bot
            else:
                y1 = min(y1, next_y0)

        # Also trim pure-whitespace outer edges slightly so crop is tight around the single line
        crop_gray = gray[y0:y1, x0:x1]
        if crop_gray.shape[0] < 24 or crop_gray.shape[1] < 80:
            return ""
        dark_mask = crop_gray < 185
        if float(dark_mask.mean()) < 0.005:
            return ""

        # Final single-line check: find if there is still a second strong ink band separated by a tall blank gap
        row_ink = dark_mask.mean(axis=1)
        row_ink_s = np.convolve(row_ink, np.ones(3) / 3.0, mode="same") if len(row_ink) >= 3 else row_ink
        is_blank = row_ink_s < 0.010
        # Keep only the upper/dominant ink block if a tall blank gap (>= 18px) separates a bottom bleed strip
        ch = len(is_blank)
        run = 0
        for yy in range(int(ch * 0.38), ch):
            if is_blank[yy]:
                run += 1
                if run >= 14:
                    # Check if there is significant ink below this gap (next row bleed)
                    below = row_ink_s[yy:].mean() if yy < ch else 0.0
                    if below > 0.012:
                        y1 = y0 + (yy - run // 2)
                        break
            else:
                run = 0

        if (y1 - y0) < 24:
            return ""

        os.makedirs(out_dir, exist_ok=True)
        safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{did[-20:]}_R{ridx}").strip("_") + ".jpg"
        out_p = os.path.join(out_dir, f"clean_{safe_name}")
        im.crop((x0, y0, x1, y1)).save(out_p, format="JPEG", quality=95)
        return out_p
    except Exception:
        return ""


def _save_verified_stroke_patch(pdir: str, did: str, ridx: int, rec: Dict, bbox: Optional[List[int]], sdir: str) -> str:
    """Crop a Human-Verified row from `work_full.jpg` with its ground-truth label header."""
    if Image is None:
        return ""
    work_full = os.path.join(pdir, "optical_archive", did, "work_full.jpg")
    strip_p = os.path.join(pdir, "optical_archive", did, f"row_{ridx}_strip.jpg")
    patch = None
    try:
        if os.path.exists(work_full):
            im = Image.open(work_full).convert("RGB")
            if bbox and len(bbox) == 4:
                x0, y0, x1, y1 = [int(v) for v in bbox]
                patch = im.crop((max(0, x0), max(0, y0 - 8), min(im.width, max(x0 + 20, x1)), min(im.height, max(y0 + 20, y1 + 8))))
        elif os.path.exists(strip_p):
            im = Image.open(strip_p).convert("RGB")
            patch = im.crop((0, 0, im.width, max(60, int(im.height * 0.22))))
    except Exception:
        return ""
    if patch is None:
        return ""
    tw = max(480, min(840, patch.width * 2))
    th = max(48, int(patch.height * tw / max(1, patch.width)))
    patch = patch.resize((tw, th), Image.LANCZOS)
    banner_h = 24
    card = Image.new("RGB", (tw, th + banner_h), (242, 250, 244))
    card.paste(patch, (0, banner_h))
    d = ImageDraw.Draw(card)
    d.rectangle([0, 0, tw, banner_h - 1], fill=(22, 101, 52))
    sv, ag, ha = rec.get("survey", ""), rec.get("ag", ""), rec.get("ha", "")
    lbl = f"HUMAN-VERIFIED ({did[-14:]} R{ridx}): S={lms.normalize_digits(sv)} AG={lms.normalize_digits(ag)} HA={lms.normalize_digits(ha)}"
    d.text((6, 5), lbl[:88], fill=(255, 255, 255))
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{did[-20:]}_R{ridx}").strip("_") + ".jpg"
    out_p = os.path.join(sdir, safe_name)
    card.save(out_p, quality=92)
    return out_p


def distill_from_human_reviews(project: str) -> Dict:
    """Learn reusable Phase-1 handwriting rules, verified stroke patches & deduped training .jsonl."""
    pdir = inteldoc.proj_dir(project)
    jdir = os.path.join(pdir, "extracted_json")
    feed = inteldoc.load_feed(project)
    mem = load_reading_memory(project)
    sdir = strokes_dir(project)
    jsonl_p = training_jsonl_path(project)
    train_img_dir = os.path.join(os.path.dirname(jsonl_p), "train_images")
    os.makedirs(train_img_dir, exist_ok=True)
    existing_keys = _load_existing_jsonl_keys(jsonl_p)

    sub_counts = Counter(mem.get("digit_confusions") or {})
    new_rules = []
    # Preserve existing stroke samples keyed by (doc_id, row_idx)
    samples_by_key = {
        (str(s.get("doc_id", "")), int(s.get("row_idx", 0))): s
        for s in (mem.get("stroke_samples") or [])
        if s.get("doc_id") and s.get("row_idx")
    }

    jsonl_new_records = []
    stats = {
        "jsonl_added": 0,
        "jsonl_skipped_dup": 0,
        "jsonl_skipped_status": 0,
        "jsonl_skipped_uncertain": 0,
        "jsonl_skipped_script": 0,
        "jsonl_skipped_no_crop": 0,
    }

    for hr in feed.get("human_eye_reviews", []):
        did = str(hr.get("doc_id", ""))
        ridx = int(hr.get("row_idx", 0) or 0)
        status = str(hr.get("status", ""))
        if ridx <= 0:
            continue

        # Look up raw OCR extraction (`algo_raw`), target proof_status, and era_year
        jpath = os.path.join(jdir, did + ".json")
        raw_row = {}
        target_row = {}
        era_year = "unknown"
        if os.path.exists(jpath):
            try:
                jd = json.load(open(jpath, encoding="utf-8"))
                era_year = str((jd.get("_meta") or {}).get("inferred_year") or jd.get("doc_year") or "unknown")
                srows = jd.get("structured_rows") or []
                if 1 <= ridx <= len(srows):
                    target_row = srows[ridx - 1]
                    raw_row = target_row.get("algo_raw") or target_row
            except Exception:
                pass

        proof_status = str(hr.get("proof_status") or target_row.get("proof_status") or "").strip()
        if not proof_status:
            if "તલાટી" in status or "TALATI" in status.upper():
                proof_status = "[HUMAN-VERIFIED TALATI-ERR]"
            elif "અવાચ્ય" in status or "UNREADABLE" in status.upper():
                proof_status = "[UNREADABLE-EYE]"
            elif "Phase 2" in status or str(hr.get("phase2_scope") or "").startswith("હા"):
                proof_status = "[HUMAN-PHASE2-DEFER]"

        # STRICT GATE: only HUMAN-VERIFIED 100% and TALATI-ERR allowed in training / lessons
        if proof_status not in _ALLOWED_TRAIN_PROOFS:
            stats["jsonl_skipped_status"] += 1
            continue

        is_talati_err = (proof_status == "[HUMAN-VERIFIED TALATI-ERR]")

        # For digit confusion stats & lessons, learn ONLY from HUMAN-VERIFIED 100% (not Talati calc errors)
        if not is_talati_err:
            for fld, hf in (("survey", "survey"), ("ag", "ag"), ("ha", "ha"), ("aakar", "aakar")):
                if hr.get(hf) and raw_row.get(fld):
                    _extract_digit_diffs(str(raw_row.get(fld)), str(hr.get(hf)), sub_counts)

        clue = str(hr.get("phase2_clue") or "").strip()
        if clue and any(k in clue.lower() for k in ("paiki", "પૈકી", "pipe", "chek", "total", "કુલ", "digit", "અંક", "લખ", "મેળ", "merge", "line", "લાઈન", "talati", "તલાટી")):
            r_txt = f"Clue ({did[-14:]} R{ridx}): {clue[:110]}"
            if r_txt not in new_rules:
                new_rules.append(r_txt)

        # Save preview banner patch for human viewing (NEVER used as training image)
        mp = os.path.join(pdir, "optical_archive", did, "optical_manifest.json")
        strips = {}
        bbox = None
        if os.path.exists(mp):
            try:
                strips = json.load(open(mp, encoding="utf-8")).get("strips") or {}
                bbox = strips.get(str(ridx), {}).get("bbox")
            except Exception:
                pass
        sp = _save_verified_stroke_patch(pdir, did, ridx, raw_row if is_talati_err else hr, bbox, sdir)
        if sp or raw_row:
            samples_by_key[(did, ridx)] = {
                "doc_id": did,
                "row_idx": ridx,
                "proof_status": proof_status,
                "raw_survey": str(raw_row.get("survey", "")),
                "raw_ag": str(raw_row.get("ag", "")),
                "verified_survey": str(hr.get("survey", "")),
                "verified_ag": str(hr.get("ag", "")),
                "verified_ha": str(hr.get("ha", "")),
                "patch_path": sp,
            }

        # Deduplication for training .jsonl
        if (did, ridx) in existing_keys:
            stats["jsonl_skipped_dup"] += 1
            continue

        # Validate text & ink digit script BEFORE crop so skips are accurately reported
        raw_ink_txt = _format_row_text(
            str(raw_row.get("survey", "")).strip(),
            str(raw_row.get("ag", "")).strip(),
            str(raw_row.get("ha", "")).strip(),
            str(raw_row.get("aakar", "")).strip(),
        )
        ink_script = _detect_digit_script(raw_ink_txt)
        if ink_script not in ("gujarati", "ascii"):
            stats["jsonl_skipped_script"] += 1
            continue

        if is_talati_err:
            # TALATI-ERR: training label MUST be what is written on the page (ink truth)
            train_txt = raw_ink_txt
            if _is_uncertain_text(train_txt):
                stats["jsonl_skipped_uncertain"] += 1
                continue
            train_txt = _match_digit_script(train_txt, ink_script)
            corr_txt = _format_row_text(
                str(hr.get("survey", "")),
                str(hr.get("ag", "")),
                str(hr.get("ha", "")),
                str(hr.get("aakar", "")),
            )
            clean_cp = _save_clean_train_crop(pdir, did, ridx, bbox, strips, train_img_dir)
            if not clean_cp or not os.path.exists(clean_cp):
                stats["jsonl_skipped_no_crop"] += 1
                continue
            rec_out = {
                "image": os.path.relpath(clean_cp, os.path.dirname(jsonl_p)).replace("\\", "/"),
                "era_year": era_year,
                "doc_id": did,
                "row_idx": ridx,
                "proof_status": proof_status,
                "digit_script": ink_script,
                "source": "excel_human_verified_talati_err",
                "prompt": f"Era/Year: {era_year}. Transcribe the Gujarati handwritten revenue row exactly as written on the page (Survey, AG, HA, Aakar):",
                "text": train_txt,
                "corrected_value": corr_txt,
            }
        else:
            v_sv = str(hr.get("survey") or raw_row.get("survey") or "").strip()
            v_ag = str(hr.get("ag") or raw_row.get("ag") or "").strip()
            v_ha = str(hr.get("ha") or raw_row.get("ha") or "").strip()
            v_ak = str(hr.get("aakar") or raw_row.get("aakar") or "").strip()
            train_txt = _format_row_text(v_sv, v_ag, v_ha, v_ak)
            if _is_uncertain_text(train_txt):
                stats["jsonl_skipped_uncertain"] += 1
                continue
            # Match digits ONLY in the training .jsonl label to the crop's ink script (DB/Excel unchanged)
            train_txt = _match_digit_script(train_txt, ink_script)
            clean_cp = _save_clean_train_crop(pdir, did, ridx, bbox, strips, train_img_dir)
            if not clean_cp or not os.path.exists(clean_cp):
                stats["jsonl_skipped_no_crop"] += 1
                continue
            rec_out = {
                "image": os.path.relpath(clean_cp, os.path.dirname(jsonl_p)).replace("\\", "/"),
                "era_year": era_year,
                "doc_id": did,
                "row_idx": ridx,
                "proof_status": proof_status,
                "digit_script": ink_script,
                "source": "excel_human_verified",
                "prompt": f"Era/Year: {era_year}. Transcribe the Gujarati handwritten revenue row accurately (Survey, AG, HA, Aakar):",
                "text": train_txt,
            }

        jsonl_new_records.append(rec_out)
        existing_keys.add((did, ridx))
        stats["jsonl_added"] += 1

    if jsonl_new_records:
        with open(jsonl_p, "a", encoding="utf-8") as jf:
            for rec_out in jsonl_new_records:
                jf.write(json.dumps(rec_out, ensure_ascii=False) + "\n")

    # Preserve prior rules and append new ones without truncation
    merged_rules = list(mem.get("learned_rules") or [])
    for pair, cnt in sub_counts.most_common(10):
        src_c, dst_c = pair.split("->", 1) if "->" in pair else (pair, "")
        r_line = f"Observed writer confusion `{src_c}` -> verify `{dst_c}` using ink curve + horizontal Ha ({cnt}x verified)."
        if r_line not in merged_rules:
            merged_rules.append(r_line)
    for r in new_rules:
        if r not in merged_rules:
            merged_rules.append(r)

    mem["digit_confusions"] = dict(sub_counts)
    mem["learned_rules"] = merged_rules
    mem["stroke_samples"] = list(samples_by_key.values())
    lessons_appended = save_reading_memory(project, mem)
    return {
        "project": inteldoc.safe_slug(project),
        "learned_rules_count": len(merged_rules),
        "lessons_appended": lessons_appended,
        "digit_confusions": mem["digit_confusions"],
        "verified_strokes": len(mem["stroke_samples"]),
        "memory_json": memory_path(project),
        "training_jsonl": jsonl_p,
        **stats,
    }


def get_reading_prompt_lessons(project: str, max_chars: int = 900) -> str:
    """Return ONLY Phase-1 handwriting & digit lessons (safe for pure_reading prompts)."""
    if not project or not os.path.exists(memory_path(project)):
        return ""
    mem = load_reading_memory(project)
    rules = mem.get("learned_rules") or []
    samples = mem.get("stroke_samples") or []
    if not rules and not samples:
        return ""
    parts = ["LEARNED HANDWRITING LESSONS (from user-verified ink ONLY; verify against this scan's ink!):"]
    for r in rules[:10]:
        parts.append(f"- {r}")
    for s in samples[:3]:
        if s.get("raw_ag") and s.get("verified_ag") and s["raw_ag"] != s["verified_ag"]:
            parts.append(f"- Past OCR `{s['raw_ag']}` decoded in ink as `{s['verified_ag']}` (Ha={s.get('verified_ha', '-')})")
    return "\n".join(parts)[:max_chars]


def get_learned_sub_pairs(project: str) -> Dict[Tuple[str, str], float]:
    """Return observed (raw_char, verified_char) -> bonus similarity boost from human edits."""
    if not project or not os.path.exists(memory_path(project)):
        return {}
    mem = load_reading_memory(project)
    out = {}
    for k, cnt in (mem.get("digit_confusions") or {}).items():
        if "->" in k and len(k) <= 5:
            a, b = k.split("->", 1)
            if len(a) == 1 and len(b) == 1:
                out[(a, b)] = min(0.88, 0.78 + 0.03 * min(3, int(cnt)))
    return out


def get_verified_stroke_strip(project: str, out_path: str, max_samples: int = 3) -> str:
    """Combine up to `max_samples` Human-Verified stroke patches into one probe reference strip."""
    if Image is None or not project or not os.path.exists(memory_path(project)):
        return ""
    mem = load_reading_memory(project)
    paths = [s.get("patch_path") for s in mem.get("stroke_samples", []) if s.get("patch_path") and os.path.exists(s.get("patch_path"))]
    if not paths:
        return ""
    imgs = [Image.open(p).convert("RGB") for p in paths[:max_samples]]
    mw = max(im.width for im in imgs)
    resized = [im.resize((mw, max(28, int(im.height * mw / max(1, im.width)))), Image.LANCZOS) if im.width != mw else im for im in imgs]
    canvas = Image.new("RGB", (mw, sum(im.height + 6 for im in resized) + 6), (242, 248, 244))
    y = 6
    for im in resized:
        canvas.paste(im, (0, y))
        y += im.height + 6
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path, quality=92)
    return out_path


def _estimate_total_bbox(work_full_path: str, data: Optional[Dict] = None, manifest: Optional[Dict] = None) -> Optional[List[int]]:
    """Locate the bottom `અનું કુલ` total row using grounded BBox -> TSV fence -> body_band fallback."""
    if manifest and isinstance(manifest.get("totals_bbox"), list) and len(manifest["totals_bbox"]) == 4:
        return [int(v) for v in manifest["totals_bbox"]]
    if Image is None or not work_full_path or not os.path.exists(work_full_path):
        return None
    try:
        import algomatrix as am
        im = Image.open(work_full_path).convert("RGB")
        w, h = im.size
        if data and data.get("totals_bbox_1000"):
            px = dg.bbox1000_to_px(data["totals_bbox_1000"], w, h)
            if px and dg.ink_ratio_in_bbox(im, px) >= 0.002:
                return px
        fences = (manifest or {}).get("tsv_fences") or dg.detect_tsv_fences(work_full_path)
        if fences.get("total_y") and 0.35 * h <= fences["total_y"] <= 0.92 * h:
            ty = int(fences["total_y"])
            return [int(w * 0.02), max(0, ty - int(h * 0.035)), int(w * 0.72), min(h, ty + int(h * 0.055))]
        _, bot_f = am.detect_ledger_body_band(im)
        y0 = max(0, int((bot_f - 0.07) * h))
        y1 = min(h, int(min(0.95, bot_f + 0.07) * h))
        return [int(w * 0.02), y0, int(w * 0.72), y1]
    except Exception:
        return None


def cross_confirm_doc(data: Dict, did: str = "", work_full_path: str = "", manifest: Optional[Dict] = None) -> Dict:
    """Post-review same-page cross-check (`Sum(rows) vs અનું કુલ` & `AG <-> Ha`) ONLY on 8-A / Grass-Card sheets."""
    import guj_doc_rebuilder as gdr
    doc_kind = str((data.get("_meta") or {}).get("doc_kind") or dg.classify_doc_kind(data, did))
    if not dg.doc_kind_supports_8a_math(doc_kind) or gdr._is_form12_crop_sheet(data) or gdr._is_computer_edhara_printout(data):
        return {"status": "SKIP", "flags": [], "reason": f"non-8A doc_kind={doc_kind}"}
    rows = data.get("structured_rows") or []
    totals = data.get("totals") or {}
    if not rows:
        return {"status": "SKIP", "flags": [], "reason": "no structured_rows"}

    # Check if sheet uses true Hectares vs Pre-metric AG only
    has_ha = gdr.has_true_ha(data)
    audit = lms.audit_8a_rows(rows, totals)
    vert = audit.get("vertical") or {}

    # Identify active vertical/horizontal problems ignoring rows explicitly confirmed as unreadable/Talati-err
    total_confirmed_err = bool(data.get("talati_math_error_confirmed"))
    vert_mismatches = []
    for col_k, label_guj in (("ag", "એ.ગુ."), ("ha", "હેક.આર"), ("aakar", "આકાર")):
        if col_k == "ha" and not has_ha:
            continue
        vr = vert.get(col_k) or {}
        st = vr.get("status")
        if st == "MISMATCH":
            if col_k == "ag":
                s_v, t_v = vr.get("sum_ag", "?"), lms.normalize_digits(totals.get("ag", ""))
                diff_g = vr.get("diff", 0)
                sign = "+" if diff_g > 0 else ""
                vert_mismatches.append(f"{label_guj} સરવાળો={s_v} vs કાગળ કુલ={t_v} (ફરક {sign}{diff_g} ગુંઠા)")
            elif col_k == "ha":
                diff_sq = vr.get("diff_sqm", 0)
                vert_mismatches.append(f"{label_guj} સરવાળો={vr.get('sum_sqm')} vs કુલ={vr.get('total_sqm')} ચો.મી. (ફરક {diff_sq} ચો.મી.)")
            elif col_k == "aakar":
                vert_mismatches.append(f"{label_guj} સરવાળો={vr.get('sum')} vs કુલ={vr.get('total')} (ફરક {vr.get('diff')})")

    hz_mismatches = []
    for iss in audit.get("row_issues", []):
        ridx = iss["row_idx"]
        row_obj = rows[ridx] if ridx < len(rows) else {}
        pst = str(row_obj.get("proof_status", ""))
        if "TALATI-ERR" in pst or "UNREADABLE" in pst or "PHASE2" in pst:
            continue
        hz = iss.get("horizontal") or {}
        if has_ha and hz.get("status") == "MISMATCH":
            hz_mismatches.append(
                f"લાઈન {ridx + 1} (સ.નં. {iss.get('survey')}): એ.ગુ. {iss.get('ag')} != હેક.આર {iss.get('ha')} ({hz.get('diff_pct')}% ફરક)"
            )

    if total_confirmed_err:
        return {
            "status": "TALATI_ERR_CONFIRMED",
            "flags": [],
            "vertical": vert,
            "summary": "તલાટી ગણતરી ભૂલ માનવ દ્વારા કન્ફર્મ (`[HUMAN-VERIFIED TALATI-ERR]`).",
            "discrepancies": vert_mismatches + hz_mismatches,
        }

    if not vert_mismatches and not hz_mismatches:
        has_any_vert = any((vert.get(k) or {}).get("status") == "PASS" for k in ("ag", "ha", "aakar"))
        return {
            "status": "CROSS_CONFIRMED" if has_any_vert else "OK_NO_TOTAL",
            "flags": [],
            "vertical": vert,
            "summary": "બધી લાઈનો અને 'અનું કુલ' ગણિત બરાબર મેળ ખાય છે." if has_any_vert else "કોઈ આંતરિક ગણિત વિરોધાભાસ નથી.",
            "discrepancies": [],
        }

    # Unresolved mismatch -> emit a Page-Level Cross-Confirm / Talati Error Flag (`row_idx=0`) for SAME Excel!
    bbox_tot = _estimate_total_bbox(work_full_path, data=data, manifest=manifest)
    all_probs = vert_mismatches + hz_mismatches
    raw_tot = f"કુલ: AG={totals.get('ag', '-')} | HA={totals.get('ha', '-')} | Aakar={totals.get('aakar', '-')}"
    doubt_msg = "તલાટી કુલ / આડું ગણિત મેળ નથી ખાતું!\n" + "\n".join(all_probs[:3])
    ocr_msg = (
        f"વાંચેલ {raw_tot}\n"
        f"સિસ્ટમ સરવાળો: {', '.join(all_probs[:2])}\n"
        "જો કાગળમાં જ જૂની તલાટીની સરવાળા ભૂલ હોય તો Status માં 'તલાટી ગણતરી ભૂલ (Talati Calc Error)' પસંદ કરો."
    )
    flag = {
        "row_idx": 0,
        "tag": "TALATI_MATH_CHECK",
        "doubt_text": doubt_msg,
        "ocr_text": ocr_msg,
        "raw": raw_tot,
        "bbox": bbox_tot,
        "discrepancies": all_probs,
    }
    return {
        "status": "NEEDS_TALATI_CONFIRM",
        "flags": [flag],
        "vertical": vert,
        "summary": "; ".join(all_probs[:2]),
        "discrepancies": all_probs,
    }


def cross_confirm_project(project: str, reconstruct: bool = True) -> Dict:
    """Run same-page Cross-Confirmation across project JSONs; flag Talati math errors & rebuild clean docs."""
    pdir = inteldoc.proj_dir(project)
    jdir = os.path.join(pdir, "extracted_json")
    rdir = os.path.join(pdir, "rebuilt_pdfs")
    rebuilder = os.path.join(TOOLS_DIR, "guj_doc_rebuilder.py")
    if not os.path.isdir(jdir):
        return {"project": inteldoc.safe_slug(project), "checked": 0, "flagged_pages": 0}

    counts = Counter()
    flagged_docs = []
    rebuilt_cnt = 0

    for fn in sorted(os.listdir(jdir)):
        if not fn.endswith(".json"):
            continue
        did = fn[:-5]
        jp = os.path.join(jdir, fn)
        try:
            d = json.load(open(jp, encoding="utf-8"))
        except Exception:
            continue
        work_full = os.path.join(pdir, "optical_archive", did, "work_full.jpg")
        mp = os.path.join(pdir, "optical_archive", did, "optical_manifest.json")
        man = json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else {}
        res = cross_confirm_doc(d, did=did, work_full_path=work_full, manifest=man)
        st = res.get("status", "SKIP")
        counts[st] += 1

        d["cross_confirm_flags"] = res.get("flags") or []
        meta = d.setdefault("_meta", {})
        meta["cross_confirm"] = {
            "status": st,
            "summary": res.get("summary", ""),
            "discrepancies": res.get("discrepancies", []),
        }
        mnotes = [n for n in (meta.get("math_notes") or []) if not str(n).startswith("CrossConfirm:")]
        if res.get("summary"):
            mnotes.append(f"CrossConfirm: [{st}] {res['summary'][:120]}")
        meta["math_notes"] = mnotes

        with open(jp, "w", encoding="utf-8") as jf:
            json.dump(d, jf, indent=2, ensure_ascii=False)

        if res.get("flags"):
            flagged_docs.append({"doc_id": did, "summary": res.get("summary", "")})

        # Reconstruct PDF from updated JSON when human-edited or cross-confirmed/Talati-confirmed
        rows_dump = json.dumps(d.get("structured_rows") or [], ensure_ascii=False)
        has_human = (
            "[HUMAN-" in rows_dump
            or "[HUMAN+" in rows_dump
            or "[UNREADABLE-" in rows_dump
            or bool(d.get("totals_human_verified"))
            or st == "TALATI_ERR_CONFIRMED"
        )
        if reconstruct and has_human and os.path.exists(rebuilder) and os.path.exists(work_full):
            mp = os.path.join(pdir, "optical_archive", did, "optical_manifest.json")
            m_info = json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else {}
            src_inp = m_info.get("source_path") if (m_info.get("source_path") and os.path.exists(m_info.get("source_path"))) else work_full
            pg_num = str(m_info.get("page", 1) or 1)
            pref = os.path.join(rdir, did)
            os.makedirs(rdir, exist_ok=True)
            cmd = [
                sys.executable, rebuilder, src_inp, pref,
                "--from-json", jp, "--project", project, "--doc-id", did, "--page", pg_num,
                "--skip-visual-qa", "--skip-review-xlsx",
            ]
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if p.returncode == 0:
                if os.path.exists(pref + ".json"):
                    shutil.move(pref + ".json", jp)
                rebuilt_cnt += 1

    mem = load_reading_memory(project)
    mem["cross_confirm_summary"] = {
        "counts": dict(counts),
        "flagged_pages": len(flagged_docs),
        "reconstructed_pdfs": rebuilt_cnt,
    }
    save_reading_memory(project, mem)
    return {
        "project": inteldoc.safe_slug(project),
        "counts": dict(counts),
        "flagged_pages": len(flagged_docs),
        "flagged_docs": flagged_docs,
        "reconstructed_pdfs": rebuilt_cnt,
    }
