#!/usr/bin/env python3
"""INTELDOC — Human-in-the-Loop Intelligence Feed & Longitudinal Revenue DB.

Allows Hitul to feed human domain clues (`INTELDOC-<ProjectName>: ...`):
- What he reads in a document & phonetic pronunciation (e.g. Bhikhabhai Ramjibhai Savani)
- Expected 7/12, 8A, Promulgation anchors (survey_no, area_ag, area_ha, aakar, year)
- Cursive writer hints & alias mappings

Combines Human Feed + Math Solver (`land_math_solver.py`) + Multi-Year SQLite (`land_ledger.db`)
to reconcile noisy OCR scans without ever silently overwriting raw OCR trace.
"""
import argparse
import datetime
import json
import os
import re
import sqlite3
import sys
from typing import Dict, List

WS = os.environ.get("INTEL_WORKSPACE", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import land_math_solver as lms


def safe_slug(project: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", project.strip()).strip("-").lower()
    return s or "default-project"


def proj_dir(project: str) -> str:
    ws_abs = os.path.abspath(WS)
    slug = safe_slug(project)
    if os.path.basename(ws_abs).lower() == slug or os.path.exists(os.path.join(ws_abs, "original_docs")):
        os.makedirs(ws_abs, exist_ok=True)
        return ws_abs
    d = os.path.join(ws_abs, "projects", slug)
    os.makedirs(d, exist_ok=True)
    return d


def json_path(project: str) -> str:
    return os.path.join(proj_dir(project), "inteldoc.json")


def md_path(project: str) -> str:
    return os.path.join(proj_dir(project), "INTELDOC.md")


def db_path(project: str) -> str:
    return os.path.join(proj_dir(project), "land_ledger.db")


def load_feed(project: str) -> Dict:
    p = json_path(project)
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return {
        "project": safe_slug(project),
        "updated_at": "",
        "entities": [],
        "anchors": [],
        "writer_hints": [],
        "raw_notes": [],
    }


def save_feed(project: str, data: Dict):
    data["updated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(json_path(project), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    lines = [
        f"# INTELDOC Feed: {data['project']}",
        f"Updated: `{data['updated_at']}`\n",
        "## Canonical Entities & Pronunciation",
    ]
    for e in data.get("entities", []):
        als = ", ".join(e.get("aliases", [])) or "-"
        lines.append(f"- **{e.get('canonical', '')}** (`{e.get('pronounce', '')}`) | OCR aliases: {als}")
    lines.append("\n## Human-Fed Land Anchors (7/12, 8A, Promulgation)")
    for a in data.get("anchors", []):
        lines.append(
            f"- [{a.get('year', '?')} | {a.get('doc_type', 'doc')}] Survey `{a.get('survey', '')}` | "
            f"AG `{a.get('ag', '-')}` | Ha `{a.get('ha', '-')}` | Aakar `{a.get('aakar', '-')}` | {a.get('note', '')}"
        )
    lines.append("\n## Writer & Reasoning Clues")
    for h in data.get("writer_hints", []):
        lines.append(f"- {h}")
    if data.get("raw_notes"):
        lines.append("\n## Raw Human Feed Log")
        for n in data["raw_notes"][-15:]:
            lines.append(f"- `{n.get('ts', '')}`: {n.get('text', '')}")
    with open(md_path(project), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def init_db(project: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(project), timeout=30.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
    except Exception:
        pass
    conn.execute(
        """CREATE TABLE IF NOT EXISTS documents (
            doc_id TEXT PRIMARY KEY,
            doc_year TEXT,
            doc_type TEXT,
            source_path TEXT,
            title TEXT,
            raw_json TEXT,
            rebuilt_pdf TEXT,
            created_at TEXT
        )"""
    )
    # Safe additive migration for doc_kind & multi-page parent_doc
    cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
    if "doc_kind" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN doc_kind TEXT DEFAULT ''")
    if "parent_doc" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN parent_doc TEXT DEFAULT ''")

    conn.execute(
        """CREATE TABLE IF NOT EXISTS land_rows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT,
            doc_year TEXT,
            row_idx INTEGER,
            survey_raw TEXT,
            survey_solved TEXT,
            ag_raw TEXT,
            ag_solved TEXT,
            ha_raw TEXT,
            ha_solved TEXT,
            aakar_raw TEXT,
            aakar_solved TEXT,
            owner_raw TEXT,
            owner_solved TEXT,
            struck_json TEXT,
            proof_status TEXT,
            evidence TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS mutation_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT,
            doc_year TEXT,
            nondh_no TEXT,
            nondh_date TEXT,
            surveys_json TEXT,
            summary_text TEXT,
            authority_status TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS promulgation_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT,
            doc_year TEXT,
            old_survey TEXT,
            new_chalta TEXT,
            khata_no TEXT,
            holder TEXT,
            old_ha TEXT,
            new_ha TEXT,
            diff_ha TEXT
        )"""
    )
    conn.commit()
    return conn


def extract_clues_from_raw(raw_text: str) -> Dict:
    """Parse free-form Hinglish/English/Gujarati INTELDOC text into structured anchors/entities/hints."""
    out = {"entities": [], "anchors": [], "hints": []}
    s = raw_text.strip()
    guj_runs = re.findall(r"[\u0A80-\u0AFF][\u0A80-\u0AFF\s]{3,}", s)
    for g in guj_runs:
        g_clean = re.sub(r"\s+", " ", g).strip()
        if len(g_clean) >= 6:
            out["entities"].append({"canonical": g_clean, "pronounce": "", "aliases": []})
    for m in re.finditer(r"(\d+\s*[pPપૈ]\d*(?:/\d+)?)", s):
        sv = lms.normalize_digits(m.group(1)).replace(" ", "")
        ha_m = re.search(r"(\d+[-\.]\d{2}[-\.]\d{2}|\d+\.\d{4})", s)
        ag_m = re.search(r"(\d+[/=-]\d{2})\s*(?:ag|એ\.?ગુ\.?|acre|guntha)?", s, re.I)
        yr_m = re.search(r"\b(19[5-9]\d|20[0-2]\d)\b", s)
        out["anchors"].append({
            "year": yr_m.group(1) if yr_m else "",
            "doc_type": "human_feed",
            "survey": sv,
            "ag": ag_m.group(1) if ag_m else "",
            "ha": ha_m.group(1) if ha_m else "",
            "aakar": "",
            "note": s[:140],
        })
        break
    out["hints"].append(s[:240])
    return out


def add_feed(project: str, args) -> Dict:
    data = load_feed(project)
    if args.entity:
        aliases = [a.strip() for a in (args.alias or "").split(",") if a.strip()]
        existing = next((e for e in data["entities"] if e.get("canonical") == args.entity), None)
        if existing:
            if args.pronounce:
                existing["pronounce"] = args.pronounce
            for al in aliases:
                if al not in existing["aliases"]:
                    existing["aliases"].append(al)
        else:
            data["entities"].append({"canonical": args.entity, "pronounce": args.pronounce or "", "aliases": aliases})
    if args.survey or args.ag or args.ha or args.aakar:
        data["anchors"].append({
            "year": args.year or "",
            "doc_type": args.doc_type or "7/12",
            "role": getattr(args, "role", "original_title") or "original_title",
            "survey": args.survey or "",
            "ag": args.ag or "",
            "ha": args.ha or "",
            "aakar": args.aakar or "",
            "note": args.clue or "",
        })
    if args.clue:
        if args.clue not in data["writer_hints"]:
            data["writer_hints"].append(args.clue)
    if args.raw:
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        data["raw_notes"].append({"ts": ts, "text": args.raw})
        parsed = extract_clues_from_raw(args.raw)
        for e in parsed["entities"]:
            if not any(x["canonical"] == e["canonical"] for x in data["entities"]):
                data["entities"].append(e)
        for a in parsed["anchors"]:
            if a["survey"] and not any(x["survey"] == a["survey"] and x["ha"] == a["ha"] for x in data["anchors"]):
                data["anchors"].append(a)
        for h in parsed["hints"]:
            if h not in data["writer_hints"]:
                data["writer_hints"].append(h)
    save_feed(project, data)
    return data


def get_prompt_context(project: str, max_chars: int = 700, include_anchors: bool = True) -> str:
    """Return compact Human INTELDOC spelling hints (and optional area anchors when `include_anchors=True`)."""
    if not project or not os.path.exists(json_path(project)):
        return ""
    data = load_feed(project)
    parts = [f"HUMAN INTELDOC HINTS ({data['project']}, verify against ink—do not blindly overwrite!):"]
    for e in data.get("entities", [])[:6]:
        p_txt = f" ({e['pronounce']})" if e.get("pronounce") else ""
        parts.append(f"- Canonical Spelling: {e['canonical']}{p_txt}")
    if include_anchors:
        for a in data.get("anchors", [])[:8]:
            parts.append(
                f"- Anchor {a.get('year', '')} [{a.get('role', 'original_title')}] Survey {a.get('survey', '')}: "
                f"AG={a.get('ag', '-')}, Ha={a.get('ha', '-')}, Aakar={a.get('aakar', '-')}"
            )
        for h in data.get("writer_hints", [])[:4]:
            parts.append(f"- Clue: {h[:140]}")
    out = "\n".join(parts)
    return out[:max_chars]


def _char_sim(a: str, b: str) -> float:
    sa, sb = set(re.sub(r"\s+", "", a)), set(re.sub(r"\s+", "", b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / max(len(sa), len(sb))


def reconcile_project(project: str) -> Dict:
    """Cross-match ingested SQLite land rows against INTELDOC human anchors + math laws."""
    data = load_feed(project)
    conn = init_db(project)
    rows = conn.execute(
        "SELECT id, doc_id, doc_year, row_idx, survey_raw, ag_raw, ha_raw, aakar_raw, owner_raw "
        "FROM land_rows ORDER BY id"
    ).fetchall()

    anchors_by_survey = {}
    for a in data.get("anchors", []):
        sv = lms.normalize_digits(a.get("survey", "")).lower().replace(" ", "")
        if sv:
            # Prefer pre-acquisition original_title over audit targets when both share a survey key
            prev = anchors_by_survey.get(sv)
            if not prev or prev.get("role", "original_title") in ("promulgation_audit", "modern_text_only"):
                anchors_by_survey[sv] = a

    resolved = 0
    conflicts = []
    for rid, doc_id, yr, ridx, sv_r, ag_r, ha_r, ak_r, own_r in rows:
        sv_norm = lms.normalize_digits(sv_r or "").lower().replace(" ", "")
        solved_owner = own_r or ""
        solved_ag = ag_r or ""
        solved_ha = ha_r or ""
        status = "RAW_ONLY"
        ev = []

        # 1. Canonical entity alias resolution
        for ent in data.get("entities", []):
            canon = ent.get("canonical", "")
            aliases = ent.get("aliases", [])
            if own_r and (own_r in aliases or _char_sim(own_r, canon) >= 0.55) and own_r != canon:
                solved_owner = canon
                ev.append(f"owner_alias({own_r}->{canon})")
                status = "HUMAN_PLUS_ANCHOR_MATCH"

        # 2. Survey anchor & horizontal area conservation matching
        matched_anchor = anchors_by_survey.get(sv_norm)
        if not matched_anchor and ha_r:
            ha_p = lms.parse_ha(ha_r)
            if ha_p:
                for sv_k, anc in anchors_by_survey.items():
                    anc_ha = lms.parse_ha(anc.get("ha", ""))
                    if anc_ha and abs(ha_p[3] - anc_ha[3]) <= 5:
                        if lms.confusion_score(sv_norm, sv_k) >= 0.5 or sv_norm == sv_k:
                            matched_anchor = anc
                            ev.append(f"survey_conservation_match({sv_r}->{anc.get('survey')})")
                            break

        if matched_anchor:
            anc_ha = matched_anchor.get("ha", "")
            anc_ag = matched_anchor.get("ag", "")
            anc_role = matched_anchor.get("role", "original_title")
            is_audit_only = anc_role in ("promulgation_audit", "modern_text_only")
            hz_raw = lms.horizontal_check(ag_r, ha_r) if (ag_r and ha_r) else {"status": "UNPARSED"}
            hz_anc = lms.horizontal_check(anc_ag, anc_ha or ha_r) if (anc_ag and (anc_ha or ha_r)) else {"status": "UNPARSED"}

            if is_audit_only:
                # Modern 2016/2026 print helps OCR names/codes ONLY — NEVER overwrite earlier legal title area!
                p_scan = lms.parse_ha(ha_r)
                p_anc = lms.parse_ha(anc_ha)
                if p_scan and p_anc and abs(p_scan[3] - p_anc[3]) > 25:
                    status = "TITLE_AUDIT_DRIFT"
                    conflicts.append({
                        "doc_id": doc_id, "row_idx": ridx, "type": "TITLE_AUDIT_DRIFT",
                        "historical_ha": ha_r, "audit_ha": anc_ha, "diff_sqm": p_anc[3] - p_scan[3],
                    })
                    ev.append(f"title_drift_preserved_original(hist={ha_r} vs audit={anc_ha}, yr={matched_anchor.get('year', '?')})")
                elif hz_raw.get("status") == "PASS":
                    status = "AUDIT_CONSISTENT"
                    ev.append(f"audit_matches_title({matched_anchor.get('survey')})")
            elif hz_raw.get("status") == "MISMATCH" and hz_anc.get("status") == "PASS":
                solved_ag = anc_ag
                if anc_ha:
                    solved_ha = anc_ha
                status = "HUMAN_PLUS_ANCHOR_MATCH"
                ev.append(f"ag_math_reconciled({ag_r}->{anc_ag}, anchor_yr={matched_anchor.get('year', '?')})")
            elif hz_raw.get("status") == "PASS":
                status = "MATH_&_ANCHOR_CONFIRMED"
                ev.append(f"confirmed_by_anchor({matched_anchor.get('survey')})")
            elif anc_ha and ha_r and lms.parse_ha(anc_ha) and lms.parse_ha(ha_r):
                if abs(lms.parse_ha(anc_ha)[3] - lms.parse_ha(ha_r)[3]) > 200:
                    status = "CONFLICT_CHECK_NEEDED"
                    conflicts.append({"doc_id": doc_id, "row_idx": ridx, "raw_ha": ha_r, "anchor_ha": anc_ha})
                    ev.append(f"area_conflict(scan={ha_r} vs anchor={anc_ha})")

        if ev:
            resolved += 1
            conn.execute(
                "UPDATE land_rows SET survey_solved=?, ag_solved=?, ha_solved=?, owner_solved=?, proof_status=?, evidence=? WHERE id=?",
                (
                    matched_anchor.get("survey", sv_r) if matched_anchor else sv_r,
                    solved_ag,
                    solved_ha,
                    solved_owner,
                    status,
                    "; ".join(ev),
                    rid,
                ),
            )
    conn.commit()
    conn.close()
    return {"project": safe_slug(project), "total_rows": len(rows), "reconciled": resolved, "conflicts": conflicts}


def _insert_land_row(conn: sqlite3.Connection, doc_id: str, yr: str, ridx: int, sv_r: str, sv_s: str,
                     ag_r: str, ag_s: str, ha_r: str, ha_s: str, ak_r: str, ak_s: str,
                     own_r: str, own_s: str, struck, proof: str, ev: str):
    conn.execute(
        "INSERT INTO land_rows (doc_id, doc_year, row_idx, survey_raw, survey_solved, ag_raw, ag_solved, "
        "ha_raw, ha_solved, aakar_raw, aakar_solved, owner_raw, owner_solved, struck_json, proof_status, evidence) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (doc_id, yr, ridx, sv_r, sv_s, ag_r, ag_s, ha_r, ha_s, ak_r, ak_s, own_r, own_s,
         json.dumps(struck if isinstance(struck, list) else ([struck] if struck else []), ensure_ascii=False), proof, ev),
    )


def ingest_doc(project: str, doc_id: str, year: str, doc_type: str, source_path: str, data: Dict, pdf_path: str = ""):
    import doc_grounding as dg
    conn = init_db(project)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc_kind = str((data.get("_meta") or {}).get("doc_kind") or dg.classify_doc_kind(data, doc_id))
    eff_year = dg.infer_doc_year(data, doc_id, year)
    parent_doc = dg.infer_parent_doc(doc_id)

    conn.execute(
        "INSERT OR REPLACE INTO documents (doc_id, doc_year, doc_type, source_path, title, raw_json, rebuilt_pdf, created_at, doc_kind, parent_doc) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (doc_id, eff_year, doc_type, source_path, str(data.get("title", "")), json.dumps(data, ensure_ascii=False), pdf_path, ts, doc_kind, parent_doc),
    )
    conn.execute("DELETE FROM land_rows WHERE doc_id=?", (doc_id,))
    conn.execute("DELETE FROM mutation_events WHERE doc_id=?", (doc_id,))
    conn.execute("DELETE FROM promulgation_links WHERE doc_id=?", (doc_id,))

    owner = str(data.get("holder_name") or "")
    srows = data.get("structured_rows") or []

    if doc_kind == "FORM_7_12":
        f7 = data.get("form7") or {}
        if isinstance(f7, dict) and any(str(f7.get(k, "")).strip() for k in ("survey", "total_ha", "total_ag", "cultivable_ha", "aakar")):
            sv = str(f7.get("survey", ""))
            ag = str(f7.get("total_ag") or f7.get("cultivable_ag") or "")
            ha = str(f7.get("total_ha") or f7.get("cultivable_ha") or "")
            ak = str(f7.get("aakar", ""))
            occ = str(f7.get("occupants") or owner)
            _insert_land_row(conn, doc_id, eff_year, 0, sv, sv, ag, ag, ha, ha, ak, ak, occ, occ, [], "FORM7_SUMMARY", str(f7.get("other_rights", ""))[:120])
        elif srows:
            # Legacy fallback: only ingest genuine non-year survey summary, skip repeated Form-12 crop years
            for idx, r in enumerate(srows):
                sv = dg.strip_algo_badges(r.get("survey", ""))
                if re.match(r"^(?:19|20)\d{2}[-/]\d{2,4}$", lms.normalize_digits(sv)):
                    continue
                unw = dg.unwrap_raw_row(r)
                _insert_land_row(conn, doc_id, eff_year, idx, unw.get("survey", ""), sv, unw.get("ag", ""), dg.strip_algo_badges(r.get("ag", "")),
                                 unw.get("ha", ""), dg.strip_algo_badges(r.get("ha", "")), unw.get("aakar", ""), dg.strip_algo_badges(r.get("aakar", "")),
                                 owner, owner, unw.get("struck", []), str(r.get("proof_status", "FORM7_ROW")), str(r.get("evidence", "")))
    elif doc_kind == "PROMULGATION_HYBRID":
        meta_blob = json.dumps(data.get("meta_table") or [], ensure_ascii=False)
        comp_blob = json.dumps(data.get("compare_rows") or [], ensure_ascii=False)
        old_t = json.dumps(data.get("old_area_table") or [], ensure_ascii=False)
        new_t = json.dumps(data.get("new_area_table") or [], ensure_ascii=False)
        sv_m = re.search(r"(?:સર્વે|સરવે)\s*નંબર[^0-9A-Za-z]*([0-9]+[a-zA-Zપૈ/\-0-9]*)", meta_blob)
        ch_m = re.search(r"ચાલતા\s*નંબર[^0-9]*([0-9]+)", meta_blob)
        kh_m = re.search(r"ખાતા\s*નંબર[^0-9]*([0-9]+)", comp_blob)
        nm_m = re.search(r"ખાતેદારનું\s*નામ[^\u0A80-\u0AFF]*([\u0A80-\u0AFF\s]{4,45})", comp_blob)
        o_ha = re.search(r"([0-9]+\.[0-9]{4})", comp_blob) or re.search(r'"(\d+)",\s*"(\d+)",\s*"(\d+\.\d+)"', old_t)
        n_ha = re.search(r'"(\d+)",\s*"(\d+)",\s*"(\d+\.\d+)"', new_t)
        old_s = sv_m.group(1) if sv_m else ""
        ch_s = ch_m.group(1) if ch_m else ""
        kh_s = kh_m.group(1) if kh_m else ""
        hl_s = nm_m.group(1).strip() if nm_m else owner
        oh_s = o_ha.group(1) if (o_ha and o_ha.lastindex == 1) else ("-".join(o_ha.groups()) if o_ha else "")
        nh_s = "-".join(n_ha.groups()) if n_ha else ""
        conn.execute(
            "INSERT INTO promulgation_links (doc_id, doc_year, old_survey, new_chalta, khata_no, holder, old_ha, new_ha, diff_ha) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (doc_id, eff_year, old_s, ch_s, kh_s, hl_s, oh_s, nh_s, ""),
        )
        if old_s or oh_s or nh_s:
            _insert_land_row(conn, doc_id, eff_year or "2016", 0, old_s, old_s, "", "", oh_s, nh_s or oh_s, "", "", hl_s, hl_s, [], "PROMULGATION_2016", f"chalta={ch_s} khata={kh_s}")
    elif doc_kind == "FORM_6_MUTATION":
        paras = " | ".join(str(x) for x in (data.get("paragraphs") or []))
        aff = data.get("affected_surveys") or []
        n_no = str(data.get("nondh_no") or "")
        if not n_no:
            nm = re.search(r"નોંધ[^0-9૦-૯]*([0-9૦-૯]+)", paras)
            n_no = lms.normalize_digits(nm.group(1)) if nm else ""
        conn.execute(
            "INSERT INTO mutation_events (doc_id, doc_year, nondh_no, nondh_date, surveys_json, summary_text, authority_status) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (doc_id, eff_year, n_no, str(data.get("date") or ""), json.dumps(aff or srows, ensure_ascii=False), paras[:1000], str(data.get("authority_status") or data.get("stamps_note") or "")[:180]),
        )
        for idx, item in enumerate(aff or srows):
            sv = dg.strip_algo_badges(item.get("survey", ""))
            own_i = str(item.get("owner") or owner)
            _insert_land_row(conn, doc_id, eff_year, idx, sv, sv, str(item.get("ag", "")), str(item.get("ag", "")), str(item.get("ha") or item.get("area") or ""), str(item.get("ha") or item.get("area") or ""), str(item.get("aakar", "")), str(item.get("aakar", "")), own_i, own_i, [], "FORM6_MUTATION", f"nondh={n_no}")
    else:
        for idx, r in enumerate(srows):
            unw = dg.unwrap_raw_row(r)
            _insert_land_row(
                conn, doc_id, eff_year, idx,
                unw.get("survey", ""), dg.strip_algo_badges(r.get("survey", "")),
                unw.get("ag", ""), dg.strip_algo_badges(r.get("ag", "")),
                unw.get("ha", ""), dg.strip_algo_badges(r.get("ha", "")),
                unw.get("aakar", ""), dg.strip_algo_badges(r.get("aakar", "")),
                owner, owner, unw.get("struck", []),
                str(r.get("proof_status", "RAW_ONLY")),
                str(r.get("evidence", "")),
            )
    conn.commit()
    conn.close()


def main():
    ap = argparse.ArgumentParser(description="INTELDOC Human Feed Window & Longitudinal Land DB")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add")
    p_add.add_argument("project")
    p_add.add_argument("--entity", default="")
    p_add.add_argument("--pronounce", default="")
    p_add.add_argument("--alias", default="")
    p_add.add_argument("--survey", default="")
    p_add.add_argument("--ag", default="")
    p_add.add_argument("--ha", default="")
    p_add.add_argument("--aakar", default="")
    p_add.add_argument("--year", default="")
    p_add.add_argument("--doc-type", default="7/12")
    p_add.add_argument("--role", default="original_title",
                       choices=["original_title", "mutation_6", "canal_acquisition", "promulgation_audit", "modern_text_only"],
                       help="Title authority: original_title sets math baseline; promulgation_audit/modern_text_only NEVER overwrites historical area")
    p_add.add_argument("--clue", default="")
    p_add.add_argument("--raw", default="")

    p_show = sub.add_parser("show")
    p_show.add_argument("project")

    p_ing = sub.add_parser("ingest")
    p_ing.add_argument("project")
    p_ing.add_argument("doc_id")
    p_ing.add_argument("json_file")
    p_ing.add_argument("--year", default="")
    p_ing.add_argument("--doc-type", default="8A")

    p_rec = sub.add_parser("reconcile")
    p_rec.add_argument("project")

    p_ix = sub.add_parser("import-xlsx", help="Import human-edited INTELDOC_HUMAN_REVIEW.xlsx into project DB & JSONs")
    p_ix.add_argument("project")
    p_ix.add_argument("xlsx")

    args = ap.parse_args()
    if args.cmd == "add":
        d = add_feed(args.project, args)
        print(f"INTELDOC[{d['project']}] saved: {len(d['entities'])} entities, {len(d['anchors'])} anchors, {len(d['writer_hints'])} clues -> {md_path(args.project)}")
    elif args.cmd == "show":
        print(get_prompt_context(args.project, max_chars=2000) or f"(empty INTELDOC for {args.project})")
    elif args.cmd == "ingest":
        doc_data = json.load(open(args.json_file, encoding="utf-8"))
        ingest_doc(args.project, args.doc_id, args.year, args.doc_type, args.json_file, doc_data)
        print(f"Ingested {args.doc_id} into {db_path(args.project)}")
    elif args.cmd == "reconcile":
        res = reconcile_project(args.project)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "import-xlsx":
        import excel_review
        res = excel_review.import_review_xlsx(args.project, args.xlsx)
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
