# Requirements

This is the specification I froze before designing anything. Every number below is a target, not a result. Each one is tied to a test, and the README only reports what those tests actually measured.

## 1. Goal

I want a Raspberry Pi 5 HAT that measures the current drawn by a low-power device (the DUT, device under test) from 1 µA to 500 mA, switches range on its own and never drops a sample while doing so. It also measures the DUT supply voltage, so the host can integrate energy per cycle.

I ran into this problem while measuring a battery-powered board: a few µA in sleep, then hundreds of mA during a radio burst. A multimeter cannot follow that, and the tools that can (Nordic PPK2, Joulescope) cost from about 100 € to about 1000 €.

The project runs in three phases:

1. Full design validated in ngspice, with automated tests (no hardware, no cost).
2. Schematic and 4-layer layout in Altium Designer, plus a comparison between a manual design and an agent-assisted design through an Altium MCP server.
3. At the very end: board fabrication, calibration against a reference meter and real measurements of an ESP32.

## 2. Measurable requirements

| ID | Requirement | Target | Checked by |
|---|---|---|---|
| E1 | Current range | 0 to 500 mA, unidirectional | T1 |
| E2 | Accuracy after calibration, 1 ms average | ±(1 % of reading + 50 nA), from 1 µA to 500 mA | T1, T7 |
| E3 | Bandwidth (−3 dB) | ≥ 20 kHz on every range (goal 50 kHz) | T2 |
| E4 | Sampling | ≥ 100 kS/s per channel, all channels sampled at the same instant | T9 |
| E5 | Static burden voltage | ≤ 100 mV over the full range (goal ≤ 60 mV below 25 mA) | T4 |
| E6 | Up-range delay | ≤ 1 µs from threshold crossing to bypass MOSFET on | T5 |
| E7 | DUT supply dip during up-range | ≤ 100 mV for a 10 µA → 300 mA step, 10 µF decoupling on the DUT side | T5 |
| E8 | No measurement gap | 100 % of samples have at least one valid channel; reconstructed error during the transition stays within that channel's tolerance | T5, T6, T10 |
| E9 | DUT voltage | 1.8 to 3.6 V, measured to ±0.5 % | T1 |
| E10 | Tolerance robustness | ≥ 95 % of Monte Carlo runs meet E2 after calibration | T7 |
| E11 | Data stream to the Pi 5 | Reconstructed current, range index and voltage at 100 kS/s, no loss over 10 min | T9, T12 |
| E12 | Component cost | ≤ 50 € per board, PCB excluded, dated distributor prices | BOM |
| E13 | Reproducibility | Every simulation and test runs with one command and in GitHub Actions | CI |
| E14 | Manual vs MCP design study | Same spec, same checklist, metrics measured on both sides | Section 6 |

## 3. Architecture

The core idea: the four shunts are in series. Each one, except the last, has a MOSFET across it that shorts it once its range is exceeded. The 0.1 Ω shunt is never bypassed, so its channel always sees the full current, even in the middle of a range change.

```
 DUT supply ──[R1 1 kΩ]──[R2 50 Ω]──[R3 2 Ω]──[R4 0.1 Ω]──► DUT (+ decoupling)
              ║ S1  D1    ║ S2  D2   ║ S3  D3               │
              │           │          │           │          │
            Amp1        Amp2       Amp3        Amp4     V_DUT divider
              ├─► Comp1 ──► S1  (up-range: hardware, < 1 µs)
              ├─► Comp2 ──► S2
              ├─► Comp3 ──► S3
              ▼           ▼          ▼           ▼          ▼
          ┌──────── 5-channel simultaneous ADC, ≥ 16 bit ────────┐
          └──────────────────────────┬───────────────────────────┘
                                     │ SPI
                               ┌─────▼─────┐   down-range
                               │  RP2040   │── (firmware, hysteresis) ──► S1..S3
                               │ PIO + DMA │   per-sample channel selection
                               └─────┬─────┘
                                     │ USB (≈ 3.2 Mbit/s)
                               ┌─────▼─────┐
                               │   Pi 5    │  logging, energy, live plot
                               └───────────┘
```

Starting values for the ranges (each shunt gives 50 mV at its full scale). They will move once the simulations say so.

| Range | Full scale | Shunt | Total burden at full scale (downstream shunts included, Ron = 10 mΩ per MOSFET) |
|---|---|---|---|
| G1 | 50 µA | 1 kΩ | 50 µA × 1052 Ω ≈ 52.6 mV |
| G2 | 1 mA | 50 Ω | 1 mA × 52.1 Ω ≈ 52.1 mV |
| G3 | 25 mA | 2 Ω | 25 mA × 2.12 Ω ≈ 53 mV |
| G4 | 500 mA | 0.1 Ω | 500 mA × 0.13 Ω ≈ 65 mV |

At 500 mA all three MOSFETs are on, so the path is 0.1 + 3 × 0.01 = 0.13 Ω. That is why E5 depends directly on the MOSFET Ron.

Why there is no gap by construction: going up a range only closes a switch in parallel with a shunt. The current path is never opened, so the topology is make-before-break by itself. During the microsecond before S1 turns on, the clamp D1 limits the voltage across R1 and the current keeps flowing through R2 to R4, so channels 2 to 4 stay correct. What is left to do is to prove it and put numbers on it: how long the resolution is degraded, how large the reconstruction error is, and how deep the DUT supply dips.

## 4. Design choices

| Choice | Selected | Rejected alternatives |
|---|---|---|
| Shunt topology | Series shunts, each bypassed by a MOSFET | Switched parallel shunts: one path has to open while another closes, which risks a gap or a spike. Log amplifier: bandwidth collapses at low current. Single shunt + 24-bit ADC: noise and offset cannot cover 5.7 decades. |
| Sensing side | High side | Low side: the DUT ground would no longer be the Pi ground. As soon as the DUT is wired to the Pi over UART or USB, the ground loop shorts the shunt. |
| Up-range | Analog comparator driving the MOSFET gate directly | Firmware: tens of µs to react, too slow for a Wi-Fi burst edge. |
| Down-range | RP2040, hysteresis and hold time (start: 70 % of full scale, 100 µs) | Comparator: once S1 is on, channel 1 sees nothing, so channel 2 has to decide, which is naturally a firmware job. |
| Shunt clamp | Low-leakage silicon diodes, or the MOSFET itself | Schottky: nA to µA of forward leakage at a few tens of mV would ruin G1. Checked in T1. |
| Gate drive | N-MOSFET with an 8 to 10 V rail (charge pump) | P-MOSFET: not enhanced enough at a 1.8 V DUT supply. PhotoMOS: switches in ms, far too slow. |
| Amplifiers | Zero-drift, rail-to-rail input, gain around 50. Two or three candidates compared in ngspice (integrated in-amp vs discrete difference amp with zero-drift op amps) | Integrated in-amps have better CMRR but often little bandwidth at gain 50. The discrete version depends on resistor matching, which the Monte Carlo run will judge. |
| ADC | 5 channels sampled simultaneously, ≥ 16 bit, ≥ 100 kS/s (candidates to confirm on datasheets) | 4-channel delta-sigma at 64 kS/s: too slow for E4. Multiplexed channels: samples taken at different instants break the reconstruction during a range change. |
| Acquisition | RP2040 on the HAT (PIO + DMA) | Pi 5 alone: Linux is not real-time, scheduler jitter would drop samples. STM32: works, but the RP2040 is cheaper and its PIO fits this job. |
| Host link | USB: 100 kS/s × 32 bit = 3.2 Mbit/s, well under practical USB Full Speed throughput | SPI over the 40-pin header: cleaner for a HAT, but an RP2040 as SPI slave is awkward. To revisit. USB also lets the board work with a PC. |
| Part selection | A part is kept only if its SPICE model runs in ngspice | A part without a model is a part of the circuit I cannot validate. |
| Simulation | Plain-text ngspice netlists run in batch from Python, checked by pytest | Altium's simulator: cannot run in CI and visitors cannot reproduce it. PySpice: one more dependency for little gain. |
| Board design | Altium Designer, with PDF, Gerber, STEP and CSV exports published | Altium files cannot be opened without Altium, so the exports are what makes the design readable. |

Out of scope: bidirectional current, more than 500 mA, galvanic isolation, nA range, DUT supply above 3.6 V, and an on-board programmable supply (possible later improvement).

## 5. Test plan

Phase 1 (simulation and software):

| Test | Method | Covers |
|---|---|---|
| T1 DC accuracy | Ideal current source swept at 20 points per decade on each range, diode/MOSFET leakage and amplifier bias currents included | E2, E9 |
| T2 Bandwidth | `.ac` analysis on each range | E3 |
| T3 Noise | `.noise` analysis, integrated over 100 kHz and over a 1 ms average, giving the resolution per range | E2 |
| T4 Burden | Static burden voltage from 1 µA to 500 mA | E5 |
| T5 Up-range | 10 µA → 300 mA step in 1 µs, DUT modelled with 10 µF and its ESR: delay, supply dip, reconstructed error | E6, E7, E8 |
| T6 Down-range and chatter | 300 mA → 10 µA, then a current held on a threshold to check the board does not toggle between ranges | E8 |
| T7 Monte Carlo | 200 runs: resistors 0.1 %, shunts 0.5 %, amplifier offsets from datasheets; pass rate before and after calibration | E10 |
| T8 Temperature | `.temp` from 0 to 50 °C: shunt and offset drift | Documented limit |
| T9 Acquisition model | Python model of the ADC and the protocol, RP2040 logic unit-tested on the host (ctest) | E4, E11 |
| T10 Reconstruction | Reconstruction code fed with ngspice waveforms, compared sample by sample with the simulated current | E8 |
| T11 Altium/ngspice consistency | A script compares the Altium BOM export with the netlist values and fails on any mismatch | E13 |

Phase 3 (real board):

| Test | Method |
|---|---|
| T12 | Reference current from a supply and precision resistors, checked against a calibrated bench meter, 5 points per range, 10 repetitions (mean and standard deviation) |
| T13 | Measurement vs simulation, with the differences explained |
| T14 | ESP32 profile (deep sleep → Wi-Fi burst) and energy per cycle |

Every test compares the result with an expected value and fails with `ECHEC <name>: obtenu=<value> attendu=<value>`. Expected values are derived by hand in the test docstrings, and I check each test once with a deliberately wrong expected value to make sure it can fail.

## 6. Manual vs MCP design study (E14)

To keep the comparison fair, everything is fixed before starting:

1. Same inputs for both versions: the schematic validated in ngspice, the BOM and the design rules.
2. A layout quality checklist written in advance: Kelvin connections on every shunt, guard ring around the G1 input, separate analog and digital returns, decoupling next to the pins, switching loop area.
3. Metrics: time spent (timestamped log), ERC and DRC violations at the first check, number of human corrections on the MCP version, checklist score, via count, sense trace length, board area, perceived effort (1 to 5) per session.
4. Known bias: I do the manual version first, so I already know the design when I move to the MCP version. The results will say so.

## 7. Success criteria

| | Criterion | Threshold |
|---|---|---|
| C1 | Simulated accuracy (T1, T7) | E2 met on all 4 ranges, ≥ 95 % of Monte Carlo runs within tolerance |
| C2 | Bandwidth (T2) | ≥ 20 kHz everywhere |
| C3 | Burden (T4, T5) | ≤ 100 mV static, dip ≤ 100 mV during a range change |
| C4 | No gap (T5, T6, T10) | 0 samples without a valid channel, no range chatter |
| C5 | Up-range delay | ≤ 1 µs |
| C6 | CI | All tests pass in GitHub Actions, and the deliberately broken test does fail |
| C7 | BOM | ≤ 50 € per board, dated prices with sources |
| C8 | Real board (phase 3) | Error against the reference meter within E2, 5 points per range |
| C9 | MCP study | Metrics for both versions published, with limits and bias |

If a criterion is missed, the README says so, with the cause and what I would change.
