"""Surface heat flux of one test by the linear fit and by the inverse analysis (IHCP), with optional uncertainty.

Input: a case folder that holds Temperature.lvm (BoilingLab schema), or a CSV with a time column and the four
thermocouple columns (deepest first). Output, in --output-dir:
  ihcp_timeseries.csv   time, thermocouples, linear-fit flux/surface temperature/R2, inverse flux/surface temperature,
                        storage number Pi, and the 1 - R2 that storage alone would produce
  ihcp_uncertainty.csv  (with --uncertainty-times) U95 of both fluxes at the requested times, Monte Carlo and
                        regression-residual
  ihcp_summary.json     settings and the time-base check
  ihcp_overview.png     (with --plot)

Example:
    python scripts/run_ihcp_analysis.py --input <case folder> --output-dir <dir> --plot
    python scripts/run_ihcp_analysis.py --input <case folder> --output-dir <dir> --uncertainty-times 120.5 188.0 \
        --tc-offset-k 1.0 --noise-std-k 0.03 --depth-uncertainty-mm 0.045 --k-rel 0.02 --rhocp-rel 0.05
The uncertainty inputs have no defaults; take them from the sensor calibration, the drilling and sensor diameters, and
the property source of the block being analyzed.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

try:
    from . import ihcp
except ImportError:
    import ihcp  # type: ignore[no-redef]

TC_COLUMNS = [f"Thermo-couple_{j}" for j in range(1, 5)]


def load_temperatures(path: Path, time_column: str, tc_columns: list[str]):
    if path.is_dir():
        try:
            from .run_single_case_demo import read_lvm, standardize_temperature_columns
        except ImportError:
            from run_single_case_demo import read_lvm, standardize_temperature_columns  # type: ignore[no-redef]
        frame = standardize_temperature_columns(read_lvm(path, "Temperature.lvm"))
    else:
        frame = pd.read_csv(path)
    missing = [c for c in [time_column, *tc_columns] if c not in frame.columns]
    if missing:
        raise ValueError(f"Missing columns: {missing}")
    frame = frame[[time_column, *tc_columns]].dropna()
    return frame[time_column].to_numpy(float), frame[tc_columns].to_numpy(float)


def uniform_time_base(t, T):
    """Return (t, T, dt, note) on a uniform interval: native samples for a held time base, else interpolation."""
    d = np.diff(t)
    if np.mean(np.all(np.diff(T, axis=0) == 0, axis=1)) > 0.3:
        tk, Tk, dt = ihcp.native_samples(t, T)
        return tk, Tk, dt, "held time base: acquisition samples recovered"
    dt = float(np.median(d))
    jitter = float(np.max(np.abs(d - dt)) / dt)
    if jitter <= 0.05:
        return t, T, dt, f"uniform (max jitter {jitter:.3f} of the interval)"
    tu = np.arange(t[0], t[-1] + 1e-9, dt)
    Tu = np.column_stack([np.interp(tu, t, T[:, j]) for j in range(T.shape[1])])
    return tu, Tu, dt, f"non-uniform (max jitter {jitter:.3f}); interpolated to the median interval"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", type=Path, required=True, help="Case folder with Temperature.lvm, or a CSV file.")
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--time-column", default="Time (sec)")
    p.add_argument("--tc-columns", nargs=4, default=TC_COLUMNS, help="Thermocouple columns, deepest first.")
    p.add_argument("--tc-locations-mm", nargs=4, type=float, default=list(ihcp.TC_LOCATION_M * 1e3),
                   help="Positions above the lowest thermocouple (mm), as in docs/data_reduction.md.")
    p.add_argument("--surface-location-mm", type=float, default=ihcp.SURFACE_LOCATION_FLAT_CU_M * 1e3)
    p.add_argument("--k", type=float, default=ihcp.K_CU, help="W/(m K)")
    p.add_argument("--rho", type=float, default=ihcp.RHO_CU, help="kg/m3")
    p.add_argument("--cp", type=float, default=ihcp.CP_CU, help="J/(kg K)")
    p.add_argument("--future-steps", type=int, default=3, help="r of the sequential function specification.")
    p.add_argument("--offset-correction", action="store_true",
                   help="Remove the thermocouple disagreement found in quasi-steady samples (docs/ihcp.md).")
    p.add_argument("--uncertainty-times", nargs="+", type=float, help="Times (s) at which to report U95.")
    p.add_argument("--tc-offset-k", type=float)
    p.add_argument("--noise-std-k", nargs="+", type=float, help="One value, or one per thermocouple.")
    p.add_argument("--depth-uncertainty-mm", type=float)
    p.add_argument("--k-rel", type=float)
    p.add_argument("--rhocp-rel", type=float)
    p.add_argument("--n-draws", type=int, default=2000)
    p.add_argument("--plot", action="store_true")
    return p


def main(argv=None) -> None:
    parser = build_parser()
    a = parser.parse_args(argv)
    unc_args = (a.tc_offset_k, a.noise_std_k, a.depth_uncertainty_mm, a.k_rel, a.rhocp_rel)
    if a.uncertainty_times and any(v is None for v in unc_args):
        parser.error("--uncertainty-times needs --tc-offset-k, --noise-std-k, --depth-uncertainty-mm, --k-rel and "
                     "--rhocp-rel.")
    z = ihcp.depths_from_boilinglab(np.array(a.tc_locations_mm) * 1e-3, a.surface_location_mm * 1e-3)
    t, T, dt, note = uniform_time_base(*load_temperatures(a.input, a.time_column, a.tc_columns))
    T_raw = T
    if a.offset_correction:
        T, coef, _ = ihcp.offset_correction(t, T, z)
    lf = ihcp.linear_fit(T_raw, z, a.k)
    inv = ihcp.sfsm(T, dt, z, a.future_steps, k=a.k, rho=a.rho, cp=a.cp)
    Pi = ihcp.storage_number(t, lf["surface_temperature"], lf["heat_flux"], z, a.rho, a.cp)
    out = pd.DataFrame({"time_s": t, **{f"T{j + 1}_C": T_raw[:, j] for j in range(4)},
                        "q_linear_W_cm2": lf["heat_flux"], "Ts_linear_C": lf["surface_temperature"],
                        "r2_linear": lf["r2"], "q_ihcp_W_cm2": inv["heat_flux"], "Ts_ihcp_C": inv["surface_temperature"],
                        "storage_number": Pi, "r2_deficit_from_storage": ihcp.storage_r2_deficit(Pi, z)})
    a.output_dir.mkdir(parents=True, exist_ok=True)
    out.to_csv(a.output_dir / "ihcp_timeseries.csv", index=False)
    summary = dict(input=str(a.input), samples=len(t), interval_s=dt, time_base=note, depths_mm=list(z * 1e3),
                   k=a.k, rho=a.rho, cp=a.cp, future_steps=a.future_steps, offset_correction=a.offset_correction)
    if a.offset_correction:
        summary["offset_correction_coefficients"] = coef.tolist()
    if a.uncertainty_times:
        idx = np.array([int(np.argmin(np.abs(t - ti))) for ti in a.uncertainty_times])
        u = ihcp.InputUncertainty(a.tc_offset_k, a.noise_std_k if len(a.noise_std_k) > 1 else a.noise_std_k[0],
                                  a.depth_uncertainty_mm * 1e-3, a.k_rel, a.rhocp_rel)
        mc = ihcp.monte_carlo(T, dt, idx, u, a.n_draws, z, a.future_steps, a.k, a.rho, a.cp)
        pos = np.searchsorted(mc["indices"], idx)
        ru = ihcp.regression_uncertainty(T_raw, z, a.k)
        pd.DataFrame({"time_s": t[idx], "q_linear_W_cm2": lf["heat_flux"][idx],
                      "U95_linear_MC": ihcp.half_width(mc["linear"])[pos],
                      "U95_linear_regression_residual": ru["U_heat_flux"][idx],
                      "q_ihcp_W_cm2": inv["heat_flux"][idx], "U95_ihcp_MC": ihcp.half_width(mc["inverse"])[pos],
                      }).to_csv(a.output_dir / "ihcp_uncertainty.csv", index=False)
        summary["uncertainty_inputs"] = dict(tc_offset_k=a.tc_offset_k, noise_std_k=a.noise_std_k,
                                             depth_mm=a.depth_uncertainty_mm, k_rel=a.k_rel, rhocp_rel=a.rhocp_rel,
                                             n_draws=a.n_draws)
    (a.output_dir / "ihcp_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if a.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(3, 1, figsize=(7, 7), sharex=True)
        for j in range(4):
            ax[0].plot(t, T_raw[:, j], lw=0.8, label=f"T{j + 1}")
        ax[0].plot(t, inv["surface_temperature"], "k", lw=1, label="surface, IHCP")
        ax[0].set_ylabel("Temperature (°C)")
        ax[0].legend(fontsize=7, ncol=5)
        ax[1].plot(t, lf["heat_flux"], lw=0.8, label="linear fit (array centroid)")
        ax[1].plot(t, inv["heat_flux"], lw=0.8, label=f"IHCP surface, r = {a.future_steps}")
        ax[1].set_ylabel("q'' (W/cm²)")
        ax[1].legend(fontsize=7)
        ax[2].plot(t, lf["r2"], lw=0.8, label="R² of the linear fit")
        ax[2].plot(t, 1 - ihcp.storage_r2_deficit(Pi, z), lw=0.8, label="R² if storage were the only departure")
        ax[2].set_ylabel("R²")
        ax[2].set_xlabel("Time (s)")
        ax[2].legend(fontsize=7)
        fig.tight_layout()
        fig.savefig(a.output_dir / "ihcp_overview.png", dpi=200)
        plt.close(fig)


if __name__ == "__main__":
    main()
