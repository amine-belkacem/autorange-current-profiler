"""Comparison helpers that fail with a readable ECHEC message.

Every check prints the value obtained and the value expected, so a red CI
run tells me what went wrong without rerunning anything.
"""

from __future__ import annotations

import numpy as np


def _tolerance(expected: float, rel: float, abs_: float) -> float:
    return max(abs_, rel * abs(expected))


def check_close(name: str, got: float, expected: float, rel: float = 0.0, abs_: float = 0.0) -> None:
    """Fail unless |got - expected| <= max(abs_, rel * |expected|)."""
    if rel < 0 or abs_ < 0 or (rel == 0 and abs_ == 0):
        raise ValueError("give a positive rel and/or abs_ tolerance")

    tol = _tolerance(expected, rel, abs_)
    if not abs(got - expected) <= tol:
        raise AssertionError(
            f"ECHEC {name}: obtenu={got:.9g} attendu={expected:.9g} (tolerance={tol:.3g})"
        )


def check_curve(
    name: str,
    x: np.ndarray,
    got: np.ndarray,
    expected: np.ndarray,
    rel: float = 0.0,
    abs_: float = 0.0,
) -> None:
    """Point-by-point check of a curve; reports the worst point if any fails."""
    x, got, expected = (np.asarray(a, dtype=float) for a in (x, got, expected))
    if not (x.shape == got.shape == expected.shape):
        raise AssertionError(
            f"ECHEC {name}: formes differentes x={x.shape} obtenu={got.shape} attendu={expected.shape}"
        )

    tol = np.maximum(abs_, rel * np.abs(expected))
    excess = np.abs(got - expected) - tol
    worst = int(np.argmax(excess))
    if excess[worst] > 0:
        failing = int(np.count_nonzero(excess > 0))
        raise AssertionError(
            f"ECHEC {name}: {failing}/{len(x)} points hors tolerance, pire en x={x[worst]:.6g}: "
            f"obtenu={got[worst]:.9g} attendu={expected[worst]:.9g} (tolerance={tol[worst]:.3g})"
        )
