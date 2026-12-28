#!/usr/bin/env python3
"""Persistent Zero-Reupload Corpus Batch Runner & Single-Bundle Exporter.

Workflow:
1. Hitul uploads his raw 7/12 + 8A archive ONCE -> saved permanently in `projects/<proj>/raw_corpus/`.
2. `batch_project.py setup <proj> <zip_or_dir>` extracts & indexes all `.pdf/.jpg/.png` pages cleanly.
3. `batch_project.py run <proj>` processes every scan/PDF page with 15-RPM rate pacing & crash-resume,
   runs `inteldoc.reconcile_project(<proj>)`, writes `BATCH_SUMMARY.md`, and bundles everything into
   ONE single archive `projects/<proj>/<proj>-results-bundle.zip` for quick debugging/iteration.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from typing import Dict, List

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
WS = os.environ.get("INTEL_WORKSPACE", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, TOOLS_DIR)

import inteldoc

try:
    import fitz
except ImportError:
    fitz = None

EXTS = (".jpg", ".jpeg", ".png", ".pdf", ".heic", ".heif")


def is_valid_doc(rel_path: str) -> bool:
    """Ignore macOS AppleDouble junk (`__MACOSX/`, `._*`) while accepting docs/images/HEIC."""
    parts = rel_path.replace("\\", "/").split("/")
    base = parts[-1] if parts else ""
    if "__MACOSX" in parts or base.startswith("._"):
        return False
    return base.lower().endswith(EXTS)


def corpus_dir(project: str) -> str:
    pdir = inteldoc.proj_dir(project)
    orig = os.path.join(pdir, "original_docs")
    raw_c = os.path.join(pdir, "raw_corpus")
    if os.path.isdir(orig) and not os.path.isdir(raw_c):
        return orig
    os.makedirs(raw_c, exist_ok=True)
    return raw_c


def safe_extract_source(project: str, source_path: str) -> int:
    """Copy directory or extract ZIP cleanly into `raw_corpus/` and save Windows original rel-path map."""
    dst = corpus_dir(project)
    pdir = inteldoc.proj_dir(project)
    omap_p = os.path.join(pdir, "orig_paths.json")
    omap = json.load(open(omap_p, encoding="utf-8")) if os.path.exists(omap_p) else {}
    added = 0
    if zipfile.is_zipfile(source_path):
        with zipfile.ZipFile(source_path) as z:
            for info in z.infolist():
                if info.is_dir() or not is_valid_doc(info.filename):
                    continue
                orig_rel = info.filename.replace("\\", "/").lstrip("/")
                clean_rel = re.sub(r"[^a-zA-Z0-9_./-]+", "_", orig_rel).lstrip("/")
                if ".." in clean_rel.split("/"):
                    continue
                target = os.path.join(dst, clean_rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                win_val = "original_docs\\" + orig_rel.replace("/", "\\")
                omap[re.sub(r"[^a-z0-9]+", "", clean_rel.lower())] = win_val
                omap[re.sub(r"[^a-z0-9]+", "", os.path.basename(orig_rel).lower())] = win_val
                omap.setdefault(re.sub(r"[^a-z0-9]+", "", os.path.splitext(clean_rel)[0].lower()), win_val)
                omap.setdefault(re.sub(r"[^a-z0-9]+", "", os.path.splitext(os.path.basename(orig_rel))[0].lower()), win_val)
                added += 1
    elif os.path.isdir(source_path):
        for dp, _, fs in os.walk(source_path):
            for fn in sorted(fs):
                rel = os.path.relpath(os.path.join(dp, fn), source_path)
                if not is_valid_doc(rel):
                    continue
                target = os.path.join(dst, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(os.path.join(dp, fn), target)
                added += 1
    elif os.path.isfile(source_path) and is_valid_doc(source_path):
        shutil.copy2(source_path, os.path.join(dst, os.path.basename(source_path)))
        added += 1
    if omap:
        with open(omap_p, "w", encoding="utf-8") as mf:
            json.dump(omap, mf, indent=2, ensure_ascii=False)
    return added


def guess_year(rel_path: str) -> str:
    m = re.findall(r"(?<!\d)(19[4-9]\d|20[0-2]\d)(?!\d)", rel_path)
    return m[-1] if m else ""


def discover_jobs(project: str) -> List[Dict]:
    """Expand raw_corpus files (and multi-page PDFs) into deterministic per-page job records."""
    root = corpus_dir(project)
    jobs = []
    for dp, _, fs in os.walk(root):
        for fn in sorted(fs):
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            if not is_valid_doc(rel):
                continue
            slug_base = re.sub(r"[^a-zA-Z0-9_-]+", "-", os.path.splitext(rel)[0]).strip("-")
            yr = guess_year(rel)
            pages = 1
            if fn.lower().endswith(".pdf") and fitz:
                try:
                    pages = max(1, fitz.open(full).page_count)
                except Exception:
                    pages = 1
            for pg in range(1, pages + 1):
                did = slug_base if pages == 1 else f"{slug_base}-p{pg}"
                jobs.append({"file": full, "rel": rel, "page": pg, "pages": pages, "doc_id": did, "year": yr})
    jobs.sort(key=lambda j: (j["year"] or "9999", j["rel"], j["page"]))
    return jobs


def export_bundle(project: str, run_results: List[Dict], reconcile_res: Dict) -> str:
    """Write BATCH_SUMMARY.md and bundle outputs + DB + INTELDOC into 1 shareable ZIP."""
    pdir = inteldoc.proj_dir(project)
    summary_md = os.path.join(pdir, "BATCH_SUMMARY.md")
    ok_cnt = sum(1 for r in run_results if r["status"] in ("PASS", "SKIP_DONE"))
    fail_cnt = sum(1 for r in run_results if r["status"] == "FAIL")

    lines = [
        f"# Batch Corpus Report: {inteldoc.safe_slug(project)}",
        f"Generated: `{datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}`",
        f"Jobs: **{len(run_results)}** | OK/Resumed: **{ok_cnt}** | Failed: **{fail_cnt}**",
        f"SQLite Reconcile: `total_rows={reconcile_res.get('total_rows', 0)}`, "
        f"`reconciled={reconcile_res.get('reconciled', 0)}`, `conflicts={len(reconcile_res.get('conflicts', []))}`\n",
        "| Doc ID | Source | Page | Year | Status | Notes |",
        "|---|---|---:|---:|---|---|",
    ]
    for r in run_results:
        lines.append(f"| `{r['doc_id']}` | `{r['rel']}` | {r['page']} | {r['year'] or '-'} | **{r['status']}** | {r.get('note', '')[:80]} |")
    if reconcile_res.get("conflicts"):
        lines.append("\n## Title Drift / Conflict Alerts")
        for c in reconcile_res["conflicts"]:
            lines.append(f"- `{json.dumps(c, ensure_ascii=False)}`")
    with open(summary_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    bundle_zip = os.path.join(pdir, f"{inteldoc.safe_slug(project)}-results-bundle.zip")
    import algomatrix as am_mod
    health_md = os.path.join(pdir, "CORPUS_HEALTH.md")
    try:
        sys.path.insert(0, os.path.join(WS, "scripts"))
        import corpus_health_check as chc
        h_rep = chc.audit_project_dir(pdir)
        with open(health_md, "w", encoding="utf-8") as hf:
            hf.write(chc.format_health_md(h_rep))
    except Exception:
        pass
    idx_path = os.path.join(pdir, "OPTICAL_ARCHIVE_INDEX.json")
    with open(idx_path, "w", encoding="utf-8") as af:
        json.dump(am_mod.archive_stats(project), af, indent=2, ensure_ascii=False)
    with zipfile.ZipFile(bundle_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for fn in ("BATCH_SUMMARY.md", "CORPUS_HEALTH.md", "INTELDOC.md", "inteldoc.json", "land_ledger.db", "INTELDOC_HUMAN_REVIEW.md", "HUMAN_REVIEW_CARD.jpg", "INTELDOC_HUMAN_REVIEW.xlsx", "OPTICAL_ARCHIVE_INDEX.json", "reading_memory.json", "READING_LESSONS.md"):
            fp = os.path.join(pdir, fn)
            if os.path.exists(fp):
                z.write(fp, fn)
        mb = os.path.join(WS, "memory-system", "MODEL_BRAIN.md")
        if os.path.exists(mb):
            z.write(mb, "MODEL_BRAIN.md")
        for sub in ("rebuilt_pdfs", "extracted_json", "review_media"):
            sdir = os.path.join(pdir, sub)
            if os.path.isdir(sdir):
                for dp, _, fs in os.walk(sdir):
                    for f in sorted(fs):
                        if f.endswith((".pdf", ".json", ".jpg", ".png")) and "_work_" not in f:
                            fp = os.path.join(dp, f)
                            rel_in_sub = os.path.relpath(fp, sdir).replace("\\", "/")
                            z.write(fp, f"{sub}/{rel_in_sub}")
    return bundle_zip


def _is_job_cleanly_done(pdf_out: str, json_out: str) -> bool:
    """Only resume-skip when BOTH final PDF & clean QA=PASS/SKIPPED JSON exist."""
    if not (os.path.exists(pdf_out) and os.path.getsize(pdf_out) > 1024 and os.path.exists(json_out)):
        return False
    try:
        meta_qa = str(json.load(open(json_out, encoding="utf-8")).get("_meta", {}).get("qa", ""))
        return not meta_qa.upper().startswith(("FAIL", "QA_ERROR"))
    except Exception:
        return False


def _json_needs_rerender(json_out: str) -> bool:
    """Detect already-extracted PASS JSONs affected by pre-v7.6 2D-table / structured_rows / script slips."""
    try:
        txt = open(json_out, encoding="utf-8").read()
        d = json.loads(txt)
        meta_qa = str(d.get("_meta", {}).get("qa", ""))
        if meta_qa.upper().startswith(("FAIL", "QA_ERROR")):
            return False
        tbls = d.get("tables") or []
        is_2d = bool(tbls and isinstance(tbls[0], list) and any(not isinstance(c, list) for c in tbls[0]))
        dropped_srows = bool(d.get("structured_rows") and not tbls)
        foreign_indic = any((0x0900 <= ord(c) <= 0x0A7F) or ord(c) == 0x25CC for c in txt)
        return is_2d or dropped_srows or foreign_indic
    except Exception:
        return False


def _job_needs_algomatrix(json_out: str, include_existing: bool = False, only_unresolved: bool = False) -> bool:
    """Detect handwritten, uncertain, or math-mismatch corpus jobs eligible for Algomatrix upgrade."""
    if not os.path.exists(json_out):
        return False
    try:
        txt = open(json_out, encoding="utf-8").read()
        d = json.loads(txt)
        if d.get("algomatrix_audit"):
            if not include_existing:
                return False
            if only_unresolved:
                cc_st = str((d.get("_meta") or {}).get("cross_confirm", {}).get("status", ""))
                has_unverified_row = any(
                    not any(t in str(r.get("proof_status", "")) for t in ("[HUMAN-VERIFIED", "[HUMAN-PHASE2", "[UNREADABLE-"))
                    for r in (d.get("structured_rows") or [])
                )
                if cc_st != "NEEDS_TALATI_CONFIRM" and "[UNCERTAIN" not in txt and not has_unverified_row:
                    return False
                # Proceed to inspect eligibility directly below
        import guj_doc_rebuilder as gdr
        import doc_grounding as dg
        did = os.path.basename(json_out)[:-5]
        kind = str((d.get("_meta") or {}).get("doc_kind") or dg.classify_doc_kind(d, did))
        if gdr._is_form12_crop_sheet(d) or gdr._is_computer_edhara_printout(d) or kind in ("FORM_7_12", "PROMULGATION_HYBRID"):
            return False
        if kind == "FORM_6_MUTATION" and not d.get("structured_rows"):
            return False
        if kind in ("FORM_8A_LEDGER", "GRASS_CARD_8A") or gdr.classify_layout(d) == "HANDWRITTEN_LEDGER":
            return True
        rows = d.get("structured_rows") or []
        if not rows:
            return False
        if only_unresolved and d.get("algomatrix_audit"):
            cc_st = str((d.get("_meta") or {}).get("cross_confirm", {}).get("status", ""))
            has_unverified_row = any(
                not any(t in str(r.get("proof_status", "")) for t in ("[HUMAN-VERIFIED", "[HUMAN-PHASE2", "[UNREADABLE-"))
                for r in rows
            )
            if cc_st != "NEEDS_TALATI_CONFIRM" and "[UNCERTAIN" not in txt and not has_unverified_row:
                return False
        if kind == "CANAL_LIST" and ("[UNCERTAIN" in json.dumps({"holder": d.get("holder_name"), "rows": rows}, ensure_ascii=False) or (only_unresolved and any(not str(r.get("proof_status", "")).startswith("[HUMAN-") for r in rows))):
            return True
        if "[UNCERTAIN" in json.dumps({"holder": d.get("holder_name"), "rows": rows}, ensure_ascii=False):
            return True
        import land_math_solver as lms
        aud = lms.audit_8a_rows(rows, d.get("totals") or {})
        if aud.get("row_issues"):
            return True
        if dg.doc_kind_supports_8a_math(kind) and any(aud["vertical"][k].get("status") in ("MISMATCH", "UNPARSED") for k in ("ag", "ha", "aakar")):
            return True
    except Exception:
        pass
    return False


def _write_progress(pdir: str, total: int, results: List[Dict], durations: List[float], current: str):
    done = len(results)
    ok_cnt = sum(1 for r in results if r["status"] in ("PASS", "SKIP_DONE"))
    fail_cnt = sum(1 for r in results if r["status"] == "FAIL")
    avg_s = round(sum(durations) / len(durations), 2) if durations else 0.0
    rem = max(0, total - done)
    prog = {
        "updated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_jobs": total,
        "processed_jobs": done,
        "ok_count": ok_cnt,
        "fail_count": fail_cnt,
        "remaining": rem,
        "avg_sec_per_active_job": avg_s,
        "eta_seconds": int(rem * (avg_s or 9.0)),
        "current_doc": current,
        "failed_docs": [{"doc_id": r["doc_id"], "note": r.get("note", "")} for r in results if r["status"] == "FAIL"],
    }
    with open(os.path.join(pdir, "BATCH_PROGRESS.json"), "w", encoding="utf-8") as f:
        json.dump(prog, f, indent=2, ensure_ascii=False)


def assign_job_lane(
    job: dict,
    json_path: str = "",
    explicit_provider: str = "auto",
    multi_lane: bool = False,
    job_index: int = 0,
    has_bynara: bool = True,
) -> tuple[str, str]:
    """Deterministically route a page job to Lane A (Gemini strong) or Lane B (Bynara Vision)."""
    exp = str(explicit_provider or "auto").strip().lower()
    if exp and exp != "auto":
        return ("lane_b" if exp == "bynara" else "lane_a", exp)
    if not multi_lane:
        return ("lane_a", "auto")

    did = str(job.get("doc_id") or "").lower()
    src = str(job.get("file") or "").lower()
    doc_kind = ""
    if json_path and os.path.exists(json_path):
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            doc_kind = str(((data.get("_meta") or {}).get("doc_kind") or "")).upper()
        except Exception:
            doc_kind = ""

    # Typed/continuation/canal pages route cleanly onto Lane B (Bynara Vision)
    is_cont = any(k in did for k in ("-p2", "-p3", "-p4", "_p2", "_p3", "_p4", "canal", "grass", "8a"))
    is_hard_p1 = (
        any(k in did for k in ("-p1", "_p1", "varsai", "hakk", "ramji", "monghi", "mutation"))
        or doc_kind in {"FORM_6_MUTATION", "PROMULGATION_HYBRID"}
        or (src.endswith(".heic") and not is_cont)
    )
    use_bynara = bool(has_bynara)
    if doc_kind in {"CANAL_LIST", "GRASS_CARD_8A", "GENERAL"} or is_cont:
        return ("lane_b", "bynara" if use_bynara else "auto")
    if is_hard_p1:
        return ("lane_a", "auto")
    # Balanced round-robin split for neutral pages when 2+ lanes are active
    if job_index % 2 == 1:
        return ("lane_b", "bynara" if use_bynara else "auto")
    return ("lane_a", "auto")


def _has_human_mark_row(row: Dict) -> bool:
    ps = str(row.get("proof_status", "") or "")
    nt = str(row.get("notes", "") or "")
    return (
        any(ps.startswith(pfx) for pfx in ("[HUMAN-VERIFIED", "[HUMAN-PHASE2", "[UNREADABLE-"))
        or "[EYE:" in nt
    )


def _merge_preserved_human_marks(old_json_path: str, new_json_path: str) -> None:
    """Never lose Human Excel marks, verified totals, or non-empty ledger rows across --force/reground runs."""
    if not (old_json_path and os.path.exists(old_json_path) and new_json_path and os.path.exists(new_json_path)):
        return
    try:
        old_d = json.load(open(old_json_path, encoding="utf-8"))
        new_d = json.load(open(new_json_path, encoding="utf-8"))
    except Exception:
        return

    old_rows = old_d.get("structured_rows") or []
    new_rows = new_d.get("structured_rows") or []
    changed = False

    old_has_human = any(_has_human_mark_row(r) for r in old_rows if isinstance(r, dict)) or bool(old_d.get("totals_human_verified") or old_d.get("talati_math_error_confirmed"))

    # Guard 1: If re-extraction collapsed to empty structured_rows while prior JSON had human marks or valid rows, keep prior rows/tables
    if old_rows and not new_rows and old_has_human:
        new_d["structured_rows"] = list(old_rows)
        new_rows = new_d["structured_rows"]
        if not (new_d.get("tables") or []) and old_d.get("tables"):
            new_d["tables"] = old_d["tables"]
        if not str(new_d.get("doc_kind") or (new_d.get("_meta") or {}).get("doc_kind") or "") and (old_d.get("doc_kind") or (old_d.get("_meta") or {}).get("doc_kind")):
            dk = old_d.get("doc_kind") or (old_d.get("_meta") or {}).get("doc_kind")
            new_d["doc_kind"] = dk
            new_d.setdefault("_meta", {})["doc_kind"] = dk
        new_d.setdefault("_meta", {})["preserve_guard"] = "kept_old_rows_vs_empty_reextract"
        changed = True
    elif old_rows:
        # Guard 2: Row-by-row merge for any human-verified/phase2/unreadable marks
        for idx, old_r in enumerate(old_rows):
            if not isinstance(old_r, dict) or not _has_human_mark_row(old_r):
                continue
            if idx < len(new_rows) and isinstance(new_rows[idx], dict):
                nr = new_rows[idx]
                nr.setdefault("algo_raw", old_r.get("algo_raw") or {k: nr.get(k, "") for k in ("survey", "ag", "ha", "aakar", "struck", "notes")})
                for k in ("survey", "ag", "ha", "aakar", "proof_status"):
                    if old_r.get(k):
                        nr[k] = old_r[k]
                if old_r.get("algo_prob") is not None:
                    nr["algo_prob"] = old_r["algo_prob"]
                old_notes = str(old_r.get("notes", "") or "")
                new_notes = str(nr.get("notes", "") or "")
                if "[EYE:" in old_notes and old_notes not in new_notes:
                    nr["notes"] = (new_notes + " " + old_notes).strip()
                if not nr.get("bbox_1000") and old_r.get("bbox_1000"):
                    nr["bbox_1000"] = old_r["bbox_1000"]
                changed = True
            else:
                while len(new_rows) < idx:
                    new_rows.append({"survey": "", "ag": "", "ha": "", "aakar": "", "notes": "", "proof_status": "[PRESERVED-GAP]"})
                new_rows.append(dict(old_r))
                changed = True
        new_d["structured_rows"] = new_rows

    # Guard 3: Page-level human-verified totals, Talati error confirmation & year preservation
    if old_d.get("totals_human_verified"):
        new_d["totals_human_verified"] = True
        if old_d.get("totals_raw"):
            new_d.setdefault("totals_raw", old_d["totals_raw"])
        if old_d.get("totals"):
            new_d["totals"] = old_d["totals"]
        new_d["cross_confirm_flags"] = []
        changed = True
    if old_d.get("talati_math_error_confirmed"):
        new_d["talati_math_error_confirmed"] = True
        if old_d.get("talati_math_note"):
            new_d["talati_math_note"] = old_d["talati_math_note"]
        new_d["cross_confirm_flags"] = []
        changed = True
    for yk in ("doc_year", "date"):
        if old_d.get(yk) and not new_d.get(yk) and old_has_human:
            new_d[yk] = old_d[yk]
            changed = True
    if old_d.get("totals_bbox_1000") and not new_d.get("totals_bbox_1000") and old_has_human:
        new_d["totals_bbox_1000"] = old_d["totals_bbox_1000"]
        changed = True
    if (old_d.get("_meta") or {}).get("year") and not (new_d.get("_meta") or {}).get("year") and old_has_human:
        new_d.setdefault("_meta", {})["year"] = old_d["_meta"]["year"]
        changed = True

    if changed:
        try:
            import algomatrix as am
            am._sync_solved_rows_to_tables(new_d, new_d.get("structured_rows") or [])
        except Exception:
            pass
        with open(new_json_path, "w", encoding="utf-8") as jf:
            json.dump(new_d, jf, indent=2, ensure_ascii=False)


def _run_batch_move_json(prefix_json: str, json_out: str) -> None:
    _merge_preserved_human_marks(json_out, prefix_json)
    shutil.move(prefix_json, json_out)


def run_batch(project: str, args):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    pdir = inteldoc.proj_dir(project)
    out_pdfs = os.path.join(pdir, "rebuilt_pdfs")
    out_jsons = os.path.join(pdir, "extracted_json")
    os.makedirs(out_pdfs, exist_ok=True)
    os.makedirs(out_jsons, exist_ok=True)

    rebuilder = os.path.join(TOOLS_DIR, "guj_doc_rebuilder.py")
    jobs = discover_jobs(project)
    if not jobs:
        print(f"No PDF/JPG/PNG files found in {corpus_dir(project)}")
        return

    if getattr(args, "algomatrix_doubtful", False) and getattr(args, "use_corpus_priors", False):
        import algomatrix as am
        v_res = am.build_corpus_vault(project)
        print(f"ExemplarVault indexed: {v_res.get('indexed_patches', 0)} patches across {len(v_res.get('surveys', []))} surveys")

    multi_lane = bool(getattr(args, "multi_lane", False))
    workers = max(1, min(int(getattr(args, "workers", 1) or 1), 2 if multi_lane else 4))
    if multi_lane and workers < 2:
        workers = 2
    explicit_provider = str(getattr(args, "vision_provider", "auto") or "auto").strip().lower()
    try:
        import vision_bridge as vb
        has_bynara = bool(vb._discover_connector_http("custom.bynara")) or os.environ.get("ALLOW_BYNARA_LANE") == "1"
    except Exception:
        has_bynara = os.environ.get("ALLOW_BYNARA_LANE") == "1"
    if (multi_lane or workers > 1) and explicit_provider == "auto" and not has_bynara:
        print("WARN: custom.bynara connector not detected; parallel workers will share default 'auto' routing.")

    doc_filters = [str(x).strip().lower() for x in (getattr(args, "docs", None) or []) if str(x).strip()]
    only_unres = bool(getattr(args, "only_unresolved", False))
    inc_exist = bool(getattr(args, "replay_archive", False) or getattr(args, "refresh_vision", False) or only_unres)

    indexed_results: list[tuple[int, dict]] = []
    durations: list[float] = []
    pending_by_lane: dict[str, list[dict]] = {"lane_a": [], "lane_b": []}
    active_job_idx = 0

    for idx, job in enumerate(jobs):
        did = job["doc_id"]
        prefix = os.path.join(out_pdfs, did)
        pdf_out, json_out = prefix + ".pdf", os.path.join(out_jsons, did + ".json")

        if doc_filters and not any(flt in did.lower() for flt in doc_filters):
            indexed_results.append((idx, {**job, "status": "SKIP_DONE" if os.path.exists(pdf_out) else "SKIP_FILTER", "note": "filtered out (--docs)"}))
            continue

        clean_done = _is_job_cleanly_done(pdf_out, json_out)
        algo_upgrade = bool(getattr(args, "algomatrix_doubtful", False) and _job_needs_algomatrix(json_out, include_existing=inc_exist, only_unresolved=only_unres))
        rerender_existing = bool(not algo_upgrade and getattr(args, "rerender_affected", False) and clean_done and _json_needs_rerender(json_out))
        if not args.force and clean_done and not rerender_existing and not algo_upgrade:
            indexed_results.append((idx, {**job, "status": "SKIP_DONE", "note": "already built (resume)"}))
            _write_progress(pdir, len(jobs), [r for _, r in indexed_results], durations, did)
            continue

        lane_name, lane_provider = assign_job_lane(
            job,
            json_path=json_out,
            explicit_provider=explicit_provider,
            multi_lane=(multi_lane or workers >= 2),
            job_index=active_job_idx,
            has_bynara=has_bynara,
        )
        # If workers == 1, keep single-queue FIFO ordering
        if workers == 1:
            lane_name = "lane_a"
        elif workers >= 2 and lane_provider != "bynara" and not multi_lane and explicit_provider == "auto":
            lane_name = "lane_b" if (active_job_idx % 2 == 1) else "lane_a"
        active_job_idx += 1
        pending_by_lane.setdefault(lane_name, []).append({
            "idx": idx,
            "job": job,
            "did": did,
            "prefix": prefix,
            "pdf_out": pdf_out,
            "json_out": json_out,
            "algo_upgrade": algo_upgrade,
            "rerender_existing": rerender_existing,
            "lane_name": lane_name,
            "lane_provider": lane_provider,
        })

    state_lock = threading.Lock()

    def _run_lane(items: list[dict], lane_delay_s: float):
        for pos, item in enumerate(items):
            job = item["job"]
            did = item["did"]
            prefix = item["prefix"]
            pdf_out = item["pdf_out"]
            json_out = item["json_out"]
            algo_upgrade = item["algo_upgrade"]
            rerender_existing = item["rerender_existing"]
            lane_provider = item["lane_provider"]

            cmd = [
                sys.executable, rebuilder, job["file"], prefix,
                "--project", project, "--doc-id", did, "--page", str(job["page"]),
                "--pii-policy", args.pii_policy, "--skip-review-xlsx",
                "--vision-provider", lane_provider,
            ]
            if algo_upgrade:
                cmd.extend(["--from-json", json_out, "--algomatrix"])
                if getattr(args, "refresh_vision", False):
                    cmd.append("--refresh-vision")
                if getattr(args, "replay_archive", False):
                    cmd.append("--replay-archive")
                if getattr(args, "use_corpus_priors", False):
                    cmd.append("--use-corpus-priors")
            elif rerender_existing:
                cmd.extend(["--from-json", json_out])
            if job["year"]:
                cmd.extend(["--year", job["year"]])
            if args.skip_visual_qa or getattr(args, "replay_archive", False):
                cmd.append("--skip-visual-qa")

            t_job = time.time()
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                timed_out = False
            except subprocess.TimeoutExpired:
                p = None
                timed_out = True
            elapsed = time.time() - t_job

            if p is not None and os.path.exists(prefix + ".json"):
                _run_batch_move_json(prefix + ".json", json_out)
            if p is not None and p.returncode == 0 and os.path.exists(pdf_out):
                mode_tag = "algomatrix-doubtful" if algo_upgrade else ("re-rendered from JSON" if rerender_existing else f"{os.path.getsize(pdf_out)}B")
                row_res = {**job, "status": "PASS", "lane": item["lane_name"], "provider": lane_provider, "note": f"{mode_tag} [{item['lane_name']}:{lane_provider}] ({elapsed:.1f}s)"}
            else:
                if os.path.exists(pdf_out):
                    os.replace(pdf_out, prefix + ".qa_failed.pdf")
                if timed_out:
                    msg = f"TimeoutExpired (600s) [{item['lane_name']}:{lane_provider}]"
                else:
                    err = (p.stderr or p.stdout).strip().splitlines() if p is not None else []
                    msg = (err[-1] if err else f"rc={p.returncode if p else -1}")[:120]
                row_res = {**job, "status": "FAIL", "lane": item["lane_name"], "provider": lane_provider, "note": msg}

            with state_lock:
                if not rerender_existing or algo_upgrade:
                    durations.append(elapsed)
                indexed_results.append((item["idx"], row_res))
                ordered = [r for _, r in sorted(indexed_results, key=lambda pair: pair[0])]
                _write_progress(pdir, len(jobs), ordered, durations, did)

            if pos + 1 < len(items) and lane_delay_s > 0 and not rerender_existing and not getattr(args, "replay_archive", False):
                time.sleep(lane_delay_s)

    active_lanes = [(lname, q) for lname, q in pending_by_lane.items() if q]
    if len(active_lanes) > 1 and workers >= 2:
        print(f"MULTI-LANE BATCH: {', '.join(f'{ln}={len(q)} jobs' for ln, q in active_lanes)}")
        with ThreadPoolExecutor(max_workers=min(workers, len(active_lanes))) as pool:
            futs = []
            for lname, q in active_lanes:
                # Gemini respects 4.5s (13 RPM); Bynara respects 2.4s (25 RPM, conc=1)
                pace = min(float(args.delay_s), 2.4) if (lname == "lane_b" and has_bynara) else float(args.delay_s)
                futs.append(pool.submit(_run_lane, q, pace))
            for fut in futs:
                fut.result()
    else:
        for lname, q in active_lanes:
            pace = min(float(args.delay_s), 2.4) if (lname == "lane_b" and explicit_provider == "bynara") else float(args.delay_s)
            _run_lane(q, pace)

    results = [r for _, r in sorted(indexed_results, key=lambda pair: pair[0])]

    import algomatrix as am
    rev_res = am.export_human_review_queue(project)
    if rev_res.get("review_items") or rev_res.get("review_xlsx"):
        print(f"HUMAN REVIEW QUEUE: {rev_res.get('review_items', 0)} unresolved cells -> {rev_res.get('review_xlsx') or rev_res.get('review_md')}")
    rec = inteldoc.reconcile_project(project)
    bundle = export_bundle(project, results, rec)
    print(f"BATCH COMPLETE: {len(results)} jobs | bundle -> {bundle} ({os.path.getsize(bundle):,} bytes)")
    print(json.dumps(rec, ensure_ascii=False))


def reground_project(project: str, delay_s: float = 4.5, skip_reextract: bool = False) -> Dict:
    """V10 systemic cleanup & pixel BBox grounding across existing corpus JSONs/archive."""
    import doc_grounding as dg
    import algomatrix as am
    import reading_learner as rl

    pdir = inteldoc.proj_dir(project)
    jdir = os.path.join(pdir, "extracted_json")
    rdir = os.path.join(pdir, "rebuilt_pdfs")
    rebuilder = os.path.join(TOOLS_DIR, "guj_doc_rebuilder.py")
    jobs_by_id = {j["doc_id"]: j for j in discover_jobs(project)}

    reclassified = 0
    reextracted = 0
    grounded_pages = 0
    cleared_false_audits = 0
    timed_out_docs = []

    # Pre-scan parent kinds, Nondh citation years, and Form-6 survey/khata signatures so cropped/undated siblings inherit provenance!
    parent_kinds = {}
    parent_years = {}
    nondh_years = {}
    survey_sig_years = []
    json_names = [fn for fn in (sorted(os.listdir(jdir)) if os.path.isdir(jdir) else []) if fn.endswith(".json")]
    for fn in json_names:
        did_p = fn[:-5]
        try:
            dp = json.load(open(os.path.join(jdir, fn), encoding="utf-8"))
        except Exception:
            continue
        k_p = dg.classify_doc_kind(dp, did_p)
        p_id = dg.infer_parent_doc(did_p)
        if k_p != "GENERAL_PROSE_OR_TABLE" and (did_p.endswith("-p1") or p_id not in parent_kinds):
            parent_kinds[p_id] = k_p
        yr_p = dg.infer_doc_year(dp, did_p, (jobs_by_id.get(did_p) or {}).get("year", ""))
        if yr_p and (did_p.endswith("-p1") or p_id not in parent_years):
            parent_years[p_id] = yr_p
        if yr_p:
            nd = str(dp.get("nondh_no") or (dp.get("header_meta") or {}).get("nondh_no") or (dp.get("form6_forensics") or {}).get("left_nondh_no") or "").strip()
            nd_norm = dg.lms.normalize_digits(nd)
            if nd_norm and nd_norm not in nondh_years:
                nondh_years[nd_norm] = (yr_p, did_p)
            tok_set = set(re.findall(r"\d{2,3}", dg.lms.normalize_digits(json.dumps({"p": dp.get("paragraphs"), "s": dp.get("affected_surveys"), "t": dp.get("tables")}, ensure_ascii=False))))
            if len(tok_set) >= 6:
                survey_sig_years.append((did_p, yr_p, tok_set))

    for fn in json_names:
        did = fn[:-5]
        jp = os.path.join(jdir, fn)
        try:
            d = json.load(open(jp, encoding="utf-8"))
        except Exception:
            continue

        meta_prev = json.dumps(d.get("_meta") or {}, sort_keys=True, ensure_ascii=False)
        meta = d.setdefault("_meta", {})
        kind = dg.classify_doc_kind(d, did)
        parent_id = dg.infer_parent_doc(did)
        if kind == "GENERAL_PROSE_OR_TABLE" and not str(d.get("title") or "").strip() and parent_kinds.get(parent_id) == "FORM_7_12":
            kind = "FORM_7_12"
        meta["doc_kind"] = kind
        meta["parent_doc"] = parent_id
        job = jobs_by_id.get(did) or {}
        yr_eff = dg.infer_doc_year(d, did, job.get("year", "")) or parent_years.get(parent_id, "")
        if not yr_eff:
            # Resolve cropped continuation sheets (`IMG_4994` -> `IMG_4995` 2008) & Nondh-cited ledgers (`IMG_4992` `૩૨૪ થી` -> `Varsai` 1971)
            d_blob_n = dg.lms.normalize_digits(json.dumps({"p": d.get("paragraphs"), "s": d.get("structured_rows"), "t": d.get("tables")}, ensure_ascii=False))
            for nm in re.findall(r"(?:નં\.?|નોંધ|થી)\s*[:\-]?\s*(\d{2,4})|\b(\d{2,4})\s*થી\b", d_blob_n):
                nd_ref = nm[0] or nm[1]
                if nd_ref in nondh_years:
                    yr_eff = nondh_years[nd_ref][0]
                    meta["derived_year_ref"] = f"{yr_eff} (via Nondh {nd_ref} in {nondh_years[nd_ref][1]})"
                    break
            if not yr_eff:
                d_toks = set(re.findall(r"\d{2,3}", d_blob_n))
                best_ov = (0, "", "")
                for s_did, s_yr, s_toks in survey_sig_years:
                    if s_did == did:
                        continue
                    ov = len(d_toks & s_toks)
                    if ov >= 6 and ov > best_ov[0]:
                        best_ov = (ov, s_yr, s_did)
                if best_ov[0] >= 6:
                    yr_eff = best_ov[1]
                    meta["derived_year_ref"] = f"{yr_eff} (sibling {best_ov[2]}, {best_ov[0]} shared numbers)"
        meta["inferred_year"] = yr_eff
        reclassified += 1

        # Unwrap any nested algo_raw chains
        rows = d.get("structured_rows") or []
        raw_changed = False
        for ui in range(len(rows)):
            unwrapped = dg.unwrap_raw_row(rows[ui])
            if rows[ui].get("algo_raw") != unwrapped:
                rows[ui]["algo_raw"] = unwrapped
                raw_changed = True
        dirty_json = raw_changed or (json.dumps(meta, sort_keys=True, ensure_ascii=False) != meta_prev)

        # Detect schemas broken by legacy 8-A shoehorning, blank Form-7/12s, split-Ha, or missing Form-6 tables
        import guj_doc_rebuilder as _gdr
        sr_blob = " ".join(str(r.get("survey", "")) + " " + str(r.get("ag", "")) + " " + str(r.get("name", "")) for r in rows)
        f7_d = d.get("form7") or {}
        has_split_ha = isinstance(f7_d, dict) and any(
            str(f7_d.get(hk) or "").strip() in ("0", "1", "2", "૦", "૧", "૨") and str(f7_d.get(ak) or "").strip()
            for hk, ak in (("cultivable_ha", "cultivable_ag"), ("total_ha", "total_ag"))
        )
        bad_7_12 = kind == "FORM_7_12" and (
            (not f7_d and not d.get("form12_crops") and not d.get("tables"))
            or (not f7_d and not d.get("form12_crops") and (bool(rows) or bool(d.get("algomatrix_audit")) or bool(re.search(r"(?:19\d{2}|૧૯\d{2}|બાગાયત|રામજી)", sr_blob))))
            or has_split_ha
        )
        bad_grass = kind == "GRASS_CARD_8A" and (
            len(rows) > 8 or any(k in sr_blob for k in ("ગાય", "ભેંસ", "બળદ", "ઢોર"))
        )
        tbl_body_n = _gdr._table_body_rows(_gdr._extract_tables_list(d.get("tables")))
        bad_form6 = kind == "FORM_6_MUTATION" and (
            (not d.get("affected_surveys") and tbl_body_n == 0 and not rows)
            or (bool(d.get("algomatrix_audit")) and not d.get("affected_surveys"))
            or (bool(rows) and any(len(str(r.get("survey", ""))) > 25 for r in rows))
        )
        bad_8a_empty = (kind == "FORM_8A_LEDGER" and len(rows) == 0)

        if not skip_reextract and (bad_7_12 or bad_grass or bad_form6 or bad_8a_empty) and job.get("file") and os.path.exists(job["file"]):
            pref = os.path.join(rdir, did)
            cmd = [
                sys.executable, rebuilder, job["file"], pref,
                "--project", project, "--doc-id", did, "--page", str(job.get("page", 1)),
                "--skip-review-xlsx", "--skip-visual-qa", "--algomatrix",
            ]
            if job.get("year"):
                cmd.extend(["--year", job["year"]])
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
                if p.returncode == 0 and os.path.exists(pref + ".json"):
                    _run_batch_move_json(pref + ".json", jp)
                    d = json.load(open(jp, encoding="utf-8"))
                    reextracted += 1
                    dirty_json = False
            except subprocess.TimeoutExpired:
                timed_out_docs.append(f"{did}:stepA_timeout_900s")
                print(f"[TIMEOUT] {did} re-extract exceeded 900s — keeping existing JSON cleanly")
            if delay_s > 0:
                time.sleep(delay_s)
            kind = str((d.get("_meta") or {}).get("doc_kind") or kind)

        # Clear bogus 8-A audit/math flags on non-8A layouts while keeping genuine UNCERTAIN_NEEDS_REVIEW items
        if kind in ("FORM_7_12", "PROMULGATION_HYBRID") or (kind == "FORM_6_MUTATION" and not d.get("affected_surveys") and not d.get("structured_rows")):
            kept_audits = [
                a for a in (d.get("algomatrix_audit") or [])
                if isinstance(a, dict) and a.get("status") == "UNCERTAIN_NEEDS_REVIEW"
            ]
            if len(kept_audits) != len(d.get("algomatrix_audit") or []) or d.get("cross_confirm_flags"):
                d["algomatrix_audit"] = kept_audits
                d["cross_confirm_flags"] = []
                cleared_false_audits += 1
                dirty_json = True

        if dirty_json:
            with open(jp, "w", encoding="utf-8") as jf:
                json.dump(d, jf, indent=2, ensure_ascii=False)

        # Ground real pixel BBoxes for remaining active ledger/canal/mutation rows & totals via 1 Vision pass per page
        rows_now = d.get("structured_rows") or []
        work_full = os.path.join(pdir, "optical_archive", did, "work_full.jpg")
        adir = am.archive_dir(project, did)
        man = am.load_manifest(adir)

        # Offline re-render PDFs affected by legacy Critic markdown leak or literal None in Form-12 (0 Vision API calls)
        pdf_cur_p = os.path.join(rdir, did + ".pdf")
        has_pdf_leak = any(k in " ".join(str(x) for x in (meta.get("math_notes") or [])) for k in ("Critic:", "DRAFT_DOWNGRADE", "**")) or ("None" in json.dumps(d.get("form12_crops") or []))
        if has_pdf_leak and not meta.get("pdf_clean_v10_5") and os.path.exists(pdf_cur_p) and (os.path.exists(work_full) or (job.get("file") and os.path.exists(job["file"]))):
            pref = os.path.join(rdir, did)
            p_rr = subprocess.run([
                sys.executable, rebuilder, job.get("file") or work_full, pref,
                "--from-json", jp, "--project", project, "--doc-id", did, "--skip-visual-qa", "--skip-review-xlsx",
            ], capture_output=True, text=True, timeout=180)
            if p_rr.returncode == 0 and os.path.exists(pref + ".json"):
                d_new = json.load(open(pref + ".json", encoding="utf-8"))
                d_new.setdefault("_meta", {})["pdf_clean_v10_5"] = True
                with open(jp, "w", encoding="utf-8") as jf:
                    json.dump(d_new, jf, indent=2, ensure_ascii=False)
                os.remove(pref + ".json")
        if not skip_reextract and os.path.exists(work_full) and rows_now and kind in ("FORM_8A_LEDGER", "GRASS_CARD_8A", "CANAL_LIST", "FORM_6_MUTATION"):
            g_existing = man.get("grounded_bboxes") or {}
            need_all_ruler = not man.get("ruler_grounded_v10_2")
            need_rows = [
                {"id": f"R{i+1}", "label": "table row", "text": f"{dg.strip_algo_badges(r.get('survey',''))} {dg.strip_algo_badges(r.get('ag',''))} {dg.strip_algo_badges(r.get('ha',''))} {dg.strip_algo_badges(r.get('aakar',''))}"}
                for i, r in enumerate(rows_now) if need_all_ruler or (not r.get("bbox_1000") and str(i + 1) not in g_existing)
            ]
            tot = d.get("totals") or {}
            if any(str(v or "").strip() for v in tot.values()) and (need_all_ruler or not man.get("totals_bbox")):
                need_rows.append({"id": "TOTAL", "label": "bottom અનું કુલ total row", "text": f"કુલ {tot.get('ag','')} {tot.get('ha','')} {tot.get('aakar','')}"})
            if need_rows:
                found = dg.locate_grounded_boxes_vision(work_full, need_rows, doc_kind=kind)
                if found:
                    man.setdefault("grounded_bboxes", {})
                    for i in range(len(rows_now)):
                        px = found.get(f"R{i+1}")
                        if px:
                            man["grounded_bboxes"][str(i + 1)] = px
                    if found.get("TOTAL"):
                        man["totals_bbox"] = found["TOTAL"]
                    man["ruler_grounded_v10_2"] = True
                    am.save_manifest(adir, man)
                    grounded_pages += 1
                    # Replay algomatrix offline using newly ruler-calibrated BBoxes!
                    if d.get("algomatrix_audit"):
                        pref = os.path.join(rdir, did)
                        cmd = [
                            sys.executable, rebuilder, work_full if not job.get("file") else job["file"], pref,
                            "--from-json", jp, "--project", project, "--doc-id", did,
                            "--algomatrix", "--replay-archive", "--skip-visual-qa", "--skip-review-xlsx",
                        ]
                        try:
                            p2 = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                            if p2.returncode == 0 and os.path.exists(pref + ".json"):
                                _run_batch_move_json(pref + ".json", jp)
                        except subprocess.TimeoutExpired:
                            timed_out_docs.append(f"{did}:stepC_timeout_600s")
                            print(f"[TIMEOUT] {did} replay exceeded 600s — keeping existing JSON cleanly")
                if delay_s > 0:
                    time.sleep(delay_s)

        # Refresh SQLite DB with inferred year + doc_kind + schema-specific rows
        d_fin = json.load(open(jp, encoding="utf-8"))
        pdf_p = os.path.join(rdir, did + ".pdf")
        inteldoc.ingest_doc(project, did, meta.get("inferred_year", ""), str((d_fin.get("_meta") or {}).get("layout") or "PRINTED_FORM_TABLE"), job.get("file", ""), d_fin, pdf_p if os.path.exists(pdf_p) else "")

    # Purge stale leftover non-corpus test doc_ids from SQLite so `documents` stays 1:1 with current corpus
    active_dids = {fn[:-5] for fn in json_names}
    if active_dids:
        conn = inteldoc.init_db(project)
        existing_db_ids = [r[0] for r in conn.execute("SELECT doc_id FROM documents").fetchall()]
        stale_ids = [oid for oid in existing_db_ids if oid not in active_dids]
        for oid in stale_ids:
            for tbl in ("land_rows", "mutation_events", "promulgation_links", "documents"):
                conn.execute(f"DELETE FROM {tbl} WHERE doc_id=?", (oid,))
        conn.commit()
        conn.close()

    cc_res = rl.cross_confirm_project(project, reconstruct=False)
    rev_res = am.export_human_review_queue(project)
    rec = inteldoc.reconcile_project(project)
    summary_rows = []
    for job in discover_jobs(project):
        pdf_p = os.path.join(rdir, job["doc_id"] + ".pdf")
        summary_rows.append({**job, "status": "PASS" if os.path.exists(pdf_p) else "SKIP_DONE", "note": "v10 reground"})
    bundle = export_bundle(project, summary_rows, rec)
    return {
        "project": inteldoc.safe_slug(project),
        "reclassified": reclassified,
        "reextracted": reextracted,
        "grounded_pages": grounded_pages,
        "cleared_false_audits": cleared_false_audits,
        "timed_out_docs": timed_out_docs,
        "cross_confirm": cc_res,
        "review_queue": rev_res,
        "reconcile": rec,
        "bundle": bundle,
    }


def finalize_review(project: str, xlsx_path: str = "", reconstruct: bool = True) -> Dict:
    """Import Human Excel edits -> distill Adaptive Reading Lessons -> Cross-Confirm same-page totals -> Reconstruct PDFs & export SAME Excel."""
    import excel_review as er
    import reading_learner as rl
    import algomatrix as am

    pdir = inteldoc.proj_dir(project)
    xp = xlsx_path or os.path.join(pdir, "INTELDOC_HUMAN_REVIEW.xlsx")
    imp_res = er.import_review_xlsx(project, xp) if os.path.exists(xp) else {"imported_rows": 0, "learned": rl.distill_from_human_reviews(project)}
    cc_res = rl.cross_confirm_project(project, reconstruct=reconstruct)
    rev_res = am.export_human_review_queue(project)
    rec = inteldoc.reconcile_project(project)
    summary_rows = []
    for job in discover_jobs(project):
        jp = os.path.join(pdir, "extracted_json", job["doc_id"] + ".json")
        pdf_p = os.path.join(pdir, "rebuilt_pdfs", job["doc_id"] + ".pdf")
        st = "PASS" if os.path.exists(pdf_p) else "SKIP_DONE"
        note = ""
        if os.path.exists(jp):
            try:
                note = str((json.load(open(jp, encoding="utf-8")).get("_meta") or {}).get("cross_confirm", {}).get("status", ""))
            except Exception:
                pass
        summary_rows.append({**job, "status": st, "note": note})
    bundle = export_bundle(project, summary_rows, rec)
    return {
        "project": inteldoc.safe_slug(project),
        "imported": imp_res,
        "cross_confirm": cc_res,
        "review_queue": rev_res,
        "reconcile": rec,
        "bundle": bundle,
    }


def main():
    ap = argparse.ArgumentParser(description="Persistent Zero-Reupload Corpus Batch Runner")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_set = sub.add_parser("setup")
    p_set.add_argument("project")
    p_set.add_argument("source", help="ZIP archive, folder, or image/PDF to store in raw_corpus/")

    p_run = sub.add_parser("run")
    p_run.add_argument("project")
    p_run.add_argument("--delay-s", type=float, default=4.5, help="Pace between Vision calls for 15 RPM free limits")
    p_run.add_argument("--pii-policy", default="detect", choices=["detect", "redact", "allow"])
    p_run.add_argument("--force", action="store_true", help="Re-run even already completed docs")
    p_run.add_argument("--rerender-affected", action="store_true", help="Zero-OCR re-render cached PASS JSONs fixed by v7.6")
    p_run.add_argument("--algomatrix-doubtful", action="store_true", help="Build cross-corpus ExemplarVault and upgrade handwritten/uncertain docs with Algomatrix v8.4")
    p_run.add_argument("--replay-archive", action="store_true", help="Zero-API fast replay reusing persisted optical_archive strips and cached Vision candidates")
    p_run.add_argument("--use-corpus-priors", action="store_true", help="Enable Phase-2 longitudinal DB/vault priors (OFF by default in Phase-1 pure reading)")
    p_run.add_argument("--docs", nargs="*", default=[], help="Optional doc_id substring filters to process ONLY matching docs")
    p_run.add_argument("--skip-visual-qa", action="store_true")
    p_run.add_argument("--workers", type=int, default=1, help="Parallel lane workers (2 enables Lane A Gemini + Lane B Bynara)")
    p_run.add_argument("--multi-lane", action="store_true", help="Enable disjoint dual-lane Vision execution (Gemini strong + Bynara Vision)")
    p_run.add_argument("--vision-provider", default="auto", choices=["auto", "gemini", "bynara", "nim"], help="Override Vision lane provider")

    p_fin = sub.add_parser("finalize", help="Import Excel review -> learn handwriting -> same-page cross-confirm -> flag Talati errors -> reconstruct PDFs")
    p_fin.add_argument("project")
    p_fin.add_argument("--xlsx", default="", help="Optional path to edited INTELDOC_HUMAN_REVIEW.xlsx")
    p_fin.add_argument("--no-reconstruct", action="store_true")

    p_adp = sub.add_parser("adapt-recheck", help="Re-run still-unverified doubtful docs using newly learned handwriting lessons & stroke crops")
    p_adp.add_argument("project")
    p_adp.add_argument("--delay-s", type=float, default=4.5)
    p_adp.add_argument("--pii-policy", default="detect", choices=["detect", "redact", "allow"])
    p_adp.add_argument("--refresh-vision", action="store_true", help="Re-query Vision strips with newly learned stroke crops attached")
    p_adp.add_argument("--docs", nargs="*", default=[], help="Optional doc_id substring filters")
    p_adp.add_argument("--skip-visual-qa", action="store_true")
    p_adp.add_argument("--workers", type=int, default=1)
    p_adp.add_argument("--multi-lane", action="store_true")
    p_adp.add_argument("--vision-provider", default="auto", choices=["auto", "gemini", "bynara", "nim"])

    p_reg = sub.add_parser("reground", help="V10 systemic cleanup: reclassify 6 doc kinds, unwrap nested algo_raw, ground exact pixel BBoxes, re-ingest SQLite")
    p_reg.add_argument("project")
    p_reg.add_argument("--delay-s", type=float, default=4.5)
    p_reg.add_argument("--skip-reextract", action="store_true", help="Offline metadata/SQLite cleanup without Vision API calls")

    p_rep = sub.add_parser("repair-v11", help="V11.4 targeted zone-recovery & Visual QA pass across fidelity-flagged docs while keeping HUMAN edits")
    p_rep.add_argument("project")
    p_rep.add_argument("--delay-s", type=float, default=4.5)
    p_rep.add_argument("--workers", type=int, default=2)
    p_rep.add_argument("--vision-provider", default="auto", choices=["auto", "gemini", "bynara", "nim"])

    args = ap.parse_args()
    if args.cmd == "setup":
        cnt = safe_extract_source(args.project, args.source)
        jobs = discover_jobs(args.project)
        print(f"Stored {cnt} files -> {len(jobs)} total page jobs ready in {corpus_dir(args.project)}")
    elif args.cmd == "run":
        run_batch(args.project, args)
    elif args.cmd == "finalize":
        print(json.dumps(finalize_review(args.project, args.xlsx, reconstruct=not args.no_reconstruct), indent=2, ensure_ascii=False))
    elif args.cmd == "adapt-recheck":
        import reading_learner as rl
        import algomatrix as am
        rl.distill_from_human_reviews(args.project)
        run_ns = argparse.Namespace(
            delay_s=args.delay_s, pii_policy=args.pii_policy, force=False,
            rerender_affected=False, algomatrix_doubtful=True,
            replay_archive=not args.refresh_vision, refresh_vision=args.refresh_vision,
            only_unresolved=True, docs=getattr(args, "docs", []),
            use_corpus_priors=False, skip_visual_qa=args.skip_visual_qa,
            workers=getattr(args, "workers", 1), multi_lane=getattr(args, "multi_lane", False),
            vision_provider=getattr(args, "vision_provider", "auto"),
        )
        run_batch(args.project, run_ns)
        cc_res = rl.cross_confirm_project(args.project, reconstruct=True)
        rev_res = am.export_human_review_queue(args.project)
        rec = inteldoc.reconcile_project(args.project)
        summary_rows = [{**j, "status": "PASS" if os.path.exists(os.path.join(inteldoc.proj_dir(args.project), "rebuilt_pdfs", j["doc_id"] + ".pdf")) else "SKIP"} for j in discover_jobs(args.project)]
        bundle = export_bundle(args.project, summary_rows, rec)
        print("ADAPT_RECHECK POST-CONFIRM:", json.dumps({"cross_confirm": cc_res, "review_items": rev_res.get("review_items", 0), "reconcile": rec, "bundle": bundle}, ensure_ascii=False))
    elif args.cmd == "reground":
        print(json.dumps(reground_project(args.project, delay_s=args.delay_s, skip_reextract=args.skip_reextract), indent=2, ensure_ascii=False))
    elif args.cmd == "repair-v11":
        import domain_schema_v11 as _ds11
        import guj_doc_rebuilder as _gdr
        reground_project(args.project, delay_s=args.delay_s, skip_reextract=True)
        pdir = inteldoc.proj_dir(args.project)
        jdir = os.path.join(pdir, "extracted_json")
        flagged = []
        for fn in (sorted(os.listdir(jdir)) if os.path.isdir(jdir) else []):
            if not fn.endswith(".json"):
                continue
            d = json.load(open(os.path.join(jdir, fn), encoding="utf-8"))
            dk = str((d.get("_meta") or {}).get("doc_kind") or "")
            rep = _ds11.compute_page_fidelity(d, dk, qa_verdict=str((d.get("_meta") or {}).get("qa") or "SKIPPED"))
            if rep.get("score", 100) < 85 or rep.get("flags"):
                flagged.append(fn[:-5])
        print(f"V11.4 repair target docs: {len(flagged)} -> {flagged[:10]}")
        run_ns = argparse.Namespace(
            delay_s=args.delay_s, pii_policy="detect", force=True, rerender_affected=False,
            algomatrix_doubtful=False, replay_archive=False, refresh_vision=False, only_unresolved=False,
            docs=flagged, use_corpus_priors=False, skip_visual_qa=False,
            workers=max(1, min(2, args.workers)), multi_lane=True, vision_provider=args.vision_provider,
        )
        run_batch(args.project, run_ns)
        reground_project(args.project, delay_s=args.delay_s, skip_reextract=True)


if __name__ == "__main__":
    main()
