"""J3: automatic range switching, transients.

Scenarios (sim/switching_eval.py):
  T5  10 uA -> 300 mA in 1 us, DUT with 10 uF, from G1: all three switches
      must close in hardware.
  T6  back to 30 uA, then the firmware releases S3, S2, S1 one after the
      other with a CLR pulse.

These runs are slow (about 4 min in total), each is computed once.
"""

import math

import numpy as np
import pytest

from sim import ngspice
from sim import switching as sw
from sim import switching_eval as se
from sim.checks import check_close
from tools.fetch_models import model_path

# --- Vendor models against their datasheets ---------------------------------


def test_comparator_delay_matches_datasheet():
    # TLV3501 (SBOS321): 4.5 ns typ, 6.4 ns max at 25 degC for a 100 mV step
    # with 20 mV overdrive. Same step here, input common mode at 3.3 V.
    vth = 3.3 - 0.045
    net = "\n".join([
        "* tlv3501 delay", "Vs vs 0 5", f"Vm inm 0 {vth}",
        f"Vp inp 0 PWL(0 {vth - 0.08} 1u {vth - 0.08} 1.001u {vth + 0.02})",
        "XC inp inm 0 vs 0 out TLV3501", "Cl out 0 5p", ".include tlv3501.lib", ".end"])
    d = ngspice.run(net, "tran 0.05n 1.1u", ["v(out)"], includes=[model_path("tlv3501.lib")], compat="psa")
    t, v = d["scale"], d["v(out)"]
    delay = t[np.argmax((t > 1e-6) & (v > 2.5))] - 1.0005e-6
    assert 2e-9 <= delay <= 7e-9, f"ECHEC delai TLV3501: obtenu={delay:.3g} s attendu entre 2 ns et 7 ns"


def test_driver_delay_matches_datasheet():
    # UCC27511 (SLUSAW9): 13 ns typ propagation (4 to 23 ns), rise 8 ns typ
    # (12 max) into 1.8 nF at 12 V. Here: 10 V rail, the real CSD13306W gate.
    net = "\n".join([
        "* ucc27511 into the gate", "Vdd vdd 0 10", "Vin in 0 PWL(0 0 1u 0 1.002u 5)",
        "XD in 0 0 vdd outh outl UCC27511_TRANS", "Rh outh g 0.01", "Rl outl g 0.01",
        "XM d g 0 CSD13306W", "Vd d 0 0", ".include ucc27511.lib", ".include csd13306w.lib", ".end"])
    d = ngspice.run(net, "tran 0.1n 1.3u", ["v(g)"],
                    includes=[model_path("ucc27511.lib"), model_path("csd13306w.lib")], compat="psa")
    t, v = d["scale"], d["v(g)"]
    after = t > 1e-6
    t50 = t[np.argmax(after & (v > 5))] - 1.001e-6
    rise = t[np.argmax(after & (v > 9))] - t[np.argmax(after & (v > 1))]
    assert 4e-9 <= t50 <= 23e-9, f"ECHEC delai UCC27511: obtenu={t50:.3g} s attendu entre 4 et 23 ns"
    assert rise <= 12e-9, f"ECHEC montee de grille: obtenu={rise:.3g} s attendu <= 12 ns"


# --- T5: up-range ----------------------------------------------------------


@pytest.fixture(scope="module")
def up():
    return se.uprange_metrics()


def test_t5_all_switches_latch(up):
    assert all(up.latched), f"ECHEC verrous apres le saut: obtenu={up.latched} attendu=(True, True, True)"


@pytest.mark.parametrize("k", [1, 2, 3])
def test_t5_uprange_delay_meets_e6(up, k):
    # E6: <= 1 us from threshold crossing to the switch being driven on
    # (gate above 5 V, where VGS is already above 1.7 V for every DUT supply).
    delay = up.gate_delay_s[k - 1]
    assert 0 < delay <= 1e-6, f"ECHEC delai montee S{k}: obtenu={delay:.3g} s attendu <= 1e-06 s"


def test_t5_dut_dip_meets_e7(up):
    # E7: dip <= 100 mV. Until S1 closes, the 10 uF on the DUT side feeds the
    # step, so the DUT has to drop by about VTH * (1052/1000) = 47.3 mV for
    # R1 to see the 45 mV threshold; the 20 to 90 ns of reaction add little.
    dip = up.dut_before_v - up.dut_min_v
    check_close("creux DUT (V)", dip, 45e-3 * 1052.1 / 1000, rel=0.10)
    assert dip <= 100e-3, f"ECHEC creux DUT: obtenu={dip:.4g} V attendu <= 0.1 V (E7)"


def test_t5_final_burden(up):
    # In G4 at 300 mA: 0.3 A * (0.1 + 3 * 8.0 mOhm) = 37.2 mV.
    check_close("chute de tension finale (V)", sw.SUPPLY_DUT_V - up.dut_final_v, 0.3 * (0.1 + 3 * 8.0e-3), rel=0.02)


def test_t5_gate_charge_injection_is_small(up):
    # Charge that crosses R4 without coming from the supply (gate drive
    # returning through the sources). Measured about 40 nC per up-range.
    # Against 1 ms at 300 mA (300 uC) it must stay below 0.1 %.
    assert abs(up.injected_charge_c) <= 0.001 * 300e-6, (
        f"ECHEC charge injectee: obtenu={up.injected_charge_c:.3g} C attendu <= 3e-07 C"
    )


def test_t5_channel4_settles_like_its_bandwidth():
    # No gap: R4 is never bypassed and the full INA190 model never clips on
    # the real R4 waveform. What remains is bandwidth: one pole at 39 kHz has
    # tau = 1/(2*pi*39e3) = 4.08 us and reaches 1 % in tau*ln(100) = 18.8 us.
    tau = 1 / (2 * math.pi * 39.0e3)
    check_close("etablissement voie 4 a 1 % (s)", se.channel4_settling_s(), tau * math.log(100), rel=0.15)


# --- T6: down-range ---------------------------------------------------------


@pytest.fixture(scope="module")
def releases():
    return {r.switch: r for r in se.downrange_metrics(se.CLR_PULSE_S)}


@pytest.mark.parametrize("k", [1, 2, 3])
def test_t6_release_does_not_relatch(releases, k):
    assert not releases[k].relatched, f"ECHEC S{k} se reverrouille apres CLR: obtenu=True attendu=False"


@pytest.mark.parametrize("k", [1, 2, 3])
def test_t6_clr_pulse_covers_turn_off_spike(releases, k):
    # Opening Sk injects gate charge back through Rk; on R1 the comparator
    # stays high for about 0.5 us. The CLR pulse must outlast it with a
    # margin of at least 2.
    high = releases[k].comparator_high_s
    end = 0.0 if high is None else high[1]
    assert end * 2 <= se.CLR_PULSE_S, (
        f"ECHEC marge CLR pour S{k}: comparateur haut jusqu'a {end:.3g} s, CLR={se.CLR_PULSE_S:g} s, attendu marge >= 2"
    )


def test_t6_short_clr_pulse_relatches_s1():
    # The failure mode the CLR rule prevents: 0.3 us is shorter than the
    # 0.5 us turn-off spike on R1, so S1 closes again by itself.
    r1 = next(r for r in se.downrange_metrics(se.CLR_TOO_SHORT_S) if r.switch == 1)
    assert r1.relatched, "ECHEC: avec CLR=0.3 us, S1 devrait se reverrouiller (obtenu=False attendu=True)"
