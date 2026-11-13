"""Automatic range switching, transient (J3).

Per bypassed shunt k (k = 1..3):

    top --Rk-- bottom
     |  Dk  |            clamp diode, anode on top
     |  Sk  |            CSD13306W, drain on top, source on bottom
    CMPk: TLV3501, high when V(top) - V(bottom) > VTH
    LATCHk: set by CMPk, reset by the RP2040 (down-range)
    DRVk: UCC27511 from a 10 V rail, gate through RG

Up-range is entirely in hardware: comparator -> latch -> driver -> gate,
no firmware in the loop. Without the latch the loop would oscillate: once
Sk shorts Rk, the comparator sees ~I*Ron and lets go.

What is a vendor model and what is not:
- vendor models: CSD13306W, TLV3501, UCC27511;
- INA190A2: input equivalent from J2 (the outputs are computed later from
  the shunt voltages, it is a linear part);
- clamp diode: parametric (IS, TT, CJO) until I can get a vendor model;
- latch: behavioural, about 3 ns, standing for a 74LVC1G74-class
  flip-flop (async SET from the comparator, CLR from the RP2040);
- threshold: an ideal 45 mV offset source; how to build it is open (J7).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from sim import ngspice
from sim.front_end import FULL_SCALE_A, INA190_INPUT, NODES, R_SHUNTS_OHM
from tools.fetch_models import model_path

SUPPLY_AMP_V = 5.0
SUPPLY_DUT_V = 3.3
GATE_RAIL_V = 10.0
THRESHOLD_FRACTION = 0.9  # up-range at 90 % of full scale: 45 mV across Rk
THRESHOLD_V = THRESHOLD_FRACTION * 50e-3
GATE_RESISTOR_OHM = 2.0
LATCH_R_OHM, LATCH_C_F = 1e3, 3e-12  # 3 ns behavioural latch

# DUT: decoupling as a typical module would have it.
DUT_CAP_F = 10e-6
DUT_CAP_ESR_OHM = 10e-3

# Clamp diode (low-leakage silicon). IS from the J2 budget; TT is the order
# of magnitude of the BAV199 "switching time typ. 0.8 us" (Nexperia).
CLAMP = {"IS": 3e-12, "N": 1.0, "RS": 0.5, "TT": 0.8e-6, "CJO": 2e-12}

MODELS = ("csd13306w.lib", "tlv3501.lib", "ucc27511.lib")
N_SWITCHES = 3


@dataclass(frozen=True)
class Scenario:
    """DUT current profile and firmware resets, all times in seconds."""

    i_start_a: float = 10e-6
    i_step_a: float = 300e-3
    t_step_s: float = 10e-6
    rise_s: float = 1e-6
    t_stop_s: float = 40e-6
    step_s: float = 1e-9  # output grid (ngspice interpolates onto it)
    # Internal step limit. 5 ns or more and ngspice stalls a few us after the
    # range change (in the MOSFET gate diode or the threshold source).
    max_step_s: float = 1e-9
    # Optional extra PWL points (time, current) after the step, for down-range runs.
    tail: tuple[tuple[float, float], ...] = ()
    # Firmware resets per latch: list of (t_assert, t_release) pulses.
    resets: dict[int, tuple[tuple[float, float], ...]] = field(default_factory=dict)
    dut_supply_v: float = SUPPLY_DUT_V
    clamp: dict = field(default_factory=lambda: dict(CLAMP))


def _pwl(points) -> str:
    return "PWL(" + " ".join(f"{t:.9g} {v:.9g}" for t, v in points) + ")"


# A latch is bistable, so the DC solution may start it set. The RP2040
# holds every CLR line at boot, which the first reset pulse stands for.
BOOT_RESET_S = 2e-6


def _reset_source(pulses) -> str:
    # 100 ns edges: with 5 ns ones ngspice stalls in the MOSFET's gate
    # protection diode right when the boot reset is released.
    edge = 100e-9
    pts = [(0.0, 5.0), (BOOT_RESET_S, 5.0), (BOOT_RESET_S + edge, 0.0)]
    for t_on, t_off in pulses:
        pts += [(t_on, 0.0), (t_on + edge, 5.0), (t_off, 5.0), (t_off + edge, 0.0)]
    return _pwl(pts)


def netlist(sc: Scenario) -> str:
    load = [(0.0, sc.i_start_a), (sc.t_step_s, sc.i_start_a), (sc.t_step_s + sc.rise_s, sc.i_step_a)]
    load += list(sc.tail)
    c = sc.clamp
    p = INA190_INPUT
    lines = [
        "* automatic range switching",
        f"Vamp vs 0 {SUPPLY_AMP_V}",
        f"Vdrv vdd 0 {GATE_RAIL_V}",
        f"Vbus vbus 0 {sc.dut_supply_v}",
        f"Iload dut 0 {_pwl(load)}",
        f"Cdut dut cesr {DUT_CAP_F}",
        f"Resr cesr 0 {DUT_CAP_ESR_OHM}",
        f".model DCLAMP D(IS={c['IS']:.4g} N={c['N']} RS={c['RS']} TT={c['TT']:.4g} CJO={c['CJO']:.4g})",
        # 1 nS across every junction (ngspice default 1 pS). Needed for
        # the transient to get past the latch releases; it adds 0.7 nA at
        # 0.7 V and 30 pA at 30 mV: nothing next to a range change (mA to A).
        # The static accuracy work (J1, J2) does not use it.
        ".options gmin=1e-9",
        # Write results on the regular output grid instead of every internal
        # step: a 200 us run at 1 ns would otherwise be hundreds of MB of text.
        ".options interp",
    ]
    for k in range(1, len(NODES)):
        top, bottom = NODES[k - 1], NODES[k]
        lines += [
            f"R{k} {top} {bottom} {R_SHUNTS_OHM[k - 1]}",
            f"Rin{k} {top} {bottom} {p['r_diff_ohm']:.6g}",
            f"Bip{k} {top} 0 I={{{p['bias_p_a']:.6g} + {p['cm_p_a_per_v']:.6g}*V({top})}}",
            f"Bim{k} {bottom} 0 I={{{p['bias_m_a']:.6g} + {p['cm_m_a_per_v']:.6g}*V({bottom})}}",
        ]
        if k > N_SWITCHES:
            continue
        lines += [
            f"Vsw{k} {top} sd{k} 0",
            f"XS{k} sd{k} g{k} {bottom} CSD13306W",
            f"Vcl{k} {top} ca{k} 0",
            f"D{k} ca{k} {bottom} DCLAMP",
            # comparator: IN+ = top - VTH, IN- = bottom, SHDN low (enabled)
            f"Vth{k} {top} th{k} {THRESHOLD_V}",
            f"XC{k} th{k} {bottom} 0 vs 0 cmp{k} TLV3501",
            # latch: q goes high when cmp is high, stays high until rst
            f"Vrst{k} rst{k} 0 {_reset_source(sc.resets.get(k, ()))}",
            f"Bq{k} qa{k} 0 V={{5*u(u(V(cmp{k})-2.5)+u(V(q{k})-2.5)-0.5)*u(2.5-V(rst{k}))}}",
            f"Rq{k} qa{k} q{k} {LATCH_R_OHM}",
            f"Cq{k} q{k} 0 {LATCH_C_F}",
            # driver, non-inverting (IN- grounded), split outputs through RG
            f"XD{k} q{k} 0 0 vdd oh{k} ol{k} UCC27511_TRANS",
            f"Rgh{k} oh{k} g{k} {GATE_RESISTOR_OHM}",
            f"Rgl{k} ol{k} g{k} {GATE_RESISTOR_OHM}",
        ]
    lines += [f".include {m}" for m in MODELS]
    lines.append(".end")
    return "\n".join(lines)


VECTORS = (
    ["v(vbus)", "v(dut)", "i(vbus)"]
    + [f"v({NODES[k - 1]},{NODES[k]})" for k in range(1, 5)]
    + [f"v(g{k})" for k in range(1, 4)]
    + [f"v(cmp{k})" for k in range(1, 4)]
    + [f"v(q{k})" for k in range(1, 4)]
    + [f"i(vcl{k})" for k in range(1, 4)]
    + [f"i(vsw{k})" for k in range(1, 4)]
)


def simulate(sc: Scenario, timeout_s: float = 600) -> dict[str, np.ndarray]:
    names = [f"vs{k}" for k in range(1, 5)]
    lets = "\n".join(f"let vs{k} = v({NODES[k - 1]},{NODES[k]})" for k in range(1, 5))
    lets += "\nlet ir4 = vs4/" + f"{R_SHUNTS_OHM[3]}"
    vectors = [v for v in VECTORS if not v.startswith("v(vbus,") and "," not in v] + names + ["ir4"]
    data = ngspice.run(
        netlist(sc),
        # Explicit maximum step: by default ngspice lets it grow with the run
        # length, and on a 400 us run the comparator models then stall.
        commands=f"tran {sc.step_s} {sc.t_stop_s} 0 {sc.max_step_s}\n{lets}",
        vectors=vectors,
        includes=[model_path(m) for m in MODELS],
        compat="psa",
        timeout_s=timeout_s,
    )
    data["time"] = data["scale"]
    return data
