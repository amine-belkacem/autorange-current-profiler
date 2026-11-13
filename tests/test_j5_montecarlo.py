"""J5: Monte Carlo on tolerances and temperature, calibrated at 27 degC.

Assumptions are listed in sim/montecarlo.py (datasheet max = 3 sigma,
uniform resistor tolerance and TCR, log-normal clamp leakage). Each test
on a group of parameters compares the simulation with a hand bound for
the worst case over 0..50 degC, i.e. 27 degC away from the calibration
(0 degC is further from 27 degC than 50 degC is; my first version of these
bounds used 23 degC and the shunt test caught it).
"""

import math

import numpy as np
import pytest

from sim import montecarlo as mc
from sim.checks import check_close
from sim.front_end import INA190_TRANSFER

N_RUNS = 100
DT = max(abs(t - mc.T_CAL_C) for t in mc.TEMPS_C)  # 27 degC (0 degC end)


@pytest.fixture(scope="module")
def direct():
    return mc.run_many(N_RUNS)


@pytest.fixture(scope="module")
def groups():
    runs = mc.run_groups(30)
    return {g: np.array([r["worst"] for r in runs if r["group"] == g]) for g in mc.GROUPS}


def test_channel_output_typical_by_hand():
    # Typical instrument, 27 degC: v = 0.0999508 + 7.899e-6 * 3.3 + 49.99719 * Vsense.
    # At 25 mV: 0.0999508 + 0.0000261 + 1.2499298 = 1.3499066 V.
    v = mc.channel_output(mc.typical(), 1, np.array([25e-3]), mc.T_CAL_C)[0]
    check_close("sortie typique a 25 mV (V)", v, 1.3499066, abs_=1e-6)


def test_e10_yield_after_calibration(direct):
    # E10: >= 95 % of instruments meet E2 after calibration. With N runs all
    # passing, the one-sided 95 % lower bound on the yield is 0.05**(1/N):
    # 97.0 % for N = 100.
    worst = np.array([max(r["worst"].values()) for r in direct])
    passed = int((worst <= 1.0).sum())
    assert passed == N_RUNS, f"ECHEC rendement E2 0-50 C: obtenu={passed}/{N_RUNS} attendu={N_RUNS}/{N_RUNS}"
    assert 0.05 ** (1 / N_RUNS) >= 0.95


def test_calibration_is_needed(direct):
    # Without calibration (nominal gain and offset), gain error (0.3 % max)
    # and shunt tolerance (0.5 % max) use about half the limit on a typical
    # unit; some units must fail. Otherwise the model would be too kind.
    raw = np.array([r["raw_worst_27c"] for r in direct])
    assert np.median(raw) > 0.3, f"ECHEC erreur sans calibration trop faible: mediane={np.median(raw):.3g}"
    assert (raw > 1.0).any(), "ECHEC: aucun instrument hors E2 sans calibration, le modele est suspect"


def test_shunt_tcr_by_hand(groups):
    # Worst: R3 or R4 at 50 ppm/degC, 27 degC away: 1.35e-3 of the reading,
    # i.e. 0.135 of the 1 % limit (the 50 nA floor only helps).
    bound = 50e-6 * DT / 0.01
    assert groups["shunts"].max() <= 1.05 * bound, f"ECHEC shunts: obtenu={groups['shunts'].max():.3g} attendu <= {bound:.3g}"
    assert groups["shunts"].max() >= 0.5 * bound, f"ECHEC shunts trop faibles: obtenu={groups['shunts'].max():.3g}"


def test_offset_drift_by_hand(groups):
    # Worst: G3 at its 0.7 mA bottom. 3-sigma drift 80 nV/degC * 27 = 2.16 uV,
    # over 2 Ohm = 1.08 uA, against 1 % * 0.7 mA + 50 nA = 7.05 uA: 0.153.
    # Gaussian draws reach 3 sigma rarely in 30 runs, so the check is an upper bound.
    bound = 80e-9 * DT / 2.0 / (0.01 * 0.7e-3 + 50e-9)
    assert groups["amp_offset"].max() <= 1.1 * bound, (
        f"ECHEC offset: obtenu={groups['amp_offset'].max():.3g} attendu <= {bound:.3g}"
    )


def test_references_by_hand(groups):
    # REF (0.1 V) and ADC reference, both <= 20 ppm/degC (uniform), at G3's
    # bottom: REF moves the output by 0.1 V * 20e-6 * 27 = 54 uV, i.e.
    # 1.08 uV at the input, 0.54 uA (0.077 of 7.05 uA); the ADC drift moves
    # the same offset again (0.077) plus 5.4e-4 of the reading (0.054).
    ref = 0.1 * 20e-6 * DT / INA190_TRANSFER["gain"] / 2.0 / (0.01 * 0.7e-3 + 50e-9)
    bound = 2 * ref + 20e-6 * DT / 0.01
    assert groups["references"].max() <= 1.05 * bound, (
        f"ECHEC references: obtenu={groups['references'].max():.3g} attendu <= {bound:.3g}"
    )


def test_small_contributors(groups):
    # Gain drift (7 ppm/degC max), nonlinearity (0.01 %) and leakage/bias
    # must stay small next to the three above.
    for g, limit in (("amp_gain", 0.05), ("nonlinearity", 0.08), ("leakage_bias", 0.05)):
        assert groups[g].max() <= limit, f"ECHEC groupe {g}: obtenu={groups[g].max():.3g} attendu <= {limit}"


def test_cross_calibration_matches_direct(direct):
    # G1 calibrated on two references; G2..G4 from the finer channel at 80 %
    # of its range plus a zero reading, averaged 1 s. Same instruments.
    cross = mc.run_many_cross(50)
    w_cross = np.array([max(r["worst"].values()) for r in cross])
    w_direct = np.array([max(r["worst"].values()) for r in direct[:50]])
    assert (w_cross <= 1.0).all(), f"ECHEC calibration croisee: pire={w_cross.max():.3g} attendu <= 1"
    check_close("mediane croisee vs directe", float(np.median(w_cross)), float(np.median(w_direct)), rel=0.2)
