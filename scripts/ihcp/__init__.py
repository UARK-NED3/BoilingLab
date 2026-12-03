"""Inverse heat conduction (IHCP) for the embedded-thermocouple copper blocks.

See docs/ihcp.md for the model, the assumptions, and when the inverse analysis changes the result of the linear fit.
"""
from .conduction import (
    CP_CU,
    DEFAULT_DEPTHS_M,
    K_CU,
    RHO_CU,
    SURFACE_LOCATION_FLAT_CU_M,
    TC_LOCATION_M,
    depths_from_boilinglab,
    linear_fit,
    storage_number,
    storage_r2_deficit,
    time_derivative,
)
from .corrections import native_samples, offset_correction
from .inverse import Rod, impulse_response, sequential_function_specification, sfsm
from .uncertainty import (
    InputUncertainty,
    half_width,
    monte_carlo,
    ratio_uncertainty,
    regression_uncertainty,
)

__all__ = [
    "CP_CU", "DEFAULT_DEPTHS_M", "K_CU", "RHO_CU", "SURFACE_LOCATION_FLAT_CU_M", "TC_LOCATION_M",
    "depths_from_boilinglab", "linear_fit", "storage_number", "storage_r2_deficit", "time_derivative",
    "native_samples", "offset_correction", "Rod", "impulse_response", "sequential_function_specification", "sfsm",
    "InputUncertainty", "half_width", "monte_carlo", "ratio_uncertainty", "regression_uncertainty",
]
