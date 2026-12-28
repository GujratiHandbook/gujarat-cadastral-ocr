#!/usr/bin/env python3
"""Build a BALANCED Round-3 real Talati handwriting LoRA pack (fixes Round-2's 93% Barakhadi skew).

Includes:
1. All 64 verified samples from colab_talati_lora/talati_train_samples.jsonl
   (learned_strokes_human + exemplar_vault + Varsai 1971 regions).
2. Newly Direct-Vision verified sc_lite zone crops from:
   - Page #2: 1983 - Monghi Thakarshi / Bhikha Ramji Survey No 62 Paiki 3 p1
   - Page #3: 1971 - Ramji Nagji / Monghi Thakashi Survey No 61-3 p1
3. A ready-to-run `round3_train_cell.py` that caps Barakhadi at 1 img/class (432) and
   balances real Talati samples (~65% domain / ~35% Barakhadi), saving to Drive as v3.
"""
import json
import os
import shutil
import zipfile
from typing import Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
R1_DIR = os.path.join(ROOT, "colab_talati_lora")
OUT_DIR = os.path.join(ROOT, "colab_talati_round3")
IMG_DIR = os.path.join(OUT_DIR, "train_images")
VP_DIR = os.path.join(ROOT, "vision_packets")

NEW_VERIFIED_ZONES: List[Dict[str, str]] = [
    # Page #2: 1983 62p3 p1
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1983_-_Monghi_Thakarshi_Bhikha_Ramji_Survey_No_62_Paiki_3-p1",
        "file": "z_top_corners.jpg",
        "era_year": "1983",
        "prompt": "Era/Year: 1983 (Form 7/12 header). Read the form number, field name, village/taluka, and printing ref:",
        "text": "G. P., Rjt.—725—12-82 | R. V. 24 g. (I Size) | Nº 093 | ગામનો નમૂનો નંબર ૭/૧૨ | નવા કુવાની વાડી",
    },
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1983_-_Monghi_Thakarshi_Bhikha_Ramji_Survey_No_62_Paiki_3-p1",
        "file": "z_form7_left.jpg",
        "era_year": "1983",
        "prompt": "Era/Year: 1983 (Form 7/12 left). Read survey, hissa, area (ha-are-sq.m), and assessment (aakar):",
        "text": "બ્લોક/સર્વે નં. ૬૨ પૈ. | હિસ્સા ૩ | ક્ષેત્રફળ ૦-૨૨-૨૬ | આકાર ૧=૬૩ | નવા કુવાની વાડી",
    },
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1983_-_Monghi_Thakarshi_Bhikha_Ramji_Survey_No_62_Paiki_3-p1",
        "file": "z_form7_right_rights.jpg",
        "era_year": "1983",
        "prompt": "Era/Year: 1983 (Form 7/12 occupant & other rights). Read occupant names and mutation entry numbers:",
        "text": "(૩૨૪) ૪૬૧) મોંઘીબેન ઠાકરશી | ૭૫૩) ભીખા રામજી | બીજા હક્કો: ઓ.નં. ૫૬૦",
    },
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1983_-_Monghi_Thakarshi_Bhikha_Ramji_Survey_No_62_Paiki_3-p1",
        "file": "z_form12_upper.jpg",
        "era_year": "1983",
        "prompt": "Era/Year: 1983 (Form 12 crops). Read crop years, farmer name, season, crop, and area:",
        "text": "1983-84 | 1984-85 | 1985-86 | મોંઘીબેન ઠાકરશી | ખ | સીંગ | 0-22-26 | ૧",
    },
    # Page #3: 1971 61-3 p1
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3-p1",
        "file": "z_top_corners.jpg",
        "era_year": "1971",
        "prompt": "Era/Year: 1971 (Form 7/12 header). Read top-right number and form heading:",
        "text": "૧૫૨ | ગામનો નમૂનો નંબર ૭/૧૨ | ગુંદાવાડી",
    },
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3-p1",
        "file": "z_form7_left.jpg",
        "era_year": "1971",
        "prompt": "Era/Year: 1971 (Form 7/12 left). Read survey, hissa, area (acre-guntha / ha-are-sq.m), and aakar:",
        "text": "સર્વે નં. ૬૧ | હિસ્સા ૩ | ક્ષેત્રફળ ૨-૩૫ (૧-૧૬-૩૫ હે.) | આકાર ૭=૫૯",
    },
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3-p1",
        "file": "occ_split_crop.jpg",
        "era_year": "1971",
        "prompt": "Era/Year: 1971 (Form 7/12 occupant split). Read both occupant shares verbatim:",
        "text": "૧=૧૭॥ મનજી રામજી | ૧=૧૭॥ મોંઘી ઠાકરશી (૪૬૧) | કુલ ૨-૩૫",
    },
    {
        "doc_dir": "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3-p1",
        "file": "z_form12_upper.jpg",
        "era_year": "1971",
        "prompt": "Era/Year: 1971 (Form 12 crops). Read crop years and crops:",
        "text": "૭૧-૭૨ | માંડવી | ૭૨-૭૩ | બાજરી",
    },
]

ROUND3_COLAB_CELL = '''# Round-3 Balanced Talati Handwriting LoRA v3 (Run in Colab T4 after uploading colab_talati_round3_pack.zip)
import glob, json, os, random, re, zipfile
from PIL import Image
from unsloth import FastVisionModel
from unsloth.trainer import UnslothVisionDataCollator
from trl import SFTTrainer, SFTConfig

# 1. Unzip Round-3 pack
if os.path.exists("colab_talati_round3_pack.zip"):
    with zipfile.ZipFile("colab_talati_round3_pack.zip") as z:
        z.extractall("r3_data")

talati_raw = [json.loads(l) for l in open("r3_data/talati_round3_samples.jsonl", encoding="utf-8") if l.strip()]
for r in talati_raw:
    r["image"] = os.path.join("r3_data", r["image"])

# 2. Load 432 Gujarati Barakhadi classes (1 img/class = 432 max, NOT 1,728!)
label_dict = {}
readme_p = "guj_char_ds/README.md"
if os.path.exists(readme_p):
    txt = open(readme_p, encoding="utf-8").read()
    for m in re.finditer(r"['\"]?(\\d+)['\"]?\\s*[:=]\\s*['\"]([^'\"]+)['\"]", txt):
        label_dict[int(m.group(1))] = m.group(2)

barakhadi = []
for bdir in sorted(glob.glob("guj_char_ds/output_boxes/box_*")):
    m = re.search(r"box_(\\d+)$", bdir)
    if not m:
        continue
    idx = int(m.group(1))
    ch = label_dict.get(idx)
    if not ch:
        continue
    imgs = sorted(glob.glob(os.path.join(bdir, "*.png")) + glob.glob(os.path.join(bdir, "*.jpg")))
    if imgs:
        barakhadi.append({
            "image": imgs[0],
            "prompt": "Identify the handwritten Gujarati character or digit:",
            "text": ch,
        })

# 3. Balance ~65% real Talati domain / ~35% Barakhadi anchor
random.seed(101)
domain_upweighted = talati_raw * 11  # 72 * 11 = 792 domain vs 432 barakhadi (~65/35!)
all_r3 = domain_upweighted + barakhadi
random.shuffle(all_r3)
print(f"R3_COUNTS talati_unique={len(talati_raw)} talati_upw={len(domain_upweighted)} barakhadi={len(barakhadi)} total={len(all_r3)}")

# 4. Reload clean base 4-bit model & train v3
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
    r=16, lora_alpha=16, lora_dropout=0, bias="none", random_state=101,
)

def to_conv(rec):
    img = Image.open(rec["image"]).convert("RGB")
    return {"messages": [
        {"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": rec["prompt"]}]},
        {"role": "assistant", "content": [{"type": "text", "text": rec["text"]}]},
    ]}

out_dir = "/content/drive/MyDrive/ujalvav-savani/talati_qwen25vl_4bit_lora_v3" if os.path.isdir("/content/drive/MyDrive") else "talati_qwen25vl_4bit_lora_v3"
FastVisionModel.for_training(model)
trainer = SFTTrainer(
    model=model,
    tokenizer=tokenizer,
    data_collator=UnslothVisionDataCollator(model, tokenizer),
    train_dataset=[to_conv(r) for r in all_r3],
    args=SFTConfig(
        per_device_train_batch_size=1,
        gradient_accumulation_steps=4,
        warmup_steps=15,
        num_train_epochs=1,
        learning_rate=1.5e-4,
        fp16=True,
        logging_steps=20,
        optim="adamw_8bit",
        output_dir=out_dir,
        save_strategy="steps",
        save_steps=75,
        save_total_limit=2,
        remove_unused_columns=False,
        dataset_text_field="",
        dataset_kwargs={"skip_prepare_dataset": True},
        max_seq_length=1024,
    ),
)
trainer.train()
model.save_pretrained(out_dir)
tokenizer.save_pretrained(out_dir)
print("SAVED_V3_LORA:", out_dir)
'''


def main() -> int:
    os.makedirs(IMG_DIR, exist_ok=True)
    samples: List[Dict] = []

    # 1. Copy all verified Round-1 samples
    r1_jsonl = os.path.join(R1_DIR, "talati_train_samples.jsonl")
    with open(r1_jsonl, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            src = os.path.join(R1_DIR, rec["image"])
            if os.path.exists(src):
                dst_name = os.path.basename(rec["image"])
                shutil.copy2(src, os.path.join(IMG_DIR, dst_name))
                rec["image"] = f"train_images/{dst_name}"
                samples.append(rec)

    # 2. Add newly Direct-Vision verified 1983 & 1971 sc_lite zones
    added_zones = 0
    for z in NEW_VERIFIED_ZONES:
        src = os.path.join(VP_DIR, z["doc_dir"], "sc_lite", z["file"])
        if not os.path.exists(src):
            print("SKIP_MISSING:", src)
            continue
        tag = "1983_62p3" if "1983" in z["doc_dir"] else "1971_61p3"
        dst_name = f"dv_{tag}_{z['file']}"
        shutil.copy2(src, os.path.join(IMG_DIR, dst_name))
        samples.append({
            "image": f"train_images/{dst_name}",
            "era_year": z["era_year"],
            "doc_id": z["doc_dir"],
            "source": f"direct_vision_verified_{z['era_year']}_zone",
            "prompt": z["prompt"],
            "text": z["text"],
        })
        added_zones += 1

    jsonl_p = os.path.join(OUT_DIR, "talati_round3_samples.jsonl")
    with open(jsonl_p, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    cell_p = os.path.join(OUT_DIR, "round3_train_cell.py")
    with open(cell_p, "w", encoding="utf-8") as f:
        f.write(ROUND3_COLAB_CELL)

    zip_p = os.path.join(OUT_DIR, "colab_talati_round3_pack.zip")
    with zipfile.ZipFile(zip_p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(jsonl_p, "talati_round3_samples.jsonl")
        for fn in sorted(os.listdir(IMG_DIR)):
            zf.write(os.path.join(IMG_DIR, fn), f"train_images/{fn}")

    by_src: Dict[str, int] = {}
    for s in samples:
        by_src[s["source"]] = by_src.get(s["source"], 0) + 1
    print(f"ROUND3_PACK_READY total={len(samples)} new_zones={added_zones} by_source={by_src}")
    print(f"ZIP={zip_p} ({os.path.getsize(zip_p)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
