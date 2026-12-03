"""Steady (linear-fit) reduction of the embedded thermocouples and the transient storage diagnostics.

Coordinates. All functions in this package use the depth z below the boiling surface (z = 0 at the surface, positive
into the copper). The thermocouple columns are ordered deepest first (T_1 = lowest thermocouple), as in the BoilingLab
schema `Thermo-couple_1..4`. BoilingLab positions x (measured upward from the lowest thermocouple) convert as
z = x_s - x; see `depths_from_boilinglab`.

Sign. Heat flux is positive toward the boiling surface: q'' = k dT/dz.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import savgol_filter

K_CU = 392.0          # W/(m K), constant conductivity used by the BoilingLab single-case workflow
RHO_CU = 8960.0       # kg/m3
CP_CU = 385.0         # J/(kg K)

# Flat copper geometry of docs/data_reduction.md (x from the lowest thermocouple, surface at x_s).
TC_LOCATION_M = np.array([0.0, 2.54, 5.08, 7.62]) * 1e-3
SURFACE_LOCATION_FLAT_CU_M = 13.1826e-3


def check_depths(depths) -> np.ndarray:
    z = np.asarray(depths, dtype=float)
    if z.ndim != 1 or len(z) < 2:
        raise ValueError("At least two thermocouple depths are needed.")
    if np.any(z <= 0) or np.any(np.diff(z) >= 0):
        raise ValueError("Depths must be positive and ordered deepest first (strictly decreasing).")
    return z


def depths_from_boilinglab(tc_location_m=TC_LOCATION_M, surface_location_m=SURFACE_LOCATION_FLAT_CU_M) -> np.ndarray:
    """Depths below the surface (m), deepest first, from BoilingLab positions x and surface location x_s."""
    return check_depths(float(surface_location_m) - np.asarray(tc_location_m, dtype=float))


DEFAULT_DEPTHS_M = depths_from_boilinglab()


def linear_fit(T, depths=DEFAULT_DEPTHS_M, k=K_CU) -> dict[str, np.ndarray]:
    """Least-squares line through the thermocouples at every sample.

    T (n, m): temperatures (C) ordered deepest first at `depths` (m).
    Returns a dict of arrays (n,):
      heat_flux            W/cm2, k dT/dz; equals the conducted flux at the array centroid in a transient
      surface_temperature  C, line extrapolated to z = 0
      r2                   coefficient of determination of the line
      gradient             dT/dz, K/m
      residual_std         s = sqrt(SSR / (m - 2)), K (NaN for m = 2)
    """
    z = check_depths(depths)
    T = np.atleast_2d(np.asarray(T, dtype=float))
    if T.shape[1] != len(z):
        raise ValueError("The number of temperature columns must equal the number of depths.")
    dz = z - z.mean()
    Tm = T.mean(axis=1)
    g = (T - Tm[:, None]) @ dz / np.sum(dz ** 2)
    fit = Tm[:, None] + g[:, None] * dz[None, :]
    ssr = np.sum((T - fit) ** 2, axis=1)
    sst = np.sum((T - Tm[:, None]) ** 2, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        r2 = 1.0 - ssr / sst
        s = np.sqrt(ssr / (len(z) - 2)) if len(z) > 2 else np.full(len(Tm), np.nan)
    return dict(heat_flux=k * g / 1e4, surface_temperature=Tm - g * z.mean(), r2=r2, gradient=g, residual_std=s)


def time_derivative(t, y, window=5, order=2) -> np.ndarray:
    """dy/dt by a Savitzky-Golay filter (`window` samples, polynomial `order`) on a uniform time base."""
    dt = float(np.median(np.diff(t)))
    return savgol_filter(np.asarray(y, dtype=float), window, order, deriv=1, delta=dt)


def storage_number(t, surface_temperature, heat_flux_w_cm2, depths=DEFAULT_DEPTHS_M, rho=RHO_CU, cp=CP_CU,
                   window=5) -> np.ndarray:
    """Pi = rho c_p z_c |dT_s/dt| / q''.

    The heat stored or released per unit time in the copper between the surface and the array centroid z_c, relative
    to the flux passed in. With the linear-fit flux q''_c (the conducted flux at z_c) and a uniform rate of temperature
    change, the surface flux is q''_s = q''_c (1 + Pi) while the copper cools and q''_c (1 - Pi) while it heats, so Pi
    is the relative error of the linear fit.
    """
    zc = float(np.mean(check_depths(depths)))
    rate = time_derivative(t, surface_temperature, window)
    with np.errstate(invalid="ignore", divide="ignore"):
        return rho * cp * zc * np.abs(rate) / (np.abs(np.asarray(heat_flux_w_cm2, dtype=float)) * 1e4)


def storage_r2_deficit(Pi, depths=DEFAULT_DEPTHS_M) -> np.ndarray:
    """1 - R^2 of the linear fit caused by transient storage alone, to leading order in Pi.

    For a uniform rate of temperature change, the profile in the copper is T = T_s + g z - c z^2 with
    c / g = Pi / (2 z_c). The best line through the sensors leaves the residual of the z^2 term, so
    1 - R^2 = (Pi / (2 z_c))^2 * SSR(z^2 | 1, z) / sum (z - z_c)^2. For four equally spaced sensors (spacing D) this is
    (Pi^2 / 5) (D / z_c)^2.
    The deficit is quadratic in Pi while the flux error is linear in Pi, so a high R^2 does not bound the storage error.
    """
    z = check_depths(depths)
    zc = z.mean()
    u = z - zc
    A = np.column_stack([np.ones_like(u), u])
    w = u ** 2
    res = w - A @ np.linalg.lstsq(A, w, rcond=None)[0]
    return (np.asarray(Pi, dtype=float) / (2 * zc)) ** 2 * np.sum(res ** 2) / np.sum(u ** 2)
