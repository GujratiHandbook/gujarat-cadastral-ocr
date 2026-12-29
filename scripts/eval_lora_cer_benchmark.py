#!/usr/bin/env python3
"""
Red Quality Gate — Apples-to-Apples LoRA / OCR CER Benchmark Harness

Test Suite (ZERO-leak blind set):
  - 31 unseen clean unmarked Step-3 human-verified crops (never seen by R1/R2 or Loop A!)
  - 3 legacy GOLD_ANCHORS (Varsai col4, 1971 61-3 p1 header 12, 1971 61-3 p2 row 10)
  Total: 34 verified crops

Subcommands / Flags:
  --build-pack             Build eval_gate/eval_gate_pack.zip + eval_gate/eval_gate_kaggle.py
  --run-gemini-flash-lite  Score Gemini Flash-Lite (key 2 fallback benchmark) on the 34 blind crops
  --score <preds.jsonl>    Score any predictions JSONL (fields: id, pred, method) -> MD + JSON report
"""
import argparse
import base64
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROUND5_JSONL = ROOT / "colab_round5_gold" / "round5_train_samples.jsonl"
ROUND5_IMG = ROOT / "colab_round5_gold"
GATE_DIR = ROOT / "eval_gate"
GATE_IMG = GATE_DIR / "images"
GATE_JSONL = GATE_DIR / "eval_gate_manifest.jsonl"
GATE_ZIP = GATE_DIR / "eval_gate_pack.zip"
GATE_KAGGLE_PY = GATE_DIR / "eval_gate_kaggle.py"
REPORT_MD = ROOT / "reports" / "QUALITY_GATE_REPORT.md"
RESULTS_JSON = ROOT / "benchmarks" / "quality_gate_results.json"

GUJ_DIGITS = "૦૧૨૩૪૫૬૭૮૯"
DIG_MAP = str.maketrans(GUJ_DIGITS, "0123456789")

LEGACY_ANCHORS = [
    {
        "id": "anc_varsai_col4_1971",
        "src": "colab_talati_lora/train_images/varsai_crop_col4_officer.jpg",
        "unit_type": "લાઈન (Line)",
        "prompt": "Era/Year: 1971. Transcribe the handwritten Gujarati revenue cell accurately:",
        "gold": "મંજુર | ઉમરાળા | ૨૨|૭|૭૧",
    },
    {
        "id": "anc_1971_61p3_header_12",
        "src": "writer_datasets/1971/savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Bhikha_Ramji_Monghi_Thakashi_Survey_No_61-3-p1/words/w_015.jpg",
        "unit_type": "ગુજરાતી અંક (Guj Digit)",
        "prompt": "Read the handwritten Gujarati digit(s) accurately:",
        "gold": "૧૨",
    },
    {
        "id": "anc_1971_61p3_p2_row10",
        "src": "vision_packets/savani-raw-docs-Digital_Scan_7-12_and_Doc_from_Anyror-1971_-_Ramji_Nagji_Monghi_Thakashi_Survey_No_61-3-p2/sc_lite/rows_right_zoom.jpg",
        "unit_type": "લાઈન (Line)",
        "prompt": "Era/Year: 1971. Transcribe the Gujarati crop and area digits accurately:",
        "gold": "સીંગ | ૦-૫૮-૬૮",
    },
]


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        return levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + (0 if ca == cb else 1)))
        prev = curr
    return prev[-1]


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("|", " ").strip())


def digit_str(s: str) -> str:
    return "".join(ch for ch in (s or "").translate(DIG_MAP) if ch.isdigit())


def score_pair(gold: str, pred: str) -> dict:
    g, p = norm_text(gold), norm_text(pred)
    cer = levenshtein(g, p) / max(1, len(g))
    gw, pw = g.split(), p.split()
    wer = (sum(1 for a, b in zip(gw, pw) if a != b) + abs(len(gw) - len(pw))) / max(1, len(gw))
    gd, pd = digit_str(g), digit_str(p)
    dig_ok = (gd == pd) if gd else None
    dig_dist = levenshtein(gd, pd) if gd else 0
    return {
        "cer": cer,
        "wer": wer,
        "char_err": levenshtein(g, p),
        "char_len": max(1, len(g)),
        "word_err": sum(1 for a, b in zip(gw, pw) if a != b) + abs(len(gw) - len(pw)),
        "word_len": max(1, len(gw)),
        "dig_len": len(gd),
        "dig_err": min(dig_dist, len(gd)) if gd else 0,
        "dig_exact": dig_ok,
        "exact": g == p,
    }


def load_env_key(name: str) -> str:
    env_p = ROOT / ".env"
    if not env_p.exists():
        return ""
    for line in env_p.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith(f"{name}="):
            return s.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def build_pack() -> list[dict]:
    GATE_DIR.mkdir(parents=True, exist_ok=True)
    if GATE_IMG.exists():
        shutil.rmtree(GATE_IMG)
    GATE_IMG.mkdir(parents=True, exist_ok=True)

    manifest = []
    # 1. 31 unseen clean unmarked Step-3 human-verified crops
    r5_rows = [json.loads(l) for l in ROUND5_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in r5_rows:
        if r.get("source") != "loop_b_step3_clean_unmarked":
            continue
        src = ROUND5_IMG / r["image"]
        if not src.exists():
            continue
        dst = GATE_IMG / f"{r['row_id']}.jpg"
        shutil.copy2(src, dst)
        manifest.append({
            "id": f"s3_{r['row_id']}",
            "bucket": "unseen_step3",
            "unit_type": r.get("unit_type", "unknown"),
            "image": f"images/{dst.name}",
            "prompt": r["prompt"],
            "gold": r["text"],
        })

    # 2. 3 legacy GOLD_ANCHORS
    for anc in LEGACY_ANCHORS:
        src = ROOT / anc["src"]
        if not src.exists():
            continue
        dst = GATE_IMG / f"{anc['id']}.jpg"
        shutil.copy2(src, dst)
        manifest.append({
            "id": anc["id"],
            "bucket": "legacy_anchor",
            "unit_type": anc["unit_type"],
            "image": f"images/{dst.name}",
            "prompt": anc["prompt"],
            "gold": anc["gold"],
        })

    with GATE_JSONL.open("w", encoding="utf-8") as f:
        for m in manifest:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")

    with zipfile.ZipFile(GATE_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(GATE_JSONL, GATE_JSONL.name)
        for p in sorted(GATE_IMG.glob("*.jpg")):
            z.write(p, f"images/{p.name}")

    # Write clean 2-minute Kaggle T4 eval script (scores R1/R2 and Loop A back-to-back)
    eval_py = '''#!/usr/bin/env python3
"""Run on Kaggle T4 (2-3 min): scores R1/R2 LoRA vs Loop A LoRA vs base on eval_gate_pack.zip."""
import json, os, time, zipfile
from pathlib import Path
from PIL import Image

os.environ["CUDA_VISIBLE_DEVICES"] = "0"

def find_file(name):
    cands = [Path(name)]
    ki = Path("/kaggle/input")
    if ki.exists():
        cands.extend(sorted(ki.rglob(name)))
    for c in cands:
        if c.exists():
            return c
    raise FileNotFoundError(name)

def run_adapter(model, tokenizer, items, label, out_path):
    from unsloth import FastVisionModel
    FastVisionModel.for_inference(model)
    with open(out_path, "a", encoding="utf-8") as f:
        for it in items:
            img = Image.open(it["img_path"]).convert("RGB")
            msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": it["prompt"]}]}]
            inp_txt = tokenizer.apply_chat_template(msgs, add_generation_prompt=True)
            inputs = tokenizer(img, inp_txt, add_special_tokens=False, return_tensors="pt").to("cuda")
            t0 = time.time()
            out = model.generate(**inputs, max_new_tokens=64, use_cache=True, do_sample=False)
            dt = round(time.time() - t0, 2)
            gen = out[0][inputs["input_ids"].shape[1]:]
            pred = tokenizer.decode(gen, skip_special_tokens=True).strip()
            f.write(json.dumps({"id": it["id"], "method": label, "pred": pred, "latency_s": dt}, ensure_ascii=False) + "\\n")
            print(f"[{label}] {it['id']}: {pred!r} (gold={it['gold']!r}) [{dt}s]", flush=True)

def main():
    from unsloth import FastVisionModel
    zpath = find_file("eval_gate_pack.zip")
    work = Path("/tmp/eval_gate")
    work.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(work)
    items = [json.loads(l) for l in (work / "eval_gate_manifest.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for it in items:
        it["img_path"] = str(work / it["image"])

    out_path = "eval_gate_lora_preds.jsonl"
    Path(out_path).write_text("", encoding="utf-8")

    # 1. Loop A LoRA
    for label, hint in [("lora_loop_a", "talati_qwen25vl_4bit_lora_loop_a"), ("lora_r1_r2", "talati_qwen25vl_4bit_lora")]:
        try:
            zp = find_file(f"{hint}.zip")
            adir = Path(f"/tmp/{label}")
            adir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zp) as z:
                z.extractall(adir)
            cfg = next(adir.rglob("adapter_config.json")).parent
            model, tok = FastVisionModel.from_pretrained(str(cfg), load_in_4bit=True)
            run_adapter(model, tok, items, label, out_path)
            del model
        except FileNotFoundError:
            print(f"[SKIP] {label}: zip not attached", flush=True)
    print(f"DONE_EVAL_GATE: {out_path}", flush=True)

if __name__ == "__main__":
    main()
'''
    GATE_KAGGLE_PY.write_text(eval_py, encoding="utf-8")

    dig_total = sum(len(digit_str(m["gold"])) for m in manifest)
    print(json.dumps({
        "manifest_count": len(manifest),
        "unseen_step3": sum(1 for m in manifest if m["bucket"] == "unseen_step3"),
        "legacy_anchors": sum(1 for m in manifest if m["bucket"] == "legacy_anchor"),
        "total_gold_digits": dig_total,
        "zip_path": str(GATE_ZIP),
        "zip_bytes": GATE_ZIP.stat().st_size,
        "kaggle_eval_py": str(GATE_KAGGLE_PY),
    }, indent=2, ensure_ascii=False))
    return manifest


def run_gemini_flash_lite(manifest: list[dict], out_path: Path, model_name: str = "gemini-2.5-flash-lite") -> None:
    key = load_env_key("GEMINI_API_KEY_2")
    if not key:
        raise RuntimeError("GEMINI_API_KEY_2 missing in .env")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={key}"
    preds = []
    for i, it in enumerate(manifest, 1):
        img_p = GATE_DIR / it["image"]
        b64 = base64.b64encode(img_p.read_bytes()).decode("ascii")
        prompt = f"{it['prompt']} Reply ONLY with the exact transcribed text/digits, no explanation."
        payload = {
            "contents": [{"parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
            ]}],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 64},
        }
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST"
        )
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            dt = round(time.time() - t0, 2)
            preds.append({"id": it["id"], "method": f"gemini:{model_name}", "pred": txt, "latency_s": dt})
            print(f"[{i:2d}/{len(manifest)}] {it['id']:25s} pred={txt!r:28s} gold={it['gold']!r} [{dt}s]")
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")[:120]
            print(f"[{i:2d}/{len(manifest)}] {it['id']:25s} HTTP {e.code}: {err_body}")
            preds.append({"id": it["id"], "method": f"gemini:{model_name}", "pred": "", "error": f"HTTP {e.code}"})
            if e.code in (404, 429, 401, 403):
                print("[STOP] Dead resource / model / quota hit — stopping immediately (zero retry loop).")
                break
        except Exception as e:
            print(f"[{i:2d}/{len(manifest)}] {it['id']:25s} ERR: {e}")
            preds.append({"id": it["id"], "method": f"gemini:{model_name}", "pred": "", "error": str(e)[:120]})
        time.sleep(0.35)

    with out_path.open("w", encoding="utf-8") as f:
        for p in preds:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    print(f"[OK] Wrote {len(preds)} predictions -> {out_path}")


def score_predictions(pred_files: list[Path]):
    manifest = [json.loads(l) for l in GATE_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_id = {m["id"]: m for m in manifest}

    grouped: dict[str, list[dict]] = defaultdict(list)
    for pf in pred_files:
        for line in pf.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec["id"] not in by_id or "error" in rec:
                continue
            m = by_id[rec["id"]]
            sc = score_pair(m["gold"], rec.get("pred", ""))
            grouped[rec["method"]].append({**rec, "bucket": m["bucket"], "unit_type": m["unit_type"], "gold": m["gold"], **sc})

    summary = {}
    md_lines = [
        "# Quality Gate CER Benchmark Report",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M IST')}",
        f"Manifest: `{len(manifest)}` crops (`31` unseen Step-3 + `{len(manifest)-31}` legacy anchors)",
        "",
        "## Summary by Method",
        "| Method | N | Micro CER% | Micro WER% | Digit Acc% | Exact% | Avg Latency |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for method, items in sorted(grouped.items()):
        ce = sum(x["char_err"] for x in items)
        cl = sum(x["char_len"] for x in items)
        we = sum(x["word_err"] for x in items)
        wl = sum(x["word_len"] for x in items)
        de = sum(x["dig_err"] for x in items)
        dl = sum(x["dig_len"] for x in items)
        ex = sum(1 for x in items if x["exact"])
        lats = [x["latency_s"] for x in items if isinstance(x.get("latency_s"), (int, float))]
        lat_s = f"{sum(lats)/len(lats):.2f}s" if lats else "—"
        cer_pct = round(100 * ce / max(1, cl), 1)
        wer_pct = round(100 * we / max(1, wl), 1)
        dig_pct = round(100 * (1 - de / max(1, dl)), 1) if dl else None
        ex_pct = round(100 * ex / max(1, len(items)), 1)
        summary[method] = {
            "n": len(items),
            "cer_pct": cer_pct,
            "wer_pct": wer_pct,
            "digit_acc_pct": dig_pct,
            "exact_pct": ex_pct,
            "avg_latency_s": round(sum(lats) / len(lats), 2) if lats else None,
        }
        md_lines.append(f"| `{method}` | {len(items)} | **{cer_pct}%** | {wer_pct}% | {dig_pct}% | {ex_pct}% | {lat_s} |")

    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    RESULTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_JSON.write_text(json.dumps({"summary": summary, "details": dict(grouped)}, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n".join(md_lines))


def main():
    ap = argparse.ArgumentParser(description="Red Quality Gate CER Benchmark Harness")
    ap.add_argument("--build-pack", action="store_true")
    ap.add_argument("--run-gemini-flash-lite", action="store_true")
    ap.add_argument("--model", default="gemini-2.5-flash-lite")
    ap.add_argument("--score", nargs="*", help="One or more prediction JSONL files to score")
    args = ap.parse_args()

    if args.build_pack or not GATE_JSONL.exists():
        manifest = build_pack()
    else:
        manifest = [json.loads(l) for l in GATE_JSONL.read_text(encoding="utf-8").splitlines() if l.strip()]

    if args.run_gemini_flash_lite:
        out_p = GATE_DIR / "preds_gemini_flash_lite.jsonl"
        run_gemini_flash_lite(manifest, out_p, model_name=args.model)
        score_predictions([out_p])
    elif args.score:
        score_predictions([Path(p) for p in args.score])


if __name__ == "__main__":
    main()
