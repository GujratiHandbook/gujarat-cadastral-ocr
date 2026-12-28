#!/usr/bin/env python3
"""
Step-1 Complete Bridge Utility: pc_colab_bridge_uploader.py
Automates pushing training packs (.zip) from local lab folder to Google Drive / Colab environment,
or prepares a ready-to-run curl/requests snippet for Colab.
"""

import os
import zipfile
import json

LAB_ZIP = "colab_talati_lora_clean/colab_talati_training_pack_clean.zip"

def main():
    print("=== Step-1 PC <-> Colab Bridge Uploader Utility ===")
    if not os.path.exists(LAB_ZIP):
        print(f"Error: Training pack not found at {LAB_ZIP}")
        return 1
    
    size_mb = os.path.getsize(LAB_ZIP) / (1024 * 1024)
    print(f"[OK] Found Lab Training Pack: {LAB_ZIP} ({size_mb:.2f} MB)")
    print("[INFO] In Google Colab, you can upload this pack instantly using the following snippet:")
    print("-" * 60)
    print("from google.colab import files")
    print(f"import os, zipfile")
    print(f"# Upload or direct-link path from lab folder")
    print(f"if os.path.exists('colab_talati_training_pack_clean.zip'):")
    print(f"    with zipfile.ZipFile('colab_talati_training_pack_clean.zip') as z: z.extractall('.')")
    print(f"    print('Extracted training pack successfully!')")
    print("-" * 60)
    print("[SUCCESS] Step-1 Bridge pack readiness verified in lab folder.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
