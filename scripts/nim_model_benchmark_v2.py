#!/usr/bin/env python3
"""
NIM Model Benchmark v2 — handles reasoning models properly.

Fixes vs v1:
  - max_tokens raised (1200 for T1/T2, 400 for T3) so reasoning models finish
    thinking and produce a real answer
  - reads content OR reasoning_content (records both)
  - records reasoning_tokens from usage
  - adds a vision probe (small image) for vision-capable models

Usage:
  .venv\\Scripts\\python.exe scripts\\nim_model_benchmark_v2.py [--models m1,m2,...]
  (default: all models that responded OK in v1 + vision candidates)
"""
import argparse
import base64
import io
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
OUT_DIR = ROOT / "benchmarks"
API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"

VISION_CANDIDATES = [
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "qwen/qwen4-35b-a3b",
    "nvidia/cosmos-reason2-8b",
]

TURN1 = "Introduce yourself in 2 sentences: what model are you, your main expertise area, and your context window if you know it."
TURN2 = "A Gujarati land-record page has a handwritten number that looks like '61/3' but could be '61/2'. How would you verify it from surrounding context? Answer in 2 short sentences."
TURN3 = "In one short sentence: what did I ask you in my very first message?"


def load_key() -> str:
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("NVIDIA_NIM_API_KEY_1"):
            return line.partition("=")[2].strip().strip('"').strip("'")
    raise SystemExit("NVIDIA_NIM_API_KEY_1 missing in .env")


def call(key: str, model: str, messages: list, max_tokens: int = 1200, timeout: int = 180):
    payload = {"model": model, "messages": messages, "max_tokens": max_tokens,
               "temperature": 0.2, "stream": False}
    req = urllib.request.Request(
        API_URL, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "Accept": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        ms = int((time.time() - t0) * 1000)
        msg = data["choices"][0]["message"]
        usage = data.get("usage", {}) or {}
        content = (msg.get("content") or "").strip()
        reasoning = (msg.get("reasoning_content") or "").strip()
        return {
            "ok": True, "ms": ms,
            "content": content,
            "reasoning_excerpt": reasoning[:400],
            "has_content": bool(content),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "error": None,
        }
    except urllib.error.HTTPError as e:
        ms = int((time.time() - t0) * 1000)
        body = ""
        try:
            body = e.read().decode()[:180]
        except Exception:
            pass
        return {"ok": False, "ms": ms, "content": "", "reasoning_excerpt": "",
                "has_content": False, "prompt_tokens": None, "completion_tokens": None,
                "reasoning_tokens": None, "total_tokens": None,
                "error": f"HTTP {e.code}: {body}"}
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        return {"ok": False, "ms": ms, "content": "", "reasoning_excerpt": "",
                "has_content": False, "prompt_tokens": None, "completion_tokens": None,
                "reasoning_tokens": None, "total_tokens": None,
                "error": f"{type(e).__name__}: {str(e)[:150]}"}


def vision_probe(key: str, model: str):
    """Send a small image with a clear character; returns answer + latency."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (96, 96), "black")
    d = ImageDraw.Draw(img)
    d.rectangle([28, 16, 68, 80], outline="white", width=8)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    payload = {"model": model, "messages": [{"role": "user", "content": [
        {"type": "text", "text": "What single digit is drawn in this image? Answer with just the digit."},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]}],
        "max_tokens": 300, "temperature": 0.1, "stream": False}
    req = urllib.request.Request(
        API_URL, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read().decode())
        ms = int((time.time() - t0) * 1000)
        msg = data["choices"][0]["message"]
        return {"ok": True, "ms": ms,
                "content": (msg.get("content") or "").strip()[:200],
                "reasoning_excerpt": (msg.get("reasoning_content") or "").strip()[:200]}
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode()[:150]
        except Exception:
            pass
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"HTTP {e.code}: {body}"}
    except Exception as e:
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": f"{type(e).__name__}: {str(e)[:120]}"}


def default_models():
    """Models that worked in v1 + vision candidates."""
    models = list(VISION_CANDIDATES)
    v1 = OUT_DIR / "nim_benchmark_results.json"
    if v1.exists():
        d = json.loads(v1.read_text(encoding="utf-8"))
        for r in d.get("results", []):
            if r.get("status") == "ok" and r["model"] not in models:
                models.append(r["model"])
    return models


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="")
    args = ap.parse_args()
    key = load_key()
    OUT_DIR.mkdir(exist_ok=True)
    models = [m.strip() for m in args.models.split(",") if m.strip()] or default_models()
    print(f"[OK] benchmarking {len(models)} models: {models}")

    results = []
    for idx, model in enumerate(models, 1):
        print(f"\n[{idx}/{len(models)}] {model}")
        entry = {"model": model, "started": datetime.now().isoformat(), "turns": [], "vision": None}
        history = []
        for ti, (prompt, mt) in enumerate([(TURN1, 1200), (TURN2, 1200), (TURN3, 400)], 1):
            history.append({"role": "user", "content": prompt})
            r = call(key, model, history, max_tokens=mt)
            entry["turns"].append({"turn": ti, "prompt": prompt, **r})
            print(f"   T{ti}: {'OK' if r['ok'] else 'FAIL'} {r['ms']}ms "
                  f"tok={r['prompt_tokens']}/{r['completion_tokens']} (reason={r['reasoning_tokens']}) "
                  f"content={r['content'][:70]!r}" if r["ok"] else f"   T{ti}: FAIL {r['error'][:100]}")
            if r["ok"] and r["content"]:
                history.append({"role": "assistant", "content": r["content"]})
            elif r["ok"] and r["reasoning_excerpt"]:
                history.append({"role": "assistant", "content": r["reasoning_excerpt"]})
            time.sleep(3.2)
        if model in VISION_CANDIDATES:
            v = vision_probe(key, model)
            entry["vision"] = v
            print(f"   VISION: {'OK' if v['ok'] else 'FAIL'} {v['ms']}ms "
                  f"content={v.get('content','')[:60]!r} err={v.get('error','')[:80]}" if not v["ok"] else
                  f"   VISION: OK {v['ms']}ms content={v['content'][:60]!r}")
            time.sleep(3.2)
        results.append(entry)
        (OUT_DIR / "nim_benchmark_v2_results.json").write_text(
            json.dumps({"generated": datetime.now().isoformat(), "results": results},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 70)
    for e in results:
        oks = [t for t in e["turns"] if t["ok"]]
        with_content = sum(1 for t in oks if t["has_content"])
        avg_ms = int(sum(t["ms"] for t in oks) / len(oks)) if oks else 0
        tot_tok = sum((t.get("total_tokens") or 0) for t in oks)
        print(f"  {e['model']:46s} ok={len(oks)}/3 content={with_content}/3 avg={avg_ms:6d}ms tok={tot_tok}")
    print("[OK] saved benchmarks/nim_benchmark_v2_results.json")


if __name__ == "__main__":
    main()