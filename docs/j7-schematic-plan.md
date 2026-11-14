# Schematic plan (for the Altium capture)

This is the plan I follow when drawing the schematic in Altium Designer. Every value comes from a simulated or calculated result elsewhere in this repository, and each section says where.

## Sheets

| # | Sheet | Content |
|---|---|---|
| 1 | `Top` | hierarchy, 40-pin header, DUT terminals, USB |
| 2 | `Shunts` | R1..R4, S1..S3 (CSD13306W), D1..D3 (BAS416), Kelvin sense pairs |
| 3 | `Sense` | 4 × INA190A2, REF distribution |
| 4 | `RangeSwitch` | 3 × (threshold sink, TLV3501, SN74LVC1G74, UCC27511) |
| 5 | `ADC` | ADS8586S, V_DUT buffer, temperature sensor, 2.5 V → 0.1 V REF |
| 6 | `MCU` | RP2040, crystal, flash, USB, SWD, GPIO map |
| 7 | `Power` | boost, 5 V analog, 9 V gate, 3.3 V digital, decoupling |

## Nets and values

**Shunt string** (`Shunts`, J2):
- `VBUS_IN` → R1 1 kΩ 0.1 % 25 ppm → `N1` → R2 50 Ω 0.1 % 25 ppm → `N2` → R3 2 Ω 0.5 % 50 ppm → `N3` → R4 0.1 Ω 0.5 % 50 ppm → `DUT_OUT`.
- Sk: drain on the upper node, source on the lower node, gate `GATE_k`. Dk: anode on the upper node, cathode on the lower node.
- Every shunt gets **two sense nets** (`Rk_SENSE_P`, `Rk_SENSE_N`) taken at its pads (Kelvin): they feed the INA190 and the comparator. The power path never shares copper with them.

**Sense** (`Sense`, J1): INA190A2 k: IN+ = `Rk_SENSE_P`, IN− = `Rk_SENSE_N`, REF = `REF_0V1`, ENABLE = 5 V, OUT → `CH_k` (ADC input).

**Range switch** (`RangeSwitch`, J3 and J7), for k = 1..3:
- R_OFF 47.5 kΩ 0.1 % from `Rk_SENSE_P` to `THR_k`. Sink: CSD17483F4 drain on `THR_k`, source on `SINK_k`, Rs 105 kΩ 0.1 % from `SINK_k` to GND. One OPA4388 section: IN+ = `REF_0V1`, IN− = `SINK_k`, output through 1 kΩ to the gate.
- TLV3501: IN+ = `Rk_SENSE_N`, IN− = `THR_k` (swapped, so the output is low above the threshold), SHDN = GND, output `TRIP_k_N`.
- SN74LVC1G74: PRE = `TRIP_k_N`, CLR = `CLR_k_N` (RP2040), D = GND, CLK = GND, Q = `LATCH_k` (driver and RP2040 GPIO).
- UCC27511: IN+ = `LATCH_k`, IN− = GND, VDD = 9 V, OUTH and OUTL through 2 Ω each to `GATE_k`.

**ADC** (`ADC`, J7): ADS8586S, ±5 V range. CH1..CH4 = `CH_1..CH_4`, CH5 = V_DUT through an OPA4388 buffer (input on `DUT_OUT` sense), CH6 = TMP235. REFIO 2.5 V → 24 kΩ / 1 kΩ (0.1 %, matched network) → OPA388 buffer → `REF_0V1`.

**MCU** (`MCU`, J6): SPI to the ADS8586S (SCLK, SDO, CS) plus CONVST and BUSY; 3 inputs `LATCH_1..3`; 3 outputs `CLR_1_N..CLR_3_N`; USB; SWD header.

## Rules to apply while drawing

1. Kelvin sense on every shunt; never route a sense net through a power pad.
2. No copper pour or other net between `R1_SENSE_P/N`: they carry 1 mV at 1 µA. A guard ring around them, tied to `REF_0V1` or to the mid potential, is part of the layout checklist (J8).
3. Decoupling: 100 nF + 1 µF on every IC supply pin, as close as possible.
4. The gate drive loop (UCC27511 → gate → source → driver ground) kept short: J3 found 40 nC of gate charge moving through the string at every range change.
5. Test points: every `CH_k`, `REF_0V1`, `THR_k`, `GATE_k`, `LATCH_k`, the three rails.
6. The ngspice netlists and the Altium BOM must agree: `tools/check_bom.py` (to be written once the first BOM export exists) compares them.
