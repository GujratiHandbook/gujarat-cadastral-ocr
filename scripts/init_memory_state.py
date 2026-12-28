#!/usr/bin/env python3
"""Build or refresh compact MEMORY_STATE.json from CORPUS_MANIFEST.json + extracted_json + V11.4 baseline."""
import json
import os
import re

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST_P = os.path.join(ROOT, "CORPUS_MANIFEST.json")
STATE_P = os.path.join(ROOT, "MEMORY_STATE.json")
EXTRACTED_DIR = os.path.join(ROOT, "extracted_json")
REBUILT_DIR = os.path.join(ROOT, "rebuilt_pdfs")

WAVE_1_SUBSTR = [
    "1971---Bhikha-Ramji-Monghi-Thakashi-Survey-No-61-3-p2",
    "1971---Monghi-Thakashi-Survey-No-61-2-p2",
    "1971---Ramji-Nagji-Monghi-Thakashi-Survey-No-61-3-p2",
    "1981-Canal-Land-kapaat-per-survay-Numbers-Nondh-entry-p2",
    "1981-Canal-Land-kapaat-per-survay-Numbers-Nondh-entry-p3",
    "IMG_4976", "IMG_4980", "IMG_4990", "IMG_4998", "IMG_5001",
    "1983---Monghi-Thakarshi-Bhikha-Ramji-Survey-No-61Paiki3-p1",
    "IMG_4996", "IMG_4988", "IMG_5002",
    "1971---Ramji-Nagji-Monghi-Thakashi-Survey-No-61-3-p1",
    "1983---Monghi-Thakarshi-Bhikha-Ramji-Survey-No-62-Paiki-3-p1",
    "Ramjibhai-Nagjibhai-Varsai", "IMG_4997",
]

WAVE_2_SUBSTR = [
    "IMG_4978", "IMG_4979", "IMG_4981", "IMG_4994", "IMG_4992",
    "IMG_4977", "1981-Canal-Land-kapaat-per-survay-Numbers-Nondh-entry-p1",
    "IMG_4991", "IMG_5003",
]

WAVE_3_SUBSTR = [
    "1971---Monghi-Thakashi-Survey-No-61-2-p1",
    "1983---Manji-Ramji-vali-Ramji-Nagji-Survey-No-61-4-p2",
    "1983---Monghi-Thakarshi-Bhikha-Ramji-Survey-No-62-Paiki-3-p2",
    "1983---Monghi-Thakarshi-Manji-Ramji-Umesh-Survey-No-62-Paiki-3-p1",
    "1983---Monghi-Thakarshi-Manji-Ramji-to-Umesh-Survey-No-61Paiki3-p1",
    "IMG_4983", "IMG_4984", "IMG_4985", "IMG_4999",
]

HUMAN_LOCKED = {
    "1981-Canal-Land-kapaat-per-survay-Numbers-Nondh-entry-p1",
    "IMG_4991", "IMG_4992", "IMG_5003",
}


def classify_wave(doc_id: str) -> str:
    nd = _norm(doc_id)
    for s in WAVE_1_SUBSTR:
        if nd.endswith(_norm(s)):
            return "wave_1"
    for s in WAVE_2_SUBSTR:
        if nd.endswith(_norm(s)):
            return "wave_2"
    for s in WAVE_3_SUBSTR:
        if nd.endswith(_norm(s)):
            return "wave_3"
    return "wave_4"


def main() -> int:
    manifest = json.load(open(MANIFEST_P, encoding="utf-8"))
    existing = {}
    if os.path.exists(STATE_P):
        try:
            existing = json.load(open(STATE_P, encoding="utf-8")).get("docs", {})
        except Exception:
            existing = {}

    docs = {}
    counts = {"wave_1": 0, "wave_2": 0, "wave_3": 0, "wave_4": 0, "verified_direct": 0, "imported_v114": 0}
    for idx, item in enumerate(manifest, 1):
        did = item["doc_id"]
        wave = classify_wave(did)
        counts[wave] += 1
        jpath = os.path.join(EXTRACTED_DIR, f"{did}.json")
        json_exists = os.path.exists(jpath)
        pdf_exists = os.path.exists(os.path.join(REBUILT_DIR, f"{did}.pdf"))
        prev = existing.get(did, {})
        provider = ""
        fidelity = None
        if json_exists:
            try:
                jobj = json.load(open(jpath, encoding="utf-8"))
                meta = jobj.get("_meta", {})
                provider = meta.get("provider", "")
                fidelity = meta.get("page_fidelity", {}).get("score")
            except Exception:
                pass
        if provider == "antigravity-direct-vision" and pdf_exists:
            status = "VERIFIED_DIRECT"
            counts["verified_direct"] += 1
        elif json_exists:
            status = prev.get("status") if prev.get("status") == "VERIFIED_DIRECT" else "IMPORTED_V114"
            counts["imported_v114"] += 1
        else:
            status = "PENDING"
        nd = _norm(did)
        docs[did] = {
            "idx": idx,
            "wave": wave,
            "year": item.get("year", ""),
            "human_locked": any(nd.endswith(_norm(h)) for h in HUMAN_LOCKED),
            "status": status,
            "provider": provider,
            "fidelity": fidelity,
            "has_json": json_exists,
            "has_pdf": pdf_exists,
            "notes": prev.get("notes", ""),
        }

    state = {
        "project": "ujalvav-savani",
        "mode": "standalone-direct-vision",
        "total_docs": len(manifest),
        "summary": counts,
        "wave_order": ["wave_1", "wave_2", "wave_3", "wave_4"],
        "docs": docs,
    }
    with open(STATE_P, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    print(f"MEMORY_STATE written: total={len(manifest)} waves={counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
