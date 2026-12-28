#!/usr/bin/env python3
"""Zero-leak local multi-key Free API pool loader & live health probe (reads .env)."""
import json
import os
import time
import urllib.error
import urllib.request
from typing import Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")


def load_env(path: str = ENV_PATH) -> Dict[str, str]:
    env: Dict[str, str] = {}
    if not os.path.exists(path):
        return env
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def grouped_keys(env: Dict[str, str]) -> Dict[str, List[str]]:
    prefixes = {
        "GEMINI": "GEMINI_API_KEY_",
        "ZENMUX": "ZENMUX_API_KEY_",
        "NARAROUTER": "NARAROUTER_API_KEY_",
        "NVIDIA_NIM": "NVIDIA_NIM_API_KEY_",
        "TOKENROUTER": "TOKENROUTER_API_KEY_",
    }
    return {
        g: [k for k in sorted(env) if k.startswith(pref) and env[k]]
        for g, pref in prefixes.items()
    }


def probe_url(label: str, url: str, headers: Dict[str, str] | None = None, timeout: int = 12) -> None:
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers=headers or {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
            cnt = len(body.get("models") or body.get("data") or [])
            print(f"  [OK]  {label}: HTTP {r.status}, {cnt} models ({time.time() - t0:.2f}s)")
    except urllib.error.HTTPError as e:
        print(f"  [ERR] {label}: HTTP {e.code} ({time.time() - t0:.2f}s)")
    except Exception as e:
        print(f"  [ERR] {label}: {type(e).__name__} ({time.time() - t0:.2f}s)")


def main() -> int:
    env = load_env()
    groups = grouped_keys(env)
    print("CONFIGURED_KEY_COUNTS (keys NEVER printed):")
    total = 0
    for g, ks in groups.items():
        print(f"  {g:12s}: {len(ks)} key(s) -> {ks}")
        total += len(ks)
    print(f"  TOTAL KEYS  : {total}\n")

    print("LIVE_HEALTH_PROBES (0-token /models endpoints):")
    for k in groups["GEMINI"]:
        probe_url(k, f"https://generativelanguage.googleapis.com/v1beta/models?key={env[k]}")
    for k in groups["NVIDIA_NIM"]:
        probe_url(k, "https://integrate.api.nvidia.com/v1/models", {"Authorization": f"Bearer {env[k]}"})
    for k in groups["ZENMUX"]:
        probe_url(k, "https://zenmux.ai/api/v1/models", {"Authorization": f"Bearer {env[k]}"})
    for k in groups["NARAROUTER"]:
        probe_url(
            k,
            "https://router.bynara.id/v1/models",
            {
                "Authorization": f"Bearer {env[k]}",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
            },
        )
    for k in groups["TOKENROUTER"]:
        probe_url(k, "https://api.tokenrouter.com/v1/models", {"Authorization": f"Bearer {env[k]}"})

    # Colab T4 tunnel check
    print("\nCOLAB_T4_TUNNEL:")
    url = "https://democrats-nutritional-championship-moments.trycloudflare.com/health"
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            print("  [OK]  COLAB_T4:", r.read().decode("utf-8", "replace"))
    except Exception as e:
        print(f"  [OFF] COLAB_T4: {type(e).__name__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
