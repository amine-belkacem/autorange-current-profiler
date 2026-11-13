"""Generate the firmware test vectors from the Python reference.

    python tools/gen_vectors.py

Each scenario runs the system model in closed loop with the Python firmware
(sim/reconstruct.py) and records, per ADC sample, what the firmware got
(time, four codes, latches, V_DUT code) and what it decided (current,
channel, range, flag, latches to release). The C port replays the inputs
and must take the same decisions (firmware/test/replay.c).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sim import j4_eval as ev  # noqa: E402
from sim import reconstruct as rc  # noqa: E402
from sim import system_model as sm  # noqa: E402

VECTOR_DIR = ROOT / "tests" / "vectors"
FLAG_CODE = {rc.OK: 0, rc.SETTLING: 1, rc.RANGING: 2}
MS = 1e-3


def _gaps() -> tuple[sm.Profile, float, tuple[bool, bool, bool]]:
    # 250 mA bursts with 50 us gaps at 30 uA: must stay in G4 (J4 test).
    pts = [(0, 250e-3)]
    for b in range(8):
        a = 0.2 * MS + b * 0.15 * MS
        pts += [(a, 250e-3), (a + 1e-6, 30e-6), (a + 50e-6, 30e-6), (a + 51e-6, 250e-3)]
    pts += [(1, 250e-3)]
    return sm.Profile(pts), 1.6 * MS, (True, True, True)


def _steps() -> tuple[sm.Profile, float, tuple[bool, bool, bool]]:
    # Down from G4 to several levels, then up again: exercises every jump.
    levels = [300e-3, 5e-3, 300e-3, 0.5e-3, 300e-3, 20e-6, 3e-6, 40e-3, 0.8e-3, 15e-6]
    pts, t = [], 0.0
    for lv in levels:
        pts += [(t, lv), (t + 1.5 * MS - 2e-6, lv)]
        t += 1.5 * MS
    pts[-1] = (1, levels[-1])
    return sm.Profile(pts), t, (True, True, True)


def scenarios():
    yield "esp", ev.esp_like_profile(), ev.ESP_STOP_S, (False, False, False)
    yield ("gaps", *_gaps())
    yield ("steps", *_steps())


def write(name: str, run: sm.Run) -> Path:
    lsb = sm.ADC_REF_V / (2**sm.ADC_BITS)
    vdut = np.interp([s.t for s in run.samples], run.t, run.v_dut)
    lines = ["# t_us,c1,c2,c3,c4,latches,vdut_code,current_a,channel,range,flag,clear_mask"]
    for s, o, v in zip(run.samples, run.firmware_out, vdut):
        latches = sum(1 << k for k, closed in enumerate(s.latches) if closed)
        clear = sum(1 << (k - 1) for k in o["clear"])
        lines.append(
            f"{round(s.t * 1e6)},{s.codes[0]},{s.codes[1]},{s.codes[2]},{s.codes[3]},{latches},"
            f"{int(round(v / lsb))},{o['current']:.9e},{o['channel']},{o['range']},{FLAG_CODE[o['flag']]},{clear}"
        )
    path = VECTOR_DIR / f"{name}.csv"
    path.write_text("\n".join(lines) + "\n", newline="\n")
    return path


def generate(name: str):
    for n, prof, stop, start in scenarios():
        if n == name:
            return sm.simulate(prof, stop, firmware=rc.Firmware(), start_latches=start)
    raise KeyError(name)


def main() -> int:
    VECTOR_DIR.mkdir(parents=True, exist_ok=True)
    for name, prof, stop, start in scenarios():
        run = sm.simulate(prof, stop, firmware=rc.Firmware(), start_latches=start)
        path = write(name, run)
        flags = [o["flag"] for o in run.firmware_out]
        n_clear = sum(1 for o in run.firmware_out if o["clear"])
        print(f"{path.relative_to(ROOT)}: {len(flags)} samples, "
              f"{ {f: flags.count(f) for f in FLAG_CODE} }, {n_clear} releases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
