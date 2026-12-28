#!/usr/bin/env python3
"""Neuro-Symbolic Gujarat Revenue Math & Constraint Solver.

Enforces deterministic domain laws on 8A / 7-12 / Promulgation extractions:
- 1 Acre = 40 Guntha, 1 Guntha = 101.171 sq.m, 1 Hectare = 100 Are = 10,000 sq.m
- Horizontal unit check: `એ.ગુ.` <-> `હેક.આર` within tolerance
- Vertical base-40 (`એ.ગુ.`), base-100 (`હેક.આર`), and decimal (`આકાર`) closure
- Strict numeric/survey validator rejecting OCR alpha noise (`G.Y0`, `S2P3`, `EEP3`)
- Cursive confusion hypothesis generator for targeted 3x zoom re-verification
"""
import re
from typing import Dict, List, Optional, Tuple

GUJ_DIGITS = "૦૧૨૩૪૫૬૭૮૯"
ASCII_DIGITS = "0123456789"
DEV_DIGITS = "०१२३४५६७८९"
TO_ASCII = str.maketrans(GUJ_DIGITS + DEV_DIGITS, ASCII_DIGITS * 2)
TO_GUJ = str.maketrans(ASCII_DIGITS + DEV_DIGITS, GUJ_DIGITS * 2)

# Known cursive Gujarati / Latin OCR confusion neighbors
CONFUSION = {
    "1": {"2", "7", "9", "l"},
    "2": {"1", "7", "5", "3"},
    "3": {"2", "6", "9"},
    "4": {"8", "6"},
    "5": {"6", "2", "s", "S"},
    "6": {"5", "9", "4", "s", "S", "c", "C"},
    "7": {"1", "2"},
    "8": {"4", "9", "0"},
    "9": {"6", "3", "8", "e", "E"},
    "0": {"8", "o", "O"},
}

TAG_STRIP_RE = re.compile(r"\[(?:STRUCK|UNCERTAIN|MATH-FIXED|MATH-CHECK|ALGO|PROB|HUMAN-CHECK|HUMAN\+ALGO|REDACTED_[A-Z0-9]+):?\s*[^\]]*\]")


def normalize_digits(val: str) -> str:
    """Convert Gujarati and accidental Devanagari digits to ASCII digits."""
    return str(val or "").translate(TO_ASCII)


def to_gujarati_digits(val: str) -> str:
    """Convert ASCII/Devanagari digits to Gujarati numerals."""
    return str(val or "").translate(TO_GUJ)


def active_only(val: str) -> str:
    """Return only active text outside [STRUCK: ...] / [ALGO ...%] / [UNCERTAIN: ...] annotations."""
    s = re.sub(r"\[(?:STRUCK|ALGO|PROB|HUMAN-CHECK|HUMAN\+ALGO)[^\]]*\]", " ", str(val or ""))
    s = re.sub(r"\[(?:UNCERTAIN|MATH-FIXED|MATH-CHECK):([^\]]*)\]", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def validate_numeric_cell(val: str, allow_p: bool = False) -> bool:
    """Validate land-table numeric/survey cells cleanly (reject alpha noise like G.Y0 / S2P3 / EEP3)."""
    s = active_only(str(val or "")).strip()
    if not s or s in ("[UNCERTAIN]", "[UNREADABLE]", "[STRUCK]", "-"):
        return True
    norm = normalize_digits(s)
    # Reject accidental prose tags or stray unicode boxes
    if "\u25a1" in s or "\ufffd" in s:
        return False
    if allow_p:
        # Gujarat survey no. MUST start with a digit (never S2P3, EEP3, G.Y0)
        # Allows forms like 62p3/1, 62 P3/1, 62|3, 100/P1/2, 76/2, 37, 62/3 પૈ, ૯૯,૨ પૈ
        clean = re.sub(r"\s+", "", norm)
        return bool(re.match(r"^\(?\d+(?:[/\-|,]?(?:[Pp]\d*|\d+|પૈ(?:કી)?))*\)?$", clean))
    # Numeric area/currency cell: NO Latin letters at all; only digits and numeric separators
    if re.search(r"[A-Za-z\u0A85-\u0AE5]", norm):
        return False
    return bool(re.match(r"^[\d\-\./=,\"\s₹]+$", norm))


def alpha_garbage_caught(cells: List[str], allow_p: bool = False) -> List[str]:
    """Return any numeric/survey cells failing strict validation."""
    return [c for c in cells if not validate_numeric_cell(c, allow_p=allow_p)]


def ag_to_guntha(acres: int, guntha: int) -> int:
    return acres * 40 + guntha


def guntha_to_ag(total_guntha: int) -> Tuple[int, int]:
    total_guntha = max(0, int(round(total_guntha)))
    return total_guntha // 40, total_guntha % 40


def guntha_sqm(guntha: float) -> float:
    return guntha * 101.171


def bigha_to_guntha(bigha: float, guntha_per_bigha: float = 18.0) -> float:
    """Convert Bigha to Guntha (Saurashtra/Bhavnagar standard = 18 Guntha/Bigha)."""
    return float(bigha) * float(guntha_per_bigha)


def guntha_to_bigha(guntha: float, guntha_per_bigha: float = 18.0) -> float:
    """Convert Guntha to Bigha (default Saurashtra 18 Guntha = 1 Bigha)."""
    return round(float(guntha) / max(1.0, float(guntha_per_bigha)), 4)


def bigha_to_sqm(bigha: float, guntha_per_bigha: float = 18.0) -> float:
    return guntha_sqm(bigha_to_guntha(bigha, guntha_per_bigha))


def is_true_ha_format(val: str) -> bool:
    """True only for 3-part Hectare-Are-Sqm ('0-44-52') or 4-decimal Hectares ('0.4452')."""
    s = normalize_digits(active_only(val)).strip()
    return bool(re.search(r"\b\d+\s*-\s*\d{2}\s*-\s*\d{2}\b", s) or re.search(r"\b\d+\.\d{4}\b", s))


def ha_are_sqm(ha: int, are: int, sqm: int = 0) -> int:
    return ha * 10000 + are * 100 + sqm


def parse_ag(val: str) -> Optional[Tuple[int, int]]:
    """Parse Acre-Guntha string ('૧/૦૪', '2/08', '1-04', '9=5', '21-5') into (acres, gunthas)."""
    s = normalize_digits(active_only(val))
    # Never misread leading digits of a 3-part Hectare-Are-Sqm ('0-22-53') or 4-decimal Ha ('0.4452') as A-G
    s_ag = re.sub(r"\b\d+\s*[/\-.]\s*\d{1,2}\s*[/\-.]\s*\d{1,2}\b", " ", s)
    s_ag = re.sub(r"\b\d+\.\d{4}\b", " ", s_ag)
    m = re.search(r"(\d+)\s*[/\-=.\s]\s*(\d{1,2})", s_ag)
    if not m:
        return None
    a, g = int(m.group(1)), int(m.group(2))
    if g >= 40:
        return None
    return a, g


def parse_ha(val: str) -> Optional[Tuple[int, int, int, int]]:
    """Parse Hectare-Are-Sqm ('0-44-52' or '0.4452') into (ha, are, sqm, total_sqm)."""
    s = normalize_digits(active_only(val))
    m = re.search(r"(\d+)\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})", s)
    if m:
        ha, are, sqm = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if are < 100 and sqm < 100:
            return ha, are, sqm, ha_are_sqm(ha, are, sqm)
    m_dec = re.search(r"\b(\d+)\.(\d{4})\b", s)
    if m_dec:
        ha = int(m_dec.group(1))
        frac = m_dec.group(2)
        are, sqm = int(frac[:2]), int(frac[2:])
        return ha, are, sqm, ha_are_sqm(ha, are, sqm)
    return None


def parse_decimal(val: str) -> Optional[float]:
    """Parse rupee/aakar string ('3.26', '4.6', '૩=૨૬', '50/48') into float."""
    s = normalize_digits(active_only(val)).replace(",", "")
    m_dot = re.search(r"\b(\d+)\.(\d+)\b", s)
    if m_dot:
        return round(float(f"{m_dot.group(1)}.{m_dot.group(2)}"), 2)
    m_sep = re.search(r"(\d+)\s*([\-=/])\s*(\d{1,2})", s)
    if m_sep:
        return float(f"{int(m_sep.group(1))}.{int(m_sep.group(3)):02d}")
    m_int = re.search(r"\b(\d+)\b", s)
    return float(m_int.group(1)) if m_int else None


def confusion_score(raw_norm: str, cand_norm: str) -> float:
    """Estimate normalized similarity between OCR read and candidate via Gujarati cursive confusion."""
    r = re.sub(r"\D", "", normalize_digits(raw_norm))
    c = re.sub(r"\D", "", normalize_digits(cand_norm))
    if not r or not c or len(r) != len(c):
        return 0.0
    pts = 0.0
    for ch_r, ch_c in zip(r, c):
        if ch_r == ch_c:
            pts += 1.0
        elif ch_c in CONFUSION.get(ch_r, set()) or ch_r in CONFUSION.get(ch_c, set()):
            pts += 0.8
    return round(pts / len(r), 3)


def horizontal_check(ag_val, ha_val, tol_pct: float = 8.0) -> Dict:
    """Check whether Acre-Guntha matches Hectare-Are-Sq.m within tolerance."""
    if isinstance(ag_val, tuple):
        ag = ag_val
        raw_ag = f"{ag[0]}/{ag[1]:02d}"
    else:
        ag = parse_ag(str(ag_val))
        raw_ag = str(ag_val)

    if isinstance(ha_val, tuple):
        ha_t = (*ha_val, ha_are_sqm(*ha_val)) if len(ha_val) == 3 else ha_val
    else:
        ha_t = parse_ha(str(ha_val))

    if not ag or not ha_t:
        return {"status": "UNPARSED", "raw_ag": raw_ag, "raw_ha": str(ha_val)}

    exp_sqm = guntha_sqm(ag_to_guntha(*ag))
    act_sqm = ha_t[3]
    diff_pct = round(abs(exp_sqm - act_sqm) / max(1.0, act_sqm) * 100.0, 2)

    tgt_a, tgt_g = guntha_to_ag(round(act_sqm / 101.171))
    target_ascii = f"{tgt_a}/{tgt_g:02d}"
    target_guj = to_gujarati_digits(target_ascii)
    # Bidirectional target Ha from AG (useful when AG like 4/09 is clean and Ha digits like 1-90-90 vs 1-70-70 drifted)
    exp_ha_int = int(round(exp_sqm))
    eh, rem = exp_ha_int // 10000, exp_ha_int % 10000
    ea, es = rem // 100, rem % 100
    target_ha_ascii = f"{eh}-{ea:02d}-{es:02d}"
    target_ha_guj = to_gujarati_digits(target_ha_ascii)
    c_score = confusion_score(f"{ag[0]}{ag[1]:02d}", f"{tgt_a}{tgt_g:02d}")
    return {
        "expected_sqm": round(exp_sqm, 1),
        "actual_sqm": act_sqm,
        "diff_pct": diff_pct,
        "target_ag": target_guj,
        "target_ag_ascii": target_ascii,
        "target_ha": target_ha_guj,
        "target_ha_ascii": target_ha_ascii,
        "confusion_score": c_score,
        "status": "PASS" if diff_pct <= tol_pct else "MISMATCH",
    }


def vertical_ag(rows: List, total) -> Dict:
    parsed_rows = [parse_ag(r) if not isinstance(r, tuple) else r for r in rows]
    valid = [r for r in parsed_rows if r is not None]
    tot = parse_ag(total) if not isinstance(total, tuple) else total
    if not tot or len(valid) != len(rows) or not rows:
        return {"status": "UNPARSED", "parsed": len(valid), "expected_rows": len(rows)}
    s_g = sum(ag_to_guntha(a, g) for a, g in valid)
    t_g = ag_to_guntha(*tot)
    sa, sg = guntha_to_ag(s_g)
    return {
        "sum_guntha": s_g,
        "total_guntha": t_g,
        "sum_ag": f"{sa}/{sg:02d}",
        "diff": s_g - t_g,
        "status": "PASS" if s_g == t_g else "MISMATCH",
    }


def vertical_ha(rows: List, total) -> Dict:
    parsed = [parse_ha(r) if not isinstance(r, tuple) else (*r, ha_are_sqm(*r)) for r in rows]
    valid = [r for r in parsed if r is not None]
    tot = parse_ha(total) if not isinstance(total, tuple) else (*total, ha_are_sqm(*total))
    if not tot or len(valid) != len(rows) or not rows:
        return {"status": "UNPARSED", "parsed": len(valid), "expected_rows": len(rows)}
    s_sqm = sum(r[3] for r in valid)
    t_sqm = tot[3]
    diff = s_sqm - t_sqm
    return {"sum_sqm": s_sqm, "total_sqm": t_sqm, "diff_sqm": diff, "status": "PASS" if diff == 0 else "MISMATCH"}


def vertical_decimal(rows: List, total) -> Dict:
    parsed = [parse_decimal(r) if not isinstance(r, (int, float)) else float(r) for r in rows]
    valid = [r for r in parsed if r is not None]
    tot = parse_decimal(total) if not isinstance(total, (int, float)) else float(total)
    if tot is None or len(valid) != len(rows) or not rows:
        return {"status": "UNPARSED", "parsed": len(valid), "expected_rows": len(rows)}
    s = round(sum(valid), 2)
    diff = round(s - tot, 2)
    return {"sum": s, "total": tot, "diff": diff, "status": "PASS" if abs(diff) <= 0.02 else "MISMATCH"}


def audit_8a_rows(rows: List[Dict], totals: Dict) -> Dict:
    """Run full horizontal + vertical + validation audit across extracted 8A table rows."""
    row_issues = []
    ags, has, aakars = [], [], []
    for idx, r in enumerate(rows):
        sv = str(r.get("survey", ""))
        ag = str(r.get("ag", ""))
        ha = str(r.get("ha", ""))
        ak = str(r.get("aakar", ""))
        ags.append(ag)
        has.append(ha)
        aakars.append(ak)

        bad_fields = []
        if sv and not validate_numeric_cell(sv, allow_p=True):
            bad_fields.append(("survey", sv))
        if ag:
            ag_act = active_only(ag).strip()
            if not validate_numeric_cell(ag, allow_p=False):
                bad_fields.append(("ag", ag))
            elif ag_act not in ("", "-", "—", "0") and parse_ag(ag_act) is None:
                bad_fields.append(("ag_unparsed", ag))
        if ha:
            ha_act = active_only(ha).strip()
            if not validate_numeric_cell(ha, allow_p=False):
                bad_fields.append(("ha", ha))
            elif ha_act not in ("", "-", "—", "0") and parse_ha(ha_act) is None:
                bad_fields.append(("ha_unparsed", ha))
        if ak:
            ak_act = active_only(ak).strip()
            if not validate_numeric_cell(ak, allow_p=False):
                bad_fields.append(("aakar", ak))
            elif ak_act not in ("", "-", "—"):
                ak_val = parse_decimal(ak_act)
                if ak_val is None or ak_val > 250.0:
                    bad_fields.append(("aakar_anomaly", ak))

        hz = horizontal_check(ag, ha) if (ag and ha) else {"status": "SKIP"}
        if bad_fields or hz.get("status") in ("MISMATCH", "UNPARSED"):
            row_issues.append({
                "row_idx": idx,
                "survey": sv,
                "ag": ag,
                "ha": ha,
                "aakar": ak,
                "bad_fields": bad_fields,
                "horizontal": hz,
            })

    v_res = {
        "ag": vertical_ag(ags, totals.get("ag", "")) if totals.get("ag") else {"status": "NO_TOTAL"},
        "ha": vertical_ha(has, totals.get("ha", "")) if totals.get("ha") else {"status": "NO_TOTAL"},
        "aakar": vertical_decimal(aakars, totals.get("aakar", "")) if totals.get("aakar") else {"status": "NO_TOTAL"},
    }
    return {"row_issues": row_issues, "vertical": v_res}


if __name__ == "__main__":
    h_bad = horizontal_check("2/08", "0-44-52")
    h_good = horizontal_check("૧/૦૪", "૦-૪૪-૫૨")
    assert h_bad["status"] == "MISMATCH" and h_bad["target_ag_ascii"] == "1/04"
    assert h_good["status"] == "PASS"
    assert not validate_numeric_cell("G.Y0")
    assert not validate_numeric_cell("S2P3a", allow_p=True)
    assert validate_numeric_cell("62p3/1", allow_p=True)
    assert validate_numeric_cell("૧૦૦/P૧/૨", allow_p=True)
    va = vertical_ag(["1/04", "4/09", "1/18", "2/11", "2/18", "1/20", "9/03"], "22/03")
    assert va["status"] == "PASS", va
    assert parse_ag("9=5") == (9, 5)
    assert parse_ag("1=20") == (1, 20)
    assert parse_ag("21/05") == (21, 5)
    assert parse_ag("0/22") == (0, 22)
    assert parse_ag("21-5") == (21, 5)
    assert parse_ag("0-22-53") is None and parse_ha("0-82-53") == (0, 82, 53, 8253)
    assert parse_decimal("3=26") == 3.26 and parse_decimal("50/48") == 50.48
    assert parse_decimal("4.6") == 4.6 and parse_decimal("4.5999999999999996") == 4.6
    assert validate_numeric_cell("62/3 પૈ", allow_p=True) and validate_numeric_cell("૯૯,૨ પૈ", allow_p=True)
    print("LAND_MATH_SOLVER UNIT PASS:", h_bad, va)
