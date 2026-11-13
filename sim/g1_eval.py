"""Turn G1 simulations into the numbers the specification asks for.

Shared by the tests (which check thresholds) and by the figure script
(which plots the same data), so both always use the same method.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from sim import g1_channel as g1

# E2: +/-(1 % of reading + 50 nA) after calibration, on a 1 ms average.
SPEC_GAIN_ERROR = 0.01
SPEC_FLOOR_A = 50e-9
AVERAGE_S = 1e-3

# 20 points per decade from 1 uA to the 50 uA full scale (T1).
SWEEP_START_A = 1e-6
POINTS_PER_DECADE = 20

# Two-point calibration currents. On the bench these will come from
# precision resistors read by a reference meter; here they are just two
# operating points, away from the ends of the range.
CAL_LOW_A = 2e-6
CAL_HIGH_A = 40e-6


def spec_limit_a(current_a: np.ndarray | float) -> np.ndarray | float:
    return SPEC_GAIN_ERROR * np.abs(current_a) + SPEC_FLOOR_A


def sweep_currents() -> np.ndarray:
    decades = math.log10(g1.FULL_SCALE_A / SWEEP_START_A)
    n = int(round(POINTS_PER_DECADE * decades)) + 1
    return np.logspace(math.log10(SWEEP_START_A), math.log10(g1.FULL_SCALE_A), n)


@dataclass(frozen=True)
class Calibration:
    slope_ohm: float  # measured transimpedance dV/dI
    offset_v: float  # output at zero current

    def current(self, vout: np.ndarray | float) -> np.ndarray | float:
        return (np.asarray(vout) - self.offset_v) / self.slope_ohm


def calibrate(candidate: g1.Candidate, dut_supply_v: float = g1.SUPPLY_DUT_V) -> Calibration:
    v_low = g1.operating_point(candidate, CAL_LOW_A, dut_supply_v)["vout"]
    v_high = g1.operating_point(candidate, CAL_HIGH_A, dut_supply_v)["vout"]
    slope = (v_high - v_low) / (CAL_HIGH_A - CAL_LOW_A)
    return Calibration(slope_ohm=slope, offset_v=v_low - slope * CAL_LOW_A)


def nominal_calibration() -> Calibration:
    """What the firmware would assume with no calibration at all."""
    return Calibration(slope_ohm=g1.TRANSIMPEDANCE_OHM, offset_v=g1.VREF_V)


@dataclass(frozen=True)
class AccuracyResult:
    current: np.ndarray
    vout: np.ndarray
    burden: np.ndarray
    error_raw: np.ndarray  # measured - true, nominal gain and offset
    error_cal: np.ndarray  # measured - true, after two-point calibration
    calibration: Calibration


def accuracy(candidate: g1.Candidate, dut_supply_v: float = g1.SUPPLY_DUT_V,
             currents: np.ndarray | None = None) -> AccuracyResult:
    currents = sweep_currents() if currents is None else currents
    sweep = g1.dc_sweep(candidate, currents, dut_supply_v)
    cal = calibrate(candidate, dut_supply_v)
    return AccuracyResult(
        current=currents,
        vout=sweep["vout"],
        burden=sweep["burden"],
        error_raw=nominal_calibration().current(sweep["vout"]) - currents,
        error_cal=cal.current(sweep["vout"]) - currents,
        calibration=cal,
    )


@dataclass(frozen=True)
class DynamicResult:
    freq_ac: np.ndarray
    zmag: np.ndarray
    bandwidth_hz: float
    freq_noise: np.ndarray
    in_density: np.ndarray  # A/sqrt(Hz), referred to the DUT current
    noise_1khz_a: float
    noise_avg_rms_a: float  # after a 1 ms boxcar average


def dynamics(candidate: g1.Candidate, bias_a: float = 25e-6) -> DynamicResult:
    ac = g1.ac_response(candidate, bias_a)
    ns = g1.noise_spectrum(candidate, bias_a)
    return DynamicResult(
        freq_ac=ac["freq"],
        zmag=ac["zmag"],
        bandwidth_hz=g1.bandwidth_hz(ac["freq"], ac["zmag"]),
        freq_noise=ns["freq"],
        in_density=ns["in"],
        noise_1khz_a=float(np.interp(3.0, np.log10(ns["freq"]), ns["in"])),
        noise_avg_rms_a=g1.averaged_noise_rms(ns["freq"], ns["on"], g1.TRANSIMPEDANCE_OHM, AVERAGE_S),
    )
