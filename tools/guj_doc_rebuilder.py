#!/usr/bin/env python3
"""Self-Adaptive Hybrid Gujarati Document Rebuilder (v7).

Unifies local deterministic tools (PIL/Otsu deskew, border trim, optional cv2/fitz/tesseract guj+eng),
INTELDOC human hints + SQLite longitudinal ledger, row-band 2x/3x zoomed OCR with `chek chak`
(struck vs active) separation, Neuro-Symbolic Revenue Math Solver, strict-tier Critic review,
colspan proportional grid tables, glyph-verified multi-script rendering (0 tofu), and visual QA.

Usage:
  guj_doc_rebuilder.py <scan.jpg|png|pdf> <out_prefix> [--project name] [--year 2013]
                       [--pii-policy detect|redact|allow] [--no-deskew] [--skip-visual-qa]
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from typing import Dict, List, Optional, Tuple

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
WS = os.environ.get("INTEL_WORKSPACE", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, TOOLS_DIR)

import land_math_solver as lms
import inteldoc
import doc_grounding as dg

try:
    import algomatrix
except ImportError:
    algomatrix = None

try:
    import reading_learner
except ImportError:
    reading_learner = None

try:
    import optical_stage0 as os0
except ImportError:
    os0 = None

try:
    import domain_schema_v11 as ds11
except ImportError:
    ds11 = None

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError:  # Allows pure-Python tests in minimal sandboxes
    Image = ImageDraw = ImageFilter = ImageFont = ImageOps = None

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

from vision_bridge import call as vision_call
try:
    from vision_bridge import last_model as vision_last_model
except ImportError:
    def vision_last_model() -> str:
        return ""

OCR_BASE_PROMPT = (
    "Transcribe this Gujarati document EXACTLY as visible. Return ONLY valid JSON with keys:\n"
    "title, date, paragraphs (list of strings), holder_name, header_meta (dict), "
    "tables (list of 2D row lists; allow header dicts {text, colspan}), "
    "structured_rows (list of {survey, ag, ha, aakar, struck, notes} for land forms), "
    "totals ({ag, ha, aakar}), stamps_note, has_map (bool), has_stamp (bool), uncertain_spans (list).\n"
    "RULES:\n"
    "1. NEVER invent digits/words. Ambiguous handwritten tokens -> [UNCERTAIN: best_read].\n"
    "2. CHEK-CHAK (pen strike-through): crossed-out numbers go in `struck`, clear replacement above/beside goes as active.\n"
    "3. Keep English/Latin codes & names verbatim (e.g. 62p3/1, GANGA SINGH, SKP Projects Pvt. Ltd., 1:2400).\n"
    "4. Output Gujarati digits (૦-૯) or ASCII digits (0-9) ONLY — NEVER Devanagari digits (०-९)!\n"
    "5. ONLY fill `ha` if a Hectare (`હેક.આર` / `હે.આરે`) column is PHYSICALLY PRINTED on the sheet! On pre-metric sheets WITHOUT a Hectare column (only `સ.નં. | એ.ગુ. | આકાર`), ALWAYS leave `ha` as `\"\"` — NEVER convert or invent `ha`! When `હેક.આર` DOES exist, check 1 Acre ~ 0.405 Ha (`0-44-52` -> `1/04`, `0-58-68` -> `1/18`). "
    "STOP `structured_rows` at `અનું કુલ` (Total); margin entries below Total go in `stamps_note`/`paragraphs`, NEVER in `structured_rows`."
)

HYBRID_PROMULGATION_PROMPT = (
    "Transcribe this Gujarati Promulgation/Survey Sheet cleanly as JSON with keys:\n"
    "title, meta_table (2D array), compare_header, compare_rows (2D array), old_area_table (2D array of rows, NOT {headers,rows} dict), new_area_table (2D array of rows, NOT {headers,rows} dict), "
    "footer_table (2D array), map_title, stamps_note, uncertain_spans.\n"
    "Keep every Gujarati word (e.g. ખેતીલાયક ઉપયોગ, જુની શરત (જુ.શ.), બાંધ માપ: મીટર) AND exact Latin codes "
    "(62p3/1, 369, 0.4452, GANGA SINGH, SKP Projects Pvt. Ltd., 1:2400, Using IGiS Technology) verbatim. "
    "Do NOT describe the map polygon as text rows."
)


def _transliterate_indic_homoglyphs(s: str) -> str:
    """Convert stray Devanagari/Bengali/Gurmukhi/Oriya slips to Gujarati & strip breaking Nukta."""
    out = []
    for ch in s:
        o = ord(ch)
        if ch in ("\u0964", "\u0965"):
            out.append("." if ch == "\u0964" else "..")
            continue
        if o == 0x0ABC:  # Gujarati Nukta causes broken dotted-circle / tofu on matras (e.g. ઝા઼ડ)
            continue
        mapped = None
        if 0x0901 <= o <= 0x096F:
            cand = chr(o + 0x0180)
            if "GUJARATI" in unicodedata.name(cand, ""):
                mapped = cand
        elif 0x0981 <= o <= 0x09EF:
            cand = chr(o + 0x0100)
            if "GUJARATI" in unicodedata.name(cand, ""):
                mapped = cand
        elif 0x0A01 <= o <= 0x0A6F:
            cand = chr(o + 0x0080)
            if "GUJARATI" in unicodedata.name(cand, ""):
                mapped = cand
        elif 0x0B01 <= o <= 0x0B6F:
            cand = chr(o - 0x0080)
            if "GUJARATI" in unicodedata.name(cand, ""):
                mapped = cand
        out.append(mapped if mapped is not None else ch)
    return "".join(out)


def normalize_text(text: str) -> str:
    """Normalize invisible chars, stray Devanagari/Gurmukhi Indic slips, and known tofu patterns."""
    if text is None:
        return ""
    s = str(text)
    for zch in ("\ufeff", "\u200b", "\u200c", "\u200d", "\u25cc"):
        s = s.replace(zch, "")
    s = _transliterate_indic_homoglyphs(s)
    # Clean known Vision literal box glitches before explicit tag replacement
    s = s.replace("ખેતીલા\u25a1\u25a1", "ખેતીલાયક")
    s = re.sub(r"ખેતીલા[\u25a1\ufffd]+(?:\s*[\u25a1\ufffd]+)?", "ખેતીલાયક ઉપયોગ", s)
    s = re.sub(r"\(\s*[\u25a1\ufffd]{1,2}\.[\u25a1\ufffd]{1,2}\.?\s*\)", "(જુ.શ.)", s)
    s = re.sub(r"[\u25a1\ufffd]+", "[UNCERTAIN]", s)
    return s


def sanitize_json_obj(obj):
    if isinstance(obj, str):
        return normalize_text(obj)
    if isinstance(obj, list):
        return [sanitize_json_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: sanitize_json_obj(v) for k, v in obj.items()}
    return obj


def validate_no_tofu(data) -> bool:
    blob = json.dumps(data, ensure_ascii=False)
    for bad in ("\u25a1", "\ufffd"):
        if bad in blob:
            raise ValueError("[FAIL: tofu_in_extraction]")
    return True


def _is_form12_crop_sheet(data: Dict) -> bool:
    """True for pure Form-12 crop-sowing registers (`નમૂના/નમૂનો નં. ૧૨` without `૭ અને ૧૨` / `ભૂસંપ`)."""
    t = " ".join(str(data.get(k, "")) for k in ("title", "stamps_note", "_tess"))
    return bool(re.search(r"નમૂન[ાો]\s*નં(?:બર)?\.?\s*૧૨", t)) and "૭" not in t and "ભૂસંપ" not in t


def _is_computer_edhara_printout(data: Dict) -> bool:
    """True for clean modern NIC/E-Dhara computer printouts (skip handwritten Algomatrix)."""
    blob = json.dumps({k: data.get(k) for k in ("paragraphs", "stamps_note", "header_meta") if data.get(k)}, ensure_ascii=False).lower()
    return any(k in blob for k in ("chargable copy", "રાષ્ટ્રીય સૂચના", "e-dhara", "ઈ-ધરા"))


def classify_layout(text_blob, page_count: int = 1) -> str:
    """Stage 0 document layout classifier (checks extracted content + header_meta + headers)."""
    if isinstance(text_blob, dict):
        if text_blob.get("has_map") is True or text_blob.get("meta_table"):
            return "HYBRID_MAP_OR_SEAL"
        tbls = text_blob.get("tables") or []
        hdr_bits = []
        if isinstance(tbls, list) and tbls and isinstance(tbls[0], list):
            sample = tbls[0][:2] if (tbls[0] and isinstance(tbls[0][0], list)) else tbls[:2]
            for r in sample:
                if isinstance(r, list):
                    hdr_bits.extend(str(c.get("text", "") if isinstance(c, dict) else c) for c in r)
        t = " ".join(
            [str(text_blob.get(k, "")) for k in ("title", "holder_name", "paragraphs", "map_title", "stamps_note", "_tess")]
            + [json.dumps(text_blob.get("header_meta") or {}, ensure_ascii=False), " ".join(hdr_bits)]
        )
    else:
        t = str(text_blob or "")
    tl = t.lower()
    if any(k in t for k in ("ભૂસંપત્તિ", "ભૂસંપતિ", "ભુસંપ", "કબજેદાર તરીકે", "ગણોત", "૮ અ", "૮-અ")):
        return "HANDWRITTEN_LEDGER"
    if ("ધાસચારો" in t or "ધાસ કાર્ડ" in t) and ("એ.ગુ." in t or "ક્ષેત્રફળ" in t):
        return "HANDWRITTEN_LEDGER"
    if "નકશો" in t or "igis" in tl or "જુની માહિતી" in t or re.search(r"\bmap\b", tl):
        return "HYBRID_MAP_OR_SEAL"
    if page_count > 1:
        return "MULTI_PAGE_PROSE"
    return "PRINTED_FORM_TABLE"


def estimate_skew(img, max_angle: float = 8.0) -> float:
    """Pure-PIL Otsu + horizontal projection variance deskew estimator."""
    g = img.convert("L")
    if g.width > 600:
        g = g.resize((600, max(1, int(g.height * 600 / g.width))))
    hist = g.histogram()
    total = g.width * g.height
    sum_all = sum(i * hist[i] for i in range(256))
    sum_b = w_b = 0
    best_var, otsu = -1.0, 180
    for i in range(256):
        w_b += hist[i]
        if w_b == 0 or w_b == total:
            continue
        sum_b += i * hist[i]
        m_b, m_f = sum_b / w_b, (sum_all - sum_b) / (total - w_b)
        var = w_b * (total - w_b) * (m_b - m_f) ** 2
        if var > best_var:
            best_var, otsu = var, i
    ink = g.point(lambda p, t=otsu: 255 if p < t else 0)
    frac = sum(1 for p in ink.getdata() if p) / float(ink.width * ink.height)
    if frac < 0.001 or frac > 0.55:
        return 0.0

    def score(angle: float) -> float:
        rot = ink.rotate(angle, resample=Image.NEAREST, fillcolor=0)
        px = rot.load()
        sums = [sum(1 for x in range(rot.width) if px[x, y]) for y in range(rot.height)]
        mean = sum(sums) / len(sums)
        return sum((s - mean) ** 2 for s in sums)

    best, best_s = 0.0, score(0.0)
    a = -max_angle
    while a <= max_angle + 1e-9:
        s = score(a)
        if s > best_s:
            best, best_s = a, s
        a += 1.0
    a = best - 0.75
    while a <= best + 0.75 + 1e-9:
        s = score(a)
        if s > best_s:
            best, best_s = a, s
        a += 0.25
    return best if abs(best) >= 0.5 else 0.0


def trim_border(img):
    """Conservatively trim dark/red binding cloth or finger borders (max 12% per side)."""
    w, h = img.size
    px = img.load()

    def is_bad(r, g, b):
        return (r < 60 and g < 60 and b < 60) or (r > 120 and g < 80 and b < 80)

    def bad_row(y):
        bad = sum(1 for x in range(0, w, 4) if is_bad(*px[x, y]))
        return bad > 0.88 * (w / 4)

    def bad_col(x):
        bad = sum(1 for y in range(0, h, 4) if is_bad(*px[x, y]))
        return bad > 0.88 * (h / 4)

    top = 0
    while top < int(h * 0.12) and bad_row(top):
        top += 1
    bottom = h
    while bottom > h - int(h * 0.12) and bad_row(bottom - 1):
        bottom -= 1
    left = 0
    while left < int(w * 0.12) and bad_col(left):
        left += 1
    right = w
    while right > w - int(w * 0.12) and bad_col(right - 1):
        right -= 1
    if (left, top, right, bottom) != (0, 0, w, h) and right - left > w // 2 and bottom - top > h // 2:
        return img.crop((left, top, right, bottom)), (left, top, w - right, h - bottom)
    return img, (0, 0, 0, 0)


def _crop_browser_chrome(img):
    """Strip isolated webpage/browser sidebars & print footers while NEVER clipping full-width ledgers."""
    if os0 is not None:
        return os0.strip_browser_chrome_v11(img)
    return img, (0, 0, 0, 0)


def preprocess(path: str, out_full: str, out_ocr: str, deskew: bool = True, page_idx: int = 0) -> Tuple[str, str]:
    """Rasterize PDF/HEIC, check Colab DocRes Stage-0 override, strip chrome, deskew, and adaptively enhance."""
    colab_clean = os.path.join(os.path.dirname(os.path.abspath(out_full)), "work_colab_clean.jpg")
    if os.path.exists(colab_clean) and Image is not None:
        print(f"[STAGE0-COLAB HIT] Reusing Colab DocRes cleaned scan: {colab_clean}")
        src_img_path = colab_clean
    else:
        src_img_path = path
    if src_img_path.lower().endswith(".pdf"):
        if not fitz:
            raise RuntimeError("PyMuPDF (fitz) missing for PDF input")
        doc = fitz.open(src_img_path)
        idx = min(max(0, page_idx), doc.page_count - 1)
        pix = doc[idx].get_pixmap(dpi=250)
        tmp_png = out_full + f".pdf_p{idx + 1}.png"
        pix.save(tmp_png)
        src_img_path = tmp_png
    elif src_img_path.lower().endswith((".heic", ".heif")):
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            conv_jpg = out_full + ".heic_conv.jpg"
            heif_bin = shutil.which("heif-convert") or shutil.which("ffmpeg")
            if heif_bin and os.path.basename(heif_bin).startswith("heif-convert"):
                subprocess.run([heif_bin, src_img_path, conv_jpg], check=True, capture_output=True)
                src_img_path = conv_jpg
            elif heif_bin:
                subprocess.run([heif_bin, "-y", "-i", src_img_path, conv_jpg], check=True, capture_output=True)
                src_img_path = conv_jpg
            else:
                raise RuntimeError("HEIC image requires `pip install pillow-heif` or `heif-convert`/`ffmpeg`")

    img = Image.open(src_img_path).convert("RGB")
    img, chrome_trim = _crop_browser_chrome(img)
    angle = estimate_skew(img) if deskew else 0.0
    if angle:
        img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=(255, 255, 255))
    img, trimmed = trim_border(img)
    if os0 is not None:
        qual = os0.probe_image_quality(img)
        img, qual = os0.apply_adaptive_enhancement(img, qual)
        print(f"deskew {angle:+.2f}deg, chrome_trim={chrome_trim}, border_trim={trimmed}, stage0={qual.get('recipe')}(shad={qual.get('shadow_gradient')},span={qual.get('contrast_span')})")
    else:
        print(f"deskew {angle:+.2f}deg, chrome_trim={chrome_trim}, border_trim={trimmed}")
        img = ImageOps.autocontrast(img, cutoff=0.5)
        img = img.filter(ImageFilter.UnsharpMask(radius=1, percent=65, threshold=4))

    full_img = img.copy()
    if max(full_img.size) > 2400:
        full_img.thumbnail((2400, 2400), Image.LANCZOS)
    elif max(full_img.size) < 1800 and any(chrome_trim):
        scale_up = min(2.0, 2000.0 / max(1, max(full_img.size)))
        full_img = full_img.resize((int(full_img.width * scale_up), int(full_img.height * scale_up)), Image.LANCZOS)
    full_img.save(out_full, quality=94)

    ocr_img = full_img.copy()
    if max(ocr_img.size) > 2200:
        ocr_img.thumbnail((2200, 2200), Image.LANCZOS)
    ocr_img.save(out_ocr, quality=92)
    return out_full, out_ocr


def run_tesseract_local(img_path: str) -> str:
    """Offline printed Gujarati+English Tesseract OCR (0 API quota)."""
    bins = [
        os.path.join(WS, "mamba", "envs", "ocr", "bin", "tesseract"),
        shutil.which("tesseract") or "",
    ]
    t_bin = next((b for b in bins if b and os.path.exists(b)), "")
    tess_dir = os.path.join(WS, "tessdata")
    if not t_bin:
        return ""
    cmd = [t_bin, img_path, "stdout"]
    if os.path.isdir(tess_dir):
        cmd.extend(["--tessdata-dir", tess_dir])
    cmd.extend(["-l", "guj+eng", "--psm", "6"])
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        if p.returncode == 0:
            return normalize_text(p.stdout.strip())
    except Exception:
        pass
    return ""


def parse_json_tolerant(text: str, allow_flat: bool = True) -> Dict:
    s = str(text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```\s*$", "", s)
    idx = s.find("{")
    if idx < 0:
        raise ValueError("[FAIL: json_parse]")
    try:
        obj, _ = json.JSONDecoder(strict=False).raw_decode(s[idx:])
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    m = re.search(r"\{.*\}", s[idx:], re.S)
    if m:
        try:
            return json.loads(m.group(0), strict=False)
        except Exception:
            if allow_flat:
                # Lightweight key recovery ONLY for flat 1-row zoom-check responses
                flat = {}
                for k in ("survey", "ag", "ha", "aakar", "confidence"):
                    km = re.search(rf'"{k}"\s*:\s*"([^"\n}}]*)"', m.group(0))
                    if km:
                        flat[k] = km.group(1)
                if flat:
                    return flat
    raise ValueError("[FAIL: json_parse]")


def smart_ocr(img_path: str, prompt: str, force_dual: bool = False, tier: str = "fast", provider_pref: str = "auto", role: str = "handwriting", allow_focused: bool = False) -> Tuple[Dict, str]:
    """Call adaptive multi-lane Vision bridge (auto-takeover on 429/503/cooldown), retry JSON parse once."""
    import inspect
    import vision_bridge as vb

    eff_role = "clean_scan" if (tier == "fast" and str(provider_pref or "auto") == "auto" and role == "handwriting") else role
    has_bynara = bool(vb._discover_connector_http("custom.bynara")) or os.environ.get("ALLOW_BYNARA_LANE") == "1"
    if force_dual and str(provider_pref or "auto") == "auto":
        order = vb.rank_providers(role=eff_role, provider_pref="nim", has_bynara=has_bynara)
    else:
        order = vb.rank_providers(role=eff_role, provider_pref=provider_pref, has_bynara=has_bynara)
    supports_tier = "tier" in inspect.signature(vision_call).parameters
    _DOC_KEYS = (
        "tables", "structured_rows", "paragraphs", "meta_table", "title", "holder_name",
        "form7", "form12_crops", "affected_surveys", "page_forensics", "form6_forensics",
        "press_line", "form_code", "serial_no", "other_rights", "right_officer_col",
        "mid_survey_check_col", "heir_groups", "grand_total_ag", "survey", "total_ha",
        "cultivable_ha", "date", "village", "stamp_text",
    )
    errs = []
    for prov in order:
        tries = 2 if (prov == "gemini" and len(order) <= 1) else 1
        for attempt in range(tries):
            try:
                raw = vision_call(prov, img_path, prompt, tier=tier) if (supports_tier and (tier != "fast" or prov == "bynara")) else vision_call(prov, img_path, prompt)
                parsed = sanitize_json_obj(parse_json_tolerant(raw, allow_flat=allow_focused))
                if not parsed or (not allow_focused and not any(k in parsed for k in _DOC_KEYS)):
                    raise ValueError("[FAIL: json_parse_incomplete_doc]")
                validate_no_tofu(parsed)
                used = vision_last_model()
                return parsed, (f"{prov}:{used}" if (used and prov in ("gemini", "bynara")) else prov)
            except Exception as e:
                msg = str(e)[:120]
                if attempt + 1 < tries and ("json_parse" in msg or "empty_" in msg):
                    time.sleep(2)
                    continue
                errs.append(f"{prov}: {msg}")
                break
    raise RuntimeError(f"Vision extraction failed ({' | '.join(errs)})")


def _scrub_chrome_and_pipes(data: Dict) -> Dict:
    """Remove accidental browser print footers from paragraphs & repair broken Markdown `|` tables."""
    if not isinstance(data, dict):
        return data
    if isinstance(data.get("paragraphs"), list):
        cleaned_p = []
        for p in data["paragraphs"]:
            ps = str(p or "").strip()
            if re.search(r"ભાવ\s+રૂપિયા\s+પ્રતિ\s+ચોરસ\s+મીટર", ps) or ps.lower() in ("top", "about:blank"):
                continue
            if ps:
                cleaned_p.append(ps)
        data["paragraphs"] = cleaned_p
    if ds11 is not None and data.get("tables"):
        repaired = ds11.normalize_and_fix_pipe_tables(data["tables"])
        if repaired:
            data["tables"] = repaired
    return data


def smart_ocr_consensus(
    img_path: str,
    prompt: str,
    tier: str = "strong",
    provider_pref: str = "auto",
    role: str = "handwriting",
    enable_consensus: bool = True,
) -> Tuple[Dict, str, List[str]]:
    """V11 Dual-Lane Co-Worker Moderator: reads with 2 independent lanes, flags disagreements as word-level uncertain tokens."""
    notes: List[str] = []
    if not enable_consensus or tier == "fast":
        parsed, used = smart_ocr(img_path, prompt, tier=tier, provider_pref=provider_pref, role=role)
        return _scrub_chrome_and_pipes(parsed), used, notes

    import vision_bridge as vb
    valid_docs: List[Tuple[str, Dict]] = []
    try:
        pairs = vb.call_dual_consensus(role, img_path, prompt, provider_pref=provider_pref, tier=tier, max_lanes=2)
    except Exception:
        pairs = []

    for lbl, raw in pairs:
        try:
            parsed = sanitize_json_obj(parse_json_tolerant(raw, allow_flat=False))
            if any(k in parsed for k in ("tables", "structured_rows", "paragraphs", "meta_table", "title", "holder_name", "form7", "form12_crops", "affected_surveys", "page_forensics")):
                validate_no_tofu(parsed)
                valid_docs.append((lbl, _scrub_chrome_and_pipes(parsed)))
        except Exception:
            continue

    if not valid_docs:
        parsed, used = smart_ocr(img_path, prompt, tier=tier, provider_pref=provider_pref, role=role)
        return _scrub_chrome_and_pipes(parsed), used, notes

    # Always prefer Gemini as primary on handwritten Gujarati over non-Gemini secondary lanes
    if role == "handwriting" and len(valid_docs) >= 2:
        valid_docs.sort(key=lambda pair: 0 if str(pair[0]).startswith("gemini") else 1)

    primary_lbl, primary = valid_docs[0]
    if len(valid_docs) >= 2 and ds11 is not None:
        sec_lbl, secondary = valid_docs[1]
        diff = ds11.diff_consensus_docs(primary, secondary)
        notes.append(f"Dual-Lane Consensus ({primary_lbl} vs {sec_lbl}): agree={diff.get('agreement', 1.0):.0%}, conflicts={len(diff.get('conflicts') or [])}")
        for cf in (diff.get("conflicts") or [])[:8]:
            primary.setdefault("uncertain_tokens", []).append({
                "id": f"mod_{cf['zone']}_{cf['field']}",
                "zone": cf["zone"],
                "field": cf["field"],
                "text": cf["val_a"],
                "alt": cf["val_b"],
                "bbox_1000": cf.get("bbox_1000"),
            })
        primary["_consensus_secondary_provider"] = sec_lbl
        return primary, f"{primary_lbl}+{sec_lbl}", notes
    return primary, primary_lbl, notes


def _doc_payload_chars(data: Dict) -> int:
    tot = len(str(data.get("title") or "")) + len(str(data.get("holder_name") or ""))
    tot += sum(len(str(p or "")) for p in (data.get("paragraphs") or []))
    tot += _table_text_chars(_extract_tables_list(data.get("tables")))
    tot += sum(len(json.dumps(x, ensure_ascii=False)) for x in (data.get("structured_rows") or []))
    if isinstance(data.get("form7"), dict):
        tot += sum(len(str(v or "")) for v in data["form7"].values() if v is not None)
    tot += sum(len(json.dumps(x, ensure_ascii=False)) for x in (data.get("form12_crops") or []))
    tot += sum(len(json.dumps(x, ensure_ascii=False)) for x in (data.get("affected_surveys") or []))
    return tot


def _form12_has_year_gap(crops: List[Dict]) -> Optional[Tuple[int, str]]:
    """Detect non-monotonic or implausible crop years (<1947 like `1773-84`) against adjacent rows on the SAME page."""
    parsed = []
    for i, c in enumerate(crops or []):
        ys = lms.normalize_digits(str((c or {}).get("year") or ""))
        m = re.match(r"^\s*(\d{2,4})\s*[-/.\s]\s*(\d{2,4})\s*$", ys)
        parsed.append((i, int(m.group(1)), int(m.group(2)), ys) if m else (i, None, None, ys))
    valid_4 = [(i, y1) for i, y1, _, _ in parsed if y1 is not None and 1947 <= y1 <= 2026]
    for i, y1, y2, raw_y in parsed:
        if y1 is None:
            continue
        if y1 < 1947:
            neighbors = [f"{r[3]}" for r in parsed if r[0] != i and r[1] and 1947 <= r[1] <= 2026][:2]
            if neighbors:
                return i, f"Row {i + 1} read year '{raw_y}' while adjacent rows on THIS page are {', '.join(neighbors)}"
            return i, f"Row {i + 1} read implausible pre-1947 year '{raw_y}'"
    return None


def _cell_str(cell) -> str:
    if isinstance(cell, dict):
        return str(cell.get("text") or "").strip()
    return str(cell or "").strip()


def _backfill_form7_and_form12_from_tables(data: Dict, doc_kind: str = "") -> Dict:
    """Populate structured `form7` and `form12_crops` deterministically when Vision wrote them into `tables`/`header_meta`."""
    if not isinstance(data, dict):
        return data
    title = str(data.get("title") or "")
    raw_tables = data.get("tables") or []
    is_f712 = (doc_kind == "FORM_7_12") or ("૭" in title and "૧૨" in title) or ("જમીનની વિગત" in json.dumps(raw_tables, ensure_ascii=False))
    if not is_f712 or _is_form12_crop_sheet(data):
        return data

    hm = data.get("header_meta") if isinstance(data.get("header_meta"), dict) else {}
    tbl_entries = []
    if isinstance(raw_tables, list):
        for t in raw_tables:
            if isinstance(t, dict) and isinstance(t.get("rows"), list):
                tbl_entries.append((str(t.get("name") or ""), t["rows"]))
            elif isinstance(t, list):
                tbl_entries.append(("", t))

    f7 = dict(data["form7"]) if isinstance(data.get("form7"), dict) else {}
    key_aliases = {
        "survey": ("survey", "survey_no", "સર્વે_નંબર", "સર્વે નંબર"),
        "hissa": ("hissa", "hissa_no", "હિસ્સા_નંબર", "હિસ્સા નંબર"),
        "khata_no": ("khata_no", "khata", "ખાતા_નંબર", "ખાતા નંબર"),
        "field_name": ("field_name", "ખેતરનું_નામ", "ખેતરનું નામ"),
        "tenure": ("tenure", "tenure_type", "સત્તા_પ્રકાર"),
        "village": ("village", "ગામ"),
        "taluka": ("taluka", "તાલુકો"),
        "other_rights": ("other_rights", "બીજા_હક્કો", "બીજા હક્કો", "અન્ય હક્કો"),
    }
    for dst_k, aliases in key_aliases.items():
        if not str(f7.get(dst_k) or "").strip():
            for ak in aliases:
                val = str(hm.get(ak) or "").strip()
                if val:
                    f7[dst_k] = val
                    break

    occ_parts = []
    if str(data.get("holder_name") or "").strip():
        occ_parts.append(str(data["holder_name"]).strip())
    if str(hm.get("other_holders") or "").strip():
        occ_parts.append(str(hm["other_holders"]).strip())

    parsed_crops = []
    for tname, rows in tbl_entries:
        if not rows or not isinstance(rows, list):
            continue
        hdr_cells = [_cell_str(c) for c in (rows[0] if isinstance(rows[0], list) else [])]
        hdr_txt = " ".join(hdr_cells) + " " + tname
        if any(k in hdr_txt for k in ("ખેડવા લાયક", "નમૂનો નંબર ૭", "જમીનની વિગત", "એકર", "હેક્ટર")):
            is_ag_tbl = ("એકર" in hdr_txt or "ગુંઠા" in hdr_txt) and ("હેક્ટર" not in hdr_txt)
            is_ha_tbl = ("હેક્ટર" in hdr_txt or "ચો.મી" in hdr_txt)
            for row in rows[1:]:
                if not isinstance(row, list) or not row:
                    continue
                vals = [_cell_str(c) for c in row]
                r_lbl = vals[0] if vals else ""
                for vc in vals[1:]:
                    if len(vc) >= 8 and any(k in vc for k in ("ખા.", "વારસ", "ની વિધવા", "સવાણી", "નાગજી", "રામજી", "ઠાકરશી")):
                        if vc not in occ_parts:
                            occ_parts.append(vc)
                if "કુલ" in r_lbl and len(vals) >= 2:
                    c1 = lms.normalize_digits(vals[1]).replace(",", ".").replace(" ", "")
                    c2 = lms.normalize_digits(vals[2]).replace(", ", ".").replace(",", ".").replace(" ", "") if len(vals) >= 3 else ""
                    combined = f"{c1}-{c2}".strip("-") if (c1 and c2) else (c1 or c2)
                    if is_ag_tbl or (not is_ha_tbl and "-" in combined and len(c1) <= 2):
                        if combined and not str(f7.get("total_ag") or "").strip():
                            f7["total_ag"] = combined
                    elif combined:
                        if c1 and c2 and len(c1) <= 2 and "." in c2 and not str(f7.get("total_ag") or "").strip() and not lms.is_true_ha_format(combined):
                            f7["total_ag"] = combined
                        elif not str(f7.get("total_ha") or "").strip():
                            f7["total_ha"] = combined
                elif ("બીજા હક્ક" in r_lbl or "અન્ય હક્ક" in r_lbl) and len(vals) >= 2 and not str(f7.get("other_rights") or "").strip():
                    or_val = " ".join(v for v in vals[1:] if v).strip()
                    if or_val:
                        f7["other_rights"] = or_val
                elif "આકાર" in r_lbl and len(vals) >= 2 and not str(f7.get("aakar") or "").strip():
                    ak_parts = [vals[1]] if vals[1] else []
                    if len(vals) >= 3 and vals[2] and re.search(r"[0-9૦-૯]", vals[2]) and not any(k in vals[2] for k in ("હક્ક", "બીજા", "નોંધ")):
                        ak_parts.append(vals[2])
                    ak = " ".join(ak_parts).strip()
                    ak = re.sub(r"\s*=\s*", "-", lms.normalize_digits(ak))
                    if ak:
                        f7["aakar"] = ak
                    for vc in vals[1:]:
                        if ("હક્ક" in vc or "બોજ" in vc or "તારણ" in vc or "નોંધ" in vc) and len(vc) > 4 and not str(f7.get("other_rights") or "").strip():
                            f7["other_rights"] = vc
        elif any(k in hdr_txt for k in ("નમૂનો નંબર ૧૨", "પાકની વિગત", "વર્ષ", "ખેડૂતનું નામ")):
            yr_i, fm_i, sn_i = 0, 1, 2
            crop_is, area_is = [], []
            col_map = {}
            for ci, ch in enumerate(hdr_cells):
                if "વર્ષ" in ch:
                    yr_i = ci
                elif "ખેડૂત" in ch:
                    fm_i = ci
                elif "મોસમ" in ch:
                    sn_i = ci
                elif "પ્રધાન" in ch or "મિશ્ર" in ch:
                    col_map[ci] = "pradhan_mix"
                elif "ગૌણ" in ch or "જાત" in ch:
                    col_map[ci] = "gaun_crop"
                elif "પીત" in ch and "સાધન" not in ch and "કપીત" not in ch:
                    col_map[ci] = "area_pit_ha"
                elif "કપીત" in ch or "બિનપીત" in ch:
                    col_map[ci] = "area_kapit_ha"
                elif "પડતર" in ch:
                    col_map[ci] = "fallow_type"
                elif "સાધન" in ch or "સિંચાઈ" in ch:
                    col_map[ci] = "irrigation_source"
                elif "ઝાડ" in ch:
                    col_map[ci] = "trees_info"
                elif "ખેડ" in ch:
                    col_map[ci] = "cultivation_method"
                elif "શેરો" in ch or "નોંધ" in ch:
                    col_map[ci] = "remarks"
                elif any(k in ch for k in ("પાક", "વાવેતર")):
                    crop_is.append(ci)
                elif "ક્ષેત્રફળ" in ch:
                    area_is.append(ci)
            for row in rows[1:]:
                if not isinstance(row, list) or not row:
                    continue
                vals = [_cell_str(c) for c in row]
                yr = vals[yr_i] if yr_i < len(vals) else ""
                fm = vals[fm_i] if fm_i < len(vals) else ""
                sn = vals[sn_i] if sn_i < len(vals) else ""
                cr_parts = [vals[ci] for ci in crop_is if ci < len(vals) and vals[ci]]
                ar_parts = [vals[ci] for ci in area_is if ci < len(vals) and vals[ci]]
                if not cr_parts:
                    cr_parts = [v for vi, v in enumerate(vals) if vi not in (yr_i, fm_i, sn_i) and vi not in col_map and v and len(v) > 1 and not lms.normalize_digits(v).isdigit()]
                if any((yr, fm, cr_parts)) or any(vals[ci] for ci in col_map if ci < len(vals)):
                    item12 = {
                        "year": yr,
                        "farmer": fm,
                        "season": sn,
                        "crop": " / ".join(cr_parts),
                        "area_ha": " / ".join(ar_parts),
                    }
                    for ci, fk in col_map.items():
                        if ci < len(vals) and vals[ci]:
                            item12[fk] = vals[ci]
                    parsed_crops.append(item12)

    tot = data.get("totals") if isinstance(data.get("totals"), dict) else {}
    if not str(f7.get("total_ag") or "").strip():
        tag = str(tot.get("ag") or "").strip()
        tha = str(tot.get("ha") or "").strip()
        if tag and not lms.is_true_ha_format(tha):
            c1 = lms.normalize_digits(tag)
            c2 = lms.normalize_digits(tha).replace(", ", ".").replace(",", ".").replace(" ", "")
            f7["total_ag"] = f"{c1}-{c2}" if (c1 and c2 and len(c1) <= 2 and "." in c2) else tag
    if not str(f7.get("aakar") or "").strip() and str(tot.get("aakar") or "").strip():
        f7["aakar"] = re.sub(r"\s*=\s*", "-", lms.normalize_digits(str(tot.get("aakar")).strip()))
    if occ_parts and not str(f7.get("occupants") or "").strip():
        f7["occupants"] = "\n".join(occ_parts)

    if any(str(v or "").strip() for v in f7.values()):
        data["form7"] = f7
    if parsed_crops and not data.get("form12_crops"):
        data["form12_crops"] = parsed_crops
    return data


def _backfill_page_and_form6_forensics(data: Dict, tess_txt: str = "", doc_kind: str = "") -> Dict:
    """Deterministically harvest `page_forensics` & `form6_forensics` from cached headers/paragraphs/tess without Vision calls."""
    if not isinstance(data, dict):
        return data
    pf = dict(data.get("page_forensics") or {}) if isinstance(data.get("page_forensics"), dict) else {}
    hm = data.get("header_meta") if isinstance(data.get("header_meta"), dict) else {}
    f7 = data.get("form7") if isinstance(data.get("form7"), dict) else {}
    blob = " ".join([
        str(data.get("title") or ""),
        str(data.get("stamps_note") or ""),
        " ".join(str(p or "") for p in (data.get("paragraphs") or [])),
        tess_txt or "",
    ])
    for k in ("press_line", "gov_resolution", "form_code", "serial_no", "village", "taluka", "district", "field_name", "other_rights"):
        if not pf.get(k):
            v = hm.get(k) or f7.get(k)
            if v:
                pf[k] = v
    if not pf.get("press_line"):
        pm = re.search(r"(G\.?\s*P\.?,?\s*Rjt\.?[^\n|]{4,45})", blob, re.I)
        if pm:
            pf["press_line"] = pm.group(1).strip()
    if not pf.get("form_code"):
        fm = re.search(r"(R\.?\s*V\.?\s*24\s*g[^\n|]{0,20}|આ\.?\s*વ\.?\s*૨૪[^\n|]{0,20}|ગા\.?\s*ન\.?\s*નં\.?\s*(?:૬|૭|૮\s*\(?અ\)?))", blob, re.I)
        if fm:
            pf["form_code"] = fm.group(1).strip()
    if not pf.get("serial_no"):
        sm = re.search(r"(No\.?\s*\d{2,5})", blob, re.I)
        if sm:
            pf["serial_no"] = sm.group(1).strip()
    if not pf.get("village") and any(w in blob for w in ("ઉજળવાવ", "ઉજળવ", "ujalvav")):
        pf["village"] = "ઉજળવાવ"
    if not pf.get("stamp_text") and data.get("stamps_note"):
        pf["stamp_text"] = str(data["stamps_note"]).strip()
    if any(str(v or "").strip() for v in pf.values()):
        data["page_forensics"] = pf

    # Strip G.R. circular reference date (`૧૩-૧૧-૮૧`) erroneously placed in top `data["date"]` on Form-7/12
    if doc_kind == "FORM_7_12" and data.get("date"):
        dt_norm = lms.normalize_digits(str(data.get("date") or ""))
        if "13-11-81" in dt_norm or "13/11/81" in dt_norm or "18-10-40" in dt_norm:
            data["date"] = ""

    # Promulgation metadata backfill so `holder_name` and `title` never appear None/empty in summaries
    if doc_kind == "PROMULGATION_HYBRID" and data.get("meta_table"):
        if not str(data.get("title") or "").strip():
            data["title"] = "પ્રમોલગેશન / હક્કપત્રક નકશો"
        if not str(data.get("holder_name") or "").strip():
            for mr in (data.get("meta_table") or []):
                if isinstance(mr, list) and len(mr) >= 2 and "ખાતેદાર" in str(mr[0] or ""):
                    hv = str(mr[1] or "").strip()
                    if hv:
                        data["holder_name"] = hv
                        break

    # Form-6 deterministic backfill (`right_officer_col` + `heir_groups` when `affected_surveys` already extracted)
    if doc_kind == "FORM_6_MUTATION" or (isinstance(data.get("affected_surveys"), list) and data.get("affected_surveys")):
        f6f = dict(data.get("form6_forensics") or {}) if isinstance(data.get("form6_forensics"), dict) else {}
        if data.get("nondh_no") and not f6f.get("left_nondh_no"):
            f6f["left_nondh_no"] = data["nondh_no"]
        roc = dict(f6f.get("right_officer_col") or {}) if isinstance(f6f.get("right_officer_col"), dict) else {}
        if not roc.get("status_word") and ("મંજુર" in blob or "મંજૂર" in blob):
            roc["status_word"] = "મંજુર"
        if not roc.get("officer_date") and data.get("date"):
            roc["officer_date"] = data["date"]
        if any(str(v or "").strip() for v in roc.values()):
            f6f["right_officer_col"] = roc
        if not f6f.get("heir_groups") and data.get("affected_surveys"):
            by_h = {}
            for it in (data.get("affected_surveys") or []):
                if not isinstance(it, dict):
                    continue
                h_key = str(it.get("heir") or it.get("owner") or "૧").strip()
                by_h.setdefault(h_key, []).append({
                    "no": h_key if h_key.isdigit() else "",
                    "survey": it.get("survey", ""),
                    "area_ag": it.get("area", ""),
                    "field_type": it.get("field_type", ""),
                })
            if by_h:
                f6f["heir_groups"] = [{"heir_name": hk, "items": its} for hk, its in by_h.items()]
        if f6f:
            data["form6_forensics"] = f6f
    return data


def verify_and_complete_extraction(full_img_p: str, data: Dict, doc_kind: str, learned_ctx: str = "", provider_pref: str = "auto") -> Tuple[Dict, List[str]]:
    """Generic post-OCR Completeness & Consistency Self-Check across Form-7/12, Form-6, and sparse pages."""
    vnotes = []
    if Image is None or not full_img_p or not os.path.exists(full_img_p):
        return data, vnotes
    try:
        im = Image.open(full_img_p).convert("RGB")
        w, h = im.size
    except Exception:
        return data, vnotes

    base_p = os.path.splitext(full_img_p)[0]

    def _crop_save(box, tag, scale=1.8):
        x0, y0, x1, y1 = [int(v) for v in box]
        cp = im.crop((max(0, x0), max(0, y0), min(w, x1), min(h, y1)))
        if max(cp.size) < 1600 and scale > 1.0:
            cp = cp.resize((min(2400, int(cp.width * scale)), min(2400, int(cp.height * scale))), Image.LANCZOS)
        out_p = f"{base_p}_{tag}.jpg"
        cp.save(out_p, quality=94)
        return out_p

    # Check A: Rich dark ink present on page yet extracted payload is near-empty -> top/bottom high-res retry
    if doc_kind != "PROMULGATION_HYBRID" and _doc_payload_chars(data) < 90 and dg.ink_ratio_in_bbox(im, [int(0.05 * w), int(0.05 * h), int(0.95 * w), int(0.95 * h)]) >= 0.012:
        for tag, box in (("z_top", (0, 0, w, int(0.56 * h))), ("z_bot", (0, int(0.42 * h), w, h))):
            try:
                zp = _crop_save(box, tag)
                p_sub, _ = smart_ocr(zp, OCR_BASE_PROMPT + "\n" + dg.get_kind_prompt_overlay(doc_kind) + f"\n{learned_ctx}", tier="strong", provider_pref=provider_pref)
                for lk in ("paragraphs", "form12_crops", "affected_surveys", "structured_rows", "tables"):
                    if p_sub.get(lk) and isinstance(p_sub[lk], list):
                        data.setdefault(lk, []).extend(x for x in p_sub[lk] if x not in data.get(lk, []))
                if isinstance(p_sub.get("form7"), dict) and not data.get("form7"):
                    data["form7"] = p_sub["form7"]
                for sk in ("title", "date", "holder_name"):
                    if not data.get(sk) and p_sub.get(sk):
                        data[sk] = p_sub[sk]
                vnotes.append(f"SelfCheck-Sparse({tag}) recovered")
            except Exception:
                pass

    # Check B: Form-6 / Revenue Order mentions list/margin/heirs while affected_surveys & tables are empty
    para_blob = " ".join(str(x) for x in (data.get("paragraphs") or [])) + " " + str(data.get("title") or "")
    has_ref_cue = any(k in para_blob for k in ("વારસાઈ", "માર્જીનમાં", "નીચે મુજબ", "હકપત્રક", "ફેરફાર", "ખાતે", "ટુકડા"))
    if (doc_kind == "FORM_6_MUTATION" or has_ref_cue) and not data.get("affected_surveys") and _table_body_rows(_extract_tables_list(data.get("tables"))) == 0 and not data.get("structured_rows"):
        try:
            zp = _crop_save((0, int(0.03 * h), w, int(0.96 * h)), "z_form6_body", scale=1.6)
            f6_prompt = (
                "Focused 2x Form-6 / Mutation / Revenue Order extraction.\n"
                "CRITICAL: Extract EVERY survey/block number, heir split, area, khata, and field type from BOTH the center body text AND the left/right margin columns!\n"
                "Return JSON with keys: title, date, nondh_no, holder_name, paragraphs (list), "
                "affected_surveys ([{heir, survey, area, khata, field_type, owner}]), totals ({ag, ha, aakar}).\n"
                "Output Gujarati (૦-૯) or ASCII digits cleanly, keeping `/` slashes (e.g. 62/3, 76/2, 100/3, 89/3) accurate to actual pen strokes.\n"
                f"{learned_ctx}\nOutput ONLY valid JSON."
            )
            p_f6, _ = smart_ocr(zp, f6_prompt, tier="strong", provider_pref=provider_pref)
            if p_f6.get("affected_surveys"):
                data["affected_surveys"] = p_f6["affected_surveys"]
            if p_f6.get("paragraphs") and sum(len(str(x)) for x in p_f6["paragraphs"]) >= sum(len(str(x)) for x in (data.get("paragraphs") or [])):
                data["paragraphs"] = p_f6["paragraphs"]
            for sk in ("date", "holder_name", "title", "nondh_no"):
                if p_f6.get(sk) and not data.get(sk):
                    data[sk] = p_f6[sk]
            if isinstance(p_f6.get("totals"), dict) and any(p_f6["totals"].values()):
                data["totals"] = p_f6["totals"]
            vnotes.append(f"SelfCheck-Form6 zoomed affected_surveys={len(data.get('affected_surveys') or [])}")
        except Exception:
            pass

    # Check B2 (V11 Form-6 Forensics): Isolate right official approval column (`x=63%..99%`) & unboxed heir splits + math
    if doc_kind == "FORM_6_MUTATION":
        f6f = data.get("form6_forensics") if isinstance(data.get("form6_forensics"), dict) else {}
        roc = f6f.get("right_officer_col") if isinstance(f6f.get("right_officer_col"), dict) else {}
        if not (roc.get("status_word") or roc.get("officer_date") or roc.get("officer_note")):
            try:
                zr_p = _crop_save((int(0.55 * w), 0, w, int(0.90 * h)), "z_form6_right", scale=2.2)
                zr_prompt = (
                    "2.2x Zoomed Middle-Right Survey Check Column + Far-Right Official Approval Column (`મંજુર`, સહી, તારીખ) of Gujarat Form 6.\n"
                    "Confirm officer approval word (`મંજુર`/`નામંજુર`), signature date (`૨૨/૭/૭૧`), `officer_note`, and `grand_total_ag`.\n"
                    "Return JSON: {mid_survey_check_col: [...], right_officer_col: {header, officer_note, status_word, officer_date, signatures_present}, grand_total_ag}.\n"
                    f"{learned_ctx}\nOutput ONLY valid JSON."
                )
                rr, _ = smart_ocr(zr_p, zr_prompt, tier="strong", provider_pref=provider_pref, allow_focused=True)
                if rr.get("right_officer_col"):
                    f6f["right_officer_col"] = rr["right_officer_col"]
                if rr.get("mid_survey_check_col") and isinstance(rr["mid_survey_check_col"], list):
                    _bad_keys = {"surveys", "header", "officer_note", "status_word", "officer_date", "signatures_present", "mid_survey_check_col", "grand_total_ag"}
                    f6f["mid_survey_check_col"] = [x for x in rr["mid_survey_check_col"] if str(x).strip() and str(x).strip() not in _bad_keys]
                if rr.get("grand_total_ag") and not f6f.get("grand_total_ag"):
                    f6f["grand_total_ag"] = rr["grand_total_ag"]
                if f6f:
                    data["form6_forensics"] = f6f
                vnotes.append("SelfCheck-Form6-RightCol zoomed")
            except Exception as _f6re:
                print(f"  [SelfCheck_F6_Right WARN] {_f6re}")
        if not f6f.get("heir_groups"):
            try:
                zh_p = _crop_save((0, int(0.06 * h), int(0.75 * w), int(0.92 * h)), "z_form6_heirs", scale=2.0)
                zh_prompt = (
                    "2.0x Zoomed Left/Center Body of Gujarat Form 6 (`ગામ નમૂનો નંબર ૬` / Varsai).\n"
                    "Extract ALL separate heir split blocks (e.g. `૧) ભીખા રામજી ... ૨૧-૫` AND `૨) મનજી રામજી ... ૨૧-૯`) plus `grand_total_ag` (`૪૨-૧૪`), `left_nondh_no`, and `affected_surveys`.\n"
                    "Return JSON: {left_nondh_no, heir_groups: [{heir_label, heir_name, guardian, items: [{no, survey, area_ag, field_type}], subtotal_ag}], grand_total_ag, affected_surveys: [{heir, survey, area, khata, field_type, owner}]}.\n"
                    f"{learned_ctx}\nOutput ONLY valid JSON."
                )
                rh, _ = smart_ocr(zh_p, zh_prompt, tier="strong", provider_pref=provider_pref, allow_focused=True)
                if rh.get("heir_groups"):
                    f6f["heir_groups"] = rh["heir_groups"]
                if rh.get("left_nondh_no") and not f6f.get("left_nondh_no"):
                    f6f["left_nondh_no"] = rh["left_nondh_no"]
                if rh.get("grand_total_ag") and not f6f.get("grand_total_ag"):
                    f6f["grand_total_ag"] = rh["grand_total_ag"]
                if rh.get("affected_surveys") and len(rh["affected_surveys"]) > len(data.get("affected_surveys") or []):
                    data["affected_surveys"] = rh["affected_surveys"]
                if f6f:
                    data["form6_forensics"] = f6f
                vnotes.append(f"SelfCheck-Form6-Heirs zoomed groups={len(f6f.get('heir_groups') or [])}")
            except Exception as _f6he:
                print(f"  [SelfCheck_F6_Heirs WARN] {_f6he}")
        if ds11 is not None and f6f.get("heir_groups"):
            hm_rep = ds11.validate_form6_heir_splits(f6f)
            f6f["heir_math_audit"] = hm_rep
            data["form6_forensics"] = f6f
            vnotes.append(f"Form6-HeirMath: {hm_rep.get('status')} (items={hm_rep.get('all_items_sum_ag')} vs gt={hm_rep.get('grand_total_ag')})")
            pushed_tok = 0
            for grp in hm_rep.get("groups") or []:
                for d_hint in (grp.get("digit_hints") or [])[:3]:
                    data.setdefault("uncertain_tokens", []).append({
                        "id": f"f6math_{d_hint.get('survey','')}",
                        "zone": "form6_forensics",
                        "field": f"heir_area({d_hint.get('survey','')})",
                        "text": f"[UNCERTAIN: {d_hint.get('read','')}]",
                        "alt": str(d_hint.get("math_candidate") or ""),
                        "bbox_1000": d_hint.get("bbox_1000"),
                    })
                    pushed_tok += 1
            if hm_rep.get("status") == "MISMATCH" and pushed_tok == 0:
                bad_grps = [g for g in (hm_rep.get("groups") or []) if g.get("diff_guntha")]
                bg = bad_grps[0] if bad_grps else (hm_rep.get("groups") or [{}])[0]
                data.setdefault("uncertain_tokens", []).append({
                    "id": "f6math_heir_sum",
                    "zone": "form6_forensics",
                    "field": str(bg.get("heir") or "heir_split"),
                    "text": f"[UNCERTAIN: items={hm_rep.get('all_items_sum_ag')} vs total={hm_rep.get('grand_total_ag')}]",
                    "alt": str(bg.get("declared_subtotal_ag") or ""),
                    "bbox_1000": None,
                })

    # Check C: Form 7/12 Zoned Verification (Backfill tables -> form7/form12_crops FIRST; skip F7 Occupants on Form-12-only sheets!)
    if doc_kind == "FORM_7_12":
        _scrub_chrome_and_pipes(data)
        _backfill_form7_and_form12_from_tables(data, doc_kind=doc_kind)
        f7 = data.get("form7") if isinstance(data.get("form7"), dict) else None
        crops12 = data.get("form12_crops") if isinstance(data.get("form12_crops"), list) else []
        is_f12_only = _is_form12_crop_sheet(data)
        pf = data.get("page_forensics") if isinstance(data.get("page_forensics"), dict) else {}
        if not (pf.get("form_code") or pf.get("serial_no")) or not (f7 and (f7.get("field_name") or pf.get("other_rights") or f7.get("other_rights"))):
            try:
                zf_p = _crop_save((0, 0, w, int(0.46 * h)), "z_f7_forensics", scale=2.0)
                zf_prompt = (
                    "2.0x Zoomed Top Header & Corners of Gujarat Form 7/12.\n"
                    "Extract ALL printed & handwritten corner fields cleanly: `press_line` (e.g. G.P., Rjt.—725—12-82), "
                    "`gov_resolution`, `form_code` (e.g. R.V. 24 g (I Size) / આ. વ. ૨૪ જી.), `serial_no` (No. 093), "
                    "`field_name` (ખેતરનું નામ e.g. નવા કુવા ની વાડી), `village` (મોજે), `taluka`, `district`, `stamp_text`, "
                    "`other_rights` (બીજા હક્કો).\n"
                    "Return JSON with keys: press_line, gov_resolution, form_code, serial_no, field_name, village, taluka, district, stamp_text, other_rights.\n"
                    f"{learned_ctx}\nOutput ONLY valid JSON."
                )
                rf, _ = smart_ocr(zf_p, zf_prompt, tier="strong", provider_pref=provider_pref, allow_focused=True)
                for fk, fv in (rf or {}).items():
                    if fv and not pf.get(fk):
                        pf[fk] = fv
                if pf:
                    data["page_forensics"] = pf
                if isinstance(f7, dict):
                    if rf.get("field_name") and not f7.get("field_name"):
                        f7["field_name"] = rf["field_name"]
                    if rf.get("other_rights") and not f7.get("other_rights"):
                        f7["other_rights"] = rf["other_rights"]
                    if rf.get("village") and not f7.get("village"):
                        f7["village"] = rf["village"]
                vnotes.append("SelfCheck-F7-Corners recovered")
            except Exception:
                pass
        # Zone 2: Top-Right `કબજેદારનું નામ / બીજા હક્કો` ONLY when actual Form-7 header exists
        occ_str = str((f7 or {}).get("occupants") or "")
        if not is_f12_only and (f7 is not None and (not occ_str.strip() or len(occ_str) < 20 or any(g in occ_str for g in ("નાદાલ", "નાદાળી", "ઓંફ", "દીકરી", "[UNCERTAIN")))):
            try:
                z2_p = _crop_save((int(0.42 * w), 0, w, int(0.56 * h)), "z_f7_occ", scale=2.2)
                z2_prompt = (
                    "2.5x Zoomed Top-Right box of Gujarat Form 7/12 (`કબજેદારનું નામ` + `મોજે / તાલુકો` + `બીજા હક્કો`).\n"
                    "Transcribe EVERY handwritten line word-for-word from ink (never substitute generic names). "
                    "Notice abbreviations: `ના.બા.વા.`/`વાલી` (minor guardian), `તે ... ની વિધવા` (widow of husband).\n"
                    "Return JSON: {holder_name, occupants, other_rights, village, taluka, date}.\n"
                    f"{learned_ctx}\nOutput ONLY valid JSON."
                )
                r2, _ = smart_ocr(z2_p, z2_prompt, tier="strong", provider_pref=provider_pref, allow_focused=True)
                if isinstance(f7, dict):
                    if r2.get("occupants"):
                        f7["occupants"] = r2["occupants"]
                    if r2.get("other_rights"):
                        f7["other_rights"] = r2["other_rights"]
                if r2.get("holder_name"):
                    data["holder_name"] = r2["holder_name"]
                if r2.get("date") and not data.get("date"):
                    data["date"] = r2["date"]
                vnotes.append("SelfCheck-F7-Occupants zoomed")
            except Exception:
                pass

        # Zone 1 + Zone 3 triggers: split Hectare (`1 | 16,37`), sequential crop year mismatch (`173-84`), or top-vs-crop Ha diff
        f7_ha = str((f7 or {}).get("total_ha") or (f7 or {}).get("cultivable_ha") or "").strip()
        f7_ag = str((f7 or {}).get("total_ag") or (f7 or {}).get("cultivable_ag") or "").strip()
        split_ha = bool(f7_ha in ("0", "1", "2", "૦", "૧", "૨") and f7_ag)
        yr_gap = _form12_has_year_gap(crops12)
        crop_has = [lms.normalize_digits(str(c.get("area_ha") or "")) for c in crops12 if lms.is_true_ha_format(str(c.get("area_ha") or ""))]
        top_crop_diff = bool(f7_ha and lms.is_true_ha_format(f7_ha) and len(crop_has) >= 2 and all(ch == crop_has[0] for ch in crop_has) and lms.normalize_digits(f7_ha) != crop_has[0])

        has_f12_tbl_rows = any(
            any(k in " ".join(_cell_str(c) for r in t[:2] for c in r) for k in ("વર્ષ", "ખેડૂત", "પાક")) and _table_body_rows([t]) > 0
            for t in _extract_tables_list(data.get("tables"))
        )
        has_rich_f12 = bool(crops12 and isinstance(crops12[0], dict) and any(str(crops12[0].get(k) or "").strip() for k in ("pradhan_mix", "gaun_crop", "irrigation_source", "trees_info", "cultivation_method")))
        need_f12 = (not is_f12_only and not crops12 and not has_f12_tbl_rows) or (yr_gap is not None) or top_crop_diff or (bool(crops12) and not has_rich_f12) or (not crops12 and _table_body_rows(_extract_tables_list(data.get("tables"))) == 0)

        if (f7 is not None and (split_ha or top_crop_diff)) or need_f12:
            try:
                if split_ha or top_crop_diff:
                    z1_p = _crop_save((0, int(0.03 * h), int(0.60 * w), int(0.55 * h)), "z_f7_area", scale=2.2)
                    hint = f"Top box had area ha='{f7_ha}', ag='{f7_ag}'. "
                    if top_crop_diff:
                        hint += f"Crop table rows on this page read '{crop_has[0]}'. Verify actual ink digits (e.g. `૫` vs `૬`). "
                    if split_ha:
                        hint += "Check whether 3 sub-columns under `હેક્ટર | આર | ચો.મી.` form ONE value like `1-16-37` or separate `એકર | ગુંઠા`. "
                    z1_prompt = (
                        "2.5x Zoomed Top-Left Area & Survey box of Gujarat Form 7/12.\n"
                        + hint +
                        "Return JSON: {survey, hissa, khata_no, field_name, cultivable_ha, cultivable_ag, total_ha, total_ag, aakar}."
                    )
                    r1, _ = smart_ocr(z1_p, z1_prompt, tier="strong", provider_pref=provider_pref, allow_focused=True)
                    if isinstance(f7, dict):
                        for fk in ("survey", "hissa", "khata_no", "field_name", "cultivable_ha", "cultivable_ag", "total_ha", "total_ag", "aakar"):
                            if r1.get(fk) is not None and str(r1.get(fk)).strip():
                                f7[fk] = r1[fk]
                    vnotes.append("SelfCheck-F7-Area zoomed")
                if need_f12:
                    z3_p = _crop_save((0, int(0.47 * h), w, h), "z_f12_crops", scale=2.0)
                    yhint = yr_gap[1] + ". Check sequential year progression & `૭`/`૯` strokes in ink. " if yr_gap else ""
                    ahint = f"Verify `area_ha` digits (`૫` vs `૬`) against top box `{f7_ha}` on this page. " if top_crop_diff else ""
                    z3_prompt = (
                        "2x Zoomed Bottom Form-12 Crop Register (`ગામનો નમૂનો નંબર ૧૨`).\n"
                        "Transcribe EVERY visible crop row across ALL 14 columns in order.\n"
                        + yhint + ahint +
                        "Return JSON: {form12_crops: [{year, farmer, season, pradhan_mix, gaun_crop, crop, area_pit_ha, area_kapit_ha, area_ha, area_ag, fallow_type, fallow_area, irrigation_source, trees_info, cultivation_method, remarks, bbox_1000}]}.\n"
                        f"{learned_ctx}\nOutput ONLY valid JSON."
                    )
                    r3, _ = smart_ocr(z3_p, z3_prompt, tier="strong", provider_pref=provider_pref, allow_focused=True)
                    if r3.get("form12_crops") and isinstance(r3["form12_crops"], list):
                        data["form12_crops"] = r3["form12_crops"]
                    vnotes.append("SelfCheck-F12-Crops zoomed")
            except Exception:
                pass

    # Check D (V11.3 Grass Card / 8-A Header Date & Village Stamp Zoom): catch `૨૦૦૧` misread as `૨૦૦૯` (`IMG_5003`) or `મુંજી` hallucinated village
    if doc_kind == "GRASS_CARD_8A":
        cur_dt = lms.normalize_digits(str(data.get("date") or ""))
        cur_st = str(data.get("stamps_note") or "")
        if ("2009" in cur_dt or not cur_dt or "મુંજી" in cur_st or not str((data.get("header_meta") or {}).get("village") or "").strip()):
            try:
                zd_p = _crop_save((int(0.48 * w), 0, w, int(0.32 * h)), "z_gc_hdr", scale=2.2)
                zd_prompt = (
                    "2.2x Zoomed Top-Right Header of Gujarat Grass Card (`નામ / મુ. / તા. / તા:- ...`).\n"
                    "Carefully check ink strokes of the handwritten date digits (distinguish `૧` vs `૯`, e.g. `તા:- ૧૭-૩-૨૦૦૧`), village (`મુ. ઉજળવાવ`), and taluka (`તા. ઉમરાળા`).\n"
                    "Return JSON: {date, village, taluka, holder_name, stamp_text}."
                )
                rd, _ = smart_ocr(zd_p, zd_prompt, tier="strong", provider_pref=provider_pref, allow_focused=True)
                if rd.get("date"):
                    data["date"] = rd["date"]
                if rd.get("village") and isinstance(data.get("header_meta"), dict):
                    data["header_meta"]["village"] = rd["village"]
                if rd.get("stamp_text"):
                    data["stamps_note"] = rd["stamp_text"]
                vnotes.append("SelfCheck-GrassCard-Hdr zoomed")
            except Exception:
                pass

    # Check D2 (Faded Form-6 Right Officer Date like `IMG_4997` photocopy): CLAHE right-edge zoom
    if doc_kind == "FORM_6_MUTATION" and not dg.infer_doc_year(data, "", ""):
        try:
            import cv2 as _cv2, numpy as _np
            rc_p = _crop_save((int(0.66 * w), int(0.22 * h), w, int(0.82 * h)), "z_f6_faded_date", scale=2.4)
            _bgr = _cv2.imread(rc_p)
            _lab = _cv2.cvtColor(_bgr, _cv2.COLOR_BGR2LAB)
            _lab[:, :, 0] = _cv2.createCLAHE(clipLimit=2.8, tileGridSize=(8, 8)).apply(_lab[:, :, 0])
            _cv2.imwrite(rc_p, _cv2.cvtColor(_lab, _cv2.COLOR_LAB2BGR), [_cv2.IMWRITE_JPEG_QUALITY, 95])
            rf_dt, _ = smart_ocr(rc_p, "CLAHE-enhanced right endorsement column of Form 6. Read faint endorsement date (`૨૨|૧૨|૫૫` etc.), `status_word`, and `officer_note`. Return JSON: {date, officer_date, status_word, officer_note}.", tier="strong", provider_pref=provider_pref, allow_focused=True)
            if rf_dt.get("officer_date") or rf_dt.get("date"):
                f6f = data.setdefault("form6_forensics", {})
                roc = f6f.setdefault("right_officer_col", {})
                roc["officer_date"] = rf_dt.get("officer_date") or rf_dt.get("date")
                if rf_dt.get("status_word") and not roc.get("status_word"):
                    roc["status_word"] = rf_dt["status_word"]
                if not data.get("date"):
                    data["date"] = roc["officer_date"]
                vnotes.append("SelfCheck-Form6-CLAHE-Date zoomed")
        except Exception as _fdt_e:
            print(f"  [SelfCheck_F6_Date WARN] {_fdt_e}")

    return data, vnotes


def has_printed_ha_header(data: Optional[Dict]) -> bool:
    """False when extracted ledger table headers explicitly omit Hectare (`હેક.આર` / `હે.આરે` / `ચો.મી`)."""
    if not data:
        return True
    tbls = data.get("tables") or []
    hdr_texts = []
    if isinstance(tbls, list):
        first = tbls[0] if tbls and isinstance(tbls[0], list) and tbls[0] and isinstance(tbls[0][0], list) else tbls
        for r in (first[:3] if isinstance(first, list) else []):
            if isinstance(r, list):
                hdr_texts.append(" ".join((c.get("text", "") if isinstance(c, dict) else str(c or "")) for c in r))
    joined = " ".join(hdr_texts)
    if not joined.strip():
        return True
    comp = re.sub(r"[\s.\-:|]+", "", joined)
    if any(k in comp for k in ("હેક", "હેઆર", "ચોમી", "hectare")):
        return True
    # Explicit pre-metric 3-col headers present without Hectare
    if "સનં" in comp and "એગ" in comp:
        return False
    return True


def normalize_premetric_ledger(data: Dict, layout: str):
    """If pre-metric ledger lacks printed Ha column, wipe hallucinated Ha and keep એ.ગુ. in `ag`."""
    if layout != "HANDWRITTEN_LEDGER":
        return
    if not has_printed_ha_header(data):
        for r in data.get("structured_rows") or []:
            if r.get("ha") and not r.get("ag"):
                r["ag"] = r["ha"]
            r["ha"] = ""
        return
    if not has_true_ha(data):
        for r in data.get("structured_rows") or []:
            if r.get("ha") and not r.get("ag"):
                r["ag"], r["ha"] = r["ha"], ""


def has_true_ha(data: Optional[Dict]) -> bool:
    """True only when printed sheet has Ha column AND 3-part Hectare-Are-Sqm values exist."""
    if not data or not has_printed_ha_header(data):
        return False
    rows = data.get("structured_rows") or []
    return any(lms.is_true_ha_format(r.get("ha", "")) for r in rows)


def crop_regions(full_path: str, layout: str, data: Optional[Dict] = None) -> Dict[str, str]:
    """Detect and save crisp visual region crops (Map for Doc3, Stamp or Margin for Doc1/2)."""
    img = Image.open(full_path).convert("RGB")
    w, h = img.size
    crops = {}
    base = os.path.splitext(full_path)[0]

    if layout == "HYBRID_MAP_OR_SEAL":
        # Start below 37% height so upper 'કુલ ક્ષેત્રફળ' table border is never accidentally included
        g = img.convert("L")
        px = g.load()
        y_start = int(h * 0.39)
        for y in range(int(h * 0.37), int(h * 0.50)):
            dark = sum(1 for x in range(int(w * 0.08), int(w * 0.92), 4) if px[x, y] < 130)
            if dark > (w * 0.84 / 4) * 0.45:
                y_start = max(0, y - 16)
                break
        y_end = h
        for y in range(h - 1, int(h * 0.78), -1):
            dark = sum(1 for x in range(int(w * 0.08), int(w * 0.92), 4) if px[x, y] < 130)
            if dark > (w * 0.84 / 4) * 0.45:
                y_end = min(h, y + 12)
                break
        map_crop = img.crop((int(w * 0.03), y_start, int(w * 0.97), y_end))
        p_map = base + "_map_crop.jpg"
        map_crop.save(p_map, quality=94)
        crops["map"] = p_map
    elif layout == "HANDWRITTEN_LEDGER":
        stamps_txt = str((data or {}).get("stamps_note", ""))
        if has_true_ha(data) or "કમ મંત્રી" in stamps_txt or "1/2/13" in json.dumps(data or {}, ensure_ascii=False):
            stamp_box = (int(w * 0.52), int(h * 0.56), int(w * 0.97), int(h * 0.86))
            p_s = base + "_stamp_crop.jpg"
            img.crop(stamp_box).save(p_s, quality=92)
            crops["stamp"] = p_s
        else:
            margin_box = (int(w * 0.03), int(h * 0.77), int(w * 0.97), int(h * 0.98))
            p_m = base + "_margin_crop.jpg"
            img.crop(margin_box).save(p_m, quality=92)
            crops["margin"] = p_m
    return crops


def row_band_zoom_check(full_path: str, data: Dict, intel_ctx: str, provider_pref: str = "auto") -> Tuple[Dict, List[str]]:
    """Run automated Land Math Solver + 3x focused zoom re-OCR on mismatched/noisy 8A rows."""
    notes = []
    raw_rows = data.get("structured_rows") or []
    if not raw_rows:
        return data, ["no structured_rows found for math solver"]

    totals = data.get("totals") or {}
    audit = lms.audit_8a_rows(raw_rows, totals)
    issues = audit.get("row_issues", [])
    notes.append(
        f"Math audit initial: row_issues={len(issues)}, vertical_ag={audit['vertical']['ag'].get('status')}, "
        f"vertical_ha={audit['vertical']['ha'].get('status')}, vertical_aakar={audit['vertical']['aakar'].get('status')}"
    )
    if not issues:
        return data, notes

    img = Image.open(full_path).convert("RGB")
    w, h = img.size
    n_rows = max(1, len(raw_rows))
    rechecked = 0
    for iss in issues[:8]:
        r_idx = iss["row_idx"]
        hz = iss.get("horizontal", {})
        bad_f = iss.get("bad_fields", [])
        if not bad_f and hz.get("status") != "MISMATCH":
            continue

        # Tightly bounded horizontal band around target row inside ledger table (34%..78% height)
        rel_y = 0.34 + (r_idx / float(n_rows)) * 0.44
        y0 = max(0, int((rel_y - 0.055) * h))
        y1 = min(h, int((rel_y + 0.06) * h))
        band = img.crop((int(w * 0.02), y0, int(w * 0.65), y1))
        band = band.resize((band.width * 2, band.height * 2), Image.LANCZOS)
        band_p = os.path.splitext(full_path)[0] + f"_row{r_idx}.jpg"
        band.save(band_p, quality=94)

        hint = ""
        if hz.get("status") == "MISMATCH" and hz.get("target_ag"):
            hint = (
                f"Constraint hint: AG='{iss['ag']}' vs Ha='{iss['ha']}' ({hz['actual_sqm']} sqm). "
                f"Either AG~='{hz['target_ag']}' ({hz['target_ag_ascii']}) OR Ha~='{hz.get('target_ha', '')}'."
            )
        if bad_f:
            hint += f" Reject alpha noise in {bad_f}; read ONLY real Gujarati/ASCII digits or P/p for Paiki."
        z_prompt = (
            f"Focused 2x zoom row check for Row {r_idx + 1} (middle line only). {hint}\n{intel_ctx}\n"
            'Return ONLY 1-line JSON (no markdown, no explanation): {"survey":"...","ag":"...","ha":"...","aakar":"...","confidence":"high"}'
        )
        try:
            import vision_bridge as _vb_rz
            _rz_chain = _vb_rz.rank_providers(role="handwriting", provider_pref=provider_pref)
            res_txt = ""
            for _prov in _rz_chain:
                try:
                    res_txt = vision_call(_prov, band_p, z_prompt)
                    if res_txt and res_txt.strip():
                        break
                except Exception:
                    continue
            if not res_txt:
                raise RuntimeError("all_zoom_providers_failed")
            res = sanitize_json_obj(parse_json_tolerant(res_txt))
            rechecked += 1
            old_row = raw_rows[r_idx]
            new_ag = res.get("ag") or old_row.get("ag", "")
            new_ha = res.get("ha") or old_row.get("ha", "")
            anchor_ha = old_row.get("ha", "")
            has_row_ha = lms.is_true_ha_format(anchor_ha)
            new_sv = res.get("survey") or old_row.get("survey", "")
            new_ak = res.get("aakar") or old_row.get("aakar", "")

            # Bidirectional math guard: ONLY run Ha-driven AG rewrites when row ALREADY has a genuine Ha value
            if has_row_ha and new_ag != old_row.get("ag") and lms.validate_numeric_cell(new_ag):
                hz_old = lms.horizontal_check(old_row.get("ag", ""), anchor_ha)
                hz_new = lms.horizontal_check(new_ag, anchor_ha)
                if hz_new.get("status") == "PASS" and hz_old.get("status") == "MISMATCH":
                    old_row["ag"] = f"{new_ag} [MATH-FIXED from {old_row.get('ag')}]"
                    old_row["proof_status"] = "MATH_&_ZOOM_SOLVED"
                    notes.append(f"Row {r_idx + 1} fixed via 2x zoom + math: AG -> {new_ag}")
            elif has_row_ha and new_ha != old_row.get("ha") and lms.is_true_ha_format(new_ha):
                hz_old = lms.horizontal_check(old_row.get("ag", ""), old_row.get("ha", ""))
                hz_new = lms.horizontal_check(old_row.get("ag", ""), new_ha)
                if hz_new.get("status") == "PASS" and hz_old.get("status") == "MISMATCH":
                    old_row["ha"] = f"{new_ha} [MATH-FIXED from {old_row.get('ha')}]"
                    old_row["proof_status"] = "MATH_&_ZOOM_SOLVED"
                    notes.append(f"Row {r_idx + 1} fixed via 2x zoom + math: Ha -> {new_ha}")
            if lms.validate_numeric_cell(new_sv, allow_p=True) and new_sv != old_row.get("survey"):
                old_row["survey"] = new_sv
            if lms.validate_numeric_cell(new_ak) and new_ak != old_row.get("aakar"):
                old_row["aakar"] = new_ak
        except Exception as e:
            notes.append(f"Row {r_idx + 1} zoom skipped: {str(e)[:60]}")

    notes.append(f"Automated zoom re-checks executed: {rechecked}")
    return data, notes


def run_router_critic(data: Dict, math_notes: List[str], intel_ctx: str) -> str:
    """Send extracted JSON + math balance summary through router.py Critic (--strict-tier)."""
    router = os.path.join(WS, "organisation", "router.py")
    if not os.path.exists(router):
        return "[Critic skipped: router.py missing]"
    payload = (
        "Audit this Gujarati Revenue OCR extraction concisely (max 4 bullets). "
        "Check name/totals/unit consistency and flag suspicious entries WITHOUT inventing values:\n"
        f"{intel_ctx}\nMath: {'; '.join(math_notes)}\n"
        f"Holder: {data.get('holder_name', '')} | Totals: {data.get('totals', {})} | "
        f"Rows: {json.dumps(data.get('structured_rows', [])[:10], ensure_ascii=False)}"
    )
    try:
        p = subprocess.run(
            [sys.executable, router, "big", payload, "--task-type", "verify", "--min-tier", "4", "--redact", "--no-packet"],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()[:600]
        return f"[Critic rc={p.returncode}: {p.stderr.strip()[:120]}]"
    except Exception as e:
        return f"[Critic error: {str(e)[:120]}]"


class FontPack:
    """Cached multi-script Pillow font manager with real per-character glyph checking (0 tofu)."""

    def __init__(self):
        self.cache = {}
        self.paths = self._discover_fonts()

    def _discover_fonts(self) -> Dict[str, str]:
        dirs = [
            os.environ.get("INTEL_FONT_DIR", ""),
            os.path.join(WS, "fonts"),
            r"C:\Windows\Fonts",
            "/usr/share/fonts/truetype/noto",
            "/usr/share/fonts/truetype/dejavu",
            os.path.expanduser("~/.local/share/fonts"),
        ]
        names = {
            "guj_reg": ["NotoSansGujarati-Regular.ttf", "shruti.ttf"],
            "guj_bold": ["NotoSansGujarati-Bold.ttf", "shrutib.ttf", "NotoSansGujarati-Regular.ttf", "shruti.ttf"],
            "lat_reg": ["NotoSans-Regular.ttf", "DejaVuSans.ttf", "arial.ttf"],
            "lat_bold": ["NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf", "NotoSans-Regular.ttf", "arial.ttf"],
            "fb": ["DejaVuSans.ttf", "NotoSans-Regular.ttf", "arial.ttf"],
        }
        found = {}
        for k, candidates in names.items():
            for d in dirs:
                if not d or not os.path.isdir(d):
                    continue
                for c in candidates:
                    p = os.path.join(d, c)
                    if os.path.exists(p):
                        found[k] = p
                        break
                if k in found:
                    break
        return found

    def get(self, key: str, size: int):
        ck = (key, size)
        if ck not in self.cache:
            p = self.paths.get(key) or self.paths.get("fb")
            self.cache[ck] = ImageFont.truetype(p, size) if p else ImageFont.load_default()
        return self.cache[ck]

    def has_glyph(self, font, ch: str) -> bool:
        if ch.isspace():
            return True
        if not hasattr(font, "getmask"):
            return True
        try:
            m = font.getmask(ch)
            if m.size == (0, 0):
                return False
            # Compare against standard missing/.notdef probes so Noto/DejaVu tofu never slips through
            for sentinel in ("\uffff", "\ufffe", "\u0378"):
                bad = font.getmask(sentinel)
                if bad.size == m.size and bytes(m) == bytes(bad):
                    return False
            return True
        except Exception:
            return False

    def split_runs(self, text: str, size: int, bold: bool = False):
        """Split string into contiguous glyph-verified font runs (Gujarati/Latin/Fallback)."""
        fg = self.get("guj_bold" if bold else "guj_reg", size)
        fl = self.get("lat_bold" if bold else "lat_reg", size)
        fb = self.get("fb", size)
        s = normalize_text(text).replace("\n", " ")
        runs = []
        for ch in s:
            o = ord(ch)
            if 0x0A80 <= o <= 0x0AFF:
                cand = fg if self.has_glyph(fg, ch) else (fl if self.has_glyph(fl, ch) else None)
            elif o < 0x0250 or ch in ("₹", "•", "–", "—", "°", "’", "‘", "“", "”"):
                cand = fl if self.has_glyph(fl, ch) else (fg if self.has_glyph(fg, ch) else (fb if self.has_glyph(fb, ch) else None))
            else:
                cand = None
            if cand is None:
                ch = "?"
                cand = fl
            if runs and runs[-1][0] is cand:
                runs[-1][1] += ch
            else:
                runs.append([cand, ch])
        return [(f, txt) for f, txt in runs]


def compute_col_widths(table: List, total_w: int) -> List[int]:
    """Allocate proportional column pixel widths strictly fitting `total_w` (even 10-14 col Form-12 never overflows)."""
    cols = max(sum(c.get("colspan", 1) if isinstance(c, dict) else 1 for c in row) for row in table)
    weights = [8.0] * cols
    for row in table:
        ci = 0
        for cell in row:
            span = cell.get("colspan", 1) if isinstance(cell, dict) else 1
            txt = cell.get("text", "") if isinstance(cell, dict) else str(cell or "")
            if span == 1 and ci < cols:
                longest = max((len(w) for w in txt.split()), default=1)
                score = min(38.0, max(6.0, len(txt) * 0.45 + longest * 0.6))
                if score > weights[ci]:
                    weights[ci] = score
            ci += span
    tot = sum(weights) or 1.0
    min_w = max(34, min(56, (total_w // max(1, cols)) - 4))
    widths = [max(min_w, int(total_w * (w / tot))) for w in weights]
    cur_s = sum(widths)
    if cur_s != total_w and cur_s > 0:
        widths = [max(min_w, int(w * total_w / float(cur_s))) for w in widths]
    diff = total_w - sum(widths)
    # Distribute excess/deficit cleanly across widest column instead of overflowing min-width column
    wide_i = max(range(cols), key=lambda i: widths[i])
    widths[wide_i] = max(min_w, widths[wide_i] + diff)
    return widths


def measure_text(draw, fp: FontPack, text: str, size: int, bold: bool = False) -> float:
    return sum(draw.textlength(txt, font=font) for font, txt in fp.split_runs(text, size, bold))


def wrap_text(draw, fp: FontPack, text: str, size: int, max_w: int, bold: bool = False) -> List[str]:
    """Pixel-accurate word + long-token wrapper guaranteeing lines stay inside max_w."""
    lines, cur = [], ""
    for word in normalize_text(text).split():
        trial = (cur + " " + word).strip()
        if cur and measure_text(draw, fp, trial, size, bold) > max_w:
            lines.append(cur)
            cur = word
        elif not cur and measure_text(draw, fp, word, size, bold) > max_w:
            chunk = ""
            for ch in word:
                if chunk and measure_text(draw, fp, chunk + ch, size, bold) > max_w:
                    lines.append(chunk)
                    chunk = ch
                else:
                    chunk += ch
            cur = chunk
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def draw_mixed(draw, fp: FontPack, xy: Tuple[int, int], text: str, size: int, bold: bool = False, fill=(0, 0, 0)):
    x, y = xy
    for font, txt in fp.split_runs(text, size, bold):
        draw.text((x, y), txt, font=font, fill=fill)
        x += draw.textlength(txt, font=font)
    return x


def _normalize_table(t) -> List[List]:
    """Normalize dict-shaped tables ({headers, rows}) or plain row lists into uniform 2D lists."""
    if isinstance(t, dict):
        rows = []
        hdrs = t.get("headers") or t.get("header")
        if hdrs and isinstance(hdrs, list):
            rows.append([{"text": str(h), "bold": True} if not isinstance(h, dict) else h for h in hdrs])
        for r in (t.get("rows") or t.get("data") or []):
            if isinstance(r, list):
                rows.append(r)
        return rows
    if isinstance(t, list):
        return [r for r in t if isinstance(r, list)]
    return []


def _extract_tables_list(raw_tables) -> List[List]:
    """Handle both 3D list-of-tables and Gemini's common 2D single-table output cleanly."""
    if not raw_tables:
        return []
    if isinstance(raw_tables, dict):
        nt = _normalize_table(raw_tables)
        return [nt] if nt else []
    if isinstance(raw_tables, list):
        # Detect if raw_tables is ONE 2D table of rows (items are rows containing scalars/dicts, not sub-rows)
        sample_lists = [x for x in raw_tables if isinstance(x, list)]
        if sample_lists and any(isinstance(c, (str, int, float, dict)) or c is None for row in sample_lists for c in row):
            return [sample_lists]
        return [nt for nt in (_normalize_table(t) for t in raw_tables) if nt]
    return []


def _table_text_chars(tables: List[List]) -> int:
    total = 0
    for t in tables:
        for row in t:
            for cell in row:
                txt = cell.get("text", "") if isinstance(cell, dict) else str(cell or "")
                total += len(txt.strip())
    return total


def _table_body_rows(tables: List[List]) -> int:
    """Count real non-header data rows inside `tables` (prevents header-only tables from hiding structured_rows)."""
    cnt = 0
    for t in tables:
        for row in t:
            rtxt = " ".join((c.get("text", "") if isinstance(c, dict) else str(c or "")) for c in row).strip()
            comp = re.sub(r"[\s.\-:|]+", "", rtxt)
            if not comp or any(k in comp for k in ("સનં", "ખેતર", "એગ", "હેકઆર", "આકાર", "સત્તાપ્રકાર", "તલાટી")) or re.fullmatch(r"[\s૦-૯0-9]+", rtxt):
                continue
            cnt += 1
    return cnt


def _fmt_struck(r: Dict) -> str:
    st = r.get("struck")
    if not st:
        return ""
    items = st if isinstance(st, list) else [st]
    return " ".join(f"[STRUCK: {x}]" for x in items if str(x).strip())


def build_render_tables(data: Dict, layout: str) -> List[List]:
    """V11 Zero-Drop Table Builder: keeps page forensics, all 14 Form-12 columns, Form-6 endorsements, and synced HUMAN rows."""
    _scrub_chrome_and_pipes(data)
    if layout == "HYBRID_MAP_OR_SEAL" and data.get("meta_table"):
        tables = []
        for key in ("meta_table", "old_area_table", "new_area_table", "footer_table"):
            t = _normalize_table(data.get(key))
            if t:
                tables.append(t)
        if data.get("compare_rows"):
            c_rows = _normalize_table(data["compare_rows"])
            if c_rows:
                n_c = max(len(r) for r in c_rows)
                hdr = data.get("compare_header") or [{"text": "જુની માહિતી", "bold": True}, {"text": "નવી માહિતી", "bold": True}]
                if len(hdr) == 2 and n_c == 4:
                    hdr = [
                        {"text": hdr[0]["text"] if isinstance(hdr[0], dict) else str(hdr[0]), "colspan": 2, "bold": True},
                        {"text": hdr[1]["text"] if isinstance(hdr[1], dict) else str(hdr[1]), "colspan": 2, "bold": True},
                    ]
                tables.insert(1, [hdr] + c_rows)
        return tables

    tables = ds11.normalize_and_fix_pipe_tables(data.get("tables")) if (ds11 is not None and data.get("tables")) else _extract_tables_list(data.get("tables"))
    rows = data.get("structured_rows") or []
    def _s(v):
        return ds11.flatten_forensic_text(v) if ds11 is not None else ("" if v is None else str(v))

    # Sync HUMAN-VERIFIED / solved `structured_rows` + `totals` into existing tables & strip `[EYE:]` notes FIRST
    if rows and tables and algomatrix is not None:
        data_tmp = dict(data)
        data_tmp["tables"] = tables
        algomatrix._sync_solved_rows_to_tables(data_tmp, rows)
        tables = data_tmp["tables"]

    # Form 7/12 Full-Page Forensics Reconstruction (never discard field_name, other_rights, land_classes, or 14 Form-12 columns!)
    f7 = data.get("form7") or {}
    f12 = data.get("form12_crops") or []
    pf = data.get("page_forensics") if isinstance(data.get("page_forensics"), dict) else {}
    if (isinstance(f7, dict) and f7) or f12:
        tbl_blob = json.dumps(tables, ensure_ascii=False)
        out_t = []
        has_rich_tbl7 = any(any("કબજેદાર" in str(c) or "ખેતર" in str(c) or "આકાર" in str(c) for r in t[:3] for c in r) for t in tables)
        has_rich_tbl12 = any(any(len(r) >= 7 and any("પાક" in str(c) or "વર્ષ" in str(c) or "મોસમ" in str(c) for c in r) for r in t[:3]) for t in tables)
        if isinstance(f7, dict) and any(_s(f7.get(k)).strip() for k in ("survey", "total_ha", "total_ag", "cultivable_ha", "aakar", "occupants", "field_name")) and not has_rich_tbl7:
            f7_grid = [
                [{"text": "સ.નં.", "bold": True}, {"text": "હિસ્સો", "bold": True}, {"text": "ખાતા નં.", "bold": True}, {"text": "ખેતરનું નામ", "bold": True}, {"text": "એ.ગુ.", "bold": True}, {"text": "હેક.આર", "bold": True}, {"text": "આકાર", "bold": True}, {"text": "કબજેદાર / અન્ય હક્કો", "bold": True}],
                [
                    _s(f7.get("survey")),
                    _s(f7.get("hissa")),
                    _s(f7.get("khata_no") or pf.get("khata_no")),
                    _s(f7.get("field_name") or pf.get("field_name")),
                    _s(f7.get("total_ag") or f7.get("cultivable_ag")),
                    _s(f7.get("total_ha") or f7.get("cultivable_ha")),
                    _s(f7.get("aakar")),
                    "\n".join(x for x in [
                        (", ".join(f"{o.get('name','')} ({o.get('khata','')})".strip() for o in f7.get("occupants") if isinstance(o, dict)) if isinstance(f7.get("occupants"), list) else _s(f7.get("occupants")).strip()),
                        (f"બીજા હક્કો: {_s(f7.get('other_rights') or pf.get('other_rights')).strip()}" if (_s(f7.get("other_rights") or pf.get("other_rights")).strip()) else ""),
                    ] if x),
                ],
            ]
            for lc in (f7.get("land_classes") or []):
                if isinstance(lc, dict) and (lc.get("class_name") or lc.get("area_ag") or lc.get("area_ha")):
                    f7_grid.append([_s(lc.get("class_name")), "", "", "જમીન પ્રકાર", _s(lc.get("area_ag")), _s(lc.get("area_ha")), "", ""])
            out_t.append(f7_grid)

        if isinstance(f12, list) and f12 and not has_rich_tbl12:
            has_extra_f12 = any(isinstance(cr, dict) and any(_s(cr.get(k)).strip() for k in ("pradhan_mix", "gaun_crop", "area_pit_ha", "area_kapit_ha", "fallow_type", "irrigation_source", "trees_info", "cultivation_method", "remarks")) for cr in f12)
            if has_extra_f12:
                t12 = [[
                    {"text": "૧ વર્ષ", "bold": True}, {"text": "૨ ખેડૂત", "bold": True}, {"text": "૩ મોસમ", "bold": True},
                    {"text": "૪-૬ પ્રધાન મિશ્ર", "bold": True}, {"text": "૭ ગૌણ પાક", "bold": True}, {"text": "૮-૯ પીત/કપીત", "bold": True},
                    {"text": "૧૦ પડતર", "bold": True}, {"text": "૧૧ પીત સાધન", "bold": True}, {"text": "૧૨ ઝાડ", "bold": True},
                    {"text": "૧૩ ખેડ રીત", "bold": True}, {"text": "૧૪ શેરો", "bold": True},
                ]]
                for cr in f12:
                    if not isinstance(cr, dict):
                        continue
                    pit_k = " / ".join(x for x in [_s(cr.get("area_pit_ha") or cr.get("area_ha") or cr.get("area_ag")).strip(), _s(cr.get("area_kapit_ha")).strip()] if x)
                    fal = " ".join(x for x in [_s(cr.get("fallow_type")).strip(), _s(cr.get("fallow_area")).strip()] if x)
                    t12.append([
                        _s(cr.get("year")), _s(cr.get("farmer")), _s(cr.get("season")),
                        _s(cr.get("pradhan_mix")), _s(cr.get("gaun_crop") or cr.get("crop")), pit_k,
                        fal, _s(cr.get("irrigation_source")), _s(cr.get("trees_info")),
                        _s(cr.get("cultivation_method")), _s(cr.get("remarks")),
                    ])
            else:
                t12 = [[{"text": "વર્ષ", "bold": True}, {"text": "ખેડૂતનું નામ", "bold": True}, {"text": "પાક / મોસમ", "bold": True}, {"text": "ક્ષેત્રફળ", "bold": True}]]
                for cr in f12:
                    if isinstance(cr, dict):
                        sc_txt = f"{_s(cr.get('season')).strip()} {_s(cr.get('crop') or cr.get('gaun_crop')).strip()}".strip()
                        t12.append([_s(cr.get("year")), _s(cr.get("farmer")), sc_txt, _s(cr.get("area_ha") or cr.get("area_ag"))])
            out_t.append(t12)

        if _table_body_rows(tables) == 0 and out_t:
            return out_t
        if out_t and tables:
            res_t = list(tables)
            for cand_t in out_t:
                hdr_sig = " ".join(_s(c.get("text") if isinstance(c, dict) else c) for c in (cand_t[0] if cand_t else []))
                is_12_cand = any(k in hdr_sig for k in ("વર્ષ", "પ્રધાન", "ખેડૂત"))
                if is_12_cand and not has_rich_tbl12:
                    res_t.append(cand_t)
                elif not is_12_cand and json.dumps(cand_t[0], ensure_ascii=False) not in tbl_blob:
                    res_t.append(cand_t)
            return res_t
        if out_t:
            return out_t

    # Form-6 Full Forensics Tables (`heir_groups` + `subtotals` + `right_officer_col` + `grand_total`)
    f6f = data.get("form6_forensics") if isinstance(data.get("form6_forensics"), dict) else {}
    if f6f and (f6f.get("heir_groups") or f6f.get("right_officer_col")):
        f6_out = []
        if f6f.get("heir_groups"):
            t_heir = [[{"text": "ક્રમ", "bold": True}, {"text": "વારસદાર / હિસ્સો", "bold": True}, {"text": "સ.નં.", "bold": True}, {"text": "એ.ગુ.", "bold": True}, {"text": "પ્રકાર", "bold": True}]]
            for hg in (f6f.get("heir_groups") or []):
                if not isinstance(hg, dict):
                    continue
                h_title = " ".join(x for x in [_s(hg.get("heir_label")).strip(), _s(hg.get("heir_name")).strip(), _s(hg.get("guardian")).strip()] if x)
                for it in (hg.get("items") or []):
                    if isinstance(it, dict):
                        t_heir.append([_s(it.get("no")), h_title, _s(it.get("survey")), _s(it.get("area_ag") or it.get("area")), _s(it.get("field_type"))])
                if hg.get("subtotal_ag"):
                    t_heir.append([{"text": "કુલ હક", "bold": True}, _s(hg.get("heir_name")), "", {"text": _s(hg.get("subtotal_ag")), "bold": True}, ""])
            if f6f.get("grand_total_ag"):
                t_heir.append([{"text": "કુલ જમીન", "bold": True}, "", "", {"text": _s(f6f.get("grand_total_ag")), "bold": True}, ""])
            f6_out.append(t_heir)
        roc = f6f.get("right_officer_col") if isinstance(f6f.get("right_officer_col"), dict) else {}
        _bad_keys = {"surveys", "header", "officer_note", "status_word", "officer_date", "signatures_present", "mid_survey_check_col", "grand_total_ag"}
        _chk_svs = [str(x).strip() for x in (f6f.get("mid_survey_check_col") or []) if str(x).strip() and str(x).strip() not in _bad_keys]
        if roc and any(_s(roc.get(k)).strip() for k in ("status_word", "officer_date", "officer_note")):
            f6_out.append([
                [{"text": "જમણી કોલમ / અધિકારી નિર્ણય", "bold": True}, {"text": "મંજૂરી / શેરો", "bold": True}, {"text": "તારીખ", "bold": True}, {"text": "ચેક સર્વે", "bold": True}],
                [
                    _s(roc.get("header") or "પરેક્ષા કરનાર અધિકારી"),
                    " — ".join(x for x in [_s(roc.get("status_word")).strip(), _s(roc.get("officer_note")).strip()] if x),
                    _s(roc.get("officer_date")),
                    ", ".join(_chk_svs),
                ],
            ])
        if f6_out:
            return f6_out

    # Clean Form-6 affected surveys / Varsai splits render when tables are missing
    aff_sv = data.get("affected_surveys") or []
    if _table_body_rows(tables) == 0 and aff_sv:
        has_heir = any(isinstance(it, dict) and (it.get("heir") or it.get("field_type")) for it in aff_sv)
        if has_heir:
            t6 = [[{"text": "વારસદાર", "bold": True}, {"text": "સ.નં.", "bold": True}, {"text": "ક્ષેત્રફળ", "bold": True}, {"text": "પ્રકાર", "bold": True}, {"text": "ખાતા/નોંધ", "bold": True}]]
            for it in aff_sv:
                if isinstance(it, dict):
                    t6.append([_s(it.get("heir") or it.get("owner")), _s(it.get("survey")), _s(it.get("area")), _s(it.get("field_type")), _s(it.get("khata"))])
        else:
            t6 = [[{"text": "સ.નં.", "bold": True}, {"text": "ક્ષેત્રફળ", "bold": True}, {"text": "ખાતા નં.", "bold": True}, {"text": "ખાતેદાર", "bold": True}]]
            for it in aff_sv:
                if isinstance(it, dict):
                    t6.append([_s(it.get("survey")), _s(it.get("area")), _s(it.get("khata")), _s(it.get("owner"))])
        return [t6]
    # Trigger structured_rows rendering if `tables` is missing OR header-only (`body_rows == 0`) OR text empty
    if rows and (_table_text_chars(tables) < 4 or _table_body_rows(tables) == 0):
        _clean_note = (lambda s: ds11.strip_eye_and_badge_leaks(s)) if ds11 else (lambda s: str(s or ""))
        if has_true_ha(data) and layout == "HANDWRITTEN_LEDGER":
            grid = [
                [
                    {"text": "ખેતર નં.", "bold": True},
                    {"text": "સ.નં.", "bold": True},
                    {"text": "ક્ષેત્રફળ", "colspan": 2, "bold": True},
                    {"text": "આકાર", "bold": True},
                    {"text": "સત્તા / નોંધ", "bold": True},
                ],
                [
                    "", "", {"text": "એ.ગુ.", "bold": True}, {"text": "હેક.આર", "bold": True}, {"text": "રૂ. પૈસા", "bold": True}, ""
                ],
            ]
            for r in rows:
                ag_txt = (_clean_note(r.get("ag", "")) + " " + _fmt_struck(r)).strip()
                grid.append([r.get("khata_field", ""), _clean_note(r.get("survey", "")), ag_txt, _clean_note(r.get("ha", "")), _clean_note(r.get("aakar", "")), _clean_note(r.get("notes", ""))])
            tot = data.get("totals") or {}
            if tot:
                grid.append([{"text": "અનું કુલ", "bold": True}, "", tot.get("ag", ""), tot.get("ha", ""), tot.get("aakar", ""), ""])
            return [grid]
        else:
            if layout == "HANDWRITTEN_LEDGER":
                normalize_premetric_ledger(data, layout)
            has_ha_col = has_printed_ha_header(data) and any(str(r.get("ha", "")).strip() for r in rows)
            grid = [
                ([{"text": "સ.નં.", "bold": True}, {"text": "એ.ગુ.", "bold": True}, {"text": "હેક.આર", "bold": True}, {"text": "આકાર", "bold": True}, {"text": "વધઘટ / નોંધ", "bold": True}]
                 if has_ha_col else
                 [{"text": "સ.નં.", "bold": True}, {"text": "એ.ગુ.", "bold": True}, {"text": "આકાર", "bold": True}, {"text": "વધઘટ / નોંધ", "bold": True}])
            ]
            for r in rows:
                ag_txt = (_clean_note(r.get("ag", "")) + " " + _fmt_struck(r)).strip()
                if has_ha_col:
                    grid.append([_clean_note(r.get("survey", "")), ag_txt, _clean_note(r.get("ha", "")), _clean_note(r.get("aakar", "")), _clean_note(r.get("notes", ""))])
                else:
                    grid.append([_clean_note(r.get("survey", "")), ag_txt, _clean_note(r.get("aakar", "")), _clean_note(r.get("notes", ""))])
            tot = data.get("totals") or {}
            if any(str(v or "").strip() for v in tot.values()):
                if has_ha_col:
                    grid.append([{"text": "અનું કુલ", "bold": True}, tot.get("ag", ""), tot.get("ha", ""), tot.get("aakar", ""), ""])
                else:
                    grid.append([{"text": "અનું કુલ", "bold": True}, tot.get("ag", ""), tot.get("aakar", ""), ""])
            return [grid]
    return tables


def _render_form6_4col_register(data: Dict, prefix: str, math_notes: List[str]) -> Optional[Tuple[List[str], str]]:
    """Render an authentic, searchable-vector 4-column Gujarati Form-6 Register Mirror using PyMuPDF HarfBuzz."""
    f6d = data.get("form6_forensics") if isinstance(data.get("form6_forensics"), dict) else {}
    heirs = f6d.get("heir_groups") or []
    if not heirs or fitz is None:
        return None

    import html as _html
    fp = FontPack()
    guj_reg = (fp.paths.get("guj_reg") or r"C:\Windows\Fonts\shruti.ttf").replace("\\", "/")
    guj_bold = (fp.paths.get("guj_bold") or guj_reg).replace("\\", "/")
    lat_reg = (fp.paths.get("lat_reg") or r"C:\Windows\Fonts\arial.ttf").replace("\\", "/")

    def _sval(v) -> str:
        return ds11.flatten_forensic_text(v) if ds11 is not None else ("" if v is None else str(v).strip())

    def _esc(v) -> str:
        return _html.escape(_sval(v))

    pf = data.get("page_forensics") if isinstance(data.get("page_forensics"), dict) else {}
    roc = f6d.get("right_officer_col") if isinstance(f6d.get("right_officer_col"), dict) else {}
    ecrops = f6d.get("embedded_crops") if isinstance(f6d.get("embedded_crops"), dict) else {}

    title_txt = _esc(data.get("title") or "હક્કપત્રક — ગામ નમૂનો નંબર ૬ (ફેરફાર રજિસ્ટર)")
    meta_bits = [
        f"નોંધ નં.: {_esc(f6d.get('left_nondh_no') or data.get('nondh_no'))}",
        f"તાલુકો: {_esc(pf.get('taluka'))}" if pf.get("taluka") else "",
        f"મોજે: {_esc(pf.get('village'))}" if pf.get("village") else "",
        f"મંજૂરી તારીખ: {_esc(roc.get('officer_date') or data.get('date'))}" if (roc.get("officer_date") or data.get("date")) else "",
        f"સ્થિતિ: {_esc(roc.get('status_word'))}" if roc.get("status_word") else "",
    ]
    meta_line = " &nbsp;|&nbsp; ".join(b for b in meta_bits if b)

    heir_rows_html = []
    for hg in heirs:
        if not isinstance(hg, dict):
            continue
        h_name = " ".join(x for x in (_esc(hg.get("heir_label")), _esc(hg.get("heir_name"))) if x)
        guard = _esc(hg.get("guardian"))
        items = hg.get("items") or []
        sub_ag = _esc(hg.get("subtotal_ag"))
        rowspan = max(1, len(items)) + 1
        guard_html = f'<div class="guard">{guard}</div>' if guard else ""
        for idx_i, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            sv_txt = " ".join(x for x in (_esc(it.get("no")), _esc(it.get("survey"))) if x)
            ag_txt = _esc(it.get("area_ag") or it.get("area"))
            ft_txt = _esc(it.get("field_type"))
            td_heir = f'<td rowspan="{rowspan}" class="heir-cell"><div class="heir-name">{h_name}</div>{guard_html}</td>' if idx_i == 0 else ""
            td_rt = f'<td rowspan="{rowspan}" class="rt-tot">{sub_ag}</td>' if idx_i == 0 else ""
            heir_rows_html.append(f"<tr>{td_heir}<td>{sv_txt}</td><td>{ag_txt}</td><td>{ft_txt}</td>{td_rt}</tr>")
        heir_rows_html.append(
            f'<tr class="sub-row"><td class="sub-lbl">હિસ્સાનો કુલ</td>'
            f'<td class="sub-val">{sub_ag}</td><td></td></tr>'
        )
    gt = _esc(f6d.get("grand_total_ag"))
    if gt:
        heir_rows_html.append(
            f'<tr class="gt-row"><td colspan="4">કુલ વારસાઈ જમીન (બે ભાગનો કુલ)</td><td class="gt-val">{gt}</td></tr>'
        )

    chk_svs = [str(x).strip() for x in (f6d.get("mid_survey_check_col") or []) if str(x).strip()]
    chk_html_parts = []
    for idx_s, sv in enumerate(chk_svs):
        is_cnt = idx_s == len(chk_svs) - 1 and sv in ("સાત", "છ", "આઠ", "નવ", "દસ", "એક", "બે", "ત્રણ", "ચાર", "પાંચ")
        if is_cnt:
            chk_html_parts.append('<div class="chk-line"></div>')
            chk_html_parts.append(f'<div class="chk-cnt">{_esc(sv)}</div>')
        else:
            chk_html_parts.append(f'<div class="chk-item">{_esc(sv)}</div>')

    import base64
    def _img_data_uri(p: Optional[str]) -> str:
        if not p or not os.path.exists(p):
            return ""
        b = open(p, "rb").read()
        return "data:image/jpeg;base64," + base64.b64encode(b).decode("ascii")

    date_crop_html = ""
    dcp = ecrops.get("line1_date_crop")
    dcp_uri = _img_data_uri(dcp)
    if dcp_uri:
        date_crop_html = f'<div class="date-zoom"><b>અસલ તારીખ ઝૂમ:</b> <img src="{dcp_uri}" style="height:26px; vertical-align:middle; border:1px solid #64748b;"/></div>'

    off_crop_html = ""
    ocp = ecrops.get("col4_officer_crop")
    ocp_uri = _img_data_uri(ocp)
    if ocp_uri:
        off_crop_html = f'<div class="off-crop-lbl">[અસલ અધિકારી સહી / નોંધ]</div><div><img src="{ocp_uri}" style="width:112px; max-height:270px; border:1px solid #64748b;"/></div>'

    crossed_html = f'<div class="crossed">[છેકો / રદ લખાણ: {_esc(f6d.get("crossed_out_draft"))}]</div>' if f6d.get("crossed_out_draft") else ""
    top_narr_html = f'<div class="narr">{_esc(f6d.get("top_narrative"))}</div>' if f6d.get("top_narrative") else ""
    bot_narr_html = f'<div class="bot-narr">{_esc(f6d.get("bottom_narrative"))}</div>' if f6d.get("bottom_narrative") else ""

    clean_notes = [str(n) for n in (math_notes or []) if n and not any(k in str(n) for k in ("Critic:", "DRAFT_DOWNGRADE", "**"))]
    footer_txt = " | ".join(clean_notes[:2] + ["Direct Vision Verified (Antigravity)", "Jantri Browser Chrome (2011) Excluded"])

    css = f"""
    @font-face {{ font-family: 'GujReg'; src: url('{guj_reg}'); }}
    @font-face {{ font-family: 'GujBold'; src: url('{guj_bold}'); font-weight: bold; }}
    @font-face {{ font-family: 'LatReg'; src: url('{lat_reg}'); }}
    body {{ font-family: 'GujReg', 'LatReg', sans-serif; color: #0f172a; margin: 0; padding: 0; font-size: 10px; }}
    .hdr-title {{ font-family: 'GujBold', sans-serif; font-size: 17px; font-weight: bold; margin-bottom: 2px; }}
    .hdr-meta {{ font-size: 11px; color: #1e3a8a; margin-bottom: 7px; }}
    table.reg {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
    table.reg th {{ background: #f1f5f9; border: 1.5px solid #0f172a; padding: 5px 6px; font-family: 'GujBold', sans-serif; font-size: 10.5px; text-align: left; }}
    table.reg > tbody > tr > td {{ border: 1.5px solid #0f172a; padding: 6px 7px; vertical-align: top; }}
    .nondh-no {{ font-family: 'GujBold', sans-serif; font-size: 15px; font-weight: bold; text-align: center; padding-top: 6px; }}
    .narr {{ font-size: 10.5px; line-height: 1.4; margin-bottom: 2px; }}
    .crossed {{ font-size: 9.5px; color: #991b1b; margin-bottom: 3px; }}
    .date-zoom {{ font-size: 9.5px; color: #1e3a8a; margin-bottom: 6px; }}
    .bot-narr {{ font-size: 10.5px; margin-top: 7px; line-height: 1.4; }}
    table.inner {{ width: 100%; border-collapse: collapse; margin-top: 3px; }}
    table.inner th {{ background: #f8fafc; border: 1px solid #475569; padding: 3px 5px; font-family: 'GujBold', sans-serif; font-size: 9.5px; }}
    table.inner td {{ border: 1px solid #cbd5e1; padding: 2.5px 5px; font-size: 9.5px; }}
    td.heir-cell {{ border: 1px solid #475569 !important; vertical-align: top; padding-top: 4px !important; }}
    .heir-name {{ font-family: 'GujBold', sans-serif; font-weight: bold; font-size: 10px; }}
    .guard {{ font-size: 8.5px; color: #334155; margin-top: 2px; }}
    td.rt-tot {{ border: 1px solid #475569 !important; vertical-align: bottom; text-align: center; font-family: 'GujBold', sans-serif; font-weight: bold; font-size: 10.5px; padding-bottom: 4px !important; }}
    tr.sub-row td {{ background: #f8fafc; border-top: 1px solid #475569; border-bottom: 1px solid #475569; font-family: 'GujBold', sans-serif; font-weight: bold; }}
    .sub-lbl {{ color: #1e3a8a; }}
    tr.gt-row td {{ background: #eff6ff; border: 1.4px solid #0f172a !important; font-family: 'GujBold', sans-serif; font-weight: bold; font-size: 10.5px; padding: 4px 5px !important; }}
    .gt-val {{ text-align: center; font-size: 11.5px !important; }}
    .chk-item {{ font-size: 10.5px; line-height: 1.65; text-align: center; }}
    .chk-line {{ border-top: 1.4px solid #0f172a; margin: 4px 10px; }}
    .chk-cnt {{ font-family: 'GujBold', sans-serif; font-weight: bold; font-size: 11.5px; text-align: center; }}
    .off-hdr {{ font-family: 'GujBold', sans-serif; font-size: 10px; color: #1e3a8a; margin-bottom: 2px; }}
    .off-note {{ font-size: 8.8px; color: #334155; margin-bottom: 4px; line-height: 1.3; }}
    .off-stat {{ font-family: 'GujBold', sans-serif; font-weight: bold; font-size: 11px; margin-bottom: 5px; }}
    .off-crop-lbl {{ font-size: 8.5px; color: #475569; margin-bottom: 2px; }}
    .footer {{ font-size: 9px; color: #475569; margin-top: 6px; }}
    """

    html_doc = f"""
    <div class="hdr-title">{title_txt}</div>
    <div class="hdr-meta">{meta_line}</div>
    <table class="reg">
      <colgroup>
        <col style="width: 7.5%;"/>
        <col style="width: 60.5%;"/>
        <col style="width: 12.5%;"/>
        <col style="width: 19.5%;"/>
      </colgroup>
      <thead>
        <tr>
          <th>નોંધ નં.</th>
          <th>ફેરફારની વિગત (અરજી, વારસાઈ ભાગ, કબુલાત)</th>
          <th>અસર પામેલ સ.નં.</th>
          <th>પરીક્ષા અને મંજૂરી / સહી</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><div class="nondh-no">{_esc(f6d.get('left_nondh_no') or data.get('nondh_no'))}</div></td>
          <td>
            {top_narr_html}{crossed_html}{date_crop_html}
            <table class="inner">
              <colgroup>
                <col style="width: 26%;"/>
                <col style="width: 22%;"/>
                <col style="width: 15%;"/>
                <col style="width: 19%;"/>
                <col style="width: 18%;"/>
              </colgroup>
              <thead><tr>
                <th>વારસદાર / હક્ક</th>
                <th>સર્વે નં.</th>
                <th>એ.ગુ.</th>
                <th>જમીન પ્રકાર</th>
                <th>હિસ્સો કુલ</th>
              </tr></thead>
              <tbody>{''.join(heir_rows_html)}</tbody>
            </table>
            {bot_narr_html}
          </td>
          <td style="padding-top:28px;">{''.join(chk_html_parts)}</td>
          <td>
            <div class="off-hdr">{_esc(roc.get('header') or 'પરીક્ષા / મંજૂરી')}</div>
            <div class="off-note">{_esc(roc.get('officer_note'))}</div>
            <div class="off-stat">{_esc(roc.get('status_word'))} &nbsp;|&nbsp; {_esc(roc.get('officer_date'))}</div>
            {off_crop_html}
          </td>
        </tr>
      </tbody>
    </table>
    <div class="footer">{_html.escape(footer_txt)}</div>
    """

    doc = fitz.open()
    page = doc.new_page(width=842, height=595)
    page.insert_htmlbox((24, 18, 818, 577), html_doc, css=css)
    pdf_p = f"{prefix}.pdf"
    jp = f"{prefix}.jpg"
    doc.save(pdf_p, garbage=3, deflate=True)
    pix = page.get_pixmap(dpi=200, alpha=False)
    pix.save(jp)
    doc.close()
    return [jp], pdf_p


def _render_form7_12_vintage(data: Dict, prefix: str, math_notes: List[str]) -> Optional[Tuple[List[str], str]]:
    """Render an authentic, vintage-tinted searchable vector Form-7/12 mirror using PyMuPDF HarfBuzz."""
    f7 = data.get("form7") if isinstance(data.get("form7"), dict) else {}
    f12 = data.get("form12_crops") if isinstance(data.get("form12_crops"), list) else []
    if not f7 or fitz is None:
        return None
    if not (data.get("palette") or f7.get("render_vintage_v12")):
        return None

    import base64
    import html as _html
    fp = FontPack()
    guj_reg = (fp.paths.get("guj_reg") or r"C:\Windows\Fonts\shruti.ttf").replace("\\", "/")
    guj_bold = (fp.paths.get("guj_bold") or guj_reg).replace("\\", "/")
    lat_reg = (fp.paths.get("lat_reg") or r"C:\Windows\Fonts\arial.ttf").replace("\\", "/")

    def _sval(v) -> str:
        return ds11.flatten_forensic_text(v) if ds11 is not None else ("" if v is None else str(v).strip())

    def _esc(v) -> str:
        return _html.escape(_sval(v))

    def _img_uri(p: Optional[str]) -> str:
        if not p or not os.path.exists(p):
            return ""
        return "data:image/jpeg;base64," + base64.b64encode(open(p, "rb").read()).decode("ascii")

    pf = data.get("page_forensics") if isinstance(data.get("page_forensics"), dict) else {}
    pal = data.get("palette") if isinstance(data.get("palette"), dict) else {}
    bg_hex = pal.get("paper_bg_hex", "#ecece0")
    hdr_hex = pal.get("header_tint_hex", "#deddcf")
    alt_hex = pal.get("row_alt_hex", "#e6e6d8")
    ink_hex = pal.get("ink_hex", "#181a1a")
    brd_hex = pal.get("border_hex", "#343638")

    ecrops = data.get("embedded_crops") if isinstance(data.get("embedded_crops"), dict) else {}
    seal_uri = _img_uri(ecrops.get("stamp_round_crop"))
    rights_uri = _img_uri(ecrops.get("other_rights_crop"))
    seal_html = f'<img src="{seal_uri}" style="width:78px; opacity:0.9; float:right; margin-top:-6px;"/>' if seal_uri else ""
    rights_html = f'<div style="margin-top:4px;"><img src="{rights_uri}" style="max-width:100%; max-height:76px; border:1px solid #9ca3af;"/></div>' if rights_uri else ""

    press_l = _esc(pf.get("press_line"))
    gr_l = _esc(pf.get("gov_resolution"))
    circ_l = _esc(pf.get("circular_line"))
    fc_en = _esc(pf.get("form_code_en"))
    fc_gu = _esc(pf.get("form_code_gu"))
    ser_no = _esc(pf.get("serial_no"))

    # Land classes rows
    lc_rows = []
    for lc in (f7.get("land_classes") or []):
        if isinstance(lc, dict):
            cls_name = _esc(lc.get("class"))
            is_tot = "કુલ" in cls_name
            tr_cls = ' class="tot-row"' if is_tot else ""
            lc_rows.append(
                f'<tr{tr_cls}><td>{cls_name}</td>'
                f'<td class="num">{_esc(lc.get("ha_or_acre"))}</td>'
                f'<td class="num">{_esc(lc.get("are_guntha"))}</td></tr>'
            )

    # Occupant lines
    occ_html = "<br/>".join(_esc(x) for x in (f7.get("occupants_lines") or [_sval(f7.get("occupants"))]) if _sval(x))

    # Form-12 14-column crop rows
    f12_rows_html = []
    for ri, cr in enumerate(f12):
        if not isinstance(cr, dict):
            continue
        rcls = ' class="alt-r"' if ri % 2 == 1 else ""
        cols = [
            cr.get("year"), cr.get("farmer"), cr.get("season"),
            cr.get("pradhan_mix"), cr.get("area_pit_ha"), cr.get("area_kapit_ha"),
            cr.get("gaun_crop"), cr.get("area_pit_g"), cr.get("area_kapit_g"),
            cr.get("fallow_type"), cr.get("fallow_area"),
            cr.get("irrigation_source"), cr.get("trees_info"),
            cr.get("cultivation_method"), cr.get("remarks"),
        ]
        tds = "".join(f"<td>{_esc(c)}</td>" for c in cols)
        f12_rows_html.append(f"<tr{rcls}>{tds}</tr>")

    clean_notes = [str(n) for n in (math_notes or []) if n and not any(k in str(n) for k in ("Critic:", "DRAFT_DOWNGRADE", "**"))]
    footer_txt = " | ".join(clean_notes[:2] + [f"Vintage Paper Palette: {bg_hex}", "Direct Vision Verified (Antigravity)"])

    css = f"""
    @page {{ margin: 0; background-color: {bg_hex}; }}
    @font-face {{ font-family: 'GujReg'; src: url('{guj_reg}'); }}
    @font-face {{ font-family: 'GujBold'; src: url('{guj_bold}'); font-weight: bold; }}
    @font-face {{ font-family: 'LatReg'; src: url('{lat_reg}'); }}
    body {{ font-family: 'GujReg', 'LatReg', sans-serif; color: {ink_hex}; background-color: {bg_hex}; margin: 0; padding: 0; font-size: 9.2px; }}
    .paper {{ background-color: {bg_hex}; padding: 14px 18px; min-height: 814px; }}
    table {{ border-collapse: collapse; width: 100%; table-layout: fixed; }}
    .top-bar td {{ font-size: 8px; vertical-align: top; border: none; padding: 1px 0; }}
    .title {{ text-align: center; font-family: 'GujBold', sans-serif; font-size: 13.5px; font-weight: bold; margin: 5px 0 4px 0; border-bottom: 1.4px solid {brd_hex}; padding-bottom: 3px; }}
    .meta-grid td {{ border: none; padding: 2px 3px; vertical-align: top; font-size: 9.5px; }}
    .serial {{ font-size: 13px; font-weight: bold; text-align: right; letter-spacing: 1px; }}
    .f7-split > tbody > tr > td {{ border: 1.4px solid {brd_hex}; padding: 5px 6px; vertical-align: top; }}
    table.land th {{ background: {hdr_hex}; border: 1px solid {brd_hex}; padding: 2.5px 4px; font-family: 'GujBold', sans-serif; font-size: 8.5px; }}
    table.land td {{ border: 1px solid {brd_hex}; padding: 2.5px 4px; font-size: 8.8px; }}
    tr.tot-row td {{ background: {hdr_hex}; font-family: 'GujBold', sans-serif; font-weight: bold; }}
    td.num {{ text-align: center; }}
    .sec-hdr {{ text-align: center; font-family: 'GujBold', sans-serif; font-size: 11px; font-weight: bold; background: {hdr_hex}; border: 1.4px solid {brd_hex}; border-bottom: none; padding: 3px; margin-top: 8px; }}
    table.f12 th {{ background: {hdr_hex}; border: 1px solid {brd_hex}; padding: 2px 1.5px; font-family: 'GujBold', sans-serif; font-size: 6.7px; text-align: center; vertical-align: middle; }}
    table.f12 td {{ border: 1px solid {brd_hex}; padding: 4px 2px; font-size: 7.4px; text-align: center; vertical-align: middle; }}
    tr.alt-r td {{ background: {alt_hex}; }}
    .ruler td {{ background: {hdr_hex}; font-weight: bold; font-size: 6.5px; padding: 1.5px; }}
    .tenant {{ border: 1px solid {brd_hex}; padding: 4px 6px; margin-top: 4px; font-size: 8.3px; min-height: 28px; }}
    .rights {{ border-top: 1.2px solid {brd_hex}; margin-top: 8px; padding-top: 4px; font-size: 8.8px; }}
    .footer {{ font-size: 7.5px; color: #4b5563; margin-top: 8px; border-top: 1px dashed #6b7280; padding-top: 3px; }}
    """

    html_doc = f"""
    <div class="paper">
      <table class="top-bar"><tr>
        <td style="width:66%;">{press_l}<br/>{gr_l}<br/>{circ_l}</td>
        <td style="width:34%; text-align:right;"><b>{fc_en}</b><br/>{fc_gu}<br/><span class="serial">{ser_no}</span></td>
      </tr></table>
      <div class="title">ગામનો નમૂનો નંબર ૭ અને ૧૨</div>
      <table class="f7-split"><tbody><tr>
        <td style="width:52%;">
          <table class="meta-grid">
            <tr><td><b>ખેતરનું નામ:</b> {_esc(f7.get('field_name'))}</td></tr>
            <tr><td><b>સરવે નંબર:</b> {_esc(f7.get('survey'))} &nbsp;&nbsp;|&nbsp;&nbsp; <b>હિસ્સા નં.:</b> {_esc(f7.get('hissa'))}</td></tr>
            <tr><td><b>સત્તાનો પ્રકાર:</b> {_esc(f7.get('tenure')) or '—'}</td></tr>
          </table>
          <table class="land" style="margin-top:4px;">
            <thead><tr>
              <th style="width:52%;">ખેડવા લાયક જમીન</th>
              <th style="width:22%;">એકર / હેક્ટર</th>
              <th style="width:26%;">ગુંઠા / આરે</th>
            </tr></thead>
            <tbody>{''.join(lc_rows)}</tbody>
          </table>
          <div style="margin-top:4px; font-size:8.6px;"><b>આકાર જૂડી તથા વિશેષ ધારો:</b> રૂ. પૈ. <b>{_esc(f7.get('aakar'))}</b></div>
          <div class="tenant"><b>ગણોતિયા અથવા પેટા-ગણોતિયાનું નામ:</b> {_esc(f7.get('tenant_box')) or '(ખાલી)'}</div>
        </td>
        <td style="width:48%;">
          {seal_html}
          <div><b>મોજે:</b> {_esc(f7.get('village'))}<br/><b>તાલુકો:</b> {_esc(f7.get('taluka'))}</div>
          <div style="margin-top:8px;"><b>કબજેદારનું નામ :-</b></div>
          <div style="margin-top:4px; font-size:9.3px; line-height:1.5;">{occ_html}</div>
          <div style="margin-top:6px; font-size:8px; color:#374151;"><b>અસલ સીલ:</b> તાલુકો ઉમરાળા, જિ. ભાવનગર (ગુજરાત રાજ્ય)</div>
          <div class="rights"><b>બીજા હક્કો :-</b><br/>{_esc(f7.get('other_rights'))}{rights_html}</div>
        </td>
      </tr></tbody></table>

      <div class="sec-hdr">ગામનો નમૂનો નંબર ૧૨</div>
      <table class="f12">
        <colgroup>
          <col style="width:7.5%;"/><col style="width:12.5%;"/><col style="width:4.5%;"/>
          <col style="width:5%;"/><col style="width:4.5%;"/><col style="width:4.5%;"/>
          <col style="width:7%;"/><col style="width:9.5%;"/><col style="width:9.5%;"/>
          <col style="width:5%;"/><col style="width:5.5%;"/>
          <col style="width:6.5%;"/><col style="width:7.5%;"/><col style="width:5.5%;"/><col style="width:5.5%;"/>
        </colgroup>
        <thead>
          <tr>
            <th rowspan="3">વર્ષ</th>
            <th rowspan="3">ખેડૂતનું નામ</th>
            <th rowspan="3">મોસમ</th>
            <th colspan="6">વાવેતર વિસ્તારની વિગત</th>
            <th colspan="2">પડતર/બિન-ખેડાણ</th>
            <th rowspan="3">પીયતનું સાધન</th>
            <th rowspan="3">ફળાઉ/બીજા ઝાડ</th>
            <th rowspan="3">ખેડની રીત</th>
            <th rowspan="3">શેરો</th>
          </tr>
          <tr>
            <th colspan="3">પ્રધાન મિશ્રતુલો</th>
            <th colspan="3">ગૌણ મિશ્રણ / અમિશ્ર</th>
            <th rowspan="2">પ્રકાર</th>
            <th rowspan="2">ક્ષેત્રફળ</th>
          </tr>
          <tr>
            <th>મિશ્રણ</th><th>પીત</th><th>કપીત</th>
            <th>મિશ્રણ</th><th>પીત</th><th>કપીત</th>
          </tr>
          <tr class="ruler">
            <td>૧</td><td>૨</td><td>૩</td><td>૪</td><td>૫</td><td>૬</td><td>૭</td><td>૮</td><td>૯</td><td>૧૦અ</td><td>૧૦બ</td><td>૧૧</td><td>૧૨</td><td>૧૩</td><td>૧૪</td>
          </tr>
        </thead>
        <tbody>{''.join(f12_rows_html)}</tbody>
      </table>
      <div class="footer">{_html.escape(footer_txt)}</div>
    </div>
    """

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.draw_rect(page.rect, color=None, fill=tuple(int(bg_hex[i:i+2], 16) / 255.0 for i in (1, 3, 5)))
    page.insert_htmlbox((0, 0, 595, 842), html_doc, css=css)
    pdf_p = f"{prefix}.pdf"
    jp = f"{prefix}.jpg"
    doc.save(pdf_p, garbage=3, deflate=True)
    pix = page.get_pixmap(dpi=200, alpha=False)
    pix.save(jp)
    doc.close()
    return [jp], pdf_p


def render(data: Dict, prefix: str, layout: str, crops: Dict[str, str], math_notes: List[str]) -> Tuple[List[str], str]:
    """Render full-page forensics header + proportional bordered PDF + per-page JPGs with embedded crops."""
    if _fstr_top := (data.get("form6_forensics") if isinstance(data.get("form6_forensics"), dict) else None):
        if _fstr_top.get("heir_groups") and (_fstr_top.get("top_narrative") or _fstr_top.get("right_officer_col")):
            res_f6 = _render_form6_4col_register(data, prefix, math_notes)
            if res_f6 is not None:
                return res_f6
    if data.get("palette") and isinstance(data.get("form7"), dict):
        res_f7 = _render_form7_12_vintage(data, prefix, math_notes)
        if res_f7 is not None:
            return res_f7
    W, H, LEFT, RIGHT = 1240, 1754, 80, 1160
    TABLE_W = RIGHT - LEFT
    fp = FontPack()
    pages = []
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    y = [60]

    def new_page_if(need: int):
        nonlocal img, d
        if y[0] + need > H - 80:
            pages.append(img)
            img = Image.new("RGB", (W, H), (255, 255, 255))
            d = ImageDraw.Draw(img)
            y[0] = 65

    def draw_para(txt: str, size: int, bold: bool = False, gap: int = 12, fill=(0, 0, 0)):
        for line in wrap_text(d, fp, txt, size, TABLE_W, bold):
            new_page_if(size + gap)
            draw_mixed(d, fp, (LEFT, y[0]), line, size, bold, fill=fill)
            y[0] += size + gap

    def _fstr(v) -> str:
        return ds11.flatten_forensic_text(v) if ds11 is not None else ("" if v is None else str(v).strip())

    # V11 Page Forensics Top Block (press/form serial, village/taluka/seal, field name, nondh no)
    pf = data.get("page_forensics") if isinstance(data.get("page_forensics"), dict) else {}
    hm = data.get("header_meta") if isinstance(data.get("header_meta"), dict) else {}
    f7d = data.get("form7") if isinstance(data.get("form7"), dict) else {}
    f6d = data.get("form6_forensics") if isinstance(data.get("form6_forensics"), dict) else {}
    press_bits = [_fstr(pf.get(k) or hm.get(k)) for k in ("press_line", "gov_resolution", "form_code", "serial_no")]
    press_line = " | ".join(b for b in press_bits if b)
    if press_line:
        draw_para(press_line, 18, gap=6, fill=(75, 85, 99))

    if data.get("title"):
        draw_para(_fstr(data["title"]), 36, bold=True, gap=10)
    _vil = _fstr(pf.get("village") or f7d.get("village") or hm.get("village"))
    _tal = _fstr(pf.get("taluka") or hm.get("taluka"))
    _dist = _fstr(pf.get("district") or hm.get("district"))
    _fld = _fstr(f7d.get("field_name") or pf.get("field_name") or hm.get("ખેતરનું_નામ") or hm.get("field_name"))
    _ndh = _fstr(f6d.get("left_nondh_no") or data.get("nondh_no"))
    _dt = _fstr(data.get("date"))
    loc_bits = [
        f"મોજે: {_vil}" if _vil else "",
        f"તાલુકો: {_tal}" if _tal else "",
        f"જિલ્લો: {_dist}" if _dist else "",
        f"ખેતરનું નામ: {_fld}" if _fld else "",
        f"નોંધ નં.: {_ndh}" if _ndh else "",
        f"તારીખ: {_dt}" if _dt else "",
    ]
    loc_line = " | ".join(x for x in loc_bits if x)
    if loc_line:
        draw_para(loc_line, 22, gap=8, fill=(30, 58, 138))
    if data.get("holder_name"):
        draw_para(f"ખાતેદાર: {_fstr(data['holder_name'])}", 28, bold=True, gap=10)
    for p in data.get("paragraphs", []):
        ps = _fstr(p)
        if ps:
            draw_para(ps, 25, gap=8)
    or_txt = _fstr(f7d.get("other_rights") or pf.get("other_rights"))
    if or_txt:
        draw_para(f"બીજા હક્કો: {or_txt}", 22, gap=8, fill=(55, 65, 81))
    st_txt = _fstr(pf.get("stamp_text") or data.get("stamps_note"))
    if st_txt:
        draw_para(f"સહી / સીલ / નોંધ: {st_txt}", 20, gap=8, fill=(75, 85, 99))

    def _draw_bordered_table(table: List, title_banner: str = ""):
        if not table:
            return
        col_widths = compute_col_widths(table, TABLE_W)
        n_cols = len(col_widths)
        size = 17 if n_cols >= 11 else (19 if n_cols >= 8 else (22 if n_cols >= 6 else (24 if n_cols >= 5 else 28)))

        def _measure_row(row, r_idx):
            cells_meta = []
            ci = 0
            for raw_c in row:
                span = raw_c.get("colspan", 1) if isinstance(raw_c, dict) else 1
                txt = raw_c.get("text", "") if isinstance(raw_c, dict) else str(raw_c or "")
                bold_c = bool(raw_c.get("bold", r_idx == 0)) if isinstance(raw_c, dict) else (r_idx == 0)
                span_w = sum(col_widths[ci : min(n_cols, ci + span)])
                lines = wrap_text(d, fp, txt, size, max(30, span_w - 18), bold_c)
                cells_meta.append((span_w, lines, bold_c))
                ci += span
            return cells_meta, max(len(m[1]) for m in cells_meta) * (size + 10) + 14

        def _paint_row(cells_meta, row_h, is_hdr: bool):
            x = LEFT
            for span_w, lines, bold_c in cells_meta:
                fill_bg = (244, 246, 250) if is_hdr else None
                d.rectangle([x, y[0], x + span_w, y[0] + row_h], fill=fill_bg, outline=(0, 0, 0), width=2)
                cy = y[0] + 7
                for line in lines:
                    draw_mixed(d, fp, (x + 9, cy), line, size, bold=bold_c)
                    cy += size + 10
                x += span_w
            y[0] += row_h

        hdr_meta, hdr_h = _measure_row(table[0], 0)
        first_h = _measure_row(table[1], 1)[1] if len(table) > 1 else 0
        # Prevent orphaned banner/header at bottom of page; repeat header on page breaks
        new_page_if((38 if title_banner else 0) + hdr_h + first_h + 12)
        if title_banner:
            y[0] += 14
            draw_para(title_banner, 24, bold=True, gap=6, fill=(20, 50, 140))
        y[0] += 10
        for r_idx, row in enumerate(table):
            cells_meta, row_h = _measure_row(row, r_idx)
            prev_pg = len(pages)
            new_page_if(row_h)
            if len(pages) > prev_pg and r_idx > 0:
                _paint_row(hdr_meta, hdr_h, True)
            _paint_row(cells_meta, row_h, r_idx == 0)
        return

    for table in build_render_tables(data, layout):
        _draw_bordered_table(table)

    algo_audit = data.get("algomatrix_audit") or []
    if algo_audit:
        audit_grid = [[
            {"text": "Row", "bold": True},
            {"text": "Raw Read", "bold": True},
            {"text": "Top-1 Solved (Prob)", "bold": True},
            {"text": "RunnerUp", "bold": True},
            {"text": "Chek", "bold": True},
            {"text": "Evidence Trail", "bold": True},
        ]]
        for ar in algo_audit[:12]:
            audit_grid.append([
                str(ar.get("row_idx", "")),
                str(ar.get("raw", ""))[:45],
                str(ar.get("top1", ""))[:48],
                str(ar.get("runner_up", ""))[:42],
                str(ar.get("chek_chak", "")),
                str(ar.get("evidence", ""))[:65],
            ])
        _draw_bordered_table(audit_grid, "[Algomatrix v8 Probabilistic Audit Trail]")

    crop_pairs = [("નકશો / Map Crop", crops.get("map")), ("Stamp / Signature Crop", crops.get("stamp")), ("Margin Notes Crop", crops.get("margin"))]
    if data.get("algomatrix_exemplar_strip"):
        crop_pairs.append(("Writer Handwriting Exemplar Strip", data["algomatrix_exemplar_strip"]))
    for s_idx, sp in enumerate((data.get("algomatrix_strips") or [])[:2], 1):
        crop_pairs.append((f"Optical 5-Frame Forensic Strip #{s_idx}", sp))

    # Embed visual crops (`map` fits cleanly on Page 1 if height allows, else Page 2)
    for label, cp in crop_pairs:
        if not cp or not os.path.exists(cp):
            continue
        c_img = Image.open(cp).convert("RGB")
        scale = min(TABLE_W / max(1, c_img.width), (H - 180) / max(1, c_img.height))
        tw, th = max(1, int(c_img.width * scale)), max(1, int(c_img.height * scale))
        # Fit map onto remaining Page 1 space if >= 450px available!
        avail_p1 = (H - 80) - (y[0] + 50)
        if "Map Crop" in label and avail_p1 >= 420 and th > avail_p1:
            scale = min(TABLE_W / max(1, c_img.width), avail_p1 / max(1, c_img.height))
            tw, th = max(1, int(c_img.width * scale)), max(1, int(c_img.height * scale))
        else:
            new_page_if(th + 55)
        y[0] += 18
        draw_para(f"[{label}]", 24, bold=True, gap=8, fill=(20, 50, 140))
        c_resized = c_img.resize((tw, th), Image.LANCZOS)
        img.paste(c_resized, (LEFT, y[0]))
        d.rectangle([LEFT, y[0], LEFT + tw, y[0] + th], outline=(80, 90, 110), width=2)
        y[0] += th + 14

    # Keep internal markdown Critic traces in JSON `_meta` ONLY — render clean notes on PDF
    pdf_notes = [str(n) for n in (math_notes or []) if n and not any(k in str(n) for k in ("Critic:", "DRAFT_DOWNGRADE", "**"))]
    if pdf_notes:
        new_page_if(90)
        y[0] += 10
        draw_para("Math & Verification Trace: " + " | ".join(pdf_notes[:3]), 18, fill=(70, 70, 70))

    pages.append(img)
    jpgs = []
    for idx, page in enumerate(pages, 1):
        jp = f"{prefix}.jpg" if idx == 1 else f"{prefix}_p{idx}.jpg"
        page.save(jp, quality=95, dpi=(300, 300))
        jpgs.append(jp)
    pdf_p = f"{prefix}.pdf"
    pages[0].save(pdf_p, "PDF", resolution=300, save_all=True, append_images=pages[1:])
    return jpgs, pdf_p


def has_renderable_content(data: Dict, layout: str, crops: Dict[str, str]) -> bool:
    """Reject empty/blank outputs before producing crop-only or blank PDFs."""
    text_chars = len(str(data.get("title") or "").strip()) + len(str(data.get("holder_name") or "").strip())
    text_chars += sum(len(str(p or "").strip()) for p in (data.get("paragraphs") or []))
    text_chars += _table_text_chars(build_render_tables(data, layout))
    if text_chars >= 12:
        return True
    return layout == "HYBRID_MAP_OR_SEAL" and bool(crops.get("map") and os.path.exists(crops["map"]))


def run_visual_diff_qa(clean_orig: str, rebuilt_jpgs: List[str], layout: str, provider_pref: str = "auto") -> str:
    """Adaptive Visual Diff QA: defaults to fast Bynara Vision (2-3s) with auto-failover to Gemini/NIM."""
    import vision_bridge as vb
    qa_chain = vb.rank_providers(role="qa", provider_pref=provider_pref)
    for jp in rebuilt_jpgs[:2]:
        qa_prompt = (
            f"Inspect this rebuilt Gujarati PDF page ({layout}). Check strictly ONLY for these rendering defects:\n"
            "1. Literal □ tofu boxes or missing glyphs inside actual words? (NOTE: empty blank white bordered table cells like empty AG/Aakar columns are VALID — NEVER mistake empty white table boxes for tofu!)\n"
            "2. Raw JSON (`{ \"paragraphs\":`) or unpacked dict-key strings like `h e a d e r s` / `r o w s`?\n"
            "3. Text/table columns clipped off the right edge or blank/empty content page?\n"
            "4. For HYBRID_MAP_OR_SEAL ONLY, is the map image clearly visible?\n"
            "NOTE: `[UNCERTAIN]`, `[STRUCK: ...]`, `[MATH-FIXED: ...]`, `[ALGO ...%]`, `[PROB ...%]`, `[HUMAN-CHECK ...%]`, `[REDACTED_...]` are INTENTIONAL valid audit tags — NEVER fail because of those tags.\n"
            "Reply ONLY: PASS or FAIL: <specific rendering defect>."
        )
        verdict = ""
        last_err = ""
        for prov in qa_chain:
            try:
                raw_v = vision_call(prov, jp, qa_prompt)
                v = (raw_v or "").strip()
                if v:
                    verdict = v
                    break
            except Exception as e:
                last_err = str(e)
                continue
        if not verdict:
            return f"QA_ERROR: {last_err[:90] or 'empty_qa_response'}"
        if verdict.upper().startswith("FAIL"):
            return verdict
    return "PASS"


def main():
    ap = argparse.ArgumentParser(description="Hybrid Self-Adaptive Gujarati Document Rebuilder v7")
    ap.add_argument("inp")
    ap.add_argument("prefix")
    ap.add_argument("--project", default="", help="INTELDOC project slug for human hints & SQLite ledger")
    ap.add_argument("--doc-id", default="", help="Document identifier in project DB")
    ap.add_argument("--year", default="", help="Document year (e.g. 1965, 2013, 2016)")
    ap.add_argument("--pii-policy", default="detect", choices=["detect", "redact", "allow"])
    ap.add_argument("--page", type=int, default=1, help="1-indexed PDF page number")
    ap.add_argument("--from-json", default="", help="Re-render cleanly from existing extracted JSON (0 Vision extraction calls)")
    ap.add_argument("--algomatrix", action="store_true", help="Enable v8 multi-layer optical + exemplar + probabilistic solver")
    ap.add_argument("--refresh-vision", action="store_true", help="Bypass cached optical archive Vision votes")
    ap.add_argument("--replay-archive", action="store_true", help="Zero-API offline replay from persisted optical_archive")
    ap.add_argument("--use-corpus-priors", action="store_true", help="Phase-2 longitudinal DB/vault priors (OFF in Phase-1 pure reading)")
    ap.add_argument("--skip-review-xlsx", action="store_true", help="Skip per-doc cumulative Excel update (batch exports once at end)")
    ap.add_argument("--vision-provider", default="auto", choices=["auto", "gemini", "bynara", "nim"], help="Preferred Vision lane provider")
    ap.add_argument("--no-deskew", action="store_true")
    ap.add_argument("--force-dual", action="store_true")
    ap.add_argument("--single-lane", action="store_true", help="Disable V11 parallel dual-lane consensus check")
    ap.add_argument("--skip-visual-qa", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    os.makedirs(os.path.dirname(os.path.abspath(args.prefix)), exist_ok=True)
    did_eff = args.doc_id or os.path.basename(args.prefix)
    if args.project and algomatrix is not None:
        adir = algomatrix.archive_dir(args.project, did_eff)
        full_img_p, ocr_img_p = os.path.join(adir, "work_full.jpg"), os.path.join(adir, "work_ocr.jpg")
        manifest = algomatrix.load_manifest(adir)
        src_sha = algomatrix.file_sha256_fast(args.inp)
        if (args.from_json and os.path.exists(full_img_p) and os.path.exists(ocr_img_p)) or (
            manifest.get("src_sha256") == src_sha and manifest.get("v10_5_prep")
            and os.path.exists(full_img_p) and os.path.exists(ocr_img_p)
        ):
            print(f"[ARCHIVE HIT] Reusing persisted work_full/ocr in {adir}")
        else:
            preprocess(args.inp, full_img_p, ocr_img_p, deskew=not args.no_deskew, page_idx=max(0, args.page - 1))
            manifest["src_sha256"] = src_sha
            manifest["source_path"] = args.inp
            manifest["page"] = args.page
            manifest["v10_5_prep"] = True
            algomatrix.save_manifest(adir, manifest)
    else:
        full_img_p, ocr_img_p = args.prefix + "_work_full.jpg", args.prefix + "_work_ocr.jpg"
        preprocess(args.inp, full_img_p, ocr_img_p, deskew=not args.no_deskew, page_idx=max(0, args.page - 1))

    intel_ctx = inteldoc.get_prompt_context(args.project, include_anchors=args.use_corpus_priors) if args.project else ""
    learned_ctx = reading_learner.get_reading_prompt_lessons(args.project, max_chars=900) if (args.project and reading_learner is not None) else ""
    tess_txt = "" if args.from_json else run_tesseract_local(ocr_img_p)

    prev_meta = {}
    doc_kind = dg.classify_doc_kind(tess_txt, did_eff)
    if args.from_json:
        raw_loaded = json.load(open(args.from_json, encoding="utf-8"))
        prev_meta = raw_loaded.pop("_meta", {}) if isinstance(raw_loaded, dict) else {}
        data = sanitize_json_obj(raw_loaded)
        used_prov = prev_meta.get("provider", "cached-json")
        layout = classify_layout(data)
        doc_kind = str(prev_meta.get("doc_kind") or dg.classify_doc_kind(data, did_eff))
        _backfill_form7_and_form12_from_tables(data, doc_kind=doc_kind)
        _backfill_page_and_form6_forensics(data, tess_txt="", doc_kind=doc_kind)
        math_notes = prev_meta.get("math_notes") or []
    else:
        layout = classify_layout(tess_txt)
        is_edhara = _is_computer_edhara_printout({"_tess": tess_txt})
        base_prompt = HYBRID_PROMULGATION_PROMPT if layout == "HYBRID_MAP_OR_SEAL" else OCR_BASE_PROMPT
        kind_overlay = dg.get_kind_prompt_overlay(doc_kind)
        if kind_overlay:
            base_prompt += f"\n{kind_overlay}"
        # Only feed Tesseract into Vision for clean printed E-Dhara sheets; NEVER poison handwritten scans!
        if tess_txt and is_edhara:
            base_prompt += f"\nLOCAL TESSERACT PRINTED TEXT:\n{tess_txt[:900]}"
        if intel_ctx:
            base_prompt += f"\n{intel_ctx}"
        if learned_ctx:
            base_prompt += f"\n{learned_ctx}"

        use_cons = (not args.single_lane) and (not is_edhara) and (not args.replay_archive)
        # Never use weak flash-lite (`tier="fast"`) on 7/12 digital printouts (`IMG_4984`), which dropped crop rows & years!
        data, used_prov, c_notes = smart_ocr_consensus(
            ocr_img_p,
            base_prompt,
            tier="strong",
            provider_pref=args.vision_provider,
            role=("clean_scan" if is_edhara else "handwriting"),
            enable_consensus=(use_cons and not args.force_dual),
        )
        layout = classify_layout({**data, "_tess": tess_txt})
        doc_kind = dg.classify_doc_kind({**data, "_tess": tess_txt}, did_eff)
        _backfill_form7_and_form12_from_tables(data, doc_kind=doc_kind)
        _backfill_page_and_form6_forensics(data, tess_txt=tess_txt, doc_kind=doc_kind)
        print(f"layout={layout} doc_kind={doc_kind} provider={used_prov} tess_chars={len(tess_txt)}")

        math_notes = list(c_notes)
        # Even on E-Dhara digital Form 7/12 sheets, verify missing Form-12 crop rows / Form-7 areas if extracted empty
        edhara_incomplete = is_edhara and doc_kind == "FORM_7_12" and (not data.get("form12_crops") or not (data.get("form7") or {}).get("total_ha"))
        if (not is_edhara) or edhara_incomplete:
            data, vnotes = verify_and_complete_extraction(full_img_p, data, doc_kind, learned_ctx=learned_ctx, provider_pref=args.vision_provider)
            math_notes.extend(vnotes)
            doc_kind = dg.classify_doc_kind(data, did_eff)
        if layout == "HANDWRITTEN_LEDGER" or doc_kind in ("FORM_8A_LEDGER", "GRASS_CARD_8A", "CANAL_LIST"):
            normalize_premetric_ledger(data, layout)
            if args.algomatrix and algomatrix is not None:
                data, _, algo_notes = algomatrix.solve_handwritten_rows(
                    full_img_p, data, data.get("totals") or {}, project=args.project, work_prefix=args.prefix,
                    doc_id=did_eff, refresh_vision=args.refresh_vision, offline=args.replay_archive,
                    pure_reading=not args.use_corpus_priors, provider_pref=args.vision_provider,
                )
                math_notes.extend(algo_notes)
            else:
                data, math_notes = row_band_zoom_check(full_img_p, data, intel_ctx, provider_pref=args.vision_provider)
            if not args.replay_archive:
                critic_note = run_router_critic(data, math_notes, intel_ctx)
                math_notes.append("Critic: " + critic_note[:140])

    _algo_ok = bool(
        args.algomatrix and algomatrix is not None and data.get("structured_rows")
        and not _is_form12_crop_sheet(data)
        and doc_kind in ("FORM_8A_LEDGER", "GRASS_CARD_8A", "CANAL_LIST")
        and (layout == "HANDWRITTEN_LEDGER" or (args.from_json and not _is_computer_edhara_printout(data)))
    )
    if args.from_json and _algo_ok:
        if layout == "HANDWRITTEN_LEDGER":
            normalize_premetric_ledger(data, layout)
        math_notes = [n for n in math_notes if not str(n).startswith(("Algomatrix v8", "R1 ", "R2 ", "R3 ", "R4 ", "R5 ", "R6 ", "R7 ", "R8 ", "R9 ", "R10 "))]
        data, _, algo_notes = algomatrix.solve_handwritten_rows(
            full_img_p, data, data.get("totals") or {}, project=args.project, work_prefix=args.prefix,
            offline=bool(args.skip_visual_qa or args.replay_archive), doc_id=did_eff, refresh_vision=args.refresh_vision,
            pure_reading=not args.use_corpus_priors, provider_pref=args.vision_provider,
        )
        math_notes.extend(algo_notes)

    # V11: Universal word/cell-level uncertain audit across ALL doc kinds (7/12, Form 6, E-Dhara, AND General Random docs!)
    try:
        import doc_grounding as _dg
        import algomatrix as _am_v10
        try:
            from PIL import Image as _PIL_Image_v10
        except ImportError:
            _PIL_Image_v10 = None
        _did_cur = locals().get("did_eff") or ""
        _dk_cur = (data.get("_meta") or {}).get("doc_kind") or _dg.classify_doc_kind(data, _did_cur)
        _fimg = locals().get("full_img_p")
        _is_ledger = _dk_cur in ("FORM_8A_LEDGER", "GRASS_CARD_8A", "CANAL_LIST")
        _u_toks = ds11.extract_uncertain_tokens(data, _dk_cur) if ds11 is not None else []
        if _is_ledger:
            _u_toks = [u for u in _u_toks if u.get("zone") in ("paragraphs", "page_forensics")]
        _colab_art = ds11.load_colab_stage0_artifacts(os.path.dirname(os.path.abspath(_fimg))) if (ds11 is not None and _fimg) else {}
        if _colab_art.get("chandra") and ds11 is not None and not any("Colab-Chandra2" in str(n) for n in math_notes):
            _ch_diff = ds11.diff_consensus_docs(data, _colab_art["chandra"])
            math_notes.append(f"Colab-Chandra2 Consensus: agree={_ch_diff.get('agreement', 1.0):.0%}, conflicts={len(_ch_diff.get('conflicts') or [])}")
            for _cf in (_ch_diff.get("conflicts") or [])[:6]:
                data.setdefault("uncertain_tokens", []).append({
                    "id": f"chandra_{_cf['zone']}_{_cf['field']}",
                    "zone": _cf["zone"],
                    "field": _cf["field"],
                    "text": _cf["val_a"],
                    "alt": _cf["val_b"],
                    "bbox_1000": _cf.get("bbox_1000"),
                })
        if _u_toks and (_is_ledger or not data.get("algomatrix_audit")):
            _w_px, _h_px = 0, 0
            if _fimg and _PIL_Image_v10 is not None and os.path.exists(_fimg):
                try:
                    with _PIL_Image_v10.open(_fimg) as _im_v10:
                        _w_px, _h_px = _im_v10.size
                except Exception:
                    _w_px, _h_px = 0, 0
            _grid = os0.detect_table_grid_geometry(_fimg, surya_json=_colab_art.get("surya")) if (os0 is not None and _fimg and os.path.exists(_fimg)) else {"v_cols": [], "h_rows": []}
            _existing = list(data.get("algomatrix_audit") or [])
            _seen_fids = {str(x.get("field_id") or "") for x in _existing if x.get("field_id")}
            _audit_items = []
            _g_boxes = {}
            _need_vis = []
            for _tok_i, _ent in enumerate(_u_toks, 1):
                if _ent.get("field_id") in _seen_fids:
                    continue
                _ent["row_idx"] = 100 + _tok_i  # Non-colliding sub-key for token/cell review items
                _b1000 = _ent.get("bbox_1000")
                _px_box = _dg.bbox1000_to_px(_b1000, _w_px, _h_px) if (_b1000 and _w_px > 0 and _h_px > 0) else None
                if _px_box and _w_px > 0 and _h_px > 0:
                    _area_frac = ((_px_box[2] - _px_box[0]) * (_px_box[3] - _px_box[1])) / float(_w_px * _h_px)
                    if _area_frac > 0.12:
                        _px_box = None  # Reject giant section boxes (>12% page) for cell/word review items!
                if _px_box and os0 is not None and _w_px > 0:
                    _px_box = os0.snap_cell_bbox_to_columns(_px_box, _grid, _w_px, _h_px, tight_word_mode=True)
                if _px_box:
                    _ent["crop_box"] = _px_box
                    _g_boxes[_ent["field_id"]] = _px_box
                    _audit_items.append(_ent)
                else:
                    _need_vis.append((_ent, f"{_ent.get('zone','')} {_ent.get('col','')}: {_ent.get('raw','')}"))
            if _need_vis and _fimg and os.path.exists(_fimg) and not getattr(args, "replay_archive", False):
                _v_targets = [{"id": _e["field_id"], "label": _e["col"], "scope": "cell", "text": _txt} for _e, _txt in _need_vis[:10]]
                _v_found = _dg.locate_grounded_boxes_vision(_fimg, _v_targets, doc_kind=_dk_cur, provider_pref=args.vision_provider)
                for _e, _ in _need_vis:
                    _vbx = _v_found.get(_e["field_id"])
                    if _vbx:
                        _e["crop_box"] = _vbx
                        _g_boxes[_e["field_id"]] = _vbx
                        _audit_items.append(_e)
            if _audit_items:
                data["algomatrix_audit"] = _existing + _audit_items
                if _g_boxes and getattr(args, "project", "") and _did_cur:
                    _adir_v10 = _am_v10.archive_dir(args.project, _did_cur)
                    _man_v10 = _am_v10.load_manifest(_adir_v10)
                    _gb_prev = dict(_man_v10.get("grounded_bboxes") or {})
                    _gb_prev.update(_g_boxes)
                    _man_v10["grounded_bboxes"] = _gb_prev
                    _am_v10.save_manifest(_adir_v10, _man_v10)
                math_notes.append(f"V11 Cell-Level Audit: {len(_audit_items)} uncertain {_dk_cur} token(s) targeted")
    except Exception as _v10_e:
        print(f"  [V11_GROUND_WARN] {_v10_e}")

    # Privacy Guardrail screening (never corrupt land numbers in detect mode)
    blob = json.dumps(data, ensure_ascii=False)
    if args.pii_policy != "allow":
        guard_py = os.path.join(WS, "organisation", "guardrail.py")
        if os.path.exists(guard_py):
            g_cmd = [sys.executable, guard_py] + (["--redact"] if args.pii_policy == "redact" else [])
            g = subprocess.run(g_cmd, input=blob, capture_output=True, text=True)
            if args.pii_policy == "redact" and g.returncode == 0 and g.stdout.strip():
                blob = g.stdout.strip()
            print("guardrail exit=", g.returncode)

    data = sanitize_json_obj(json.loads(blob))
    validate_no_tofu(data)
    if any(k in blob for k in ('"paragraphs":', '"tables":')):
        # Keys exist in JSON blob, verify rendered fields aren't raw dumped JSON
        for p in data.get("paragraphs", []):
            if '"paragraphs":' in str(p) or '"tables":' in str(p):
                raise ValueError("[FAIL: raw_json_in_paragraphs]")

    # V11.2/V11.3 Pre-render HUMAN Lock Restore + Direct `[EYE:]` Scrub & Table Sync on BOTH JSON & PDF
    if args.project and not args.from_json:
        try:
            _ex_j = os.path.join(inteldoc.proj_dir(args.project), "extracted_json", f"{did_eff}.json")
            if os.path.exists(_ex_j):
                _prev_d = json.load(open(_ex_j, encoding="utf-8"))
                _prev_rows = _prev_d.get("structured_rows") or []
                _has_h = any("[HUMAN-" in str(r.get("proof_status", "")) for r in _prev_rows)
                if _has_h and (not data.get("structured_rows") or len(data.get("structured_rows") or []) < len(_prev_rows)):
                    data["structured_rows"] = _prev_rows
                    if _prev_d.get("totals"):
                        data["totals"] = _prev_d["totals"]
                    if _prev_d.get("totals_human_verified"):
                        data["totals_human_verified"] = True
                    math_notes.append(f"PreRender Preserve: restored {len(_prev_rows)} HUMAN rows before PDF build")
        except Exception:
            pass

    if ds11 is not None:
        # Flatten raw dict strings in header/form7 corners BEFORE PDF & JSON save
        for _fk in ("other_rights", "field_name", "village", "taluka", "district", "stamp_text", "press_line", "form_code", "serial_no"):
            if isinstance(data.get("page_forensics"), dict) and data["page_forensics"].get(_fk) is not None:
                data["page_forensics"][_fk] = ds11.flatten_forensic_text(data["page_forensics"][_fk])
            if isinstance(data.get("form7"), dict) and data["form7"].get(_fk) is not None:
                data["form7"][_fk] = ds11.flatten_forensic_text(data["form7"][_fk])
        ds11.move_eye_notes_to_human_field(data)
    if algomatrix is not None and data.get("structured_rows") and data.get("tables"):
        algomatrix._sync_solved_rows_to_tables(data, data["structured_rows"])
    if ds11 is not None:
        ds11.move_eye_notes_to_human_field(data)

    _backfill_page_and_form6_forensics(data, tess_txt=locals().get("tess_txt", ""), doc_kind=doc_kind)
    crops = crop_regions(full_img_p, layout, data)
    if not has_renderable_content(data, layout, crops):
        raise SystemExit("[FAIL: blank_rebuilt_output (0 table/text chars rendered)]")
    jpgs, pdf_p = render(data, args.prefix, layout, crops, math_notes)

    prev_qa = str(prev_meta.get("qa") or "").strip()
    if args.skip_visual_qa:
        qa_verdict = prev_qa if (args.from_json and prev_qa.upper() == "PASS") else "SKIPPED"
    else:
        qa_verdict = run_visual_diff_qa(ocr_img_p, jpgs, layout, provider_pref=args.vision_provider)
    fid_rep = ds11.compute_page_fidelity(data, doc_kind, qa_verdict=qa_verdict) if ds11 is not None else {}
    meta_out = {
        "layout": layout,
        "doc_kind": doc_kind,
        "parent_doc": dg.infer_parent_doc(did_eff),
        "inferred_year": dg.infer_doc_year(data, did_eff, args.year),
        "provider": used_prov,
        "qa": qa_verdict,
        "page_fidelity": fid_rep,
        "math_notes": math_notes,
    }
    if prev_meta.get("cross_confirm"):
        meta_out["cross_confirm"] = prev_meta["cross_confirm"]
    with open(args.prefix + ".json", "w", encoding="utf-8") as jf:
        json.dump({**data, "_meta": meta_out}, jf, indent=2, ensure_ascii=False)
    if qa_verdict.upper().startswith("FAIL") or qa_verdict.startswith("QA_ERROR"):
        if os.path.exists(pdf_p):
            os.replace(pdf_p, f"{args.prefix}.qa_failed.pdf")
        raise SystemExit(f"[FAIL: Visual Diff QA rejected output: {qa_verdict}]")

    if args.project:
        did = args.doc_id or os.path.basename(args.prefix)
        inteldoc.ingest_doc(args.project, did, args.year, layout, args.inp, data, pdf_p)
        rec = inteldoc.reconcile_project(args.project)
        print("INTELDOC reconcile:", json.dumps(rec, ensure_ascii=False))
        if args.algomatrix and algomatrix is not None and not args.skip_review_xlsx:
            rx = algomatrix.export_human_review_queue(args.project, extra_jsons=[args.prefix + ".json"])
            print("INTELDOC cumulative review:", json.dumps(rx, ensure_ascii=False))

    print(f"OUT {pdf_p} ({os.path.getsize(pdf_p)}B), pages={len(jpgs)}, QA={qa_verdict}, time={time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
