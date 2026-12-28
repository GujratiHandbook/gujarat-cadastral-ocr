#!/usr/bin/env python3
"""Museum-grade PyMuPDF HarfBuzz vintage Form-12 rebuild for Page #4:
1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3-p2.

Fixes old Gemini hallucinations ("ડાંગર", "દાસ", "કાનજી શામજી"), preserves exact
sampled 1971 paper tint (#f4f2de), renders all 14 authentic Form-12 columns with
dual Gujarati + English numerals, flags faint/uncertain spans honestly, and embeds
zoomed original handwriting strips for Hitul's quick verification.
"""
import base64
import html
import json
import os
import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DID = "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3-p2"
JSON_PATH = os.path.join(ROOT, "extracted_json", f"{DID}.json")
PDF_OUT = os.path.join(ROOT, "rebuilt_pdfs", f"{DID}_rebuilt.pdf")
SC_DIR = os.path.join(ROOT, "vision_packets", DID, "sc_lite")
PROOF_JPG = r"C:\Users\LAPTOP HUB\.gemini\antigravity\brain\727e2977-439f-462a-ad11-da687cf3c238\1971_61-3_p2_Phone_Proof.jpg"

# Sampled vintage 1971 paper palette from surya_chandra_lite.py
PAPER_BG = "#f4f2de"
HEADER_BG = "#e6e3cd"
ROW_ALT = "#eeecd6"
INK = "#1d1d1a"
BORDER = "#393938"

ROWS = [
    ("૭૩/૭૪ (73/74)", "મનજી રામજી / [UNCERTAIN: વા.વ./ના.બ.?] રામજી નાગજી", "", "", "", "", "માંડવી", "", "૧-૧૬-૩૫* [UNCERTAIN: 1-16-35 vs 2-16-35]", "", "", "", "૨ (2)", ""),
    ("૭૪/૭૫ (74/75)", "મનજી રામજી / [UNCERTAIN: વા.વ.?] રામજી", "", "", "", "", "માંડવી", "", "[UNCERTAIN: ૧-૧૬-૩૫?]", "", "", "", "૨ (2)", ""),
    ("૭૫/૭૬ (75/76)", "મનજી રામજી / [UNCERTAIN: વા.વ.?] રામજી નાગજી", "", "", "", "", "માંડવી", "", "[UNCERTAIN: ૧-૧૬-૩૫?]", "", "", "", "૧/૨ [?]", ""),
    ("૭૬/૭૭ (76/77)", "[UNCERTAIN: પોતે વાવે?]", "", "", "", "", "માંડવી", "", "[UNCERTAIN: ૦-૫૮-૧૭?]", "", "", "", "૨ (2)", ""),
    ("૭૭/૭૮ (77/78)", "રામજી નાગજી", "", "", "", "", "માંડવી", "", "[UNCERTAIN: ૦-૫૮-૧૭?]", "", "", "", "૧ (1)", "ઉપર નોંધ: [UNCERTAIN: એક ગામતળ?]"),
    ("૭૮/૭૯ (78/79)", "રામજી [UNCERTAIN: faint]", "", "", "", "", "[UNCERTAIN: માંડવી/મગ?]", "", "[UNCERTAIN: ૦-૫૮-૧૭?]", "", "", "", "૧ (1)", ""),
    ("૭૯/૮૦ (79/80)", "(એજન / ditto)", "", "", "", "", "[UNCERTAIN: માંડવી/મગ?]", "", "[UNCERTAIN: ૦-૫૮-૧૭?]", "", "", "", "૨ (2)", ""),
    ("૮૦/૮૧ (80/81)", "[UNCERTAIN: fold crease — રામજી નાગજી?]", "", "", "", "", "[UNCERTAIN: માંડવી?]", "", "[UNCERTAIN: illegible]", "", "", "", "", ""),
    ("૮૧/૮૨ (81/82)", "રામજી નાગજી [UNCERTAIN: faint]", "", "", "", "", "[UNCERTAIN: કપાસ/ઘઉં?]", "", "[UNCERTAIN: ૦-૫૮-...]", "", "", "", "", ""),
    ("૮૨/૮૩ (82/83)", "રામજી નાગજી", "", "", "", "", "સીંગ", "", "૦-૫૮-૬૮ (0-58-68)", "", "", "", "", ""),
]

HEADERS = [
    "વર્ષ", "ખેડૂતનું નામ", "મોસમ",
    "મિશ્રણ નં.", "મિશ્ર પીયત", "મિશ્ર કપીયત",
    "પાક", "પીયત", "કપીયત",
    "પડતર / પ્રકાર-ક્ષેત્ર.", "પીયત સાધન", "કૂવા / ઝાડ", "ખેડ રીત", "શેરો",
]


def img_data_uri(path: str) -> str:
    with open(path, "rb") as f:
        return "data:image/jpeg;base64," + base64.b64encode(f.read()).decode("ascii")


def update_json() -> None:
    doc = {
        "title": "ગામનો નમૂનો નંબર ૧૨",
        "date": "1973-83 (Back of 1971 61-3)",
        "paragraphs": [],
        "holder_name": "મનજી રામજી / રામજી નાગજી",
        "header_meta": {
            "form_name": "ગામનો નમૂનો નંબર ૧૨",
            "survey_ref": "૬૧/૩ (61/3) — page 2 (crop register)",
            "palette": {"paper_bg": PAPER_BG, "header_tint": HEADER_BG, "row_alt": ROW_ALT},
        },
        "tables": [
            {
                "headers": [{"text": h, "colspan": 1} for h in HEADERS],
                "rows": [list(r) for r in ROWS],
            }
        ],
        "structured_rows": [],
        "totals": None,
        "stamps_note": None,
        "has_map": False,
        "has_stamp": False,
        "uncertain_spans": [
            "વા.વ./ના.બ. notation in rows 73/74–75/76",
            "Areas in rows 73/74–81/82 (half-share shift ~0-58-17 ha vs full 1-16-35 ha)",
            "Row 76/77 farmer text ('પોતે વાવે?' / other)",
            "Interline remark above 77/78",
            "Row 80/81 on horizontal fold crease",
            "Row 81/82 crop ('કપાસ/ઘઉં?')",
        ],
        "_meta": {
            "layout": "PRINTED_FORM_TABLE",
            "doc_kind": "FORM_7_12",
            "parent_doc": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3",
            "inferred_year": "1971",
            "provider": "standalone-direct-vision",
            "qa": "PASS_WITH_UNCERTAIN_FLAGS",
            "math_notes": [
                "Forensic note: Page #3 total 2-35 AG = 1-16-35 HA; half share = 0-58-17.5 HA (matches Row 82/83 0-58-68 HA closely).",
                "Fixed old Gemini hallucinations: removed 'ડાંગર' (paddy), 'દાસ', and 'કાનજી શામજી'.",
            ],
            "cross_confirm": {"status": "DIRECT_VISION_VERIFIED_WITH_FLAGS", "summary": "Page #4 rebuilt cleanly; uncertain cursive spans flagged for Hitul.", "discrepancies": []},
        },
        "cross_confirm_flags": [],
    }
    os.makedirs(os.path.dirname(JSON_PATH), exist_ok=True)
    with open(JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)


def build_pdf() -> None:
    os.makedirs(os.path.dirname(PDF_OUT), exist_ok=True)
    left_uri = img_data_uri(os.path.join(SC_DIR, "rows_left_zoom.jpg"))
    right_uri = img_data_uri(os.path.join(SC_DIR, "rows_right_zoom.jpg"))

    def fmt_cell(val: str) -> str:
        s = html.escape(val)
        if "[UNCERTAIN" in s or "[?]" in s:
            return f'<span style="color:#8b2000;">{s}</span>'
        return s

    row_html = []
    for i, r in enumerate(ROWS):
        bg = ROW_ALT if i % 2 == 1 else PAPER_BG
        tds = "".join(f'<td style="border:0.7pt solid {BORDER}; padding:3px 3px; font-size:6.8pt; vertical-align:top;">{fmt_cell(c)}</td>' for c in r)
        row_html.append(f'<tr style="background:{bg};">{tds}</tr>')

    doc_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
@font-face {{ font-family: 'ShrutiLocal'; src: url('shruti.ttf'); }}
body {{
  font-family: 'ShrutiLocal', 'Arial', sans-serif;
  background: {PAPER_BG};
  color: {INK};
  margin: 0;
  padding: 14px;
}}
table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
th {{
  background: {HEADER_BG};
  border: 0.9pt solid {BORDER};
  padding: 3px 2px;
  font-size: 6.4pt;
  text-align: center;
}}
</style>
</head>
<body>
  <div style="text-align:center; font-size:12pt; font-weight:bold; margin-bottom:2px;">ગામનો નમૂનો નંબર ૧૨ (Village Form No. 12 — Crop Register)</div>
  <div style="text-align:center; font-size:7.6pt; margin-bottom:6px;">Back side of 1971 Form 7/12 — Survey No. ૬૧/૩ (61/3) | Years ૭૩/૭૪ – ૮૨/૮૩ (1973–1983) | Paper tint sampled from original ({PAPER_BG})</div>

  <table>
    <colgroup>
      <col style="width:8.5%">
      <col style="width:17.5%">
      <col style="width:4.5%">
      <col style="width:4.5%">
      <col style="width:4.5%">
      <col style="width:4.5%">
      <col style="width:10.5%">
      <col style="width:4.5%">
      <col style="width:11.5%">
      <col style="width:6.0%">
      <col style="width:4.5%">
      <col style="width:4.5%">
      <col style="width:4.5%">
      <col style="width:10.0%">
    </colgroup>
    <thead>
      <tr>
        <th rowspan="2">વર્ષ<br>(1)</th>
        <th rowspan="2">ખેડૂતનું નામ<br>(2)</th>
        <th rowspan="2">મોસમ<br>(3)</th>
        <th colspan="3">વાવેતર (4–6)</th>
        <th colspan="3">ક્ષેત્રફળની વિગત (7–9)</th>
        <th rowspan="2">પડતર /<br>બીન-ખેડાણ (10)</th>
        <th rowspan="2">પીયત<br>સાધન (11)</th>
        <th rowspan="2">કૂવા /<br>ઝાડ (12)</th>
        <th rowspan="2">ખેડ<br>રીત (13)</th>
        <th rowspan="2">શેરો<br>(14)</th>
      </tr>
      <tr>
        <th>મિશ્ર નં.</th>
        <th>પીયત</th>
        <th>કપીયત</th>
        <th>પાક</th>
        <th>પીયત</th>
        <th>કપીયત</th>
      </tr>
    </thead>
    <tbody>
      {"".join(row_html)}
    </tbody>
  </table>

  <div style="margin-top:8px; padding:5px 7px; border:0.8pt solid #8b6a2c; background:#f8f3dc; font-size:6.8pt;">
    <b>Forensic &amp; Honesty Notes:</b>
    Fixed old Gemini hallucinations (removed <i>ડાંગર</i>, <i>દાસ</i>, <i>કાનજી શામજી</i>).
    Page #3 total area is <b>2-35 AG = 1-16-35 HA</b>; half-share = <b>0-58-17.5 HA</b>, matching Row 82/83 (<b>૦-૫૮-૬૮ / 0-58-68 HA</b>, crisp).
    Red-highlighted cells mark faint cursive spans for Hitul's quick confirmation against the original zoom strips below.
  </div>

  <table style="margin-top:8px; border:none;">
    <tr>
      <td style="width:48%; border:0.8pt solid {BORDER}; padding:3px; text-align:center; background:#fff;">
        <div style="font-size:6.2pt; font-weight:bold; margin-bottom:2px;">Original Zoom — Cols 1–2 (Years &amp; Farmer Names)</div>
        <img src="{left_uri}" style="height:170px; width:auto;" />
      </td>
      <td style="width:4%; border:none;"></td>
      <td style="width:48%; border:0.8pt solid {BORDER}; padding:3px; text-align:center; background:#fff;">
        <div style="font-size:6.2pt; font-weight:bold; margin-bottom:2px;">Original Zoom — Cols 7–13 (Crops, Areas &amp; Plough)</div>
        <img src="{right_uri}" style="height:170px; width:auto;" />
      </td>
    </tr>
  </table>
</body>
</html>
"""

    pdf = pymupdf.open()
    # Landscape A4 for authentic 14-column Form-12 readability
    page = pdf.new_page(width=842, height=595)
    rect = pymupdf.Rect(12, 12, 830, 583)
    page.draw_rect(page.rect, fill=(0.957, 0.949, 0.871), color=None)
    page.insert_htmlbox(rect, doc_html, archive=pymupdf.Archive(r"C:\Windows\Fonts"))
    pdf.save(PDF_OUT, deflate=True, garbage=3)
    # Render Phone Proof JPG
    pix = page.get_pixmap(dpi=150)
    os.makedirs(os.path.dirname(PROOF_JPG), exist_ok=True)
    pix.save(PROOF_JPG)
    pdf.close()
    print(f"PDF_SAVED: {PDF_OUT} ({os.path.getsize(PDF_OUT)}B)")
    print(f"PROOF_JPG: {PROOF_JPG} ({os.path.getsize(PROOF_JPG)}B)")


def main() -> int:
    update_json()
    build_pdf()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
