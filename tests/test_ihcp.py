import unittest
import warnings

import numpy as np
import pandas as pd
from scipy.signal import fftconvolve

from scripts.ihcp import (
    DEFAULT_DEPTHS_M,
    K_CU,
    InputUncertainty,
    depths_from_boilinglab,
    half_width,
    impulse_response,
    linear_fit,
    monte_carlo,
    native_samples,
    offset_correction,
    regression_uncertainty,
    sfsm,
    storage_number,
    storage_r2_deficit,
)
from scripts.ihcp import synthetic
from scripts.run_single_case_demo import (
    SURFACE_LOCATION_FLAT_CU_M,
    TC_LOCATION_M,
    compute_temperature_quantities,
)

DT = 0.35
Z = DEFAULT_DEPTHS_M


def steady_record(n=120, q=80.0, Ts=110.0):
    """Linear conduction profile, constant in time (W/cm2, C)."""
    return Ts + q * 1e4 / K_CU * Z[None, :] + np.zeros((n, 1))


class LinearFitTests(unittest.TestCase):
    def test_default_geometry_matches_single_case_runner(self):
        np.testing.assert_allclose(Z, SURFACE_LOCATION_FLAT_CU_M - TC_LOCATION_M)
        np.testing.assert_allclose(depths_from_boilinglab(), Z)

    def test_matches_single_case_runner(self):
        rng = np.random.default_rng(0)
        T = steady_record(50) + rng.normal(0, 0.2, (50, 4))
        frame = pd.DataFrame({"Time (sec)": np.arange(50) * DT, **{f"Thermo-couple_{j + 1}": T[:, j] for j in range(4)}})
        ref = compute_temperature_quantities(frame)
        lf = linear_fit(T)
        np.testing.assert_allclose(lf["heat_flux"], ref["heat_flux"], atol=1e-10)
        np.testing.assert_allclose(lf["surface_temperature"], ref["surface_temperature"], atol=1e-10)
        np.testing.assert_allclose(lf["r2"], ref["r2"], atol=1e-12)

    def test_storage_r2_deficit_for_equal_spacing(self):
        z = np.array([13.0, 10.0, 7.0, 4.0]) * 1e-3
        self.assertAlmostEqual(float(storage_r2_deficit(0.3, z)), 0.3 ** 2 / 5 * (3.0 / 8.5) ** 2, places=12)

    def test_depths_must_be_deepest_first(self):
        with self.assertRaises(ValueError):
            linear_fit(np.zeros((3, 4)), Z[::-1])


class InverseTests(unittest.TestCase):
    def test_steady_profile_returns_linear_fit_flux(self):
        T = steady_record()
        q_inv = sfsm(T, DT)["heat_flux"][1:]
        np.testing.assert_allclose(q_inv, 80.0, rtol=1e-9)
        np.testing.assert_allclose(linear_fit(T)["heat_flux"], 80.0, rtol=1e-12)

    def test_estimator_is_linear_in_the_temperatures(self):
        rng = np.random.default_rng(1)
        A, B = rng.normal(0, 1, (60, 4)), rng.normal(0, 1, (60, 4))
        lhs = sfsm(2.0 * A - 3.0 * B, DT)["heat_flux"]
        rhs = 2.0 * sfsm(A, DT)["heat_flux"] - 3.0 * sfsm(B, DT)["heat_flux"]
        np.testing.assert_allclose(lhs[1:], rhs[1:], atol=1e-9)

    def test_uniform_cooling_high_r2_but_storage_error(self):
        # Constant flux leaving a 50 mm rod: the copper cools at a uniform rate and the heat released between the
        # surface and the array centroid adds to the surface flux. R^2 stays above 0.999.
        truth = synthetic.truth(45, 150.0, synthetic.constant(60.0), list(Z), rod_length=0.05)
        tk, Y = synthetic.measure(truth, DT)
        lf = linear_fit(Y)
        q_inv = sfsm(Y, DT)["heat_flux"]
        i = int(np.searchsorted(tk, 40.0))
        self.assertGreater(lf["r2"][i], 0.999)
        self.assertLess(lf["heat_flux"][i] / 60.0 - 1, -0.15)
        self.assertLess(abs(q_inv[i] / 60.0 - 1), 0.005)
        Pi = storage_number(tk, lf["surface_temperature"], lf["heat_flux"])
        self.assertAlmostEqual(float(lf["heat_flux"][i] * (1 + Pi[i])), 60.0, delta=0.3)
        self.assertAlmostEqual(float(storage_r2_deficit(Pi[i])), 1 - lf["r2"][i], delta=0.05 * (1 - lf["r2"][i]))

    def test_pulse_recovery_and_regularization_bias(self):
        # Gaussian flux pulses of width w on 50 W/cm2. r future steps smooth changes faster than about r samples.
        for width, r, lo, hi in ((2.0, 3, -0.02, 0.01), (0.5, 3, -0.15, -0.05), (0.5, 1, -0.03, 0.03)):
            truth = synthetic.truth(40, 150.0, synthetic.pulse(50, 50, 25.0, width), list(Z), rod_length=0.05)
            tk, Y = synthetic.measure(truth, DT)
            win = tk > 15.0
            true_peak = synthetic.interval_mean(truth, tk, DT)[win].max()
            err = sfsm(Y, DT, future_steps=r)["heat_flux"][win].max() / true_peak - 1
            self.assertTrue(lo < err < hi, f"w = {width} s, r = {r}: peak error {err:+.3f}")
            self.assertLess(linear_fit(Y)["heat_flux"][win].max() / true_peak - 1, -0.2)

    def test_impulse_response_reproduces_noise_response(self):
        h, lead = impulse_response(DT)
        rng = np.random.default_rng(3)
        e = rng.normal(0, 1, (200, 4))
        direct = sfsm(e, DT)["heat_flux"]
        conv = sum(fftconvolve(e[:, j], h[j])[lead:lead + 200] for j in range(4))
        interior = np.arange(h.shape[1] + 5, 200 - lead - 1)
        np.testing.assert_allclose(conv[interior], direct[interior], atol=1e-6)


class CorrectionTests(unittest.TestCase):
    def test_offset_correction_keeps_linear_fit_and_removes_nonlinear_offsets(self):
        t = np.arange(600) * DT
        q = 40 + 30 * np.clip((t - 50) / 100, 0, 1)                     # slow ramps: quasi-steady throughout
        Ts = 105 + 10 * np.clip((t - 50) / 100, 0, 1)
        T_true = Ts[:, None] + q[:, None] * 1e4 / K_CU * Z[None, :]
        offsets = np.array([0.3, -0.2, 0.25, -0.1])
        T_corr, coef, mask = offset_correction(t, T_true + offsets[None, :])
        self.assertTrue(mask.all())
        np.testing.assert_allclose(linear_fit(T_corr)["heat_flux"], linear_fit(T_true + offsets)["heat_flux"], atol=1e-9)
        # the remaining error lies in span{1, z} (a common shift and a gradient change), which no in-situ check sees
        err = T_corr - T_true
        lf = linear_fit(err)
        np.testing.assert_allclose(err - (lf["surface_temperature"][:, None] + lf["gradient"][:, None] * Z[None, :]),
                                   0.0, atol=1e-9)

    def test_native_samples_from_held_time_base(self):
        tk = 0.2 + 0.35 * (np.arange(40) + 0.5)
        Tk = np.random.default_rng(0).normal(100, 1, (40, 4))
        t = np.arange(0.2, tk[-1] + 0.17, 0.01)
        held = Tk[np.clip(np.floor((t - 0.2) / 0.35).astype(int), 0, 39)]
        t_out, T_out, period = native_samples(t, held)
        self.assertAlmostEqual(period, 0.35, places=6)
        np.testing.assert_allclose(T_out, Tk[: len(T_out)])
        np.testing.assert_allclose(t_out, tk[: len(t_out)], atol=1e-6)


class UncertaintyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        truth = synthetic.truth(40, 150.0, synthetic.pulse(50, 50, 25.0, 1.0), list(Z), rod_length=0.05)
        cls.tk, cls.Y = synthetic.measure(truth, DT, noise_std=0.03)
        cls.idx = np.r_[np.arange(68, 76), np.arange(100, 106)]

    def test_regression_uncertainty(self):
        ru = regression_uncertainty(steady_record(5))
        self.assertAlmostEqual(ru["t_quantile"], 4.303, places=3)
        np.testing.assert_allclose(ru["U_heat_flux"], 0.0, atol=1e-9)

    def test_linearized_monte_carlo_matches_full_reruns(self):
        u = InputUncertainty(1.0, 0.0, 0.045e-3, 0.02, 0.05, components=("tc", "depth", "k", "rhocp"))
        a = monte_carlo(self.Y, DT, self.idx, u, n_draws=12, seed=7)
        b = monte_carlo(self.Y, DT, self.idx, u, n_draws=12, seed=7, method="full")
        np.testing.assert_allclose(a["linear"], b["linear"], atol=1e-9)
        self.assertLess(np.abs(a["inverse"] - b["inverse"]).max(), 0.05 * half_width(b["inverse"]).max())
        u_tc = InputUncertainty(1.0, 0.0, 0.0, 0.0, 0.0, components=("tc",))
        a = monte_carlo(self.Y, DT, self.idx, u_tc, n_draws=8, seed=3)
        b = monte_carlo(self.Y, DT, self.idx, u_tc, n_draws=8, seed=3, method="full")
        np.testing.assert_allclose(a["inverse"], b["inverse"], atol=1e-8)

    def test_noise_propagation_statistics(self):
        u = InputUncertainty(0.0, 0.03, 0.0, 0.0, 0.0, components=("noise",))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            a = monte_carlo(self.Y, DT, self.idx, u, n_draws=3000, seed=1)
            b = monte_carlo(self.Y, DT, self.idx, u, n_draws=200, seed=2, method="full")
        self.assertAlmostEqual(a["inverse"].std(0).mean() / b["inverse"].std(0).mean(), 1.0, delta=0.12)
        self.assertAlmostEqual(a["linear"].std(0).mean() / b["linear"].std(0).mean(), 1.0, delta=0.12)


class CommandLineTests(unittest.TestCase):
    def test_runner_writes_outputs_for_csv_input(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        from scripts.run_ihcp_analysis import main

        truth = synthetic.truth(30, 150.0, synthetic.pulse(50, 30, 18.0, 2.0), list(Z), rod_length=0.05)
        tk, Y = synthetic.measure(truth, DT, noise_std=0.02)
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "case.csv"
            pd.DataFrame({"Time (sec)": tk, **{f"Thermo-couple_{j + 1}": Y[:, j] for j in range(4)}}).to_csv(src, index=False)
            out = Path(tmp) / "out"
            main(["--input", str(src), "--output-dir", str(out), "--uncertainty-times", "18.0", "25.0",
                  "--tc-offset-k", "1.0", "--noise-std-k", "0.02", "--depth-uncertainty-mm", "0.045",
                  "--k-rel", "0.02", "--rhocp-rel", "0.05", "--n-draws", "200", "--plot"])
            series = pd.read_csv(out / "ihcp_timeseries.csv")
            unc = pd.read_csv(out / "ihcp_uncertainty.csv")
            self.assertEqual(len(series), len(tk))
            self.assertEqual(len(unc), 2)
            self.assertTrue((out / "ihcp_overview.png").exists())
            self.assertTrue((unc["U95_ihcp_MC"] > 0).all())


if __name__ == "__main__":
    unittest.main()
