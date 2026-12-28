#!/usr/bin/env python3
"""V11 Full-Page Forensic Zones, Mixed Guj/Eng Pipe-Table Repair, Form-6 Heir Math,
Dual-Lane Consensus Diff, Word/Token Uncertainty Extraction & Honest Page-Fidelity Scorer.
"""
import copy
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import land_math_solver as lms

EYE_NOTE_RE = re.compile(r"\[(?:EYE|PHASE2-NOTE)\s*:[^\]]*\]", re.I)
BADGE_STR_RE = re.compile(r"\s*\[(?:ALGO|PROB|HUMAN-CHECK|HUMAN-VERIFIED|MATH-FIXED|MATH-CHECK)[^\]]*\]")

FULL_PAGE_FORE_PROMPT = (
    "FULL-PAGE FORENSIC EXTRACTION (DO NOT SUMMARIZE OR DROP ANY PART OF THE SHEET!):\n"
    "- Extract EVERY physical corner, press/form serial, rubber stamp, empty box header, and right-hand officer margin:\n"
    "  * `page_forensics`: {press_line, gov_resolution, form_code, serial_no, village, taluka, district, stamp_text, stamp_date, other_rights}.\n"
    "  * Keep Gujarati + English + Gujlish mixed terms, survey slashes (`/`, `પૈ.`, `P`), codes (`R.V. 24g`, `No. 093`), and field names (`ખેતરનું નામ`) verbatim.\n"
    "  * NEVER output Markdown `|` pipes inside a single table cell string — always split columns cleanly into separate array items!\n"
    "  * Emit word/cell-level `uncertain_tokens`: `[{id, zone, field, text, alt, bbox_1000}]` for ANY single unclear digit/word/name with a TIGHT `bbox_1000: [ymin, xmin, ymax, xmax]` around ONLY that word/cell (NOT the whole wide row!)."
)


def strip_eye_and_badge_leaks(val: str) -> str:
    """Keep `[EYE: ...]` analyst notes and solver badges from leaking into legal rebuilt cells."""
    s = EYE_NOTE_RE.sub("", str(val or ""))
    s = BADGE_STR_RE.sub("", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def flatten_forensic_text(val: Any) -> str:
    """Convert raw Vision dict/list values into crisp readable Gujarati/English text (never Python `{'k': v}`)."""
    if val is None:
        return ""
    if isinstance(val, str):
        s = val.strip()
        if s.startswith("{") and ("'" in s or '"' in s) and ":" in s:
            try:
                import ast
                parsed = ast.literal_eval(s)
                if isinstance(parsed, (dict, list)):
                    return flatten_forensic_text(parsed)
            except Exception:
                pass
        return "" if s.lower() in ("none", "null", "n/a") else s
    if isinstance(val, dict):
        parts = []
        for v in val.values():
            fv = flatten_forensic_text(v)
            if fv and fv not in parts:
                parts.append(fv)
        return " | ".join(parts)
    if isinstance(val, (list, tuple)):
        parts = []
        for item in val:
            fv = flatten_forensic_text(item)
            if fv and fv not in parts:
                parts.append(fv)
        return ", ".join(parts)
    return str(val).strip()


def move_eye_notes_to_human_field(data: Dict) -> int:
    """Strip `[EYE: ...]` essays out of paper `tables` and `structured_rows.notes`, preserving them in `human_notes`."""
    if not isinstance(data, dict):
        return 0
    moved = 0
    for r in (data.get("structured_rows") or []):
        if not isinstance(r, dict):
            continue
        raw_n = str(r.get("notes") or "")
        found = EYE_NOTE_RE.findall(raw_n)
        if found:
            clean_n = EYE_NOTE_RE.sub("", raw_n)
            clean_n = re.sub(r"\s{2,}", " ", clean_n).strip()
            r["notes"] = clean_n
            prev_hn = str(r.get("human_notes") or "").strip()
            merged_hn = " ".join(x for x in [prev_hn] + found if x and x not in prev_hn).strip()
            if merged_hn:
                r["human_notes"] = merged_hn
            moved += 1
    tbls_fixed = normalize_and_fix_pipe_tables(data.get("tables"))
    tbl_changed = False
    for tbl in tbls_fixed:
        for row in tbl:
            for ci, cell in enumerate(row):
                txt = cell.get("text", "") if isinstance(cell, dict) else str(cell or "")
                if EYE_NOTE_RE.search(txt):
                    cleaned = EYE_NOTE_RE.sub("", txt)
                    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
                    if isinstance(cell, dict):
                        cell["text"] = cleaned
                    else:
                        row[ci] = cleaned
                    moved += 1
                    tbl_changed = True
    if tbls_fixed and (tbl_changed or moved > 0):
        data["tables"] = tbls_fixed
    return moved


def load_colab_stage0_artifacts(archive_dir: str) -> Dict[str, Any]:
    """Load optional Colab T4 `surya_layout.json` and `chandra_ocr.json` from `optical_archive/<doc_id>/`."""
    out: Dict[str, Any] = {"surya": None, "chandra": None}
    if not archive_dir or not os.path.isdir(archive_dir):
        return out
    sp = os.path.join(archive_dir, "surya_layout.json")
    cp = os.path.join(archive_dir, "chandra_ocr.json")
    if os.path.exists(sp):
        try:
            sd = json.load(open(sp, encoding="utf-8"))
            if isinstance(sd, dict):
                out["surya"] = sd
        except Exception:
            pass
    if os.path.exists(cp):
        try:
            cd = json.load(open(cp, encoding="utf-8"))
            if isinstance(cd, dict):
                out["chandra"] = cd
        except Exception:
            pass
    return out


def normalize_cell_str(cell: Any) -> str:
    if isinstance(cell, dict):
        return str(cell.get("text", "") or "").strip()
    return str(cell or "").strip()


def _row_logical_width(row: List[Any]) -> int:
    tot = 0
    for c in row:
        tot += int(c.get("colspan", 1)) if isinstance(c, dict) else 1
    return tot


def normalize_and_fix_pipe_tables(raw_tables: Any) -> List[List[Any]]:
    """Repair Vision Markdown-pipe cells (`| 1999 | Bhikha |`) and equalize column counts per table."""
    if not raw_tables:
        return []
    tables_in: List[List[List[Any]]] = []
    if isinstance(raw_tables, list):
        if raw_tables and all(isinstance(r, list) and (not r or not isinstance(r[0], list)) for r in raw_tables):
            # Might be a single 2D table `[row1, row2, ...]` OR list containing empty/mixed rows
            if any(isinstance(x, dict) for x in raw_tables):
                for item in raw_tables:
                    if isinstance(item, dict) and isinstance(item.get("rows"), list):
                        tables_in.append(item["rows"])
            else:
                tables_in.append(raw_tables)
        else:
            for item in raw_tables:
                if isinstance(item, dict) and isinstance(item.get("rows"), list):
                    tables_in.append(item["rows"])
                elif isinstance(item, list) and item:
                    tables_in.append(item)

    fixed_tables: List[List[Any]] = []
    for tbl in tables_in:
        if not isinstance(tbl, list) or not tbl:
            continue
        cleaned_rows: List[List[Any]] = []
        for row in tbl:
            if not isinstance(row, list) or not row:
                continue
            new_row: List[Any] = []
            for cell in row:
                if isinstance(cell, dict):
                    txt = str(cell.get("text", "") or "").strip()
                    if "|" in txt and not txt.startswith("[") and int(cell.get("colspan", 1)) == 1:
                        parts = [p.strip() for p in txt.strip("|").split("|")]
                        if len(parts) >= 2 and any(parts):
                            for p in parts:
                                nc = dict(cell)
                                nc["text"] = p
                                new_row.append(nc)
                            continue
                    nc = dict(cell)
                    nc["text"] = txt.strip("|").strip() if txt.startswith("|") or txt.endswith("|") else txt
                    new_row.append(nc)
                else:
                    txt = str(cell or "").strip()
                    if "|" in txt and not txt.startswith("["):
                        parts = [p.strip() for p in txt.strip("|").split("|")]
                        if len(parts) >= 2 and any(parts):
                            new_row.extend(parts)
                            continue
                    new_row.append(txt.strip("|").strip() if txt.startswith("|") or txt.endswith("|") else txt)
            if new_row and any(normalize_cell_str(c) for c in new_row):
                cleaned_rows.append(new_row)
        if not cleaned_rows:
            continue
        # Remove trailing empty-number ruler rows or equalize ragged columns up to header/body modal width
        max_w = max(_row_logical_width(r) for r in cleaned_rows)
        hdr_w = _row_logical_width(cleaned_rows[0])
        target_w = hdr_w if hdr_w >= 4 and sum(1 for r in cleaned_rows if _row_logical_width(r) == hdr_w) >= 1 else max_w
        # Trim pure-integer ruler footer/header overflow past actual content if body is strictly narrower
        if target_w == max_w and len(cleaned_rows) >= 3:
            body_max = max(_row_logical_width(r) for r in cleaned_rows[2:] if _row_logical_width(r) < max_w) if any(_row_logical_width(r) < max_w for r in cleaned_rows[2:]) else max_w
            if body_max >= 4 and max_w - body_max >= 3:
                hdr_vals = [normalize_cell_str(c) for c in cleaned_rows[1]]
                if all(re.fullmatch(r"[0-9૦-૯]+", v) for v in hdr_vals[-3:] if v):
                    cleaned_rows[1] = cleaned_rows[1][:body_max]
                    target_w = max(_row_logical_width(r) for r in cleaned_rows)

        norm_rows: List[List[Any]] = []
        for r in cleaned_rows:
            cur_w = _row_logical_width(r)
            if cur_w < target_w:
                r = list(r) + [""] * (target_w - cur_w)
            norm_rows.append(r)
        fixed_tables.append(norm_rows)
    return fixed_tables


def build_v11_kind_overlay(doc_kind: str) -> str:
    """Extended full-page forensics instructions appended cleanly to `doc_grounding.get_kind_prompt_overlay`."""
    if doc_kind == "FORM_7_12":
        return (
            FULL_PAGE_FORE_PROMPT + "\n"
            "FORM 7/12 FULL-PAGE FORENSICS RULES:\n"
            "- NEVER skip top corners or secondary boxes: extract press date (`G.P., Rjt.—12-82`), form (`R.V. 24g / આ. વ. ૨૪ જી`), serial `No.`, `ખેતરનું નામ` (`નવા કુવા ની વાડી`), `મોજે/તાલુકો/સીલ`, `સત્તા પ્રકાર`, AND `બીજા હક્કો` into `page_forensics` + `form7`.\n"
            "- In `form7`: include `land_classes` list for `૧ જરાયત`, `૨ બાગાયત`, `૩ ક્યારી`, `કુલ`, `પોત ખરાબ વર્ગ અ/બ` (even if 0/blank) and `tenant_box` (`ગણોતિયા વિગત`).\n"
            "- Distinguish TOP `form7` vs BOTTOM `form12`: read each row independently! On 1983 sheets, top area may read `0-22-25` while bottom crop columns read `0-22-26` — report ACTUAL ink per zone without copying top digits over bottom ink!\n"
            "- In `form12_crops`, capture ALL 14 Form-12 columns where visible (`year, farmer, season, pradhan_mix, gaun_crop, area_pit_ha, area_kapit_ha, fallow_type, fallow_area, irrigation_source, trees_info, cultivation_method, remarks, bbox_1000`)."
        )
    if doc_kind == "FORM_6_MUTATION":
        return (
            FULL_PAGE_FORE_PROMPT + "\n"
            "FORM 6 MUTATION FULL-PAGE FORENSICS RULES:\n"
            "- Decompose ALL 4 physical columns carefully:\n"
            "  1) `left_nondh_no`: leftmost entry/serial number.\n"
            "  2) `top_narrative` & `bottom_narrative`: verbatim Gujarati narrative paragraphs.\n"
            "  3) `heir_groups`: for unboxed Varsai splits (`૧) ... ૨) ...`), extract EACH heir `{heir_label, heir_name, guardian, items: [{no, survey, area_ag, field_type, bbox_1000}], subtotal_ag, subtotal_bbox_1000}` plus `grand_total_ag` (e.g. `૨૧-૫` + `૨૧-૯` = `૪૨-૧૪`). Check column math (`100/3: ૯-૦૫` vs `૭-૦૫`) carefully against subtotals!\n"
            "  4) `mid_survey_check_col` AND `right_officer_col`: `{header, officer_note, status_word (e.g. મંજુર), officer_date (e.g. ૨૨/૭/૭૧), signatures_present}` on the far right (`x=650..990`).\n"
            "- Ignore any browser print footer (`ભાવ રૂપિયા...`, `Top`) completely."
        )
    return FULL_PAGE_FORE_PROMPT + "\n- Preserve EVERY visible header, stamp, person/survey name, date, margin endorsement, and prose/table structure."


def validate_form6_heir_splits(form6_data: Dict) -> Dict:
    """Validate unboxed Form-6 Varsai heir lists against subtotals and grand total (Base-40 A-G)."""
    if not isinstance(form6_data, dict):
        return {"status": "SKIP"}
    groups = form6_data.get("heir_groups") or []
    if not isinstance(groups, list) or not groups:
        return {"status": "SKIP"}

    rep_groups = []
    sub_sum_g = 0
    sub_declared_g = 0
    all_sub_ok = True

    for gi, g in enumerate(groups, 1):
        if not isinstance(g, dict):
            continue
        items = g.get("items") or []
        item_g = 0
        parsed_items = []
        for it in items:
            if not isinstance(it, dict):
                continue
            ag_s = str(it.get("area_ag") or it.get("area") or "").strip()
            pag = lms.parse_ag(ag_s)
            if pag:
                item_g += lms.ag_to_guntha(*pag)
            parsed_items.append({"survey": it.get("survey", ""), "area_ag": ag_s, "parsed": pag, "bbox_1000": it.get("bbox_1000")})

        decl_s = str(g.get("subtotal_ag") or "").strip()
        decl_pag = lms.parse_ag(decl_s)
        decl_g = lms.ag_to_guntha(*decl_pag) if decl_pag else None
        sub_sum_g += item_g
        if decl_g is not None:
            sub_declared_g += decl_g
        diff_g = (item_g - decl_g) if decl_g is not None else None
        hints = []
        if diff_g and abs(diff_g) > 0:
            all_sub_ok = False
            # Look for single digit confusion in an item's acres/gunthas explaining the exact guntha delta
            for pi in parsed_items:
                if not pi["parsed"]:
                    continue
                pa, pg = pi["parsed"]
                need_g = (pa * 40 + pg) - diff_g
                if need_g >= 0:
                    ta, tg = lms.guntha_to_ag(need_g)
                    if lms.confusion_score(f"{pa}{pg:02d}", f"{ta}{tg:02d}") >= 0.65:
                        hints.append({
                            "survey": pi["survey"],
                            "read": f"{pa}-{pg:02d}",
                            "math_candidate": f"{ta}-{tg:02d}",
                            "bbox_1000": pi["bbox_1000"],
                        })
        rep_groups.append({
            "heir": g.get("heir_name") or f"Heir#{gi}",
            "items_sum_ag": "%d-%02d" % lms.guntha_to_ag(item_g),
            "declared_subtotal_ag": decl_s,
            "diff_guntha": diff_g,
            "digit_hints": hints,
        })

    gt_s = str(form6_data.get("grand_total_ag") or "").strip()
    gt_pag = lms.parse_ag(gt_s)
    gt_g = lms.ag_to_guntha(*gt_pag) if gt_pag else None
    gt_diff = (sub_sum_g - gt_g) if gt_g is not None else None
    status = "PASS" if (all_sub_ok and (gt_diff in (None, 0))) else "MISMATCH"
    return {
        "status": status,
        "groups": rep_groups,
        "all_items_sum_ag": "%d-%02d" % lms.guntha_to_ag(sub_sum_g),
        "declared_subtotals_sum_ag": "%d-%02d" % lms.guntha_to_ag(sub_declared_g) if sub_declared_g else "",
        "grand_total_ag": gt_s,
        "grand_diff_guntha": gt_diff,
    }


def _norm_cmp(val: Any) -> str:
    s = lms.normalize_digits(strip_eye_and_badge_leaks(str(val or "")))
    return re.sub(r"[\s.\-=/,|]+", "", s).lower()


def diff_consensus_docs(primary: Dict, secondary: Dict) -> Dict:
    """Compare Primary vs Co-Worker Vision extractions cleanly; emit token-level conflicts for Arbiter/Excel."""
    if not isinstance(primary, dict) or not isinstance(secondary, dict):
        return {"agreement": 1.0, "conflicts": []}

    conflicts: List[Dict] = []
    checks = 0
    matches = 0

    def _cmp_field(zone: str, field: str, va: Any, vb: Any, bbox=None):
        nonlocal checks, matches
        sa, sb = str(va or "").strip(), str(vb or "").strip()
        if not sa or not sb:
            if sa and not sb:
                conflicts.append({"zone": zone, "field": field, "val_a": sa, "val_b": "[EMPTY]", "bbox_1000": bbox})
            return
        checks += 1
        if _norm_cmp(sa) == _norm_cmp(sb):
            matches += 1
        else:
            conflicts.append({"zone": zone, "field": field, "val_a": sa, "val_b": sb, "bbox_1000": bbox})

    _cmp_field("header", "title", primary.get("title"), secondary.get("title"))
    _cmp_field("header", "date", primary.get("date"), secondary.get("date"))
    _cmp_field("header", "holder_name", primary.get("holder_name"), secondary.get("holder_name"))
    f6a, f6b = primary.get("form6_forensics") or {}, secondary.get("form6_forensics") or {}
    if isinstance(f6a, dict) and isinstance(f6b, dict) and (f6a or f6b):
        _cmp_field("form6", "grand_total_ag", f6a.get("grand_total_ag"), f6b.get("grand_total_ag"))
        ra, rb = f6a.get("right_officer_col") or {}, f6b.get("right_officer_col") or {}
        if isinstance(ra, dict) and isinstance(rb, dict):
            _cmp_field("form6", "officer_date", ra.get("officer_date"), rb.get("officer_date"))
    pf_a, pf_b = primary.get("page_forensics") or {}, secondary.get("page_forensics") or {}
    for fk in ("village", "taluka", "serial_no", "field_name", "other_rights"):
        _cmp_field("page_forensics", fk, pf_a.get(fk), pf_b.get(fk))

    f7a, f7b = primary.get("form7") or {}, secondary.get("form7") or {}
    if isinstance(f7a, dict) and isinstance(f7b, dict):
        b7 = f7a.get("bbox_1000") or f7b.get("bbox_1000")
        for fk in ("survey", "hissa", "field_name", "cultivable_ha", "total_ha", "total_ag", "aakar", "occupants", "other_rights"):
            _cmp_field("form7", fk, f7a.get(fk), f7b.get(fk), bbox=b7)

    c12a, c12b = primary.get("form12_crops") or [], secondary.get("form12_crops") or []
    for idx in range(min(len(c12a), len(c12b))):
        if isinstance(c12a[idx], dict) and isinstance(c12b[idx], dict):
            bc = c12a[idx].get("bbox_1000") or c12b[idx].get("bbox_1000")
            for fk in ("year", "farmer", "crop", "area_ha", "area_ag"):
                _cmp_field("form12_crops", f"row{idx + 1}.{fk}", c12a[idx].get(fk), c12b[idx].get(fk), bbox=bc)

    sra, srb = primary.get("structured_rows") or [], secondary.get("structured_rows") or []
    for idx in range(min(len(sra), len(srb))):
        if isinstance(sra[idx], dict) and isinstance(srb[idx], dict):
            br = sra[idx].get("bbox_1000") or srb[idx].get("bbox_1000")
            for fk in ("survey", "ag", "ha", "aakar"):
                _cmp_field("structured_rows", f"row{idx + 1}.{fk}", sra[idx].get(fk), srb[idx].get(fk), bbox=br)

    agreement = round(matches / float(max(1, checks)), 3) if checks else 1.0
    return {"agreement": agreement, "checks": checks, "conflicts": conflicts}


def extract_uncertain_tokens(data: Dict, doc_kind: str = "") -> List[Dict]:
    """Collect word/cell-level uncertain tokens across ALL zones & doc kinds (incl. GENERAL_PROSE_OR_TABLE)."""
    tokens: List[Dict] = []
    seen = set()

    def _add(zone: str, field: str, row_idx: int, text: str, alt: str = "-", bbox=None, label: str = ""):
        key = (zone, field, row_idx, str(text)[:60])
        if key in seen:
            return
        seen.add(key)
        tokens.append({
            "field_id": f"{zone}_{row_idx}_{field}",
            "target_scope": "cell",
            "zone": zone,
            "field": f"{zone} #{row_idx} ({field})",
            "col": field,
            "row_idx": row_idx,
            "survey": label or f"{zone}#{row_idx}",
            "raw": str(text),
            "top1": str(text),
            "runner_up": str(alt or "-"),
            "top1_conf": 0.52,
            "bbox_1000": bbox if (isinstance(bbox, (list, tuple)) and len(bbox) == 4) else None,
            "status": "UNCERTAIN_NEEDS_REVIEW",
        })

    # 1. Explicit token-level `uncertain_tokens` emitted by V11 prompts or Moderator
    for idx, ut in enumerate(data.get("uncertain_tokens") or [], 1):
        if isinstance(ut, dict) and ut.get("text"):
            _add(
                str(ut.get("zone") or doc_kind or "token"),
                str(ut.get("field") or f"tok{idx}"),
                idx,
                str(ut.get("text")),
                str(ut.get("alt") or "-"),
                ut.get("bbox_1000"),
                label=str(ut.get("field") or ut.get("text"))[:24],
            )

    # 2. Scan structured dicts + lists (`form7`, `form12_crops`, `affected_surveys`, `form6_forensics`, `page_forensics`)
    f7 = data.get("form7")
    if isinstance(f7, dict):
        for k, v in f7.items():
            if k not in ("bbox_1000", "crop_box", "algo_raw") and "[UNCERTAIN" in str(v):
                _add("form7", k, 1, str(v), "-", f7.get("cell_bboxes", {}).get(k) if isinstance(f7.get("cell_bboxes"), dict) else f7.get("bbox_1000"), label=str(f7.get("survey") or k))

    for sec in ("form12_crops", "affected_surveys"):
        for idx, item in enumerate(data.get(sec) or [], 1):
            if not isinstance(item, dict):
                continue
            for k, v in item.items():
                if k not in ("bbox_1000", "crop_box", "algo_raw") and "[UNCERTAIN" in str(v):
                    _add(sec, k, idx, str(v), "-", item.get("bbox_1000"), label=str(item.get("survey") or item.get("year") or k))

    # 3. Scan freeform `paragraphs` & `tables` so Random/General/GrassCard uncertain phrases ALWAYS reach review
    for pi, p in enumerate(data.get("paragraphs") or [], 1):
        ps = str(p or "")
        for um in re.finditer(r"\[UNCERTAIN:\s*([^\]]+)\]", ps):
            _add("paragraphs", f"p{pi}", pi, um.group(0), "-", None, label=um.group(1)[:22])

    for ti, row in enumerate((normalize_and_fix_pipe_tables(data.get("tables")) or [[]])[0], 1):
        for ci, cell in enumerate(row):
            cs = normalize_cell_str(cell)
            if "[UNCERTAIN" in cs:
                _add("tables", f"r{ti}c{ci + 1}", ti, cs, "-", None, label=cs[:22])

    return tokens


def compute_page_fidelity(data: Dict, doc_kind: str = "", qa_verdict: str = "") -> Dict:
    """Honest V11 Full-Page Fidelity Scorecard (0..100%) — detects dropped zones, collapsed columns, or unverified QA."""
    flags: List[str] = []
    pf = data.get("page_forensics") if isinstance(data.get("page_forensics"), dict) else {}
    hm = data.get("header_meta") if isinstance(data.get("header_meta"), dict) else {}
    qa_eff = str(qa_verdict or (data.get("_meta") or {}).get("qa") or "SKIPPED")

    # 1. Forensics Corners / Stamps / Jurisdiction (20 pts)
    fore_pts = 0
    has_press = bool(pf.get("press_line") or pf.get("form_code") or pf.get("serial_no") or hm.get("form_code"))
    has_loc = bool(pf.get("village") or hm.get("village") or pf.get("stamp_text") or data.get("stamps_note"))
    if has_press:
        fore_pts += 10
    elif doc_kind in ("FORM_7_12", "FORM_8A_LEDGER", "FORM_6_MUTATION"):
        flags.append("MISSING_PRESS_OR_FORM_CODE")
    if has_loc:
        fore_pts += 10
    elif doc_kind in ("FORM_7_12", "FORM_6_MUTATION"):
        flags.append("MISSING_VILLAGE_OR_SEAL")

    # 2. Full Schema & Columns Preserved (30 pts)
    col_pts = 30
    tbls = data.get("tables") or []
    flat_tbls = json.dumps(tbls, ensure_ascii=False)
    if re.search(r'"[^"\[\]]*\|[^"\[\]]*"', flat_tbls):
        col_pts -= 12
        flags.append("BROKEN_PIPE_CELLS_IN_TABLE")
    if doc_kind == "FORM_7_12":
        f7 = data.get("form7") or {}
        f12 = data.get("form12_crops") or []
        norm_tbls = normalize_and_fix_pipe_tables(tbls)
        is_crop12_sheet = bool(re.search(r"નમૂન[ાો]\s*નં(?:બર)?\.?\s*૧૨", str(data.get("title") or ""))) and "૭" not in str(data.get("title") or "")
        has_crop_tbl_rows = False
        for t in norm_tbls:
            hdr_j = " ".join(normalize_cell_str(c) for r in t[:2] for c in r)
            if any(k in hdr_j for k in ("વર્ષ", "ખેડૂત", "પાક", "વાવેતર")) and len(t) >= 2:
                # Verify body row actually holds content (not empty header-only shell)
                if any(any(normalize_cell_str(c) for c in row) for row in t[1:] if not all(re.fullmatch(r"[\s૦-૯0-9]+", normalize_cell_str(c)) for c in row if normalize_cell_str(c))):
                    has_crop_tbl_rows = True
                    break
        if isinstance(f7, dict) and f7 and not is_crop12_sheet and not (pf.get("other_rights") or f7.get("other_rights")):
            col_pts -= 6
            flags.append("F7_MISSING_OTHER_RIGHTS")
        if (not is_crop12_sheet) and (not f12) and (not has_crop_tbl_rows):
            col_pts -= 20
            flags.append("FORM7_12_MISSING_FORM12_CROPS")
        elif f12 and isinstance(f12, list) and isinstance(f12[0], dict):
            rich_cols = any(f12[0].get(k) for k in ("pradhan_mix", "gaun_crop", "irrigation_source", "trees_info", "cultivation_method", "area_pit_ha", "area_kapit_ha"))
            if not rich_cols and not any(len(r) >= 8 for t in norm_tbls for r in t[:2]):
                col_pts -= 12
                flags.append("COLLAPSED_FORM12_14_COLS")
    elif doc_kind == "FORM_6_MUTATION":
        f6f = data.get("form6_forensics") if isinstance(data.get("form6_forensics"), dict) else {}
        if not (f6f.get("right_officer_col") and (f6f["right_officer_col"].get("status_word") or f6f["right_officer_col"].get("officer_date"))):
            col_pts -= 15
            flags.append("FORM6_MISSING_RIGHT_OFFICER_COL")
        if not f6f.get("heir_groups") and not data.get("affected_surveys"):
            col_pts -= 15
            flags.append("FORM6_MISSING_HEIR_SPLITS")
        if isinstance(f6f.get("heir_math_audit"), dict) and f6f["heir_math_audit"].get("status") == "MISMATCH":
            col_pts -= 12
            flags.append("FORM6_HEIR_MATH_MISMATCH")

    # 3. Math & Sync Fidelity (25 pts)
    sync_pts = 25
    sr = data.get("structured_rows") or []
    if sr and normalize_and_fix_pipe_tables(tbls):
        t0 = normalize_and_fix_pipe_tables(tbls)[0]
        body_blob = json.dumps(t0, ensure_ascii=False)
        for r in sr:
            sv = strip_eye_and_badge_leaks(r.get("survey", ""))
            if "[HUMAN-VERIFIED" in str(r.get("proof_status", "")) and sv and lms.normalize_digits(sv) not in lms.normalize_digits(body_blob):
                sync_pts -= 12
                flags.append("HUMAN_ROWS_NOT_SYNCED_TO_TABLE")
                break
        if EYE_NOTE_RE.search(body_blob):
            sync_pts -= 8
            flags.append("ANALYST_EYE_LEAK_IN_TABLE")

    # 4. Word/Cell BBox Grounding (15 pts)
    grd_pts = 15
    u_toks = extract_uncertain_tokens(data, doc_kind)
    missing_boxes = sum(1 for u in u_toks if not u.get("bbox_1000"))
    if u_toks and missing_boxes == len(u_toks):
        grd_pts -= 10
        flags.append("UNCERTAIN_TOKENS_LACK_BBOX")

    # 5. Visual Diff QA Verified (10 pts)
    if doc_kind == "CANAL_LIST":
        has_holder_col = any(
            isinstance(r, dict) and str(r.get("holder") or r.get("owner") or "").strip()
            for r in (data.get("structured_rows") or [])
        ) or any(
            "નામ" in normalize_cell_str(c) or "ખાતેદાર" in normalize_cell_str(c)
            for t in normalize_and_fix_pipe_tables(tbls)
            for r in t[:2]
            for c in r
        )
        if not has_holder_col:
            col_pts -= 8
            flags.append("CANAL_MISSING_HOLDER_NAMES")

    qa_pts = 10 if qa_eff.upper() == "PASS" else 0
    if qa_pts == 0:
        flags.append(f"VISUAL_QA_{qa_eff.upper()}")

    score = max(0, min(100, fore_pts + max(0, col_pts) + max(0, sync_pts) + max(0, grd_pts) + qa_pts))
    return {"score": score, "flags": flags, "qa": qa_eff, "uncertain_count": len(u_toks)}
