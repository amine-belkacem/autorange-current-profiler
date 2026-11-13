"""Figures and result file for J5 (Monte Carlo, temperature, cross-calibration).

    python analysis/j5_figures.py      # about 5 minutes

Writes docs/figures/j5_*.png and docs/results/j5_montecarlo.json.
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

from sim import montecarlo as mc  # noqa: E402

FIG_DIR = ROOT / "docs" / "figures"
RESULT_FILE = ROOT / "docs" / "results" / "j5_montecarlo.json"
TEAL, PURPLE, MAGENTA, YELLOW, GREEN, GREY = "#1baf7a", "#6250d6", "#e87ba4", "#eda100", "#008300", "#8a8986"
TEMP_COLOURS = {0.0: PURPLE, 27.0: TEAL, 50.0: MAGENTA}
N_RUNS, N_GROUP = 200, 50
DPI = 150
GROUP_LABELS = {
    "shunts": "shunt tolerance + TCR", "amp_offset": "INA190 offset + drift", "amp_gain": "INA190 gain + drift",
    "nonlinearity": "INA190 nonlinearity", "leakage_bias": "clamp leakage + input bias",
    "references": "REF and ADC reference drift",
}


def _style(ax):
    ax.grid(True, color="#dddddd", linewidth=0.6)
    ax.set_axisbelow(True)


def yield_figure(direct, cross) -> Path:
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(11, 4))
    bins = np.linspace(0, 1.2, 49)
    for t, c in TEMP_COLOURS.items():
        w = np.array([r["worst"][t] for r in direct])
        ax.hist(w, bins=bins, histtype="step", linewidth=1.6, color=c, label=f"used at {t:g} °C")
    raw = np.array([r["raw_worst_27c"] for r in direct])
    ax.hist(raw, bins=np.linspace(0, 1.6, 65), histtype="step", linewidth=1.2, color=GREY, label="no calibration, 27 °C")
    ax.axvline(1.0, color=GREY, linestyle="--")
    ax.text(1.02, ax.get_ylim()[1] * 0.85, "E2 limit", color=GREY, fontsize=8)
    ax.set_xlabel("worst error over all ranges / E2 limit")
    ax.set_ylabel(f"instruments (of {N_RUNS})")
    ax.set_title("Monte Carlo, calibrated at 27 °C")
    ax.legend(fontsize=8)
    _style(ax)
    wd = np.array([max(r["worst"].values()) for r in direct])
    wc = np.array([max(r["worst"].values()) for r in cross])
    b2 = np.linspace(0, 0.5, 41)
    ax2.hist(wd, bins=b2, histtype="step", linewidth=1.6, color=TEAL, label="direct: 8 reference currents")
    ax2.hist(wc, bins=b2, histtype="step", linewidth=1.6, color=PURPLE, label="cross: 2 references (G1) + zero")
    ax2.set_xlabel("worst error over ranges and 0–50 °C / E2 limit")
    ax2.set_title("Direct vs cross-range calibration (same instruments)")
    ax2.legend(fontsize=8)
    _style(ax2)
    fig.tight_layout()
    out = FIG_DIR / "j5_yield.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def budget_figure(groups) -> Path:
    fig, ax = plt.subplots(figsize=(8, 3.8))
    order = sorted(mc.GROUPS, key=lambda g: -groups[g].max())
    y = np.arange(len(order))
    ax.barh(y, [groups[g].max() for g in order], color=TEAL, label="worst of the runs")
    ax.barh(y, [np.median(groups[g]) for g in order], color=PURPLE, height=0.4, label="median")
    for yi, g in zip(y, order):
        ax.text(groups[g].max() + 0.003, yi, f"{groups[g].max():.3f}", va="center", fontsize=8)
    ax.set_yticks(y)
    ax.set_yticklabels([GROUP_LABELS[g] for g in order], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("error / E2 limit, worst over ranges and 0–50 °C (one group varying)")
    ax.set_title(f"Where the error budget goes ({N_GROUP} runs per group)")
    ax.legend(fontsize=8, loc="lower right")
    _style(ax)
    fig.tight_layout()
    out = FIG_DIR / "j5_budget.png"
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def main() -> int:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    direct = mc.run_many(N_RUNS)
    cross = mc.run_many_cross(N_RUNS)
    g_runs = mc.run_groups(N_GROUP)
    groups = {g: np.array([r["worst"] for r in g_runs if r["group"] == g]) for g in mc.GROUPS}
    figures = [yield_figure(direct, cross), budget_figure(groups)]

    def summary(w):
        w = np.asarray(w)
        return {"yield": float((w <= 1).mean()), "worst": float(w.max()), "median": float(np.median(w)),
                "p95": float(np.percentile(w, 95))}

    wd = [max(r["worst"].values()) for r in direct]
    results = {
        "generated": date.today().isoformat(),
        "runs": N_RUNS, "temperatures_c": list(mc.TEMPS_C), "calibration_c": mc.T_CAL_C,
        "assumptions": "datasheet max = 3 sigma; uniform resistor tolerance/TCR; log-normal clamp IS; "
                       "REF and ADC reference <= 20 ppm/degC (to be met by the J7 parts)",
        "direct_calibration": summary(wd),
        "direct_by_temperature": {str(t): summary([r["worst"][t] for r in direct]) for t in mc.TEMPS_C},
        "no_calibration_27c": summary([r["raw_worst_27c"] for r in direct]),
        "cross_calibration": summary([max(r["worst"].values()) for r in cross]),
        "groups": {g: {"worst": float(v.max()), "median": float(np.median(v))} for g, v in groups.items()},
        "yield_lower_bound_95": float(0.05 ** (1 / N_RUNS)),
    }
    RESULT_FILE.write_text(json.dumps(results, indent=2) + "\n", newline="\n")
    for p in figures + [RESULT_FILE]:
        print(p.relative_to(ROOT))
    print(json.dumps({k: results[k] for k in ("direct_calibration", "no_calibration_27c", "cross_calibration", "groups")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
