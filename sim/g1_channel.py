"""G1 channel (1 kOhm shunt, 50 uA full scale) built around each amplifier candidate.

In G1 every bypass MOSFET is off, so the DUT current goes through the four
shunts in series. Only R1 is read here; R2 to R4 are there because they add
to the burden voltage the DUT sees. MOSFETs and clamps come in J2.

Every candidate has a nominal gain of 50, so 50 uA gives 50 mV across R1
and 2.5 V at the output.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from sim import ngspice
from tools.fetch_models import model_path

SUPPLY_AMP_V = 5.0  # amplifiers run from the Pi 5 V rail
SUPPLY_DUT_V = 3.3  # DUT supply for J1 (spec: 1.8 to 3.6 V)
R_SHUNTS_OHM = (1e3, 50.0, 2.0, 0.1)  # R1..R4, see docs/requirements.md
GAIN = 50.0
FULL_SCALE_A = 50e-6
TRANSIMPEDANCE_OHM = GAIN * R_SHUNTS_OHM[0]  # 50 kOhm: v(out) = VREF + 50e3 * I

# Output reference. With REF at 0 V a zero current pins the output to the
# bottom rail, so the offset cannot be seen (nor calibrated). 0.1 V keeps
# the output in its linear range at 0 A: v(out) = 0.1 V + 50 kOhm * I, i.e.
# 0.1 V to 2.6 V over G1. It also lets ngspice converge on the INA333 model.
VREF_V = 0.1

# INA333: G = 1 + 100 kOhm / RG (datasheet), so RG = 100k / 49 for G = 50.
INA333_RG_OHM = 100e3 / (GAIN - 1)

# Discrete in-amp: stage 1 gain 1 + 2*R2/RG = 10, stage 2 difference gain 5.
# Splitting the gain keeps the stage-1 outputs away from the 5 V rail: at
# 50 mV and a 3.6 V DUT supply they sit at 3.6 + 4.5*0.05 = 3.825 V.
DISCRETE_R2_OHM = 4.5e3
DISCRETE_RG_OHM = 1e3
DISCRETE_RDIFF_IN_OHM = 10e3
DISCRETE_RDIFF_FB_OHM = 50e3
# Feedback capacitors across R2a/R2b. Without them ngspice cannot find the
# DC point of two OPA388 macro-models coupled through RG (it does once they
# are there, and a transient agrees). They are also what I would fit on the
# board: the pole at 1/(2*pi*4.5k*10p) = 3.5 MHz leaves the 50 kHz band alone.
DISCRETE_CF_F = 10e-12


@dataclass(frozen=True)
class Candidate:
    key: str
    label: str
    model_file: str
    amp_lines: str  # netlist lines between nodes vbus (IN+), n1 (IN-) and out


CANDIDATES = (
    Candidate(
        key="ina190",
        label="INA190A2 (current-sense amp, G=50)",
        model_file="ina190a2.lib",
        amp_lines="XU vbus n1 out ref vs vs 0 INA190A2",
    ),
    Candidate(
        key="discrete",
        label="3x OPA388 in-amp (G=10x5)",
        model_file="opax388.lib",
        amp_lines="\n".join(
            [
                "XA1 vbus fb1 vs 0 o1 OPAx388",
                "XA2 n1 fb2 vs 0 o2 OPAx388",
                f"R2a o1 fb1 {DISCRETE_R2_OHM}",
                f"RG fb1 fb2 {DISCRETE_RG_OHM}",
                f"R2b o2 fb2 {DISCRETE_R2_OHM}",
                f"C2a o1 fb1 {DISCRETE_CF_F}",
                f"C2b o2 fb2 {DISCRETE_CF_F}",
                "XA3 p3 m3 vs 0 out OPAx388",
                f"Ra o2 m3 {DISCRETE_RDIFF_IN_OHM}",
                f"Rb m3 out {DISCRETE_RDIFF_FB_OHM}",
                f"Rc o1 p3 {DISCRETE_RDIFF_IN_OHM}",
                f"Rd p3 ref {DISCRETE_RDIFF_FB_OHM}",
            ]
        ),
    ),
    Candidate(
        key="ina333",
        # Kept for the bandwidth check only: its macro-model converges to a
        # wrong DC solution at most currents in ngspice (see docs/j1-g1-channel.md).
        label="INA333 (in-amp, G=50)",
        model_file="ina333.lib",
        amp_lines=f"XU vbus n1 vs 0 out ref rg1 rg2 INA333\nRG rg1 rg2 {INA333_RG_OHM:.6g}",
    ),
)

BY_KEY = {c.key: c for c in CANDIDATES}


def netlist(candidate: Candidate, current_a: float = 0.0, dut_supply_v: float = SUPPLY_DUT_V,
            ramp_s: float | None = None) -> str:
    """G1 channel with a DC current sink of `current_a` (AC magnitude 1 A).

    With `ramp_s`, both supplies rise linearly from 0 V, which is what a
    power-up transient needs.
    """
    r1, r2, r3, r4 = R_SHUNTS_OHM
    if ramp_s is None:
        v_amp, v_bus = f"{SUPPLY_AMP_V}", f"{dut_supply_v}"
    else:
        v_amp = f"PWL(0 0 {ramp_s} {SUPPLY_AMP_V})"
        v_bus = f"PWL(0 0 {ramp_s} {dut_supply_v})"
    return "\n".join(
        [
            f"* G1 channel, {candidate.label}",
            f"Vamp vs 0 {v_amp}",
            f"Vbus vbus 0 {v_bus}",
            f"R1 vbus n1 {r1}",
            f"R2 n1 n2 {r2}",
            f"R3 n2 n3 {r3}",
            f"R4 n3 dut {r4}",
            f"Vref ref 0 {VREF_V}",
            f"Iload dut 0 DC {current_a:.9g} AC 1",
            candidate.amp_lines,
            f".include {candidate.model_file}",
            ".end",
        ]
    )


def _run(candidate: Candidate, current_a: float, commands: str, vectors: list[str],
         dut_supply_v: float = SUPPLY_DUT_V, ramp_s: float | None = None):
    return ngspice.run(
        netlist(candidate, current_a, dut_supply_v, ramp_s),
        commands=commands,
        vectors=vectors,
        includes=[model_path(candidate.model_file)],
        compat="psa",
    )


# 2 % of the 2.5 V full-scale swing: far above any real offset or gain
# error, far below the errors of the spurious solutions seen (>= 80 mV).
SPURIOUS_DEVIATION_V = 0.02 * GAIN * R_SHUNTS_OHM[0] * FULL_SCALE_A

# Power-up transient: 20 us supply ramp, 2 ms run, and the output must not
# move by more than 10 uV (0.2 uV at the input) over the last 0.5 ms.
POWER_UP_RAMP_S = 20e-6
POWER_UP_STOP_S = 2e-3
POWER_UP_STEP_S = 2e-6
SETTLE_WINDOW_S = 0.5e-3
SETTLE_LIMIT_V = 10e-6


def ideal_output(current_a: float) -> float:
    """Output of a perfect G1 channel: VREF + 50 kOhm * I."""
    return VREF_V + TRANSIMPEDANCE_OHM * current_a


def _reject_spurious(candidate: Candidate, current_a: float, vout: float, method: str) -> None:
    ideal = ideal_output(current_a)
    if abs(vout - ideal) > SPURIOUS_DEVIATION_V:
        raise ngspice.SimulationError(
            f"{candidate.key}: spurious {method} solution at {current_a:.3g} A "
            f"(v(out)={vout:.6g} V, ideal {ideal:.6g} V)"
        )


def power_up_point(candidate: Candidate, current_a: float,
                   dut_supply_v: float = SUPPLY_DUT_V) -> dict[str, float | str]:
    """Output and burden at the end of a power-up transient.

    Starting from 0 V on every supply, the solver only has to follow the
    circuit in time, like the real part does, instead of guessing a DC
    solution. Slower than an operating point, but it never landed on a
    wrong state in my runs.
    """
    data = _run(candidate, current_a,
                # uic: every node starts at 0 V with the supplies, so there is
                # no DC point to solve at t = 0 (that solve fails at 3.6 V).
                f"tran {POWER_UP_STEP_S} {POWER_UP_STOP_S} uic\nlet burden = v(vbus)-v(dut)",
                ["v(out)", "burden"], dut_supply_v, POWER_UP_RAMP_S)
    t, v = data["scale"], data["v(out)"]
    window = v[t >= POWER_UP_STOP_S - SETTLE_WINDOW_S]
    drift = float(window.max() - window.min())
    if drift > SETTLE_LIMIT_V:
        raise ngspice.SimulationError(
            f"{candidate.key}: output still moving by {drift:.3g} V at the end of power-up"
        )
    vout = float(v[-1])
    _reject_spurious(candidate, current_a, vout, "power-up")
    return {"vout": vout, "burden": float(data["burden"][-1]), "method": "power-up"}


def operating_point(candidate: Candidate, current_a: float,
                    dut_supply_v: float = SUPPLY_DUT_V) -> dict[str, float | str]:
    """Output and burden at one DC current, from a fresh ngspice run.

    Every DC point comes from a power-up transient, never from `op`:
    - these macro-models can settle on a second, wrong DC solution (the
      INA333 at 6 currents out of 10, the INA190 at a few);
    - where `op` does converge correctly, it still sits ~0.13 mV (2.6 nA)
      away from the power-up result, so mixing both methods along a sweep
      would draw a fake error step.
    A DC sweep is not used either: it loses convergence half way.
    """
    return power_up_point(candidate, current_a, dut_supply_v)


def dc_sweep(candidate: Candidate, currents_a: np.ndarray, dut_supply_v: float = SUPPLY_DUT_V,
             workers: int = 4) -> dict[str, np.ndarray]:
    """Operating point at each current, one ngspice process per point, in parallel."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        points = list(pool.map(lambda i: operating_point(candidate, float(i), dut_supply_v), currents_a))
    return {
        "current": np.asarray(currents_a, dtype=float),
        "vout": np.array([p["vout"] for p in points]),
        "burden": np.array([p["burden"] for p in points]),
        "method": [p["method"] for p in points],
    }


def _check_bias_point(candidate: Candidate, bias_a: float) -> None:
    """AC and noise analyses linearise around the DC operating point.

    ngspice is deterministic, so the same netlist gives the same DC solution
    in a separate op run: if that one is spurious, so is the linearisation,
    and there is no power-up fallback for a small-signal analysis.
    """
    data = _run(candidate, bias_a, "op", ["v(out)"])
    _reject_spurious(candidate, bias_a, float(data["v(out)"][0]), "bias-point")


def ac_response(candidate: Candidate, bias_a: float = 25e-6) -> dict[str, np.ndarray]:
    """Transimpedance |v(out) / I| in ohms from 1 Hz to 10 MHz."""
    _check_bias_point(candidate, bias_a)
    data = _run(candidate, bias_a, "ac dec 50 1 10meg\nlet zmag = mag(v(out))", ["zmag"])
    return {"freq": data["scale"], "zmag": data["zmag"]}


def bandwidth_hz(freq: np.ndarray, zmag: np.ndarray, ref_freq_hz: float = 10.0) -> float:
    """-3 dB frequency relative to the gain at `ref_freq_hz` (linear interpolation in log f)."""
    ref = float(np.interp(math.log10(ref_freq_hz), np.log10(freq), zmag))
    target = ref / math.sqrt(2)
    below = np.nonzero(zmag < target)[0]
    below = below[freq[below] > ref_freq_hz]
    if below.size == 0:
        return math.inf
    k = int(below[0])
    lf = np.interp(target, [zmag[k], zmag[k - 1]], [math.log10(freq[k]), math.log10(freq[k - 1])])
    return 10 ** lf


def noise_spectrum(candidate: Candidate, bias_a: float = 25e-6) -> dict[str, np.ndarray]:
    """Input-referred current noise density (A/sqrt(Hz)) from 1 Hz to 1 MHz.

    ngspice refers the output noise to the Iload source, so `inoise_spectrum`
    is directly the equivalent DUT-current noise.
    """
    _check_bias_point(candidate, bias_a)
    data = _run(
        candidate,
        bias_a,
        "noise v(out) Iload dec 20 1 1meg\nsetplot noise1",
        ["inoise_spectrum", "onoise_spectrum"],
    )
    return {"freq": data["scale"], "in": data["inoise_spectrum"], "on": data["onoise_spectrum"]}


def averaged_noise_rms(freq: np.ndarray, out_density: np.ndarray, transimpedance_ohm: float, avg_s: float) -> float:
    """RMS current noise after a boxcar average of length `avg_s`.

    A boxcar average of length T multiplies the spectrum by sinc^2(pi f T).
    I integrate the output noise (which already includes the amplifier's
    own roll-off) with that weight, then divide by the DC transimpedance.
    The 1 Hz lower limit drops less than 1 % of the result for T = 1 ms.
    """
    x = math.pi * freq * avg_s
    weight = np.where(x == 0, 1.0, (np.sin(x) / np.where(x == 0, 1.0, x)) ** 2)
    power = np.trapezoid(out_density**2 * weight, freq)
    return math.sqrt(power) / transimpedance_ohm
