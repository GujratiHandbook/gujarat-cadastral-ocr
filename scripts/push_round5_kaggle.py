#!/usr/bin/env python3
"""
Upload private Round-5+ gold dataset (round5_gold_pack.zip, 128 clean unmarked crops)
and Quick-Save private notebook humanbeingind/talati-round5-quality-t4 (no batch queue wait!).
"""
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
R5_DIR = ROOT / "colab_round5_gold"
DS_DIR = R5_DIR / "kaggle_ds"
KN_DIR = R5_DIR / "kaggle_kernel"

OWNER = "humanbeingind"
DS_SLUG = f"{OWNER}/talati-round5-gold-pack"
KN_SLUG = f"{OWNER}/talati-round5-quality-t4"
PINNED_TRL = "trl>=0.18.2,!=0.19.0,<=1.20.0"


def main():
    if DS_DIR.exists():
        shutil.rmtree(DS_DIR)
    if KN_DIR.exists():
        shutil.rmtree(KN_DIR)
    DS_DIR.mkdir(parents=True)
    KN_DIR.mkdir(parents=True)

    shutil.copy2(R5_DIR / "round5_train_samples.jsonl", DS_DIR / "round5_train_samples.jsonl")
    shutil.copy2(R5_DIR / "round5_gold_pack.zip", DS_DIR / "round5_gold_pack.zip")
    (DS_DIR / "dataset-metadata.json").write_text(json.dumps({
        "title": "Talati Round5 Gold Pack",
        "id": DS_SLUG,
        "licenses": [{"name": "other"}],
    }, indent=2), encoding="utf-8")

    trainer_src = (R5_DIR / "round5_train_kaggle.py").read_text(encoding="utf-8")
    nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.13"},
            "kaggle": {
                "accelerator": "nvidiaTeslaT4",
                "isGpuEnabled": True,
                "isInternetEnabled": True,
                "language": "python",
                "sourceType": "notebook",
                "dockerImageVersionType": "original",
            },
        },
        "cells": [
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": (
                    "# Cell 1: Single-GPU pin + TRL 1.20-safe Unsloth install\n"
                    "import os\n"
                    "os.environ['CUDA_VISIBLE_DEVICES'] = '0'\n"
                    "!nvidia-smi\n"
                    f"!pip install -q --no-deps bitsandbytes accelerate peft \"{PINNED_TRL}\" triton cut_cross_entropy unsloth_zoo\n"
                    "!pip install -q sentencepiece protobuf \"datasets>=4.7.0\" \"torchao>=0.13.0\" huggingface_hub hf_transfer\n"
                    "!pip install -q --no-deps unsloth\n"
                ),
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": trainer_src,
            },
        ],
    }
    nb_path = KN_DIR / "talati_round5_quality_t4.ipynb"
    nb_path.write_text(json.dumps(nb, indent=2, ensure_ascii=False), encoding="utf-8")
    (KN_DIR / "kernel-metadata.json").write_text(json.dumps({
        "id": KN_SLUG,
        "title": "Talati Round5 Quality T4",
        "code_file": nb_path.name,
        "language": "python",
        "kernel_type": "notebook",
        "is_private": True,
        "enable_gpu": True,
        "enable_tpu": False,
        "enable_internet": True,
        "machine_shape": "NvidiaTeslaT4",
        "docker_image_pinning_type": "original",
        "dataset_sources": [DS_SLUG],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }, indent=2), encoding="utf-8")

    from kaggle.api.kaggle_api_extended import KaggleApi
    api = KaggleApi()
    api.authenticate()
    print("[OK] Auth OK; uploading", DS_SLUG, flush=True)
    try:
        r = api.dataset_create_new(str(DS_DIR), public=False, quiet=False)
        print("[OK] dataset_create_new:", str(r)[:220], flush=True)
    except Exception as e:
        print("[INFO] dataset exists, versioning:", str(e)[:120], flush=True)
        r = api.dataset_create_version(str(DS_DIR), "128 clean unmarked gold crops (Loop A + Step3 + Tab1)", quiet=False)
        print("[OK] dataset_create_version:", str(r)[:220], flush=True)

    kr = api.kernels_push(str(KN_DIR), timeout="7200", acc="NvidiaTeslaT4", no_run=True)
    print("[OK] kernels_push (QUICK_SAVE):", str(kr)[:260], flush=True)
    print("[URL] https://www.kaggle.com/code/" + KN_SLUG + "/edit", flush=True)


if __name__ == "__main__":
    main()
