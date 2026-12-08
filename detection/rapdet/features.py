"""Per-component steganalysis features.

Each detector is computed separately on Y, Cb and Cr, each decompressed at its
own resolution (no chroma upsampling), and the three vectors are concatenated.
That lets a detector built for grayscale JPEG see the chroma channels in which
RAP-UNIWARD embeds.
"""
from __future__ import annotations

import numpy as np
import sealwatch

from . import jpegtools

GFR_STEPS = {75: [2, 4, 6, 8], 95: [0.1, 1, 1.5, 2]}


def dctr_q(qf: int) -> float:
    # Same rule as sealwatch.dctr.extract_from_file (Holub & Fridrich, Eq. 10).
    return min(8 * (50 / qf), 100) if qf < 50 else max(8 * (2 - qf / 50), 0.2)


def _flat(d) -> np.ndarray:
    return np.concatenate([np.ravel(np.asarray(v, dtype=np.float64)) for v in d.values()])


def dctr(jp, qf: int) -> np.ndarray:
    parts = []
    for _, c, qt in jpegtools.channels(jp):
        x = jpegtools.decompress_plane(c, qt) - 128.0
        parts.append(_flat(sealwatch.dctr.extract(x=x, q=dctr_q(qf))))
    return np.concatenate(parts).astype(np.float32)


def gfr(jp, qf: int) -> np.ndarray:
    if qf not in GFR_STEPS:
        raise ValueError("GFR steps are defined for QF 75 and 95 only")
    parts = []
    for _, c, qt in jpegtools.channels(jp):
        x = jpegtools.decompress_plane(c, qt)
        parts.append(_flat(sealwatch.gfr.extract(x=x, quantization_steps=GFR_STEPS[qf])))
    return np.concatenate(parts).astype(np.float32)


def jrm(jp, qf: int) -> np.ndarray:
    parts = []
    for _, c, qt in jpegtools.channels(jp):
        parts.append(_flat(sealwatch.jrm.extract(y1=c, calibrated=False, qt=qt)))
    return np.concatenate(parts).astype(np.float32)


def rjca(jp, qf: int) -> np.ndarray:
    """Reverse JPEG compatibility attack (Butora & Fridrich): variance of the spatial
    rounding error per component. Meaningful only at QF 100 (all quantization steps 1)."""
    if qf != 100:
        raise ValueError("RJCA applies to QF 100 only")
    return np.array([sealwatch.rjca.attack(y1=c, qt=qt) for _, c, qt in jpegtools.channels(jp)],
                    dtype=np.float32)


EXTRACTORS = {"dctr": dctr, "gfr": gfr, "jrm": jrm, "rjca": rjca}
