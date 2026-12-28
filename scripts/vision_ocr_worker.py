#!/usr/bin/env python3
"""
Vision OCR Worker — direct Gemini API call (no subagent routing).

Why: Antigravity subagents route through the exhausted Helium quota (429).
This script calls the Gemini API directly with GEMINI_API_KEY_1 from .env.

Usage:
  .venv\\Scripts\\python.exe scripts\\vision_ocr_worker.py <image_path> [--model gemini-3.5-flash] [--prompt "..."]
  .venv\\Scripts\\python.exe scripts\\vision_ocr_worker.py <image_path> --json
"""
import argparse
import base64
import json
import mimetypes
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-3.5-flash"]
DEFAULT_PROMPT = (
    "Transcribe exactly what is visible in this Gujarati land-revenue document image. "
    "Keep Gujarati script as-is. Keep numbers/dates/survey numbers exactly (e.g. 61/3, 100-paiki). "
    "Never guess: mark unclear characters as [?]. "
    "Return: (1) document type if apparent, (2) header fields, (3) table rows, (4) unclear marks."
)


def load_key(key_name: str = "GEMINI_API_KEY_1") -> str:
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(key_name):
            return line.partition("=")[2].strip().strip('"').strip("'")
    raise SystemExit(f"{key_name} missing in .env")


def ocr_image(image_path: str, model: str = DEFAULT_MODEL, prompt: str = DEFAULT_PROMPT,
              key_name: str = "GEMINI_API_KEY_1", timeout: int = 120) -> dict:
    p = Path(image_path)
    if not p.exists():
        return {"ok": False, "error": f"image not found: {image_path}"}
    mime = mimetypes.guess_type(str(p))[0] or "image/jpeg"
    b64 = base64.b64encode(p.read_bytes()).decode()
    key = load_key(key_name)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime, "data": b64}},
            ]
        }],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 2048},
    }
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        ms = int((time.time() - t0) * 1000)
        text = ""
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(pt.get("text", "") for pt in parts).strip()
        except Exception:
            pass
        return {"ok": True, "ms": ms, "model": model, "image": str(p), "text": text,
                "usage": data.get("usageMetadata")}
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode()[:200]
        except Exception:
            pass
        return {"ok": False, "ms": int((time.time() - t0) * 1000),
                "error": f"HTTP {e.code}: {body}"}
    except Exception as e:
        return {"ok": False, "ms": int((time.time() - t0) * 1000),
                "error": f"{type(e).__name__}: {str(e)[:150]}"}


def ocr_with_fallback(image_path: str, model: str = DEFAULT_MODEL, prompt: str = DEFAULT_PROMPT,
                      keys=None, attempts_per_key: int = 2):
    """Try models (flash-lite then flash) x keys; retry transient 503/429."""
    keys = keys or ["GEMINI_API_KEY_2", "GEMINI_API_KEY_1", "GEMINI_API_KEY_3"]
    models = [model] + [m for m in FALLBACK_MODELS if m != model]
    last = {"ok": False, "error": "no keys tried"}
    for k in keys:
        for m in models:
            for attempt in range(1, attempts_per_key + 1):
                res = ocr_image(image_path, m, prompt, k)
                if res["ok"]:
                    res["key_used"] = k
                    return res
                last = res
                err = res.get("error", "")
                if "429" in err or "503" in err:
                    time.sleep(3)
                    continue
                break
    return last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--prompt", default=DEFAULT_PROMPT)
    ap.add_argument("--key", default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.key:
        res = ocr_image(args.image, args.model, args.prompt, args.key)
    else:
        res = ocr_with_fallback(args.image, args.model, args.prompt)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(f"[OK] {res['model']} {res['ms']} ms")
            print(res["text"])
        else:
            print("[FAIL]", res["error"])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())