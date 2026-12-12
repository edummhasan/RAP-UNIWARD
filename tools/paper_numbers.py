#!/usr/bin/env python3
"""Paper numbers from the deposited selected audit (01_SELECTED_AUDIT.csv).

Reproduces the journal-paper tables from the one-row-per-condition audit
(3,550 images x 15 messages x 7 geometries = 372,750 rows), with uncertainty
clustered by source image as recommended for the paper:

  overall.csv             verified / failed / rate, and the rate without message 004
  qf_distribution.csv     first-passing QF of verified outputs (failures listed separately)
  geometry_summary.csv    per geometry: rate (95 % source-cluster bootstrap CI), mean PSNR
                          against the reference JPEG and against the PNG, mean changes
  paired_geometry.csv     all 21 geometry pairs on matched image-message pairs:
                          both/only-A/only-B/neither, completion difference (pp) with 95 %
                          and Bonferroni-adjusted (21 comparisons) cluster-bootstrap CIs,
                          PSNR differences among pairs verified under both geometries
  message_summary.csv     per message: bytes, verified rate
  image_failures.csv      images with at least one failed condition
  SUMMARY.md              the headline numbers in one page

The deposited selected audit holds one terminal record per condition (the attempt selected
by the evaluation). A new run's ledger (results/v<VERSION>/audit_final_qf.csv) appends a
row each time a condition is repeated; pass --dedupe latest (or earliest) for it. The
historical earliest-attempt counts are in dataset/reports/superseded_outcomes.csv.

    pip install pandas numpy
    python3 tools/paper_numbers.py --audit dataset/runtime-log-data/01_SELECTED_AUDIT.csv \
        --out results/paper_numbers [--bootstrap 5000] [--seed 20261208]
    python3 tools/paper_numbers.py --audit results/v1.1.0.0/audit_final_qf.csv --dedupe latest \
        --out results/v1.1.0.0/paper_numbers
"""
from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

GEOMETRIES = ["4:4:4", "4:2:2", "4:2:0", "4:4:0", "4:1:1", "4:4:1", "4:1:0"]


# audit column -> (name here, numeric type or None for text). Read with pandas only: no duckdb,
# whose wheels need AVX/AVX2 and stop with "Illegal instruction" on CPUs (or VM CPU models) without.
COLUMNS = {"image_id_text": ("image", None), "message_id_text": ("message", None),
           "sampling_geometry": ("geometry", None), "status": ("status", None),
           "terminal_qf": ("qf", "Int32"), "reference_stego_psnr": ("ref_psnr", "float64"),
           "png_stego_psnr": ("png_psnr", "float64"),
           "terminal_qf_stc_total_changed_elements": ("changes", "Int64"),
           "input_message_bytes": ("message_bytes", "Int64"), "completed_utc": ("completed_utc", None)}


def load(audit: Path, dedupe: str | None) -> pd.DataFrame:
    header = pd.read_csv(audit, nrows=0).columns
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise SystemExit(f"{audit}: columns missing: {', '.join(missing)}")
    d = pd.read_csv(audit, usecols=list(COLUMNS), dtype=str, keep_default_na=False, na_values=[""],
                    engine="c", low_memory=False)
    d = d[list(COLUMNS)].rename(columns={k: v[0] for k, v in COLUMNS.items()})
    for name, kind in COLUMNS.values():
        if kind:          # like SQL try_cast: anything that is not a number becomes missing
            num = pd.to_numeric(d[name].str.strip(), errors="coerce")
            if kind.startswith("Int"):
                num = num.where(num == num.round())
            d[name] = num.astype(kind)
    d["ok"] = (d.status == "VERIFIED_SUCCESS").astype(np.int8)
    key = ["image", "message", "geometry"]
    dup = int(d.duplicated(key).sum())
    if dup:
        if dedupe is None:
            raise SystemExit(f"{dup} repeated (image, message, geometry) rows. This is a raw ledger "
                             "(results/v<VERSION>/audit_final_qf.csv appends repeats): choose "
                             "--dedupe latest or --dedupe earliest.")
        d = d.sort_values("completed_utc", kind="stable")
        d = d.drop_duplicates(key, keep="last" if dedupe == "latest" else "first")
        print(f"dropped {dup} repeated rows, keeping the {dedupe} record per condition")
    return d


def boot_weights(n_clusters: int, B: int, seed: int) -> np.ndarray:
    """B x n matrix of cluster multiplicities (resampling source images with replacement)."""
    rng = np.random.default_rng(seed)
    return rng.multinomial(n_clusters, np.full(n_clusters, 1.0 / n_clusters), size=B).astype(np.float32)


def ratio_ci(num: np.ndarray, den: np.ndarray, W: np.ndarray, alphas=(0.05,)):
    bn = W @ num.astype(np.float32)
    bd = W @ den.astype(np.float32)
    with np.errstate(invalid="ignore", divide="ignore"):
        est = num.sum() / den.sum()
        b = bn / bd
    b = b[np.isfinite(b)]
    out = [est]
    for a in alphas:
        if b.size == 0:          # no observations (e.g. no pair verified under both geometries)
            out += [float("nan"), float("nan")]
        else:
            out += [float(np.quantile(b, a / 2)), float(np.quantile(b, 1 - a / 2))]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audit", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path("results/paper_numbers"))
    ap.add_argument("--bootstrap", type=int, default=5000, help="cluster-bootstrap replicates")
    ap.add_argument("--seed", type=int, default=20261208)
    ap.add_argument("--dedupe", choices=["latest", "earliest"], default=None,
                    help="for a raw ledger with repeated conditions: keep the latest or earliest record")
    ap.add_argument("--exclude-message", action="append", default=[],
                    help="message id to drop from every table (repeatable), e.g. 004")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    d = load(a.audit, a.dedupe)
    if a.exclude_message:
        d = d[~d.message.isin(a.exclude_message)]
    images = np.array(sorted(d.image.unique()))
    img_index = {k: i for i, k in enumerate(images)}
    d["img"] = d.image.map(img_index)
    N = len(images)
    W = boot_weights(N, a.bootstrap, a.seed)
    # A run may cover only some geometries (e.g. GEOMETRIES=420,444): tabulate those present.
    present = [g for g in GEOMETRIES if g in set(d.geometry)]
    n_pairs = len(present) * (len(present) - 1) // 2
    alpha_bonf = 0.05 / max(n_pairs, 1)

    # ---- overall ------------------------------------------------------------------
    total, ver = len(d), int(d.ok.sum())
    no004 = d[d.message != "004"]
    overall = pd.DataFrame([{
        "conditions": total, "verified": ver, "no_output": total - ver, "rate": ver / total,
        "images": N, "messages": d.message.nunique(), "geometries": d.geometry.nunique(),
        "conditions_without_004": len(no004), "verified_without_004": int(no004.ok.sum()),
        "rate_without_004": no004.ok.mean(),
        "mean_ref_psnr_verified": d.loc[d.ok == 1, "ref_psnr"].mean(),
        "mean_png_psnr_verified": d.loc[d.ok == 1, "png_psnr"].mean(),
        "min_changes_verified": d.loc[d.ok == 1, "changes"].min(),
    }])
    overall.to_csv(a.out / "overall.csv", index=False)

    # ---- QF distribution ----------------------------------------------------------------
    qf = d[d.ok == 1].groupby("qf").size().rename("verified").reset_index()
    qf["share_of_verified"] = qf.verified / ver
    qf.to_csv(a.out / "qf_distribution.csv", index=False)

    # ---- per geometry -------------------------------------------------------------
    rows = []
    for g in present:
        s = d[d.geometry == g]
        per = s.groupby("img").agg(ok=("ok", "sum"), n=("ok", "size")).reindex(range(N), fill_value=0)
        est, lo, hi = ratio_ci(per.ok.values, per.n.values, W)
        v = s[s.ok == 1]
        rows.append({"geometry": g, "conditions": len(s), "verified": int(s.ok.sum()),
                     "rate": est, "rate_ci95_lo": lo, "rate_ci95_hi": hi,
                     "mean_ref_psnr": v.ref_psnr.mean(), "mean_png_psnr": v.png_psnr.mean(),
                     "mean_changes": v.changes.mean(), "median_qf": v.qf.median(),
                     "qf_99_100": int((v.qf >= 99).sum())})
    pd.DataFrame(rows).to_csv(a.out / "geometry_summary.csv", index=False)

    # ---- all geometry pairs, matched on image and message -----------------------------
    wide_ok = d.pivot_table(index=["img", "message"], columns="geometry", values="ok")
    # pivot_table drops all-missing rows; align the PSNR tables to the outcome table.
    wide_ref = d.pivot_table(index=["img", "message"], columns="geometry",
                             values="ref_psnr").reindex(wide_ok.index)
    wide_png = d.pivot_table(index=["img", "message"], columns="geometry",
                             values="png_psnr").reindex(wide_ok.index)
    img_of = wide_ok.index.get_level_values("img").to_numpy()
    prow = []
    for ga, gb in itertools.combinations(present, 2):
        A, B_ = wide_ok[ga].to_numpy(), wide_ok[gb].to_numpy()
        m = ~(np.isnan(A) | np.isnan(B_))
        A, B_, im = A[m].astype(int), B_[m].astype(int), img_of[m]
        diff = np.bincount(im, weights=A - B_, minlength=N)
        cnt = np.bincount(im, minlength=N).astype(float)
        est, lo, hi, blo, bhi = ratio_ci(diff, cnt, W, alphas=(0.05, alpha_bonf))
        both = (A == 1) & (B_ == 1)
        r = {"geometry_a": ga, "geometry_b": gb, "pairs": int(m.sum()),
             "both": int(both.sum()), "only_a": int(((A == 1) & (B_ == 0)).sum()),
             "only_b": int(((A == 0) & (B_ == 1)).sum()), "neither": int(((A == 0) & (B_ == 0)).sum()),
             "completion_diff_pp": 100 * est, "ci95_lo_pp": 100 * lo, "ci95_hi_pp": 100 * hi,
             "bonferroni_ci_lo_pp": 100 * blo, "bonferroni_ci_hi_pp": 100 * bhi}
        for name, wide in (("ref", wide_ref), ("png", wide_png)):
            pa, pb = wide[ga].to_numpy()[m], wide[gb].to_numpy()[m]
            ok2 = both & np.isfinite(pa) & np.isfinite(pb)
            dn = np.bincount(im[ok2], weights=(pa - pb)[ok2], minlength=N)
            dc = np.bincount(im[ok2], minlength=N).astype(float)
            e2, l2, h2 = ratio_ci(dn, dc, W)
            r.update({f"psnr_{name}_diff_db": e2, f"psnr_{name}_ci95_lo": l2, f"psnr_{name}_ci95_hi": h2})
        prow.append(r)
    paired = pd.DataFrame(prow, columns=["geometry_a", "geometry_b"] if not prow else None)
    paired.to_csv(a.out / "paired_geometry.csv", index=False)

    # ---- messages and images ------------------------------------------------------------
    msg = d.groupby("message").agg(bytes=("message_bytes", "first"), conditions=("ok", "size"),
                                   verified=("ok", "sum")).reset_index()
    msg["rate"] = msg.verified / msg.conditions
    msg.to_csv(a.out / "message_summary.csv", index=False)
    per_img = d.groupby("image").agg(conditions=("ok", "size"), verified=("ok", "sum")).reset_index()
    per_img["failed"] = per_img.conditions - per_img.verified
    fails = per_img[per_img.failed > 0].sort_values("failed", ascending=False)
    fails.to_csv(a.out / "image_failures.csv", index=False)

    # ---- one-page summary -----------------------------------------------------------------
    o = overall.iloc[0]
    q75 = int(qf.loc[qf.qf == 75, "verified"].sum())
    p440 = paired[(paired.geometry_a == "4:4:4") & (paired.geometry_b == "4:4:0")]
    lines = [
        "# Paper numbers from the selected audit", "",
        f"- Conditions: {total:,}; verified: {ver:,} ({100 * o.rate:.4f} %); no output: {total - ver:,}.",
        f"- First passing QF 75: {q75:,} of {ver:,} verified ({100 * q75 / max(ver, 1):.4f} %).",
        f"- Without message 004: {int(o.verified_without_004):,} of {int(o.conditions_without_004):,} "
        f"({100 * o.rate_without_004:.4f} %).",
        f"- Mean PSNR of verified outputs: {o.mean_ref_psnr_verified:.2f} dB against the reference JPEG, "
        f"{o.mean_png_psnr_verified:.2f} dB against the PNG.",
        f"- Images with at least one failed condition: {len(fails):,} of {N:,}; "
        f"with no verified output: {int((per_img.verified == 0).sum())}.",
        f"- Geometries: {', '.join(present)}; messages: {', '.join(sorted(d.message.unique()))}.",
        f"- Cluster bootstrap: {a.bootstrap:,} resamples of the {N:,} source images, seed {a.seed}; "
        f"Bonferroni level {alpha_bonf:.5f} for {n_pairs} pairs.",
    ]
    if len(p440):
        r = p440.iloc[0]
        lines.append(
            f"- 4:4:4 vs 4:4:0 on {int(r.pairs):,} pairs: completion difference "
            f"{r.completion_diff_pp:+.4f} pp for 4:4:4 (95 % CI {r.ci95_lo_pp:+.4f} to {r.ci95_hi_pp:+.4f}); "
            f"PSNR vs own reference {r.psnr_ref_diff_db:+.4f} dB for 4:4:4.")
    (a.out / "SUMMARY.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
