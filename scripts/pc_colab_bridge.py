#!/usr/bin/env python3
"""
Step-1: pc_colab_bridge.py
Robust local PC to Google Colab T4 FastAPI Bridge client.
Allows checking Colab GPU/VRAM health, testing active Cloudflare tunnels,
and dispatching Talati handwriting crops for instant inference without browser drag-drop.
"""

import argparse
import json
import os
import urllib.request
import uuid

def check_health(tunnel_url: str) -> dict:
    url = tunnel_url.rstrip("/") + "/health"
    try:
        req = urllib.request.urlopen(url, timeout=10)
        return json.loads(req.read().decode("utf-8"))
    except Exception as e:
        return {"status": "error", "message": str(e)}

def run_inference(tunnel_url: str, img_path: str, era: str = "1971", prompt: str = "") -> dict:
    if not os.path.exists(img_path):
        raise FileNotFoundError(f"Image not found: {img_path}")
    
    endpoint = tunnel_url.rstrip("/") + "/infer"
    boundary = f"----UjalvavBridgeBoundary{uuid.uuid4().hex}"
    fields = {"era": era, "prompt": prompt}
    
    body = bytearray()
    for k, v in fields.items():
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    
    fname = os.path.basename(img_path)
    with open(img_path, "rb") as f:
        img_bytes = f.read()
    
    body.extend(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\nContent-Type: image/jpeg\r\n\r\n".encode("utf-8")
    )
    body.extend(img_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    
    req = urllib.request.Request(
        endpoint,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        resp = urllib.request.urlopen(req, timeout=60)
        return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"status": "error", "message": str(e)}

def main() -> int:
    parser = argparse.ArgumentParser(description="Ujalvav-Savani PC <-> Colab T4 FastAPI Bridge Client")
    subparsers = parser.add_subparsers(dest="action", required=True)
    
    # health command
    p_health = subparsers.add_parser("health", help="Check Colab GPU health and model load status")
    p_health.add_argument("tunnel_url", help="Cloudflare tunnel URL from Colab (https://xxxx.trycloudflare.com)")
    
    # infer command
    p_infer = subparsers.add_parser("infer", help="Send handwriting crop to Colab for OCR inference")
    p_infer.add_argument("tunnel_url", help="Cloudflare tunnel URL from Colab (https://xxxx.trycloudflare.com)")
    p_infer.add_argument("image", help="Path to local image crop (jpg/png)")
    p_infer.add_argument("--era", default="1971", help="Document era/year (default: 1971)")
    p_infer.add_argument("--prompt", default="", help="Optional custom prompt")
    
    args = parser.parse_args()
    
    if args.action == "health":
        print(f"Connecting to Colab FastAPI at {args.tunnel_url}...")
        res = check_health(args.tunnel_url)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.action == "infer":
        print(f"Sending image {args.image} (Era: {args.era}) to Colab FastAPI at {args.tunnel_url}...")
        res = run_inference(args.tunnel_url, args.image, era=args.era, prompt=args.prompt)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
