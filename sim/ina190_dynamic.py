"""Linear dynamic model of the INA190A2, fitted on TI's model (J4).

AC response of the full macro-model (V_sense 10 and 25 mV, V_cm 3.3 V,
identical: the part is linear), fitted from 10 Hz to 300 kHz with

    H(s) = G (1 + s/wz) / ((1 + s/w1)(1 + s/w2))

G = 49.99719, f1 = 37.56 kHz, fz = 124.5 kHz, f2 = 155.7 kHz; error 0.055 dB
and 0.51 degrees over that band. The output is then clipped to the rails.

Discretisation: H(s)/G splits into two first-order sections,
A/(1 + s/w1) + B/(1 + s/w2), each integrated exactly for an input held
constant over a step (zero-order hold).
"""

from __future__ import annotations

import math

import numpy as np

from sim.front_end import INA190_TRANSFER

GAIN = INA190_TRANSFER["gain"]
F_POLE1_HZ = 37_560.0
F_ZERO_HZ = 124_467.0
F_POLE2_HZ = 155_652.0
# Output swing on a 5 V supply. The datasheet gives a few mV to each rail;
# the J3 runs never got near the top, and these limits only matter while a
# channel is overdriven, which the reconstruction blanks anyway.
OUT_MIN_V = 0.0
OUT_MAX_V = 4.98


def _partial_fractions() -> tuple[float, float]:
    w1, w2, wz = (2 * math.pi * f for f in (F_POLE1_HZ, F_POLE2_HZ, F_ZERO_HZ))
    a = (1 - w1 / wz) / (1 - w1 / w2)
    b = (1 - w2 / wz) / (1 - w2 / w1)
    return a, b


def response(v_sense: np.ndarray, dt_s: float, v_cm: float = 3.3, state: tuple[float, float] | None = None):
    """Output voltage for a sampled shunt voltage (one value per dt_s).

    Returns (v_out, final_state) so long runs can be processed in chunks.
    """
    a, b = _partial_fractions()
    k1 = math.exp(-2 * math.pi * F_POLE1_HZ * dt_s)
    k2 = math.exp(-2 * math.pi * F_POLE2_HZ * dt_s)
    x1, x2 = (0.0, 0.0) if state is None else state
    u = GAIN * np.asarray(v_sense, dtype=float)
    out = np.empty_like(u)
    for i, ui in enumerate(u):
        x1 = k1 * x1 + (1 - k1) * a * ui
        x2 = k2 * x2 + (1 - k2) * b * ui
        out[i] = x1 + x2
    offset = INA190_TRANSFER["offset_v"] + INA190_TRANSFER["cm_v_per_v"] * v_cm
    return np.clip(out + offset, OUT_MIN_V, OUT_MAX_V), (x1, x2)


def steady_state(v_sense: float) -> tuple[float, float]:
    """Filter state for a constant input (to start a run already settled)."""
    a, b = _partial_fractions()
    return (a * GAIN * v_sense, b * GAIN * v_sense)
