# Autorange current profiler (Raspberry Pi 5 HAT)

![simulation-tests](https://github.com/amine-belkacem/autorange-current-profiler/actions/workflows/ci.yml/badge.svg)

A current profiler for low-power devices, from 1 µA to 500 mA, that switches range in hardware without losing a sample. The whole analog front end is designed first in ngspice with automated tests, then drawn and routed (4 layers) in Altium Designer, and only built at the end.

Why I am building it: a battery-powered board draws a few µA in sleep and hundreds of mA during a radio burst. No single multimeter range covers both, and the instruments that do are expensive. I want one I fully understand, down to every resistor, and I will reuse it to measure energy in my other embedded projects.

## Status

Work in progress. Nothing below is a measured result yet.

| Milestone | Content | State |
|---|---|---|
| J0 | Repository, ngspice runner, first self-checking test, CI | done |
| J1 | One complete channel (1 kΩ range): accuracy, bandwidth, noise, burden | next |
| J2 – J6 | Four ranges, range switching, gapless reconstruction, Monte Carlo, firmware and host software | planned |
| J7 – J9 | Altium schematic and 4-layer layout, manual vs MCP-assisted design study | planned |
| J10 | Real board, calibration against a reference meter, ESP32 measurements | planned |

The full specification, design choices and test plan are in [docs/requirements.md](docs/requirements.md).

## Running the simulations

You need ngspice (version 42 or later) and Python 3.11 or later.

```bash
pip install -r requirements-dev.txt
python -m pytest -v
```

The runner looks for ngspice in the `NGSPICE` environment variable, then on the `PATH`, then in `~/ngspice/Spice64/bin/ngspice_con.exe` (where the official Windows archive ends up if you unpack it in your home folder).

Every test compares the simulation with a value I derived by hand (the derivation is in the test docstring) and fails with `ECHEC <name>: obtenu=<value> attendu=<value>`.

## Repository layout

```
sim/          ngspice runner, check helpers, netlists
tests/        pytest suites, one file per milestone
analysis/     scripts that turn simulation data into figures
firmware/     RP2040 acquisition firmware (J6)
host/         Raspberry Pi 5 logging and display software (J6)
hardware/     Altium sources and fabrication exports (J7 onwards)
docs/         specification and design notes
```

## License

Software: MIT (see [LICENSE](LICENSE)). The hardware design files will be published under CERN-OHL-S v2 once they exist.
