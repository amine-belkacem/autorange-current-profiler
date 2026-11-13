"""Figures and result file for J1 (G1 channel, 1 kOhm shunt).

    python analysis/j1_g1_figures.py

Writes docs/figures/j1_*.png and docs/results/j1_g1.json. Every number in
docs/j1-g1-channel.md comes from that JSON file.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import matplotlib
import matplotlib.ticker

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sim import g1_channel as g1  # noqa: E402
from sim import g1_eval as ev  # noqa: E402

FIG_DIR = ROOT / "docs" / "figures"
RESULT_FILE = ROOT / "docs" / "results" / "j1_g1.json"

# Project palette: no blue/orange unless every other colour is taken.
TEAL, PURPLE, MAGENTA, GREY = "#1baf7a", "#6250d6", "#e87ba4", "#8a8986"
SUPPLY_COLOURS = {1.8: TEAL, 3.3: PURPLE, 3.6: MAGENTA}
CANDIDATE_COLOURS = {"ina190": TEAL, "discrete": PURPLE, "ina333": MAGENTA}
DPI = 150


def _style(ax):
    ax.grid(True, which="both", color="#dddddd", linewidth=0.6)
    ax.set_axisbelow(True)


def accuracy_figure(results: dict[float, ev.AccuracyResult]) -> Path:
    fig, (ax_raw, ax_cal) = plt.subplots(1, 2, figsize=(11, 4.2))
    current = next(iter(results.values())).current
    limit_na = ev.spec_limit_a(current) * 1e9

    ax_raw.fill_between(current * 1e6, -limit_na, limit_na, color=GREY, alpha=0.18,
                        label="E2 limit ±(1 % + 50 nA)")
    for vdut, res in results.items():
        ax_raw.plot(current * 1e6, res.error_raw * 1e9, marker="o", markersize=3,
                    color=SUPPLY_COLOURS[vdut], label=f"no calibration, DUT at {vdut} V")
    ax_raw.set_xscale("log")
    ax_raw.set_xlabel("DUT current (µA)")
    ax_raw.set_ylabel("error (nA)")
    ax_raw.set_title("INA190A2, G1: error before calibration")
    ax_raw.legend(fontsize=8, loc="lower left")
    _style(ax_raw)

    for vdut, res in results.items():
        ax_cal.plot(current * 1e6, res.error_cal * 1e12, marker="o", markersize=3,
                    color=SUPPLY_COLOURS[vdut], label=f"DUT at {vdut} V")
    ax_cal.set_xscale("log")
    ax_cal.set_xlabel("DUT current (µA)")
    ax_cal.set_ylabel("error (pA)")
    # The models are perfectly linear, so what is left after calibration is
    # the transient solver's numerical floor, not a property of the circuit.
    ax_cal.set_title("after two-point calibration (2 µA, 40 µA):\nonly solver residue left, note the pA scale")
    ax_cal.legend(fontsize=8)
    _style(ax_cal)

    fig.tight_layout()
    out = FIG_DIR / "j1_g1_error.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def bode_figure(curves: dict[str, tuple[np.ndarray, np.ndarray, float]]) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    for key, (freq, zmag, bw) in curves.items():
        ref = float(np.interp(1.0, np.log10(freq), zmag))
        ax.semilogx(freq, 20 * np.log10(zmag / ref), color=CANDIDATE_COLOURS[key],
                    label=f"{g1.BY_KEY[key].label}: {bw / 1e3:.1f} kHz")
    ax.axhline(-3, color=GREY, linestyle="--", linewidth=1)
    ax.axvline(20e3, color=GREY, linestyle=":", linewidth=1)
    ax.text(21e3, -11, "E3: 20 kHz", color=GREY, fontsize=8)
    ax.set_ylim(-30, 3)
    ax.set_xlim(10, 10e6)
    ax.set_xlabel("frequency (Hz)")
    ax.set_ylabel("gain relative to 10 Hz (dB)")
    ax.set_title("G1 channel, small-signal response (−3 dB bandwidth in legend)")
    ax.legend(fontsize=8, loc="lower left")
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j1_g1_bode.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def noise_figure(dyns: dict[str, ev.DynamicResult]) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    for key, dyn in dyns.items():
        ax.loglog(dyn.freq_noise, dyn.in_density * 1e12, color=CANDIDATE_COLOURS[key],
                  label=f"{g1.BY_KEY[key].label}: {dyn.noise_1khz_a * 1e12:.1f} pA/√Hz at 1 kHz")
    ax.set_xlabel("frequency (Hz)")
    ax.set_ylabel("input-referred current noise (pA/√Hz)")
    ax.yaxis.set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax.yaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_yticks([5, 10, 20, 50, 100])
    ax.set_title("G1 channel noise, referred to the DUT current")
    ax.legend(fontsize=8)
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j1_g1_noise.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)

    ina190 = g1.BY_KEY["ina190"]
    accuracy = {v: ev.accuracy(ina190, dut_supply_v=v) for v in (1.8, 3.3, 3.6)}
    dyns = {k: ev.dynamics(g1.BY_KEY[k]) for k in ("ina190", "discrete")}
    ac333 = g1.ac_response(g1.BY_KEY["ina333"])
    bw333 = g1.bandwidth_hz(ac333["freq"], ac333["zmag"])

    curves = {k: (d.freq_ac, d.zmag, d.bandwidth_hz) for k, d in dyns.items()}
    curves["ina333"] = (ac333["freq"], ac333["zmag"], bw333)

    figures = [accuracy_figure(accuracy), bode_figure(curves), noise_figure(dyns)]

    results = {
        "generated": date.today().isoformat(),
        "conditions": {
            "amplifier_supply_v": g1.SUPPLY_AMP_V,
            "vref_v": g1.VREF_V,
            "shunts_ohm": list(g1.R_SHUNTS_OHM),
            "gain": g1.GAIN,
            "sweep_points": len(ev.sweep_currents()),
            "calibration_points_a": [ev.CAL_LOW_A, ev.CAL_HIGH_A],
            "bias_point_ac_noise_a": 25e-6,
            "models": "TI typical macro-models, no tolerances (Monte Carlo comes in J5)",
        },
        "ina190_accuracy": {
            str(v): {
                "max_abs_error_raw_a": float(np.max(np.abs(r.error_raw))),
                "max_abs_error_cal_a": float(np.max(np.abs(r.error_cal))),
                "worst_cal_error_over_limit": float(np.max(np.abs(r.error_cal) / ev.spec_limit_a(r.current))),
                "calibrated_slope_ohm": r.calibration.slope_ohm,
                "calibrated_offset_v": r.calibration.offset_v,
                "burden_at_full_scale_v": float(r.burden[-1]),
            }
            for v, r in accuracy.items()
        },
        "dynamics": {
            k: {
                "bandwidth_hz": d.bandwidth_hz,
                "noise_1khz_a_per_rthz": d.noise_1khz_a,
                "noise_1ms_avg_rms_a": d.noise_avg_rms_a,
            }
            for k, d in dyns.items()
        },
        "ina333_bandwidth_hz": bw333,
    }
    RESULT_FILE.write_text(json.dumps(results, indent=2) + "\n", newline="\n")

    for path in figures + [RESULT_FILE]:
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
