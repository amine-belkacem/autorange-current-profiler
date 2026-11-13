"""Figures and result file for J3 (automatic range switching).

    python analysis/j3_figures.py      # about 4 minutes

Writes docs/figures/j3_*.png and docs/results/j3_switching.json.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sim import switching as sw  # noqa: E402
from sim import switching_eval as se  # noqa: E402

FIG_DIR = ROOT / "docs" / "figures"
RESULT_FILE = ROOT / "docs" / "results" / "j3_switching.json"
TEAL, PURPLE, MAGENTA, YELLOW, GREEN, GREY = "#1baf7a", "#6250d6", "#e87ba4", "#eda100", "#008300", "#8a8986"
DPI = 150


def _style(ax):
    ax.grid(True, which="both", color="#dddddd", linewidth=0.6)
    ax.set_axisbelow(True)


def uprange_figure(d) -> Path:
    t = (d["time"] - se.STEP_AT_S) * 1e6
    win = (t > 1.55) & (t < 2.25)
    fig, axes = plt.subplots(3, 1, figsize=(8, 7.5), sharex=True)
    ax = axes[0]
    for k, c in zip((1, 2, 3), (TEAL, PURPLE, MAGENTA)):
        ax.plot(t[win], d[f"vs{k}"][win] * 1e3, color=c, label=f"across R{k}")
    ax.axhline(sw.THRESHOLD_V * 1e3, color=GREY, linestyle="--", linewidth=1)
    ax.text(1.56, 60, "threshold 45 mV", color=GREY, fontsize=8)
    ax.set_ylabel("shunt voltage (mV)")
    ax.set_title("Up-range 10 µA → 300 mA from G1: the three switches close in hardware")
    ax.legend(fontsize=8, loc="upper right")
    ax = axes[1]
    for k, c in zip((1, 2, 3), (TEAL, PURPLE, MAGENTA)):
        ax.plot(t[win], d[f"v(g{k})"][win], color=c, label=f"gate S{k}")
    ax.set_ylabel("gate (V)")
    ax.legend(fontsize=8, loc="lower right")
    ax = axes[2]
    ax.plot(t[win], d["ir4"][win], color=GREEN, label="current through R4 (never bypassed)")
    ax.plot(t[win], -d["i(vbus)"][win], color=GREY, linewidth=1, label="current from the DUT supply")
    ax.set_ylabel("current (A)")
    ax.set_ylim(-1.5, 3.0)
    ax.set_xlabel("time after the start of the current step (µs)")
    ax.legend(fontsize=8, loc="upper right")
    for a in axes:
        _style(a)
    fig.tight_layout()
    out = FIG_DIR / "j3_uprange.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def dip_figure(d) -> Path:
    t = (d["time"] - se.STEP_AT_S) * 1e6
    win = (t > -1) & (t < 30)
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    ax.plot(t[win], d["v(dut)"][win], color=TEAL, label="DUT supply")
    ax.axhline(sw.SUPPLY_DUT_V - 0.1, color=GREY, linestyle="--", linewidth=1)
    ax.text(15, sw.SUPPLY_DUT_V - 0.097, "E7: 100 mV below 3.3 V", color=GREY, fontsize=8)
    k = int(np.argmin(d["v(dut)"]))
    ax.annotate(f"min {d['v(dut)'][k]:.4f} V", (t[k], d["v(dut)"][k]), textcoords="offset points",
                xytext=(15, -12), fontsize=8)
    ax.set_xlabel("time after the start of the current step (µs)")
    ax.set_ylabel("DUT supply (V)")
    ax.set_title("DUT supply during the range change (10 µF on the DUT)")
    ax.legend(fontsize=8)
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j3_dut_dip.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def ch4_figure(r) -> Path:
    t = r["t"] * 1e6
    win = (t > -1) & (t < 30)
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    ax.plot(t[win], r["i_true"][win] * 1e3, color=GREY, label="current through R4")
    ax.plot(t[win], r["i_meas"][win] * 1e3, color=TEAL, label="channel 4 reading (full INA190 model)")
    ax.set_xlabel("time after the start of the current step (µs)")
    ax.set_ylabel("current (mA)")
    ax.set_title("Channel 4 never drops out: it settles at the speed of its 39 kHz bandwidth")
    ax.legend(fontsize=8, loc="lower right")
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j3_channel4.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def release_figure() -> Path:
    fig, axes = plt.subplots(2, 1, figsize=(7.5, 5.5), sharex=True)
    tr = se.T6_RELEASE_S[1]
    for ax, width, colour in [(axes[0], se.CLR_TOO_SHORT_S, MAGENTA), (axes[1], se.CLR_PULSE_S, TEAL)]:
        d = se.downrange_run(width)
        t = (d["time"] - tr) * 1e6
        win = (t > -0.5) & (t < 4)
        ax.plot(t[win], d["vs1"][win] * 1e3, color=colour, label="voltage across R1 (mV)")
        ax.plot(t[win], d["v(q1)"][win] * 100, color=PURPLE, label="latch 1 (×100, V)")
        ax.axvspan(0, width * 1e6, color=GREY, alpha=0.15, label=f"CLR pulse {width * 1e6:g} µs")
        ax.axhline(sw.THRESHOLD_V * 1e3, color=GREY, linestyle="--", linewidth=1)
        ax.set_ylabel("mV")
        ax.legend(fontsize=8, loc="upper right")
        _style(ax)
    axes[0].set_title("Releasing S1 at 30 µA: the turn-off spike must not outlive the CLR pulse")
    axes[1].set_xlabel("time after CLR (µs)")
    fig.tight_layout()
    out = FIG_DIR / "j3_release.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    up = se.uprange_run()
    up_m = se.uprange_metrics(up)
    ch4 = se.channel4_response()
    figures = [uprange_figure(up), dip_figure(up), ch4_figure(ch4), release_figure()]
    results = {
        "generated": date.today().isoformat(),
        "conditions": {
            "step": "10 uA -> 300 mA in 1 us from G1", "dut_cap_f": sw.DUT_CAP_F,
            "dut_supply_v": sw.SUPPLY_DUT_V, "threshold_v": sw.THRESHOLD_V,
            "gate_rail_v": sw.GATE_RAIL_V, "gate_resistor_ohm": sw.GATE_RESISTOR_OHM,
            "clamp": sw.CLAMP, "clr_pulse_s": se.CLR_PULSE_S,
            "models": "CSD13306W, TLV3501, UCC27511 (TI); INA190 input equivalent; behavioural latch; parametric clamp",
        },
        "uprange": asdict(up_m),
        "channel4_settling_to_e2_s": se.channel4_settling_s(),
        "release_clr_2us": [asdict(r) for r in se.downrange_metrics(se.CLR_PULSE_S)],
        "release_clr_0p3us": [asdict(r) for r in se.downrange_metrics(se.CLR_TOO_SHORT_S)],
    }
    RESULT_FILE.write_text(json.dumps(results, indent=2) + "\n", newline="\n")
    for p in figures + [RESULT_FILE]:
        print(p.relative_to(ROOT))
    print(json.dumps({k: results[k] for k in ("uprange", "channel4_settling_to_e2_s")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
