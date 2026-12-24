"""Per-set detection for the thesis outputs.

A *set* is one {image, message, geometry}: one embedding with its reference (cover) JPEG and its
stego JPEG. In per-set mode (scripts/lot.sh, PER_SET=true) each set is finished on its own:

1. ``process_set`` (called by tools/verify_extraction.py right after the set's independent
   extraction passed): recreates the set's reference JPEG with ``run.sh export-reference`` at the
   set's QF and geometry, checks that it is the stego's cover (same layout and quantization, luma
   untouched, chroma changes only), reads the frame-header geometry, extracts per-component DCTR
   features of both JPEGs (stored as float16), and leaves the two JPEGs to be deleted.
2. ``classify`` (lot.sh stage ``classify``, once all sets are done): per geometry, FLD-ensemble
   detectors on the matched cover/stego feature pairs, trained and tested on image-grouped 50/50
   splits (a source image is never in training and test at once). It reports P_E, AUC and the
   detection rate at 5 % false alarms, and gives every set its own out-of-fold result: in how many
   of the splits that tested its image the detector flagged its stego.

    python -m rapdet.perset classify --lot results/message_lot_1 [--splits 10] [--workers 8]

A detector cannot be trained or judged on one set alone: it needs many cover/stego pairs. The
per-set part is what can be done with one set's two JPEGs before they are deleted.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from collections import defaultdict
from multiprocessing import get_context
from pathlib import Path

import numpy as np

from . import features, jpegtools

VERSION_FILE = Path(__file__).resolve().parents[2] / "VERSION"


def _geom_code(label: str) -> str:            # "4:2:0" -> "420"
    return label.replace(":", "")


def _save_atomic(target: Path, vector) -> None:
    """Write a feature vector through a temporary file unique to this call, then rename it.

    The checkers are threads of one process, and two sets of the same image, geometry and QF share
    one cover vector: a name made from the process id alone let two threads write and rename the same
    temporary file, and the second rename failed ("No such file or directory"). Both threads compute
    the same vector, so whichever rename lands last is right.
    """
    tmp = target.with_name(f"{target.stem}.{os.getpid()}.{uuid.uuid4().hex}.tmp.npy")
    try:
        np.save(tmp, np.asarray(vector).astype(np.float16))
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _run(cmd: list, env: dict, timeout: int):
    try:
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        return -9, f"timeout after {timeout} s"


def _bigger_heap(env: dict):
    """As tools/verify_extraction.py: 4 x the -Xmx of JAVA_OPTS, at least 8g, at most 32g."""
    import re
    opts = env.get("JAVA_OPTS", "")
    found = re.findall(r"-Xmx(\d+)([gGmMkK]?)", opts)
    cur = 2048
    if found:
        n, unit = int(found[-1][0]), found[-1][1].lower()
        cur = {"g": n * 1024, "m": n, "k": max(1, n // 1024)}.get(unit, max(1, n // (1024 * 1024)))
    new = min(max(cur * 4, 8192), 32768)
    if new <= cur:
        return None
    label = f"-Xmx{new // 1024}g"
    return {**env, "JAVA_OPTS": (re.sub(r"-Xmx\S+", "", opts) + " " + label).strip()}, label


def process_set(row: dict, png: str, feature_dir: Path, env: dict, run_sh: Path, timeout: int = 3600) -> dict:
    """Reference export, cover check and features for one set whose extraction passed."""
    t0 = time.monotonic()
    qf, g = int(row["terminal_qf"]), _geom_code(row["sampling_geometry"])
    stego = Path(row["output_path"])
    out = {"reference_qf": qf}
    gdir = feature_dir / f"g{g}"
    gdir.mkdir(parents=True, exist_ok=True)
    cover_f = gdir / f"{row['image_id_text']}__q{qf}__cover.npy"
    stego_f = gdir / f"{row['image_id_text']}__m{row['message_id_text']}__stego.npy"
    with tempfile.TemporaryDirectory(prefix="rapref_") as tmp:
        ref = Path(tmp) / "reference.jpg"
        e = {**env, "RAP_TRUE_PARALLEL_CACHE": "false", "RAP_PREPARED_CACHE_DIR": str(Path(tmp) / "cache")}
        cmd = [str(run_sh), "export-reference", "--png", png, "--out", str(ref), "--qf", str(qf),
               "--geometryMode", g]
        code, text = _run(cmd, e, timeout)
        if "OutOfMemoryError" in text:          # large image: once more with a bigger Java heap
            big = _bigger_heap(e)
            if big:
                code, text = _run(cmd, big[0], timeout)
                out["heap_retry"] = big[1]
        if code != 0 or not ref.is_file():
            tail = [l for l in text.splitlines() if l.strip() and not l.startswith("Picked up")][-1:]
            return {**out, "reference_status": f"ERROR (export exit {code}) {' '.join(tail)[-200:]}"}
        try:
            ch = jpegtools.count_changes(ref, stego)
        except Exception as exc:                 # layout or quantization differs: not this stego's cover
            return {**out, "reference_status": f"MISMATCH {exc}"[:240]}
        out.update(changes_y=ch["Y"], changes_cb=ch["Cb"], changes_cr=ch["Cr"])
        jr, js = jpegtools.read(ref), jpegtools.read(stego)
        hg = jpegtools.header_geometry(js)
        out["header_geometry"] = hg
        if ch["Y"] != 0:
            return {**out, "reference_status": "MISMATCH luma changed"}
        if hg != g:
            return {**out, "reference_status": f"MISMATCH header geometry {hg}"}
        try:
            if not cover_f.exists():             # same image, geometry and QF share one cover vector
                _save_atomic(cover_f, features.dctr(jr, qf))
            _save_atomic(stego_f, features.dctr(js, qf))
        except Exception as exc:
            return {**out, "reference_status": f"ERROR features {exc}"[:240]}
    out.update(reference_status="OK", cover_feature=str(cover_f.relative_to(feature_dir)),
               stego_feature=str(stego_f.relative_to(feature_dir)),
               set_seconds=round(time.monotonic() - t0, 2))
    return out


# ---- end of lot: detectors per geometry -------------------------------------------------------
_SHARED: dict = {}


def _metrics(sc_c, sc_s, pr_c, pr_s) -> dict:
    from sklearn.metrics import roc_auc_score, roc_curve
    y = np.r_[np.zeros(len(sc_c)), np.ones(len(sc_s))]
    s = np.r_[sc_c, sc_s]
    fpr, tpr, _ = roc_curve(y, s)
    ok = fpr <= 0.05
    return {"pe_vote": 0.5 * (float(np.mean(pr_c > 0)) + float(np.mean(pr_s < 0))),
            "pe_min": float(np.min(0.5 * (fpr + 1 - tpr))),
            "auc": float(roc_auc_score(y, s)),
            "tpr_at_fpr05": float(tpr[ok].max()) if ok.any() else 0.0}


def _split(r: int):
    from sealwatch.ensemble_classifier import FldEnsembleTrainer
    Xc, Xs, grp, images = _SHARED["Xc"], _SHARED["Xs"], _SHARED["grp"], _SHARED["images"]
    rng = np.random.default_rng(2000 + r)
    perm = rng.permutation(len(images))
    train_img = np.zeros(len(images), bool)
    train_img[perm[: len(images) // 2]] = True
    tr = train_img[grp]
    te = ~tr
    clf, _ = FldEnsembleTrainer(Xc[tr], Xs[tr], seed=r, verbose=0, L="automatic", d_sub="automatic",
                                max_num_base_learners=500).train()
    sc_c, sc_s = clf.predict_confidence(Xc[te]), clf.predict_confidence(Xs[te])
    pr_c, pr_s = clf.predict(Xc[te]), clf.predict(Xs[te])
    # threshold for 5 % false alarms on this split's test covers
    thr = float(np.quantile(sc_c, 0.95))
    met = _metrics(sc_c, sc_s, pr_c, pr_s)
    met.update(split=r, n_train_sets=int(tr.sum()), n_test_sets=int(te.sum()),
               n_train_images=int(train_img.sum()), n_test_images=int((~train_img).sum()))
    per_set = {"idx": np.flatnonzero(te), "flag_vote": pr_s > 0, "flag_fpr05": sc_s > thr, "conf": sc_s}
    return met, per_set


def classify(lot: Path, splits: int = 10, workers: int = 1, min_images: int = 10) -> int:
    version = VERSION_FILE.read_text().strip()
    check = lot / "verification" / "extraction_check.csv"
    fdir, rdir = lot / "perset" / "features", lot / "perset" / "results"
    rdir.mkdir(parents=True, exist_ok=True)
    latest = {}
    with open(check, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            k = (r["image"], r["message"], r["geometry"])
            if k not in latest or r["completed_utc"] >= latest[k]["completed_utc"]:
                latest[k] = r
    usable = [r for r in latest.values() if r["result"] == "PASS" and r.get("reference_status") == "OK"]
    by_geom = defaultdict(list)
    for r in usable:
        by_geom[r["geometry"]].append(r)
    summary, split_rows, set_rows = [], [], []
    for g in sorted(by_geom):
        rows = sorted(by_geom[g], key=lambda r: (r["image"], r["message"]))
        images = sorted({r["image"] for r in rows})
        if len(images) < min_images:
            print(f"{g}: only {len(images)} images, skipped (needs {min_images})", flush=True)
            continue
        idx = {im: i for i, im in enumerate(images)}
        Xc = np.stack([np.load(fdir / r["cover_feature"]).astype(np.float32) for r in rows])
        Xs = np.stack([np.load(fdir / r["stego_feature"]).astype(np.float32) for r in rows])
        _SHARED.update(Xc=Xc, Xs=Xs, grp=np.array([idx[r["image"]] for r in rows]), images=images)
        print(f"{g}: {len(rows)} sets from {len(images)} images, {Xc.shape[1]} features, {splits} splits",
              flush=True)
        if workers > 1:
            with get_context("fork").Pool(min(workers, splits)) as pool:
                res = pool.map(_split, range(splits))
        else:
            res = [_split(r) for r in range(splits)]
        tested = np.zeros(len(rows), int)
        fv = np.zeros(len(rows), int)
        ff = np.zeros(len(rows), int)
        conf = np.zeros(len(rows))
        for met, ps in res:
            split_rows.append({"geometry": g, **met})
            tested[ps["idx"]] += 1
            fv[ps["idx"]] += ps["flag_vote"]
            ff[ps["idx"]] += ps["flag_fpr05"]
            conf[ps["idx"]] += ps["conf"]
        m = {k: np.array([x[0][k] for x in res]) for k in ("pe_vote", "pe_min", "auc", "tpr_at_fpr05")}
        summary.append({"geometry": g, "sets": len(rows), "images": len(images), "splits": splits,
                        **{f"{k}_mean": float(v.mean()) for k, v in m.items()},
                        **{f"{k}_sd": float(v.std(ddof=1)) if len(v) > 1 else 0.0 for k, v in m.items()}})
        for i, r in enumerate(rows):
            n = int(tested[i])
            set_rows.append({"image": r["image"], "message": r["message"], "geometry": g,
                             "qf": r.get("reference_qf", r.get("audit_qf", "")),
                             "changes_cb": r.get("changes_cb", ""), "changes_cr": r.get("changes_cr", ""),
                             "times_tested": n,
                             "flagged_share_vote": round(fv[i] / n, 4) if n else "",
                             "flagged_share_at_fpr05": round(ff[i] / n, 4) if n else "",
                             "mean_confidence": round(conf[i] / n, 6) if n else ""})

    def write(name, rows):
        if rows:
            with open(rdir / name, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
    write(f"detection_perset_v{version}.csv", summary)
    write(f"detection_perset_splits_v{version}.csv", split_rows)
    write(f"detection_perset_sets_v{version}.csv", set_rows)
    not_ok = [r for r in latest.values() if r["result"] == "PASS" and r.get("reference_status") != "OK"]
    lines = [f"# Per-set detection - {lot.name} (RAP-UNIWARD {version})", "",
             f"{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%d %H:%M} UTC. Warden: sees only the JPEG "
             "(no keys, no PNG). Each set's reference (cover) JPEG and stego JPEG were made, checked and "
             "turned into per-component DCTR features one set at a time, then deleted. Detectors: "
             f"FLD ensemble per geometry, {splits} image-grouped 50/50 splits (no image in training and "
             "test at once).", "",
             f"* Sets with features: {len(usable)}; sets whose reference check or features failed: {len(not_ok)}",
             "", "| Geometry | Sets | Images | P_E (vote) | P_E (min) | AUC | Detected at 5 % false alarms |",
             "|---|---|---|---|---|---|---|"]
    for s in summary:
        lines.append(f"| {s['geometry']} | {s['sets']} | {s['images']} | {s['pe_vote_mean']:.4f} ± {s['pe_vote_sd']:.4f} "
                     f"| {s['pe_min_mean']:.4f} | {s['auc_mean']:.4f} ± {s['auc_sd']:.4f} | "
                     f"{s['tpr_at_fpr05_mean']:.4f} |")
    lines += ["", "P_E = 0.5 means the detector only guesses; AUC = 0.5 is chance, 1 is always detected.",
              f"Each set's own result: `detection_perset_sets_v{version}.csv` (share of the splits that "
              "tested its image in which its stego was flagged).", ""]
    if not_ok:
        lines += ["## Sets without features", ""] + [f"* {r['image']} / {r['message']} / {r['geometry']}: "
                                                  f"{r.get('reference_status')}" for r in not_ok[:50]]
    (rdir / f"REPORT_perset_v{version}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"written: {rdir / f'REPORT_perset_v{version}.md'}")
    return 0 if summary else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("classify")
    c.add_argument("--lot", required=True, type=Path)
    c.add_argument("--splits", type=int, default=10)
    c.add_argument("--workers", type=int, default=1)
    c.add_argument("--min-images", type=int, default=10)
    a = ap.parse_args(argv)
    for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(v, "1")
    return classify(a.lot, a.splits, a.workers, a.min_images)


if __name__ == "__main__":
    sys.exit(main())
