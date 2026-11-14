"""Range-switch threshold built from real parts (J7).

J3 used an ideal 45 mV source between the top of each shunt and the
comparator input. On the board:

    top --R_OFF--+-- comparator IN+          IN- = bottom of the shunt
                 |
                 D  CSD17483F4 (drain)
                 S---+--- OPA388 IN-          OPA388 IN+ = 0.1 V (the REF voltage)
                     Rs
                     |
                    GND

The op amp forces 0.1 V across Rs, so the MOSFET sinks 0.1 V / Rs through
R_OFF whatever the DUT supply: IN+ sits R_OFF x 0.1 V / Rs below the top of
the shunt. With E96 values 47.5 kOhm and 105 kOhm: 45.24 mV.

A resistor divider to ground would not do: its threshold would scale with
the DUT supply (24.5 mV at 1.8 V for 45 mV at 3.3 V), below the 70 %
down-range point at 1.8 V, which means range chatter.
"""

from __future__ import annotations

import numpy as np

from sim import ngspice
from tools.fetch_models import model_path

R_OFF_OHM = 47.5e3
R_SINK_OHM = 105e3
V_SET_V = 0.1
GATE_R_OHM = 1e3  # op amp output to gate: isolates the gate capacitance
THRESHOLD_V = R_OFF_OHM * V_SET_V / R_SINK_OHM  # 45.24 mV
SINK_A = V_SET_V / R_SINK_OHM  # 0.952 uA

MODELS = ("tlv3501.lib", "opax388.lib", "csd17483f4.lib")

# Supplies ramp up from 0 V and the run starts with `uic`: with every
# source at its final value, ngspice cannot find the initial point of the
# op amp + MOSFET + comparator models. The MOSFET model has a 10 nF gate
# network, so the sink needs about 150 us to settle after power-up.
RAMP_S = 20e-6
SETTLE_S = 500e-6


def netlist(v_top: float, v_sense: str, ideal: bool = False) -> str:
    """One comparator. `v_sense` is a SPICE source value (DC or PWL) for top - bottom."""
    lines = [
        "* range threshold",
        f"Vs vs 0 PWL(0 0 {RAMP_S} 5)",
        f"Vtop top 0 PWL(0 0 {RAMP_S} {v_top})",
        f"Vsh top bottom {v_sense}",
        "XC inp bottom 0 vs 0 cmp TLV3501",
        "Cl cmp 0 5p",
    ]
    if ideal:
        lines.append(f"Vth top inp {THRESHOLD_V}")
    else:
        lines += [
            f"Roff top inp {R_OFF_OHM}",
            "XM inp g ns CSD17483F4",
            f"Rs ns 0 {R_SINK_OHM}",
            f"Vset set 0 PWL(0 0 {RAMP_S} {V_SET_V})",
            "XA set ns vs 0 oa OPAx388",
            f"Rg oa g {GATE_R_OHM}",
        ]
    lines += [f".include {m}" for m in MODELS] + [".end"]
    return "\n".join(lines)


def _run(net: str, cmd: str, vectors):
    return ngspice.run(net, cmd, vectors, includes=[model_path(m) for m in MODELS], compat="psa",
                       timeout_s=600)


def static_threshold(v_top: float) -> dict[str, float]:
    """Offset between the top of the shunt and IN+, and the sink current, settled, at 0 sense voltage."""
    d = _run(netlist(v_top, "0"), f"tran 50n {SETTLE_S} 0 50n uic\nlet off = v(top)-v(inp)\nlet vrs = v(ns)",
             ["off", "vrs"])
    return {"offset_v": float(d["off"][-1]), "sink_a": float(d["vrs"][-1]) / R_SINK_OHM}


def delay(v_top: float, slope_v_per_s: float | None, ideal: bool) -> float:
    """Time from the shunt voltage crossing the nominal threshold to the comparator output at 2.5 V.

    slope None: a 1 ns step from 0 to 100 mV after settling (the fast cascade of J3).
    Otherwise a ramp from 0 after settling (S1 in J3 rose at about 26 mV/us).
    """
    t0 = SETTLE_S
    if slope_v_per_s is None:
        src = f"PWL(0 0 {t0} 0 {t0 + 1e-9} 0.1)"
        t_cross = t0 + 1e-9 * THRESHOLD_V / 0.1
        stop = t0 + 2e-6
    else:
        t_end = t0 + 0.1 / slope_v_per_s
        src = f"PWL(0 0 {t0} 0 {t_end} 0.1)"
        t_cross = t0 + THRESHOLD_V / slope_v_per_s
        stop = t_end + 1e-6
    # save: keeping every internal node of three macro-models over 500 us
    # asks ngspice for 1.4 GB.
    d = _run(netlist(v_top, src, ideal), f"save v(cmp)\ntran 1n {stop} 0 20n uic", ["v(cmp)"])
    t, v = d["scale"], d["v(cmp)"]
    after = t > t0
    if not (after & (v > 2.5)).any():
        raise ngspice.SimulationError("comparator never switched")
    return float(t[after][np.argmax(v[after] > 2.5)] - t_cross)
