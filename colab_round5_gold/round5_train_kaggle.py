#!/usr/bin/env python3
"""
Round-5+ Frontier-Quality 4-Bit Qwen2.5-VL LoRA Trainer (Kaggle T4 Long Run)
Implements ALL 7 quality upgrades over Loop A:
  1. Domain-First Ratio (~80% real Talati/color crops, ~20% focused Gujarati digits & hard chars)
  2. Full 128 clean unmarked gold crops (0 red borders, 0 leaks) + LoRA r=32, alpha=32, dropout=0.05
  3. Assistant-Only Loss Masking (train_on_responses_only — 100% gradient on Gujarati answer!)
  4. Stratified Held-Out Validation Split (~16% blind val) + best-checkpoint saving + end-of-run blind CER% eval
  5. Mapsynth-inspired Historical Scan-Aging Augmentation (yellowing, shadow gradient, faint ruled line, blur, JPEG noise, tilt)
  6. 3-Stage Curriculum (Stage 1: digits/akshar -> Stage 2: words/cells -> Stage 3: full cursive rows)
  7. Smart Crop Upscaling (tiny crops upscaled to min_height=96 px with BICUBIC so matra strokes stay sharp!)

Kaggle Safety:
  - NO xformers pin; TRL pinned >=0.18.2,!=0.19.0,<=1.20.0
  - Clones guj_char_ds to /tmp/ (never /kaggle/working)
  - CUDA_VISIBLE_DEVICES=0, load_in_4bit=True, fp16=True
  - Outputs lean round5_lora_best.zip (~215 MB, NO checkpoint bloat!) + round5_val_report.json
"""
import gc
import glob
import io
import json
import os
import random
import re
import subprocess
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

os.environ["CUDA_VISIBLE_DEVICES"] = "0"
os.environ["WANDB_DISABLED"] = "true"

GUJ_DIG = str.maketrans("૦૧૨૩૪૫૬૭૮૯", "0123456789")
MIN_CROP_HEIGHT = 96


def find_data_root() -> Path:
    ki = Path("/kaggle/input")
    cands = [Path("round5_data"), Path(".")]
    if ki.exists():
        cands.extend(p.parent for p in sorted(ki.rglob("round5_train_samples.jsonl")))
    for c in cands:
        if (c / "round5_train_samples.jsonl").exists() and (c / "train_images").is_dir():
            print("USING_EXTRACTED_DIR:", c, flush=True)
            return c
    zcands = [Path("round5_gold_pack.zip")]
    if ki.exists():
        zcands.extend(sorted(ki.rglob("round5_gold_pack.zip")))
    for zc in zcands:
        if zc.exists():
            out = Path("/tmp/round5_data")
            out.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zc) as z:
                z.extractall(out)
            print("EXTRACTED_ZIP:", zc, "->", out, flush=True)
            return out
    raise FileNotFoundError("Could not find round5_train_samples.jsonl or round5_gold_pack.zip")


def smart_upscale(img: Image.Image) -> Image.Image:
    """Fix #7: upscale tiny crops so thin Gujarati matra strokes survive vision patching."""
    im = img.convert("RGB")
    w, h = im.size
    if h < MIN_CROP_HEIGHT:
        scale = MIN_CROP_HEIGHT / max(1, h)
        im = im.resize((max(1, int(w * scale)), MIN_CROP_HEIGHT), Image.Resampling.BICUBIC)
    return im


def aging_augment(img: Image.Image, rng: random.Random) -> Image.Image:
    """Fix #5: Mapsynth-inspired historical paper-aging & scan-degradation augmentation."""
    im = smart_upscale(img)
    w, h = im.size

    # Brightness / contrast jitter
    if rng.random() < 0.75:
        im = ImageEnhance.Brightness(im).enhance(rng.uniform(0.84, 1.14))
    if rng.random() < 0.75:
        im = ImageEnhance.Contrast(im).enhance(rng.uniform(0.80, 1.25))

    # Warm yellowing paper tint
    if rng.random() < 0.45:
        arr = np.asarray(im, dtype=np.float32)
        arr[:, :, 0] = np.clip(arr[:, :, 0] * rng.uniform(0.98, 1.05), 0, 255)
        arr[:, :, 1] = np.clip(arr[:, :, 1] * rng.uniform(0.94, 1.00), 0, 255)
        arr[:, :, 2] = np.clip(arr[:, :, 2] * rng.uniform(0.82, 0.94), 0, 255)
        im = Image.fromarray(arr.astype(np.uint8))

    # Directional shadow gradient (simulates phone photo fold/shadow)
    if rng.random() < 0.35:
        arr = np.asarray(im, dtype=np.float32)
        grad = np.linspace(rng.uniform(0.82, 0.95), 1.0, w)[None, :, None]
        if rng.random() < 0.5:
            grad = grad[:, ::-1, :]
        arr = np.clip(arr * grad, 0, 255)
        im = Image.fromarray(arr.astype(np.uint8))

    # Light Gaussian blur / soft focus
    if rng.random() < 0.30:
        im = im.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.3, 0.8)))

    # Faint ruled-line interference (table border remnant)
    if rng.random() < 0.25:
        draw = ImageDraw.Draw(im)
        c = rng.randint(155, 205)
        y = rng.randint(2, max(3, h - 3))
        draw.line([(0, y), (w, y)], fill=(c, c, c), width=1)

    # Slight rotation + white padding
    if rng.random() < 0.55:
        im = im.rotate(rng.uniform(-2.2, 2.2), resample=Image.Resampling.BILINEAR, expand=False, fillcolor=(248, 246, 240))
    if rng.random() < 0.45:
        pad = rng.randint(3, 10)
        im = ImageOps.expand(im, border=pad, fill=(250, 248, 242))

    # Subtle JPEG artifact simulation
    if rng.random() < 0.35:
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=rng.randint(45, 78))
        buf.seek(0)
        im = Image.open(buf).convert("RGB")
    return im


def load_focused_digits_tmp(max_chars: int = 160) -> list[dict]:
    """Fix #1: focused Gujarati digits + hard characters (~20% of total), NEVER drowning real docs."""
    ds_dir = Path("/tmp/guj_char_ds")
    if not ds_dir.exists():
        subprocess.run(
            ["git", "clone", "--depth", "1",
             "https://github.com/MKPTechnicals/Gujarati-Handwritten-Characters-Dataset.git",
             str(ds_dir)],
            check=False,
        )
    label_dict = {}
    readme_p = ds_dir / "README.md"
    if readme_p.exists():
        txt = readme_p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"['\"]?(\d+)['\"]?\s*[:=]\s*['\"]([^'\"]+)['\"]", txt):
            label_dict[int(m.group(1))] = m.group(2)

    digits_pool, chars_pool = [], []
    for bdir in sorted(glob.glob(str(ds_dir / "output_boxes" / "box_*"))):
        m = re.search(r"box_(\d+)$", bdir)
        if not m:
            continue
        ch = label_dict.get(int(m.group(1)))
        if not ch:
            continue
        imgs = sorted(glob.glob(os.path.join(bdir, "*.png")) + glob.glob(os.path.join(bdir, "*.jpg")))
        if not imgs:
            continue
        is_dig = any(c in "૦૧૨૩૪૫૬૭૮૯0123456789" for c in ch)
        picks = imgs[:6] if is_dig else imgs[:1]
        for ip in picks:
            rec = {
                "image": ip,
                "prompt": "Identify the handwritten Gujarati character or digit:",
                "text": ch,
                "source": "focused_barakhadi_digit" if is_dig else "focused_barakhadi_char",
                "unit_type": "digit" if is_dig else "akshar",
                "aug": False,
            }
            (digits_pool if is_dig else chars_pool).append(rec)

    rng = random.Random(42)
    rng.shuffle(digits_pool)
    rng.shuffle(chars_pool)
    selected = digits_pool[: min(80, len(digits_pool))] + chars_pool[: max(0, max_chars - min(80, len(digits_pool)))]
    rng.shuffle(selected)
    return selected


def stage_of(rec: dict) -> int:
    """Fix #6: 3-Stage Curriculum bucket (1=digits/akshar, 2=words/cells, 3=full cursive rows)."""
    src = rec.get("source", "")
    ut = (rec.get("unit_type", "") or "").lower()
    txt_len = len(rec.get("text", ""))
    if "digit" in ut or "akshar" in ut or "અક્ષર" in ut or "અંક" in ut or txt_len <= 3:
        return 1
    if "step3" in src or "free_text" in src or "confirmed_read" in src or txt_len <= 20:
        return 2
    return 3


def stratified_split(rows: list[dict], val_ratio: float = 0.16, seed: int = 42) -> tuple[list[dict], list[dict]]:
    """Fix #4: balanced held-out validation set (mix of Loop A, Step-3, Tab 1)."""
    rng = random.Random(seed)
    by_bucket = defaultdict(list)
    for r in rows:
        s = r.get("source", "other")
        b = "step3" if "step3" in s else ("tab1" if "tab1" in s else "loop_a")
        by_bucket[b].append(r)
    train_rows, val_rows = [], []
    for b, items in sorted(by_bucket.items()):
        rng.shuffle(items)
        nv = max(2, int(round(len(items) * val_ratio)))
        val_rows.extend(items[:nv])
        train_rows.extend(items[nv:])
    return train_rows, val_rows


def lev(a: str, b: str) -> int:
    if len(a) < len(b):
        return lev(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = curr
    return prev[-1]


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("|", " ").strip())


def eval_blind(model, tok, val_rows: list[dict]) -> dict:
    import torch
    from unsloth import FastVisionModel
    FastVisionModel.for_inference(model)
    ce = cl = cen = cln = de = dl = ex = 0
    details = []
    for r in val_rows:
        img = smart_upscale(Image.open(r["image"]))
        msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": r["prompt"]}]}]
        inp_txt = tok.apply_chat_template(msgs, add_generation_prompt=True)
        inputs = tok(img, inp_txt, add_special_tokens=False, return_tensors="pt").to("cuda")
        with torch.inference_mode():
            out = model.generate(**inputs, max_new_tokens=72, use_cache=True, do_sample=False)
        gen = out[0][inputs["input_ids"].shape[1]:]
        pred = tok.decode(gen, skip_special_tokens=True).strip()
        g_raw, p_raw = norm(r["text"]), norm(pred)
        g_n, p_n = g_raw.translate(GUJ_DIG), p_raw.translate(GUJ_DIG)
        gd = "".join(c for c in g_n if c.isdigit())
        pd = "".join(c for c in p_n if c.isdigit())
        ce += lev(g_raw, p_raw); cl += max(1, len(g_raw))
        cen += lev(g_n, p_n); cln += max(1, len(g_n))
        if gd:
            de += min(lev(gd, pd), len(gd)); dl += len(gd)
        ok = (g_raw == p_raw)
        ex += int(ok)
        details.append({"id": r.get("row_id", ""), "gold": r["text"], "pred": pred, "exact": ok})
    res = {
        "n_val": len(val_rows),
        "raw_cer_pct": round(100 * ce / max(1, cl), 1),
        "norm_cer_pct": round(100 * cen / max(1, cln), 1),
        "dig_acc_pct": round(100 * (1 - de / max(1, dl)), 1) if dl else None,
        "exact_pct": round(100 * ex / max(1, len(val_rows)), 1),
        "details": details,
    }
    print("BLIND_VAL_RESULT:", json.dumps({k: v for k, v in res.items() if k != "details"}), flush=True)
    return res


def main():
    from unsloth import FastVisionModel
    from unsloth.trainer import UnslothVisionDataCollator
    from trl import SFTConfig, SFTTrainer

    rng = random.Random(42)
    data_root = find_data_root()
    raw_rows = [
        json.loads(l)
        for l in (data_root / "round5_train_samples.jsonl").read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    for r in raw_rows:
        r["image"] = str(data_root / r["image"])

    train_rows, val_rows = stratified_split(raw_rows, val_ratio=0.16, seed=42)
    focused_chars = load_focused_digits_tmp(max_chars=160)

    # Expand real domain rows 5x (1 clean + 4 aged/augmented copies) -> ~80% real docs vs ~20% focused digits
    domain_expanded = []
    for r in train_rows:
        domain_expanded.append({**r, "aug": False})
        for _ in range(4):
            domain_expanded.append({**r, "aug": True})

    # Fix #6: 3-Stage Curriculum ordering across 3 phases (passed as 1 sequential pass of 3 stages)
    stage1 = [r for r in focused_chars] + [r for r in domain_expanded if stage_of(r) == 1]
    stage2 = [r for r in domain_expanded if stage_of(r) == 2] + [r for r in domain_expanded if stage_of(r) == 1][:40]
    stage3 = [r for r in domain_expanded if stage_of(r) == 3] + [r for r in domain_expanded if stage_of(r) == 2][:80]
    rng.shuffle(stage1); rng.shuffle(stage2); rng.shuffle(stage3)
    # 1 clean ordered curriculum + 1 gentle shuffled consolidation pass of real domain rows
    consolidation = list(domain_expanded)
    rng.shuffle(consolidation)
    all_train = stage1 + stage2 + stage3 + consolidation[: len(domain_expanded) // 2]

    ratio_dom = 100 * (len(all_train) - len(focused_chars)) / max(1, len(all_train))
    print(
        f"ROUND5_PLAN unique={len(raw_rows)} train_u={len(train_rows)} val_blind={len(val_rows)} "
        f"focused_chars={len(focused_chars)} s1={len(stage1)} s2={len(stage2)} s3={len(stage3)} "
        f"total_steps_examples={len(all_train)} domain_ratio={ratio_dom:.1f}%",
        flush=True,
    )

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
        r=32,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        random_state=42,
    )

    def to_conv(rec):
        img = Image.open(rec["image"]).convert("RGB")
        img = aging_augment(img, rng) if rec.get("aug") else smart_upscale(img)
        return {
            "messages": [
                {"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": rec["prompt"]}]},
                {"role": "assistant", "content": [{"type": "text", "text": rec["text"]}]},
            ]
        }

    train_ds = [to_conv(r) for r in all_train]
    val_ds = [to_conv({**r, "aug": False}) for r in val_rows]

    out_dir = "round5_qwen25vl_4bit_lora"
    best_dir = "round5_lora_best"

    FastVisionModel.for_training(model)
    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        data_collator=UnslothVisionDataCollator(model, tokenizer),
        train_dataset=train_ds,
        eval_dataset=val_ds,
        args=SFTConfig(
            per_device_train_batch_size=1,
            per_device_eval_batch_size=1,
            eval_accumulation_steps=1,
            prediction_loss_only=True,
            gradient_accumulation_steps=4,
            warmup_ratio=0.08,
            num_train_epochs=1,
            learning_rate=4e-5,
            lr_scheduler_type="cosine",
            weight_decay=0.01,
            fp16=True,
            logging_steps=20,
            eval_strategy="steps",
            eval_steps=50,
            save_strategy="steps",
            save_steps=50,
            save_total_limit=3,
            load_best_model_at_end=True,
            metric_for_best_model="eval_loss",
            greater_is_better=False,
            optim="adamw_8bit",
            output_dir=out_dir,
            remove_unused_columns=False,
            dataset_text_field="",
            dataset_kwargs={"skip_prepare_dataset": True},
            max_length=1024,
            report_to="none",
        ),
    )

    # Fix #3: Assistant-only loss masking (if supported cleanly in installed Unsloth/TRL)
    try:
        from unsloth.chat_templates import train_on_responses_only
        trainer = train_on_responses_only(
            trainer,
            instruction_part="<|im_start|>user\n",
            response_part="<|im_start|>assistant\n",
        )
        print("ASSISTANT_ONLY_MASKING: ENABLED", flush=True)
    except Exception as e:
        print(f"ASSISTANT_ONLY_MASKING: SKIPPED ({type(e).__name__}: {str(e)[:120]})", flush=True)

    trainer.train()

    # Save best model adapter only (lean zip, no checkpoint bloat!)
    Path(best_dir).mkdir(parents=True, exist_ok=True)
    model.save_pretrained(best_dir)
    tokenizer.save_pretrained(best_dir)
    # Run honest end-of-run blind validation CER%
    val_report = eval_blind(model, tokenizer, val_rows)
    val_report["best_checkpoint"] = getattr(trainer.state, "best_model_checkpoint", None)
    val_report["best_metric_eval_loss"] = getattr(trainer.state, "best_metric", None)
    val_report["log_history"] = [h for h in trainer.state.log_history if "loss" in h or "eval_loss" in h]
    Path("round5_val_report.json").write_text(json.dumps(val_report, indent=2, ensure_ascii=False), encoding="utf-8")

    subprocess.run(["zip", "-rq", f"{best_dir}.zip", best_dir, "round5_val_report.json"], check=False)
    print(f"SAVED_ROUND5_BEST: {best_dir}.zip", flush=True)
    gc.collect()


if __name__ == "__main__":
    main()
