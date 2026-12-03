"""Preprocessing of the thermocouple samples before the inverse analysis."""
from __future__ import annotations

import numpy as np

from .conduction import DEFAULT_DEPTHS_M, check_depths, linear_fit, time_derivative


def native_samples(t, T):
    """Recover the acquisition samples from a held (stair-step) time base.

    Some processed files store the thermocouples on a finer time base (for example, the acoustic or video clock), on
    which each acquisition is held until the next one. The inverse analysis needs the acquisitions themselves at a
    uniform interval.
    t (n,), T (n, m). Returns (tk, Tk, period): the mid-hold time of each acquisition, its values, and the period
    fitted to all holds. Do not apply this to data that are already on their acquisition time base.
    """
    t = np.asarray(t, dtype=float)
    T = np.atleast_2d(np.asarray(T, dtype=float))
    starts = np.flatnonzero(np.any(np.diff(T, axis=0) != 0, axis=1)) + 1     # first fine sample of each new hold
    if len(starts) < 3:
        raise ValueError("Fewer than three holds found; is the time base held?")
    tc = t[starts]
    p0 = np.median(np.diff(tc))
    kk = np.round((tc - tc[0]) / p0)
    period, phase = np.polyfit(kk, tc, 1)
    k0 = int(np.ceil((t[0] - phase) / period - 0.5))
    k1 = int(np.floor((t[-1] - phase) / period - 0.5))
    tk = phase + period * (np.arange(k0, k1 + 1) + 0.5)
    idx = np.clip(np.searchsorted(t, tk), 0, len(t) - 1)
    return tk, T[idx], float(period)


def offset_correction(t, T, depths=DEFAULT_DEPTHS_M, rate_max=0.2, T_ref=100.0, window=9):
    """In-situ correction of the disagreement between thermocouples (optional).

    Assumption: in quasi-steady samples (|d(mean T)/dt| < rate_max K/s) the conduction profile is linear, so the
    residuals of the linear fit there are errors of the thermocouples. Each sensor's residual is regressed on
    [1, mean T - T_ref, dT/dz (K/mm)]: a fixed offset, an offset that grows with temperature, and a depth error. The
    fitted model is subtracted at every sample.

    The correction is linear in the residuals, which are orthogonal to [1, z] at every sample, so it leaves the linear
    fit (gradient and surface temperature) unchanged. It changes the inverse analysis, which weights the sensors
    differently. Check that the quasi-steady samples span the temperature and gradient range of the test; the
    regression extrapolates otherwise.
    Returns (T_corrected, coefficients (3, m), quasi_steady_mask).
    """
    z = check_depths(depths)
    T = np.atleast_2d(np.asarray(T, dtype=float))
    lf = linear_fit(T, z)
    g = lf["gradient"]
    fit = lf["surface_temperature"][:, None] + g[:, None] * z[None, :]
    res = T - fit
    Tm = T.mean(axis=1)
    quasi_steady = np.abs(time_derivative(t, Tm, window)) < rate_max
    if quasi_steady.sum() < 10:
        raise ValueError("Fewer than 10 quasi-steady samples; raise rate_max or skip the correction.")
    A = np.column_stack([np.ones_like(Tm), Tm - T_ref, g / 1e3])
    coef = np.linalg.lstsq(A[quasi_steady], res[quasi_steady], rcond=None)[0]
    return T - A @ coef, coef, quasi_steady
