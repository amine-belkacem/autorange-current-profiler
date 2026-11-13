"""J4: gapless reconstruction.

1. The INA190 linear model (H(s)) against TI's full model, in AC and in time.
2. The fast system model against the ngspice runs of J3.
3. The firmware reference (sim/reconstruct.py) on a synthetic ESP32-like
   wake-up cycle, in closed loop with the system model.

The ngspice parts are slow (several minutes); every run is computed once.
"""

import math

import numpy as np
import pytest

from sim import j4_eval as ev
from sim import reconstruct as rc
from sim import switching_eval as se
from sim import system_model as sm
from sim.checks import check_close
from sim.g1_eval import spec_limit_a

# --- INA190 linear model ----------------------------------------------------


def test_linear_model_matches_full_model_in_ac():
    # Fit target: 0.055 dB and 0.51 degree up to 300 kHz. I allow 0.1 dB and 1 degree.
    f, h_full = ev.ina190_ac_full()
    band = f <= 300e3
    h_lin = ev.ina190_ac_linear(f[band])
    db = np.max(np.abs(20 * np.log10(np.abs(h_lin / h_full[band]))))
    deg = np.max(np.abs(np.degrees(np.angle(h_lin / h_full[band]))))
    assert db <= 0.1, f"ECHEC ecart de gain H(s): obtenu={db:.3g} dB attendu <= 0.1 dB"
    assert deg <= 1.0, f"ECHEC ecart de phase H(s): obtenu={deg:.3g} deg attendu <= 1 deg"


def test_linear_model_settles_like_full_model():
    # J3: full model back within E2 18.0 us after a 300 mA step on R4.
    r = se.channel4_response()
    dt = r["t"][1] - r["t"][0]
    from sim import ina190_dynamic as dyn
    vin = r["i_true"] * 0.1
    out, _ = dyn.response(vin, dt, 3.26, dyn.steady_state(vin[0]))
    tf = dyn.INA190_TRANSFER
    i_lin = (out - tf["offset_v"] - tf["cm_v_per_v"] * 3.26) / (dyn.GAIN * 0.1)
    lim = 0.01 * np.abs(r["i_true"]) + 50e-9
    start = r["t"][np.argmax(r["i_true"] > 0.05)]
    bad = (r["t"] > start) & (np.abs(i_lin - r["i_true"]) > lim)
    check_close("etablissement voie 4, modele lineaire (s)", r["t"][bad].max() - start,
                se.channel4_settling_s(), rel=0.10)


def test_settle_time_covers_channel1_release():
    # After its own release, channel 1 is overdriven by the 0.6 V spike
    # (J3). The full model gives the time back to E2; SETTLE_S must cover it.
    recovery = ev.channel1_recovery_s()
    assert 0 < recovery <= rc.SETTLE_S, (
        f"ECHEC retour de la voie 1 apres relachement: obtenu={recovery:.3g} s attendu <= {rc.SETTLE_S:g} s"
    )


# --- System model against ngspice ------------------------------------------


def test_system_model_matches_ngspice_uprange():
    run = ev.system_t5()
    m = se.uprange_metrics()
    for k in range(3):
        t_sys = run.t[np.argmax(run.latches[:, k])] - se.STEP_AT_S
        t_spice = m.threshold_time_s[k] + m.gate_delay_s[k]
        check_close(f"fermeture S{k + 1}, systeme vs ngspice (s)", t_sys, t_spice, abs_=100e-9)
    check_close("V(DUT) final (V)", run.v_dut[-1], m.dut_final_v, abs_=0.1e-3)
    # The system model gives a 38.9 mV dip against 46.4 mV in ngspice (-16 %):
    # it lumps the gate charge of each closing switch into one step. E7 is
    # checked on ngspice (J3); here the dip only has to be in the right place.
    check_close("creux V(DUT) (V)", m.dut_before_v - run.v_dut.min(), m.dut_before_v - m.dut_min_v, rel=0.20)


def test_system_model_matches_ngspice_downrange():
    run = ev.system_t6()
    d = se.downrange_run(se.CLR_PULSE_S)
    for tq in (45e-6, 55e-6, 70e-6):
        j, jj = np.argmin(np.abs(run.t - tq)), np.argmin(np.abs(d["time"] - tq))
        check_close(f"V(DUT) a {tq * 1e6:g} us (V)", run.v_dut[j], d["v(dut)"][jj], abs_=0.2e-3)
    # The slow recharge of the DUT capacitor through R1 after the release
    # (gate charge pulled out of it): 1.117 mV across R1 in ngspice.
    j, jj = np.argmin(np.abs(run.t - 70e-6)), np.argmin(np.abs(d["time"] - 70e-6))
    check_close("V(R1) apres relachement (V)", run.i_supply[j] * 1e3, d["vs1"][jj], rel=0.10)


# --- Reconstruction on an ESP32-like cycle ----------------------------------


@pytest.fixture(scope="module")
def esp():
    run = ev.esp_run()
    return run, ev.run_table(run)


def test_no_gap(esp):
    # One value per ADC sample, always: 40 ms at 100 kS/s = 4000 samples.
    run, tab = esp
    check_close("nombre d'echantillons", len(tab["t"]), 40e-3 * sm.ADC_RATE_HZ, abs_=0.5)
    assert np.all(np.isfinite(tab["current"])), "ECHEC: un echantillon sans valeur"


def test_settling_only_after_uprange(esp):
    # One up-range in the cycle; SETTLE_S = 25 us at 10 us per sample is at
    # most 3 flagged samples. Down-ranges keep the coarser channel: none.
    _, tab = esp
    n = int((tab["flag"] == rc.SETTLING).sum())
    assert n <= math.ceil(rc.SETTLE_S * sm.ADC_RATE_HZ), f"ECHEC echantillons SETTLING: obtenu={n} attendu <= 3"


def test_range_sequence_without_chatter(esp):
    # Up once at wake-up (G1 -> G4), down once to sleep, in at most two steps.
    _, tab = esp
    changes = np.nonzero(np.diff(tab["range"]))[0]
    seq = [(int(tab["range"][i]), int(tab["range"][i + 1])) for i in changes]
    assert seq[0] == (1, 4), f"ECHEC premiere transition: obtenu={seq[0]} attendu=(1, 4)"
    assert seq[-1][1] == 1 and len(seq) <= 3, f"ECHEC sequence de gammes: obtenu={seq}"


def test_downrange_reaches_g1_quickly(esp):
    # 30 mA -> 10 uA at 25 ms: hold 100 us, then jumps. Back in G1 within 300 us.
    _, tab = esp
    t_g1 = tab["t"][(tab["t"] > 25e-3) & (tab["range"] == 1)][0]
    assert t_g1 - 25e-3 <= 300e-6, f"ECHEC retour en G1: obtenu={t_g1 - 25e-3:.3g} s attendu <= 3e-04 s"


def test_one_ms_windows_meet_e2(esp):
    _, tab = esp
    bad = [(a, e, lim) for a, e, lim in ev.window_errors(tab) if abs(e) > lim]
    assert not bad, f"ECHEC fenetres 1 ms hors E2 (debut, erreur, limite): {bad[:3]}"


def test_charge_over_cycle(esp):
    # Charge measured over the 40 ms cycle against the DUT's own charge.
    # E2 allows 1 %; I want ten times better on a whole cycle.
    run, tab = esp
    q_meas = tab["current"].sum() / sm.ADC_RATE_HZ
    q_dut = np.trapezoid(run.i_load, run.t)
    check_close("charge sur le cycle (C)", q_meas, q_dut, rel=0.001)


def test_short_gaps_do_not_trigger_downrange():
    # Bursts at 250 mA with 50 us gaps at 30 uA: shorter than the 100 us
    # hold, so the instrument must stay in G4 through the gaps.
    ms = 1e-3
    pts = [(0, 250e-3)]
    for b in range(8):
        a = 0.2 * ms + b * 0.15 * ms
        pts += [(a, 250e-3), (a + 1e-6, 30e-6), (a + 50e-6, 30e-6), (a + 51e-6, 250e-3)]
    pts += [(1, 250e-3)]
    run = sm.simulate(sm.Profile(pts), 1.6 * ms, firmware=rc.Firmware(), start_latches=(True, True, True))
    tab = ev.run_table(run)
    assert np.all(tab["range"] == 4), f"ECHEC: gamme quittee pendant un trou de 50 us: {sorted(set(tab['range']))}"
