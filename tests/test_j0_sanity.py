"""J0: check the simulation chain against values computed by hand.

Circuit: sim/netlists/j0_shunt_ideal_amp.cir
  3.3 V supply -> 1 kOhm shunt -> current sink (swept 0 to 50 uA)
  ideal difference amplifier with a gain of 50 across the shunt

Hand calculation at the top of the sweep, I = 50 uA:
  burden  = I * R      = 50e-6 * 1e3 = 0.050 V
  v(out)  = gain * I*R = 50 * 0.050  = 2.500 V
  v(dut)  = 3.3 - 0.05               = 3.250 V
Both are linear in I, so every sweep point follows the same formulas.

The expected constants below are written out again on purpose instead of
being read from the netlist: the test must not trust the file it checks.
"""

from pathlib import Path

import numpy as np
import pytest

from sim import ngspice
from sim.checks import check_close, check_curve

NETLIST = Path(__file__).resolve().parents[1] / "sim" / "netlists" / "j0_shunt_ideal_amp.cir"

SUPPLY_V = 3.3
SHUNT_OHM = 1e3
GAIN = 50.0
SWEEP_STOP_A = 50e-6
SWEEP_STEP_A = 5e-6
EXPECTED_POINTS = 11  # 0, 5, ..., 50 uA

# A linear circuit is solved to machine precision; 12 printed digits leave
# rounding well below these limits.
REL_TOL = 1e-9
ABS_TOL_V = 1e-12


@pytest.fixture(scope="module")
def sweep():
    netlist = ngspice.load_netlist(NETLIST)
    return ngspice.run(
        netlist,
        commands=f"dc Iload 0 {SWEEP_STOP_A} {SWEEP_STEP_A}\nlet burden = v(vbus)-v(dut)",
        vectors=["v(out)", "v(dut)", "burden"],
    )


def test_simulator_version():
    # The vendor models behave differently across ngspice versions (v42
    # inflates their noise 3500x), so the version is checked, not assumed.
    found = ngspice.version()
    assert found >= ngspice.MIN_VERSION, (
        f"ECHEC version de ngspice: obtenu={found} attendu>={ngspice.MIN_VERSION}"
    )


def test_sweep_has_expected_points(sweep):
    check_close("nombre de points", len(sweep["scale"]), EXPECTED_POINTS, abs_=0.5)
    check_close("dernier point du balayage (A)", sweep["scale"][-1], SWEEP_STOP_A, rel=1e-12)


def test_burden_is_i_times_r(sweep):
    current = sweep["scale"]
    check_curve("chute de tension (V)", current, sweep["burden"], current * SHUNT_OHM,
                rel=REL_TOL, abs_=ABS_TOL_V)
    # Hand value at 50 uA, written out to catch a wrong formula above.
    check_close("chute de tension a 50 uA (V)", sweep["burden"][-1], 0.050, rel=REL_TOL)


def test_amplifier_output_is_gain_times_burden(sweep):
    current = sweep["scale"]
    check_curve("sortie ampli (V)", current, sweep["v(out)"], GAIN * current * SHUNT_OHM,
                rel=REL_TOL, abs_=ABS_TOL_V)
    check_close("sortie ampli a 50 uA (V)", sweep["v(out)"][-1], 2.500, rel=REL_TOL)


def test_dut_voltage(sweep):
    current = sweep["scale"]
    check_curve("tension DUT (V)", current, sweep["v(dut)"], SUPPLY_V - current * SHUNT_OHM,
                rel=REL_TOL, abs_=ABS_TOL_V)
    check_close("tension DUT a 50 uA (V)", sweep["v(dut)"][-1], 3.250, rel=REL_TOL)


def test_malformed_line_is_an_error():
    # ngspice drops "Rsh a b" (no value) with a mere warning and simulates the
    # rest; the wrapper must refuse that instead of returning numbers.
    broken = "* broken\nV1 a 0 1\nRsh a b\nR2 a 0 1k\n.end\n"
    with pytest.raises(ngspice.SimulationError, match="dropped a netlist line"):
        ngspice.run(broken, commands="op", vectors=["v(a)"])


def test_unknown_vector_is_an_error():
    netlist = "* ok\nV1 a 0 1\nR1 a 0 1k\n.end\n"
    with pytest.raises(ngspice.SimulationError, match="no such vector"):
        ngspice.run(netlist, commands="op", vectors=["v(missing)"])


def test_check_curve_reports_worst_point():
    # The checker itself must fail loudly, otherwise every test above is blind.
    x = np.array([1.0, 2.0, 3.0])
    with pytest.raises(AssertionError, match=r"ECHEC demo: 1/3 points .* x=2"):
        check_curve("demo", x, np.array([1.0, 2.5, 3.0]), x, abs_=0.1)
