"""Command line for the Raspberry Pi 5 side.

    python -m acp_host summary capture.bin
    python -m acp_host plot capture.bin -o capture.png
    python -m acp_host stream /dev/ttyACM0 --seconds 10 -o capture.bin
    python -m acp_host stream capture.bin --realtime -o copy.bin   # replay a file at real speed

`stream` reads 64-byte frames from a serial device (needs pyserial) or a
file, checks them as they come and writes them unchanged to the output.
Until the board exists (J10), it is used on recordings made from the
simulated firmware.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .energy import summarize, windowed_mean
from .protocol import FRAME_BYTES, MAX_RECORDS, SAMPLE_PERIOD_S, FrameError, collect, decode, read_frames


def _open_source(path: str):
    if path.startswith("/dev/") or path.upper().startswith("COM"):
        try:
            import serial  # pyserial, optional
        except ImportError as exc:
            raise SystemExit("reading a serial device needs pyserial: pip install pyserial") from exc
        return serial.Serial(path, timeout=1.0)
    return open(path, "rb")


def cmd_summary(args) -> int:
    with open(args.capture, "rb") as f:
        s = summarize(collect(read_frames(f)))
    print(f"duration        {s.duration_s * 1e3:.3f} ms ({s.samples} samples, {s.lost_packets} packets lost)")
    print(f"flags           " + ", ".join(f"{k} {v}" for k, v in s.flags.items()))
    print(f"mean current    {s.mean_current_a * 1e6:.4f} uA, peak {s.peak_current_a * 1e3:.3f} mA")
    print(f"charge          {s.charge_c * 1e6:.4f} uC")
    print(f"energy          {s.energy_j * 1e6:.4f} uJ")
    return 0


def cmd_plot(args) -> int:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    with open(args.capture, "rb") as f:
        st = collect(read_frames(f))
    colours = {0: "#1baf7a", 1: "#e87ba4", 2: "#eda100"}
    fig, (ax, axr) = plt.subplots(2, 1, figsize=(9, 5.5), sharex=True, gridspec_kw={"height_ratios": [3, 1]})
    for flag, name in enumerate(("OK", "SETTLING", "RANGING")):
        m = st.flag == flag
        ax.semilogy(st.t_s[m] * 1e3, np.clip(np.abs(st.current_a[m]), 1e-7, None), ".", markersize=2,
                    color=colours[flag], label=f"{name} ({m.sum()})")
    t_w, i_w = windowed_mean(st, 1e-3)
    ax.semilogy(t_w * 1e3, np.clip(np.abs(i_w), 1e-7, None), color="#6250d6", label="1 ms mean")
    ax.set_ylabel("current (A)")
    ax.legend(fontsize=8)
    axr.step(st.t_s * 1e3, st.range, where="post", color="#6250d6")
    axr.set_yticks([1, 2, 3, 4])
    axr.set_ylabel("range")
    axr.set_xlabel("time (ms)")
    for a in (ax, axr):
        a.grid(True, which="both", color="#dddddd", linewidth=0.6)
    fig.tight_layout()
    fig.savefig(args.output, dpi=150)
    print(args.output)
    return 0


def cmd_stream(args) -> int:
    src = _open_source(args.source)
    out = open(args.output, "wb") if args.output else None
    t0 = time.monotonic()
    n_frames = n_bad = 0
    try:
        while args.seconds is None or time.monotonic() - t0 < args.seconds:
            packet = src.read(FRAME_BYTES)
            if not packet or len(packet) < FRAME_BYTES:
                break
            try:
                decode(packet)
            except FrameError as exc:
                n_bad += 1
                print(f"bad frame: {exc}", file=sys.stderr)
                continue
            if out:
                out.write(packet)
            n_frames += 1
            if args.realtime:  # pace a file replay at the instrument's rate
                due = t0 + n_frames * MAX_RECORDS * SAMPLE_PERIOD_S
                time.sleep(max(0.0, due - time.monotonic()))
    finally:
        src.close()
        if out:
            out.close()
    print(f"{n_frames} frames, {n_bad} rejected")
    return 0 if n_bad == 0 else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="acp_host", description="Autorange current profiler, host side")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("summary", help="duration, flags, charge and energy of a capture")
    a.add_argument("capture")
    a.set_defaults(func=cmd_summary)
    a = sub.add_parser("plot", help="current and range of a capture, as a PNG")
    a.add_argument("capture")
    a.add_argument("-o", "--output", default="capture.png")
    a.set_defaults(func=cmd_plot)
    a = sub.add_parser("stream", help="read frames from a serial device or a file")
    a.add_argument("source")
    a.add_argument("-o", "--output")
    a.add_argument("--seconds", type=float)
    a.add_argument("--realtime", action="store_true")
    a.set_defaults(func=cmd_stream)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
