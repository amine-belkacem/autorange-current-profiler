"""J6: the firmware core in C, its USB frames and the host decoder.

The C core (firmware/core) is a port of sim/reconstruct.py. The vectors in
tests/vectors were written by the Python reference in closed loop with the
system model (tools/gen_vectors.py); the C core replays their inputs and
must take the same decisions. Then the C-packed frames are decoded by the
host code (host/acp_host) and must give back the same values, charge and
energy.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from acp_host import protocol
from acp_host.energy import summarize
from sim import j4_eval as ev
from sim.checks import check_close

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "tests" / "vectors"
SCENARIOS = ("esp", "gaps", "steps")
sys.path.insert(0, str(ROOT / "tools"))
import gen_firmware_config  # noqa: E402
import gen_vectors  # noqa: E402


def _compiler() -> str:
    for cand in (os.environ.get("CC"), shutil.which("gcc"), str(Path.home() / "w64devkit" / "bin" / "gcc.exe")):
        if cand and Path(cand).is_file() or (cand and shutil.which(cand)):
            return cand
    pytest.fail("ECHEC: no C compiler (set CC, or put gcc on the PATH)")


@pytest.fixture(scope="module")
def replay(tmp_path_factory) -> Path:
    exe = tmp_path_factory.mktemp("build") / ("replay.exe" if os.name == "nt" else "replay")
    core = ROOT / "firmware" / "core"
    cmd = [_compiler(), "-std=c99", "-Wall", "-Wextra", "-Werror", "-pedantic", "-O2", f"-I{core}",
           str(core / "acp_core.c"), str(core / "acp_frame.c"), str(ROOT / "firmware" / "test" / "replay.c"),
           "-lm", "-o", str(exe)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, f"ECHEC compilation du firmware:\n{proc.stdout}{proc.stderr}"
    return exe


def _load(name):
    return np.loadtxt(VECTORS / f"{name}.csv", delimiter=",", comments="#")


# --- One source of truth ----------------------------------------------------


def test_config_header_is_generated_from_python():
    header = ROOT / "firmware" / "core" / "acp_config.h"
    assert header.read_text() == gen_firmware_config.render(), (
        "ECHEC acp_config.h n'est plus a jour: lancer python tools/gen_firmware_config.py"
    )


@pytest.mark.parametrize("name", SCENARIOS)
def test_vectors_match_current_reference(name):
    # The committed vectors must be what the current Python reference writes.
    run = gen_vectors.generate(name)
    tmp = VECTORS / f".{name}.check.csv"
    original = gen_vectors.VECTOR_DIR
    try:
        path = gen_vectors.write(name, run)  # rewrites in place
        fresh = path.read_text()
    finally:
        gen_vectors.VECTOR_DIR = original
    assert fresh == (VECTORS / f"{name}.csv").read_text(), f"ECHEC vecteurs {name} perimes"
    assert not tmp.exists()


# --- The C core against the Python reference ----------------------------------


@pytest.mark.parametrize("name", SCENARIOS)
def test_c_core_takes_the_same_decisions(replay, name):
    proc = subprocess.run([str(replay), str(VECTORS / f"{name}.csv")], capture_output=True, text=True)
    assert proc.returncode == 0, f"ECHEC coeur C sur {name}:\n{proc.stdout}{proc.stderr}"


def test_c_core_catches_a_wrong_expectation(replay, tmp_path):
    # Flip one expected flag: the replay must fail, or it checks nothing.
    lines = (VECTORS / "esp.csv").read_text().splitlines()
    fields = lines[300].split(",")
    fields[10] = str((int(fields[10]) + 1) % 3)
    lines[300] = ",".join(fields)
    bad = tmp_path / "bad.csv"
    bad.write_text("\n".join(lines) + "\n")
    proc = subprocess.run([str(replay), str(bad)], capture_output=True, text=True)
    assert proc.returncode == 1 and "ECHEC" in proc.stdout, f"ECHEC: vecteur faux non detecte:\n{proc.stdout}"


# --- Frames and host decoder ---------------------------------------------------


@pytest.fixture(scope="module")
def frames(replay, tmp_path_factory):
    out = {}
    d = tmp_path_factory.mktemp("frames")
    for name in SCENARIOS:
        path = d / f"{name}.bin"
        proc = subprocess.run([str(replay), str(VECTORS / f"{name}.csv"), str(path)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout
        out[name] = path
    return out


@pytest.mark.parametrize("name", SCENARIOS)
def test_frames_decode_to_the_reference(frames, name):
    v = _load(name)
    with open(frames[name], "rb") as f:
        st = protocol.collect(protocol.read_frames(f))
    assert st.lost_packets == 0, f"ECHEC paquets perdus: obtenu={st.lost_packets} attendu=0"
    check_close("nombre d'echantillons", len(st.current_a), len(v), abs_=0.5)
    for col, got, what in ((8, st.channel, "voie"), (9, st.range, "gamme"), (10, st.flag, "drapeau")):
        bad = np.nonzero(got != v[:, col])[0]
        assert bad.size == 0, f"ECHEC {what} au premier echantillon {bad[:1]}: obtenu={got[bad[:1]]} attendu={v[bad[:1], col]}"
    # current: one LSB of the channel's scale (FS / 2^22) covers rounding + float32
    lsb = np.array(protocol.FULL_SCALE_A)[st.channel - 1] / (1 << protocol.CURRENT_BITS)
    err = np.abs(st.current_a - v[:, 7])
    worst = int(np.argmax(err / lsb))
    assert np.all(err <= lsb), (
        f"ECHEC courant decode a l'echantillon {worst}: obtenu={st.current_a[worst]:.9g} attendu={v[worst, 7]:.9g} "
        f"(1 LSB = {lsb[worst]:.3g} A)"
    )


def test_energy_and_charge_against_the_simulation(frames):
    # The frames come from the C core on the ESP32-like cycle (J4). Charge
    # against what the DUT drew, energy against the integral of V_DUT x I
    # through the shunts; J4 found +0.076 % on charge, I allow 0.2 %.
    run = ev.esp_run()
    with open(frames["esp"], "rb") as f:
        s = summarize(protocol.collect(protocol.read_frames(f)))
    check_close("charge (C)", s.charge_c, float(np.trapezoid(run.i_load, run.t)), rel=0.002)
    check_close("energie (J)", s.energy_j, float(np.trapezoid(run.i_supply * run.v_dut, run.t)), rel=0.002)


def test_lost_packet_is_counted(frames, tmp_path):
    data = frames["esp"].read_bytes()
    cut = tmp_path / "cut.bin"
    cut.write_bytes(data[: 10 * 64] + data[11 * 64:])  # drop packet 10 (frames are 64 bytes)
    with open(cut, "rb") as f:
        st = protocol.collect(protocol.read_frames(f))
    check_close("paquets perdus", st.lost_packets, 1, abs_=0.5)


def test_bad_frame_is_rejected():
    packet = bytearray(64)
    packet[0], packet[1] = 0x5A, 3
    with pytest.raises(protocol.FrameError):
        protocol.decode(bytes(packet))


def test_cli_summary_runs(frames):
    proc = subprocess.run([sys.executable, "-m", "acp_host", "summary", str(frames["esp"])],
                          capture_output=True, text=True, cwd=ROOT / "host")
    assert proc.returncode == 0 and "charge" in proc.stdout, f"ECHEC acp_host summary:\n{proc.stdout}{proc.stderr}"
