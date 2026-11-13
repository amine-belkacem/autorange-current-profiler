"""Charge, energy and per-flag statistics of a decoded stream."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .protocol import FLAGS, SAMPLE_PERIOD_S, Stream


@dataclass(frozen=True)
class Summary:
    duration_s: float
    samples: int
    lost_packets: int
    flags: dict[str, int]
    charge_c: float
    energy_j: float
    mean_current_a: float
    peak_current_a: float


def summarize(s: Stream) -> Summary:
    """Charge = sum(I) * dt; energy = sum of the per-packet energies.

    The energy is computed on the device, sample by sample (I x V_DUT x dt):
    multiplying by one V_DUT per packet here skewed it by +0.22 % (J6).
    Every sample counts, whatever its flag: SETTLING and RANGING samples are
    right on average (J4), and dropping them would bias the charge.
    """
    dt = SAMPLE_PERIOD_S
    return Summary(
        duration_s=len(s.current_a) * dt,
        samples=len(s.current_a),
        lost_packets=s.lost_packets,
        flags={name: int((s.flag == i).sum()) for i, name in enumerate(FLAGS)},
        charge_c=float(s.current_a.sum() * dt),
        energy_j=float(s.energy_j),
        mean_current_a=float(s.current_a.mean()),
        peak_current_a=float(s.current_a.max()),
    )


def windowed_mean(s: Stream, window_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Mean current per window (E2 is defined on 1 ms averages)."""
    n = max(int(round(window_s / SAMPLE_PERIOD_S)), 1)
    m = len(s.current_a) // n
    t = (np.arange(m) + 0.5) * n * SAMPLE_PERIOD_S
    return t, s.current_a[: m * n].reshape(m, n).mean(axis=1)
