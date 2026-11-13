"""Monte Carlo on tolerances and temperature (J5).

Each run draws one instrument: four shunts, four INA190A2, four clamp
diodes, the reference and the ADC. The shunt network (with the real
CSD13306W model and the drawn clamps) is solved in ngspice by a DC sweep
per range and temperature; the amplifier and ADC errors are applied to
the shunt voltages afterwards, since both are linear (J2).

Statistical assumptions, stated once here:
- datasheet maxima are taken as +/-3 sigma of a Gaussian (common practice
  for production spreads; it is an assumption, not a datasheet promise);
- resistor tolerance and TCR are uniform within their limits (a resistor
  reel is sorted, so the worst values are as likely as the middle ones);
- the clamp saturation current is log-normal around the 3 pA typical
  value of a BAV199-class diode, with a spread of x3 per sigma.

Sources: INA190 SBOS863D (VOS +/-15 uV max, drift 80 nV/degC max, gain
error +/-0.3 % max for A2, gain drift 7 ppm/degC max, nonlinearity
+/-0.01 %, IB 0.5 nA typ / 3 nA max). Shunt classes are my choice for the
BOM (J7): R1, R2 thin film 0.1 % 25 ppm/degC; R3, R4 metal-strip
current-sense 0.5 % 50 ppm/degC.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from sim import ngspice
from sim.front_end import FULL_SCALE_A, INA190_INPUT, INA190_TRANSFER, NODES, R_SHUNTS_OHM
from sim.front_end_eval import CAL_FRACTIONS, RANGE_START_A
from sim.g1_eval import spec_limit_a
from tools.fetch_models import model_path

SHUNT_TOL = (0.001, 0.001, 0.005, 0.005)
SHUNT_TCR = (25e-6, 25e-6, 50e-6, 50e-6)
VOS_MAX_V, VOS_DRIFT_MAX = 15e-6, 80e-9
GAIN_ERR_MAX, GAIN_DRIFT_MAX = 0.003, 7e-6
NONLIN_MAX = 1e-4  # of the 2.5 V full-scale output
IB_TYP_A, IB_MAX_A = 0.5e-9, 3e-9
CLAMP_IS_MEDIAN_A, CLAMP_IS_SIGMA_FACTOR = 3e-12, 3.0
# Reference (REF pin, 0.1 V) and ADC reference drift: assumptions for parts
# still to be chosen in J7 (a 20 ppm/degC reference and divider).
VREF_TC_MAX, ADC_REF_TC_MAX = 20e-6, 20e-6

T_CAL_C = 27.0
TEMPS_C = (0.0, 27.0, 50.0)
POINTS_PER_RANGE = 40
DUT_SUPPLY_V = 3.3
GATE_ON_V = 10.0


@dataclass(frozen=True)
class Instrument:
    shunt_ohm: tuple[float, ...]
    shunt_tcr: tuple[float, ...]
    vos_v: tuple[float, ...]
    vos_drift: tuple[float, ...]
    gain_err: tuple[float, ...]
    gain_drift: tuple[float, ...]
    nonlin: tuple[float, ...]  # bow amplitude, fraction of 2.5 V
    ib_a: tuple[float, ...]
    clamp_is_a: tuple[float, ...]
    vref_tc: float
    adc_tc: float


GROUPS = ("shunts", "amp_offset", "amp_gain", "nonlinearity", "leakage_bias", "references")
_GROUP_FIELDS = {
    "shunts": ("shunt_ohm", "shunt_tcr"), "amp_offset": ("vos_v", "vos_drift"),
    "amp_gain": ("gain_err", "gain_drift"), "nonlinearity": ("nonlin",),
    "leakage_bias": ("ib_a", "clamp_is_a"), "references": ("vref_tc", "adc_tc"),
}


def typical() -> Instrument:
    return Instrument(R_SHUNTS_OHM, (0.0,) * 4, (0.0,) * 4, (0.0,) * 4, (0.0,) * 4, (0.0,) * 4, (0.0,) * 4,
                      (IB_TYP_A,) * 4, (CLAMP_IS_MEDIAN_A,) * 3, 0.0, 0.0)


def draw(rng: np.random.Generator, only: str | None = None) -> Instrument:
    """One instrument. With `only`, every other group stays at its typical value."""
    inst = _draw_all(rng)
    if only is None:
        return inst
    from dataclasses import replace
    return replace(typical(), **{f: getattr(inst, f) for f in _GROUP_FIELDS[only]})


def _draw_all(rng: np.random.Generator) -> Instrument:
    g = lambda mx, n=4: tuple(rng.normal(0.0, mx / 3, n))  # noqa: E731
    return Instrument(
        shunt_ohm=tuple(r * (1 + rng.uniform(-t, t)) for r, t in zip(R_SHUNTS_OHM, SHUNT_TOL)),
        shunt_tcr=tuple(rng.uniform(-c, c) for c in SHUNT_TCR),
        vos_v=g(VOS_MAX_V), vos_drift=g(VOS_DRIFT_MAX),
        gain_err=g(GAIN_ERR_MAX), gain_drift=g(GAIN_DRIFT_MAX),
        nonlin=g(NONLIN_MAX),
        ib_a=tuple(np.clip(rng.normal(IB_TYP_A, (IB_MAX_A - IB_TYP_A) / 3, 4), 0, None)),
        clamp_is_a=tuple(CLAMP_IS_MEDIAN_A * CLAMP_IS_SIGMA_FACTOR ** rng.normal(0, 1, 3)),
        vref_tc=rng.uniform(-VREF_TC_MAX, VREF_TC_MAX),
        adc_tc=rng.uniform(-ADC_REF_TC_MAX, ADC_REF_TC_MAX),
    )


def range_currents(range_k: int) -> np.ndarray:
    lo, hi = RANGE_START_A[range_k - 1], FULL_SCALE_A[range_k - 1]
    return np.linspace(lo, hi, POINTS_PER_RANGE)


def _network(inst: Instrument, range_k: int, temp_c: float) -> str:
    p = INA190_INPUT
    dT = temp_c - T_CAL_C
    lines = [f"* MC network G{range_k} {temp_c} C", f"Vbus vbus 0 {DUT_SUPPLY_V}", "Iload dut 0 DC 0",
             f".temp {temp_c}"]
    for k in range(1, 5):
        top, bottom = NODES[k - 1], NODES[k]
        r = inst.shunt_ohm[k - 1] * (1 + inst.shunt_tcr[k - 1] * dT)
        ib = inst.ib_a[k - 1]
        lines += [
            f"R{k} {top} {bottom} {r:.9g}",
            f"Rin{k} {top} {bottom} {p['r_diff_ohm']:.6g}",
            f"Bip{k} {top} 0 I={{{ib:.6g} + {p['cm_p_a_per_v']:.6g}*V({top})}}",
            f"Bim{k} {bottom} 0 I={{{ib:.6g} + {p['cm_m_a_per_v']:.6g}*V({bottom})}}",
        ]
        if k < 4:
            gate = GATE_ON_V if k < range_k else 0.0
            lines += [f"Vg{k} g{k} 0 {gate}", f"XS{k} {top} g{k} {bottom} CSD13306W",
                      f".model DCL{k} D(IS={inst.clamp_is_a[k - 1]:.4g} N=1 RS=0.5)",
                      f"D{k} {top} {bottom} DCL{k}"]
    lines += [".include csd13306w.lib", ".end"]
    return "\n".join(lines)


def shunt_voltages(inst: Instrument, range_k: int, temp_c: float, currents: np.ndarray) -> np.ndarray:
    """Voltage across all four shunts, shape (len(currents), 4), in range `range_k`.

    One ngspice DC sweep on a linear grid, interpolated on `currents`.
    """
    i0, i1 = float(np.min(currents)), float(np.max(currents))
    step = (i1 - i0) / (max(len(currents), 2) - 1)
    lets = "\n".join(f"let vs{k} = v({NODES[k - 1]})-v({NODES[k]})" for k in range(1, 5))
    d = ngspice.run(_network(inst, range_k, temp_c),
                    commands=f"dc Iload {i0:.9g} {i1 + step / 2:.9g} {step:.9g}\n{lets}",
                    vectors=[f"vs{k}" for k in range(1, 5)], includes=[model_path("csd13306w.lib")], compat="psa")
    return np.column_stack([np.interp(currents, d["scale"], d[f"vs{k}"]) for k in range(1, 5)])


def shunt_voltage(inst: Instrument, range_k: int, temp_c: float, currents: np.ndarray) -> np.ndarray:
    """Voltage across shunt `range_k` only."""
    return shunt_voltages(inst, range_k, temp_c, currents)[:, range_k - 1]


def channel_output(inst: Instrument, k: int, v_sense: np.ndarray, temp_c: float) -> np.ndarray:
    """INA190 k (1..4) output as read by the ADC, in volts."""
    t = INA190_TRANSFER
    dT = temp_c - T_CAL_C
    gain = t["gain"] * (1 + inst.gain_err[k - 1] + inst.gain_drift[k - 1] * dT)
    vos = inst.vos_v[k - 1] + inst.vos_drift[k - 1] * dT
    v = (t["offset_v"] * (1 + inst.vref_tc * dT) + t["cm_v_per_v"] * DUT_SUPPLY_V
         + gain * (v_sense + vos))
    x = np.clip((v - 0.1) / 2.5, 0, 1)
    v = v + inst.nonlin[k - 1] * 2.5 * 4 * x * (1 - x)  # bow, zero at both ends
    return v * (1 + inst.adc_tc * dT)  # what the ADC reports, its reference drifting


@dataclass(frozen=True)
class RangeResult:
    currents: np.ndarray
    errors: dict[float, np.ndarray]  # temperature -> error after the 27 degC calibration
    raw_errors: dict[float, np.ndarray]  # temperature -> error with nominal gain and offset


def evaluate_range(inst: Instrument, range_k: int) -> RangeResult:
    cur = range_currents(range_k)
    fs = FULL_SCALE_A[range_k - 1]
    cal_i = np.array([f * fs for f in CAL_FRACTIONS])
    outs = {}
    for temp in TEMPS_C:
        both = np.concatenate([cur, cal_i]) if temp == T_CAL_C else cur
        order = np.argsort(both)
        vs = np.empty_like(both)
        vs[order] = shunt_voltage(inst, range_k, temp, both[order]) if temp != T_CAL_C else \
            np.interp(both[order], cur, shunt_voltage(inst, range_k, temp, cur))
        outs[temp] = channel_output(inst, range_k, vs, temp)
    # two-point calibration at 27 degC (references at 10 % and 80 % of full scale)
    v_cal = outs[T_CAL_C][-2:]
    slope = (v_cal[1] - v_cal[0]) / (cal_i[1] - cal_i[0])
    offset = v_cal[0] - slope * cal_i[0]
    errors = {temp: (outs[temp][: len(cur)] - offset) / slope - cur for temp in TEMPS_C}
    t = INA190_TRANSFER
    nominal_slope = t["gain"] * R_SHUNTS_OHM[range_k - 1]
    nominal_offset = t["offset_v"] + t["cm_v_per_v"] * DUT_SUPPLY_V
    raw = {temp: (outs[temp][: len(cur)] - nominal_offset) / nominal_slope - cur for temp in TEMPS_C}
    return RangeResult(currents=cur, errors=errors, raw_errors=raw)


def run_one(seed: int) -> dict:
    inst = draw(np.random.default_rng(seed))
    res = {k: evaluate_range(inst, k) for k in range(1, 5)}
    worst = {}
    for temp in TEMPS_C:
        worst[temp] = max(float(np.max(np.abs(r.errors[temp]) / spec_limit_a(r.currents))) for r in res.values())
    per_range = {k: {t: float(np.max(np.abs(r.errors[t]) / spec_limit_a(r.currents))) for t in TEMPS_C}
                 for k, r in res.items()}
    raw_worst = max(float(np.max(np.abs(r.raw_errors[T_CAL_C]) / spec_limit_a(r.currents))) for r in res.values())
    return {"seed": seed, "worst": worst, "per_range": per_range, "raw_worst_27c": raw_worst,
            "instrument": inst}


def run_many(n: int, first_seed: int = 1000, workers: int = 4) -> list[dict]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(run_one, range(first_seed, first_seed + n)))


def run_one_group(args) -> dict:
    seed, group = args
    inst = draw(np.random.default_rng(seed), only=group)
    res = {k: evaluate_range(inst, k) for k in range(1, 5)}
    worst = max(float(np.max(np.abs(r.errors[t]) / spec_limit_a(r.currents))) for r in res.values() for t in TEMPS_C)
    return {"seed": seed, "group": group, "worst": worst}


def run_groups(n: int, first_seed: int = 1000, workers: int = 4) -> list[dict]:
    """Same seeds for every group, one group of parameters varying at a time."""
    jobs = [(s, g) for g in GROUPS for s in range(first_seed, first_seed + n)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(run_one_group, jobs))


# --- Cross-range calibration -------------------------------------------------
#
# The four channels see the same string current at the same time, so a
# finer channel that is already calibrated can calibrate the next one
# without any range change: read both at a current the finer one still
# measures well (80 % of its full scale), plus a zero-current reading for
# the offsets. Only G1 needs external reference currents. The coarser
# channel sits at 3 to 4 % of its own full scale there, so it is averaged.

CROSS_AVERAGE_S = 1.0


def _gain_offset(i_a: np.ndarray, v: np.ndarray) -> tuple[float, float]:
    slope = (v[1] - v[0]) / (i_a[1] - i_a[0])
    return slope, v[0] - slope * i_a[0]


def cross_calibration(inst: Instrument, rng: np.random.Generator) -> dict[int, tuple[float, float]]:
    """(slope, offset) per channel at 27 degC: G1 from references, G2..G4 chained."""
    from sim.reconstruct import sample_noise_a
    from sim.system_model import ADC_RATE_HZ

    n_avg = CROSS_AVERAGE_S * ADC_RATE_HZ
    cal_i = np.array([f * FULL_SCALE_A[0] for f in CAL_FRACTIONS])
    v1 = channel_output(inst, 1, shunt_voltage(inst, 1, T_CAL_C, cal_i), T_CAL_C)
    cal = {1: _gain_offset(cal_i, v1)}
    for k in range(1, 4):
        i_x = 0.8 * FULL_SCALE_A[k - 1]
        both = shunt_voltages(inst, k, T_CAL_C, np.array([0.0, i_x]))
        v_fine = channel_output(inst, k, both[:, k - 1], T_CAL_C)
        v_coarse = channel_output(inst, k + 1, both[:, k], T_CAL_C)
        sigma_v = sample_noise_a(k + 1) * INA190_TRANSFER["gain"] * R_SHUNTS_OHM[k] / math.sqrt(n_avg)
        v_coarse = v_coarse + rng.normal(0.0, sigma_v, 2)
        slope_f, off_f = cal[k]
        i_read = (v_fine - off_f) / slope_f  # what the calibrated finer channel reads
        cal[k + 1] = _gain_offset(i_read, v_coarse)
    return cal


def run_one_cross(seed: int) -> dict:
    inst = draw(np.random.default_rng(seed))
    cal = cross_calibration(inst, np.random.default_rng(seed + 7))
    worst = {}
    for temp in TEMPS_C:
        w = 0.0
        for k in range(1, 5):
            cur = range_currents(k)
            v = channel_output(inst, k, shunt_voltage(inst, k, temp, cur), temp)
            slope, off = cal[k]
            w = max(w, float(np.max(np.abs((v - off) / slope - cur) / spec_limit_a(cur))))
        worst[temp] = w
    return {"seed": seed, "worst": worst}


def run_many_cross(n: int, first_seed: int = 1000, workers: int = 4) -> list[dict]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(run_one_cross, range(first_seed, first_seed + n)))
