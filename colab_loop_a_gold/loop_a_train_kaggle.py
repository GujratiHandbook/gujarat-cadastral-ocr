#!/usr/bin/env python3
"""
Loop A — TRL 1.20-Safe Gold-Only Qwen2.5-VL 4-Bit LoRA Trainer (Kaggle T4 / Colab T4)
Fixes ALL known landmines from MEMORY_FAILURES.md:
  - NO xformers pin (breaks Py3.13 / CUDA 13)
  - datasets>=4.7.0, torchao>=0.13.0
  - SFTTrainer(processing_class=tokenizer) (not tokenizer=)
  - SFTConfig(max_length=1024, report_to="none") (not max_seq_length=)
  - Accepts auto-extracted /kaggle/input/ directory OR loop_a_gold_pack.zip
  - Clones guj_char_ds into /tmp/guj_char_ds (NEVER /kaggle/working -> prevents 6,843-file 429!)
  - Safe LR (5e-5), gentle 3x domain weighting with mild PIL augmentation (NO 11x memorization!)
  - CUDA_VISIBLE_DEVICES=0, load_in_4bit=True, fp16=True
"""
import glob
import json
import os
import random
import re
import subprocess
import zipfile
from pathlib import Path
from PIL import Image, ImageEnhance, ImageOps

os.environ["CUDA_VISIBLE_DEVICES"] = "0"
os.environ["WANDB_DISABLED"] = "true"


def find_data_root() -> Path:
    """Recursively locate loop_a_train_samples.jsonl (handles nested /kaggle/input/datasets/<owner>/<slug>/)."""
    ki = Path("/kaggle/input")
    if ki.exists():
        print("KAGGLE_INPUT_TREE:", [str(p) for p in sorted(ki.rglob("*"))[:40]], flush=True)
    # 1. Exact jsonl match anywhere (prefers extracted dir that also contains train_images/)
    cands = [Path("loop_a_data"), Path(".")]
    if ki.exists():
        cands.extend(p.parent for p in sorted(ki.rglob("loop_a_train_samples.jsonl")))
    for cand in cands:
        if (cand / "loop_a_train_samples.jsonl").exists() and (cand / "train_images").is_dir():
            print("USING_EXTRACTED_DIR:", cand, flush=True)
            return cand
    # 2. Zip match anywhere under cwd or /kaggle/input
    zcands = [Path("loop_a_gold_pack.zip")]
    if ki.exists():
        zcands.extend(sorted(ki.rglob("loop_a_gold_pack.zip")))
    for zcand in zcands:
        if zcand.exists():
            out = Path("/tmp/loop_a_data")
            out.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zcand) as z:
                z.extractall(out)
            print("EXTRACTED_ZIP:", zcand, "->", out, flush=True)
            return out
    raise FileNotFoundError("Could not find loop_a_train_samples.jsonl (with train_images/) or loop_a_gold_pack.zip")


def augment_crop(img: Image.Image, rng: random.Random) -> Image.Image:
    """Light, label-preserving augmentation to prevent exact-JPEG memorization."""
    im = img.convert("RGB")
    if rng.random() < 0.7:
        im = ImageEnhance.Brightness(im).enhance(rng.uniform(0.88, 1.12))
    if rng.random() < 0.7:
        im = ImageEnhance.Contrast(im).enhance(rng.uniform(0.85, 1.20))
    if rng.random() < 0.5:
        angle = rng.uniform(-1.5, 1.5)
        im = im.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False, fillcolor=(255, 255, 255))
    if rng.random() < 0.4:
        pad = rng.randint(2, 6)
        im = ImageOps.expand(im, border=pad, fill=(255, 255, 255))
    return im


def load_barakhadi_tmp() -> list[dict]:
    """Clone guj_char_ds to /tmp/ (NOT /kaggle/working) and return up to 360 clean anchor samples."""
    ds_dir = Path("/tmp/guj_char_ds")
    if not ds_dir.exists():
        subprocess.run(
            ["git", "clone", "--depth", "1",
             "https://github.com/MKPTechnicals/Gujarati-Handwritten-Characters-Dataset.git",
             str(ds_dir)],
            check=False,
        )
    readme_p = ds_dir / "README.md"
    label_dict = {}
    if readme_p.exists():
        txt = readme_p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"['\"]?(\d+)['\"]?\s*[:=]\s*['\"]([^'\"]+)['\"]", txt):
            label_dict[int(m.group(1))] = m.group(2)

    out = []
    for bdir in sorted(glob.glob(str(ds_dir / "output_boxes" / "box_*"))):
        m = re.search(r"box_(\d+)$", bdir)
        if not m:
            continue
        ch = label_dict.get(int(m.group(1)))
        if not ch:
            continue
        imgs = sorted(glob.glob(os.path.join(bdir, "*.png")) + glob.glob(os.path.join(bdir, "*.jpg")))
        if imgs:
            out.append({
                "image": imgs[0],
                "prompt": "Era/Year: akshar_base. Identify the handwritten Gujarati character or digit:",
                "text": ch,
                "aug": False,
            })
    random.seed(42)
    random.shuffle(out)
    return out[:360]


def main():
    from unsloth import FastVisionModel
    from unsloth.trainer import UnslothVisionDataCollator
    from trl import SFTConfig, SFTTrainer

    rng = random.Random(42)
    data_root = find_data_root()
    raw_rows = [
        json.loads(l)
        for l in (data_root / "loop_a_train_samples.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    for r in raw_rows:
        r["image"] = str(data_root / r["image"])

    # Gentle 3x domain weight: 1 clean copy + 2 lightly augmented copies
    domain_samples = []
    for r in raw_rows:
        domain_samples.append({**r, "aug": False})
        domain_samples.append({**r, "aug": True})
        domain_samples.append({**r, "aug": True})

    barakhadi = load_barakhadi_tmp()
    all_samples = domain_samples + barakhadi
    rng.shuffle(all_samples)
    print(f"LOOP_A_DATA gold_unique={len(raw_rows)} domain_3x={len(domain_samples)} barakhadi={len(barakhadi)} total={len(all_samples)}", flush=True)

    model, tokenizer = FastVisionModel.from_pretrained(
        "unsloth/Qwen2.5-VL-7B-Instruct-bnb-4bit",
        load_in_4bit=True,
        use_gradient_checkpointing="unsloth",
    )
    model = FastVisionModel.get_peft_model(
        model,
        finetune_vision_layers=True,
        finetune_language_layers=True,
        finetune_attention_modules=True,
        finetune_mlp_modules=True,
        r=16,
        lora_alpha=16,
        lora_dropout=0,
        bias="none",
        random_state=42,
    )

    def to_conv(rec):
        img = Image.open(rec["image"]).convert("RGB")
        if rec.get("aug"):
            img = augment_crop(img, rng)
        return {
            "messages": [
                {"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": rec["prompt"]}]},
                {"role": "assistant", "content": [{"type": "text", "text": rec["text"]}]},
            ]
        }

    dataset = [to_conv(r) for r in all_samples]
    out_dir = "talati_qwen25vl_4bit_lora_loop_a"

    FastVisionModel.for_training(model)
    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        data_collator=UnslothVisionDataCollator(model, tokenizer),
        train_dataset=dataset,
        args=SFTConfig(
            per_device_train_batch_size=1,
            gradient_accumulation_steps=4,
            warmup_steps=10,
            num_train_epochs=1,
            learning_rate=5e-5,
            fp16=True,
            logging_steps=10,
            optim="adamw_8bit",
            output_dir=out_dir,
            save_strategy="steps",
            save_steps=50,
            save_total_limit=2,
            remove_unused_columns=False,
            dataset_text_field="",
            dataset_kwargs={"skip_prepare_dataset": True},
            max_length=1024,
            report_to="none",
        ),
    )
    trainer.train()
    model.save_pretrained(out_dir)
    tokenizer.save_pretrained(out_dir)
    subprocess.run(["zip", "-rq", f"{out_dir}.zip", out_dir], check=False)
    print(f"SAVED_LOOP_A_LORA: {out_dir}.zip", flush=True)


if __name__ == "__main__":
    main()
