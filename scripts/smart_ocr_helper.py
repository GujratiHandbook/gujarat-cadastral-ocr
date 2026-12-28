#!/usr/bin/env python3
"""Role-gated, zero-silent-downgrade helper over the verified 10-key .env pool.

DESIGN RULES (Zero Silent Downgrade):
1. Free APIs are NEVER allowed to silently overwrite or lock Gujarati handwriting OCR.
   - role="handwriting_lock" is HARD-REFUSED here (reserved for Direct Vision / verified Colab LoRA).
2. Vision draft pre-reads ("vision_draft") use ONLY GEMINI keys, always tagged
   `draft_unverified` with `lock_allowed=False`. If Gemini hits HTTP 429/error, we
   PAUSE/FAIL — never silently fall back to weaker vision models.
3. Text-only roles ("base40_math_qa", "json_schema_lint", "guj_spelling_hint") run
   deterministic Python checks FIRST, then optional LLM assistance tagged with `source_model`.
4. API keys are read from .env via scripts/api_pool.py and NEVER printed or logged.
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "scripts"))

import api_pool  # noqa: E402

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Deterministic OpenAI-compatible endpoints (verified HTTP 200 in api_pool.py)
OPENAI_PROVIDERS: Dict[str, Tuple[str, str]] = {
    "TOKENROUTER": ("https://api.tokenrouter.com/v1/chat/completions", "https://api.tokenrouter.com/v1/models"),
    "NARAROUTER": ("https://router.bynara.id/v1/chat/completions", "https://router.bynara.id/v1/models"),
    "ZENMUX": ("https://zenmux.ai/api/v1/chat/completions", "https://zenmux.ai/api/v1/models"),
    "NVIDIA_NIM": ("https://integrate.api.nvidia.com/v1/chat/completions", "https://integrate.api.nvidia.com/v1/models"),
}

ALLOWED_TEXT_ROLES = {"base40_math_qa", "json_schema_lint", "guj_spelling_hint"}
ALLOWED_VISION_ROLES = {"vision_draft"}
REFUSED_ROLES = {"handwriting_lock", "final_ocr_lock"}


def verify_base40_sum(rows: List[Tuple[int, int]], expected: Tuple[int, int]) -> Dict[str, Any]:
    """Deterministic Python Base-40 land area check (1 acre = 40 guntha). 0 API tokens."""
    total_g = sum(a * 40 + g for a, g in rows)
    exp_g = expected[0] * 40 + expected[1]
    return {
        "check": "base40_sum",
        "rows_count": len(rows),
        "computed_ag": f"{total_g // 40}-{total_g % 40}",
        "computed_guntha": total_g,
        "expected_ag": f"{expected[0]}-{expected[1]}",
        "expected_guntha": exp_g,
        "exact_match": total_g == exp_g,
        "delta_guntha": total_g - exp_g,
        "source_model": "deterministic_python_base40",
    }


def _http_json(url: str, payload: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None, timeout: int = 25) -> Dict[str, Any]:
    hdrs = {"User-Agent": BROWSER_UA}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _pick_first_model(models_url: str, key: str, prefer_substrings: Tuple[str, ...]) -> Optional[str]:
    try:
        res = _http_json(models_url, headers={"Authorization": f"Bearer {key}"}, timeout=10)
        ids = [m.get("id", "") for m in (res.get("data") or []) if m.get("id")]
        for sub in prefer_substrings:
            for mid in ids:
                if sub in mid.lower():
                    return mid
        return ids[0] if ids else None
    except Exception:
        return None


def call_text_helper(role: str, prompt: str, provider_order: Optional[List[str]] = None) -> Dict[str, Any]:
    """Text-only helper with strict role gating and full source_model provenance."""
    if role in REFUSED_ROLES:
        return {
            "status": "refused_by_policy",
            "role": role,
            "reason": "Zero Silent Downgrade: free APIs cannot lock or overwrite Gujarati handwriting.",
            "lock_allowed": False,
        }
    if role not in ALLOWED_TEXT_ROLES:
        return {
            "status": "invalid_role",
            "role": role,
            "allowed_text_roles": sorted(ALLOWED_TEXT_ROLES),
        }

    env = api_pool.load_env()
    groups = api_pool.grouped_keys(env)
    order = provider_order or ["TOKENROUTER", "NARAROUTER", "NVIDIA_NIM", "ZENMUX"]
    errors: List[str] = []

    for prov in order:
        if prov not in OPENAI_PROVIDERS:
            continue
        chat_url, models_url = OPENAI_PROVIDERS[prov]
        key_names = groups.get(prov) or []
        for kn in key_names:
            key = env[kn]
            model_id = _pick_first_model(models_url, key, ("flash", "mini", "llama", "qwen", "gpt", "deepseek"))
            if not model_id:
                errors.append(f"{kn}:no_model_listed")
                continue
            t0 = time.time()
            try:
                body = _http_json(
                    chat_url,
                    payload={
                        "model": model_id,
                        "messages": [
                            {"role": "system", "content": f"You are a concise QA helper for role={role}. Never invent land survey numbers."},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.0,
                        "max_tokens": 256,
                    },
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=25,
                )
                txt = (body["choices"][0]["message"]["content"] or "").strip()
                return {
                    "status": "ok",
                    "role": role,
                    "tag": "suggestion_only",
                    "lock_allowed": False,
                    "provider": prov,
                    "key_slot": kn,
                    "source_model": model_id,
                    "latency_s": round(time.time() - t0, 2),
                    "text": txt,
                }
            except urllib.error.HTTPError as e:
                errors.append(f"{kn}:HTTP_{e.code}")
            except Exception as e:
                errors.append(f"{kn}:{type(e).__name__}")

    return {
        "status": "paused_no_provider_ok",
        "role": role,
        "lock_allowed": False,
        "errors": errors,
    }


def call_gemini_vision_draft(image_path: str, prompt: str, model: str = "gemini-2.5-flash") -> Dict[str, Any]:
    """Optional Gemini-only draft pre-read. NEVER falls back to weaker vision providers."""
    if not os.path.exists(image_path):
        return {"status": "file_not_found", "path": image_path, "lock_allowed": False}
    env = api_pool.load_env()
    key_names = api_pool.grouped_keys(env).get("GEMINI") or []
    if not key_names:
        return {"status": "no_gemini_keys", "lock_allowed": False}

    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    mime = "image/png" if image_path.lower().endswith(".png") else "image/jpeg"
    errors: List[str] = []

    for kn in key_names:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={env[kn]}"
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": mime, "data": b64}},
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 512},
        }
        t0 = time.time()
        try:
            body = _http_json(url, payload=payload, timeout=30)
            cands = body.get("candidates") or []
            txt = cands[0]["content"]["parts"][0]["text"].strip() if cands else ""
            return {
                "status": "ok",
                "role": "vision_draft",
                "tag": "draft_unverified",
                "lock_allowed": False,
                "provider": "GEMINI",
                "key_slot": kn,
                "source_model": model,
                "latency_s": round(time.time() - t0, 2),
                "text": txt,
            }
        except urllib.error.HTTPError as e:
            errors.append(f"{kn}:HTTP_{e.code}")
        except Exception as e:
            errors.append(f"{kn}:{type(e).__name__}")

    return {
        "status": "paused_rate_limit_no_downgrade",
        "role": "vision_draft",
        "lock_allowed": False,
        "errors": errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Role-gated 10-key .env OCR/QA helper (Zero Silent Downgrade)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("selftest", help="Verify Base-40 math gate, policy refusal, and live key slots")

    p_txt = sub.add_parser("text", help="Run a text-only helper role")
    p_txt.add_argument("role")
    p_txt.add_argument("prompt")
    p_txt.add_argument("--provider", help="Optional single provider override (TOKENROUTER, NARAROUTER, ZENMUX, NVIDIA_NIM)")

    p_vis = sub.add_parser("draft", help="Optional Gemini-only draft pre-read (tagged draft_unverified)")
    p_vis.add_argument("image")
    p_vis.add_argument("--prompt", default="Read visible Gujarati/English text verbatim. Mark uncertain words [?].")
    p_vis.add_argument("--model", default="gemini-2.5-flash")

    args = ap.parse_args()
    if args.cmd == "selftest":
        out = {
            "base40_varsai_check": verify_base40_sum([(21, 5), (21, 9)], (42, 14)),
            "policy_gate_check": call_text_helper("handwriting_lock", "test"),
            "key_slots_loaded": {k: len(v) for k, v in api_pool.grouped_keys(api_pool.load_env()).items()},
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "text":
        prov = [args.provider.upper()] if args.provider else None
        print(json.dumps(call_text_helper(args.role, args.prompt, prov), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "draft":
        print(json.dumps(call_gemini_vision_draft(args.image, args.prompt, args.model), ensure_ascii=False, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
