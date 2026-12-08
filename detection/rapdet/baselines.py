"""Baseline embedders, applied to the same cover JPEG as RAP-UNIWARD.

All baselines embed jointly across Y, Cb and Cr: per-channel costs are pooled
and one payload-limited simulator (conseal, Brent lambda search) spreads the
changes across the three channels. This is optimal-coding simulation, as is usual in steganalysis
benchmarks; RAP-UNIWARD itself uses its real STC coder.

Costs depend only on the cover, so they are computed once per cover and reused
for every payload.
"""
from __future__ import annotations

import conseal
import numpy as np

from . import jpegtools
from .common import band_mask

WET = 1e13


def round_half_away(x: np.ndarray) -> np.ndarray:
    return np.sign(x) * np.floor(np.abs(x) + 0.5)


class Cover:
    """A cover JPEG with lazily computed, cached cost maps."""

    def __init__(self, jp, precover=None):
        self.jp = jp
        self.channels = jpegtools.channels(jp)
        self.shapes = [c.shape for _, c, _ in self.channels]
        self.precover = precover
        self._juniward = None
        self._uerd = None
        self._si = None

    @property
    def juniward_costs(self):
        if self._juniward is None:
            costs = []
            for _, c, qt in self.channels:
                x0 = jpegtools.decompress_uint8(c, qt)
                rp, rm = conseal.juniward.compute_cost_adjusted(x0, c, qt)
                costs.append((np.asarray(rp, dtype=np.float64), np.asarray(rm, dtype=np.float64)))
            self._juniward = costs
        return self._juniward

    @property
    def uerd_costs(self):
        if self._uerd is None:
            costs = []
            for _, c, qt in self.channels:
                rp, rm = conseal.uerd.compute_cost_adjusted(c, qt)
                costs.append((np.asarray(rp, dtype=np.float64), np.asarray(rm, dtype=np.float64)))
            self._uerd = costs
        return self._uerd

    @property
    def si_costs(self):
        """(rho, sign) per channel for binary side-informed embedding."""
        if self._si is None:
            if self.precover is None:
                raise ValueError("SI-UNIWARD needs the exported precover coefficients")
            out = []
            for (name, c, _), (rp, _rm), pre in zip(self.channels, self.juniward_costs, self.precover):
                pre = np.asarray(pre).reshape(c.shape)
                rounded = round_half_away(pre)
                mismatch = int(np.count_nonzero(rounded != c))
                if mismatch:
                    raise RuntimeError(
                        f"{name}: {mismatch} cover coefficients differ from the rounded precover")
                e = pre - rounded
                s = np.sign(e).astype(np.int32)
                rho = np.where(s == 0, WET, rp * (1.0 - 2.0 * np.abs(e)))
                rho = np.where(np.abs(c.astype(np.int32) + s) > 1023, WET, rho)
                out.append((rho, s))
            self._si = out
        return self._si


def _split(flat: np.ndarray, shapes) -> list[np.ndarray]:
    out, i = [], 0
    for s in shapes:
        n = int(np.prod(s))
        out.append(flat[i:i + n].reshape(s))
        i += n
    return out


def _simulate(rhos: tuple, values: tuple, bits: int, seed: int) -> np.ndarray:
    """Payload-limited optimal-coding simulation (conseal), exactly `bits` bits.

    Wet elements (cost >= WET/10 in every direction) are left out of the lambda
    search, which changes nothing but speed; Brent's method finds lambda.
    """
    from conseal.simulator import LambdaSolver, probability, sample
    live = np.zeros(rhos[0].size, dtype=bool)
    for r in rhos:
        live |= r.ravel() < WET / 10
    k = int(live.sum())
    if k == 0 or bits <= 0:
        raise ValueError("no changeable elements or no payload")
    sub = tuple(np.ascontiguousarray(r.ravel()[live]) for r in rhos)
    ps, _ = probability(sub, alpha=bits / k, n=k, solver=LambdaSolver.SOLVER_BRENT)
    drawn = np.asarray(sample(tuple(ps), values=values, seed=seed), dtype=np.int32)
    out = np.zeros(rhos[0].size, dtype=np.int32)
    out[live] = drawn
    return out


def _ternary_joint(costs, shapes, bits: int, seed: int) -> list[np.ndarray]:
    RP = np.concatenate([rp.ravel() for rp, _ in costs])
    RM = np.concatenate([rm.ravel() for _, rm in costs])
    return _split(_simulate((RP, RM), (1, -1), bits, seed), shapes)


def juniward(cover: Cover, bits, seed, **_):
    return _ternary_joint(cover.juniward_costs, cover.shapes, bits, seed)


def uerd(cover: Cover, bits, seed, **_):
    return _ternary_joint(cover.uerd_costs, cover.shapes, bits, seed)


def juniward_band(cover: Cover, bits, seed, band=(16, 47), **_):
    """J-UNIWARD costs restricted to RAP-UNIWARD's carrier set (Cb/Cr, zig-zag ranks in band)."""
    mask = band_mask(*band)
    costs = []
    for (name, _, _), (rp, rm) in zip(cover.channels, cover.juniward_costs):
        allowed = np.zeros(rp.shape, dtype=bool)
        if name != "Y":
            allowed[..., mask] = True
        costs.append((np.where(allowed, rp, WET), np.where(allowed, rm, WET)))
    return _ternary_joint(costs, cover.shapes, bits, seed)


def siuniward(cover: Cover, bits, seed, **_):
    """Side-informed J-UNIWARD (binary): each coefficient may move only toward its
    unrounded value, at cost (1 - 2|e|) * rho_J; coefficients with e == 0 are wet."""
    rhos = [r for r, _ in cover.si_costs]
    signs = [s for _, s in cover.si_costs]
    R = np.concatenate([r.ravel() for r in rhos])
    change = _simulate((R,), (1,), bits, seed)
    return [p * s for p, s in zip(_split(change, cover.shapes), signs)]


EMBEDDERS = {
    "juniward": juniward,
    "uerd": uerd,
    "siuniward": siuniward,
    "juniward_band": juniward_band,
}
