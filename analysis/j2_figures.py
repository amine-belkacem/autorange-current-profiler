"""Figures and result file for J2 (four ranges, static).

    python analysis/j2_figures.py

Writes docs/figures/j2_*.png and docs/results/j2_front_end.json.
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

from sim import front_end as fe  # noqa: E402
from sim import front_end_eval as fv  # noqa: E402

FIG_DIR = ROOT / "docs" / "figures"
RESULT_FILE = ROOT / "docs" / "results" / "j2_front_end.json"

TEAL, PURPLE, MAGENTA, YELLOW, GREY = "#1baf7a", "#6250d6", "#e87ba4", "#eda100", "#8a8986"
RANGE_COLOURS = {1: TEAL, 2: PURPLE, 3: MAGENTA, 4: YELLOW}
DPI = 150
CLAMP_IS_SWEEP_A = np.logspace(-13, -6, 15)


def _style(ax):
    ax.grid(True, which="both", color="#dddddd", linewidth=0.6)
    ax.set_axisbelow(True)


def burden_figure(curve) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    for k in range(1, 5):
        sel = curve["range"] == k
        ax.semilogx(curve["current"][sel], curve["burden"][sel] * 1e3, marker="o", markersize=3,
                    color=RANGE_COLOURS[k], label=f"G{k} ({fe.R_SHUNTS_OHM[k - 1]:g} Ω shunt)")
    ax.axhline(100, color=GREY, linewidth=1)
    ax.text(1.2e-6, 102, "E5 limit: 100 mV", color=GREY, fontsize=8)
    ax.axhline(60, color=GREY, linestyle="--", linewidth=1)
    ax.text(1.2e-6, 62, "goal: 60 mV", color=GREY, fontsize=8)
    peak = int(np.argmax(curve["burden"]))
    ax.annotate(f"{curve['burden'][peak] * 1e3:.2f} mV at 500 mA",
                (curve["current"][peak], curve["burden"][peak] * 1e3),
                textcoords="offset points", xytext=(-110, 10), fontsize=8)
    ax.set_ylim(0, 115)
    ax.set_xlabel("DUT current (A)")
    ax.set_ylabel("burden voltage (mV)")
    ax.set_title("Voltage lost by the DUT, each current in the lowest range that holds it")
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(0.0, 0.84))
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j2_burden.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def clamp_figure(ratios_cold, ratios_hot) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    ax.loglog(CLAMP_IS_SWEEP_A, ratios_hot, marker="o", markersize=3, color=MAGENTA,
              label="used at 50 °C (calibrated at 27 °C)")
    ax.loglog(CLAMP_IS_SWEEP_A, ratios_cold, marker="o", markersize=3, color=TEAL,
              label="used at 27 °C")
    ax.axhline(1.0, color=GREY, linewidth=1)
    ax.text(1.3e-13, 1.2, "E2 limit", color=GREY, fontsize=8)
    ax.axhline(fv.CLAMP_BUDGET_SHARE, color=GREY, linestyle="--", linewidth=1)
    ax.text(1.3e-13, 0.12, "clamp budget: 10 % of the limit", color=GREY, fontsize=8)
    for x, label in [(3e-12, "low-leakage\n(BAV199 class)"), (1e-9, "small-signal\nclass"),
                     (1e-6, "Schottky\nclass")]:
        ax.axvline(x, color=GREY, linestyle=":", linewidth=0.8)
        ax.text(x * 1.2, 4e-4 if x < 1e-6 else 3e-3, label, fontsize=7, color=GREY)
    ax.set_xlabel("clamp diode saturation current IS at 27 °C (A)")
    ax.set_ylabel("worst G1 error / E2 limit")
    ax.set_title("How much clamp leakage G1 can take")
    ax.legend(fontsize=8, loc="upper left", bbox_to_anchor=(0.0, 0.88))
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j2_clamp_budget.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def error_figure(accuracies) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    for k, res in accuracies.items():
        ax.semilogx(res.current, 100 * res.error_raw / fv.spec_limit_a(res.current), marker="o",
                    markersize=3, color=RANGE_COLOURS[k], label=f"G{k}")
    ax.set_xlabel("DUT current (A)")
    ax.set_ylabel("error before calibration (% of E2 limit)")
    ax.set_title("Uncalibrated error of each range, typical models, 27 °C, 3.3 V")
    ax.legend(fontsize=8)
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j2_error_ranges.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def _clamp_ratio(is_a: float, temp_c: float) -> float:
    res = fv.range_accuracy(1, cal_kwargs={"clamp_is_a": is_a, "temp_c": fv.CAL_TEMP_C},
                            clamp_is_a=is_a, temp_c=temp_c)
    return float(np.max(np.abs(res.error_cal) / fv.spec_limit_a(res.current)))


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)

    accuracies = {k: fv.range_accuracy(k) for k in range(1, 5)}
    curve = fv.burden_curve()
    ratios_cold = [_clamp_ratio(i, fv.CAL_TEMP_C) for i in CLAMP_IS_SWEEP_A]
    ratios_hot = [_clamp_ratio(i, fv.HOT_TEMP_C) for i in CLAMP_IS_SWEEP_A]

    figures = [burden_figure(curve), clamp_figure(ratios_cold, ratios_hot), error_figure(accuracies)]

    results = {
        "generated": date.today().isoformat(),
        "conditions": {
            "dut_supply_v": fe.SUPPLY_DUT_V,
            "gate_on_v": fe.GATE_ON_V,
            "clamp_is_default_a": fe.CLAMP_IS_DEFAULT_A,
            "calibration": "two points per range at 10 % and 80 % of full scale",
            "models": "network op with CSD13306W model; INA190A2 as fitted input equivalent and transfer",
        },
        "ranges": {
            f"G{k}": {
                "span_a": [float(r.current[0]), float(r.current[-1])],
                "worst_raw_error_over_limit": float(np.max(np.abs(r.error_raw) / fv.spec_limit_a(r.current))),
                "worst_cal_error_over_limit": float(np.max(np.abs(r.error_cal) / fv.spec_limit_a(r.current))),
                "calibrated_slope_ohm": r.calibration.slope_ohm,
                "burden_at_full_scale_v": float(r.burden[-1]),
            }
            for k, r in accuracies.items()
        },
        "burden_max_v": float(curve["burden"].max()),
        "clamp_sweep": {
            "is_a": CLAMP_IS_SWEEP_A.tolist(),
            "worst_ratio_27c": ratios_cold,
            "worst_ratio_50c": ratios_hot,
        },
    }
    RESULT_FILE.write_text(json.dumps(results, indent=2) + "\n", newline="\n")
    for path in figures + [RESULT_FILE]:
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
