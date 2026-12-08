"""Stage 3: Markdown summary of feasibility and detection results.

    python -m rapdet.report --config study.json
"""
from __future__ import annotations

import argparse

import pandas as pd

from .common import load_config, tagged, version_tag, work_paths

LABELS = {
    "rap": "RAP-UNIWARD",
    "juniward": "J-UNIWARD (Y+Cb+Cr)",
    "uerd": "UERD (Y+Cb+Cr)",
    "siuniward": "SI-UNIWARD (Y+Cb+Cr)",
    "juniward_band": "J-UNIWARD, RAP carrier band only",
}


def _md(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            cells.append(f"{v:.4f}" if isinstance(v, float) else str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    P = work_paths(cfg)
    out = [f"# RAP-UNIWARD detection study: results ({version_tag()})", ""]
    out += ["## Threat model", "",
            "The warden holds only the transmitted JPEG: no keys, no reference PNG and no "
            "reference JPEG of that image. It can read the frame header (chroma geometry, "
            "quantization tables) and, following Kerckhoffs' principle, knows the embedding "
            "algorithm and can make its own training covers and stegos from other images. "
            "Detectors are therefore trained and tested separately for each geometry, and test "
            "images never contribute to training.", ""]
    from .classify import load_index
    idx = load_index(cfg)
    if "header_geometry" in idx.columns:
        hg = idx[idx.header_geometry.notna()].copy()
        hg["expected"] = hg.setting.str.extract(r"^g(\d{3})_")[0]
        mism = hg[hg.header_geometry.astype(str) != hg.expected]
        tally = hg.groupby("header_geometry").size().to_dict()
        out += ["## Geometry read from each JPEG header", "",
                f"{len(hg)} files checked; {len(mism)} disagree with the requested geometry. "
                "Files per header geometry: "
                + ", ".join(f"{k}: {v}" for k, v in sorted(tally.items())) + ".", ""]
    try:
        feas = pd.read_csv(P["results"] / tagged("feasibility.csv"))
    except FileNotFoundError:
        raise SystemExit("no feasibility.csv yet: run rapdet.classify first")
    feas["method"] = feas.method.map(lambda m: LABELS.get(m, m))
    out += ["## Feasibility (stegos produced per setting and method)", "",
            "`g<geometry>_adaptive_op` is the thesis operating point: thesis messages, "
            "balance profile B, adaptive QF search; covers and baselines use the QF "
            "RAP-UNIWARD selected. `g<geometry>_q<QF>_op` uses the same messages at a fixed QF. "
            "`g<geometry>_q<QF>_r<X>` uses X bits per nonzero AC coefficient; for RAP-UNIWARD "
            "these runs use balance profile U (zero-count balance switched off), an ablation "
            "of the thesis configuration. Infeasible = the embedder found no verified output; "
            "no_cover = the cover could not be made, so no method ran.", "",
            _md(feas[["setting", "method", "images", "ok", "infeasible", "errors",
                      "ok_rate", "bits_mean", "changes_mean"]]), ""]
    for f in cfg["features"]:
        if f == "rjca":
            continue
        p = P["results"] / tagged(f"detection_{f}.csv")
        try:
            d = pd.read_csv(p)
        except (FileNotFoundError, pd.errors.EmptyDataError):
            out += [f"## Detection with {f.upper()}", "",
                    "No setting had at least 20 images with every method's stego.", ""]
            continue
        d["method"] = d.method.map(lambda m: LABELS.get(m, m))
        out += [f"## Detection with per-channel {f.upper()} + FLD ensemble", "",
                "P_E is the ensemble's error at its own decision threshold, averaged over "
                "random half/half splits by source image (mean ± SD). 0.5 = chance.", "",
                _md(d[["setting", "method", "matched_images", "pe_vote_mean", "pe_vote_sd",
                       "auc_mean", "tpr_at_fpr05_mean"]]), ""]
    for f in cfg["features"]:
        p = P["results"] / tagged(f"reference_check_{f}.csv")
        try:
            d = pd.read_csv(p)
        except (FileNotFoundError, pd.errors.EmptyDataError):
            continue
        out += [f"## Cover plausibility with {f.upper()}: RAP reference JPEG vs ordinary libjpeg JPEG",
                "", "Both files are made from the same PNG at the same QF and geometry; neither "
                "carries a payload. P_E near 0.5 means the reference construction itself is not "
                "detectable by this detector.", "",
                _md(d[["group", "images", "pe_vote_mean", "pe_vote_sd", "auc_mean"]]), ""]
    p = P["results"] / tagged("detection_rjca.csv")
    if "rjca" in cfg["features"] and p.exists() and p.stat().st_size > 1:
        d = pd.read_csv(p)
        d["method"] = d.method.map(lambda m: LABELS.get(m, m))
        out += ["## Reverse JPEG compatibility attack (QF 100 pairs)", "",
                "AUC of the per-component rounding-error variance, stego as positive. "
                "0.5 = chance.", "",
                _md(d[["setting", "method", "pairs", "auc_Y", "auc_Cb", "auc_Cr"]]), ""]
    path = P["results"] / tagged("REPORT.md")
    path.write_text("\n".join(out))
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
