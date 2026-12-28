#!/usr/bin/env python3
"""
NIM Vision Model Probe â€” finds which Qwen VL model IDs work on this NIM key.

Reads NVIDIA_NIM_API_KEY_1 from the lab .env (never prints the key).
Sends a tiny real image + text prompt to each candidate model ID and reports
which ones answer. This is the discovery step before wiring a vision subagent.

Usage:
  .venv\\Scripts\\python.exe scripts\\nim_vision_probe.py
"""
import base64
import io
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"

# Candidate Qwen VL model IDs on NVIDIA NIM (common naming patterns)
CANDIDATES = [
    "qwen/qwen2.5-vl-7b-instruct",
    "qwen/qwen2.5-vl-32b-instruct",
    "qwen/qwen2.5-vl-72b-instruct",
    "qwen/qwen3-vl-235b-a22b-instruct",
    "qwen/qwen3-vl-32b-instruct",
    "qwen/qwen3-vl-30b-a3b-instruct",
    "qwen/qwen3-vl-8b-instruct",
    "qwen/qwen3-vl-2b-instruct",
    "qwen/qwen2.5-vl-instruct",
    "qwen/qvq-72b-preview",
]


def load_key() -> str:
    if not ENV_PATH.exists():
        print(f"[ERROR] no .env at {ENV_PATH}")
        sys.exit(1)
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("NVIDIA_NIM_API_KEY_1"):
            _, _, val = line.partition("=")
            val = val.strip().strip('"').strip("'")
            if val:
                return val
    print("[ERROR] NVIDIA_NIM_API_KEY_1 not found or empty in .env")
    sys.exit(1)


def make_test_image_b64() -> str:
    """Tiny 64x64 image with a big white '7' on black â€” unambiguous OCR target."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (64, 64), "black")
    d = ImageDraw.Draw(img)
    d.rectangle([20, 12, 44, 52], outline="white", width=6)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def probe(key: str, model_id: str, img_b64: str) -> tuple[bool, str]:
    payload = {
        "model": model_id,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "What single character is drawn in this image? Answer with just the character."},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                ],
            }
        ],
        "max_tokens": 32,
        "stream": False,
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        text = data["choices"][0]["message"]["content"]
        return True, (text or "").strip()[:60]
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode()[:150]
        except Exception:
            pass
        return False, f"HTTP {e.code}: {body}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:120]}"


def main():
    key = load_key()
    print(f"[OK] key loaded (length {len(key)}, value hidden)")
    img_b64 = make_test_image_b64()
    print(f"[OK] test image ready ({len(img_b64)} b64 chars)\n")
    print("=" * 66)
    print("PROBING QWEN VL MODEL IDS")
    print("=" * 66)
    working = []
    for mid in CANDIDATES:
        ok, detail = probe(key, mid, img_b64)
        mark = "WORKS " if ok else "fail  "
        print(f"  [{mark}] {mid:42s} -> {detail}")
        if ok:
            working.append(mid)
    print("\n" + "=" * 66)
    if working:
        print("WORKING MODELS (use the first one for the vision subagent):")
        for m in working:
            print("  *", m)
    else:
        print("NO candidate worked. The key may lack vision access, or the")
        print("catalog IDs differ. Next step: list the account's real catalog.")
    print("=" * 66)
    return 0 if working else 1


if __name__ == "__main__":
    sys.exit(main())

