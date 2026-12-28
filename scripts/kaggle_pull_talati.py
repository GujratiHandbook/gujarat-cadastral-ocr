"""Pull only the Talati LoRA output files from a Kaggle kernel, skipping the huge guj_char_ds clone.

Why: kernels_output() pages through every output file (thousands under guj_char_ds/) and
hits HTTP 429 rate limits. This script pages with backoff and downloads only files whose
name contains 'talati', saving a checkpoint so reruns resume where they stopped.
"""
import json
import os
import sys
import time
from pathlib import Path

import requests
from kaggle.api.kaggle_api_extended import KaggleApi, ApiListKernelSessionOutputRequest

OWNER = "humanbeingind"
SLUG = "talati-4-bit-gujarati-lora-t4"
MATCH = "talati"
LAB = Path(__file__).resolve().parent.parent
OUT = LAB / "colab_talati_lora_clean" / "kaggle_output"
CKPT = OUT / "_pull_checkpoint.json"


def call_with_backoff(fn, *args, **kwargs):
    delays = [15, 30, 60, 90]
    for i, d in enumerate(delays + [None]):
        try:
            return fn(*args, **kwargs)
        except requests.exceptions.HTTPError as e:
            code = getattr(e.response, "status_code", None)
            if code == 429 and d is not None:
                print(f"  429 rate limit, sleeping {d}s ...", flush=True)
                time.sleep(d)
                continue
            raise


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    api = KaggleApi()
    api.authenticate()

    token = None
    if CKPT.exists():
        try:
            token = json.loads(CKPT.read_text()).get("next_token")
            print("Resuming from checkpoint token:", bool(token), flush=True)
        except Exception:
            token = None

    page = 0
    downloaded = []
    log_text = None
    with api.build_kaggle_client() as k:
        while True:
            req = ApiListKernelSessionOutputRequest()
            req.user_name = OWNER
            req.kernel_slug = SLUG
            req.page_size = 500
            if token:
                req.page_token = token
            resp = call_with_backoff(k.kernels.kernels_api_client.list_kernel_session_output, req)
            page += 1
            if page == 1 and resp.log:
                log_text = resp.log
            files = resp.files or []
            hits = [f for f in files if MATCH in f.file_name.lower()]
            print(f"page {page}: {len(files)} files, {len(hits)} talati hits", flush=True)
            for f in hits:
                dest = OUT / f.file_name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() and dest.stat().st_size > 0 and not dest.name.endswith(".log"):
                    print("  skip existing:", f.file_name, dest.stat().st_size, flush=True)
                    downloaded.append(str(dest))
                    continue
                tmp = str(dest) + ".part"
                with requests.get(f.url, stream=True, timeout=600) as r:
                    r.raise_for_status()
                    total = int(r.headers.get("Content-Length", 0))
                    done = 0
                    with open(tmp, "wb") as out:
                        for chunk in r.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                out.write(chunk)
                                done += len(chunk)
                    os.replace(tmp, dest)
                print(f"  saved {f.file_name} ({done:,} B)", flush=True)
                downloaded.append(str(dest))
            token = resp.next_page_token
            CKPT.write_text(json.dumps({"next_token": token, "page": page}))
            if not token:
                log_text = resp.log
                break
            time.sleep(2)

    if log_text:
        log_path = OUT / (SLUG + ".log")
        log_path.write_text(log_text, encoding="utf-8")
        print("log written:", log_path, len(log_text), "chars", flush=True)

    if CKPT.exists():
        CKPT.unlink()
    print("DONE. files:", len(downloaded), flush=True)


if __name__ == "__main__":
    main()
