"""J3 scenarios and measurements, shared by the tests and the figure script.

Transient runs take 20 s to 2 min each, so every scenario is computed once
per process (functools.cache) and reused.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import numpy as np

from sim import ngspice
from sim import switching as sw
from sim.front_end import INA190_TRANSFER, R_SHUNTS_OHM
from tools.fetch_models import model_path

STEP_AT_S = 10e-6  # T5: 10 uA -> 300 mA in 1 us, starting at 10 us
I_STEP_A = 300e-3

# Firmware CLR pulse that releases a latch (down-range). 2 us is the value I
# keep; 0.3 us is there to show what goes wrong when it is too short.
CLR_PULSE_S = 2e-6
CLR_TOO_SHORT_S = 0.3e-6

# T6 timeline: burst at 300 mA, back to 30 uA, then one range down per step.
T6_FALL_S = 20e-6
T6_RELEASE_S = {3: 35e-6, 2: 50e-6, 1: 60e-6}
T6_STOP_S = 75e-6


@cache
def uprange_run() -> dict[str, np.ndarray]:
    return sw.simulate(sw.Scenario(i_step_a=I_STEP_A, t_step_s=STEP_AT_S))


@cache
def downrange_run(clr_s1_s: float = CLR_PULSE_S, stop_s: float = T6_STOP_S) -> dict[str, np.ndarray]:
    resets = {k: ((t, t + (clr_s1_s if k == 1 else CLR_PULSE_S)),) for k, t in T6_RELEASE_S.items()}
    sc = sw.Scenario(t_stop_s=stop_s, step_s=5e-9,
                     tail=((T6_FALL_S, I_STEP_A), (T6_FALL_S + 1e-6, 30e-6)), resets=resets)
    return sw.simulate(sc, timeout_s=1500)


@dataclass(frozen=True)
class UpRange:
    threshold_time_s: tuple[float, ...]  # after the start of the step, S1..S3
    gate_delay_s: tuple[float, ...]  # threshold crossing -> gate above 5 V
    shunt_peak_v: tuple[float, ...]
    clamp_peak_a: tuple[float, ...]
    dut_before_v: float
    dut_min_v: float
    dut_final_v: float
    injected_charge_c: float  # charge through R4 that the supply did not deliver
    injected_peak_a: float
    latched: tuple[bool, ...]


def uprange_metrics(d: dict[str, np.ndarray] | None = None) -> UpRange:
    d = uprange_run() if d is None else d
    t = d["time"]
    after = t > STEP_AT_S
    cross, delay = [], []
    for k in (1, 2, 3):
        tc = t[after][np.argmax(d[f"vs{k}"][after] > sw.THRESHOLD_V)]
        tg = t[after][np.argmax(d[f"v(g{k})"][after] > 5.0)]
        cross.append(float(tc - STEP_AT_S))
        delay.append(float(tg - tc))
    extra = d["ir4"] + d["i(vbus)"]  # i(vbus) is negative when the supply delivers
    return UpRange(
        threshold_time_s=tuple(cross),
        gate_delay_s=tuple(delay),
        shunt_peak_v=tuple(float(d[f"vs{k}"].max()) for k in (1, 2, 3)),
        clamp_peak_a=tuple(float(d[f"i(vcl{k})"].max()) for k in (1, 2, 3)),
        dut_before_v=float(d["v(dut)"][np.argmax(t >= STEP_AT_S - 1e-6)]),
        dut_min_v=float(d["v(dut)"].min()),
        dut_final_v=float(d["v(dut)"][-1]),
        injected_charge_c=float(np.trapezoid(extra[after], t[after])),
        injected_peak_a=float(np.abs(extra[after]).max()),
        latched=tuple(bool(d[f"v(q{k})"][-1] > 2.5) for k in (1, 2, 3)),
    )


@dataclass(frozen=True)
class Release:
    switch: int
    above_threshold_s: tuple[float, float] | None  # shunt voltage above VTH, after the CLR edge
    comparator_high_s: tuple[float, float] | None
    shunt_peak_v: float
    relatched: bool


def downrange_metrics(clr_s1_s: float = CLR_PULSE_S) -> list[Release]:
    d = downrange_run(clr_s1_s)
    t = d["time"]
    out = []
    for k, tr in T6_RELEASE_S.items():
        width = clr_s1_s if k == 1 else CLR_PULSE_S
        window = (t > tr) & (t < tr + 15e-6)

        def span(mask):
            if not mask.any():
                return None
            return (float(t[mask].min() - tr), float(t[mask].max() - tr))

        after_clr = t > tr + width + 50e-9
        out.append(Release(
            switch=k,
            above_threshold_s=span(window & (d[f"vs{k}"] > sw.THRESHOLD_V)),
            comparator_high_s=span(window & (d[f"v(cmp{k})"] > 2.5)),
            shunt_peak_v=float(d[f"vs{k}"][window].max()),
            relatched=bool((d[f"v(q{k})"][after_clr & (t < tr + 15e-6)] > 2.5).any()),
        ))
    return out


# --- Channel 4 (always in the path) through the full INA190 model -----------

CH4_PRE_S = 5e-6  # part of the run kept before the step
CH4_SETTLE_T0_S = 2.2e-3  # power-up of the amplifier before the waveform starts


@cache
def channel4_response() -> dict[str, np.ndarray]:
    """Feed the simulated R4 voltage to one full INA190 model.

    One amplifier alone converges (J1), so the real model is used here, not
    the linear equivalent: this is where overload or slew would show.
    """
    d = uprange_run()
    t = d["time"]
    w = t > STEP_AT_S - CH4_PRE_S
    tw = t[w] - (STEP_AT_S - CH4_PRE_S)
    v = d["vs4"][w]
    keep = np.r_[True, np.abs(np.diff(v)) > 1e-7] | np.r_[np.diff(tw) > 2e-8, True]
    pts = " ".join(f"{CH4_SETTLE_T0_S + a:.12g} {b:.10g}" for a, b in zip(tw[keep], v[keep]))
    vcm = float(np.median(d["v(dut)"][w]))
    net = "\n".join([
        "* INA190 on the R4 waveform",
        "Vamp vs 0 PWL(0 0 20u 5)",
        f"Vcm m 0 PWL(0 0 20u {vcm})",
        f"Vd p m PWL(0 0 20u 0 {CH4_SETTLE_T0_S} {v[0]:.10g} {pts})",
        "Vref ref 0 0.1",
        "XU p m out ref vs vs 0 INA190A2",
        ".options rshunt=1e12",
        ".include ina190a2.lib",
        ".end",
    ])
    r = ngspice.run(net, f"tran 5n {CH4_SETTLE_T0_S + tw[-1]} uic", ["v(out)"],
                    includes=[model_path("ina190a2.lib")], compat="psa", timeout_s=900)
    grid = np.linspace(CH4_SETTLE_T0_S, CH4_SETTLE_T0_S + tw[-1], 30001)
    out = np.interp(grid, r["scale"], r["v(out)"])
    v_in = np.interp(grid, CH4_SETTLE_T0_S + tw, v)
    t_rel = grid - CH4_SETTLE_T0_S - CH4_PRE_S  # time after the start of the step
    tf = INA190_TRANSFER
    i_true = v_in / R_SHUNTS_OHM[3]
    i_meas = (out - tf["offset_v"] - tf["cm_v_per_v"] * vcm) / (tf["gain"] * R_SHUNTS_OHM[3])
    return {"t": t_rel, "i_true": i_true, "i_meas": i_meas}


def channel4_settling_s() -> float:
    """Time from the R4 current crossing 50 mA to the last sample outside E2."""
    r = channel4_response()
    limit = 0.01 * np.abs(r["i_true"]) + 50e-9
    bad = np.abs(r["i_meas"] - r["i_true"]) > limit
    start = r["t"][np.argmax(r["i_true"] > 0.05)]
    after = r["t"] > start
    return float(r["t"][after & bad].max() - start)
