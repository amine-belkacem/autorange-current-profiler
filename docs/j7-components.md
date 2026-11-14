# J7: closing the open choices before the schematic

Before the schematic is drawn, every part left open by J1 to J6 gets a name, a reason, and where possible a simulation. Parts marked *to verify* are chosen from product pages or datasheet summaries. Their full datasheets have to be read before the schematic is frozen.

## ADC: TI ADS8586S

| Candidate | Verdict |
|---|---|
| **ADS8586S** | **chosen**: 6 channels sampled at the same instant, 16 bit, 250 kS/s per channel, SPI, 2.3 to 5.25 V logic (3.3 V from the RP2040), 5 V analog, internal 2.5 V reference, gain drift 6 ppm/°C max |
| ADS8588S | same family, 8 channels at 200 kS/s; 6 are enough |
| ADS9324 | 16 channels at 1 MS/s, 200 mW, 1.8 V logic that would need level shifting: oversized |
| ADS8688 | ideal unipolar range, but **multiplexed**: the channels would not be sampled at the same instant, which breaks the reconstruction (J1, J4) |
| ADS131M06 | 32 kS/s, E4 asks for 100 |
| Analog Devices AD7606C / AD7380 | product pages unreachable from my tools; not compared |

Consequences:
- **Bipolar ±5 V input only.** Our signals are 0.1 to 2.7 V, so a quarter of the codes are used: 152.6 µV per code instead of the 62.5 µV of the generic converter used in J4 to J6. That is 3 nA per code on G1, against 19 nA of noise per sample. The system model, the firmware config and the vectors were regenerated with the ADS8586S. On the J4 cycle the worst 1 ms window goes from 11.1 % to 11.5 % of the E2 limit, and the charge error stays at +0.076 %.
- **6 channels = 4 currents + V_DUT + 1 spare**, kept for a temperature sensor (TMP235, *to verify*).
- **Its inputs are 1 MΩ.** Wired straight to the DUT node, the V_DUT channel would draw 3.3 µA *below the shunts*, which G1 would count as DUT current. That is three times the 1 µA bottom of the range. V_DUT therefore goes through an OPA388 buffer (30 pA input bias).
- **Ratiometric REF.** The 0.1 V on the INA190 REF pins and the current-sink set points is made from the ADC's own 2.5 V reference: a 25:1 divider, then an OPA388 buffer. When the ADC reference drifts, the offset it measures drifts the same way. References were the largest share of the J5 error budget, so the reference spec moves from an assumption ("≤ 20 ppm/°C") to a design property.

## The 45 mV threshold (open since J3)

```
top of shunt --47.5 kΩ--+-- comparator          comparator other input = bottom of shunt
                        |
                     CSD17483F4 (drain)
                        |--- OPA388 IN-          OPA388 IN+ = 0.1 V (REF)
                      105 kΩ
                        |
                       GND
```

The op amp holds 0.1 V across 105 kΩ, so 0.952 µA flows through 47.5 kΩ: 45.24 mV below the top of the shunt, whatever the DUT supply. A plain divider to ground would scale with the DUT supply (24.7 mV at 1.8 V). That would put the up-range point below the 70 % down-range point and make the ranges chatter.

Simulated with the TI models (TLV3501, OPA388, CSD17483F4), `sim/threshold.py`, `tests/test_j7_threshold.py`:

| | 1.8 V | 3.3 V | 3.6 V |
|---|---|---|---|
| Threshold (by hand 45.238 mV) | 45.236 mV | 45.236 mV | 45.236 mV |
| Reaction, 26 mV/µs ramp (ideal source / real circuit) | 78.8 / 73.2 ns | 78.8 / 70.6 ns | 78.8 / 83.8 ns |
| Reaction, 1 ns step | 5.5 / 5.5 ns | 5.5 / 5.5 ns | 5.5 / 5.5 ns |

Things the simulation taught me:
- My first run said the real circuit was 414 ns slower. It had simply not settled: the MOSFET model has a 10 nF gate network that takes about 150 µs to charge through the 1 kΩ gate resistor after power-up.
- The run needed `save` (keeping every internal node over 500 µs asked for 1.4 GB) and a ramped power-up with `uic`, because the plain operating point does not converge with these three macro-models together.

The price: the sinks of S2 and S3 draw 0.95 µA each below R1. G1 sees that 1.9 µA as a constant offset. It is removed by the zero-current calibration, and drifts by about 1 nA over 0–50 °C (25 ppm/°C on Rs).

One quad OPA4388 covers the three sinks and the V_DUT buffer; a single OPA388 buffers REF.

## Other parts

| Function | Part | Reason | Status |
|---|---|---|---|
| Clamp diode (×3) | Nexperia **BAS416** (SOD323) | leakage "typ. 3 pA" against a 0.3 nA budget (J2); 500 mA repetitive peak against 201 mA in J3 | max leakage *to verify* in the datasheet |
| Latch (×3) | **SN74LVC1G74** D flip-flop, PRE/CLR | the comparator (inputs swapped, so active low) drives PRE; the RP2040 drives CLR (≥ 2 µs, J3); Q goes to the driver and back to a GPIO. Runs at 3.3 V; inputs are 5 V tolerant | delay model *to verify* (J3 assumed ~3 ns) |
| Comparator (×3) | TLV3501 | J3 | done |
| Gate driver (×3) | UCC27511 | J3 | done |
| Bypass MOSFET (×3) | CSD13306W | J2 | done |
| Current-sense amp (×4) | INA190A2 | J1 | done |
| Gate rail | **9 V**, not 10 V | the CSD13306W's VGS is ±10 V max; with no DUT supply connected the source sits at 0 V, so a 10 V rail would put it at its limit. 9 V gives 5.4 to 7.2 V of VGS over 1.8–3.6 V, still above the 4.5 V Ron spec | J3 sims used 10 V: *recheck the up-range delay at 9 V* |
| Power | Pi 5 V → boost to ~12 V (TPS61040 class) → low-noise LDOs: 5.0 V analog (ADS8586S, INA190, op amps, comparators) and 9 V gate (UCC27511); 3.3 V digital LDO | the ADS8586S needs 4.75–5.25 V analog, which the Pi's 5 V cannot guarantee after a filter | all *to verify* |
| Controller | RP2040 + 12 MHz crystal + QSPI flash, USB to the Pi | J6 | standard RP2040 design |

## Open after J7

- The full datasheets of every *to verify* part, before the schematic is frozen.
- A rerun of the J3 up-range with a 9 V gate rail and the real latch.
- The firmware's hardware layer (J6) can now be written against the ADS8586S serial interface.
