# Gujarati Revenue Document Domain & Schema Reference

## 1. Document Types (`_meta.doc_kind`, 48 Pages)
- `FORM_7_12` (27 pages):
  - `page_forensics`: `press_line`, `gov_resolution`, `form_code`, `serial_no`, `village`, `taluka`, `district`, `stamp_text`, `stamp_date`, `other_rights`, `field_name`
  - `form7`: `survey`, `hissa`, `khata_no`, `tenure`, `field_name`, `village`, `taluka`, `cultivable_ha`, `cultivable_ag`, `total_ha`, `total_ag`, `aakar`, `occupants`, `other_rights`, `land_classes`, `tenant_box`, `bbox_1000`
  - `form12_crops` (14 cols, NEVER store ruler numbers `1..14` as values): `year`, `farmer`, `season`, `pradhan_mix`, `gaun_crop`, `crop`, `area_pit_ha`, `area_kapit_ha`, `area_ha`, `area_ag`, `fallow_type`, `fallow_area`, `irrigation_source`, `trees_info`, `cultivation_method`, `remarks`, `bbox_1000` (`structured_rows: []`)
- `FORM_6_MUTATION` (12 pages incl. Varsai & `IMG_4997`):
  - Ignore AnyROR/browser print footers (e.g. `"ભાવ રૂપિયા પ્રતિ ચોરસ મીટર..."`). Look for real entry/sanction date in left narrative or right officer column (`મંજુર / નામંજુર, સહી, તારીખ` e.g. `22/07/71`).
  - `form6_forensics`: `left_nondh_no`, `top_narrative`, `heir_groups` (`{heir_label, heir_name, guardian, items: [{no, survey, area_ag, field_type, bbox_1000}], subtotal_ag}`), `grand_total_ag`, `mid_survey_check_col`, `right_officer_col` (`{header, officer_note, status_word, officer_date, signatures_present}`). Base-40 A-G sums must balance.
  - `affected_surveys`: `[{heir, survey, area, khata, field_type, owner, bbox_1000}]`.
- `CANAL_LIST` (3 pages: `1981-Canal-Land-kapaat...p1..p3`):
  - Extract top acquisition order into `paragraphs` / `nondh_no` (e.g. `નં. ૬૬૪`, `કેસ ૧૦૫/૭૯ તા. ૨૯-૧-૮૧`).
  - Preserve all 6 columns: `અ.નં.`, `નામ (ખાતેદાર)`, `સર્વે નંબર`, `હે.આરે.`, `સર્વે નંબર અને પૈકી હિસ્સા`, `શેરો/સહી` (`CANAL_MISSING_HOLDER_NAMES` triggers if `holder`/`owner` blank).
- `FORM_8A_LEDGER` (2 pages: `IMG_4991`, `IMG_4992`):
  - NEVER populate `form6_forensics` on a `FORM_8A_LEDGER` doc. Leave `ha=""` on pre-metric sheets with no `હેક.આર` column.
- `GRASS_CARD_8A` (1 page: `IMG_5003`):
  - Table bounded strictly to middle `૮(અ)` grid (`સર્વે નંબર | એ.ગુ. | આકાર`), stopping above `નમુનો નંબર ૧૫`.
- `PROMULGATION_HYBRID` (3 pages incl. `IMG_4988`):
  - Include `map_title`, `has_map`, `meta_table`, `compare_header`, `compare_rows`, `old_area_table`, `new_area_table`, `footer_table`, `stamps_note`.

## 2. Locked HUMAN-VERIFIED & Phase-2 Docs (Never Overwrite!)
1. `1981 Canal p1`: 6 `HUMAN-VERIFIED` rows (`98`, `૯૯,૨ પૈ`, `૯૯,૨ પૈ`, `૧૦૦ પૈ` x3). Phase-2: `ભગવાન-સવા` vs `દુંદા-સવા` (`99/2`), Talati Block `100` attribution check (`ભીખા રામજી` / `પરશોતમ-હીરા` vs clerical `ભગવાન સવા`), canal/promulgation trace (`R04 E6`).
2. `IMG_4991`: 5 `HUMAN-VERIFIED` rows (`૬૧p૩/૧`, `૬૧p૩/૨`, `૩૭p૧/૧`, `૮૯p૩`, `૧૦૦p૪/૧/૧`) + `totals` (`AG ૨૨/૦૩, HA ૮-૩૧-૯૪, Aakar 50.49`). Phase-2: 1953–2016 block history + Block `100` canal/promulgation link.
3. `IMG_4992`: Sole `CROSS_CONFIRMED` doc (`21-5` ag total); 3 `HUMAN-VERIFIED` + 3 `HUMAN-PHASE2-PARTIAL` (`62/3`, `76/2`, `61/3` — needs `chek-chak` & Monghi/Varsai lineage forensics). Year link: `1971` via `૩૨૪ થી` Varsai.
4. `IMG_5003`: 8 `HUMAN-VERIFIED` rows + `totals` (`21/05`, `50/48`); check faded date stamp (`2001` vs `2009`) cleanly with CLAHE; strip `[EYE:]` from rendered cells.

## 3. Canonical Savani Family Spelling & Inheritance Anchors
- **ભીખાભાઈ રામજીભાઈ સવાણી** (father રામજી નાગજી, brother મનજી રામજી)
- **મોંઘીબેન ઠાકરશી** (`461`): widow of uncle **ઠાકરશી નાગજી** (heirless / no sons). Her **1 acre 17.5 guntha (`૧=૧૭॥`)** share in `61/3` merged with Manji Ramji's **`1-17.5`** (`2-35 AG = 1-16-35 HA`), and similarly into Bhikha Ramji's 7/12s.
- **Entry `560` (`1983 62p3` બીજા હક્કો):** likely well-right (`કૂવામાં હક્ક`) or encumbrance (`તારણ`) — verify against later scans.
- Village: **ઉજળવાવ** | Taluka: **ઉમરાળા** | Farm alias: **નવા કુવાની વાડી** *(old)* / **ગુંદાવાડી** *(later)* — **Phase-1 rule:** keep each 7/12's exact year-wise written name verbatim. **Phase-2 rule:** treat both as a single side/block identifier only; anchor legal title claims, vector-map matching against gov maps, and encroachment trimming (Bhikha vs Manji true holdings) on **survey number + Varsai heir lineage + area value**, never farm name alone.
- Main Survey Blocks: `37`, `61/2`, `61/3`, `62/3`, `76/2`, `89/3`, `97/5` (Varsai), `99`, `100`
