#!/usr/bin/env python3
"""
Step-1: pc_colab_bridge.py
Local management utility for Ujalvav-Savani Colab T4 LoRA Bridge.
Assists with packing training zips, validating local inference crops, and managing Colab API tunnels.
"""

import argparse
import os
import json
import zipfile

CLEAN_PACK_ZIP = "colab_talati_lora_clean/colab_talati_training_pack_clean.zip"
ROUND3_PACK_DIR = "colab_talati_round3"

def cmd_status() -> int:
    print("=== Ujalvav-Savani PC <-> Colab T4 Bridge Status ===")
    print(f"Local PC Python venv: {os.path.exists('.venv')}")
    if os.path.exists(CLEAN_PACK_ZIP):
        print(f"Clean Training Pack: {CLEAN_PACK_ZIP} ({os.path.getsize(CLEAN_PACK_ZIP) / (1024*1024):.2f} MB)")
    else:
        print("Clean Training Pack: Missing")
    print(f"Round-3 Pack Dir: {os.path.exists(ROUND3_PACK_DIR)}")
    api_client_exists = os.path.exists("scripts/colab_api_client.py")
    print(f"Colab API Client Script: {api_client_exists}")
    return 0

def cmd_pack_info() -> int:
    if not os.path.exists(CLEAN_PACK_ZIP):
        print(f"Error: {CLEAN_PACK_ZIP} not found.")
        return 1
    with zipfile.ZipFile(CLEAN_PACK_ZIP, 'r') as z:
        namelist = z.namelist()
        print(f"Training pack {CLEAN_PACK_ZIP} contains {len(namelist)} items.")
        print(f"Sample files: {namelist[:5]}")
    return 0

def main() -> int:
    parser = argparse.ArgumentParser(description="PC <-> Colab T4 Bridge Management CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    subparsers.add_parser("status", help="Check local bridge readiness and pack status")
    subparsers.add_parser("pack-info", help="Inspect contents of the clean training pack zip")
    
    args = parser.parse_args()
    if args.command == "status":
        return cmd_status()
    elif args.command == "pack-info":
        return cmd_pack_info()
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
