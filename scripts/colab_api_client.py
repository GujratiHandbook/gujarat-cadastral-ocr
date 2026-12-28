#!/usr/bin/env python3
"""Local PC Client for Live Colab T4 FastAPI Tunnel (0 Browser Tokens)."""
import argparse
import json
import os
import urllib.request
import uuid


def get_health(base_url: str) -> dict:
    url = base_url.rstrip("/") + "/health"
    return json.loads(urllib.request.urlopen(url, timeout=15).read().decode("utf-8"))


def post_infer(base_url: str, img_path: str, era: str = "1971", prompt: str = "") -> dict:
    boundary = f"----IntelBoundary{uuid.uuid4().hex}"
    fields = {"era": era, "prompt": prompt}
    body = bytearray()
    for k, v in fields.items():
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    fname = os.path.basename(img_path)
    with open(img_path, "rb") as f:
        data = f.read()
    body.extend(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\nContent-Type: image/jpeg\r\n\r\n".encode("utf-8")
    )
    body.extend(data)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    req = urllib.request.Request(
        base_url.rstrip("/") + "/infer",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    return json.loads(urllib.request.urlopen(req, timeout=90).read().decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Call live Colab T4 Talati LoRA FastAPI endpoint.")
    ap.add_argument("base_url", help="e.g. https://xxxx.trycloudflare.com")
    ap.add_argument("cmd", choices=["health", "infer"])
    ap.add_argument("image", nargs="?", default="")
    ap.add_argument("--era", default="1971")
    ap.add_argument("--prompt", default="")
    args = ap.parse_args()
    if args.cmd == "health":
        print(json.dumps(get_health(args.base_url), indent=2))
    else:
        if not args.image or not os.path.exists(args.image):
            ap.error("Valid image path required for infer")
        print(json.dumps(post_infer(args.base_url, args.image, era=args.era, prompt=args.prompt), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
