"""J2 evaluation: per-range accuracy, burden curve and clamp leakage budget.

Shared by tests/test_j2_front_end.py and analysis/j2_figures.py.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from sim import front_end as fe
from sim.g1_eval import AVERAGE_S, POINTS_PER_DECADE, spec_limit_a  # noqa: F401  (same E2 limit)

# Each range is used from 70 % of the range below (where the firmware
# switches down, docs/requirements.md) to its own full scale. G1 starts at
# the 1 uA bottom of the spec.
DOWN_RANGE_FRACTION = 0.7
RANGE_START_A = (1e-6,) + tuple(DOWN_RANGE_FRACTION * fs for fs in fe.FULL_SCALE_A[:-1])

# Two-point calibration in each range, at 10 % and 80 % of its full scale.
CAL_FRACTIONS = (0.1, 0.8)

# Leakage budget: the clamp may use at most this share of the E2 limit,
# at the hottest point of the 0..50 degC range, after a 27 degC calibration.
CLAMP_BUDGET_SHARE = 0.10
CAL_TEMP_C = 27.0
HOT_TEMP_C = 50.0


def range_currents(range_k: int) -> np.ndarray:
    lo, hi = RANGE_START_A[range_k - 1], fe.FULL_SCALE_A[range_k - 1]
    n = int(round(POINTS_PER_DECADE * math.log10(hi / lo))) + 1
    return np.logspace(math.log10(lo), math.log10(hi), n)


@dataclass(frozen=True)
class RangeCalibration:
    slope_ohm: float
    offset_v: float

    def current(self, vout):
        return (np.asarray(vout) - self.offset_v) / self.slope_ohm


def calibrate(range_k: int, **kwargs) -> RangeCalibration:
    fs = fe.FULL_SCALE_A[range_k - 1]
    i_lo, i_hi = (f * fs for f in CAL_FRACTIONS)
    v_lo = fe.operating_point(range_k, i_lo, **kwargs).vout
    v_hi = fe.operating_point(range_k, i_hi, **kwargs).vout
    slope = (v_hi - v_lo) / (i_hi - i_lo)
    return RangeCalibration(slope, v_lo - slope * i_lo)


@dataclass(frozen=True)
class RangeAccuracy:
    range_k: int
    current: np.ndarray
    error_raw: np.ndarray  # nominal gain 50 and VREF, no calibration
    error_cal: np.ndarray
    burden: np.ndarray
    calibration: RangeCalibration


def range_accuracy(range_k: int, cal_kwargs: dict | None = None, **kwargs) -> RangeAccuracy:
    """Error over the range; `cal_kwargs` lets the calibration run at other conditions."""
    currents = range_currents(range_k)
    points = fe.sweep(range_k, currents, **kwargs)
    vout = np.array([p.vout for p in points])
    cal = calibrate(range_k, **(kwargs if cal_kwargs is None else cal_kwargs))
    nominal = RangeCalibration(fe.transimpedance_ohm(range_k), fe.VREF_V)
    return RangeAccuracy(
        range_k=range_k,
        current=currents,
        error_raw=nominal.current(vout) - currents,
        error_cal=cal.current(vout) - currents,
        burden=np.array([p.burden_v for p in points]),
        calibration=cal,
    )


def burden_curve(points_per_decade: int = 10) -> dict[str, np.ndarray]:
    """Burden voltage from 1 uA to 500 mA, each current in the lowest range that holds it."""
    n = int(round(points_per_decade * math.log10(fe.FULL_SCALE_A[-1] / 1e-6))) + 1
    # Full scales added explicitly: that is where each range's burden peaks.
    currents = np.unique(np.concatenate([np.logspace(-6, math.log10(fe.FULL_SCALE_A[-1]), n),
                                         fe.FULL_SCALE_A]))
    ranges = np.array([next(k for k in range(1, 5) if i <= fe.FULL_SCALE_A[k - 1] * (1 + 1e-9))
                       for i in currents])
    burden = np.array([fe.operating_point(int(k), float(i)).burden_v for k, i in zip(ranges, currents)])
    return {"current": currents, "range": ranges, "burden": burden}


def g1_worst_ratio_hot(clamp_is_a: float) -> float:
    """Worst |error| / E2 limit on G1 at 50 degC, calibrated at 27 degC."""
    res = range_accuracy(1, cal_kwargs={"clamp_is_a": clamp_is_a, "temp_c": CAL_TEMP_C},
                         clamp_is_a=clamp_is_a, temp_c=HOT_TEMP_C)
    return float(np.max(np.abs(res.error_cal) / spec_limit_a(res.current)))
