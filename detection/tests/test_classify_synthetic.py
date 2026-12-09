"""Synthetic check of the classification stage (no JPEGs, runs in about a minute).

Builds fake manifests and features for 60 source images: method "shifted" adds a
small offset to the cover features (should be detected, P_E well below 0.5) and
method "same" adds only noise (should stay near 0.5).

    PYTHONPATH=detection python detection/tests/test_classify_synthetic.py
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

from rapdet import classify
from rapdet.common import DEFAULTS


def main():
    rng = np.random.default_rng(7)
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for sub in ("images", "messages"):
            (d / sub).mkdir()
        cfg = dict(DEFAULTS, repo=str(d), images=str(d / "images"), messages=str(d / "messages"),
                   work=str(d / "work"), methods=["rap", "shifted", "same"], features=["dctr"])
        paths = {k: d / "work" / k for k in ("manifest", "features", "results")}
        for p in paths.values():
            p.mkdir(parents=True, exist_ok=True)
        (paths["features"] / "dctr").mkdir()
        dim, setting = 300, "g420_q75_r0.05"
        for i in range(60):
            img = f"img{i:07d}"
            base = rng.normal(size=dim)
            feats = {
                "g420_q75__cover": base,
                f"{setting}__rap": base + rng.normal(scale=0.05, size=dim),
                f"{setting}__same": base + rng.normal(scale=0.05, size=dim),
                f"{setting}__shifted": base + 0.4 + rng.normal(scale=0.05, size=dim),
            }
            np.savez(paths["features"] / "dctr" / f"{img}.npz",
                     **{k: v.astype(np.float32) for k, v in feats.items()})
            recs = [{"setting": setting, "method": "cover", "status": "OK"}]
            recs += [{"setting": setting, "method": m, "status": "OK", "bits": 1000, "changes": 100,
                      "seconds": 1.0} for m in ("rap", "shifted", "same")]
            (paths["manifest"] / f"{img}.json").write_text(json.dumps(
                {"image": img, "index": i, "records": recs, "complete": True}))
        out, feas = classify.run(cfg, "dctr", splits=3, verbose=True, workers=2)
        pe = dict(zip(out.method, out.pe_vote_mean))
        assert pe["shifted"] < 0.1, pe
        assert 0.3 < pe["same"] < 0.7, pe
        assert (feas.ok == 60).all()
        print("synthetic classification check passed:", {k: round(v, 3) for k, v in pe.items()})


if __name__ == "__main__":
    main()
