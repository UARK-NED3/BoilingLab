"""Inverse heat conduction: surface heat flux and temperature from the embedded thermocouples.

Model. One-dimensional conduction in the copper between the boiling surface (z = 0) and the deepest thermocouple
(z = z_1), with constant properties:

    rho c_p dT/dt = k d2T/dz2,   -k dT/dz|_0 = -q''_s(t),   T(z_1, t) = T_1(t)  (measured, Dirichlet)

The deepest thermocouple is the lower boundary, so the model needs no assumption about the block below it. The
remaining thermocouples are the measurements that the surface flux must reproduce.

Estimator. Beck's sequential function specification method (Beck, Blackwell and St. Clair 1985): at each sample the
surface flux is held constant over r future sample intervals and chosen to minimize the squared misfit of the model to
the measured temperatures over those intervals; the state is then advanced by one interval. r = 1 is the exact
(unregularized) inverse; larger r reduces the amplification of measurement noise and smooths flux changes faster
than about r sample intervals (a bias that the synthetic tests quantify).

Discretization. Finite volumes on N + 1 nodes (half cells at the ends), implicit Euler with `nsub` sub-steps per
sample interval; the bottom temperature is interpolated linearly in time between samples.

Initial state. The first sample is assumed quasi-steady: the profile starts as the least-squares line through the
thermocouples. Start the record in a steady period, or discard the first few diffusion times sqrt(z_1^2 / alpha).

The estimator is linear in the temperatures, so the response to any perturbation of the data (an offset, noise)
is the estimator applied to the perturbation alone. `uncertainty.py` uses this property.
"""
from __future__ import annotations

import numpy as np
from scipy.sparse import diags, identity
from scipy.sparse.linalg import factorized

from .conduction import CP_CU, DEFAULT_DEPTHS_M, K_CU, RHO_CU, check_depths


class Rod:
    """1D finite-volume conduction from the surface (z = 0) to z = L with a prescribed bottom temperature.

    Unknowns are the nodes j = 0..N-1; node N carries the bottom temperature. Surface flux q (W/m2) is positive
    leaving the copper through the surface.
    """

    def __init__(self, length, n_cells, dt, nsub, sensor_depths, k=K_CU, rho=RHO_CU, cp=CP_CU):
        self.N, self.dt, self.nsub = int(n_cells), float(dt), int(nsub)
        dz = length / self.N
        self.h = self.dt / self.nsub
        alpha = k / (rho * cp)
        n = self.N
        cap = np.full(n, dz)
        cap[0] = dz / 2
        g = alpha / dz
        lo = g / cap[1:]                                   # coefficient of T_{j-1} in row j
        up = g / cap[:-1]                                  # coefficient of T_{j+1} in row j
        main = -(np.r_[0.0, lo] + g / cap)                 # every unknown node links to node j + 1
        A = diags([lo, main, up], [-1, 0, 1], format="csc")
        self._solve = factorized((identity(n, format="csc") - self.h * A).tocsc())
        self.n = n
        self.b_bottom = np.zeros(n)
        self.b_bottom[-1] = g / cap[-1]
        self.b_flux = np.zeros(n)
        self.b_flux[0] = -1.0 / (rho * cp * cap[0])
        self.z = np.arange(self.N + 1) * dz
        self.W = np.zeros((len(sensor_depths), self.N + 1))
        for s, zs in enumerate(sensor_depths):
            j = min(int(zs // dz), self.N - 1)
            f = (zs - j * dz) / dz
            self.W[s, j] += 1 - f
            self.W[s, j + 1] += f

    def step(self, T, q, T_bottom_start=0.0, T_bottom_end=0.0):
        """Advance one sample interval with constant surface flux q (W/m2); bottom temperature ramps linearly."""
        for i in range(1, self.nsub + 1):
            Tb = T_bottom_start + (T_bottom_end - T_bottom_start) * i / self.nsub
            T = self._solve(T + self.h * (self.b_bottom * Tb + self.b_flux * q))
        return T

    def sensors(self, T, T_bottom=0.0):
        return self.W @ np.append(T, T_bottom)


def sequential_function_specification(T, dt, depths=DEFAULT_DEPTHS_M, future_steps=3, n_cells=52, nsub=5,
                                      k=K_CU, rho=RHO_CU, cp=CP_CU) -> dict[str, np.ndarray]:
    """Surface heat flux and temperature by Beck's sequential function specification.

    T (n, m): temperatures (C) at a uniform interval dt (s), deepest first at `depths` (m); column 0 is the lower
    boundary and columns 1..m-1 are fitted.
    Returns a dict of arrays:
      heat_flux                  (n,) W/cm2, mean surface flux over (t_{i-1}, t_i]; NaN at i = 0
      surface_temperature        (n,) C
      model_sensor_temperatures  (n, m-1) C, model at the fitted sensors after each step
    """
    z = check_depths(depths)
    T = np.atleast_2d(np.asarray(T, dtype=float))
    if T.shape[1] != len(z):
        raise ValueError("The number of temperature columns must equal the number of depths.")
    if not np.all(np.isfinite(T)):
        raise ValueError("Temperatures must be finite; fill or trim gaps before the inverse analysis.")
    r = int(future_steps)
    if r < 1:
        raise ValueError("future_steps must be at least 1.")
    rod = Rod(z[0], n_cells, dt, nsub, z[1:], k=k, rho=rho, cp=cp)
    n, ns = T.shape[0], T.shape[1] - 1
    Tb, Y = T[:, 0], T[:, 1:]
    state = np.polyval(np.polyfit(z, T[0], 1), rod.z[:-1])
    phi = np.zeros((r, ns))                            # sensitivity of the sensors to a unit flux held r steps
    Z = np.zeros(rod.n)
    for i in range(r):
        Z = rod.step(Z, 1.0)
        phi[i] = rod.sensors(Z)
    q = np.full(n, np.nan)
    Ts = np.full(n, np.nan)
    Yhat = np.full((n, ns), np.nan)
    Ts[0] = state[0]
    Yhat[0] = rod.sensors(state, Tb[0])
    for i in range(n - 1):
        m = min(r, n - 1 - i)
        Z = state.copy()
        y0 = np.zeros((m, ns))
        for j in range(m):                             # free response with zero surface flux
            Z = rod.step(Z, 0.0, Tb[i + j], Tb[i + j + 1])
            y0[j] = rod.sensors(Z, Tb[i + j + 1])
        q[i + 1] = np.sum(phi[:m] * (Y[i + 1:i + 1 + m] - y0)) / np.sum(phi[:m] ** 2)
        state = rod.step(state, q[i + 1], Tb[i], Tb[i + 1])
        Ts[i + 1] = state[0]
        Yhat[i + 1] = rod.sensors(state, Tb[i + 1])
    return dict(heat_flux=q / 1e4, surface_temperature=Ts, model_sensor_temperatures=Yhat)


sfsm = sequential_function_specification


def impulse_response(dt, depths=DEFAULT_DEPTHS_M, future_steps=3, tol=1e-10, max_len=4000, **kw):
    """Response of the estimated flux (W/cm2) to a unit (1 K) impulse on each thermocouple.

    Returns (h, lead): h (m, L) with h[j, l] the flux change at sample i0 + l - lead for a 1 K error on sensor j at
    sample i0 alone. L is the length after which |h| stays below tol * max|h|. In the interior of a record (more than
    `lead` samples from its end and L samples from its start), the flux response to a noise sequence e_j is the
    convolution of e_j with h[j].
    """
    z = check_depths(depths)
    lead = int(future_steps) + 2
    i0 = lead + 5
    n_after = 200
    while True:
        n = i0 + n_after
        h = np.zeros((len(z), n - i0 + lead))
        for j in range(len(z)):
            e = np.zeros((n, len(z)))
            e[i0, j] = 1.0
            q = sequential_function_specification(e, dt, z, future_steps, **kw)["heat_flux"]
            h[j] = np.nan_to_num(q[i0 - lead:])
        keep = np.flatnonzero(np.abs(h).max(axis=0) > tol * np.abs(h).max())
        if keep[-1] < h.shape[1] - 3 * lead or n_after >= max_len:   # decayed before the end effects of the record
            return h[:, :keep[-1] + 1], lead
        n_after *= 2
