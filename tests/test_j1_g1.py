"""J1: G1 channel (1 kOhm shunt, 0 to 50 uA) with real amplifier models.

Three candidates, all with a nominal gain of 50 (v(out) = 0.1 V + 50 kOhm * I):
  - INA190A2, current-sense amplifier
  - three OPA388 as an instrumentation amplifier (stage 1 gain 10, stage 2 gain 5)
  - INA333 instrumentation amplifier (bandwidth only, its model does not
    converge in DC, see docs/j1-g1-channel.md)

Each test states the value I expect and where it comes from (datasheet or
hand calculation). The models need `python tools/fetch_models.py` first.
"""

import math

import numpy as np
import pytest

from sim import g1_channel as g1
from sim import g1_eval as ev
from sim.checks import check_close

DUT_SUPPLIES_V = (1.8, 3.3, 3.6)  # spec E9: 1.8 to 3.6 V


@pytest.fixture(scope="module")
def ina190_dyn():
    return ev.dynamics(g1.BY_KEY["ina190"])


@pytest.fixture(scope="module")
def discrete_dyn():
    return ev.dynamics(g1.BY_KEY["discrete"])


@pytest.fixture(scope="module", params=DUT_SUPPLIES_V, ids=lambda v: f"{v}V")
def ina190_acc(request):
    return ev.accuracy(g1.BY_KEY["ina190"], dut_supply_v=request.param)


# --- Model checks against the datasheets -------------------------------------


def test_ina190_bandwidth_matches_datasheet(ina190_dyn):
    # Datasheet SBOS863, INA190A2 (G = 50): 37 kHz. A macro-model within
    # 20 % of it is good enough to trust the rest of its AC behaviour.
    check_close("bande passante INA190A2 (Hz)", ina190_dyn.bandwidth_hz, 37e3, rel=0.20)


def test_ina190_noise_matches_datasheet(ina190_dyn):
    # Datasheet: 75 nV/sqrt(Hz) referred to the input. The 1 kOhm shunt adds
    # its thermal noise sqrt(4kTR) = sqrt(4 * 1.38e-23 * 300 * 1e3) = 4.07 nV/sqrt(Hz),
    # so the total is sqrt(75^2 + 4.07^2) = 75.1 nV/sqrt(Hz), i.e. 75.1 pA/sqrt(Hz)
    # once divided by the 1 kOhm shunt.
    expected = math.hypot(75e-9, 4.07e-9) / g1.R_SHUNTS_OHM[0]
    check_close("bruit INA190 a 1 kHz (A/rtHz)", ina190_dyn.noise_1khz_a, expected, rel=0.20)


def test_discrete_noise_matches_hand_value(discrete_dyn):
    # Input stage: two OPA388 at 7 nV/sqrt(Hz) each -> sqrt(2) * 7 = 9.90,
    # plus the thermal noise of the shunt and of RG (both 1 kOhm, 4.07 each):
    # sqrt(9.90^2 + 4.07^2 + 4.07^2) = 11.4 nV/sqrt(Hz). Stage 2 noise is
    # divided by the stage 1 gain of 10 and is neglected here.
    expected = math.sqrt((math.sqrt(2) * 7e-9) ** 2 + 2 * 4.07e-9**2) / g1.R_SHUNTS_OHM[0]
    check_close("bruit 3xOPA388 a 1 kHz (A/rtHz)", discrete_dyn.noise_1khz_a, expected, rel=0.15)


def test_discrete_bandwidth_matches_hand_value(discrete_dyn):
    # Stage 1: GBW / gain = 10 MHz / 10 = 1 MHz. Stage 2: noise gain
    # 1 + 50k/10k = 6, so 10 MHz / 6 = 1.67 MHz. Two cascaded poles reach
    # -3 dB where (1 + f^2/f1^2)(1 + f^2/f2^2) = 2, which gives f = 794 kHz.
    f1, f2 = 1e6, 10e6 / 6
    a, b = 1 / (f1**2 * f2**2), 1 / f1**2 + 1 / f2**2
    expected = math.sqrt((-b + math.sqrt(b**2 + 4 * a)) / (2 * a))
    check_close("bande passante 3xOPA388 (Hz)", discrete_dyn.bandwidth_hz, expected, rel=0.25)


def test_ina333_is_too_slow():
    # Datasheet SBOS445: 35 kHz at G = 10 and 3.5 kHz at G = 100, i.e. a
    # gain-bandwidth of 350 kHz, so about 7 kHz at G = 50. Whatever the
    # exact figure, it must land between the G = 100 and G = 10 values and
    # below the 20 kHz required by E3, which rules the part out.
    ac = g1.ac_response(g1.BY_KEY["ina333"])
    bw = g1.bandwidth_hz(ac["freq"], ac["zmag"])
    assert 3.5e3 < bw < 35e3, f"ECHEC bande passante INA333: obtenu={bw:.4g} Hz attendu entre 3.5 et 35 kHz"
    assert bw < 20e3, f"ECHEC INA333 devrait etre ecarte: obtenu={bw:.4g} Hz, E3 demande >= 20 kHz"


# --- Requirements on the selected candidate (INA190A2) ----------------------


def test_t1_accuracy_after_calibration(ina190_acc):
    # E2: |error| <= 1 % of reading + 50 nA, at every point from 1 to 50 uA.
    limit = ev.spec_limit_a(ina190_acc.current)
    worst = int(np.argmax(np.abs(ina190_acc.error_cal) / limit))
    ok = np.abs(ina190_acc.error_cal) <= limit
    assert ok.all(), (
        f"ECHEC erreur apres calibration a {ina190_acc.current[worst]:.3g} A: "
        f"obtenu={ina190_acc.error_cal[worst]:.3g} A attendu |erreur| <= {limit[worst]:.3g} A"
    )


def test_t1_calibrated_gain_close_to_nominal(ina190_acc):
    # The calibrated slope must stay close to 50 kOhm, otherwise the
    # calibration would be hiding a wiring or model mistake.
    check_close("transimpedance calibree (ohm)", ina190_acc.calibration.slope_ohm,
                g1.TRANSIMPEDANCE_OHM, rel=0.005)
    check_close("offset calibre (V)", ina190_acc.calibration.offset_v, g1.VREF_V, abs_=1e-3)


def test_t2_bandwidth_meets_spec(ina190_dyn):
    assert ina190_dyn.bandwidth_hz >= 20e3, (
        f"ECHEC bande passante: obtenu={ina190_dyn.bandwidth_hz:.4g} Hz attendu >= 20 kHz (E3)"
    )


def test_t3_averaged_noise(ina190_dyn):
    # Error budget at 1 uA: 1 % * 1 uA + 50 nA = 60 nA. I give half of it to
    # noise at 3 sigma, so sigma <= 10 nA on the 1 ms average. Rough check:
    # 75 pA/rtHz over the 500 Hz noise bandwidth of a 1 ms boxcar gives
    # 75e-12 * sqrt(500) = 1.7 nA.
    check_close("bruit moyenne 1 ms (A)", ina190_dyn.noise_avg_rms_a, 75.1e-12 * math.sqrt(500), rel=0.25)
    assert ina190_dyn.noise_avg_rms_a <= 10e-9, (
        f"ECHEC bruit moyenne 1 ms: obtenu={ina190_dyn.noise_avg_rms_a:.3g} A attendu <= 1e-08 A"
    )


def test_t4_burden_at_full_scale(ina190_acc):
    # In G1 the current crosses all four shunts: 50 uA * (1000 + 50 + 2 + 0.1)
    # = 52.605 mV. The INA190 input current shifts it by a few uV only.
    check_close("chute de tension a 50 uA (V)", ina190_acc.burden[-1], 52.605e-3, rel=1e-3)
    assert ina190_acc.burden[-1] <= 60e-3, (
        f"ECHEC chute de tension: obtenu={ina190_acc.burden[-1]:.4g} V attendu <= 60 mV (objectif E5)"
    )


def test_power_up_and_ac_agree(ina190_acc, ina190_dyn):
    # Two independent analyses: the slope of the power-up DC points and the
    # AC transimpedance at 10 Hz must give the same gain.
    z10 = float(np.interp(1.0, np.log10(ina190_dyn.freq_ac), ina190_dyn.zmag))
    check_close("gain AC 10 Hz vs pente DC (ohm)", z10, ina190_acc.calibration.slope_ohm, rel=1e-4)
