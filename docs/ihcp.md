# Inverse Heat Conduction (IHCP)

`scripts/ihcp/` estimates the boiling-surface heat flux and temperature from the
four embedded thermocouples by solving the inverse heat conduction problem. It
runs next to the linear fit of [data reduction](data_reduction.md), on the same
inputs, and adds diagnostics and uncertainty estimates for both reductions.

## What the linear fit returns during a transient

The linear fit gives the conducted flux at the centroid of the thermocouple
array, `z_c`, which is 9.37 mm below the surface for the flat copper geometry
(depths 13.18, 10.64, 8.10 and 5.56 mm). When the block temperature changes,
the copper between the surface and `z_c` stores or releases heat, and the
surface flux differs from the centroid flux:

```text
q''_s = q''_c - rho c_p * integral_0^z_c (dT/dt) dz
```

The storage number measures this term relative to the measured flux:

```text
Pi = rho c_p z_c |dT_s/dt| / q''_c
```

For a uniform rate of temperature change, `q''_s = q''_c (1 + Pi)` while the
copper cools (for example, during rewetting) and `q''_c (1 - Pi)` while it heats
(for example, after CHF). `Pi` is therefore the relative error of the linear fit.

## Why a high R² does not bound the storage error

Storage bends the temperature profile into a parabola with
`T = T_s + g z - c z^2` and `c / g = Pi / (2 z_c)`. The best line through four
equally spaced sensors (spacing `D`) leaves only the residual of the `z^2` term,
so storage alone lowers R² by

```text
1 - R^2 = (Pi^2 / 5) (D / z_c)^2 = 0.0147 Pi^2     (flat copper geometry)
```

The flux error grows linearly with `Pi`, while the R² deficit grows with
`Pi^2` and carries a small geometric factor. A 20 % storage error lowers R² to
0.9994. `storage_r2_deficit` evaluates the expression for any set of depths.

R² can fall well below 1 for another reason. A fixed disagreement between
sensors, from calibration or placement, is compared with the temperature span
across the array, and that span is small when the flux is low (1 K per 5 W/cm²
across 7.62 mm of copper). R² is therefore a check on sensor consistency, and
`Pi` is the check on transient storage. `run_ihcp_analysis.py --plot` draws both.

## Method

Model. One-dimensional conduction with constant properties between the surface
(`z = 0`) and the deepest thermocouple (`z = z_1`):

```text
rho c_p dT/dt = k d2T/dz2
k dT/dz |_(z=0) = q''_s(t)        (heat flux leaving through the surface)
T(z_1, t) = T_1(t)                (measured; Dirichlet)
```

The deepest thermocouple is the lower boundary, so the model needs no
assumption about the heater or the block below the array. Thermocouples 2 to 4
are the measurements that the surface flux must reproduce.

Estimator. Beck's sequential function specification method (Beck et al. 1985).
At each sample the surface flux is held constant over `r` future sample
intervals and chosen to minimize the squared misfit to thermocouples 2 to 4 over
those intervals; the state then advances one interval. `q[i]` is the mean
surface flux over `(t_(i-1), t_i]`. `r = 1` is the unregularized inverse, and a
larger `r` lowers the noise and smooths changes faster than about `r` sample
intervals.

Discretization. 52 finite volumes, implicit Euler with 5 sub-steps per sample
interval, and the bottom temperature interpolated linearly in time.

Initial state. The first sample is taken as quasi-steady, so the profile starts
as the line through the thermocouples. Start the time series in a steady period, or
discard the first few `z_1^2 / alpha` (1.5 s for copper).

The estimator is linear in the temperatures. The response to an offset or to
noise is the estimator applied to that perturbation alone, which the
uncertainty propagation uses.

## Linear fit and IHCP compared, steady state included

`python -m scripts.ihcp.synthetic` prints the following benchmarks. They use
the flat copper geometry, a sample interval of 0.35 s, constant copper
properties, and a fine-grid truth model that differs from the inverse model.

| Condition | Linear fit | IHCP |
|---|---|---|
| Steady linear profile, 80 W/cm² | exact | exact (relative difference 8e-14) |
| Change per +1 K on T1, T2, T3, T4 (W/cm²) | 4.63, 1.54, −1.54, −4.63 | 6.25, −0.74, −1.84, −3.67 (r = 3) |
| Standard uncertainty from independent uniform ±1 K offsets | 3.98 W/cm² | 4.34 W/cm² (r = 2 to 5) |
| Standard uncertainty from 0.05 K white noise | 0.345 W/cm² | 0.863, 0.343, 0.241, 0.173 W/cm² (r = 1, 2, 3, 5) |
| Uniform cooling, 60 W/cm² leaving a 50 mm rod | 48.75 W/cm² at R² = 0.99922 (Pi = 0.231) | 60.00 W/cm² (r = 3) |

The peak error of the IHCP for a Gaussian flux pulse of 50 W/cm² on
50 W/cm² (noise-free; `w` is the standard deviation of the pulse in time) is:

| w (s) | r = 1 | r = 2 | r = 3 | r = 5 |
|---|---|---|---|---|
| 0.25 | +3.1 % | −11.0 % | −19.5 % | −28.0 % |
| 0.5 | +2.0 % | −4.1 % | −10.5 % | −17.9 % |
| 1 | +0.8 % | −1.1 % | −3.6 % | −7.2 % |
| 2 | +0.3 % | −0.2 % | −0.9 % | −2.1 % |
| 5 | +0.1 % | 0.0 % | −0.1 % | −0.3 % |

The benchmarks support three conclusions:

- At steady state, both methods return the same flux. The IHCP treats T1 as a
  boundary condition and weights it more heavily, so independent fixed thermocouple
  offsets give it about 9 % more uncertainty than the linear fit.
- In a transient, the IHCP removes the storage error that the linear fit
  carries at high R².
- The IHCP is not uniformly more accurate. With `r > 1` it underestimates the
  peak of a flux change that lasts a few sample intervals or less, and with
  `r = 1` it amplifies noise. Choose `r` from the time scale of the events of
  interest, check it with `synthetic.pulse`, and report it.

## Uncertainty

`uncertainty.py` provides two estimates.

`regression_uncertainty` is the residual-based uncertainty of the linear-fit
gradient used by Joshi et al. (2026). It computes `s = sqrt(SSR / (n - 2))`,
`sigma_g = s / sqrt(S_zz)` and `U95(q'') = k t_(0.975, n-2) sigma_g`, with
t = 4.303 for four thermocouples. It reflects the scatter of the sensors about
the line at that sample. It does not include errors common to all sensors, the
uncertainty of `k`, or the storage error, which barely changes the residuals.

`monte_carlo` propagates the input uncertainties through both reductions with
the same draws (JCGM 101:2008). The inputs are:

- a per-sensor offset that stays constant over the test
- white noise
- the depth of each sensor
- `k`
- `rho c_p`

No defaults are set for these inputs. Take them from the sensor calibration or
datasheet, the drilling and sensor diameters, and the property source. The
function returns draws, so ratios (for example, `q''_NBR / q''_CHF`), peaks
over windows, and differences between the methods keep their correlations
when computed draw by draw:

```python
from scripts import ihcp

u = ihcp.InputUncertainty(tc_offset_k=..., noise_std_k=..., depth_m=..., k_rel=..., rhocp_rel=...)
mc = ihcp.monte_carlo(T, dt, indices=[i_chf, i_nbr], inputs=u, n_draws=4000)
R_lin = mc["linear"][:, 1] / mc["linear"][:, 0]
R_inv = mc["inverse"][:, 1] / mc["inverse"][:, 0]
print(ihcp.half_width(R_lin), ihcp.half_width(R_inv), ihcp.half_width(R_inv - R_lin))
```

`method='linearized'` (the default) treats the offsets exactly and the noise
exactly away from the ends of the time series, through the impulse responses. It
handles depth, `k` and `rho c_p` with first-order sensitivities. Interactions
between offsets and the other inputs are neglected; in the tests they shift
draws by less than 5 % of the interval half-width. Use `method='full'` with a
few hundred draws to check the linearization on your data.

## Usage

```python
from scripts import ihcp

z = ihcp.depths_from_boilinglab(tc_location_m, surface_location_m)   # deepest first
lin = ihcp.linear_fit(T, z)                                          # T: (n, 4), deepest first
inv = ihcp.sfsm(T, dt, z, future_steps=3)                            # uniform interval dt
Pi = ihcp.storage_number(t, lin["surface_temperature"], lin["heat_flux"], z)
```

Command line, for a case folder with `Temperature.lvm` or a CSV file:

```text
python scripts/run_ihcp_analysis.py --input <case folder or CSV> --output-dir <directory> --plot
python scripts/run_ihcp_analysis.py --input <case> --output-dir <directory> --uncertainty-times <t1> <t2> \
    --tc-offset-k <K> --noise-std-k <K> --depth-uncertainty-mm <mm> --k-rel <fraction> --rhocp-rel <fraction>
```

`native_samples` recovers the acquisition samples when the thermocouples are
stored on a finer, held time base, and the runner applies it automatically when
it detects one. `offset_correction` (`--offset-correction`) is optional. It
removes the part of the sensor disagreement that is consistent across the
quasi-steady samples, leaves the linear fit unchanged, and changes the IHCP
result.

## Assumptions and limits

- The model is one-dimensional with constant properties. The temperature
  dependence of copper's conductivity belongs in `k_rel`, or in a model with
  temperature-dependent properties (Najafi et al. 2025).
- Sensor response time is not modeled. A lagged sensor delays and smooths both
  reductions.
- For a structured surface, `z = 0` is the plane set by the surface location,
  and the result is the flux per projected area at that plane.
- The last `r - 1` samples of a time series use fewer future steps.

## Tests

```text
python -m pytest tests/test_ihcp.py
python -m scripts.ihcp.synthetic
```

The tests use synthetic data only. They check the following:

- agreement with `compute_temperature_quantities` and with the steady state
- linearity of the estimator
- the storage error at high R²
- the pulse bias
- the impulse-response propagation
- the offset correction
- the Monte Carlo linearization against full re-runs
- the command-line runner

## References

- Beck, J. V., Blackwell, B., St. Clair, C. R., Jr. (1985). *Inverse Heat
  Conduction: Ill-Posed Problems*. Wiley-Interscience, New York.
- Najafi, H., Woodbury, K. A., Hu, H. (2025). Thermal monitoring for pool
  boiling experiment using filter-based solution of inverse heat conduction
  problems. *Proceedings of the ASME 2025 Heat Transfer Summer Conference*
  (HT2025-156825), Westminster, CO.
- Olabiyi, R., Pandey, H., Hu, H., Iquebal, A. (2024). A Bayesian
  spatiotemporal modeling approach to the inverse heat conduction problem.
  *ASME Journal of Heat and Mass Transfer* 146(9), 091403.
  https://doi.org/10.1115/1.4065451
- Joshi, C., Milam, C., Pierson, S., Sun, Y., Berg, J., Hu, H. (2026).
  Quantification and mitigation of uncertainties in thermal conductivity
  measurements using a modified ASTM D5470 thermal resistance tester.
  *Experimental Thermal and Fluid Science* 172, 111636.
  https://doi.org/10.1016/j.expthermflusci.2025.111636
- JCGM 101:2008. Evaluation of measurement data, Supplement 1 to the "Guide to
  the expression of uncertainty in measurement": Propagation of distributions
  using a Monte Carlo method.
