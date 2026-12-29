#!/usr/bin/env python3
"""
Red Quality Gate — 111-Crop 3-Bucket Head-to-Head Eval (Kaggle T4)
Compares:
  1. lora_loop_a  (new Loop A clean gold LoRA)
  2. lora_r1_r2   (old R1/R2 baseline LoRA)

Buckets reported separately (ZERO cheating):
  - unseen_step3       (31 crops — TRUE blind exam!)
  - loop_a_seen_check  (77 crops — Loop A training-set sanity check)
  - legacy_anchor      (3 crops  — continuity with older benchmarks)
"""
import json
import os
import re
import time
import zipfile
from collections import defaultdict
from pathlib import Path
from PIL import Image

os.environ["CUDA_VISIBLE_DEVICES"] = "0"
GUJ_DIG = str.maketrans("૦૧૨૩૪૫૬૭૮૯", "0123456789")


def find_file(name: str) -> Path:
    ki = Path("/kaggle/input")
    cands = [Path(name)]
    if ki.exists():
        cands.extend(sorted(ki.rglob(name)))
    for c in cands:
        if c.exists():
            return c
    raise FileNotFoundError(name)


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


def digs(s: str) -> str:
    return "".join(ch for ch in (s or "").translate(GUJ_DIG) if ch.isdigit())


def summarize(preds: list[dict], by_id: dict):
    grp = defaultdict(list)
    for p in preds:
        m = by_id[p["id"]]
        g_raw, pr_raw = norm(m["gold"]), norm(p["pred"])
        g_n, pr_n = g_raw.translate(GUJ_DIG), pr_raw.translate(GUJ_DIG)
        gd, pd = digs(g_raw), digs(pr_raw)
        grp[(p["method"], m["bucket"])].append({
            "ce": lev(g_raw, pr_raw), "cl": max(1, len(g_raw)),
            "ce_n": lev(g_n, pr_n), "cl_n": max(1, len(g_n)),
            "de": min(lev(gd, pd), len(gd)) if gd else 0, "dl": len(gd),
            "exact": g_raw == pr_raw, "lat": p["latency_s"],
        })
    print("\n=== QUALITY GATE SUMMARY (111 CROPS, 3 BUCKETS) ===", flush=True)
    print(f"{'METHOD':14s} | {'BUCKET':18s} | {'N':>3s} | {'RAW_CER':>7s} | {'NORM_CER':>8s} | {'DIG_ACC':>7s} | {'EXACT':>6s} | {'LAT':>5s}", flush=True)
    print("-" * 88, flush=True)
    summary = {}
    for (meth, bkt), xs in sorted(grp.items()):
        ce, cl = sum(x["ce"] for x in xs), sum(x["cl"] for x in xs)
        cen, cln = sum(x["ce_n"] for x in xs), sum(x["cl_n"] for x in xs)
        de, dl = sum(x["de"] for x in xs), sum(x["dl"] for x in xs)
        ex = sum(1 for x in xs if x["exact"])
        lat = sum(x["lat"] for x in xs) / max(1, len(xs))
        row = {
            "n": len(xs),
            "raw_cer_pct": round(100 * ce / max(1, cl), 1),
            "norm_cer_pct": round(100 * cen / max(1, cln), 1),
            "dig_acc_pct": round(100 * (1 - de / max(1, dl)), 1) if dl else None,
            "exact_pct": round(100 * ex / max(1, len(xs)), 1),
            "avg_lat_s": round(lat, 2),
        }
        summary[f"{meth}::{bkt}"] = row
        print(f"{meth:14s} | {bkt:18s} | {row['n']:3d} | {row['raw_cer_pct']:6.1f}% | {row['norm_cer_pct']:7.1f}% | {str(row['dig_acc_pct']):>6s}% | {row['exact_pct']:5.1f}% | {row['avg_lat_s']:4.2f}s", flush=True)
    Path("eval_gate_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")


def find_eval_work_dir() -> Path:
    ki = Path("/kaggle/input")
    cands = [Path(".")]
    if ki.exists():
        cands.extend(p.parent for p in sorted(ki.rglob("eval_gate_full_manifest.jsonl")))
    for c in cands:
        if (c / "eval_gate_full_manifest.jsonl").exists() and (c / "images").is_dir():
            print("USING_EXTRACTED_EVAL:", c, flush=True)
            return c
    zp = find_file("eval_gate_full_pack.zip")
    work = Path("/tmp/eval_gate_full")
    work.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zp) as z:
        z.extractall(work)
    return work


def find_adapter_dir(label: str, zip_name: str) -> Path:
    ki = Path("/kaggle/input")
    stem = zip_name.replace(".zip", "")
    # 1. Check auto-extracted folder first
    if ki.exists():
        for cfg in sorted(ki.rglob("adapter_config.json")):
            if stem in str(cfg):
                return cfg.parent
    # 2. Fall back to zip
    zp = find_file(zip_name)
    adir = Path(f"/tmp/{label}")
    adir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zp) as z:
        z.extractall(adir)
    return next(adir.rglob("adapter_config.json")).parent


def run_adapter(label: str, zip_name: str, items: list[dict], out_path: Path, preds_all: list[dict]):
    import gc, torch
    from unsloth import FastVisionModel

    cfg = find_adapter_dir(label, zip_name)
    print(f"\n>>> Loading {label} from {cfg} ...", flush=True)
    model, tok = FastVisionModel.from_pretrained(str(cfg), load_in_4bit=True)
    FastVisionModel.for_inference(model)

    with out_path.open("a", encoding="utf-8") as f:
        for i, it in enumerate(items, 1):
            img = Image.open(it["img_path"]).convert("RGB")
            msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": it["prompt"]}]}]
            inp_txt = tok.apply_chat_template(msgs, add_generation_prompt=True)
            inputs = tok(img, inp_txt, add_special_tokens=False, return_tensors="pt").to("cuda")
            t0 = time.time()
            with torch.inference_mode():
                out = model.generate(**inputs, max_new_tokens=64, use_cache=True, do_sample=False)
            dt = round(time.time() - t0, 2)
            gen = out[0][inputs["input_ids"].shape[1]:]
            pred = tok.decode(gen, skip_special_tokens=True).strip()
            rec = {"id": it["id"], "method": label, "bucket": it["bucket"], "pred": pred, "latency_s": dt}
            preds_all.append(rec)
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if i % 20 == 0 or it["bucket"] != "loop_a_seen_check":
                if i % 10 == 0 or it["bucket"] == "legacy_anchor":
                    print(f"  [{label} {i:3d}/{len(items)}] {it['id']}: {pred[:40]!r} [{dt}s]", flush=True)
    del model, tok
    gc.collect()
    torch.cuda.empty_cache()


def main():
    work = find_eval_work_dir()
    items = [json.loads(l) for l in (work / "eval_gate_full_manifest.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for it in items:
        it["img_path"] = str(work / it["image"])
    by_id = {it["id"]: it for it in items}
    print(f"LOADED_EVAL_GATE: {len(items)} crops", flush=True)

    out_path = Path("eval_gate_full_preds.jsonl")
    out_path.write_text("", encoding="utf-8")
    preds_all = []

    run_adapter("lora_loop_a", "lora_loop_a_slim.zip", items, out_path, preds_all)
    run_adapter("lora_r1_r2", "lora_r1_r2_slim.zip", items, out_path, preds_all)
    summarize(preds_all, by_id)
    print("DONE_EVAL_GATE_FULL: eval_gate_full_preds.jsonl + eval_gate_summary.json", flush=True)


if __name__ == "__main__":
    main()
