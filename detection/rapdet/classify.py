"""Stage 2: FLD-ensemble detectors on matched cover/stego pairs.

    python -m rapdet.classify --config study.json [--feature dctr] [--splits 10]

For each setting (geometry, QF, payload) the analysis keeps only source images
for which the cover and every method's stego exist, so all methods are compared
on the same images. Each split puts half of the source images in training and
the other half in testing; a cover and its stegos are never on different sides.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
from pathlib import Path

import numpy as np
import pandas as pd
from sealwatch.ensemble_classifier import FldEnsembleTrainer
from sklearn.metrics import roc_auc_score, roc_curve

from .common import load_config, tagged, work_paths


def load_index(cfg) -> pd.DataFrame:
    P = work_paths(cfg)
    rows = []
    for mf in sorted(P["manifest"].glob("*.json")):
        if mf.name.endswith(".partial.json"):
            continue
        m = json.loads(mf.read_text())
        for r in m["records"]:
            r = dict(r)
            # Manifests written before the embedder's rejections were labelled
            # INFEASIBLE recorded them as ERROR; relabel those.
            if r.get("status") == "ERROR" and "no verified output was found" in str(r.get("error", "")):
                r["status"] = "INFEASIBLE"
            rows.append({"image": m["image"], "index": m["index"], **r})
    if not rows:
        raise SystemExit("no manifests found; run rapdet.pipeline first")
    return pd.DataFrame(rows)


def feasibility(idx: pd.DataFrame) -> pd.DataFrame:
    stego = idx[idx.method != "cover"]
    g = stego.groupby(["setting", "method"])
    out = g.agg(images=("image", "nunique"),
                ok=("status", lambda s: int((s == "OK").sum())),
                infeasible=("status", lambda s: int((s == "INFEASIBLE").sum())),
                errors=("status", lambda s: int((s == "ERROR").sum())),
                no_cover=("status", lambda s: int((s == "NO_COVER").sum())),
                bits_mean=("bits", "mean"),
                changes_mean=("changes", "mean"),
                seconds_mean=("seconds", "mean")).reset_index()
    out["ok_rate"] = out.ok / out.images
    return out


def _cover_key(setting: str) -> str:
    g, q, _ = setting.split("_", 2)
    return f"{g}_{q}__cover"


def _metrics(sc_cover, sc_stego, pred_cover, pred_stego) -> dict:
    y = np.r_[np.zeros(len(sc_cover)), np.ones(len(sc_stego))]
    s = np.r_[sc_cover, sc_stego]
    fpr, tpr, _ = roc_curve(y, s)
    pfa = float(np.mean(pred_cover > 0))
    pmd = float(np.mean(pred_stego < 0))
    ok = fpr <= 0.05
    return {
        "pe_vote": 0.5 * (pfa + pmd),
        "pe_min": float(np.min(0.5 * (fpr + 1 - tpr))),
        "auc": float(roc_auc_score(y, s)),
        "tpr_at_fpr05": float(tpr[ok].max()) if ok.any() else 0.0,
    }


def run_rjca(cfg, verbose=True) -> pd.DataFrame:
    """AUC of the per-component RJCA statistic (stego = positive), QF-100 pairs only.
    No training: the statistic is used directly, as in Butora & Fridrich."""
    P = work_paths(cfg)
    idx = load_index(cfg)
    fdir = P["features"] / "rjca"
    rows = []
    stego = idx[(idx.method != "cover") & (idx.status == "OK")]
    for (setting, m), sub in stego.groupby(["setting", "method"]):
        ck = _cover_key(setting)
        c_vals, s_vals = [], []
        for i in sub.image:
            f = fdir / f"{i}.npz"
            if not f.exists():
                continue
            with np.load(f) as z:
                if ck in z.files and f"{setting}__{m}" in z.files:
                    c_vals.append(z[ck])
                    s_vals.append(z[f"{setting}__{m}"])
        if len(c_vals) < min(10, cfg.get("min_images", 20)):
            continue
        C_, S_ = np.vstack(c_vals), np.vstack(s_vals)
        y = np.r_[np.zeros(len(C_)), np.ones(len(S_))]
        row = {"setting": setting, "method": m, "pairs": len(C_)}
        for j, ch in enumerate(("Y", "Cb", "Cr")):
            row[f"auc_{ch}"] = float(roc_auc_score(y, np.r_[C_[:, j], S_[:, j]]))
            row[f"cover_var_{ch}"] = float(C_[:, j].mean())
        rows.append(row)
        if verbose:
            print(f"RJCA {setting:22s} {m:14s} pairs={len(C_)} AUC Y/Cb/Cr = "
                  f"{row['auc_Y']:.3f}/{row['auc_Cb']:.3f}/{row['auc_Cr']:.3f}")
    # Cover plausibility at QF 100: ordinary libjpeg encoding vs RAP reference (no payload).
    groups: dict[str, list] = {}
    for f in sorted(fdir.glob("*.npz")) if fdir.exists() else []:
        if f.name.endswith(".partial.npz"):
            continue
        with np.load(f) as z:
            for k in z.files:
                if k.endswith("__libjpeg") and k.replace("__libjpeg", "__cover") in z.files:
                    groups.setdefault(k.replace("__libjpeg", ""), []).append(
                        (z[k], z[k.replace("__libjpeg", "__cover")]))
    for group, pairs in sorted(groups.items()):
        if len(pairs) < min(10, cfg.get("min_images", 20)):
            continue
        L_ = np.vstack([a for a, _ in pairs])
        R_ = np.vstack([b for _, b in pairs])
        y = np.r_[np.zeros(len(L_)), np.ones(len(R_))]
        row = {"setting": f"{group}_reference", "method": "libjpeg vs RAP reference",
               "pairs": len(L_)}
        for j, ch in enumerate(("Y", "Cb", "Cr")):
            row[f"auc_{ch}"] = float(roc_auc_score(y, np.r_[L_[:, j], R_[:, j]]))
            row[f"cover_var_{ch}"] = float(R_[:, j].mean())
            row[f"libjpeg_var_{ch}"] = float(L_[:, j].mean())
        rows.append(row)
        if verbose:
            print(f"RJCA {group}: libjpeg vs RAP reference, pairs={len(L_)} AUC Y/Cb/Cr = "
                  f"{row['auc_Y']:.3f}/{row['auc_Cb']:.3f}/{row['auc_Cr']:.3f}")
    out = pd.DataFrame(rows)
    out.to_csv(P["results"] / tagged("detection_rjca.csv"), index=False)
    return out


_SHARED = {}


def _train_one(task):
    """One (method, split) training; arrays come from the parent through fork."""
    m, r = task
    Xc, Xs = _SHARED["Xc"], _SHARED[m]
    n = Xc.shape[0]
    rng = np.random.default_rng(1000 + r)
    perm = rng.permutation(n)
    tr, te = perm[: n // 2], perm[n // 2:]
    opts = _SHARED.get("fld", {})
    clf, _ = FldEnsembleTrainer(Xc[tr], Xs[tr], seed=r, verbose=0,
                                L=opts.get("L", "automatic"),
                                d_sub=opts.get("d_sub", "automatic"),
                                max_num_base_learners=opts.get("max_base_learners", 500)).train()
    met = _metrics(clf.predict_confidence(Xc[te]), clf.predict_confidence(Xs[te]),
                   clf.predict(Xc[te]), clf.predict(Xs[te]))
    met.update(method=m, split=r, n_train=len(tr), n_test=len(te))
    return met


def run(cfg, feature: str, splits: int, settings=None, verbose=True, workers=1):
    if feature == "rjca":
        feas = feasibility(load_index(cfg))
        feas.to_csv(work_paths(cfg)["results"] / tagged("feasibility.csv"), index=False)
        return run_rjca(cfg, verbose), feas
    P = work_paths(cfg)
    idx = load_index(cfg)
    feas = feasibility(idx)
    feas.to_csv(P["results"] / tagged("feasibility.csv"), index=False)
    fdir = P["features"] / feature
    all_rows, split_rows = [], []
    stego = idx[idx.method != "cover"]
    for setting in sorted(stego.setting.unique()):
        if settings and setting not in settings:
            continue
        if setting.endswith("_reference"):
            continue            # cover-plausibility records (libjpeg): classified by run_reference
        sub = stego[stego.setting == setting]
        methods = sorted(sub.method.unique())
        ok = sub[sub.status == "OK"].groupby("image").method.apply(set)
        matched = sorted(i for i, ms in ok.items() if set(methods) <= ms)
        matched = [i for i in matched if (fdir / f"{i}.npz").exists()]
        if len(matched) < max(4, cfg.get("min_images", 20)):
            if verbose:
                print(f"{setting}: only {len(matched)} matched images, skipped")
            continue
        ck = _cover_key(setting)
        keys = [ck] + [f"{setting}__{m}" for m in methods]
        data = {k: [] for k in keys}
        keep = []
        for i in matched:
            with np.load(fdir / f"{i}.npz") as z:
                if not all(k in z.files for k in keys):
                    continue
                for k in keys:
                    data[k].append(z[k])
            keep.append(i)
        matched = keep
        if len(matched) < max(4, cfg.get("min_images", 20)):
            if verbose:
                print(f"{setting}: only {len(matched)} images with every feature, skipped")
            continue
        X = {k: np.nan_to_num(np.vstack(v).astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0)
             for k, v in data.items()}
        n = len(matched)
        _SHARED.clear()
        _SHARED["fld"] = cfg.get("fld", {})
        _SHARED["Xc"] = X[ck]
        for m in methods:
            _SHARED[m] = X[f"{setting}__{m}"]
        tasks = [(m, r) for m in methods for r in range(splits)]
        if workers > 1 and len(tasks) > 1:
            with mp.get_context("fork").Pool(workers) as pool:
                results = pool.map(_train_one, tasks)
        else:
            results = [_train_one(t) for t in tasks]
        for met in results:
            met.update(setting=setting, feature=feature)
        split_rows.extend(results)
        for m in methods:
            df = pd.DataFrame([r for r in results if r["method"] == m])
            row = {"setting": setting, "method": m, "feature": feature, "matched_images": n,
                   "splits": splits}
            for k in ("pe_vote", "pe_min", "auc", "tpr_at_fpr05"):
                row[f"{k}_mean"] = df[k].mean()
                row[f"{k}_sd"] = df[k].std(ddof=1) if len(df) > 1 else 0.0
            all_rows.append(row)
            if verbose:
                print(f"{setting:22s} {m:14s} n={n:5d}  P_E={row['pe_vote_mean']:.4f}"
                      f"±{row['pe_vote_sd']:.4f}  AUC={row['auc_mean']:.4f}", flush=True)
    out = pd.DataFrame(all_rows)
    out.to_csv(P["results"] / tagged(f"detection_{feature}.csv"), index=False)
    pd.DataFrame(split_rows).to_csv(P["results"] / tagged(f"detection_{feature}_splits.csv"), index=False)
    return out, feas


def run_reference(cfg, feature: str, splits: int, verbose=True, workers=1) -> pd.DataFrame:
    """Cover plausibility: can the detector tell RAP-UNIWARD's canonical reference JPEG
    (no payload) from an ordinary libjpeg encoding of the same PNG at the same QF and
    geometry? Negative class = libjpeg, positive class = RAP reference."""
    P = work_paths(cfg)
    fdir = P["features"] / feature
    groups: dict[str, list] = {}
    for f in sorted(fdir.glob("*.npz")):
        if f.name.endswith(".partial.npz"):
            continue
        with np.load(f) as z:
            for k in z.files:
                if k.endswith("__libjpeg") and k.replace("__libjpeg", "__cover") in z.files:
                    groups.setdefault(k.replace("__libjpeg", ""), []).append(f)
    rows, split_rows = [], []
    for group, files in sorted(groups.items()):
        if len(files) < max(4, cfg.get("min_images", 20)):
            if verbose:
                print(f"reference check {group}: only {len(files)} images, skipped")
            continue
        Xl, Xr = [], []
        for f in files:
            with np.load(f) as z:
                Xl.append(z[f"{group}__libjpeg"])
                Xr.append(z[f"{group}__cover"])
        _SHARED.clear()
        _SHARED["fld"] = cfg.get("fld", {})
        _SHARED["Xc"] = np.nan_to_num(np.vstack(Xl).astype(np.float64))
        _SHARED["rap_reference"] = np.nan_to_num(np.vstack(Xr).astype(np.float64))
        tasks = [("rap_reference", r) for r in range(splits)]
        if workers > 1:
            with mp.get_context("fork").Pool(workers) as pool:
                res = pool.map(_train_one, tasks)
        else:
            res = [_train_one(t) for t in tasks]
        df = pd.DataFrame(res)
        row = {"group": group, "comparison": "libjpeg vs RAP reference (no payload)",
               "feature": feature, "images": len(files), "splits": splits}
        for k in ("pe_vote", "pe_min", "auc", "tpr_at_fpr05"):
            row[f"{k}_mean"] = df[k].mean()
            row[f"{k}_sd"] = df[k].std(ddof=1) if len(df) > 1 else 0.0
        rows.append(row)
        for r in res:
            r.update(group=group, feature=feature)
        split_rows.extend(res)
        if verbose:
            print(f"reference check {group:16s} n={len(files):5d}  P_E={row['pe_vote_mean']:.4f}"
                  f"±{row['pe_vote_sd']:.4f}  AUC={row['auc_mean']:.4f}", flush=True)
    out = pd.DataFrame(rows)
    out.to_csv(P["results"] / tagged(f"reference_check_{feature}.csv"), index=False)
    pd.DataFrame(split_rows).to_csv(P["results"] / tagged(f"reference_check_{feature}_splits.csv"), index=False)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--feature", default=None, help="dctr, gfr or jrm (default: every configured one)")
    ap.add_argument("--splits", type=int, default=None)
    ap.add_argument("--setting", action="append", help="limit to one setting key (repeatable)")
    ap.add_argument("--workers", type=int, default=None,
                    help="parallel trainings (default: config 'workers'); each holds its own classifier")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    feats = [a.feature] if a.feature else cfg["features"]
    for f in feats:
        run(cfg, f, a.splits or cfg["splits"], settings=a.setting,
            workers=a.workers or cfg["workers"])
        if f != "rjca" and cfg.get("reference_check", True):
            run_reference(cfg, f, a.splits or cfg["splits"], workers=a.workers or cfg["workers"])


if __name__ == "__main__":
    main()
