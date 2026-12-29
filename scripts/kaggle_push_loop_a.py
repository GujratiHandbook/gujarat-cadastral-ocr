#!/usr/bin/env python3
"""
Push Loop A clean gold pack to Kaggle as a NEW private dataset + T4 GPU kernel
(preserves the completed R1/R2 kernel untouched!).
Uses exact lessons from MEMORY_FAILURES.md:
  - dataset-metadata.json / kernel-metadata.json
  - NO xformers pin; datasets>=4.7.0; torchao>=0.13.0
  - Clone guj_char_ds to /tmp/guj_char_ds (never /kaggle/working)
  - str(status) for printing Kaggle SDK status object
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOOP_A = ROOT / "colab_loop_a_gold"
DS_DIR = ROOT / "kaggle_loop_a_ds"
KN_DIR = ROOT / "kaggle_loop_a_kernel"

OWNER = "humanbeingind"
DS_SLUG = f"{OWNER}/talati-loop-a-gold-pack"
KN_SLUG = f"{OWNER}/talati-loop-a-gold-t4"


def prepare():
    if DS_DIR.exists():
        shutil.rmtree(DS_DIR)
    if KN_DIR.exists():
        shutil.rmtree(KN_DIR)
    DS_DIR.mkdir(parents=True)
    KN_DIR.mkdir(parents=True)

    # Copy jsonl + zip into private dataset dir
    shutil.copy2(LOOP_A / "loop_a_train_samples.jsonl", DS_DIR / "loop_a_train_samples.jsonl")
    shutil.copy2(LOOP_A / "loop_a_gold_pack.zip", DS_DIR / "loop_a_gold_pack.zip")
    (DS_DIR / "dataset-metadata.json").write_text(json.dumps({
        "title": "Talati Loop A Gold Pack",
        "id": DS_SLUG,
        "licenses": [{"name": "other"}],
    }, indent=2), encoding="utf-8")

    # Build clean 2-cell Kaggle notebook embedding loop_a_train_kaggle.py
    trainer_src = (LOOP_A / "loop_a_train_kaggle.py").read_text(encoding="utf-8")
    nb = {
        "nbformat": 4,
        "nbformat_minor": 4,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "cells": [
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "# Cell 1: GPU check + TRL 1.20-safe Unsloth install (NO xformers pin!)\n",
                    "!nvidia-smi\n",
                    "!pip install -q --no-deps bitsandbytes accelerate peft \"trl>=0.18.2,!=0.19.0,<=1.20.0\" triton cut_cross_entropy unsloth_zoo\n",
                    "!pip install -q sentencepiece protobuf \"datasets>=4.7.0\" \"torchao>=0.13.0\" huggingface_hub hf_transfer\n",
                    "!pip install -q --no-deps unsloth\n",
                ],
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": trainer_src.splitlines(keepends=True),
            },
        ],
    }
    nb_path = KN_DIR / "talati_loop_a_gold_t4.ipynb"
    nb_path.write_text(json.dumps(nb, indent=2, ensure_ascii=False), encoding="utf-8")

    (KN_DIR / "kernel-metadata.json").write_text(json.dumps({
        "id": KN_SLUG,
        "title": "Talati Loop A Gold T4",
        "code_file": nb_path.name,
        "language": "python",
        "kernel_type": "notebook",
        "is_private": True,
        "enable_gpu": True,
        "enable_tpu": False,
        "enable_internet": True,
        "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [DS_SLUG],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }, indent=2), encoding="utf-8")
    print(f"[OK] Prepared dataset ({DS_SLUG}) & kernel ({KN_SLUG})")


def push():
    from kaggle.api.kaggle_api_extended import KaggleApi
    api = KaggleApi()
    api.authenticate()
    print("[OK] Kaggle auth succeeded")

    if "--kernel-only" not in sys.argv:
        # Create private dataset (or skip to new version if it already exists)
        try:
            resp = api.dataset_create_new(str(DS_DIR), public=False, quiet=False)
            print("[OK] dataset_create_new:", str(resp)[:200])
        except Exception as e:
            print(f"[INFO] dataset_create_new note: {str(e)[:160]} — trying new version...")
            resp = api.dataset_create_version(str(DS_DIR), "Loop A clean gold pack", quiet=False)
            print("[OK] dataset_create_version:", str(resp)[:200])

    # Push private T4 GPU kernel
    kresp = api.kernels_push(str(KN_DIR))
    print("[OK] kernels_push:", str(kresp)[:200])

    # Check status (never json.dumps SDK object!)
    st = api.kernels_status(KN_SLUG)
    print("[STATUS]", str(st)[:250])


if __name__ == "__main__":
    prepare()
    if "--push" in sys.argv:
        push()
