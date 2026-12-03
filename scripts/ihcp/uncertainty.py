"""Uncertainty of the linear-fit and inverse surface heat fluxes.

regression_uncertainty
    Residual-based uncertainty of the linear-fit gradient at each sample (as in Joshi et al. 2026, Exp. Therm. Fluid
    Sci. 172, 111636): s = sqrt(SSR / (m - 2)), sigma_g = s / sqrt(S_zz), U(q'') = k t sigma_g with t the two-sided
    Student t quantile for m - 2 degrees of freedom (4.303 at 95 % for four thermocouples). It measures the scatter of
    the sensors about the line at that sample. It does not see errors that shift every sensor alike, the uncertainty of
    k, or the transient storage error, which leaves the residuals almost unchanged (see conduction.storage_r2_deficit).

monte_carlo
    Propagation of the input uncertainties through both reductions (JCGM 101:2008, GUM Supplement 1), with the same
    draws applied to both, so that differences between the two methods are obtained draw by draw. Inputs:
      tc      offset of each thermocouple, constant over the test, uniform +-tc_offset_k, independent between sensors
      noise   white Gaussian noise, standard deviation noise_std_k per sensor
      depth   depth error of each thermocouple, uniform +-depth_m
      k       relative error of the conductivity, uniform +-k_rel
      rhocp   relative error of the volumetric heat capacity, uniform +-rhocp_rel
    The values are the user's: take them from the sensor datasheet or calibration, the drilling and sensor
    diameters, and the property source. None are defaults.

    method='linearized' (default) uses that the inverse estimator is linear in the temperatures: offsets enter
    exactly through its response to a unit constant offset, and noise exactly (in the interior of the record) through
    its impulse responses. Depth, k and rho c_p enter through first-order sensitivities from finite differences.
    method='full' re-runs the inverse analysis for every draw; use it with a few hundred draws to check the
    linearization for your data.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np
from scipy.signal import fftconvolve
from scipy.stats import t as student_t

from .conduction import CP_CU, DEFAULT_DEPTHS_M, K_CU, RHO_CU, check_depths, linear_fit
from .inverse import impulse_response, sequential_function_specification

COMPONENTS = ("tc", "noise", "depth", "k", "rhocp")


def regression_uncertainty(T, depths=DEFAULT_DEPTHS_M, k=K_CU, confidence=0.95) -> dict[str, np.ndarray]:
    """Residual-based expanded uncertainty of the linear-fit heat flux at every sample (W/cm2)."""
    z = check_depths(depths)
    if len(z) < 3:
        raise ValueError("The residual-based uncertainty needs at least three thermocouples.")
    lf = linear_fit(T, z, k)
    szz = np.sum((z - z.mean()) ** 2)
    sigma_g = lf["residual_std"] / np.sqrt(szz)
    tq = float(student_t.ppf(0.5 + confidence / 2, len(z) - 2))
    return dict(heat_flux=lf["heat_flux"], U_heat_flux=k * tq * sigma_g / 1e4, t_quantile=tq, sigma_gradient=sigma_g)


def ratio_uncertainty(q1, U1, q2, U2):
    """U of R = q2 / q1 from uncorrelated uncertainties, root-sum-square of the relative parts."""
    R = np.asarray(q2) / np.asarray(q1)
    return R, np.abs(R) * np.hypot(np.asarray(U1) / q1, np.asarray(U2) / q2)


def half_width(v, confidence=0.95, axis=0):
    """Half-width of the central `confidence` interval of Monte Carlo draws."""
    lo, hi = np.percentile(v, [50 * (1 - confidence), 50 * (1 + confidence)], axis=axis)
    return 0.5 * (hi - lo)


@dataclass
class InputUncertainty:
    tc_offset_k: float                         # half-width, uniform, per sensor, constant over the test (K)
    noise_std_k: float | Sequence[float]       # standard deviation of white noise per sensor (K)
    depth_m: float                             # half-width, uniform, per sensor (m)
    k_rel: float                               # half-width, uniform, relative
    rhocp_rel: float                           # half-width, uniform, relative
    components: tuple = field(default=COMPONENTS)


def _draw(rng, n_draws, ns, u: InputUncertainty):
    c = u.components
    a = rng.uniform(-u.tc_offset_k, u.tc_offset_k, (n_draws, ns)) if "tc" in c else np.zeros((n_draws, ns))
    dx = rng.uniform(-u.depth_m, u.depth_m, (n_draws, ns)) if "depth" in c else np.zeros((n_draws, ns))
    fk = rng.uniform(-u.k_rel, u.k_rel, n_draws) if "k" in c else np.zeros(n_draws)
    frc = rng.uniform(-u.rhocp_rel, u.rhocp_rel, n_draws) if "rhocp" in c else np.zeros(n_draws)
    return a, dx, fk, frc


def _blocks(idx, gap):
    """Split sorted unique indices into runs separated by more than `gap` samples."""
    cut = np.flatnonzero(np.diff(idx) > gap) + 1
    return np.split(idx, cut)


def monte_carlo(T, dt, indices, inputs: InputUncertainty, n_draws=2000, depths=DEFAULT_DEPTHS_M, future_steps=3,
                k=K_CU, rho=RHO_CU, cp=CP_CU, seed=0, method="linearized", **sfsm_kw) -> dict[str, np.ndarray]:
    """Monte Carlo draws of the linear-fit and inverse heat fluxes (W/cm2) at the samples `indices`.

    T (n, m): temperatures deepest first at a uniform interval dt. Returns a dict with
      indices                       the sorted unique sample indices
      linear, inverse               (n_draws, len(indices)) draws
      linear_base, inverse_base     (len(indices),) values without perturbation
    Functions of the draws (a ratio of two events, the difference between the methods, a peak over a window) are
    computed by the caller on the draws, which keeps the correlations between samples and between methods.
    """
    z = check_depths(depths)
    T = np.atleast_2d(np.asarray(T, dtype=float))
    n, ns = T.shape
    idx = np.unique(np.asarray(indices, dtype=int))
    if idx[0] < 1 or idx[-1] >= n:
        raise ValueError("indices must lie in 1..n-1.")
    rng = np.random.default_rng(seed)
    a, dx, fk, frc = _draw(rng, n_draws, ns, inputs)
    sig = np.broadcast_to(np.asarray(inputs.noise_std_k, dtype=float), (ns,))
    noise = "noise" in inputs.components and np.any(sig > 0)
    kw = dict(future_steps=future_steps, **sfsm_kw)
    base_inv = sequential_function_specification(T, dt, z, k=k, rho=rho, cp=cp, **kw)["heat_flux"]
    base_lin = linear_fit(T, z, k)["heat_flux"]
    out = dict(indices=idx, linear_base=base_lin[idx], inverse_base=base_inv[idx])

    def lin_draws(Tw):                                           # Tw (n_draws, len, ns): exact linear fit per draw
        zd = z[None, :] + dx
        zc = zd - zd.mean(axis=1, keepdims=True)
        Tc = Tw - Tw.mean(axis=2, keepdims=True)
        g = np.einsum("dij,dj->di", Tc, zc) / np.sum(zc ** 2, axis=1)[:, None]
        return k * (1 + fk)[:, None] * g / 1e4

    if method == "full":
        q_lin = np.zeros((n_draws, len(idx)))
        q_inv = np.zeros((n_draws, len(idx)))
        for d in range(n_draws):
            e = rng.normal(0.0, 1.0, (n, ns)) * sig[None, :] if noise else 0.0
            Td = T + a[d][None, :] + e
            q_inv[d] = sequential_function_specification(Td, dt, z + dx[d], k=k * (1 + fk[d]),
                                                         rho=rho * (1 + frc[d]), cp=cp, **kw)["heat_flux"][idx]
            q_lin[d] = k * (1 + fk[d]) * linear_fit(Td[idx], z + dx[d])["gradient"] / 1e4
        out.update(linear=q_lin, inverse=q_inv)
        return out
    if method != "linearized":
        raise ValueError("method must be 'linearized' or 'full'.")

    # sensitivities of the inverse estimate
    off = np.zeros((ns, n))
    for j in range(ns):
        e = np.zeros_like(T)
        e[:, j] = 1.0
        off[j] = sequential_function_specification(e, dt, z, k=k, rho=rho, cp=cp, **kw)["heat_flux"]
    pos = np.zeros((ns, n))
    if "depth" in inputs.components and inputs.depth_m > 0:
        hz = 0.5 * inputs.depth_m
        for j in range(ns):
            zp = z.copy()
            zp[j] += hz
            pos[j] = (sequential_function_specification(T, dt, zp, k=k, rho=rho, cp=cp, **kw)["heat_flux"]
                      - base_inv) / hz
    dk = drc = np.zeros(n)
    if "k" in inputs.components and inputs.k_rel > 0:
        dk = (sequential_function_specification(T, dt, z, k=k * 1.01, rho=rho, cp=cp, **kw)["heat_flux"]
              - base_inv) / 0.01
    if "rhocp" in inputs.components and inputs.rhocp_rel > 0:
        drc = (sequential_function_specification(T, dt, z, k=k, rho=rho * 1.01, cp=cp, **kw)["heat_flux"]
               - base_inv) / 0.01
    q_inv = (base_inv[idx][None, :] + a @ off[:, idx] + dx @ pos[:, idx] + fk[:, None] * dk[idx][None, :]
             + frc[:, None] * drc[idx][None, :])
    Tw = np.broadcast_to(T[idx][None, :, :] + a[:, None, :], (n_draws, len(idx), ns)).copy()
    if noise:
        h, lead = impulse_response(dt, z, future_steps, k=k, rho=rho, cp=cp, **sfsm_kw)
        L = h.shape[1]
        if idx[0] < L or idx[-1] > n - 1 - lead:
            warnings.warn("Some indices lie within the impulse-response length of the record ends; the noise "
                          "response there is the interior (stationary) value.", stacklevel=2)
        col = 0
        for blk in _blocks(idx, L + lead):
            i0, i1 = blk[0], blk[-1]
            span = i1 - i0 + 1
            e = rng.normal(0.0, 1.0, (n_draws, span + L - 1, ns)) * sig[None, None, :]   # samples i0+lead-L+1 .. i1+lead
            pick = blk - i0
            resp = np.zeros((n_draws, span))
            for j in range(ns):
                resp += fftconvolve(e[:, :, j], h[j][None, :], axes=1)[:, L - 1:L - 1 + span]
            q_inv[:, col:col + len(blk)] += resp[:, pick]
            Tw[:, col:col + len(blk), :] += e[:, pick + L - 1 - lead, :]
            col += len(blk)
    out.update(linear=lin_draws(Tw), inverse=q_inv)
    return out
