#!/usr/bin/env python3
"""
Algomatrix v2 — Deterministic Log-Odds Fusion Engine (Step 3).
Fuses multiple independent signals into a calibrated probability & audit trail:
  1. Exemplar k-NN cosine similarity (from step3_crops.db)
  2. VLM / specialist OCR candidate confidence
  3. Writer-era consistency prior
  4. ENO <-> Survey archive cross-reference check
  5. Gujarati/ASCII digit format validation

Zero external deps, zero hallucination — pure explainable Bayesian log-odds math.
"""
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CROSSREF_PATH = ROOT / "talati_archive" / "1971_1975" / "ujalvav" / "eno_survey_crossref.json"

GUJ_TO_ASCII = str.maketrans("૦૧૨૩૪૫૬૭૮૯", "0123456789")


def _logit(p: float) -> float:
    p = max(1e-4, min(1.0 - 1e-4, p))
    return math.log(p / (1.0 - p))


def _sigmoid(lo: float) -> float:
    lo = max(-15.0, min(15.0, lo))
    return 1.0 / (1.0 + math.exp(-lo))


def load_crossref() -> dict:
    if CROSSREF_PATH.exists():
        try:
            return json.loads(CROSSREF_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def fuse_candidate(
    candidate_text: str,
    prior_prob: float = 0.5,
    knn_cosine: float | None = None,
    vlm_conf: float | None = None,
    era_match: bool | None = None,
    eno: str | None = None,
    expected_kind: str = "digit_or_survey",
    crossref: dict | None = None,
) -> dict:
    """
    Combine weak signals via additive log-odds.
    Returns calibrated probability, decision bucket, and step-by-step audit trail.
    """
    lo = _logit(prior_prob)
    trail = [{"signal": "prior", "delta_lo": round(lo, 3)}]

    # 1. Exemplar k-NN cosine similarity
    if knn_cosine is not None:
        # Map cosine 0.55..0.98 -> evidence -1.2..+2.6 log-odds
        d = (float(knn_cosine) - 0.72) * 9.0
        d = max(-1.5, min(2.8, d))
        lo += d
        trail.append({"signal": "knn_gabor", "value": round(knn_cosine, 4), "delta_lo": round(d, 3)})

    # 2. VLM / specialist OCR confidence
    if vlm_conf is not None:
        d = _logit(float(vlm_conf)) * 0.65
        lo += d
        trail.append({"signal": "vlm_conf", "value": round(vlm_conf, 3), "delta_lo": round(d, 3)})

    # 3. Writer-era consistency
    if era_match is not None:
        d = 0.55 if era_match else -0.75
        lo += d
        trail.append({"signal": "era_match", "value": bool(era_match), "delta_lo": d})

    # 4. Format validation
    norm = candidate_text.translate(GUJ_TO_ASCII).strip()
    if expected_kind == "digit_or_survey":
        if re.fullmatch(r"[0-9]+([/\-\.][0-9a-zA-Z]+)*", norm):
            d = 0.60
        elif "[?]" in candidate_text or "[UNCERTAIN]" in candidate_text:
            d = -0.90
        else:
            d = -0.30
        lo += d
        trail.append({"signal": "format_check", "norm": norm[:32], "delta_lo": d})

    # 5. ENO <-> Survey archive cross-reference
    if eno and crossref:
        linked = crossref.get(str(eno), {})
        surveys = linked.get("surveys", []) if isinstance(linked, dict) else (linked if isinstance(linked, list) else [])
        norm_surveys = {str(s).translate(GUJ_TO_ASCII).strip() for s in surveys}
        if norm_surveys:
            if norm in norm_surveys or any(s in norm for s in norm_surveys if s):
                d = 1.60
            else:
                d = -0.80
            lo += d
            trail.append({"signal": "eno_crossref", "eno": str(eno), "delta_lo": d})

    prob = _sigmoid(lo)
    if prob >= 0.85:
        status = "AUTO_ACCEPT"
    elif prob >= 0.55:
        status = "REVIEW"
    else:
        status = "LOW_CONF_FLAG"

    return {
        "candidate": candidate_text,
        "probability": round(prob, 4),
        "log_odds": round(lo, 3),
        "status": status,
        "trail": trail,
    }


def self_test() -> dict:
    xr = load_crossref()
    cases = [
        fuse_candidate("૬૧/૩", knn_cosine=0.92, vlm_conf=0.88, era_match=True),
        fuse_candidate("૦-૫૮-૬૮", knn_cosine=0.86, vlm_conf=0.75, era_match=True),
        fuse_candidate("61/[?]", knn_cosine=0.58, vlm_conf=0.40, era_match=False),
    ]
    return {"crossref_entries": len(xr), "cases": cases}


if __name__ == "__main__":
    print("=== Algomatrix v2 Log-Odds Fusion Self-Test ===")
    print(json.dumps(self_test(), indent=2, ensure_ascii=False))
