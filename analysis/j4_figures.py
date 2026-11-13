"""Figures and result file for J4 (gapless reconstruction).

    python analysis/j4_figures.py      # about 4 minutes

Writes docs/figures/j4_*.png and docs/results/j4_reconstruction.json.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sim import j4_eval as ev  # noqa: E402
from sim import reconstruct as rc  # noqa: E402
from sim import system_model as sm  # noqa: E402

FIG_DIR = ROOT / "docs" / "figures"
RESULT_FILE = ROOT / "docs" / "results" / "j4_reconstruction.json"
TEAL, PURPLE, MAGENTA, YELLOW, GREY = "#1baf7a", "#6250d6", "#e87ba4", "#eda100", "#8a8986"
FLAG_COLOURS = {rc.OK: TEAL, rc.SETTLING: MAGENTA, rc.RANGING: YELLOW}
DPI = 150


def _style(ax):
    ax.grid(True, which="both", color="#dddddd", linewidth=0.6)
    ax.set_axisbelow(True)


def profile_figure(run, tab) -> Path:
    fig, (ax, axr) = plt.subplots(2, 1, figsize=(9, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    ms = 1e3
    ax.semilogy(run.t[::40] * ms, run.i_load[::40], color=GREY, linewidth=1, label="DUT current (synthetic)")
    for flag, colour in FLAG_COLOURS.items():
        m = tab["flag"] == flag
        ax.semilogy(tab["t"][m] * ms, np.clip(np.abs(tab["current"][m]), 1e-7, None), ".", markersize=2 if flag == rc.OK else 5,
                    color=colour, label=f"reconstructed, {flag} ({m.sum()} samples)")
    ax.set_ylabel("current (A)")
    ax.set_ylim(1e-6, 1)
    ax.set_title("Synthetic ESP32-like wake-up, 100 kS/s, closed loop (system model + firmware)")
    ax.legend(fontsize=8, loc="upper right")
    axr.step(tab["t"] * ms, tab["range"], where="post", color=PURPLE)
    axr.set_yticks([1, 2, 3, 4])
    axr.set_yticklabels(["G1", "G2", "G3", "G4"])
    axr.set_xlabel("time (ms)")
    axr.set_ylabel("range")
    for a in (ax, axr):
        _style(a)
    fig.tight_layout()
    out = FIG_DIR / "j4_profile.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def zoom_figure(tab) -> Path:
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8))
    for ax, (a, b, title) in zip(axes, [(19.98e-3, 20.12e-3, "wake-up: G1 → G4 in hardware"),
                                        (24.98e-3, 25.4e-3, "back to sleep: G4 → G3 → G1 by the firmware")]):
        m = (tab["t"] >= a) & (tab["t"] <= b)
        ax.semilogy(tab["t"][m] * 1e6 - a * 1e6, np.abs(tab["truth"][m]), color=GREY, label="current through the shunts")
        for flag, colour in FLAG_COLOURS.items():
            mm = m & (tab["flag"] == flag)
            ax.semilogy(tab["t"][mm] * 1e6 - a * 1e6, np.clip(np.abs(tab["current"][mm]), 1e-7, None), "o",
                        markersize=3, color=colour, label=flag)
        ax.set_title(title, fontsize=9)
        ax.set_xlabel(f"time after {a * 1e3:.2f} ms (µs)")
        ax.set_ylabel("current (A)")
        ax.legend(fontsize=7)
        _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j4_range_changes.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def recovery_figure(r) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    m = (r["t"] > -2e-6) & (r["t"] < 60e-6)
    ax.plot(r["t"][m] * 1e6, r["i_true"][m] * 1e6, color=GREY, label="current through R1")
    ax.plot(r["t"][m] * 1e6, r["i_full"][m] * 1e6, color=TEAL, label="channel 1, full INA190 model")
    ax.plot(r["t"][m] * 1e6, r["i_lin"][m] * 1e6, color=PURPLE, linestyle="--", label="channel 1, linear model")
    ax.axvline(rc.SETTLE_S * 1e6, color=GREY, linestyle=":")
    ax.text(rc.SETTLE_S * 1e6 + 1, 30, f"blanking {rc.SETTLE_S * 1e6:g} µs", fontsize=8, color=GREY)
    ax.set_ylim(-5, 50)
    ax.set_xlabel("time after the S1 release (µs)")
    ax.set_ylabel("current (µA)")
    ax.set_title("Channel 1 after its own release: the linear model does not see the overload")
    ax.legend(fontsize=8)
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j4_channel1_recovery.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def charge_figure(tab, cum) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 3.5))
    ax.plot(tab["t"] * 1e3, cum * 1e9, color=TEAL)
    ax.set_xlabel("time (ms)")
    ax.set_ylabel("measured − true charge (nC)")
    ax.set_title("Cumulative charge error over the cycle (total charge 480 µC)")
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j4_charge_error.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    run = ev.esp_run()
    tab = ev.run_table(run)
    cum = ev.cumulative_charge_error(run, tab)
    rec = ev.channel1_release_full()
    figures = [profile_figure(run, tab), zoom_figure(tab), recovery_figure(rec), charge_figure(tab, cum)]
    windows = ev.window_errors(tab)
    q_dut = float(np.trapezoid(run.i_load, run.t))
    q_meas = float(tab["current"].sum() / sm.ADC_RATE_HZ)
    ok = tab["flag"] == rc.OK
    lim = np.array([abs(e) / l for _, e, l in windows])
    changes = np.nonzero(np.diff(tab["range"]))[0]
    results = {
        "generated": date.today().isoformat(),
        "conditions": {"profile": "synthetic ESP32-like, not a measurement", "adc_rate_hz": sm.ADC_RATE_HZ,
                       "adc_bits": sm.ADC_BITS, "settle_s": rc.SETTLE_S, "down_hold_s": rc.DOWN_HOLD_S,
                       "noise_v_per_rthz": sm.NOISE_V_PER_RTHZ, "dut_cap_f": sm.DUT_CAP_F},
        "samples": int(len(tab["t"])),
        "flags": {f: int((tab["flag"] == f).sum()) for f in (rc.OK, rc.SETTLING, rc.RANGING)},
        "range_changes": [[float(tab["t"][i + 1]), int(tab["range"][i]), int(tab["range"][i + 1])] for i in changes],
        "one_ms_windows": int(len(windows)), "worst_window_error_over_limit": float(lim.max()),
        "single_ok_samples_outside_e2": int((ok & (np.abs(tab["current"] - tab["truth"]) > 0.01 * np.abs(tab["truth"]) + 50e-9)).sum()),
        "charge_dut_c": q_dut, "charge_measured_c": q_meas, "charge_error_rel": q_meas / q_dut - 1,
        "noise_per_sample_a": [rc.sample_noise_a(k) for k in range(1, 5)],
        "channel1_recovery_after_release_s": ev.channel1_recovery_s(),
    }
    RESULT_FILE.write_text(json.dumps(results, indent=2) + "\n", newline="\n")
    for p in figures + [RESULT_FILE]:
        print(p.relative_to(ROOT))
    print(json.dumps({k: v for k, v in results.items() if k != "conditions"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
