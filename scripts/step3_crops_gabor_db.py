#!/usr/bin/env python3
"""
Step 3 Engine — 3-Tier Crop Extraction + Gabor Embedding + K-Means Clustering + SQLite Exemplar Retrieval
Pure NumPy + Pillow + sqlite3 (zero extra dependencies, runs fast on CPU-only PC).

Outputs (non-destructive, inside step3_out/):
  step3_out/crops/tier1_rows/        (sample saved row strips)
  step3_out/crops/tier2_words/       (word/cell crops)
  step3_out/crops/tier3_glyphs/      (tight digit/akshar candidates)
  step3_out/step3_crops.db           (SQLite: crops, embeddings, clusters, exemplars)
  step3_out/step3_summary.json       (counts, cluster stats, retrieval smoke test)
"""
import json
import sqlite3
import time
from pathlib import Path
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
CLEAN_COLOR = ROOT / "step2_clean" / "color"
CLEAN_TALATI = ROOT / "step2_clean" / "talati"
R3_CLEAN = ROOT / "colab_talati_round3_clean"
OUT_DIR = ROOT / "step3_out"
DB_PATH = OUT_DIR / "step3_crops.db"


def make_gabor_kernels(ksize: int = 9, sigma: float = 2.0, lambd: float = 4.0) -> list[np.ndarray]:
    """4-orientation Gabor filter bank (0, 45, 90, 135 deg) in pure NumPy."""
    half = ksize // 2
    y, x = np.mgrid[-half:half + 1, -half:half + 1].astype(np.float32)
    kernels = []
    for theta in (0.0, np.pi / 4, np.pi / 2, 3 * np.pi / 4):
        xr = x * np.cos(theta) + y * np.sin(theta)
        yr = -x * np.sin(theta) + y * np.cos(theta)
        g = np.exp(-(xr * xr + (0.5 * yr) ** 2) / (2 * sigma * sigma)) * np.cos(2 * np.pi * xr / lambd)
        g -= g.mean()
        norm = np.linalg.norm(g) + 1e-6
        kernels.append(g / norm)
    return kernels


GABOR_KERNELS = make_gabor_kernels()


def compute_embedding(gray_arr: np.ndarray) -> np.ndarray:
    """
    Fast 128-d descriptor:
      - 4x4 grid of 4-orientation Gabor energy (64 dims)
      - 8x8 normalized inverted ink density map (64 dims)
    L2-normalized for cosine similarity.
    """
    im = Image.fromarray(gray_arr).resize((32, 32), Image.Resampling.BILINEAR)
    arr = 1.0 - (np.array(im, dtype=np.float32) / 255.0)  # ink = 1.0

    # 8x8 ink density (64 dims)
    ink_feat = arr.reshape(8, 4, 8, 4).mean(axis=(1, 3)).flatten()

    # 4-orientation Gabor energy on 4x4 grid (64 dims) via FFT-free 9x9 sliding sum
    g_feats = []
    pad = 4
    ap = np.pad(arr, pad, mode="constant")
    for k in GABOR_KERNELS:
        resp = np.zeros_like(arr)
        for dy in range(9):
            for dx in range(9):
                w = float(k[dy, dx])
                if abs(w) > 1e-4:
                    resp += w * ap[dy:dy + 32, dx:dx + 32]
        energy = np.abs(resp).reshape(4, 8, 4, 8).mean(axis=(1, 3)).flatten()
        g_feats.append(energy)

    vec = np.concatenate([ink_feat] + g_feats).astype(np.float32)
    vec /= (np.linalg.norm(vec) + 1e-6)
    return vec


def _segments_1d(proj: np.ndarray, min_val: float, min_span: int, max_gap: int = 3) -> list[tuple[int, int]]:
    active = proj >= min_val
    n = len(active)
    segs = []
    i = 0
    while i < n:
        if not active[i]:
            i += 1
            continue
        start = i
        gap = 0
        while i < n:
            if active[i]:
                gap = 0
            else:
                gap += 1
                if gap > max_gap:
                    break
            i += 1
        end = i - gap
        if end - start >= min_span:
            segs.append((start, end))
    return segs


def extract_3tier_crops(bin_arr: np.ndarray, source_tag: str, max_words: int = 18, max_glyphs: int = 24):
    """
    Extract Tier-1 (row), Tier-2 (word/cell), Tier-3 (digit/akshar glyph) crops
    using horizontal & vertical ink projections.
    """
    ink = (bin_arr < 128).astype(np.float32)
    h, w = ink.shape
    row_proj = ink.sum(axis=1)
    rows = _segments_1d(row_proj, min_val=max(4.0, w * 0.008), min_span=12, max_gap=4)

    t1, t2, t3 = [], [], []
    for r_idx, (y0, y1) in enumerate(rows[:20]):
        rh = y1 - y0
        if rh > int(h * 0.35):
            continue
        row_strip = bin_arr[y0:y1, :]
        t1.append((f"{source_tag}_R{r_idx:02d}", (0, y0, w, y1), row_strip))

        # Tier-2: word/cell segments along row
        col_proj = ink[y0:y1, :].sum(axis=0)
        words = _segments_1d(col_proj, min_val=1.5, min_span=14, max_gap=10)
        for w_idx, (x0, x1) in enumerate(words):
            if len(t2) >= max_words:
                break
            ww = x1 - x0
            if ww < 14 or ww > int(w * 0.55):
                continue
            crop = bin_arr[y0:y1, x0:x1]
            if (crop < 128).mean() < 0.03:
                continue
            t2.append((f"{source_tag}_R{r_idx:02d}_W{w_idx:02d}", (x0, y0, x1, y1), crop))

            # Tier-3: tight glyph/digit candidates inside word
            if len(t3) < max_glyphs:
                g_proj = (crop < 128).astype(np.float32).sum(axis=0)
                glyphs = _segments_1d(g_proj, min_val=1.0, min_span=6, max_gap=2)
                for g_idx, (gx0, gx1) in enumerate(glyphs):
                    if len(t3) >= max_glyphs:
                        break
                    gw = gx1 - gx0
                    if 6 <= gw <= 48:
                        g_crop = crop[:, gx0:gx1]
                        if (g_crop < 128).mean() >= 0.06:
                            t3.append((f"{source_tag}_R{r_idx:02d}_W{w_idx:02d}_G{g_idx:02d}", (x0 + gx0, y0, x0 + gx1, y1), g_crop))
    return t1, t2, t3


def kmeans_cosine(X: np.ndarray, k: int = 20, iters: int = 20, seed: int = 42) -> np.ndarray:
    """Deterministic cosine k-means in pure NumPy."""
    n = X.shape[0]
    if n == 0:
        return np.array([], dtype=np.int32)
    k = min(k, n)
    rng = np.random.default_rng(seed)
    idx = rng.choice(n, size=k, replace=False)
    centroids = X[idx].copy()
    labels = np.zeros(n, dtype=np.int32)
    for _ in range(iters):
        sims = X @ centroids.T
        new_labels = sims.argmax(axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c in range(k):
            mask = labels == c
            if mask.any():
                m = X[mask].mean(axis=0)
                centroids[c] = m / (np.linalg.norm(m) + 1e-6)
    return labels


def init_db(conn: sqlite3.Connection):
    conn.executescript("""
        DROP TABLE IF EXISTS crops;
        DROP TABLE IF EXISTS exemplars;
        CREATE TABLE crops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            crop_id TEXT,
            tier TEXT,
            source_kind TEXT,
            source_file TEXT,
            bbox TEXT,
            width INTEGER,
            height INTEGER,
            ink_pct REAL,
            cluster_id INTEGER,
            embedding BLOB
        );
        CREATE TABLE exemplars (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file TEXT,
            label TEXT,
            era_year TEXT,
            embedding BLOB
        );
        CREATE INDEX idx_crops_tier ON crops(tier);
        CREATE INDEX idx_crops_cluster ON crops(cluster_id);
    """)


def query_exemplars(conn: sqlite3.Connection, emb: np.ndarray, top_k: int = 5) -> list[dict]:
    rows = conn.execute("SELECT file, label, era_year, embedding FROM exemplars").fetchall()
    scored = []
    for fname, lbl, era, blob in rows:
        vec = np.frombuffer(blob, dtype=np.float32)
        sim = float(np.dot(emb, vec))
        scored.append({"file": fname, "label": lbl[:60], "era_year": era, "cosine_sim": round(sim, 4)})
    scored.sort(key=lambda r: r["cosine_sim"], reverse=True)
    return scored[:top_k]


def main():
    t0 = time.time()
    for sub in ("tier1_rows", "tier2_words", "tier3_glyphs"):
        (OUT_DIR / "crops" / sub).mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)

    # 1. Extract 3-tier crops from ALL cleaned color + Talati scans
    crop_rows = []
    word_embs = []
    word_row_indices = []
    saved_counts = {"tier1_rows": 0, "tier2_words": 0, "tier3_glyphs": 0}
    MAX_SAVE_PER_TIER = 120  # Keep disk compact; ALL embeddings/metadata live in SQLite

    def process_dir(img_dir: Path, kind: str):
        files = sorted(img_dir.glob("*.png"))
        for idx, fp in enumerate(files, 1):
            arr = np.array(Image.open(fp).convert("L"))
            tag = f"{kind[:1]}{idx:03d}"
            t1, t2, t3 = extract_3tier_crops(arr, tag)
            for tier_name, sub_dir, items in (
                ("tier1_row", "tier1_rows", t1),
                ("tier2_word", "tier2_words", t2),
                ("tier3_glyph", "tier3_glyphs", t3),
            ):
                for cid, bbox, crop_arr in items:
                    emb = compute_embedding(crop_arr)
                    ink_pct = round(100.0 * float((crop_arr < 128).mean()), 2)
                    row_idx = len(crop_rows)
                    crop_rows.append([
                        cid, tier_name, kind, fp.name, json.dumps(bbox),
                        int(crop_arr.shape[1]), int(crop_arr.shape[0]), ink_pct,
                        -1, emb.tobytes(),
                    ])
                    if tier_name == "tier2_word":
                        word_embs.append(emb)
                        word_row_indices.append(row_idx)
                    if saved_counts[sub_dir] < MAX_SAVE_PER_TIER:
                        Image.fromarray(crop_arr).save(OUT_DIR / "crops" / sub_dir / f"{cid}.png")
                        saved_counts[sub_dir] += 1

    process_dir(CLEAN_COLOR, "color")
    process_dir(CLEAN_TALATI, "talati")

    # 2. Unsupervised cosine K-Means clustering on Tier-2 word/cell crops
    n_clusters = 24
    labels = kmeans_cosine(np.vstack(word_embs), k=n_clusters) if word_embs else np.array([])
    for row_idx, cid in zip(word_row_indices, labels):
        crop_rows[row_idx][8] = int(cid)

    conn.executemany(
        "INSERT INTO crops (crop_id, tier, source_kind, source_file, bbox, width, height, ink_pct, cluster_id, embedding) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        crop_rows,
    )

    # 3. Index 72 clean labeled Round-3 exemplars
    r3_jsonl = R3_CLEAN / "talati_round3_samples.jsonl"
    ex_count = 0
    if r3_jsonl.exists():
        for line in r3_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            ip = R3_CLEAN / rec["image"]
            if not ip.exists():
                continue
            arr = np.array(Image.open(ip).convert("L"))
            emb = compute_embedding(arr)
            conn.execute(
                "INSERT INTO exemplars (file, label, era_year, embedding) VALUES (?,?,?,?)",
                (Path(rec["image"]).name, str(rec.get("text", "")), str(rec.get("era_year", "")), emb.tobytes()),
            )
            ex_count += 1

    conn.commit()

    # 4. Retrieval smoke test (leave-one-out check on 1st exemplar)
    smoke = []
    if ex_count > 0:
        first_file, first_lbl, first_era, first_blob = conn.execute(
            "SELECT file, label, era_year, embedding FROM exemplars LIMIT 1"
        ).fetchone()
        emb0 = np.frombuffer(first_blob, dtype=np.float32)
        smoke = query_exemplars(conn, emb0, top_k=3)

    counts = dict(conn.execute("SELECT tier, COUNT(*) FROM crops GROUP BY tier").fetchall())
    cluster_sizes = dict(conn.execute("SELECT cluster_id, COUNT(*) FROM crops WHERE cluster_id >= 0 GROUP BY cluster_id").fetchall())
    conn.close()

    summary = {
        "total_crops": len(crop_rows),
        "tier_counts": counts,
        "saved_preview_pngs": saved_counts,
        "clusters_k": n_clusters,
        "non_empty_clusters": len(cluster_sizes),
        "exemplars_indexed": ex_count,
        "db_path": str(DB_PATH),
        "db_bytes": DB_PATH.stat().st_size,
        "elapsed_s": round(time.time() - t0, 1),
        "retrieval_smoke_top3": smoke,
    }
    (OUT_DIR / "step3_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
