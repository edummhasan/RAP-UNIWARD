"""DCT-domain helpers built on jpeglib."""
from __future__ import annotations

from pathlib import Path

import conseal
import jpeglib
import numpy as np

CHANNEL_NAMES = ("Y", "Cb", "Cr")


def read(path) -> "jpeglib.DCTJPEG":
    jp = jpeglib.read_dct(str(path))
    jp.load()
    return jp


def channels(jp) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """(name, coefficients[h, w, 8, 8], quantization table[8, 8]) per component."""
    out = []
    for i, name in enumerate(CHANNEL_NAMES):
        coeffs = getattr(jp, name)
        if coeffs is None:
            continue
        qt = jp.qt[int(jp.quant_tbl_no[i])]
        out.append((name, np.asarray(coeffs), np.asarray(qt)))
    if len(out) != 3:
        raise ValueError("expected a three-component YCbCr JPEG")
    return out


def decompress_plane(coeffs: np.ndarray, qt: np.ndarray) -> np.ndarray:
    """Spatial plane at the component's own resolution (no upsampling), 0..255 scale."""
    return np.asarray(conseal.tools.decompress_channel(coeffs, qt), dtype=np.float64)


def decompress_uint8(coeffs: np.ndarray, qt: np.ndarray) -> np.ndarray:
    return np.clip(np.round(decompress_plane(coeffs, qt)), 0, 255).astype(np.uint8)


def nzac(jp) -> int:
    total = 0
    for _, c, _ in channels(jp):
        total += int(np.count_nonzero(c)) - int(np.count_nonzero(c[:, :, 0, 0]))
    return total


def write_like(cover_path, deltas: list[np.ndarray], out_path) -> dict:
    """Write cover + deltas (one array per component) and verify the written coefficients."""
    jp = read(cover_path)
    intended = []
    for (name, c, _), d in zip(channels(jp), deltas):
        new = (c.astype(np.int32) + d.astype(np.int32))
        if np.abs(new[..., :, :]).max() > 1023:
            raise ValueError(f"{name}: coefficient outside the baseline JPEG range")
        new = new.astype(c.dtype)
        setattr(jp, name, new)
        intended.append(new)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    jp.write_dct(str(out_path))
    back = read(out_path)
    for (name, c, _), want in zip(channels(back), intended):
        if not np.array_equal(c, want):
            raise RuntimeError(f"{name}: written coefficients differ from intended ones")
    return {"changes": int(sum(np.count_nonzero(d) for d in deltas))}


def count_changes(cover_path, stego_path) -> dict:
    a, b = read(cover_path), read(stego_path)
    res = {}
    for (n, ca, qa), (_, cb, qb) in zip(channels(a), channels(b)):
        if ca.shape != cb.shape or not np.array_equal(qa, qb):
            raise RuntimeError(f"{n}: stego layout or quantization differs from cover")
        d = cb.astype(np.int32) - ca.astype(np.int32)
        res[n] = int(np.count_nonzero(d))
        res[f"{n}_max_abs"] = int(np.abs(d).max())
    res["changes"] = res["Y"] + res["Cb"] + res["Cr"]
    return res


# RAP-UNIWARD geometry -> luma (horizontal, vertical) sampling factors.
RAP_SAMPLING = {"444": (1, 1), "422": (2, 1), "420": (2, 2), "440": (1, 2),
                "411": (4, 1), "441": (1, 4), "410": (4, 2)}


def write_libjpeg(png_path, out_path, qf: int, geometry: str) -> None:
    """Ordinary libjpeg encoding (integer 8-bit samples, IJG tables) of the same PNG at the
    same QF and chroma geometry, as a camera or image library would produce it."""
    from PIL import Image
    h, v = RAP_SAMPLING[str(geometry)]
    x = np.asarray(Image.open(png_path).convert("RGB"))
    im = jpeglib.from_spatial(x)
    im.samp_factor = np.array([[v, h], [1, 1], [1, 1]])  # jpeglib order is (vertical, horizontal)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    im.write_spatial(str(out_path), qt=int(qf))


def header_geometry(jp) -> str:
    """Chroma geometry as a warden reads it from the frame header (no keys, no PNG).
    Returns the RAP-UNIWARD token ("420", ...) or "other:<factors>"."""
    sf = np.asarray(jp.samp_factor)  # jpeglib order: (vertical, horizontal) per component
    if sf.shape[0] != 3 or not (sf[1] == 1).all() or not (sf[2] == 1).all():
        return "other:" + ",".join(f"{v}x{h}" for v, h in sf.tolist())
    v, h = int(sf[0][0]), int(sf[0][1])
    for token, (hh, vv) in RAP_SAMPLING.items():
        if (hh, vv) == (h, v):
            return token
    return f"other:{h}x{v}"
