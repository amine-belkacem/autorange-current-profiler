"""J4 runs and measurements, shared by the tests and the figure script."""

from __future__ import annotations

from functools import cache

import numpy as np

from sim import ina190_dynamic as dyn
from sim import ngspice
from sim import reconstruct as rc
from sim import switching_eval as se
from sim import system_model as sm
from sim.g1_eval import spec_limit_a
from tools.fetch_models import model_path

MS = 1e-3

# Synthetic wake-up cycle shaped like an ESP32 (orders of magnitude only,
# not a measurement): deep sleep 10 uA, wake to 30 mA, three radio bursts
# at 250 mA for 0.5 ms, back to sleep at 25 ms.
def esp_like_profile() -> sm.Profile:
    pts = [(0, 10e-6), (20 * MS, 10e-6), (20.01 * MS, 30e-3)]
    for b in range(3):
        a = 21 * MS + b * MS
        pts += [(a, 30e-3), (a + 0.005 * MS, 250e-3), (a + 0.5 * MS, 250e-3), (a + 0.505 * MS, 30e-3)]
    pts += [(25 * MS, 30e-3), (25.01 * MS, 10e-6), (1, 10e-6)]
    return sm.Profile(pts)


ESP_STOP_S = 40 * MS


@cache
def esp_run() -> sm.Run:
    return sm.simulate(esp_like_profile(), ESP_STOP_S, firmware=rc.Firmware())


def run_table(run: sm.Run) -> dict[str, np.ndarray]:
    out = run.firmware_out
    ts = np.array([o["t"] for o in out])
    return {
        "t": ts,
        "current": np.array([o["current"] for o in out]),
        "flag": np.array([o["flag"] for o in out]),
        "range": np.array([o["range"] for o in out]),
        "channel": np.array([o["channel"] for o in out]),
        "truth": np.interp(ts, run.t, run.i_supply),
    }


def window_errors(tab, width_s: float = 1 * MS):
    """1 ms averages over OK samples: (error, limit) per window."""
    res = []
    for a in np.arange(0, tab["t"][-1], width_s):
        m = (tab["t"] >= a) & (tab["t"] < a + width_s) & (tab["flag"] == rc.OK)
        if m.sum() < 10:
            continue
        err = tab["current"][m].mean() - tab["truth"][m].mean()
        res.append((a, err, spec_limit_a(abs(tab["truth"][m].mean()))))
    return res


def cumulative_charge_error(run: sm.Run, tab) -> np.ndarray:
    """Measured minus true charge, cumulated sample by sample."""
    dt = 1 / sm.ADC_RATE_HZ
    cq = np.cumsum(run.i_supply) * (run.t[1] - run.t[0])
    q_true = np.interp(tab["t"] + dt, run.t, cq) - np.interp(tab["t"], run.t, cq)
    return np.cumsum(tab["current"] * dt - q_true)


# --- INA190 model checks ----------------------------------------------------


@cache
def ina190_ac_full() -> tuple[np.ndarray, np.ndarray]:
    net = "\n".join(["* ina190 ac", "Vamp vs 0 5", "Vp p 0 3.3", "Vd p m DC 25m AC 1", "Vref ref 0 0.1",
                     "XU p m out ref vs vs 0 INA190A2", ".include ina190a2.lib", ".end"])
    d = ngspice.run(net, "ac dec 40 10 20meg\nlet hr=real(v(out))\nlet hi=imag(v(out))", ["hr", "hi"],
                    includes=[model_path("ina190a2.lib")], compat="psa")
    return d["scale"], d["hr"] + 1j * d["hi"]


def ina190_ac_linear(f: np.ndarray) -> np.ndarray:
    s = 2j * np.pi * f
    w1, w2, wz = (2 * np.pi * x for x in (dyn.F_POLE1_HZ, dyn.F_POLE2_HZ, dyn.F_ZERO_HZ))
    return dyn.GAIN * (1 + s / wz) / ((1 + s / w1) * (1 + s / w2))


@cache
def channel1_release_full() -> dict[str, np.ndarray]:
    """Full INA190 on the R1 voltage around the S1 release (200 us run)."""
    d = se.downrange_run(se.CLR_PULSE_S, 200e-6)
    tt = d["time"]
    tr = se.T6_RELEASE_S[1]
    pre = 10e-6
    w = tt > tr - pre
    tw = tt[w] - (tr - pre)
    v = d["vs1"][w]
    t0 = 2.2e-3
    keep = np.r_[True, np.abs(np.diff(v)) > 2e-7] | np.r_[np.diff(tw) > 5e-8, True]
    pts = " ".join(f"{t0 + a:.12g} {b:.10g}" for a, b in zip(tw[keep], v[keep]))
    vcm = 3.299
    net = "\n".join(["* ina190 ch1 release", "Vamp vs 0 PWL(0 0 20u 5)", f"Vcm m 0 PWL(0 0 20u {vcm})",
                     f"Vd p m PWL(0 0 20u 0 {t0} {v[0]:.10g} {pts})", "Vref ref 0 0.1",
                     "XU p m out ref vs vs 0 INA190A2", ".options rshunt=1e12", ".include ina190a2.lib", ".end"])
    r = ngspice.run(net, f"tran 10n {t0 + tw[-1]} uic", ["v(out)"], includes=[model_path("ina190a2.lib")],
                    compat="psa", timeout_s=1500)
    g = np.linspace(t0, t0 + tw[-1], 40001)
    full = np.interp(g, r["scale"], r["v(out)"])
    vin = np.interp(g, t0 + tw, v)
    lin, _ = dyn.response(vin, g[1] - g[0], vcm, dyn.steady_state(vin[0]))
    off = dyn.INA190_TRANSFER["offset_v"] + dyn.INA190_TRANSFER["cm_v_per_v"] * vcm
    return {"t": g - t0 - pre, "i_true": vin / 1e3, "i_full": (full - off) / (dyn.GAIN * 1e3),
            "i_lin": (lin - off) / (dyn.GAIN * 1e3)}


def channel1_recovery_s() -> float:
    r = channel1_release_full()
    lim = 0.01 * np.abs(r["i_true"]) + 50e-9
    bad = (r["t"] > 0) & (np.abs(r["i_full"] - r["i_true"]) > lim)
    return float(r["t"][bad].max()) if bad.any() else 0.0


# --- System model against ngspice ------------------------------------------


@cache
def system_t5() -> sm.Run:
    prof = sm.Profile([(0, 10e-6), (10e-6, 10e-6), (11e-6, 0.3), (1, 0.3)])
    return sm.simulate(prof, 40e-6, dt_s=5e-9)


@cache
def system_t6() -> sm.Run:
    prof = sm.Profile([(0, 10e-6), (10e-6, 10e-6), (11e-6, 0.3), (20e-6, 0.3), (21e-6, 30e-6), (1, 30e-6)])
    releases = {round(t * 1e9): k for k, t in se.T6_RELEASE_S.items()}

    def fw(s):
        k = releases.get(round(s.t * 1e9))
        return {"clear": (k,) if k else ()}

    rate = sm.ADC_RATE_HZ
    sm.ADC_RATE_HZ = 1e6  # firmware called every 1 us so the releases land on the ngspice times
    try:
        return sm.simulate(prof, se.T6_STOP_S, firmware=fw, dt_s=5e-9)
    finally:
        sm.ADC_RATE_HZ = rate
