#!/usr/bin/env python3
"""
Kaggle Smart Controller (Track A — Default GPU Runner)
Built from verified 360-degree audit of the Kaggle Notebook Editor (/edit) and kagglesdk.

Subcommands:
  doctor         Check auth, live GPU quota, remote kernel metadata, session status & dataset files
  build          Build clean .ipynb with metadata.kaggle + TRL 1.20 pin + recursive data finder
  push           Push kernel (--quick-save avoids batch queue; --kernel-only skips dataset upload)
  status         Check session status + quota delta + output file list + log tail
  pull           Download entire kernel output as ONE zip (avoids per-file 429) & verify CRC
  start-session  Request an interactive/draft GPU session via ApiCreateKernelSessionRequest
  help-ui        Print compact Kaggle Notebook Editor (/edit) map for project operations

Safety:
  - Always private (is_private=True) for personal land-revenue data
  - Never prints API key/token values from kaggle.json
  - Never pins xformers; pins trl>=0.18.2,!=0.19.0,<=1.20.0 for unsloth-zoo compatibility
"""
import argparse
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOOP_A = ROOT / "colab_loop_a_gold"
DS_DIR = ROOT / "kaggle_loop_a_ds"
KN_DIR = ROOT / "kaggle_loop_a_kernel"

OWNER = "humanbeingind"
DS_SLUG = f"{OWNER}/talati-loop-a-gold-pack"
KN_SLUG_NAME = "talati-loop-a-gold-t4"
KN_SLUG = f"{OWNER}/{KN_SLUG_NAME}"
PINNED_TRL = "trl>=0.18.2,!=0.19.0,<=1.20.0"


def get_clients():
    from kaggle.api.kaggle_api_extended import KaggleApi
    api = KaggleApi()
    api.authenticate()
    client = api.build_kaggle_client()
    return api, client, client.kernels.kernels_api_client


def build_artifacts(docker_pinning: str = "original"):
    """Build local dataset dir and Editor-compatible notebook with metadata.kaggle."""
    if DS_DIR.exists():
        shutil.rmtree(DS_DIR)
    if KN_DIR.exists():
        shutil.rmtree(KN_DIR)
    DS_DIR.mkdir(parents=True)
    KN_DIR.mkdir(parents=True)

    shutil.copy2(LOOP_A / "loop_a_train_samples.jsonl", DS_DIR / "loop_a_train_samples.jsonl")
    shutil.copy2(LOOP_A / "loop_a_gold_pack.zip", DS_DIR / "loop_a_gold_pack.zip")
    (DS_DIR / "dataset-metadata.json").write_text(json.dumps({
        "title": "Talati Loop A Gold Pack",
        "id": DS_SLUG,
        "licenses": [{"name": "other"}],
    }, indent=2), encoding="utf-8")

    trainer_src = (LOOP_A / "loop_a_train_kaggle.py").read_text(encoding="utf-8")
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
                "dockerImageVersionType": docker_pinning,
            },
        },
        "cells": [
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": (
                    "# Cell 1: Single-GPU pin + TRL 1.20-safe Unsloth install (NO xformers pin!)\n"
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
        "docker_image_pinning_type": docker_pinning,
        "dataset_sources": [DS_SLUG],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }, indent=2), encoding="utf-8")
    print(f"[OK] Built {nb_path.name} ({nb_path.stat().st_size:,} B) | trl={PINNED_TRL} | pin={docker_pinning}")
    return nb_path


def _to_seconds(val) -> float:
    if val is None:
        return 0.0
    if hasattr(val, "total_seconds"):
        return float(val.total_seconds())
    s = str(val).strip()
    if s.endswith("s"):
        return float(s[:-1] or 0)
    if ":" in s:
        parts = s.split(":")
        return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
    return float(s or 0)


def cmd_doctor(args):
    from kagglesdk.kernels.types.kernels_api_service import (
        ApiGetAcceleratorQuotaStatisticsRequest,
        ApiGetKernelRequest,
        ApiGetKernelSessionStatusRequest,
    )
    api, _, kc = get_clients()
    print("=== KAGGLE DOCTOR ===")
    # 1. Quota
    q = kc.get_accelerator_quota_statistics(ApiGetAcceleratorQuotaStatisticsRequest())
    gq = q.gpu_quota
    used_s = _to_seconds(getattr(gq, "time_used", None))
    tot_s = _to_seconds(getattr(gq, "total_time_allowed", None))
    res_s = _to_seconds(getattr(gq, "time_reserved", None))
    print(f"QUOTA: used={used_s/3600:.2f}h ({used_s:.0f}s) | reserved={res_s:.0f}s | left={(tot_s-used_s)/3600:.2f}h | refresh={q.quota_refresh_time}")
    print("  NOTE: Interactive Draft Sessions bill directly into timeUsed (timeReserved stays 0s).")

    # 2. Remote kernel metadata + source sanity
    rk = ApiGetKernelRequest()
    rk.user_name, rk.kernel_slug = OWNER, KN_SLUG_NAME
    k = kc.get_kernel(rk)
    m = k.metadata
    src = getattr(k.blob, "source", "") or ""
    print(f"KERNEL: {m.ref} v{m.current_version_number} | type={m.kernel_type} | gpu={m.enable_gpu} | net={m.enable_internet} | shape={m.machine_shape} | ds={m.dataset_data_sources}")
    print(f"SOURCE_CHECKS: len={len(src)} | has_rglob={'rglob' in src} | has_trl_pin={'<=1.20.0' in src} | has_cuda_pin={'CUDA_VISIBLE_DEVICES' in src}")

    # 3. Session status
    rs = ApiGetKernelSessionStatusRequest()
    rs.user_name, rs.kernel_slug = OWNER, KN_SLUG_NAME
    print("SESSION_STATUS:", str(kc.get_kernel_session_status(rs)))

    # 4. Dataset readiness + local cross-check
    print("DATASET_STATUS:", api.dataset_status(DS_SLUG))
    local_rows = [json.loads(l) for l in (LOOP_A / "loop_a_train_samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    seen, tok = set(), None
    while True:
        res = api.dataset_list_files(DS_SLUG, page_token=tok, page_size=100)
        for f in res.files:
            seen.add(f.name)
        tok = getattr(res, "next_page_token", None)
        if not tok:
            break
    missing = [r["image"] for r in local_rows if f"loop_a_gold_pack/{r['image']}" not in seen]
    print(f"DATASET_FILES: remote={len(seen)} | local_rows={len(local_rows)} | missing={len(missing)}")


def cmd_build(args):
    build_artifacts(docker_pinning=args.docker_pin)


def cmd_push(args):
    from kagglesdk.kernels.types.kernels_api_service import ApiGetKernelRequest
    build_artifacts(docker_pinning=args.docker_pin)
    api, _, kc = get_clients()
    if not args.kernel_only:
        try:
            resp = api.dataset_create_new(str(DS_DIR), public=False, quiet=False)
            print("[OK] dataset_create_new:", str(resp)[:200])
        except Exception as e:
            print(f"[INFO] dataset exists ({str(e)[:120]}), creating new version...")
            resp = api.dataset_create_version(str(DS_DIR), "Loop A clean gold pack", quiet=False)
            print("[OK] dataset_create_version:", str(resp)[:200])

    kresp = api.kernels_push(
        str(KN_DIR),
        timeout=args.timeout,
        acc="NvidiaTeslaT4",
        no_run=args.quick_save,
    )
    print("[OK] kernels_push:", str(kresp)[:260])

    # Round-trip verification against remote Kaggle server
    rk = ApiGetKernelRequest()
    rk.user_name, rk.kernel_slug = OWNER, KN_SLUG_NAME
    k = kc.get_kernel(rk)
    src = getattr(k.blob, "source", "") or ""
    print(f"[VERIFY] v{k.metadata.current_version_number} | gpu={k.metadata.enable_gpu} | shape={k.metadata.machine_shape} | has_rglob={'rglob' in src} | has_trl_pin={'<=1.20.0' in src}")
    print("[STATUS]", str(api.kernels_status(KN_SLUG)))


def cmd_status(args):
    from kagglesdk.kernels.types.kernels_api_service import (
        ApiGetAcceleratorQuotaStatisticsRequest,
        ApiListKernelSessionOutputRequest,
    )
    api, _, kc = get_clients()
    st = str(api.kernels_status(KN_SLUG))
    print("STATUS:", st)
    q = kc.get_accelerator_quota_statistics(ApiGetAcceleratorQuotaStatisticsRequest())
    print("GPU_QUOTA:", str(q.gpu_quota))
    req = ApiListKernelSessionOutputRequest()
    req.user_name, req.kernel_slug = OWNER, KN_SLUG_NAME
    out = kc.list_kernel_session_output(req)
    files = getattr(out, "files", []) or []
    log = getattr(out, "log", "") or ""
    print(f"OUT_FILES: {len(files)}", [getattr(f, "file_name", str(f)) for f in files[:15]])
    print(f"LOG_LEN: {len(log)}")
    if log and args.tail > 0:
        print("--- LOG TAIL ---")
        print(log[-args.tail:])


def cmd_pull(args):
    from kagglesdk.kernels.types.kernels_api_service import ApiDownloadKernelOutputZipRequest
    _, _, kc = get_clients()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    req = ApiDownloadKernelOutputZipRequest()
    req.user_name, req.kernel_slug = OWNER, KN_SLUG_NAME
    resp = kc.download_kernel_output_zip(req)
    zpath = out_dir / f"{KN_SLUG_NAME}_output.zip"
    if hasattr(resp, "content"):
        zpath.write_bytes(resp.content)
    elif hasattr(resp, "read"):
        zpath.write_bytes(resp.read())
    else:
        raise RuntimeError(f"Unexpected zip response type: {type(resp)}")
    with zipfile.ZipFile(zpath) as z:
        bad = z.testzip()
        names = z.namelist()
    print(f"[OK] Saved {zpath} ({zpath.stat().st_size:,} B) | entries={len(names)} | bad_crc={bad}")
    for n in names[:20]:
        print(" ", n)


def cmd_start_session(args):
    from kagglesdk.kernels.types.kernels_api_service import ApiCreateKernelSessionRequest
    _, _, kc = get_clients()
    req = ApiCreateKernelSessionRequest()
    req.slug = KN_SLUG
    req.kernel_type = "notebook"
    req.language = "python"
    req.enable_internet = True
    req.machine_shape = "NvidiaTeslaT4"
    resp = kc.create_kernel_session(req)
    print("[SESSION]", str(resp)[:400])


def cmd_help_ui(_args):
    print(
        "Kaggle Editor (/edit) Quick Map:\n"
        "  Top-right: Draft Session (green=running, 12h max) | Meters: HDD/CPU/RAM/GPU0/GPU1 | Stop / Factory reset / More (View Session Metrics)\n"
        "  Right sidebar -> Input: + Add Input / Upload / DATASETS (note: Kaggle auto-nests zips!)\n"
        "  Right sidebar -> Output: /kaggle/working (19.5 GiB limit; never clone 6,843 files here -> use /tmp/)\n"
        "  Right sidebar -> Session options: Accelerator (None | GPU T4 x2 | TPU v5e-8), Persistence, Environment (Pin vs Latest), Internet\n"
        "  Bottom-left -> View Active Events: real running interactive sessions (Version History 'Starting...' can be stale!)\n"
        "  Bottom bar -> Open console (terminal) / Open command palette\n"
        "  Save Version -> Quick Save (instant, no queue) vs Save & Run All (batch queue; can cancel with exit 137)"
    )


def main():
    p = argparse.ArgumentParser(description="Smart Kaggle T4 Controller (Track A)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor")
    pb = sub.add_parser("build")
    pb.add_argument("--docker-pin", default="original", choices=["original", "latest"])

    pp = sub.add_parser("push")
    pp.add_argument("--kernel-only", action="store_true")
    pp.add_argument("--quick-save", action="store_true", help="Save version without running batch queue")
    pp.add_argument("--timeout", default="3600")
    pp.add_argument("--docker-pin", default="original", choices=["original", "latest"])

    ps = sub.add_parser("status")
    ps.add_argument("--tail", type=int, default=2000)

    pl = sub.add_parser("pull")
    pl.add_argument("--out-dir", default=str(LOOP_A / "kaggle_output"))

    sub.add_parser("start-session")
    sub.add_parser("help-ui")

    args = p.parse_args()
    {
        "doctor": cmd_doctor,
        "build": cmd_build,
        "push": cmd_push,
        "status": cmd_status,
        "pull": cmd_pull,
        "start-session": cmd_start_session,
        "help-ui": cmd_help_ui,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
