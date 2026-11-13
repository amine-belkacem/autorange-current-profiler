"""Animated view of the host decoder on the C firmware's stream (J6).

    python analysis/j6_demo_gif.py

Builds the C replay (firmware core + frame packer), runs it on the
ESP32-like vectors, decodes the frames with host/acp_host and animates a
sliding 5 ms window, as the Pi 5 display would scroll. Everything upstream
of the frames is simulated: there is no board yet.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.animation import FuncAnimation, PillowWriter  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "host")]

from acp_host import protocol  # noqa: E402
from acp_host.energy import summarize  # noqa: E402

OUT = ROOT / "docs" / "figures" / "j6_live_replay.gif"
WINDOW_S, STEP_S, START_S, STOP_S = 5e-3, 0.5e-3, 17e-3, 35e-3
COLOURS = {0: "#1baf7a", 1: "#e87ba4", 2: "#eda100"}


def build_and_replay(tmp: Path) -> Path:
    cc = os.environ.get("CC") or shutil.which("gcc") or str(Path.home() / "w64devkit" / "bin" / "gcc.exe")
    core = ROOT / "firmware" / "core"
    exe = tmp / "replay.exe"
    subprocess.run([cc, "-std=c99", "-O2", f"-I{core}", str(core / "acp_core.c"), str(core / "acp_frame.c"),
                    str(ROOT / "firmware" / "test" / "replay.c"), "-lm", "-o", str(exe)], check=True)
    frames = tmp / "esp.bin"
    subprocess.run([str(exe), str(ROOT / "tests" / "vectors" / "esp.csv"), str(frames)], check=True,
                   capture_output=True)
    return frames


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        frames = build_and_replay(Path(d))
        with open(frames, "rb") as f:
            st = protocol.collect(protocol.read_frames(f))
    total = summarize(st)

    fig, (ax, axr) = plt.subplots(2, 1, figsize=(7, 4.2), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    starts = np.arange(START_S, STOP_S - WINDOW_S + 1e-12, STEP_S)

    def draw(i):
        t0 = starts[i]
        m = (st.t_s >= t0) & (st.t_s < t0 + WINDOW_S)
        for a in (ax, axr):
            a.clear()
            a.grid(True, which="both", color="#dddddd", linewidth=0.6)
        for flag, name in enumerate(protocol.FLAGS):
            mm = m & (st.flag == flag)
            ax.semilogy(st.t_s[mm] * 1e3, np.clip(np.abs(st.current_a[mm]), 1e-7, None), ".", markersize=3,
                        color=COLOURS[flag], label=name)
        seen = st.t_s < t0 + WINDOW_S
        q = st.current_a[seen].sum() * protocol.SAMPLE_PERIOD_S
        ax.set_ylim(1e-6, 1)
        ax.set_ylabel("current (A)")
        ax.set_title(f"acp_host on the C firmware stream (simulated board)   charge so far {q * 1e6:7.2f} µC",
                     fontsize=9)
        ax.legend(fontsize=7, loc="upper left")
        axr.step(st.t_s[m] * 1e3, st.range[m], where="post", color="#6250d6")
        axr.set_ylim(0.5, 4.5)
        axr.set_yticks([1, 2, 3, 4])
        axr.set_yticklabels(["G1", "G2", "G3", "G4"], fontsize=7)
        axr.set_xlabel("time (ms)")
        axr.set_xlim(t0 * 1e3, (t0 + WINDOW_S) * 1e3)
        fig.tight_layout()

    anim = FuncAnimation(fig, draw, frames=len(starts))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    anim.save(OUT, writer=PillowWriter(fps=6), dpi=80)
    print(OUT.relative_to(ROOT), f"({OUT.stat().st_size / 1e3:.0f} kB); total charge {total.charge_c * 1e6:.2f} uC")
    return 0


if __name__ == "__main__":
    sys.exit(main())
