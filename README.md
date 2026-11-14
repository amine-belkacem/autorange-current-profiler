# Autorange current profiler (Raspberry Pi 5 HAT)

![simulation-tests](https://github.com/amine-belkacem/autorange-current-profiler/actions/workflows/ci.yml/badge.svg)

A current profiler for low-power devices, from 1 µA to 500 mA, that switches range in hardware without losing a sample. The whole analog front end is designed first in ngspice with automated tests, then drawn and routed (4 layers) in Altium Designer, and only built at the end.

Why I am building it: a battery-powered board draws a few µA in sleep and hundreds of mA during a radio burst. No single multimeter range covers both, and the instruments that do are expensive. I want one I fully understand, down to every resistor, and I will reuse it to measure energy in my other embedded projects.

## Status

Work in progress. Every number below comes from simulation; nothing has been measured on hardware yet.

| Milestone | Content | State |
|---|---|---|
| J0 | Repository, ngspice runner, first self-checking test, CI | done |
| J1 | One complete channel (1 kΩ range): accuracy, bandwidth, noise, burden | done, see below |
| J2 | Four ranges with bypass MOSFETs and clamps (static), burden, clamp leakage budget | done, see below |
| J3 | Automatic range switching in transient: comparators, latches, gate drivers, down-range | done, see below |
| J4 | Gapless reconstruction: INA190 dynamic model, fast system model, firmware reference | done, see below |
| J5 | Monte Carlo on tolerances, 0–50 °C, cross-range calibration | done, see below |
| J6 | Firmware core in C (tested against the Python reference), USB frames, host software | done, see below (RP2040 hardware layer waits for the ADC choice) |
| J7 | Open parts closed (ADC ADS8586S, 45 mV threshold circuit simulated, clamps, latch, power), schematic plan, J9 protocol frozen; Altium schematic | in progress: [components](docs/j7-components.md), [schematic plan](docs/j7-schematic-plan.md), [J9 protocol](docs/j9-protocol.md) |
| J8 – J9 | 4-layer layout, manual vs MCP-driven design study | planned |
| J10 | Real board, calibration against a reference meter, ESP32 measurements | planned |

The full specification, design choices and test plan are in [docs/requirements.md](docs/requirements.md).

## J1 result: the 1 µA to 50 µA channel

Three amplifiers compared in ngspice with TI's own models, on the 1 kΩ shunt with a gain of 50. Simulation only, typical models, no tolerances yet.

| | INA190A2 (selected) | 3 × OPA388 in-amp | INA333 |
|---|---|---|---|
| −3 dB bandwidth | 39.0 kHz | 709 kHz | 10.5 kHz (fails the 20 kHz spec) |
| Noise, referred to DUT current | 72 pA/√Hz | 11.6 pA/√Hz | — |
| RMS noise on a 1 ms average | 1.6 nA (budget: 10 nA) | 0.26 nA | — |

![G1 bandwidth](docs/figures/j1_g1_bode.png)

Getting there was mostly a fight with vendor macro-models: a power-up block that stalls ngspice, DC solutions that are simply wrong, and a 2.6 nA error that only existed because two analysis methods were mixed. What I found and how the code guards against it is in [docs/j1-g1-channel.md](docs/j1-g1-channel.md).

## J2 result: four ranges, 1 µA to 500 mA

Four shunts in series (1 kΩ, 50 Ω, 2 Ω, 0.1 Ω), three TI CSD13306W MOSFETs to bypass them, clamp diodes, four INA190A2. Static range states, simulation only.

- Every range stays under 4 % of the E2 error limit before any calibration.
- The DUT loses at most 61.95 mV, at 500 mA: inside the 100 mV spec, 2 mV over my 60 mV goal.
- The clamp diode across the 1 kΩ shunt must have I_S ≤ 0.3 nA, or its leakage, which grows about 2× every 7 °C, eats more than 10 % of the error budget at 50 °C. A Schottky clamp would be 30× over even at room temperature.

![clamp leakage budget](docs/figures/j2_clamp_budget.png)

Four amplifier macro-models on one string would not converge, so I measured that the INA190 is exactly linear and split the problem: the network is solved alone, the amplifier enters as its fitted equivalent, and tests check it against the full models. Details in [docs/j2-front-end.md](docs/j2-front-end.md).

## J3 result: changing range in hardware, without losing the measurement

Comparator (TLV3501) → latch → gate driver (UCC27511) → MOSFET, one chain per shunt; the firmware only handles the way down. A 10 µA → 300 mA step starting in G1:

- the three switches close 20 to 90 ns after their shunt crosses the threshold (spec: 1 µs);
- the DUT supply dips by 46 mV (spec: 100 mV), set by the 45 mV threshold rather than by the size of the step;
- the 0.1 Ω channel, never bypassed, keeps reading through the full INA190 model and is back within 1 % in 18 µs, which is just its 39 kHz bandwidth (τ·ln 100 = 18.8 µs).

![up-range](docs/figures/j3_uprange.png)

On the way down, opening a MOSFET makes its own comparator fire for up to 0.56 µs. If the firmware's clear pulse is shorter, the switch closes again by itself (shown with 0.3 µs), so the firmware rule is now 2 µs minimum. Details, and the open points, in [docs/j3-switching.md](docs/j3-switching.md).

## J4 result: one value per sample, from the right channel, with an honest flag

A fast system model of the instrument (checked against the ngspice runs of J3 to 0.1 mV and 4 %) runs the firmware logic in closed loop on a synthetic ESP32-like wake-up cycle: 40 ms, 4 000 samples at 100 kS/s.

- No gap: every sample has a value. 3 samples flagged SETTLING (after the only up-range), 26 flagged RANGING (on the way back to sleep).
- On 1 ms averages, the worst window uses 11 % of the E2 error limit; the charge over the cycle is within 0.076 %.
- The first firmware version stepped down one range at a time and reported noisy samples as good. The runs showed it, and it now jumps ranges with a noise margin and flags those samples.

![wake-up cycle](docs/figures/j4_profile.png)

The flat stretch after 25 ms is not a bug: in G1 the DUT capacitor and the 1 kΩ shunt form a 10 ms RC, so for tens of ms the capacitor, not the supply, feeds the DUT. Details in [docs/j4-reconstruction.md](docs/j4-reconstruction.md).

## J5 result: E2 holds with real part spreads, from 0 to 50 °C

200 instruments drawn from datasheet spreads (shunts, four INA190, clamps, references), calibrated once at 27 °C:

- 100 % meet E2 everywhere between 0 and 50 °C. The worst unit uses 32 % of the limit and the median 15 % (E10 asked for 95 % of units; the 95 % lower bound here is 98.5 %).
- Without calibration, 4 % of units fail and the median uses 53 % of the limit, so calibration is needed, but one at room temperature is enough.
- Calibrating G2 to G4 from the finer channel (all four read the same current at once) works as well as eight reference currents. Only G1 needs two references and a zero.

![budget](docs/figures/j5_budget.png)

The largest shares of the budget are the voltage references (an assumption, ≤ 20 ppm/°C, that the J7 parts must meet), the TCR of the two small shunts and the INA190 offset drift. Each is checked against a hand bound in the tests. Details in [docs/j5-montecarlo.md](docs/j5-montecarlo.md).

## J6 result: the firmware logic in C, and the Pi 5 side

The firmware core (channel choice, flags, down-range) is plain C99, compiled with `-Wall -Wextra -Werror -pedantic`. It replays 5 660 samples recorded from the Python reference and takes the same decision on every one of them. Its 64-byte USB frames are decoded by the host package with no loss, and charge and energy come out within 0.08 % of the simulation.

![replay](docs/figures/j6_live_replay.gif)

Two things the port caught: the reference's saturation check could never fire (it compared against the amplifier rail, but the 4.096 V ADC clips first), and sending one DUT voltage per packet skewed the energy by 0.22 % across burst edges, so the device now computes the energy itself. The RP2040 drivers (ADC, PIO, USB) are not written yet: they wait for the ADC choice in J7. Details in [docs/j6-firmware.md](docs/j6-firmware.md).

## Running the simulations

You need ngspice 47 or later (version 42 handles the TI models' noise sources differently, and a test refuses it) and Python 3.11 or later.

```bash
pip install -r requirements-dev.txt
python tools/fetch_models.py     # downloads the TI SPICE models (not redistributable)
python -m pytest -v
python analysis/j1_g1_figures.py # regenerates the J1 figures
python analysis/j2_figures.py    # regenerates the J2 figures
python analysis/j3_figures.py    # regenerates the J3 figures (about 2.5 min)
python analysis/j4_figures.py    # regenerates the J4 figures (about 2 min)
python analysis/j5_figures.py    # regenerates the J5 figures (about 4.5 min)
python analysis/j6_demo_gif.py   # the J6 animation (needs gcc)
```

The runner looks for ngspice in the `NGSPICE` environment variable, then on the `PATH`, then in `~/ngspice/Spice64/bin/ngspice_con.exe` (where the official Windows archive ends up if you unpack it in your home folder).

Every test compares the simulation with a value I derived by hand (the derivation is in the test docstring) and fails with `ECHEC <name>: obtenu=<value> attendu=<value>`.

## Repository layout

```
sim/          ngspice runner, check helpers, netlists
tests/        pytest suites, one file per milestone
analysis/     scripts that turn simulation data into figures
tools/        model download script (hash-checked)
firmware/     firmware core in C (portable) and its replay test
host/         Raspberry Pi 5 side: frame decoder, charge/energy, CLI (python -m acp_host)
hardware/     Altium sources and fabrication exports (J7 onwards)
docs/         specification and design notes
```

## License

Software: MIT (see [LICENSE](LICENSE)). The hardware design files will be published under CERN-OHL-S v2 once they exist.
