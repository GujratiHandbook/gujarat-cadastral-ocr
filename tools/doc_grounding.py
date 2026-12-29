#!/usr/bin/env python3
"""Dynamic Document Classifier, Date/Group Inference & Pixel BBox Grounding (v10.0).

Fixes 4 systemic Phase-1 gaps discovered in real Gujarat revenue corpus audits:
1. Separates `FORM_7_12`, `FORM_8A_LEDGER`, `GRASS_CARD_8A`, `FORM_6_MUTATION`,
   `CANAL_LIST`, and `PROMULGATION_HYBRID` instead of forcing every scan into 8-A rows.
2. Unwraps nested `algo_raw` / `[ALGO xx%]` recursion cleanly on re-runs.
3. Grounds every row/total crop to real `[ymin, xmin, ymax, xmax]` (0..1000) pixel ink
   via Vision grounding + Tesseract TSV printed fences + OpenCV ink-density checks.
4. Infers missing `doc_year` from scan content (`date`, `૧૯૭૨-૭૩`, `૨૭/૦૬/૦૮`, etc.).
"""
import json
import os
import re
import shutil
import subprocess
from typing import Dict, List, Optional, Tuple

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
WS = os.environ.get("INTEL_WORKSPACE", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import land_math_solver as lms

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    import numpy as np
except ImportError:
    np = None

try:
    import cv2
except ImportError:
    cv2 = None


BADGE_RE = re.compile(r"\s*\[(?:ALGO|PROB|HUMAN-CHECK|MATH-FIXED|MATH-CHECK|HUMAN-VERIFIED[^\]]*)[^\]]*\]")

DOC_KINDS = (
    "PROMULGATION_HYBRID",
    "GRASS_CARD_8A",
    "FORM_8A_LEDGER",
    "CANAL_LIST",
    "FORM_6_MUTATION",
    "FORM_7_12",
    "GENERAL_PROSE_OR_TABLE",
)


def strip_algo_badges(val: str) -> str:
    return BADGE_RE.sub("", str(val or "")).strip()


def unwrap_raw_row(row: Dict) -> Dict:
    """Walk nested `algo_raw` chain down to the true initial OCR row and clean badges."""
    cur = dict(row or {})
    seen = 0
    while isinstance(cur.get("algo_raw"), dict) and cur["algo_raw"] and seen < 12:
        cur = dict(cur["algo_raw"])
        seen += 1
    out = {}
    for k in ("survey", "ag", "ha", "aakar", "khata_field", "struck", "notes", "bbox_1000"):
        if k in cur:
            v = cur[k]
            out[k] = strip_algo_badges(v) if isinstance(v, str) else v
    for k in ("survey", "ag", "ha", "aakar"):
        out.setdefault(k, "")
    out.setdefault("struck", [])
    out.setdefault("notes", "")
    return out


def classify_doc_kind(data_or_txt, doc_id: str = "") -> str:
    """Classify Gujarat revenue document into its true physical schema."""
    title_s = ""
    if isinstance(data_or_txt, dict):
        if data_or_txt.get("has_map") is True or data_or_txt.get("meta_table") or data_or_txt.get("new_area_table"):
            return "PROMULGATION_HYBRID"
        tbls = data_or_txt.get("tables") or []
        title_s = str(data_or_txt.get("title") or "")
        t = " ".join([
            str(data_or_txt.get(k, "")) for k in ("title", "map_title", "stamps_note", "paragraphs", "_tess")
        ] + [
            json.dumps(data_or_txt.get("header_meta") or {}, ensure_ascii=False),
            json.dumps(tbls[:2], ensure_ascii=False)[:1100],
        ])
    else:
        t = str(data_or_txt or "")
    combined = (t + " " + str(doc_id or "")).lower()

    # 1. Promulgation IGiS sheets
    if any(k in combined for k in ("જમીન મહેસૂલ અધિનિયમ", "નકશો", "igis", "ચાલતા નંબર", "જુની માહિતી")) or re.search(r"\bmap\b", combined):
        return "PROMULGATION_HYBRID"

    # 2. Grass Card (Form 8-A + Form 15 livestock) — handle `ઘ`/`ધ` OCR slip (`ધાસચારો`) AND `એકર.ગુંઠા` / `સર્વે નં.` wording
    if any(k in t for k in ("ઘાસચારો", "ધાસચારો", "ઘાસ કાર્ડ", "ધાસ કાર્ડ", "ઘાસ પરમીટ", "ધાસ પરમીટ")) and any(
        m in t for m in ("૮(અ)", "૮ (અ)", "એ.ગુ", "એકર.ગુંઠા", "એકર ગુંઠા", "ઢોર", "માલઢોર", "પશુઓની", "સર્વે નં", "નમુના નંબર", "ગુંઠા")
    ):
        return "GRASS_CARD_8A"

    # 3. Form 8-A Ledger MUST be checked BEFORE `૭-૧૨` (8-A column-5 printed header contains `૭-૧૨માં હોય તો`)
    if any(k in title_s for k in ("ભૂસંપત્તિ", "ભૂસંપતિ", "ભુસંપ")) or any(
        k in t for k in ("ભૂસંપત્તિ", "ભૂસંપતિ", "ભુસંપ", "ખાતેદારની ભૂ")
    ) or ("કબજેદાર તરીકે" in t and ("૮ અ" in t or "૮-અ" in t or "અનું કુલ" in t)):
        return "FORM_8A_LEDGER"

    # 4. Canal acquisition / kapaat lists
    if any(k in combined for k in ("જમીન સંપાદન", "સંપાદન", "કપાત", "કેનાલ", "canal", "એલ.એ.ક્યુ", "kapaat")):
        if not any(k in t for k in ("નમૂના નંબર ૭", "નમૂનો નંબર ૭")):
            return "CANAL_LIST"

    # 5. Form 6 Mutation / Hak Patrak / Varsai / Sub-division Orders (NEVER match truncated `૬ અને ૧૨`)
    if any(k in t for k in (
        "હક પત્રક", "હક્કપત્રક", "હક્કનો પ્રકાર", "ફેરફારની વિગતો", "ફેરફાર નોંધ",
        "ફેરફારને સંબંધિત", "સંબંધિત સરવે", "નામંજુર નોંધ", "અગાઉની નામંજુ",
        "તપાસનારના શેરા", "ટુકડા ધારાબંધ", "ખાતે પરત",
    )) or (
        any(k in t for k in ("નંધ", "નોંધ", "એન્ટ્રી")) and any(w in t for w in ("વારસાઈ", "નંબર", "નં.", "પટેલ પંચ"))
    ) or "varsai" in combined or (
        any(k in t for k in ("નમૂનો નંબર ૬", "નમૂના નંબર ૬", "નમૂનો નં. ૬", "નમૂના નં. ૬", "નમુનો નંબર ૬")) and "અને ૧૨" not in t
    ):
        return "FORM_6_MUTATION"

    # 6. Form 7/12 (supports Gujarati OCR variations: `નમૂના નંબર ૧૨`, `નમૂના નં. ૭`, torn `૬ અને ૧૨`, crop table headers)
    if any(k in t for k in (
        "૭ અને ૧૨", "૭-૧૨", "૬ અને ૧૨",
        "નમૂનો નંબર ૭", "નમૂના નંબર ૭", "નમૂનો નં. ૭", "નમૂના નં. ૭",
        "નમૂનો નં. ૧૨", "નમૂના નં. ૧૨", "નમૂનો નંબર ૧૨", "નમૂના નંબર ૧૨",
        "વાવેતર", "ખેડૂતનું નામ",
    )) or ("ખેડવા લાયક જમીન" in t and "સરવે" not in t):
        return "FORM_7_12"

    return "GENERAL_PROSE_OR_TABLE"


def doc_kind_supports_8a_math(doc_kind: str) -> bool:
    """True ONLY when vertical Sum(rows)==અનું કુલ column closure mathematically applies."""
    return doc_kind in ("FORM_8A_LEDGER", "GRASS_CARD_8A")


def infer_parent_doc(doc_id: str) -> str:
    return re.sub(r"-p\d+$", "", str(doc_id or ""), flags=re.I)


def infer_doc_year(data: Dict, doc_id: str = "", explicit_year: str = "") -> str:
    """Infer valid document year (1947..2026) from explicit hint, content dates, or crop years."""
    if explicit_year and re.fullmatch(r"(?:19[4-9]\d|20[0-2]\d)", str(explicit_year).strip()):
        return str(explicit_year).strip()
    cands = []
    texts = [
        str(data.get("date") or ""),
        str(data.get("stamps_note") or ""),
        str(data.get("title") or ""),
        json.dumps(data.get("header_meta") or {}, ensure_ascii=False)[:600],
        json.dumps(data.get("paragraphs") or [], ensure_ascii=False)[:2200],
        json.dumps(data.get("tables") or [], ensure_ascii=False)[:1400],
        json.dumps(data.get("form7") or {}, ensure_ascii=False)[:600],
        json.dumps(data.get("form12_crops") or [], ensure_ascii=False)[:800],
        json.dumps(data.get("affected_surveys") or [], ensure_ascii=False)[:800],
        json.dumps(data.get("structured_rows") or [], ensure_ascii=False)[:800],
        str(doc_id or ""),
    ]
    blob = lms.normalize_digits(" ".join(texts))
    # Explicit dated patterns (`તા.` / `date`) take highest priority over stray numbers, ignoring standard 1981 G.R. press-code line (`૧૩-૧૧-૮૧` / `18-10-40`)
    clean_blob = re.sub(r"મ\.?\s*વિ\.?\s*ની\s*યાદી[^\n\]]*", " ", blob)
    clean_blob = re.sub(r"G\.?\s*R\.?,?\s*R\.?D\.?[^\n\]]*", " ", clean_blob, flags=re.I)
    clean_blob = re.sub(r"(?:તા\.?\s*)?13[-/.]11[-/.]81\b", " ", clean_blob)
    date_hdr = lms.normalize_digits(str(data.get("date") or (data.get("page_forensics") or {}).get("stamp_date") or ""))
    date_hdr = re.sub(r"(?:તા\.?\s*)?13[-/.]11[-/.]81\b", " ", date_hdr)
    # Officer column explicit slash/pipe date (`૨૨|૧૨|૫૫`, or OCR slip `૨૨|૨૨|૫૫` anchored next to `તપાસ્યુ`/`લઘુસ્વ` in Form 6)
    roc_off = ((data.get("form6_forensics") or {}).get("right_officer_col") or {}) if isinstance(data.get("form6_forensics"), dict) else {}
    off_blob = lms.normalize_digits(" ".join([str(roc_off.get("officer_date") or ""), str(roc_off.get("officer_note") or ""), str(data.get("stamps_note") or ""), clean_blob]))
    for om in re.finditer(r"(?:લઘુસ્વ|તપાસ્યુ|મંજુર|તા\.?)?\s*([0-3]\d)\s*[|/\-.]\s*(\d{2})\s*[|/\-.]\s*(\d{2})(?!\d)", off_blob):
        dd, mm, yy = int(om.group(1)), int(om.group(2)), int(om.group(3))
        if 1 <= dd <= 31 and (1 <= mm <= 12 or ("લઘુસ્વ" in off_blob or "તપાસ્યુ" in off_blob or "મંજુર" in off_blob)) and 47 <= yy <= 99:
            yr = 1900 + yy
            if 1947 <= yr <= 1999 and not ("13" == om.group(1) and "11" == om.group(2) and yy == 81):
                cands.append(yr)
    # If `date` explicitly holds a valid complete DD-MM-YYYY historical/modern date (e.g. ૧૭-૨-૨૦૦૧ -> 2001), trust it over stray body citations (e.g. 1953)
    m_dmy4 = re.search(r"\b([0-3]?\d)\s*[/\-.]\s*([0-1]?\d)\s*[/\-.]\s*(19[4-9]\d|20[0-2]\d)\b", date_hdr)
    if m_dmy4 and 1 <= int(m_dmy4.group(1)) <= 31 and 1 <= int(m_dmy4.group(2)) <= 12:
        hy = int(m_dmy4.group(3))
        if hy <= 2012 and not any(k in clean_blob for k in ("e-dhara", "ઈ-ધરા")):
            return str(hy)

    ta_yrs = []
    for m in re.finditer(r"(?:તા\.?|date)\s*:?\s*\d{1,2}\s*[/\-.|]\s*\d{1,2}\s*[/\-.|]\s*(\d{2,4})", clean_blob, flags=re.I):
        yv = int(m.group(1))
        yr = yv if yv >= 1947 else ((1900 + yv) if yv >= 47 else (2000 + yv))
        if 1947 <= yr <= 2026:
            ta_yrs.append(yr)
    if ta_yrs:
        return str(ta_yrs[0])

    # Explicit 4-digit years
    for m in re.findall(r"(?<!\d)(19[4-9]\d|20[0-2]\d)(?!\d)", clean_blob):
        cands.append(int(m))
    # Short Gujarati slash/dash/pipe dates (`1/2/13`, `7-11-66`, `27/06/08`, `22|12|65`, `22/3/71`)
    for m in re.finditer(r"(?<!\d)([0-3]?\d)\s*[/\-.|]\s*([0-1]?\d)\s*[/\-.|]\s*(\d{2})(?!\d)", clean_blob):
        dd, mm, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= dd <= 31 and 1 <= mm <= 12:
            yr = (1900 + yy) if yy >= 47 else (2000 + yy)
            if 1947 <= yr <= 2026:
                cands.append(yr)
    if classify_doc_kind(data, doc_id) == "GRASS_CARD_8A":
        # Prefer explicit Gujarati/ASCII 4-digit year in date header or stamp (catch `૨૦૦૧` vs typo `૨૦૦૯`)
        for fld in (str(data.get("date") or ""), str(data.get("stamps_note") or ""), str((data.get("page_forensics") or {}).get("stamp_date") or "")):
            nf = lms.normalize_digits(fld)
            my = re.search(r"(?:તા\.?[-:\s]*)\d{1,2}[-/.\s]+\d{1,2}[-/.\s]+(199\d|200[0-8])\b", nf)
            if my:
                return my.group(1)
    if cands:
        date_s = lms.normalize_digits(str(data.get("date") or ""))
        date_s = re.sub(r"(?:તા\.?\s*)?(?:13[-/.]11[-/.]81|18[-/.]10[-/.]40)\b", " ", date_s)
        dm = re.search(r"(19[4-9]\d|20[0-2]\d)", date_s)
        if dm and not any(y < 1985 for y in cands if y != int(dm.group(1))):
            return dm.group(1)
        dm2 = re.search(r"(?<!\d)\d{1,2}\s*[/\-.|]\s*\d{1,2}\s*[/\-.|]\s*(\d{2})(?!\d)", date_s)
        if dm2:
            yy = int(dm2.group(1))
            return str((1900 + yy) if yy >= 47 else (2000 + yy))
        if len(set(cands)) > 1 and any(y <= 1978 for y in cands) and max(cands) >= 2010:
            return str(min(cands))
        return str(max(cands) if len(set(cands)) > 1 and max(cands) >= 2005 else cands[0])
    if (data.get("_meta") or {}).get("doc_kind") == "PROMULGATION_HYBRID" or data.get("new_area_table") or data.get("meta_table"):
        return "2016"
    return ""


def get_kind_prompt_overlay(doc_kind: str) -> str:
    """Return strict schema + `[ymin, xmin, ymax, xmax]` BBox prompt instructions per `doc_kind`."""
    bbox_rule = (
        "COORDINATE RULE: For EVERY extracted item/row AND `totals`, also emit `bbox_1000: [ymin, xmin, ymax, xmax]` "
        "in integer 0..1000 normalized page coordinates tightly enclosing the visible ink on the full scan "
        "(e.g. top-left=0..500, right-col=700..990, bottom=600..950). If not visible, emit `null`.\n"
    )
    try:
        import domain_schema_v11 as _ds11
        v11_extra = "\n" + _ds11.build_v11_kind_overlay(doc_kind)
    except Exception:
        v11_extra = ""
    if doc_kind == "FORM_7_12":
        return (
            "DOCUMENT KIND = FORM 7/12 (`ગામનો નમૂનો નંબર ૭ અને ૧૨` or `૧૨`):\n"
            + bbox_rule
            + "CRITICAL SCHEMA & READING RULES:\n"
            "- NEVER put Form-12 crop-history years (`૧૯૭૩-૮૪`, `૧૯૮૪-૮૫`, farmer names, `બાગાયત`) inside 8-A `structured_rows`!\n"
            "- On 7/12 top area table, 3 sub-columns under `હેક્ટર | આર | ચો.મી.` (or `એકર | ગુંઠા`) like `૦ | ૨૨ | ૨૫` or `૧ | ૧૬ | ૩૭` belong TOGETHER as `0-22-25` / `1-16-37` in `cultivable_ha` / `total_ha` — NEVER split Are/Sqm digits into `cultivable_ag` / `total_ag`!\n"
            "- Read cursive Gujarati occupant & village words strictly from ink strokes (`મોંઘીબેન ઠાકરશી`, `વિધવા`, `ના.બા.વા.`/`વાલી` = guardian never `નાદાળી`, `ઉજળવાવ` never `ઉજ્જવલવાત્ર`).\n"
            "- Leave `structured_rows: []` on Form 7/12! Instead return:\n"
            "  * `form7`: `{survey, hissa, khata_no, tenure, field_name, village, taluka, cultivable_ag, cultivable_ha, aakar, total_ag, total_ha, occupants, other_rights, land_classes, tenant_box, bbox_1000}` from TOP half.\n"
            "  * `form12_crops`: `[{year, farmer, season, pradhan_mix, gaun_crop, area_ha, area_ag, area_pit_ha, area_kapit_ha, fallow_type, fallow_area, irrigation_source, trees_info, cultivation_method, remarks, bbox_1000}]` from BOTTOM half.\n"
            "- Keep full `tables` and `totals` accurately." + v11_extra
        )
    if doc_kind == "GRASS_CARD_8A":
        return (
            "DOCUMENT KIND = GRASS CARD (`ઘાસચારો` + `ગા.નં.નં. ૮(અ)` mid box + `નમુનો નંબર ૧૫` below):\n"
            + bbox_rule
            + "CRITICAL BOUNDARY RULE:\n"
            "- Put ONLY the land rows inside the middle `૮(અ)` box (`સર્વે નંબર | ક્ષેત્રફળ એ.ગુ. | આકાર` down to its `અનું કુલ`) into `structured_rows` + `totals` + `totals_bbox_1000`!\n"
            "- STOP at `નમુનો નંબર ૧૫ (ઢોરનું પત્રક)` — NEVER put livestock (`ગાય, ભેંસ, બળદ`) inside `structured_rows`!"
            + v11_extra
        )
    if doc_kind == "FORM_6_MUTATION":
        return (
            "DOCUMENT KIND = FORM 6 (`ગામ નમૂનો નંબર ૬ - હક પત્રક` / `વારસાઈ`):\n"
            + bbox_rule
            + "- Extract `paragraphs` (full mutation narrative), `nondh_no`, `date`, `authority_status`, `form6_forensics` (`left_nondh_no, top_narrative, heir_groups, grand_total_ag, bottom_narrative, mid_survey_check_col, right_officer_col`), and `affected_surveys`: "
            "`[{heir, survey, area, khata, field_type, owner, bbox_1000}]` (LOOK CAREFULLY BOTH inside Varsai heir-wise split lists e.g. `૧) ભીખા રામજી ... ૨) મનજી રામજી` AND the narrow right-hand column x=650..990 for survey/khata/date/approval!).\n"
            "- Preserve heir totals (e.g. `૨૧-૫`, `૨૧-૯`, `૪૨-૧૪`) in `paragraphs` / `totals` without altering raw ink values.\n"
            "- Leave `structured_rows: []` unless it is an explicit 8A-style ledger table." + v11_extra
        )
    if doc_kind == "CANAL_LIST":
        return (
            "DOCUMENT KIND = CANAL ACQUISITION / KAPAAT REGISTER (`કપાત / સંપાદન યાદી`):\n"
            + bbox_rule
            + "- Extract the page top order (`નં. ૬૬૪`, `કેસ ૧૦૫/૭૯ તા. ૨૯-૧-૮૧` etc.) cleanly into `paragraphs` / `nondh_no`.\n"
            + "- Extract ALL 6 columns (`અ.નં.`, `નામ (ખાતેદાર)`, `સર્વે નંબર`, `હે.આરે.`, `સર્વે નંબર અને પૈકી હિસ્સા`, `તપાસણી કરનાર અધિકારીની સહી અને શેરો`) — KEEP Col 1 (`holder` / `નામ`) strictly SEPARATE from Col 2 (`survey`)!\n"
            + "- Extract every numbered row (`{serial, holder, survey, ha, ag, remarks, bbox_1000}`) into `structured_rows` AND `tables` across the FULL page height (do NOT invent `અનું કુલ` unless printed)."
            + v11_extra
        )
    if doc_kind == "FORM_8A_LEDGER":
        return (
            "DOCUMENT KIND = FORM 8-A LEDGER (`ખાતેદારની ભૂસંપતિ`):\n"
            + bbox_rule
            + "- Emit `bbox_1000: [ymin, xmin, ymax, xmax]` on EVERY object in `structured_rows` AND `totals_bbox_1000` on `totals` (`અનું કુલ`).\n"
            "- STOP `structured_rows` right BEFORE `અનું કુલ`; margin notes below total go in `stamps_note`/`paragraphs`."
            + v11_extra
        )
    return bbox_rule + v11_extra


def bbox1000_to_px(b1000, img_w: int, img_h: int) -> Optional[List[int]]:
    """Convert `[ymin, xmin, ymax, xmax]` (0..1000) to clamped `[x0, y0, x1, y1]` pixels."""
    if not isinstance(b1000, (list, tuple)) or len(b1000) != 4:
        return None
    try:
        ym, xm, yx, xx = [float(v) for v in b1000]
    except Exception:
        return None
    if max(ym, xm, yx, xx) <= 0 or yx <= ym or xx <= xm:
        return None
    x0 = max(0, min(img_w - 20, int(xm / 1000.0 * img_w)))
    y0 = max(0, min(img_h - 20, int(ym / 1000.0 * img_h)))
    x1 = min(img_w, max(x0 + 40, int(xx / 1000.0 * img_w)))
    y1 = min(img_h, max(y0 + 24, int(yx / 1000.0 * img_h)))
    return [x0, y0, x1, y1]


def ink_ratio_in_bbox(img_or_path, bbox: Optional[List[int]]) -> float:
    """Estimate fraction of dark handwriting/text pixels inside pixel `bbox` (guards blank-box crops)."""
    if Image is None or np is None or not bbox or len(bbox) != 4:
        return 1.0  # Assume valid when PIL/numpy unavailable in minimal unit tests
    try:
        im = Image.open(img_or_path).convert("L") if isinstance(img_or_path, str) else img_or_path.convert("L")
        x0, y0, x1, y1 = [int(v) for v in bbox]
        x0, y0 = max(0, min(im.width - 10, x0)), max(0, min(im.height - 10, y0))
        x1, y1 = min(im.width, max(x0 + 10, x1)), min(im.height, max(y0 + 10, y1))
        patch = np.array(im.crop((x0, y0, x1, y1)))
        # Trim outer 3px so border lines alone don't fake high ink
        if patch.shape[0] > 12 and patch.shape[1] > 12:
            patch = patch[3:-3, 3:-3]
        return round(float(np.mean(patch < 145)), 4)
    except Exception:
        return 1.0


def detect_tsv_fences(img_path: str) -> Dict[str, int]:
    """Use offline Tesseract TSV word boxes to locate key Gujarat printed fences (`y` pixels)."""
    bins = [
        os.path.join(WS, "mamba", "envs", "ocr", "bin", "tesseract"),
        shutil.which("tesseract") or "",
    ]
    t_bin = next((b for b in bins if b and os.path.exists(b)), "")
    tess_dir = os.path.join(WS, "tessdata")
    if not t_bin or not os.path.exists(img_path):
        return {}
    cmd = [t_bin, img_path, "stdout"]
    if os.path.isdir(tess_dir):
        cmd.extend(["--tessdata-dir", tess_dir])
    cmd.extend(["-l", "guj+eng", "--psm", "6", "tsv"])
    fences = {}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        if p.returncode != 0:
            return {}
        for line in p.stdout.splitlines()[1:]:
            cols = line.split("\t")
            if len(cols) < 12:
                continue
            txt = cols[11].strip()
            if not txt:
                continue
            top, h = int(cols[7] or 0), int(cols[9] or 0)
            if "૧૨" in txt or "નમૂનો" in txt and "12" in lms.normalize_digits(txt):
                fences.setdefault("form12_y", top)
            if "૧૫" in txt or "ઢોર" in txt:
                fences.setdefault("form15_dhor_y", top)
            if "કુલ" in txt or "અનું" in txt:
                fences["total_y"] = max(fences.get("total_y", 0), top)
            if "સ.નં." in txt or "સર્વે" in txt:
                fences.setdefault("header_y", top + h)
    except Exception:
        pass
    return fences


def _build_ruler_probe_image(full_img_path: str, out_probe_path: str) -> str:
    """Create a temporary probe JPEG with calibrated 0..1000 X/Y coordinate rulers for Vision."""
    if Image is None or not os.path.exists(full_img_path):
        return full_img_path
    try:
        from PIL import ImageDraw, ImageFont
        base = Image.open(full_img_path).convert("RGBA")
        w, h = base.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        font = ImageFont.load_default()
        # Subtle dashed horizontal Y-ruler lines every 50 normalized units (0..1000)
        for yn in range(50, 1000, 50):
            y = int(yn / 1000.0 * h)
            is_major = (yn % 100 == 0)
            alpha = 115 if is_major else 65
            step = 24 if is_major else 36
            for x in range(0, w, step):
                d.line([(x, y), (min(w - 1, x + 10), y)], fill=(215, 35, 35, alpha), width=1)
            lbl = str(yn)
            d.rectangle([2, max(0, y - 8), 34, min(h - 1, y + 8)], fill=(215, 35, 35, 190))
            d.text((4, max(0, y - 6)), lbl, fill=(255, 255, 255, 240), font=font)
            d.rectangle([max(0, w - 36), max(0, y - 8), w - 2, min(h - 1, y + 8)], fill=(215, 35, 35, 190))
            d.text((max(2, w - 34), max(0, y - 6)), lbl, fill=(255, 255, 255, 240), font=font)
        # Subtle vertical X-ruler ticks every 100 normalized units at top/bottom margins
        for xn in range(100, 1000, 100):
            x = int(xn / 1000.0 * w)
            d.line([(x, 0), (x, 22)], fill=(25, 110, 210, 180), width=2)
            d.line([(x, max(0, h - 22)), (x, h - 1)], fill=(25, 110, 210, 180), width=2)
            d.text((x + 3, 4), str(xn), fill=(25, 110, 210, 230), font=font)
            d.text((x + 3, max(0, h - 16)), str(xn), fill=(25, 110, 210, 230), font=font)
        Image.alpha_composite(base, overlay).convert("RGB").save(out_probe_path, format="JPEG", quality=92)
        return out_probe_path
    except Exception:
        return full_img_path


def detect_table_columns_and_total_rule(im_or_path, approx_total_y: Optional[int] = None) -> Dict[str, Optional[int]]:
    """Detect leftmost `સ.નં.` column border and horizontal `અનું કુલ` divider line from raw pixels."""
    if Image is None or np is None:
        return {"table_x0": None, "total_rule_y": None}
    try:
        im = Image.open(im_or_path).convert("L") if isinstance(im_or_path, str) else im_or_path.convert("L")
        gray = np.array(im)
        h, w = gray.shape
        dark = (gray < 155).astype(np.uint8)

        # 1. Detect strong vertical table borders in main ledger band
        y_a, y_b = int(h * 0.28), int(h * 0.80)
        v_band = dark[y_a:y_b, :]
        col_frac = v_band.mean(axis=0) if v_band.size else np.zeros(w)
        v_cols = [int(x) for x in np.where(col_frac > 0.38)[0]]
        table_x0 = None
        if v_cols:
            # Merge nearby rule pixels and pick border that bounds `સ.નં.` on the left (3%..15% width)
            merged = []
            for x in v_cols:
                if not merged or x - merged[-1][-1] > 10:
                    merged.append([x])
                else:
                    merged[-1].append(x)
            centers = [sum(g) // len(g) for g in merged]
            # Prefer a vertical rule near x=8..14% (Survey left edge) or outer frame >=3%
            cands = [cx for cx in centers if int(w * 0.025) <= cx <= int(w * 0.14)]
            if cands:
                # If two borders exist (e.g. left frame 4% + Survey border 11%), 11% is inner Survey col if narrow
                table_x0 = cands[-1] if (len(cands) >= 2 and cands[-1] - cands[0] < int(w * 0.09) and cands[0] < int(w * 0.07)) else cands[0]

        # 2. Detect strong horizontal divider rule directly above `અનું કુલ`
        ry0 = max(int(h * 0.56), (approx_total_y - 90) if approx_total_y else int(h * 0.62))
        ry1 = min(int(h * 0.88), (approx_total_y + 24) if approx_total_y else int(h * 0.84))
        total_rule_y = None
        if ry1 > ry0 + 10:
            x_a, x_b = int(w * 0.12), int(w * 0.62)
            h_band = dark[ry0:ry1, x_a:x_b]
            if cv2 is not None and h_band.size:
                h_kern = np.ones((1, max(24, (x_b - x_a) // 8)), np.uint8)
                h_lines = cv2.morphologyEx(h_band, cv2.MORPH_OPEN, h_kern)
                row_scores = h_lines.mean(axis=1)
            else:
                row_scores = h_band.mean(axis=1)
            peaks = np.where(row_scores > 0.30)[0]
            if peaks.size:
                # V10.2 peak-group nearest-hint selection: group contiguous peaks so ink blocks (e.g. y=545) never beat thin rules (y=592)
                groups = []
                for p in peaks:
                    if not groups or int(p) - groups[-1][-1] > 3:
                        groups.append([int(p)])
                    else:
                        groups[-1].append(int(p))
                if approx_total_y is not None:
                    best_g = min(groups, key=lambda g: (abs((ry0 + (g[0] + g[-1]) * 0.5) - approx_total_y), len(g)))
                else:
                    thin = [g for g in groups if len(g) <= 10]
                    best_g = (thin or groups)[-1]
                total_rule_y = int(ry0 + best_g[0])
        return {"table_x0": table_x0, "total_rule_y": total_rule_y}
    except Exception:
        return {"table_x0": None, "total_rule_y": None}


def snap_boxes_with_cv_rules(
    im_or_path,
    boxes_by_id: Dict[str, Optional[List[int]]],
    doc_kind: str = "",
    approx_total_y: Optional[int] = None,
) -> Dict[str, Optional[List[int]]]:
    """Ensure `સ.નં.` isn't clipped horizontally, snap rows onto actual ink strokes, and keep body rows above `total_rule_y`."""
    if not boxes_by_id or Image is None:
        return boxes_by_id
    try:
        im = Image.open(im_or_path).convert("L") if isinstance(im_or_path, str) else im_or_path.convert("L")
        w, h = im.size
        tot_box = boxes_by_id.get("TOTAL")
        hint_tot_y = tot_box[1] if (isinstance(tot_box, (list, tuple)) and len(tot_box) == 4) else approx_total_y
        geom = detect_table_columns_and_total_rule(im, approx_total_y=hint_tot_y)
        table_x0 = geom.get("table_x0")
        total_rule_y = geom.get("total_rule_y")

        # Extract handwriting mask free of pure vertical/horizontal ruling lines
        hw_mask = None
        if np is not None:
            gray = np.array(im)
            dark = (gray < 150).astype(np.uint8)
            if cv2 is not None:
                v_lines = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((max(24, h // 22), 1), np.uint8))
                h_lines = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((1, max(28, w // 14)), np.uint8))
                hw_mask = np.clip(dark.astype(np.int16) - v_lines - h_lines, 0, 1)
            else:
                hw_mask = dark

        out = {}
        for bid, box in boxes_by_id.items():
            if not box or len(box) != 4:
                out[bid] = box
                continue
            x0, y0, x1, y1 = [int(v) for v in box]
            is_total = (bid == "TOTAL")

            # Expand left margin to include `સ.નં.` column when Vision clipped it
            if table_x0 is not None and x0 > table_x0 + 12 and x0 - table_x0 <= int(w * 0.25):
                x0 = max(0, table_x0 - 8)

            # Enforce hard barrier at `total_rule_y` so Row N never drops into `અનું કુલ`
            if not is_total and total_rule_y is not None and total_rule_y > y0 + 20:
                if y1 > total_rule_y - 3:
                    y1 = total_rule_y - 3
                if y1 <= y0 + 16:
                    y0 = max(0, y1 - 38)
            elif is_total and total_rule_y is not None and y0 < total_rule_y - 8 and y1 > total_rule_y + 10:
                y0 = max(0, total_rule_y - 4)

            # Trim trailing blank void inside a box (ignoring stray left-margin notes on 8-A ledgers)
            if hw_mask is not None and (y1 - y0) > 48:
                ix0 = max(x0, int(w * 0.20)) if (doc_kind == "FORM_8A_LEDGER" and x1 > int(w * 0.26)) else x0
                ix1 = max(ix0 + 16, min(w, x1))
                sub = hw_mask[max(0, y0):min(h, y1), ix0:ix1]
                if sub.size:
                    row_ink = sub.sum(axis=1)
                    active = np.where(row_ink >= max(2, int(0.015 * (ix1 - ix0))))[0]
                    if active.size >= 4:
                        # Keep dense ink cluster without clipping strokes
                        ny0 = max(0, y0 + int(active[0]) - 8)
                        ny1 = min(h, y0 + int(active[-1]) + 8)
                        if not is_total and total_rule_y is not None and ny1 > total_rule_y - 3:
                            ny1 = total_rule_y - 3
                        if is_total and total_rule_y is not None and ny0 < total_rule_y - 4:
                            ny0 = total_rule_y - 4
                        if ny1 - ny0 >= 28:
                            y0, y1 = ny0, ny1

            out[bid] = [max(0, x0), max(0, y0), min(w, max(x0 + 40, x1)), min(h, max(y0 + 24, y1))]
        return out
    except Exception:
        return boxes_by_id


def locate_grounded_boxes_vision(full_img_path: str, targets: List[Dict], doc_kind: str = "", provider_pref: str = "auto") -> Dict[str, Optional[List[int]]]:
    """Single Vision call using a temporary ruler-calibrated probe image + CV ink/rule snapping."""
    if not targets or not os.path.exists(full_img_path) or Image is None:
        return {}
    import vision_bridge as vb
    from vision_bridge import call as vision_call
    import guj_doc_rebuilder as gdr

    im = Image.open(full_img_path)
    img_w, img_h = im.size
    target_desc = json.dumps(
        [{"id": t["id"], "label": t.get("label", ""), "text": str(t.get("text", ""))[:100]} for t in targets[:24]],
        ensure_ascii=False,
    )
    prompt = (
        f"You are locating exact ink regions on a Gujarat revenue scan (doc_kind={doc_kind}) with 0..1000 X/Y coordinate rulers drawn on margins.\n"
        "Use the printed RED Y-ruler ticks (50..950) and BLUE X-ruler ticks (100..900) to return exact pixel-accurate `[ymin, xmin, ymax, xmax]` integers for EVERY target ID!\n"
        "CRITICAL:\n"
        "- Match EACH row target (`R1`, `R2`, ...) individually to its actual handwritten/printed text — NEVER blindly space rows evenly, watch out for blank gaps or intermediate sub-notes, and NEVER shift the last body row onto `અનું કુલ`!\n"
        "- For table rows, span HORIZONTALLY from left of the Survey No (`સ.નં.`) column through `એ.ગુ.` / `હે.આર` / `આકાર` (start `xmin` left enough to include `સ.નં.`, e.g. 30..130, NEVER clip `સ.નં.`!).\n"
        "- Scan top 0..350 for Form-7, right side 700..990 for Form-6 surveys, middle 440..640 above `નમુનો ૧૫` for Grass Card 8A, and `TOTAL` at `અનું કુલ`.\n"
        "- If a target is genuinely NOT on this page, set its value to `null`.\n"
        f"Targets:\n{target_desc}\n"
        'Example output: {"R1": [350, 110, 405, 495], "TOTAL": [745, 110, 805, 495]}'
    )
    probe_p = full_img_path + ".ruler_probe.jpg"
    img_for_vis = _build_ruler_probe_image(full_img_path, probe_p)
    try:
        try:
            prov_chain = vb.rank_providers(role="grounding", provider_pref=provider_pref)
        except Exception:
            prov_chain = ["gemini", "nim"]
        for prov in prov_chain:
            try:
                raw = vision_call(prov, img_for_vis, prompt, tier="strong")
                parsed = gdr.parse_json_tolerant(raw, allow_flat=False)
                out = {}
                t_labels = {t["id"]: t.get("label", "") for t in targets}
                t_scopes = {t["id"]: str(t.get("scope", "") or "") for t in targets}
                try:
                    import optical_stage0 as _os0
                    _grid = _os0.detect_table_grid_geometry(im)
                except Exception:
                    _os0 = None
                    _grid = {"v_cols": [], "h_rows": []}
                for t in targets:
                    tid = t["id"]
                    b1000 = parsed.get(tid)
                    is_cell = (t_scopes.get(tid) == "cell")
                    if isinstance(b1000, (list, tuple)) and len(b1000) == 4 and (not is_cell) and "row" in t_labels.get(tid, ""):
                        ym, xm, yx, xx = [float(v) for v in b1000]
                        if xx - xm < 320 and xx > 250:
                            xm = max(30.0, xm - 280.0)
                        b1000 = [ym, xm, yx, xx]
                    px = bbox1000_to_px(b1000, img_w, img_h) if b1000 else None
                    if px and is_cell:
                        area_frac = ((px[2] - px[0]) * (px[3] - px[1])) / float(max(1, img_w * img_h))
                        if area_frac > 0.12:
                            px = None  # Never accept a giant section box (>12% page) as a cell/word box!
                    if px and is_cell and _os0 is not None:
                        px = _os0.snap_cell_bbox_to_columns(px, _grid, img_w, img_h, tight_word_mode=True)
                    min_ink = 0.006 if is_cell else 0.003
                    out[tid] = px if (px and ink_ratio_in_bbox(im, px) >= min_ink) else None
                fences = detect_tsv_fences(full_img_path)
                row_only = {k: v for k, v in out.items() if t_scopes.get(k) != "cell"}
                cell_only = {k: v for k, v in out.items() if t_scopes.get(k) == "cell"}
                snapped_rows = snap_boxes_with_cv_rules(im, row_only, doc_kind=doc_kind, approx_total_y=fences.get("total_y")) if row_only else {}
                snapped_rows.update(cell_only)
                return snapped_rows
            except Exception:
                continue
    finally:
        if img_for_vis != full_img_path and os.path.exists(img_for_vis):
            try:
                os.remove(img_for_vis)
            except Exception:
                pass
    return {}
