#!/usr/bin/env python3
"""
Loop B v3 — Exact 14-Column Sheet-1 ('સમીક્ષા_યાદી') Clone for 'Step3_Clusters'
Every single crop gets its OWN row, OWN answer box, OWN status/type/script/Phase-2 dropdowns,
CLICKABLE zoomed crop JPEG (Col E), AND CLICKABLE square full-page thumbnail with red box (Col F)!
Never modifies the 3 original sheets. Always creates a timestamped backup first.
"""
import json
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
import openpyxl
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
XLSX = ROOT / "INTELDOC_HUMAN_REVIEW.xlsx"
DB_PATH = ROOT / "step3_out" / "step3_crops.db"
CLEAN_COLOR = ROOT / "step2_clean" / "color"
CLEAN_TALATI = ROOT / "step2_clean" / "talati"

MEDIA_DIR = ROOT / "review_media" / "step3_clusters"
CROP_ZOOM_DIR = MEDIA_DIR / "crops"
PAGE_FULL_DIR = MEDIA_DIR / "pages"
THUMB_DIR = MEDIA_DIR / "thumbs"

STATUS_CHOICES = '"બાકી (Pending),સુધારેલ (Corrected),AI સાચું (Confirmed),અવાચ્ય (Unreadable),કચરો (Noise/Skip)"'
TYPE_CHOICES = '"અક્ષર (Akshar),શબ્દ (Word),ગુજરાતી અંક (Guj Digit),English અંક (ENG Digit),લાઈન (Line),કચરો (Noise)"'
SCRIPT_CHOICES = '"ગુજરાતી (૦-૯),English (0-9),મિશ્ર (Mixed),અક્ષર/શબ્દ,N/A"'
PHASE2_CHOICES = '"નક્કી નથી,હા - 1953-2016 અન્ય ડોક થી Phase 2,હા - મોંઘી/વારસાઈ ટ્રી થી Phase 2,હા - કેનાલ/પ્રમોલગેશન તપાસ,ના - આ પાને ઉકેલાયું"'


def render_crop_and_page(src_path: Path, bbox: list[int], rid: str, cid_label: str) -> tuple[Path, Path, Path, Path]:
    """
    Create 4 crisp assets matching Sheet 1 ('સમીક્ષા_યાદી'):
      1. popup zoomed crop JPEG (clickable Col E link)
      2. inline crop thumbnail PNG (embedded Col E)
      3. popup full-page JPEG with red box (clickable Col F link)
      4. inline square full-page thumbnail PNG (embedded Col F)
    """
    im = Image.open(src_path).convert("RGB")
    w, h = im.width, im.height
    x0, y0, x1, y1 = [int(v) for v in bbox]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, max(x0 + 8, x1)), min(h, max(y0 + 8, y1))

    # Context crop around target
    pad_x = max(70, int((x1 - x0) * 1.1))
    pad_y = max(32, int((y1 - y0) * 0.9))
    cx0, cy0 = max(0, x0 - pad_x), max(0, y0 - pad_y)
    cx1, cy1 = min(w, x1 + pad_x), min(h, y1 + pad_y)
    ctx_crop = im.crop((cx0, cy0, cx1, cy1))
    tx0, ty0, tx1, ty1 = x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0

    # 1. Popup zoom JPEG (~960px wide)
    pop_w = 960
    pop_h = max(140, int(ctx_crop.height * pop_w / max(1, ctx_crop.width)))
    hdr_h = 34
    pop_im = Image.new("RGB", (pop_w, pop_h + hdr_h), (255, 255, 255))
    pop_im.paste(ctx_crop.resize((pop_w, pop_h), Image.Resampling.LANCZOS), (0, hdr_h))
    dp = ImageDraw.Draw(pop_im)
    dp.rectangle([0, 0, pop_w - 1, hdr_h - 1], fill=(183, 28, 28))
    dp.text((12, 10), f"{rid} ({cid_label}) - TARGET CROP ZOOM", fill=(255, 255, 255))
    sx, sy = pop_w / max(1, ctx_crop.width), pop_h / max(1, ctx_crop.height)
    dp.rounded_rectangle([tx0 * sx - 3, hdr_h + ty0 * sy - 3, tx1 * sx + 3, hdr_h + ty1 * sy + 3],
                         radius=6, outline=(229, 57, 53), width=5)
    pop_crop_p = CROP_ZOOM_DIR / f"{rid}.jpg"
    pop_im.save(pop_crop_p, format="JPEG", quality=92)

    # 2. Inline crop thumb PNG (310 x ~72)
    tw = 310
    th = max(56, min(78, int(ctx_crop.height * tw / max(1, ctx_crop.width))))
    th_im = ctx_crop.resize((tw, th), Image.Resampling.LANCZOS)
    dt = ImageDraw.Draw(th_im)
    dt.rectangle([0, 0, tw - 1, th - 1], outline=(180, 188, 198), width=1)
    sx2, sy2 = tw / max(1, ctx_crop.width), th / max(1, ctx_crop.height)
    dt.rounded_rectangle([tx0 * sx2 - 2, ty0 * sy2 - 2, tx1 * sx2 + 2, ty1 * sy2 + 2],
                         radius=4, outline=(229, 57, 53), width=3)
    dt.rectangle([4, 4, 58, 20], fill=(183, 28, 28))
    dt.text((8, 6), rid, fill=(255, 255, 255))
    th_crop_p = THUMB_DIR / f"{rid}_crop.png"
    th_im.save(th_crop_p, format="PNG")

    # 3. Full page popup JPEG with pinpoint red box
    pg_w = min(1400, w)
    pg_h = max(100, int(h * pg_w / max(1, w)))
    pg_im = im.resize((pg_w, pg_h), Image.Resampling.LANCZOS)
    dpg = ImageDraw.Draw(pg_im)
    psx, psy = pg_w / max(1, w), pg_h / max(1, h)
    dpg.rounded_rectangle([x0 * psx - 4, y0 * psy - 4, x1 * psx + 4, y1 * psy + 4],
                          radius=6, outline=(220, 38, 38), width=5)
    pop_page_p = PAGE_FULL_DIR / f"{rid}_page.jpg"
    pg_im.save(pop_page_p, format="JPEG", quality=88)

    # 4. Inline square full-page thumb (76x76)
    sq = 76
    scale = min((sq - 6) / max(1, w), (sq - 6) / max(1, h))
    nw, nh = max(16, int(w * scale)), max(16, int(h * scale))
    ox, oy = (sq - nw) // 2, (sq - nh) // 2
    sq_im = Image.new("RGB", (sq, sq), (238, 242, 246))
    sq_im.paste(im.resize((nw, nh), Image.Resampling.LANCZOS), (ox, oy))
    dsq = ImageDraw.Draw(sq_im)
    dsq.rectangle([0, 0, sq - 1, sq - 1], outline=(148, 163, 184), width=1)
    rx0 = max(ox, ox + int(x0 * nw / max(1, w)) - 2)
    ry0 = max(oy, oy + int(y0 * nh / max(1, h)) - 2)
    rx1 = min(sq - 2, max(rx0 + 6, ox + int(x1 * nw / max(1, w)) + 2))
    ry1 = min(sq - 2, max(ry0 + 6, oy + int(y1 * nh / max(1, h)) + 2))
    dsq.rectangle([rx0, ry0, rx1, ry1], outline=(220, 38, 38), width=2)
    th_page_p = THUMB_DIR / f"{rid}_page.png"
    sq_im.save(th_page_p, format="PNG")

    return pop_crop_p, th_crop_p, pop_page_p, th_page_p


def main():
    for d in (CROP_ZOOM_DIR, PAGE_FULL_DIR, THUMB_DIR):
        d.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = ROOT / f"INTELDOC_HUMAN_REVIEW-backup-pre-14col-{ts}.xlsx"
    shutil.copy2(XLSX, backup)
    print(f"[OK] Backup saved: {backup.name}")

    conn = sqlite3.connect(DB_PATH)
    clusters = conn.execute("""
        SELECT cluster_id, COUNT(*) FROM crops
        WHERE tier='tier2_word' AND cluster_id >= 0
        GROUP BY cluster_id ORDER BY COUNT(*) DESC
    """).fetchall()

    items = []
    for cid, _ in clusters:
        rows = conn.execute("""
            SELECT crop_id, source_kind, source_file, bbox, width, height, ink_pct
            FROM crops WHERE tier='tier2_word' AND cluster_id=?
            ORDER BY ink_pct DESC LIMIT 3
        """, (cid,)).fetchall()
        for r in rows:
            items.append((cid, *r))
    conn.close()

    wb = openpyxl.load_workbook(XLSX)
    sheet_name = "Step3_Clusters"
    if sheet_name in wb.sheetnames:
        del wb[sheet_name]
    ws = wb.create_sheet(title=sheet_name)

    thin = Side(style="thin", color="94A3B8")
    bdr = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    hdr_font = Font(color="FFFFFF", bold=True, size=9)
    tip_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    tip_font = Font(bold=True, size=8, color="1E293B")
    yellow = PatternFill(start_color="FFF9C4", end_color="FFF9C4", fill_type="solid")
    link_font = Font(color="0563C1", underline="single", size=8, bold=True)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left_v = Alignment(horizontal="left", vertical="center", wrap_text=True)
    bot_c = Alignment(horizontal="center", vertical="bottom", wrap_text=True)

    # Row 1 — Exact Sheet-1 guidance banner
    row1 = [
        "STEP3", "cluster+doc", "મૂળ ફાઈલ ખોલો", "પ્રકાર/શંકા",
        "૧-ક્લિક = મોટો Crop ફોટો (JPEG)", "૧-ક્લિક = પૂરું પાનું",
        "સિસ્ટમ અંદાજ", "પસંદ કરો ->", "અક્ષર/શબ્દ/અંક?",
        "દા.ત. ૬૧/૩ અથવા કુમ", "ગુજ/ENG અંક?", "Phase 2 શક્ય?",
        "નોંધ (Guj/Eng/Hinglish) -> Ctrl+S", "Key"
    ]
    ws.append(row1)
    for col in range(1, 15):
        c = ws.cell(1, col)
        c.fill = tip_fill
        c.font = tip_font
        c.alignment = center
        c.border = bdr
    ws.row_dimensions[1].height = 22

    # Row 2 — Exact 14-col Sheet-1 headers
    row2 = [
        "ક્રમ",
        "ક્લસ્ટર અને દસ્તાવેજ\n(Cluster & Doc)",
        "મૂળ દસ્તાવેજ લિંક\n(Open Clean Page)",
        "શંકા અને કદ\n(Type & Size)",
        "કાપેલો ફોટો (ક્લિક = મોટો ઝૂમ)\n(Click Crop -> JPEG Viewer)",
        "પૂરું પાનું\n(Click Square)",
        "સિસ્ટમે શું આપ્યું?\n(Cluster & Crop ID)",
        "તમારો નિર્ણય\n(AI Right/Fix?)",
        "શું છે?\n(Akshar/Word/Digit)",
        "સાચો જવાબ લખો\n(Guj / Eng / Hinglish)",
        "અંક સ્ક્રિપ્ટ\n(Guj / ENG)",
        "Phase-2 શક્ય?\n(Future Multi-Doc)",
        "માનવ સમજ / નોંધ\n(Reasoning & Clues)",
        "સંદર્ભ_કી",
    ]
    ws.append(row2)
    for col in range(1, 15):
        c = ws.cell(2, col)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = center
        c.border = bdr
    ws.row_dimensions[2].height = 38

    widths = {
        "A": 8, "B": 22, "C": 18, "D": 16, "E": 45, "F": 15, "G": 20,
        "H": 17, "I": 19, "J": 22, "K": 15, "L": 21, "M": 26, "N": 14,
    }
    for col_l, w in widths.items():
        ws.column_dimensions[col_l].width = w

    dv_status = DataValidation(type="list", formula1=STATUS_CHOICES, allow_blank=True)
    dv_type = DataValidation(type="list", formula1=TYPE_CHOICES, allow_blank=True)
    dv_script = DataValidation(type="list", formula1=SCRIPT_CHOICES, allow_blank=True)
    dv_p2 = DataValidation(type="list", formula1=PHASE2_CHOICES, allow_blank=True)
    for dv in (dv_status, dv_type, dv_script, dv_p2):
        ws.add_data_validation(dv)

    built = 0
    for idx, (cid, crop_id, src_kind, src_file, bbox_json, cw, ch, ink_pct) in enumerate(items, start=1):
        base_dir = CLEAN_COLOR if src_kind == "color" else CLEAN_TALATI
        src_path = base_dir / src_file
        if not src_path.exists():
            continue
        rid = f"S{idx:02d}"
        rn = idx + 2
        bbox = json.loads(bbox_json)
        pop_crop_p, th_crop_p, pop_page_p, th_page_p = render_crop_and_page(src_path, bbox, rid, f"C{cid:02d}")

        rel_src = f"step2_clean\\{src_kind}\\{src_file}"
        rel_crop = f"review_media\\step3_clusters\\crops\\{pop_crop_p.name}"
        rel_page = f"review_media\\step3_clusters\\pages\\{pop_page_p.name}"

        ws.cell(rn, 1, rid).alignment = center
        ws.cell(rn, 1).font = Font(bold=True, size=9)
        ws.cell(rn, 2, f"C{cid:02d} ({src_kind})\n{src_file[-24:]}").alignment = left_v

        c_orig = ws.cell(rn, 3, f'=HYPERLINK("{rel_src}","ખોલો: {src_file[-18:]}")')
        c_orig.font = link_font
        c_orig.alignment = center

        ws.cell(rn, 4, f"tier2_word\n{cw}x{ch}px\n{ink_pct}% ink").alignment = center

        c_crop = ws.cell(rn, 5, f'=HYPERLINK("{rel_crop}","🔍 મોટું Crop ખોલો ({rid})")')
        c_crop.font = link_font
        c_crop.alignment = bot_c

        c_pg = ws.cell(rn, 6, f'=HYPERLINK("{rel_page}","🔍 પૂરું પાનું")')
        c_pg.font = link_font
        c_pg.alignment = bot_c

        ws.cell(rn, 7, f"Cluster: C{cid:02d}\nCrop: {crop_id}\nAI: (unlabeled)").alignment = left_v

        st = ws.cell(rn, 8, "બાકી (Pending)")
        st.fill = yellow; st.alignment = center; dv_status.add(st)

        tp = ws.cell(rn, 9, "")
        tp.fill = yellow; tp.alignment = center; dv_type.add(tp)

        ans = ws.cell(rn, 10, "")
        ans.fill = yellow; ans.alignment = left_v

        sc = ws.cell(rn, 11, "")
        sc.fill = yellow; sc.alignment = center; dv_script.add(sc)

        p2 = ws.cell(rn, 12, "નક્કી નથી")
        p2.fill = yellow; p2.alignment = center; dv_p2.add(p2)

        nt = ws.cell(rn, 13, "")
        nt.fill = yellow; nt.alignment = left_v

        ws.cell(rn, 14, f"{rid}|C{cid:02d}|{crop_id}|{src_file}").alignment = left_v

        for col in range(1, 15):
            ws.cell(rn, col).border = bdr

        # Embed inline crop thumbnail (Col E) + square page thumbnail (Col F)
        xl_crop = XLImage(str(th_crop_p))
        xl_crop.width = 300
        xl_crop.height = 68
        ws.add_image(xl_crop, f"E{rn}")

        xl_pg = XLImage(str(th_page_p))
        xl_pg.width = 72
        xl_pg.height = 72
        ws.add_image(xl_pg, f"F{rn}")

        ws.row_dimensions[rn].height = 76
        built += 1

    out_xlsx = XLSX
    try:
        wb.save(out_xlsx)
    except PermissionError:
        out_xlsx = ROOT / "INTELDOC_HUMAN_REVIEW_V3.xlsx"
        wb.save(out_xlsx)
        print(f"[INFO] Original xlsx locked in Excel — saved to {out_xlsx.name}")
    wb.close()
    print(f"[OK] Exact 14-col Sheet-1 clone '{sheet_name}' built in {out_xlsx.name}: {built} individual crop rows (1 crop = 1 row = 1 answer box + clickable zoom + clickable full page)!")


if __name__ == "__main__":
    main()
