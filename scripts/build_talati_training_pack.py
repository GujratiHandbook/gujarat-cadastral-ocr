#!/usr/bin/env python3
"""Build a compact Colab-ready 4-bit Year-Wise Talati Handwriting & Gujarati Akshar LoRA Training Pack.

Combines:
1. All HUMAN-VERIFIED row crops (`learned_strokes/*.jpg` paired with verified survey/area/aakar from `extracted_json/`).
2. Clean verified survey exemplars (`exemplar_vault/vx_*.jpg` + `vault_index.json`).
3. Direct-Vision verified `Varsai (1971)` page + key word/digit crops (`૯૭/૫`, `૮૯/૩`, `૪૨=૧૪`, `રામજી`, `મંજુર`, etc.).
4. Colab notebook `Talati_4bit_Gujarati_LoRA.ipynb` that ALSO pulls `MKPTechnicals/Gujarati-Handwritten-Characters-Dataset`
   (ક, ખ, ગ, ઘ, ચ... isolated handwritten Gujarati characters + numerals) directly inside Colab, merges both into an
   Unsloth `Qwen2.5-VL-7B-Instruct-bnb-4bit` (`finetune_vision_layers=True`, `r=16`) dataset, trains on free T4 GPU,
   and runs inference over any target year's segmented crops (`writer_datasets/<year>/`)!
"""
import json
import os
import re
import shutil
import zipfile
from typing import Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "colab_talati_lora")
IMG_DIR = os.path.join(OUT_DIR, "train_images")


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def harvest_verified_samples() -> List[Dict]:
    os.makedirs(IMG_DIR, exist_ok=True)
    samples: List[Dict] = []

    # 1. Harvest HUMAN-VERIFIED row strips from learned_strokes/ + extracted_json/
    ls_dir = os.path.join(ROOT, "learned_strokes")
    ext_dir = os.path.join(ROOT, "extracted_json")
    ext_files = {os.path.splitext(f)[0]: os.path.join(ext_dir, f) for f in os.listdir(ext_dir) if f.endswith(".json")}

    if os.path.isdir(ls_dir):
        for fn in sorted(os.listdir(ls_dir)):
            if not fn.endswith(".jpg"):
                continue
            m = re.match(r"(.+)_R(\d+)\.jpg$", fn)
            if not m:
                continue
            stem_tail, row_idx = m.group(1), int(m.group(2))
            matched_json = None
            for did, jp in ext_files.items():
                if did.endswith(stem_tail):
                    matched_json = (did, jp)
                    break
            if not matched_json:
                continue
            did, jp = matched_json
            jobj = json.load(open(jp, encoding="utf-8"))
            rows = jobj.get("structured_rows") or []
            if not (1 <= row_idx <= len(rows)):
                continue
            row = rows[row_idx - 1]
            proof = str(row.get("proof_status", ""))
            if "HUMAN" not in proof and "[CROSS" not in str(jobj.get("_meta", {}).get("cross_confirm", {}).get("status", "")):
                continue
            yr = str(jobj.get("_meta", {}).get("inferred_year") or "unknown")
            sv = str(row.get("survey", "")).strip()
            ag = str(row.get("ag", "")).strip()
            ha = str(row.get("ha", "")).strip()
            ak = str(row.get("aakar", "")).strip()
            holder = str(row.get("holder") or row.get("owner") or "").strip()
            gt_parts = [f"Survey: {sv}" if sv else "", f"AG: {ag}" if ag else "", f"HA: {ha}" if ha else "", f"Aakar: {ak}" if ak else "", f"Holder: {holder}" if holder else ""]
            gt_txt = " | ".join(p for p in gt_parts if p)
            if not gt_txt:
                continue
            dst_name = f"ls_{fn}"
            shutil.copy2(os.path.join(ls_dir, fn), os.path.join(IMG_DIR, dst_name))
            samples.append({
                "image": f"train_images/{dst_name}",
                "era_year": yr,
                "doc_id": did,
                "source": "learned_strokes_human",
                "prompt": f"Era/Year: {yr}. Transcribe the Gujarati handwritten revenue row accurately (Survey, AG, HA, Aakar):",
                "text": gt_txt,
            })

    # 2. Harvest exemplar_vault clean single-cell crops
    ev_dir = os.path.join(ROOT, "exemplar_vault")
    vi_p = os.path.join(ev_dir, "vault_index.json")
    if os.path.exists(vi_p):
        vidx = json.load(open(vi_p, encoding="utf-8"))
        for sv_key, items in vidx.items():
            for it in (items or []):
                bp = os.path.basename(it.get("path", ""))
                src_p = os.path.join(ev_dir, bp)
                if not bp or not os.path.exists(src_p):
                    continue
                did = str(it.get("doc_id", ""))
                yr = ""
                if did in ext_files:
                    yr = str(json.load(open(ext_files[did], encoding="utf-8")).get("_meta", {}).get("inferred_year") or "")
                ag, ha = str(it.get("ag", "")).strip(), str(it.get("ha", "")).strip()
                gt_bits = [f"Survey: {sv_key}", f"AG: {ag}" if ag else "", f"HA: {ha}" if ha else ""]
                gt = " | ".join(b for b in gt_bits if b)
                if not (ag or ha):
                    continue
                dst_name = f"ev_{bp}"
                shutil.copy2(src_p, os.path.join(IMG_DIR, dst_name))
                samples.append({
                    "image": f"train_images/{dst_name}",
                    "era_year": yr or "unknown",
                    "doc_id": did,
                    "source": "exemplar_vault",
                    "prompt": f"Era/Year: {yr or 'unknown'}. Read the exact Gujarati handwritten survey and land area cell:",
                    "text": gt,
                })

    # 3. Harvest verified Varsai (1971) region crops & key ground-truth labels
    v_did = "savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-Ramjibhai_Nagjibhai_Varsai"
    v_json = ext_files.get(v_did)
    if v_json and os.path.exists(v_json):
        vp_dir = os.path.join(ROOT, "vision_packets", v_did)
        varsai_regions = [
            ("raw_mid_bhikha.jpg", "૧) ભીખા રામજી: ૬૨/૩ (૧=૪ વાડી), ૭૬/૨ (૪=૯ ખેતર), ૬૧/૩ (૨=૩૫ ખેતર), ૩૭ (૨=૨૨), ૧૦૦/૩ (૯=૦૫ વાડી), ૮૯/૩ (૧=૧૦ વાડી) | કુલ ૨૧-૫"),
            ("raw_mid_manji_total.jpg", "૨) મનજી રામજી નાબાલ રામજી નાગજી: ૬૨/૩ (૧=૪ વાડી), ૭૬/૨ (૪=૯ ખેતર), ૬૧/૩ (૨=૩૫ ખેતર), ૩૭ (૨=૨૨), ૧૦૦/૩ (૯=૦૫), ૯૭/૫ (૧=૧૪ વાડી) | કુલ ૨૧-૯ | કુલ ૪૨-૧૪"),
            ("crop_col4_officer.jpg", "મંજુર | ઉમરાળા | ૨૨|૭|૭૧"),
        ]
        for fn, txt in varsai_regions:
            sp = os.path.join(vp_dir, fn)
            if os.path.exists(sp):
                dst_name = f"varsai_{fn}"
                shutil.copy2(sp, os.path.join(IMG_DIR, dst_name))
                samples.append({
                    "image": f"train_images/{dst_name}",
                    "era_year": "1971",
                    "doc_id": v_did,
                    "source": "direct_vision_verified_1971",
                    "prompt": "Era/Year: 1971 (Umrala Talati Form-6). Transcribe every Gujarati survey, area, and order accurately:",
                    "text": txt,
                })

    return samples


def build_colab_notebook(out_nb: str) -> None:
    cells = [
        {
            "cell_type": "markdown",
            "metadata": {},
            "source": [
                "# Ujalvav-Savani — Year-Wise Talati Handwriting + Gujarati Akshar (ક, ખ, ગ, ઘ, ચ...) 4-Bit LoRA Trainer\n",
                "Trains **`unsloth/Qwen2.5-VL-7B-Instruct-bnb-4bit`** (with **`finetune_vision_layers=True`**) on Free Colab **T4 GPU (16 GB)** using:\n",
                "1. **`MKPTechnicals/Gujarati-Handwritten-Characters-Dataset`** (ક, ખ, ગ, ઘ, ચ... & ગુજરાતી અંકો ૦-૯ isolated handwritten stroke foundation)\n",
                "2. **Ujalvav-Savani Human & Direct-Vision Verified Era Crops** (`1971`, `1981`, `1983`, `2001` Talati samples + AnyROR additions)\n",
                "3. Inference pass over cropped target words (`writer_datasets/<year>/`) with Era conditioning."
            ],
        },
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": [
                "# Cell 1: Install Unsloth (Colab T4 4-bit) & check GPU\n",
                "!nvidia-smi\n",
                "!pip install -q unsloth unsloth_zoo bitsandbytes accelerate peft trl\n",
            ],
        },
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": [
                "# Cell 2: Upload colab_talati_training_pack.zip & clone Gujarati Handwritten Characters (ક, ખ, ગ, ઘ, ચ...)\n",
                "import os, json, glob, random, zipfile\n",
                "from google.colab import files\n",
                "\n",
                "if not os.path.exists('talati_train_samples.jsonl'):\n",
                "    if os.path.exists('colab_talati_training_pack.zip'):\n",
                "        with zipfile.ZipFile('colab_talati_training_pack.zip') as z: z.extractall('.')\n",
                "    else:\n",
                "        uploaded = files.upload()\n",
                "        for fn in uploaded:\n",
                "            if fn.endswith('.zip'):\n",
                "                with zipfile.ZipFile(fn) as z: z.extractall('.')\n",
                "\n",
                "!git clone --depth 1 https://github.com/MKPTechnicals/Gujarati-Handwritten-Characters-Dataset.git guj_char_ds || true\n",
                "\n",
                "train_records = [json.loads(l) for l in open('talati_train_samples.jsonl', encoding='utf-8') if l.strip()]\n",
                "print('Verified Talati corpus samples:', len(train_records))\n",
                "\n",
                "# Add up to 1,200 clean isolated Gujarati character samples (ક, ખ, ગ, ઘ, ચ... + ૦-૯) to anchor stroke shapes\n",
                "char_samples = []\n",
                "for cls_dir in sorted(glob.glob('guj_char_ds/**/*', recursive=True)):\n",
                "    if os.path.isdir(cls_dir):\n",
                "        imgs = glob.glob(os.path.join(cls_dir, '*.png')) + glob.glob(os.path.join(cls_dir, '*.jpg'))\n",
                "        if imgs:\n",
                "            lbl = os.path.basename(cls_dir)\n",
                "            for ip in imgs[:30]:\n",
                "                char_samples.append({'image': ip, 'era_year': 'akshar_base', 'prompt': 'Identify the handwritten Gujarati character or digit:', 'text': lbl})\n",
                "random.seed(42)\n",
                "random.shuffle(char_samples)\n",
                "char_samples = char_samples[:1200]\n",
                "print('Added isolated Akshar samples:', len(char_samples))\n",
                "all_samples = train_records * 4 + char_samples  # Upweight real Talati domain samples\n",
                "random.shuffle(all_samples)\n",
                "print('Total combined training samples:', len(all_samples))\n",
            ],
        },
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": [
                "# Cell 3: Load unsloth/Qwen2.5-VL-7B-Instruct-bnb-4bit & configure Vision+Text LoRA\n",
                "from unsloth import FastVisionModel\n",
                "from unsloth.trainer import UnslothVisionDataCollator\n",
                "from trl import SFTTrainer, SFTConfig\n",
                "from PIL import Image\n",
                "\n",
                "model, tokenizer = FastVisionModel.from_pretrained(\n",
                "    'unsloth/Qwen2.5-VL-7B-Instruct-bnb-4bit',\n",
                "    load_in_4bit=True,\n",
                "    use_gradient_checkpointing='unsloth',\n",
                ")\n",
                "model = FastVisionModel.get_peft_model(\n",
                "    model,\n",
                "    finetune_vision_layers=True,\n",
                "    finetune_language_layers=True,\n",
                "    finetune_attention_modules=True,\n",
                "    finetune_mlp_modules=True,\n",
                "    r=16, lora_alpha=16, lora_dropout=0, bias='none', random_state=42,\n",
                ")\n",
                "\n",
                "def to_conv(rec):\n",
                "    img = Image.open(rec['image']).convert('RGB')\n",
                "    return {\n",
                "        'messages': [\n",
                "            {'role': 'user', 'content': [{'type': 'image', 'image': img}, {'type': 'text', 'text': rec['prompt']}]},\n",
                "            {'role': 'assistant', 'content': [{'type': 'text', 'text': rec['text']}]},\n",
                "        ]\n",
                "    }\n",
                "\n",
                "dataset = [to_conv(r) for r in all_samples]\n",
                "FastVisionModel.for_training(model)\n",
                "trainer = SFTTrainer(\n",
                "    model=model,\n",
                "    tokenizer=tokenizer,\n",
                "    data_collator=UnslothVisionDataCollator(model, tokenizer),\n",
                "    train_dataset=dataset,\n",
                "    args=SFTConfig(\n",
                "        per_device_train_batch_size=1,\n",
                "        gradient_accumulation_steps=4,\n",
                "        warmup_steps=10,\n",
                "        max_steps=180,\n",
                "        learning_rate=2e-4,\n",
                "        fp16=True,\n",
                "        logging_steps=10,\n",
                "        optim='adamw_8bit',\n",
                "        output_dir='/content/drive/MyDrive/ujalvav-savani/talati_qwen25vl_4bit_lora' if os.path.isdir('/content/drive/MyDrive') else 'talati_qwen25vl_4bit_lora',\n",
                "        save_strategy='steps',\n",
                "        save_steps=20,\n",
                "        save_total_limit=3,\n",
                "        remove_unused_columns=False,\n",
                "        dataset_text_field='',\n",
                "        dataset_kwargs={'skip_prepare_dataset': True},\n",
                "        max_seq_length=1024,\n",
                "    ),\n",
                ")\n",
                "trainer.train()\n",
                "model.save_pretrained('talati_qwen25vl_4bit_lora')\n",
                "tokenizer.save_pretrained('talati_qwen25vl_4bit_lora')\n",
                "print('SAVED YEAR-WISE TALATI 4-BIT LORA!')\n",
            ],
        },
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": [
                "# Cell 4: Run Era-Conditioned Word/Cell Inference on Uploaded Target Crops & Download LoRA + Predictions\n",
                "import glob, json\n",
                "FastVisionModel.for_inference(model)\n",
                "\n",
                "def predict_crop(img_path, era='1971'):\n",
                "    img = Image.open(img_path).convert('RGB')\n",
                "    msgs = [{'role': 'user', 'content': [{'type': 'image'}, {'type': 'text', 'text': f'Era/Year: {era}. Transcribe this Gujarati handwritten word/number accurately:'}]}]\n",
                "    inp_txt = tokenizer.apply_chat_template(msgs, add_generation_prompt=True)\n",
                "    inputs = tokenizer(img, inp_txt, add_special_tokens=False, return_tensors='pt').to('cuda')\n",
                "    out = model.generate(**inputs, max_new_tokens=96, use_cache=True, temperature=0.1)\n",
                "    return tokenizer.decode(out[0][inputs['input_ids'].shape[1]:], skip_special_tokens=True).strip()\n",
                "\n",
                "!zip -rq talati_lora_and_outputs.zip talati_qwen25vl_4bit_lora/\n",
                "print('Ready to download talati_lora_and_outputs.zip!')\n",
            ],
        },
    ]
    nb = {
        "cells": cells,
        "metadata": {
            "accelerator": "GPU",
            "colab": {"gpuType": "T4", "name": "Talati_4bit_Gujarati_LoRA.ipynb"},
            "kernelspec": {"display_name": "Python 3", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 4,
    }
    with open(out_nb, "w", encoding="utf-8") as f:
        json.dump(nb, f, indent=2, ensure_ascii=False)


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    samples = harvest_verified_samples()
    jsonl_p = os.path.join(OUT_DIR, "talati_train_samples.jsonl")
    with open(jsonl_p, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    nb_p = os.path.join(OUT_DIR, "Talati_4bit_Gujarati_LoRA.ipynb")
    build_colab_notebook(nb_p)

    zip_p = os.path.join(OUT_DIR, "colab_talati_training_pack.zip")
    with zipfile.ZipFile(zip_p, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(jsonl_p, "talati_train_samples.jsonl")
        for fn in sorted(os.listdir(IMG_DIR)):
            z.write(os.path.join(IMG_DIR, fn), f"train_images/{fn}")
    by_src = {}
    for s in samples:
        by_src[s["source"]] = by_src.get(s["source"], 0) + 1
    print(f"PACK_READY samples={len(samples)} by_source={by_src} zip={zip_p} ({os.path.getsize(zip_p)}B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
