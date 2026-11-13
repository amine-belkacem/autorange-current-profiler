"""Full four-range front end in a static range state (J2).

    vbus --R1 1k-- n1 --R2 50-- n2 --R3 2-- n3 --R4 0.1-- dut --> DUT
          S1, D1        S2, D2      S3, D3

Sk is a CSD13306W N-MOSFET (drain upstream, source downstream) that shorts
Rk when range k is exceeded; Dk is the clamp diode (anode upstream) that
limits the voltage across Rk while Sk is still off. R4 is never bypassed.
Each shunt is read by its own INA190A2 (gain 50).

How it is simulated, and why
----------------------------
Four INA190 macro-models on one shunt string make ngspice stall on most
points, whatever the solver options (J2 notes). The amplifier turned out to
be exactly linear, both at its inputs and at its output, so the problem
splits cleanly in two:

1. The network (shunts, MOSFETs, clamps, and each amplifier's input
   equivalent) is solved with a plain operating point. No INA190 model in
   it, so it converges every time. It gives the voltage across each shunt,
   the leakage currents and the burden voltage.
2. Each channel output is the INA190 transfer function applied to its
   shunt voltage.

Both equivalents were fitted on TI's model (power-up transients, V_sense
0.5..60 mV, V_cm 1.8..3.6 V) and the composition reproduces the J1
full-model slope (49 989.13 Ohm) exactly; tests/test_j2_front_end.py keeps
checking it. The gate drive is ideal here (10 V on, 0 V off); the driver
and the transients are J3.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from sim import ngspice
from tools.fetch_models import model_path

SUPPLY_DUT_V = 3.3
VREF_V = 0.1
GAIN = 50.0
GATE_ON_V = 10.0  # absolute gate rail; VGS = 10 - V(source) = 6.4..8.2 V
GATE_OFF_V = 0.0  # VGS = -V(source): firmly off

R_SHUNTS_OHM = (1e3, 50.0, 2.0, 0.1)
FULL_SCALE_A = (50e-6, 1e-3, 25e-3, 500e-3)
NODES = ("vbus", "n1", "n2", "n3", "dut")
N_RANGES = 4
MOSFET_MODEL = "csd13306w.lib"

# INA190A2 input equivalent (fit residual 6e-22 A, i.e. exactly linear):
#   I(IN+) = 0.1546 nA + 161.2 nA/V * V_sense + 11.8 pA/V * V_cm
#   I(IN-) = 0.1568 nA - 161.3 nA/V * V_sense + 10.8 pA/V * V_cm
# The V_sense terms are a 6.20 MOhm resistor between the two inputs.
INA190_INPUT = {
    "bias_p_a": 1.546e-10,
    "cm_p_a_per_v": 1.18e-11,
    "bias_m_a": 1.568e-10,
    "cm_m_a_per_v": 1.08e-11,
    "r_diff_ohm": 1 / 1.6125e-7,
}

# INA190A2 transfer function (fit residual 4.8 nV at the output):
#   v(out) = 0.0999508 V + 49.99719 * V_sense + 7.899 uV/V * V_cm
INA190_TRANSFER = {"offset_v": 0.099950809, "gain": 49.9971898, "cm_v_per_v": 7.899e-06}

# Clamp diode, parametrised by its saturation current IS. Low-leakage
# diodes such as the BAV199 are in the pA range (Nexperia: "typ. 3 pA"),
# small-signal ones in the nA range, Schottky diodes in the uA range.
CLAMP_IS_DEFAULT_A = 3e-12
CLAMP_N = 1.0
CLAMP_RS_OHM = 0.5


def transimpedance_ohm(channel: int) -> float:
    """Nominal v(out_k) per amp of DUT current, channel 1..4."""
    return GAIN * R_SHUNTS_OHM[channel - 1]


def amplifier_output(v_sense: float, v_cm: float) -> float:
    t = INA190_TRANSFER
    return t["offset_v"] + t["gain"] * v_sense + t["cm_v_per_v"] * v_cm


def netlist(range_k: int, current_a: float, dut_supply_v: float = SUPPLY_DUT_V,
            clamp_is_a: float = CLAMP_IS_DEFAULT_A, temp_c: float = 27.0,
            with_switches: bool = True, with_clamps: bool = True) -> str:
    """Shunt network in range `range_k` (1..4): S1..S(k-1) are on.

    `with_switches` / `with_clamps` = False remove those parts, which is how
    their effect is isolated (and how the J1 circuit is rebuilt).
    """
    if not 1 <= range_k <= N_RANGES:
        raise ValueError(f"range must be 1..{N_RANGES}, got {range_k}")
    p = INA190_INPUT
    lines = [
        f"* front end network, range G{range_k}, {current_a:.4g} A",
        f"Vbus vbus 0 {dut_supply_v}",
        f"Iload dut 0 DC {current_a:.9g}",
        f".model DCLAMP D(IS={clamp_is_a:.4g} N={CLAMP_N} RS={CLAMP_RS_OHM})",
        f".temp {temp_c}",
    ]
    for k in range(1, N_RANGES + 1):
        top, bottom = NODES[k - 1], NODES[k]
        lines += [
            f"R{k} {top} {bottom} {R_SHUNTS_OHM[k - 1]}",
            # amplifier k seen from its inputs
            f"Rin{k} {top} {bottom} {p['r_diff_ohm']:.6g}",
            f"Bip{k} {top} 0 I={{{p['bias_p_a']:.6g} + {p['cm_p_a_per_v']:.6g}*V({top})}}",
            f"Bim{k} {bottom} 0 I={{{p['bias_m_a']:.6g} + {p['cm_m_a_per_v']:.6g}*V({bottom})}}",
        ]
        if k == N_RANGES:
            continue
        if with_switches:
            gate = GATE_ON_V if k < range_k else GATE_OFF_V
            lines += [
                f"Vg{k} g{k} 0 {gate}",
                # 0 V sources in series measure the current each path takes from Rk.
                f"Vsw{k} {top} sd{k} 0",
                f"XS{k} sd{k} g{k} {bottom} CSD13306W",
            ]
        if with_clamps:
            lines += [f"Vcl{k} {top} ca{k} 0", f"D{k} ca{k} {bottom} DCLAMP"]
    if with_switches:
        lines.append(f".include {MOSFET_MODEL}")
    lines.append(".end")
    return "\n".join(lines)


@dataclass(frozen=True)
class Point:
    current_a: float
    range_k: int
    v_sense: tuple[float, ...]  # voltage across R1..R4
    vout: float  # output of channel range_k
    burden_v: float  # v(vbus) - v(dut)
    switch_leak_a: tuple[float, ...]  # current through S1..S3 (0 if absent)
    clamp_leak_a: tuple[float, ...]  # current through D1..D3 (0 if absent)


def operating_point(range_k: int, current_a: float, dut_supply_v: float = SUPPLY_DUT_V,
                    clamp_is_a: float = CLAMP_IS_DEFAULT_A, temp_c: float = 27.0,
                    with_switches: bool = True, with_clamps: bool = True) -> Point:
    sense = [f"v({NODES[k - 1]},{NODES[k]})" for k in range(1, N_RANGES + 1)]
    names = [f"vs{k}" for k in range(1, N_RANGES + 1)]
    lets = [f"let {n} = {s}" for n, s in zip(names, sense)]
    vectors = names + ["burden"]
    if with_switches:
        vectors += [f"i(vsw{k})" for k in range(1, N_RANGES)]
    if with_clamps:
        vectors += [f"i(vcl{k})" for k in range(1, N_RANGES)]

    data = ngspice.run(
        netlist(range_k, current_a, dut_supply_v, clamp_is_a, temp_c, with_switches, with_clamps),
        commands="op\n" + "\n".join(lets) + "\nlet burden = v(vbus)-v(dut)",
        vectors=vectors,
        includes=[model_path(MOSFET_MODEL)] if with_switches else [],
        compat="psa",
    )
    v_sense = tuple(float(data[n][0]) for n in names)
    v_cm = dut_supply_v  # the inputs sit within 62 mV of the DUT supply
    zeros = (0.0,) * (N_RANGES - 1)
    return Point(
        current_a=current_a,
        range_k=range_k,
        v_sense=v_sense,
        vout=amplifier_output(v_sense[range_k - 1], v_cm),
        burden_v=float(data["burden"][0]),
        switch_leak_a=tuple(float(data[f"i(vsw{k})"][0]) for k in range(1, N_RANGES)) if with_switches else zeros,
        clamp_leak_a=tuple(float(data[f"i(vcl{k})"][0]) for k in range(1, N_RANGES)) if with_clamps else zeros,
    )


def sweep(range_k: int, currents_a: np.ndarray, **kwargs) -> list[Point]:
    return [operating_point(range_k, float(i), **kwargs) for i in currents_a]
