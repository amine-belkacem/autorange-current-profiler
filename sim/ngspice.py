"""Thin wrapper that runs ngspice in batch mode and returns vectors as numpy arrays.

I keep the netlists as plain .cir files and let this module append the
.control block. That way the same netlist can be opened by hand in ngspice,
and the analysis to run is decided by the test that uses it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

# Name of the ASCII file written by `wrdata` inside the temporary run folder.
_DATA_FILE = "vectors.txt"

# Process crashes (Windows exception codes start at 0xC0000000) are retried once.
WINDOWS_EXCEPTION_CODE = 0xC0000000
CRASH_RETRIES = 1

# A run longer than this is a hung simulation, not a slow one.
DEFAULT_TIMEOUT_S = 120

# ngspice prints errors on stdout or stderr with these prefixes.
_ERROR_PATTERN = re.compile(r"^\s*(error|fatal)\b", re.IGNORECASE | re.MULTILINE)

# ngspice only warns when it drops a malformed element line and then keeps
# simulating without that part. A typo would silently remove a component,
# so I treat this warning as an error.
_IGNORED_LINE_PATTERN = re.compile(r"not a valid .* line, ignored", re.IGNORECASE)

# An analysis that gives up half way ("Timestep too small ... aborted")
# still writes the rows it reached, without any line starting with
# "Error". Truncated data must not pass for a result.
_ABORTED_PATTERN = re.compile(r"simulation\(s\) aborted|timestep too small", re.IGNORECASE)


class SimulationError(RuntimeError):
    """ngspice failed, printed an error or did not write the expected data."""


def find_ngspice() -> Path:
    """Locate the console ngspice executable.

    Order: the NGSPICE environment variable, then the PATH, then the folder
    where the Windows archive is unpacked in docs (~/ngspice/Spice64/bin).
    """
    from_env = os.environ.get("NGSPICE")
    if from_env:
        path = Path(from_env)
        if path.is_file():
            return path
        raise FileNotFoundError(f"NGSPICE points to {path}, which does not exist")

    # On Windows the console build is ngspice_con.exe; ngspice.exe opens a GUI.
    for name in ("ngspice_con", "ngspice"):
        found = shutil.which(name)
        if found:
            return Path(found)

    default_windows = Path.home() / "ngspice" / "Spice64" / "bin" / "ngspice_con.exe"
    if default_windows.is_file():
        return default_windows

    raise FileNotFoundError(
        "ngspice not found: install it, add it to PATH or set the NGSPICE variable"
    )


# Results in this repository were produced with this version. ngspice 42
# gives 3500x too much noise on TI's models, so older versions are refused.
MIN_VERSION = 47


def version() -> int:
    """Major version of the ngspice found by `find_ngspice` (e.g. 47)."""
    proc = subprocess.run(
        [str(find_ngspice()), "--version"], capture_output=True, text=True, timeout=30
    )
    match = re.search(r"ngspice-(\d+)", proc.stdout + proc.stderr)
    if not match:
        raise SimulationError(f"cannot read the ngspice version from:\n{proc.stdout}")
    return int(match.group(1))


def _build_deck(netlist: str, commands: str, vectors: list[str]) -> str:
    """Insert a .control block that runs `commands` and dumps `vectors`."""
    lines = netlist.rstrip().splitlines()
    if not lines or lines[-1].strip().lower() != ".end":
        raise ValueError("the netlist must end with a .end line")

    control = [
        ".control",
        "set wr_singlescale",  # one scale column instead of one per vector
        "set wr_vecnames",  # header line with the vector names
        "set numdgt=12",  # enough digits to compare against hand values
        *commands.strip().splitlines(),
        f"wrdata {_DATA_FILE} {' '.join(vectors)}",
        "quit",
        ".endc",
    ]
    return "\n".join(lines[:-1] + control + [".end", ""])


def _parse_wrdata(path: Path) -> dict[str, np.ndarray]:
    """Read a wrdata file written with wr_singlescale and wr_vecnames."""
    text = path.read_text().strip().splitlines()
    if len(text) < 2:
        raise SimulationError(f"{path.name} holds no data rows")

    names = text[0].split()
    rows = np.array([[float(x) for x in line.split()] for line in text[1:]])
    if rows.ndim != 2 or rows.shape[1] != len(names):
        raise SimulationError(
            f"{path.name}: {len(names)} column names but rows of shape {rows.shape}"
        )

    data = {name.lower(): rows[:, i] for i, name in enumerate(names)}
    data["scale"] = rows[:, 0]
    return data


def run(
    netlist: str,
    commands: str,
    vectors: list[str],
    includes: list[Path] | None = None,
    compat: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, np.ndarray]:
    """Run `commands` on `netlist` and return the requested vectors.

    `commands` are ngspice control commands, for example
    "dc Iload 0 50u 5u" followed by "let burden = v(vbus)-v(dut)".

    `includes` are model files copied next to the deck, so the netlist can
    say `.include ina190a2.lib` whatever the path of the repository is
    (ngspice does not like spaces in include paths).

    `compat` sets ngspice's compatibility mode, e.g. "psa" for vendor
    PSpice models. It has to be in .spiceinit, read before the netlist.

    The result maps each lowercase vector name, plus "scale", to an array.
    """
    exe = find_ngspice()
    deck = _build_deck(netlist, commands, vectors)

    with tempfile.TemporaryDirectory(prefix="acp_ngspice_") as tmp:
        workdir = Path(tmp)
        for model in includes or []:
            model = Path(model)
            if not model.is_file():
                raise FileNotFoundError(
                    f"model file {model} is missing (run tools/fetch_models.py)"
                )
            shutil.copyfile(model, workdir / model.name)
        if compat:
            (workdir / ".spiceinit").write_text(f"set ngbehavior={compat}\n")

        deck_path = workdir / "deck.cir"
        deck_path.write_text(deck)

        for attempt in range(1 + CRASH_RETRIES):
            try:
                proc = subprocess.run(
                    [str(exe), "-b", deck_path.name],
                    cwd=workdir,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
            except subprocess.TimeoutExpired as exc:
                raise SimulationError(f"ngspice did not finish within {timeout_s} s") from exc
            log = proc.stdout + proc.stderr
            # A Windows exception code (e.g. 0xC0000374, heap corruption) means
            # the ngspice process itself died, which I saw once in ~2000 runs
            # with four in parallel. That is not a simulation result: run the
            # same deck again, once. Any reported error stays fatal.
            crashed = proc.returncode >= WINDOWS_EXCEPTION_CODE and not _ERROR_PATTERN.search(log)
            if not crashed:
                break
        else:
            raise SimulationError(f"ngspice crashed {1 + CRASH_RETRIES} times (exit code {proc.returncode:#x})")

        ignored = _IGNORED_LINE_PATTERN.search(log)
        if ignored:
            raise SimulationError(f"ngspice dropped a netlist line ({ignored.group(0)}):\n{log.strip()}")
        if proc.returncode != 0 or _ERROR_PATTERN.search(log) or _ABORTED_PATTERN.search(log):
            raise SimulationError(
                f"ngspice failed (exit code {proc.returncode}):\n{log.strip()}"
            )

        data_path = workdir / _DATA_FILE
        if not data_path.is_file():
            raise SimulationError(f"ngspice wrote no {_DATA_FILE}:\n{log.strip()}")
        return _parse_wrdata(data_path)


def load_netlist(path: str | Path) -> str:
    """Read a netlist file as text."""
    return Path(path).read_text()
