"""Configuration, naming and seeding shared by every stage."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import numpy as np

# JPEG zig-zag scan: ZIGZAG[rank] = natural (row-major 8x8) index.
ZIGZAG = np.array([
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
])

# Framing overhead measured from the embedder: payload_bits = 8 * message_bytes + 280.
RAP_FRAMING_BITS = 280

DEFAULTS = {
    # Every geometry is analysed: the warden reads the geometry from each JPEG header,
    # so detectors are trained and reported per geometry.
    "geometries": ["444", "422", "420", "440", "411", "441", "410"],
    # Geometries for the fixed-QF payload sweep (null = same as "geometries").
    "sweep_geometries": None,
    "qfs": [75, 95],
    "payloads": [0.01, 0.02, 0.05],
    "methods": ["rap", "juniward", "uerd", "siuniward", "juniward_band"],
    "features": ["dctr"],
    "adaptive": True,
    # QF range of the adaptive search; [75, 100] is the thesis (conformance) search.
    # A narrower range such as [75, 95] tests a QF cap and is labelled in the setting key.
    "adaptive_qf_range": [75, 100],
    "reference_check": True,
    "keep_jpegs": False,
    "workers": 2,
    "rap_backend": "CPU",
    "java_opts": "-Djava.awt.headless=true -Xmx3g",
    "rap_band": [16, 47],
    "seed": 20261208,
    "splits": 10,
    # FLD ensemble settings; "automatic" searches d_sub and L (Kodovsky et al.).
    # A fixed d_sub and L make each training much faster.
    "fld": {"d_sub": "automatic", "L": "automatic", "max_base_learners": 500},
    "min_images": 20,
}

# Keys that change what is computed; the manifest records their hash so a
# changed configuration is never silently mixed with an old one.
EXPERIMENT_KEYS = [
    "geometries", "sweep_geometries", "qfs", "payloads", "methods", "features", "adaptive",
    "adaptive_qf_range", "reference_check", "rap_band", "seed",
]


def version_tag() -> str:
    from . import __version__
    return f"v{__version__}"


def tagged(name: str) -> str:
    """'detection_dctr.csv' -> 'detection_dctr_v1.1.0.0.csv' (release tag in every result file)."""
    stem, dot, ext = name.rpartition(".")
    return f"{stem}_{version_tag()}.{ext}" if dot else f"{name}_{version_tag()}"


def app_version(repo: str) -> str:
    """Version reported by the RAP-UNIWARD build in `repo` (run.sh --version)."""
    import subprocess
    p = subprocess.run([str(Path(repo) / "run.sh"), "--version"], cwd=repo,
                       capture_output=True, text=True, timeout=300)
    words = (p.stdout + p.stderr).split()
    for i, w in enumerate(words):
        if w == "RAP-UNIWARD" and i + 1 < len(words):
            return words[i + 1]
    return "unknown"


def band_mask(lo: int = 16, hi: int = 47) -> np.ndarray:
    """8x8 boolean mask (natural layout) of zig-zag ranks lo..hi inclusive."""
    m = np.zeros(64, dtype=bool)
    m[ZIGZAG[lo:hi + 1]] = True
    return m.reshape(8, 8)


def load_config(path: str | os.PathLike) -> dict:
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    for k in ("repo", "images", "messages", "work"):
        if k not in cfg:
            raise ValueError(f"config is missing '{k}'")
        cfg[k] = str(Path(cfg[k]).expanduser().resolve())
    unknown = set(cfg["methods"]) - {"rap", "juniward", "uerd", "siuniward", "juniward_band"}
    if unknown:
        raise ValueError(f"unknown methods: {sorted(unknown)}")
    unknown = set(cfg["features"]) - {"dctr", "gfr", "jrm", "rjca"}
    if unknown:
        raise ValueError(f"unknown features: {sorted(unknown)}")
    if "gfr" in cfg["features"] and set(cfg["qfs"]) - {75, 95}:
        raise ValueError("GFR quantization steps are defined only for QF 75 and 95")
    allowed = {"444", "422", "420", "440", "411", "441", "410"}
    cfg["geometries"] = [str(g).replace(":", "") for g in cfg["geometries"]]
    if cfg.get("sweep_geometries"):
        cfg["sweep_geometries"] = [str(g).replace(":", "") for g in cfg["sweep_geometries"]]
    bad = (set(cfg["geometries"]) | set(cfg.get("sweep_geometries") or [])) - allowed
    if bad:
        raise ValueError(f"unknown geometries {sorted(bad)}; use {sorted(allowed)}")
    lo, hi = (int(v) for v in cfg["adaptive_qf_range"])
    if not 75 <= lo <= hi <= 100:
        raise ValueError("adaptive_qf_range must satisfy 75 <= min <= max <= 100")
    for q in cfg["qfs"]:
        if not 75 <= int(q) <= 100:
            raise ValueError("fixed QFs must lie in 75..100 (the embedder's range)")
    if "rap" not in cfg["methods"]:
        raise ValueError("'rap' must be among the methods: it fixes the payload of each pair")
    return cfg


def config_hash(cfg: dict) -> str:
    from .baselines import SIMULATOR_REVISION
    sub = {k: cfg[k] for k in EXPERIMENT_KEYS}
    if SIMULATOR_REVISION > 1:          # revision 1 kept the hash it always had
        sub["simulator_revision"] = SIMULATOR_REVISION
    return hashlib.sha256(json.dumps(sub, sort_keys=True).encode()).hexdigest()[:16]


def seed_for(*parts) -> int:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(h[:4], "little")


def payload_tag(p) -> str:
    return "op" if p == "op" else f"r{float(p):g}"


def adaptive_tag(cfg: dict) -> str:
    lo, hi = (int(v) for v in cfg.get("adaptive_qf_range", [75, 100]))
    return "adaptive" if (lo, hi) == (75, 100) else f"adaptive{lo}to{hi}"


def setting_key(geometry: str, qf, payload) -> str:
    """qf is an int, or an adaptive tag from adaptive_tag()."""
    q = qf if isinstance(qf, str) and qf.startswith("adaptive") else f"q{int(qf)}"
    return f"g{geometry}_{q}_{payload_tag(payload)}"


def list_images(images_dir: str) -> list[str]:
    ids = sorted(p.stem for p in Path(images_dir).glob("*.png"))
    if not ids:
        raise FileNotFoundError(f"no .png files in {images_dir}")
    return ids


def list_messages(messages_dir: str) -> list[Path]:
    msgs = sorted(Path(messages_dir).glob("*.msg"))
    if not msgs:
        raise FileNotFoundError(f"no .msg files in {messages_dir}")
    return msgs


def work_paths(cfg: dict) -> dict:
    w = Path(cfg["work"])
    paths = {
        "work": w,
        "manifest": w / "manifest",
        "features": w / "features",
        "jpegs": w / "jpegs",
        "tmp": w / "tmp",
        "results": w / "results",
    }
    for p in paths.values():
        p.mkdir(parents=True, exist_ok=True)
    return paths
