"""Fast behavioural model of the whole instrument (J4).

ngspice needs about 20 s per 40 us of switching transient, while a real
ESP32 profile lasts tens of milliseconds. This model keeps what decides the
measurement and drops what only matters at the nanosecond scale:

- shunt string with the DUT capacitor: exact exponential update per step,
  bypassed shunts replaced by Ron, clamp diodes as a knee + resistance;
- comparators and latches: threshold, fixed reaction delay, CLR blanking;
- INA190: linear H(s) of sim/ina190_dynamic.py plus white input noise;
- ADC: simultaneous sampling of the four outputs, 16 bits;
- firmware: called on every ADC sample (sim/reconstruct.py), it may assert
  CLR on a latch, which feeds back into the loop.

Dropped: gate charge injection (40 nC per up-range, J3) and the input
overload of a channel at its own release (J3/J4: handled by blanking).
tests/test_j4_reconstruction.py checks this model against the ngspice runs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from sim import ina190_dynamic as dyn
from sim.front_end import FULL_SCALE_A, R_SHUNTS_OHM

SUPPLY_DUT_V = 3.3
DUT_CAP_F = 10e-6
RON_OHM = 8.0e-3  # CSD13306W at VGS around 6.7 V (J2)
THRESHOLD_V = 45e-3
REACTION_S = 50e-9  # threshold -> switch on; J3 measured 20 to 90 ns
CLAMP_KNEE_V = 0.55  # forward voltage where the clamp starts to take the current
CLAMP_R_OHM = 0.5
CLR_PULSE_S = 2e-6

# Gate charge moving in and out of the shunt string, from the ngspice runs:
# - closing a switch pushes charge from the 10 V gate rail into the string
#   below it; J3 measured 40 nC through R4 for three switches;
# - opening one pulls it back: about 12 nC per release, ~8 nC drawn at once
#   from the supply through the string, ~4 nC from the DUT capacitor, which
#   then recharges through the shunts (slowly in G1: R*C = 10 ms).
CLOSE_CHARGE_C = 40e-9 / 3
RELEASE_PROMPT_C = 8e-9
RELEASE_CAP_C = 4.2e-9

# INA190 input noise (datasheet 75 nV/rtHz, J1 model 72), white.
NOISE_V_PER_RTHZ = 75e-9

# ADC: TI ADS8586S (chosen in J7), six channels sampled at the same instant,
# 16 bits, bipolar +/-5 V input range only. Our signals are 0.1 to 2.7 V, so
# about a quarter of the codes are used: 152.6 uV per code, i.e. 3 nA on G1
# against 19 nA of noise per sample. J4 to J6 first used a generic
# 0..4.096 V converter (62.5 uV per code).
ADC_RATE_HZ = 100e3
ADC_BITS = 16
ADC_RANGE_V = 5.0
ADC_LSB_V = 2 * ADC_RANGE_V / 2**ADC_BITS
ADC_CODE_MIN, ADC_CODE_MAX = -(2 ** (ADC_BITS - 1)), 2 ** (ADC_BITS - 1) - 1


@dataclass
class Profile:
    """DUT current as breakpoints (time s, current A), linear in between."""

    points: list[tuple[float, float]]

    def at(self, t: np.ndarray) -> np.ndarray:
        tp, ip = zip(*self.points)
        return np.interp(t, tp, ip)


@dataclass
class Sample:
    t: float
    codes: tuple[int, ...]  # one ADC code per channel
    latches: tuple[bool, ...]  # S1..S3 latch states, read on GPIO


@dataclass
class Run:
    t: np.ndarray
    i_load: np.ndarray  # DUT internal current
    i_supply: np.ndarray  # current through the shunt string (what is measured)
    v_dut: np.ndarray
    latches: np.ndarray  # shape (n, 3)
    samples: list[Sample] = field(default_factory=list)
    firmware_out: list = field(default_factory=list)


def _string_current(v_drop: float, bypassed: tuple[bool, bool, bool]) -> float:
    """Current through the string for a total drop, clamps included."""
    r_lin = R_SHUNTS_OHM[3] + sum(RON_OHM if b else R_SHUNTS_OHM[k] for k, b in enumerate(bypassed))
    i = v_drop / r_lin
    # A shunt whose voltage would pass the clamp knee hands the excess to its
    # clamp: knee + R_clamp in parallel. Iterate, the set can only grow.
    clamped = [False, False, False]
    for _ in range(3):
        changed = False
        for k in range(3):
            if not bypassed[k] and not clamped[k] and i * R_SHUNTS_OHM[k] > CLAMP_KNEE_V:
                clamped[k] = changed = True
        if not changed:
            break
        r = R_SHUNTS_OHM[3]
        v = v_drop
        for k in range(3):
            if bypassed[k]:
                r += RON_OHM
            elif clamped[k]:
                # Rk || (knee + Rc): above the knee, V = knee*Rk/(Rk+Rc) + I*(Rk||Rc)
                rk = R_SHUNTS_OHM[k]
                v -= CLAMP_KNEE_V * rk / (rk + CLAMP_R_OHM)
                r += rk * CLAMP_R_OHM / (rk + CLAMP_R_OHM)
            else:
                r += R_SHUNTS_OHM[k]
        i = max(v / r, 0.0)
    return i


def _shunt_voltages(i: float, bypassed) -> np.ndarray:
    v = np.empty(4)
    for k in range(3):
        if bypassed[k]:
            v[k] = i * RON_OHM
        else:
            vk = i * R_SHUNTS_OHM[k]
            if vk > CLAMP_KNEE_V:
                rk = R_SHUNTS_OHM[k]
                vk = CLAMP_KNEE_V * rk / (rk + CLAMP_R_OHM) + i * rk * CLAMP_R_OHM / (rk + CLAMP_R_OHM)
            v[k] = vk
    v[3] = i * R_SHUNTS_OHM[3]
    return v


def simulate(profile: Profile, t_stop_s: float, firmware: Callable[[Sample], tuple[int, ...]] | None = None,
             dt_s: float = 50e-9, dut_cap_f: float = DUT_CAP_F, seed: int = 1,
             start_latches: tuple[bool, bool, bool] = (False, False, False)) -> Run:
    """Run the instrument on a load profile. `firmware(sample)` returns the
    latch indices (1..3) to clear; it is called at every ADC sample."""
    n = int(round(t_stop_s / dt_s))
    t = np.arange(n) * dt_s
    i_load = profile.at(t)
    rng = np.random.default_rng(seed)

    latches = list(start_latches)
    pending = [None, None, None]  # time at which a triggered latch closes its switch
    clr_until = [-1.0, -1.0, -1.0]
    # Start at the DC point of the initial range.
    i0 = i_load[0]
    r0 = R_SHUNTS_OHM[3] + sum(RON_OHM if b else R_SHUNTS_OHM[k] for k, b in enumerate(latches))
    v_dut = SUPPLY_DUT_V - i0 * r0

    i_sup = np.empty(n)
    vdut = np.empty(n)
    lat = np.empty((n, 3), dtype=bool)
    vsense = np.empty((n, 4))
    sample_every = int(round(1 / (ADC_RATE_HZ * dt_s)))

    # Amplifier states, started settled on the initial shunt voltages.
    v0 = _shunt_voltages(i0, latches)
    amp_state = [dyn.steady_state(v0[k]) for k in range(4)]
    noise_sigma = NOISE_V_PER_RTHZ / math.sqrt(2 * dt_s)
    run = Run(t=t, i_load=i_load, i_supply=i_sup, v_dut=vdut, latches=lat)
    out = np.empty((n, 4))
    chunk_start = 0

    inject = np.zeros(4)  # extra current through each shunt this step (gate charge)
    inject_cap = 0.0  # extra current reaching the DUT capacitor this step
    for j in range(n):
        tj = t[j]
        bypassed = tuple(latches)
        i = _string_current(SUPPLY_DUT_V - v_dut, bypassed)
        vs = _shunt_voltages(i, bypassed)
        vs += inject * np.array([RON_OHM if (k < 3 and bypassed[k]) else R_SHUNTS_OHM[k] for k in range(4)])
        to_cap = inject_cap
        inject[:] = 0.0
        inject_cap = 0.0
        # comparators -> latches (with reaction delay, blocked during CLR)
        for k in range(3):
            if latches[k]:
                continue
            if tj < clr_until[k]:
                pending[k] = None
                continue
            if vs[k] > THRESHOLD_V and pending[k] is None:
                pending[k] = tj + REACTION_S
            if pending[k] is not None and tj >= pending[k]:
                latches[k] = True
                pending[k] = None
                # from the source of S(k+1) down through R(k+2)..R4 into the DUT capacitor
                inject[k + 1:] += CLOSE_CHARGE_C / dt_s
                inject_cap += CLOSE_CHARGE_C / dt_s
        # DUT capacitor: C dV/dt = I_string - I_load (explicit, dt << R*C)
        v_dut += (i + to_cap - i_load[j]) * dt_s / dut_cap_f
        i_sup[j], vdut[j], lat[j] = i, v_dut, latches
        vsense[j] = vs

        # ADC sample: run the amplifiers up to here, quantise, call firmware.
        if j % sample_every == 0:
            seg = slice(chunk_start, j + 1)
            for k in range(4):
                noisy = vsense[seg, k] + rng.normal(0.0, noise_sigma, j + 1 - chunk_start)
                out[seg, k], amp_state[k] = dyn.response(noisy, dt_s, SUPPLY_DUT_V, amp_state[k])
            chunk_start = j + 1
            codes = tuple(int(np.clip(round(out[j, k] / ADC_LSB_V), ADC_CODE_MIN, ADC_CODE_MAX))
                          for k in range(4))
            s = Sample(t=tj, codes=codes, latches=tuple(latches))
            run.samples.append(s)
            if firmware is not None:
                res = firmware(s)
                run.firmware_out.append(res)
                for k in res.get("clear", ()):
                    clr_until[k - 1] = tj + CLR_PULSE_S
                    latches[k - 1] = False
                    pending[k - 1] = None
                    # from the supply down through R1..Rk to the source of Sk, then out
                    # through the gate driver: it never reaches the DUT capacitor
                    inject[:k] += RELEASE_PROMPT_C / dt_s
                    v_dut -= RELEASE_CAP_C / dut_cap_f
    return run


def code_to_volts(code: int) -> float:
    return code * ADC_LSB_V
