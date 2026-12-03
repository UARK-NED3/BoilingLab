"""Synthetic thermocouple data from a known surface heat flux, for verifying the reductions.

Truth model. A copper rod with an adiabatic bottom, resolved with dz = 0.1 mm and implicit Euler at 1 ms. The grid,
step and lower boundary differ from the inverse model, so a test does not reuse the estimator's own discretization.
The rod length sets how much heat the block stores below the sensors; choose it to match the block of interest.

Measurement model. The rod temperatures at the sensor depths pass through an optional first-order sensor lag, are
sampled every dt, and receive optional Gaussian noise.
"""
from __future__ import annotations

import numpy as np
from scipy.linalg import solve_banded

from .conduction import CP_CU, K_CU, RHO_CU

DZ = 1.0e-4
H = 1.0e-3


def pulse(q0, amplitude, t_peak, width):
    """Surface flux q0 + A exp(-(t - t_p)^2 / (2 w^2)) in W/cm2, as a boundary condition bc(t, Ts)."""
    def bc(t, Ts):
        return (q0 + amplitude * np.exp(-0.5 * ((t - t_peak) / width) ** 2)) * 1e4, 0.0
    return bc


def constant(q0):
    def bc(t, Ts):
        return q0 * 1e4, 0.0
    return bc


def truth(t_end, T0, bc, sensor_depths, rod_length=0.05, k=K_CU, rho=RHO_CU, cp=CP_CU, z_out=()):
    """Fine forward solution from a uniform initial temperature T0.

    bc(t, Ts) -> (q, dq/dTs): surface flux leaving the copper (W/m2) and its derivative (W/(m2 K)).
    Returns dict(t, surface_temperature, heat_flux (W/cm2, mean over each 1 ms step), sensors (nt, m),
    conducted_flux (nt, len(z_out)) in W/cm2 toward the surface at the depths z_out).
    """
    N = int(round(rod_length / DZ))
    n = N + 1
    cap = np.full(n, DZ)
    cap[0] = cap[-1] = DZ / 2
    g = k / (rho * cp) / DZ
    lo = g / cap[1:]
    up = g / cap[:-1]
    main = -(np.r_[0.0, lo] + np.r_[up, 0.0])
    rc0 = 1.0 / (rho * cp * cap[0])
    nt = int(round(t_end / H))
    T = np.full(n, float(T0))
    ab = np.zeros((3, n))
    ab[0, 1:] = -H * up
    ab[2, :-1] = -H * lo
    js = [min(int(zs // DZ), N - 1) for zs in sensor_depths]
    fs = [(zs - j * DZ) / DZ for zs, j in zip(sensor_depths, js)]
    jo = [int(round(zo / DZ)) for zo in z_out]
    t = np.arange(nt + 1) * H
    S = np.zeros((nt + 1, len(sensor_depths)))
    Q = np.zeros(nt + 1)
    Ts = np.zeros(nt + 1)
    QZ = np.zeros((nt + 1, len(jo)))

    def record(i, T, q):
        S[i] = [T[j] * (1 - f) + T[j + 1] * f for j, f in zip(js, fs)]
        Ts[i] = T[0]
        Q[i] = q
        QZ[i] = [k * (T[j + 1] - T[j - 1]) / (2 * DZ) for j in jo]

    record(0, T, bc(0.0, T[0])[0])
    for i in range(1, nt + 1):
        q, dq = bc(t[i - 1], T[0])
        ab[1] = 1.0 - H * main
        ab[1, 0] += H * dq * rc0
        rhs = T.copy()
        rhs[0] -= H * (q - dq * T[0]) * rc0
        T_old = T[0]
        T = solve_banded((1, 1), ab, rhs)
        record(i, T, q + dq * (T[0] - T_old))
    return dict(t=t, surface_temperature=Ts, heat_flux=Q / 1e4, sensors=S, conducted_flux=QZ / 1e4)


def measure(truth_out, dt, noise_std=0.0, lag=0.0, t0=None, seed=0):
    """Sample the sensors every dt from t0 (default dt), after an optional first-order lag (s), with Gaussian noise."""
    t, S = truth_out["t"], truth_out["sensors"].copy()
    if lag > 0:
        a = np.exp(-H / lag)
        for i in range(1, len(t)):
            S[i] = a * S[i - 1] + (1 - a) * S[i]
    t0 = dt if t0 is None else t0
    tk = np.arange(t0, t[-1] + 1e-9, dt)
    Y = S[np.round(tk / H).astype(int)]
    sig = np.broadcast_to(np.asarray(noise_std, dtype=float), (S.shape[1],))
    if np.any(sig > 0):
        Y = Y + np.random.default_rng(seed).normal(0.0, 1.0, Y.shape) * sig[None, :]
    return tk, Y


def interval_mean(truth_out, tk, dt):
    """Mean surface flux over (t_k - dt, t_k], the quantity the sequential estimate represents (W/cm2)."""
    t, Q = truth_out["t"], truth_out["heat_flux"]
    c = np.r_[0.0, np.cumsum(Q[1:] * H)]
    i1 = np.round(np.asarray(tk) / H).astype(int)
    i0 = np.clip(np.round((np.asarray(tk) - dt) / H).astype(int), 0, None)
    return (c[i1] - c[i0]) / dt


def benchmark(dt=0.35, rod_length=0.05):
    """Print the synthetic benchmarks quoted in docs/ihcp.md (default geometry, constant copper properties)."""
    from .conduction import DEFAULT_DEPTHS_M as Z, linear_fit, storage_number, storage_r2_deficit
    from .inverse import impulse_response, sfsm

    n = 200
    print(f"Default depths (mm): {np.round(Z * 1e3, 4)}; dt = {dt} s")
    T = 110 + 80e4 / K_CU * Z[None, :] + np.zeros((n, 1))
    print(f"1. Steady profile, 80 W/cm2: |q_inv/q - 1| max {np.nanmax(np.abs(sfsm(T, dt)['heat_flux'][1:] / 80 - 1)):.1e}")
    w_lin = np.array([linear_fit(np.eye(4)[j][None, :])["heat_flux"][0] for j in range(4)])
    print(f"2. Flux change per +1 K on T1..T4 (W/cm2): linear fit {np.round(w_lin, 2)}")
    for r in (1, 2, 3, 5):
        w = np.array([sfsm(np.where(np.arange(4) == j, 1.0, 0.0)[None, :].repeat(n, 0), dt, future_steps=r)
                      ["heat_flux"][-1] for j in range(4)])
        h, _ = impulse_response(dt, future_steps=r)
        print(f"   r = {r}: inverse {np.round(w, 2)}; std for independent uniform +-1 K offsets "
              f"{np.linalg.norm(w) / np.sqrt(3):.2f} (linear fit {np.linalg.norm(w_lin) / np.sqrt(3):.2f}); "
              f"std for 0.05 K white noise {0.05 * np.sqrt(np.sum(h ** 2)):.3f} (linear fit {0.05 * np.linalg.norm(w_lin):.3f})")
    tr = truth(45, 150.0, constant(60.0), list(Z), rod_length=rod_length)
    tk, Y = measure(tr, dt)
    lf = linear_fit(Y)
    i = int(np.searchsorted(tk, 40.0))
    Pi = storage_number(tk, lf["surface_temperature"], lf["heat_flux"])
    print(f"3. Uniform cooling, 60 W/cm2 leaving a {rod_length * 1e3:.0f} mm rod, t = {tk[i]:.2f} s: linear fit "
          f"{lf['heat_flux'][i]:.2f} (R2 {lf['r2'][i]:.5f}, Pi {Pi[i]:.3f}, predicted 1 - R2 {storage_r2_deficit(Pi[i]):.2e}), "
          f"inverse r = 3 {sfsm(Y, dt)['heat_flux'][i]:.2f} W/cm2")
    print("4. Peak error of the inverse estimate for Gaussian pulses of 50 W/cm2 on 50 W/cm2 (noise-free):")
    for wid in (0.25, 0.5, 1.0, 2.0, 5.0):
        tr = truth(45, 150.0, pulse(50, 50, 30.0, wid), list(Z), rod_length=rod_length)
        tk, Y = measure(tr, dt)
        win = tk > 15
        qt = interval_mean(tr, tk, dt)[win].max()
        errs = [sfsm(Y, dt, future_steps=r)["heat_flux"][win].max() / qt - 1 for r in (1, 2, 3, 5)]
        print(f"   w = {wid:4.2f} s: r = 1, 2, 3, 5: " + ", ".join(f"{e:+.1%}" for e in errs))


if __name__ == "__main__":
    benchmark()
