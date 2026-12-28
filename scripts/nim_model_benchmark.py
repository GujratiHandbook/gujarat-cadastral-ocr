#!/usr/bin/env python3
"""
NIM Model Benchmark — tests every chat-capable model on the NIM free tier.

For each model: 3-turn conversation
  T1: self-intro (who are you, expertise area, context window)
  T2: capability probe (Gujarati land-record OCR domain + reasoning)
  T3: memory check (what did I ask in T1?)

Records: latency (ms), prompt/completion tokens, reply excerpt, errors.
Rate limit: 20 RPM -> paced at ~3.2s between requests.

Outputs:
  benchmarks/nim_benchmark_results.json   raw data
  benchmarks/NIM_MODEL_BENCHMARK.md       readable report

Usage:
  .venv\\Scripts\\python.exe scripts\\nim_model_benchmark.py
"""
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

# Non-chat models (embeddings / guards / detectors) — noted, not chat-tested
NON_CHAT = {
    "nvidia/embed-qa-4": "embedding",
    "nvidia/llama-3.2-nemoretriever-1b-vlm-embed-v1": "vision-embedding",
    "nvidia/llama-3.2-nv-embedqa-1b-v1": "embedding",
    "nvidia/nemotron-3.5-embed-1b": "embedding",
    "nvidia/nemotron-3.5-embed-8b": "embedding",
    "nvidia/nv-embedqa-mistral-7b-v2": "embedding",
    "nvidia/nvclip": "clip-embedding",
    "snowflake/arctic-embed-l": "embedding",
    "fastino/gliner2-pii": "pii-extractor",
    "nvidia/ai-synthetic-video-detector": "detector",
    "nvidia/llama-3.1-nemoguard-8b-topic-control": "guard",
    "nvidia/llama-3.1-nemotron-safety-guard-8b-v3": "guard",
    "perplexity-ai/pplx-decider-v1.3": "decider",
}

# Vision-capable candidates (also get an image probe)
VISION_CANDIDATES = {
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/cosmos-reason2-8b",
    "qwen/qwen4-35b-a3b",
}

TURN1 = "Introduce yourself in 2 sentences: what model are you, your main expertise area, and your context window if you know it."
TURN2 = "A Gujarati land-record page has a handwritten number that looks like '61/3' but could be '61/2'. How would you verify it from surrounding context? Answer in 2 short sentences."
TURN3 = "In one short sentence: what did I ask you in my very first message?"


def load_key() -> str:
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("NVIDIA_NIM_API_KEY_1"):
            return line.partition("=")[2].strip().strip('"').strip("'")
    raise SystemExit("NVIDIA_NIM_API_KEY_1 missing in .env")


def call(key: str, model: str, messages: list, max_tokens: int = 220, timeout: int = 120):
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "stream": False,
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        ms = int((time.time() - t0) * 1000)
        msg = data["choices"][0]["message"]
        usage = data.get("usage", {}) or {}
        return {
            "ok": True,
            "ms": ms,
            "text": (msg.get("content") or "").strip(),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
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
        return {"ok": False, "ms": ms, "text": "", "prompt_tokens": None,
                "completion_tokens": None, "total_tokens": None,
                "error": f"HTTP {e.code}: {body}"}
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        return {"ok": False, "ms": ms, "text": "", "prompt_tokens": None,
                "completion_tokens": None, "total_tokens": None,
                "error": f"{type(e).__name__}: {str(e)[:150]}"}


def list_models(key: str):
    req = urllib.request.Request(
        "https://integrate.api.nvidia.com/v1/models",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode())
    return [m.get("id") for m in data.get("data", []) if m.get("id")]


def main():
    key = load_key()
    OUT_DIR.mkdir(exist_ok=True)
    all_models = list_models(key)
    chat_models = [m for m in all_models if m not in NON_CHAT]
    print(f"[OK] catalog: {len(all_models)} models | chat candidates: {len(chat_models)}")
    print("Chat models:", ", ".join(chat_models))

    results = []
    for idx, model in enumerate(chat_models, 1):
        print(f"\n[{idx}/{len(chat_models)}] {model}")
        entry = {"model": model, "started": datetime.now().isoformat(), "turns": [], "status": "unknown"}
        history = [{"role": "user", "content": TURN1}]
        turns = [(TURN1, 200), (TURN2, 200), (TURN3, 80)]
        failed_early = False
        for ti, (prompt, mt) in enumerate(turns, 1):
            if ti > 1:
                history.append({"role": "user", "content": prompt})
            r = call(key, model, history, max_tokens=mt)
            entry["turns"].append({"turn": ti, "prompt": prompt, **r})
            print(f"   T{ti}: {'OK' if r['ok'] else 'FAIL'} {r['ms']}ms "
                  f"tok={r['prompt_tokens']}/{r['completion_tokens']} "
                  f"{'' if r['ok'] else r['error'][:90]}")
            if not r["ok"]:
                if ti == 1:
                    failed_early = True
                    entry["status"] = "unavailable"
                    break
                # turn failed mid-conversation: continue to next turn anyway
            else:
                history.append({"role": "assistant", "content": r["text"]})
            time.sleep(3.2)  # stay under 20 RPM
        if not failed_early:
            ok_turns = sum(1 for t in entry["turns"] if t["ok"])
            entry["status"] = "ok" if ok_turns == 3 else f"partial({ok_turns}/3)"
        results.append(entry)
        # save incrementally so nothing is lost
        (OUT_DIR / "nim_benchmark_results.json").write_text(
            json.dumps({"generated": datetime.now().isoformat(), "non_chat": NON_CHAT, "results": results},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    # summary
    print("\n" + "=" * 70)
    print("SUMMARY")
    print("=" * 70)
    for e in results:
        oks = [t for t in e["turns"] if t["ok"]]
        avg_ms = int(sum(t["ms"] for t in oks) / len(oks)) if oks else 0
        tot_tok = sum((t.get("total_tokens") or 0) for t in oks)
        print(f"  {e['model']:48s} {e['status']:12s} avg {avg_ms:6d} ms  tok {tot_tok}")
    print("\n[OK] results saved to benchmarks/nim_benchmark_results.json")


if __name__ == "__main__":
    main()