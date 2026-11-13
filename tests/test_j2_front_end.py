"""J2: the four ranges in static states, with switches, clamps and burden.

Circuit and method: sim/front_end.py. The network is solved with plain
operating points; the INA190 enters as its input equivalent and its
transfer function, both fitted on TI's model. The first tests check that
this decomposition gives the same numbers as the full models.
"""

import numpy as np
import pytest

from sim import front_end as fe
from sim import front_end_eval as fv
from sim import ngspice
from sim.checks import check_close
from tools.fetch_models import model_path

# --- MOSFET model against the datasheet --------------------------------------


def _mosfet_op(gate: str, drain: str, temp_c: float, vectors: list[str]):
    net = "\n".join(["* mosfet", gate, drain, "XM d g s CSD13306W", f".temp {temp_c}",
                     ".include csd13306w.lib", ".end"])
    return ngspice.run(net, "op", vectors, includes=[model_path("csd13306w.lib")], compat="psa")


def test_mosfet_ron_matches_datasheet():
    # CSD13306W datasheet (SLPS537): R_DS(on) = 8.8 mOhm typical at VGS = 4.5 V.
    data = _mosfet_op("Vg g 0 4.5\nVs s 0 0", "Id 0 d 0.5", 25.0, ["v(d)"])
    check_close("Ron a VGS=4.5 V (ohm)", data["v(d)"][0] / 0.5, 8.8e-3, rel=0.10)


def test_mosfet_off_leakage_is_negligible():
    # Off state in G1: VGS = -3.3 V, VDS up to 50 mV. Even at 50 degC the
    # model must stay under 1 nA, i.e. 2 % of the 50 nA error floor.
    data = _mosfet_op("Vg g 0 0\nVs s 0 3.25", "Vd d 0 3.3", 50.0, ["i(vd)"])
    leak = -data["i(vd)"][0]
    assert abs(leak) <= 1e-9, f"ECHEC fuite MOSFET bloque a 50 C: obtenu={leak:.3g} A attendu <= 1e-09 A"


# --- The decomposition reproduces the full models ----------------------------


def test_network_rebuilds_j1_slope():
    # Without switches and clamps the network is the J1 circuit, where the
    # full INA190 model gave a slope of 49 989.13 Ohm. By hand: the 6.20 MOhm
    # input equivalent in parallel with R1 gives 999.839 Ohm, times the
    # fitted gain 49.99719 = 49 989.13 Ohm.
    lo = fe.operating_point(1, 2e-6, with_switches=False, with_clamps=False)
    hi = fe.operating_point(1, 40e-6, with_switches=False, with_clamps=False)
    check_close("pente G1 reconstruite (ohm)", (hi.vout - lo.vout) / 38e-6, 49989.13, rel=2e-6)


# Error (nA) of the channel being read, from power-up transients with all
# four full INA190 models, at the points where that circuit converged
# (ngspice 47, CSD13306W, clamp IS = 3 pA, 27 degC, 3.3 V). See docs/j2-front-end.md.
FULL_MODEL_ERRORS_NA = [
    (2, 40e-6, -10.829),
    (3, 1e-3, -287.154),
    (3, 12.5e-3, -937.280),
    (3, 25e-3, -1643.854),
    (4, 20e-3, -5749.193),
    (4, 0.5, -32753.490),
]


@pytest.mark.parametrize("range_k,current,full_err_na", FULL_MODEL_ERRORS_NA)
def test_reduced_model_matches_full_model(range_k, current, full_err_na):
    p = fe.operating_point(range_k, current)
    ideal = fe.VREF_V + fe.transimpedance_ohm(range_k) * current
    full_vout = ideal + full_err_na * 1e-9 * fe.transimpedance_ohm(range_k)
    # 2 uV at the output: 0.04 nA in G1, 0.4 uA in G4, far below any spec.
    check_close(f"sortie G{range_k} a {current:g} A (V)", p.vout, full_vout, abs_=2e-6)


# --- Requirements ------------------------------------------------------------


@pytest.mark.parametrize("range_k", [1, 2, 3, 4])
def test_t1_each_range_meets_e2_after_calibration(range_k):
    res = fv.range_accuracy(range_k)
    limit = fv.spec_limit_a(res.current)
    worst = int(np.argmax(np.abs(res.error_cal) / limit))
    assert np.all(np.abs(res.error_cal) <= limit), (
        f"ECHEC G{range_k} a {res.current[worst]:.3g} A: obtenu={res.error_cal[worst]:.3g} A "
        f"attendu |erreur| <= {limit[worst]:.3g} A"
    )
    # The calibration must not hide a wiring mistake: slope within 0.5 % of 50 x Rk.
    check_close(f"pente calibree G{range_k} (ohm)", res.calibration.slope_ohm,
                fe.transimpedance_ohm(range_k), rel=0.005)


@pytest.mark.parametrize("range_k,expected_v", [
    # Full-scale burden by hand, MOSFETs on at about 8.0 mOhm (VGS around 6.7 V):
    (1, 50e-6 * (1000 + 50 + 2 + 0.1)),        # 52.605 mV, all shunts in series
    (2, 1e-3 * (8.0e-3 + 50 + 2 + 0.1)),       # 52.108 mV
    (3, 25e-3 * (2 * 8.0e-3 + 2 + 0.1)),       # 52.90 mV
    (4, 0.5 * (3 * 8.0e-3 + 0.1)),             # 62.0 mV
])
def test_t4_burden_at_full_scale(range_k, expected_v):
    p = fe.operating_point(range_k, fe.FULL_SCALE_A[range_k - 1])
    check_close(f"chute de tension pleine echelle G{range_k} (V)", p.burden_v, expected_v, rel=0.01)


def test_t4_burden_curve_below_spec():
    curve = fv.burden_curve()
    worst = float(curve["burden"].max())
    assert worst <= 100e-3, f"ECHEC chute de tension max: obtenu={worst:.4g} V attendu <= 0.1 V (E5)"


# --- Clamp leakage budget ----------------------------------------------------


@pytest.mark.parametrize("clamp_is,should_pass", [
    (3e-12, True),    # low-leakage class (BAV199: "typ. 3 pA")
    (3e-10, True),    # the largest IS I accept
    (1e-9, False),    # ordinary small-signal diode class
    (1e-6, False),    # Schottky class
])
def test_clamp_leakage_budget(clamp_is, should_pass):
    # Calibrated at 27 degC, used at 50 degC: the clamp may use at most 10 %
    # of the E2 limit anywhere on G1.
    ratio = fv.g1_worst_ratio_hot(clamp_is)
    within = ratio <= fv.CLAMP_BUDGET_SHARE
    assert within == should_pass, (
        f"ECHEC budget de fuite du clamp, IS={clamp_is:g} A: obtenu ratio={ratio:.4g}, "
        f"attendu {'<=' if should_pass else '>'} {fv.CLAMP_BUDGET_SHARE}"
    )
