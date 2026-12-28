#!/usr/bin/env python3
"""
Kaggle T4 Headless Training Runner â€” Track A of the fixed automation plan.
Full pipeline with ZERO browser / ZERO user intervention:
  1. prepare : upload training pack zip as PRIVATE Kaggle dataset
  2. push    : push LoRA training notebook as PRIVATE kernel with GPU enabled
  3. status  : poll kernel run status
  4. pull    : download LoRA weights + outputs to lab folder
  5. run-all : prepare -> push -> poll -> pull

Privacy: dataset + kernel are ALWAYS private (personal land-revenue data).
Rule compliance: xformers version is NEVER pinned; load_in_4bit + fp16 used.
"""
import argparse
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK_ZIP = ROOT / "colab_talati_lora_clean" / "colab_talati_training_pack_clean.zip"
DATASET_SLUG = "talati-training-pack"
KERNEL_SLUG = "talati-4-bit-gujarati-lora-t4"
KERNEL_WORKDIR = ROOT / "colab_talati_lora_clean" / "kaggle_kernel"
OUTPUT_DIR = ROOT / "colab_talati_lora_clean" / "kaggle_output"

from kaggle.api.kaggle_api_extended import KaggleApi  # noqa: E402


def get_api():
    api = KaggleApi()
    api.authenticate()
    with open(Path.home() / ".kaggle" / "kaggle.json", encoding="utf-8") as f:
        username = json.load(f)["username"]  # username only, never print the key
    return api, username


def build_notebook() -> str:
    """Kaggle-adapted notebook: no google.colab imports, no xformers pin,
    data read from /kaggle/input, single visible GPU for unsloth stability."""
    cells = [
        {
            "cell_type": "markdown",
            "metadata": {},
            "source": [
                "# Ujalvav-Savani Talati 4-bit LoRA â€” Kaggle T4 Headless Edition\n",
                "Auto-pushed by kaggle_t4_runner.py. Data comes from the attached private dataset (no upload UI)."
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                "# Cell 1: single-GPU pin (Kaggle may give 2xT4; unsloth 4bit is single-GPU here)\n",
                "import os\n",
                "os.environ['CUDA_VISIBLE_DEVICES'] = '0'\n",
                "!nvidia-smi\n",
                "!pip install -q --no-deps bitsandbytes accelerate peft trl triton cut_cross_entropy unsloth_zoo\n",
                "!pip install -q sentencepiece protobuf \"datasets>=4.7.0\" \"torchao>=0.13.0\" huggingface_hub hf_transfer\n",
                "!pip install -q --no-deps unsloth\n"
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                "# Cell 2: load training pack from attached Kaggle dataset (extracted files OR zip)\n",
                "import os, json, glob, random, zipfile, shutil\n",
                "\n",
                "INPUT_ROOT = '/kaggle/input'\n",
                "jsonl_path = None\n",
                "pack_zip = None\n",
                "for root, _, files in os.walk(INPUT_ROOT):\n",
                "    for fn in files:\n",
                "        if fn == 'talati_train_samples.jsonl':\n",
                "            jsonl_path = os.path.join(root, fn)\n",
                "        if fn.endswith('.zip'):\n",
                "            pack_zip = os.path.join(root, fn)\n",
                "if jsonl_path:\n",
                "    src_dir = os.path.dirname(jsonl_path)\n",
                "    print('Found extracted pack at:', src_dir)\n",
                "    for item in os.listdir(src_dir):\n",
                "        s = os.path.join(src_dir, item)\n",
                "        d = os.path.join('.', item)\n",
                "        if os.path.isdir(s):\n",
                "            if not os.path.exists(d):\n",
                "                shutil.copytree(s, d)\n",
                "        elif not os.path.exists(d):\n",
                "            shutil.copy2(s, d)\n",
                "elif pack_zip:\n",
                "    print('Found zip pack:', pack_zip)\n",
                "    with zipfile.ZipFile(pack_zip) as z:\n",
                "        z.extractall('.')\n",
                "else:\n",
                "    raise AssertionError('training pack not found in /kaggle/input')\n",
                "\n",
                "!git clone --depth 1 https://github.com/MKPTechnicals/Gujarati-Handwritten-Characters-Dataset.git guj_char_ds || true\n",
                "\n",
                "train_records = [json.loads(l) for l in open('talati_train_samples.jsonl', encoding='utf-8') if l.strip()]\n",
                "print('Verified Talati corpus samples:', len(train_records))\n",
                "\n",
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
                "all_samples = train_records * 4 + char_samples\n",
                "random.shuffle(all_samples)\n",
                "print('Total combined training samples:', len(all_samples))\n"
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                "# Cell 3: Qwen2.5-VL-7B 4-bit + Vision/Text LoRA training (same recipe as Colab T4)\n",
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
                "    processing_class=tokenizer,\n",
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
                "        output_dir='talati_qwen25vl_4bit_lora',\n",
                "        remove_unused_columns=False,\n",
                "        dataset_text_field='',\n",
                "        dataset_kwargs={'skip_prepare_dataset': True},\n",
                "        max_length=1024,\n",
                "        report_to='none',\n",
                "    ),\n",
                ")\n",
                "trainer.train()\n",
                "model.save_pretrained('talati_qwen25vl_4bit_lora')\n",
                "tokenizer.save_pretrained('talati_qwen25vl_4bit_lora')\n",
                "print('SAVED YEAR-WISE TALATI 4-BIT LORA!')\n"
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                "# Cell 4: package LoRA + inference outputs for kaggle kernels output download\n",
                "import glob, json, zipfile, os\n",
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
                "with zipfile.ZipFile('/kaggle/working/talati_lora_and_outputs.zip', 'w') as z:\n",
                "    for f in glob.glob('talati_qwen25vl_4bit_lora/**/*', recursive=True):\n",
                "        if os.path.isfile(f):\n",
                "            z.write(f)\n",
                "print('PACKAGED talati_lora_and_outputs.zip in /kaggle/working')\n"
            ],
        },
    ]
    nb = {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python", "version": "3.11"}}, "nbformat": 4, "nbformat_minor": 5}
    return json.dumps(nb, ensure_ascii=False, indent=1)


def prepare(api, username):
    if not PACK_ZIP.exists():
        print(f"[ERROR] pack missing: {PACK_ZIP}")
        return False
    work = ROOT / "scratch" / "dataset_upload"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    with zipfile.ZipFile(PACK_ZIP) as z:
        z.extractall(work)
    meta = {"title": "Talati Training Pack", "id": f"{username}/{DATASET_SLUG}", "licenses": [{"name": "CC0-1.0"}]}
    (work / "dataset-metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    print(f"[OK] uploading dataset {username}/{DATASET_SLUG} ({len(list(work.rglob('*')))} items)")
    try:
        api.dataset_create_new(folder=str(work), dir_mode="zip", convert_to_csv=False)
        print("[OK] dataset created")
    except Exception as e:
        msg = str(e)
        if "already exists" in msg or "409" in msg or "Duplicate" in msg:
            print("[OK] dataset already exists â€” pushing new version")
            api.dataset_create_version(folder=str(work), version_notes="auto re-push by kaggle_t4_runner", convert_to_csv=False, dir_mode="zip", delete_old_versions=False)
            print("[OK] dataset version created")
        else:
            raise
    return True


def push(api, username):
    work = KERNEL_WORKDIR
    work.mkdir(parents=True, exist_ok=True)
    (work / "talati_lora_kaggle.ipynb").write_text(build_notebook(), encoding="utf-8")
    meta = {
        "id": f"{username}/{KERNEL_SLUG}",
        "title": "Talati 4-bit Gujarati LoRA T4",
        "code_file": "talati_lora_kaggle.ipynb",
        "language": "python",
        "kernel_type": "notebook",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "dataset_sources": [f"{username}/{DATASET_SLUG}"],
        "competition_sources": [],
        "kernel_sources": [],
    }
    (work / "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[OK] pushing private GPU kernel {username}/{KERNEL_SLUG}")
    api.kernels_push(folder=str(work))
    print("[OK] kernel pushed â€” training queued on T4")
    return True


def status(api, username):
    slug = f"{username}/{KERNEL_SLUG}"
    try:
        st = api.kernels_status(slug)
        print(str(st)[:800])
        return st
    except Exception as e:
        print("[status]", type(e).__name__, str(e)[:200])
        return None


def poll(api, username, timeout_min=300, interval_s=120):
    slug = f"{username}/{KERNEL_SLUG}"
    t0 = time.time()
    while time.time() - t0 < timeout_min * 60:
        try:
            st = api.kernels_status(slug)
            s = str(st)
            print(f"[{int(time.time()-t0)}s] {s[:160]}", flush=True)
            low = s.lower()
            if '"status": "complete"' in low or "complete" in low and "error" not in low:
                if "complete" in low:
                    print("[DONE] kernel finished")
                    return True
            if "error" in low or "failed" in low:
                print("[FAIL] kernel errored â€” check logs on Kaggle")
                return False
        except Exception as e:
            print("[poll]", type(e).__name__, str(e)[:120], flush=True)
        time.sleep(interval_s)
    print("[TIMEOUT]")
    return False


def pull(api, username):
    slug = f"{username}/{KERNEL_SLUG}"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[OK] pulling outputs to {OUTPUT_DIR}")
    api.kernels_output(slug, path=str(OUTPUT_DIR))
    for p in OUTPUT_DIR.rglob("*"):
        if p.is_file():
            print("  -", p.name, f"{p.stat().st_size:,} B")
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "push", "status", "poll", "pull", "run-all"])
    ap.add_argument("--timeout-min", type=int, default=300)
    args = ap.parse_args()
    api, username = get_api()
    print(f"[OK] Kaggle auth OK as: {username}")
    ok = True
    if args.cmd in ("prepare", "run-all"):
        ok = prepare(api, username)
    if ok and args.cmd in ("push", "run-all"):
        ok = push(api, username)
    if ok and args.cmd == "status":
        status(api, username)
    if ok and args.cmd == "poll":
        ok = poll(api, username, timeout_min=args.timeout_min)
    if ok and args.cmd in ("pull", "run-all"):
        pull(api, username)
    sys.exit(0 if ok else 1)
