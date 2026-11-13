# J3: automatic range switching, in transient

This is the milestone the whole project hangs on: changing range without losing the measurement. Numbers come from [docs/results/j3_switching.json](results/j3_switching.json), written by `analysis/j3_figures.py`. Simulation only, typical models, 3.3 V DUT supply, 10 µF on the DUT.

## The switching chain

For each bypassed shunt (R1 1 kΩ, R2 50 Ω, R3 2 Ω):

```
shunt voltage > 45 mV ──► TLV3501 comparator ──► latch (SET) ──► UCC27511 driver ──► CSD13306W gate
                                                    ▲
                                    RP2040 CLR (down-range only)
```

- **Up-range is pure hardware.** No firmware in the loop, as J1 already showed it had to be: the INA190 output takes about 9 µs to follow a step, so the comparator watches the shunt directly.
- **The latch is required.** Once the MOSFET shorts its shunt, the comparator only sees I·Ron and lets go. Without a latch the loop oscillates.
- **Down-range belongs to the firmware.** It clears the latch when the next channel up reads below 70 % of the lower range.

Parts:

| Part | Role | Model | Check against the datasheet |
|---|---|---|---|
| TLV3501 | comparator, input range beyond V+ | TI | 5.8 ns at 20 mV overdrive (datasheet 4.5 typ, 6.4 max) |
| UCC27511 | gate driver from a 10 V rail | TI (unencrypted SLUM488) | 12.2 ns delay (13 typ), 8.6 ns gate rise into the real CSD13306W (8 typ on 1.8 nF) |
| CSD13306W | bypass switch | TI, from J2 | |
| latch | 74LVC1G74-class flip-flop | behavioural, about 3 ns | none yet |
| clamp diode | low-leakage silicon | parametric: I_S 3 pA, TT 0.8 µs, CJO 2 pF | none, still no vendor model I can download |
| threshold | 45 mV below the top of each shunt | ideal floating source | **open**: how to build it is a J7 question |

## T5: up-range, 10 µA → 300 mA in 1 µs, starting in G1

![up-range](figures/j3_uprange.png)

| | S1 (1 kΩ) | S2 (50 Ω) | S3 (2 Ω) |
|---|---|---|---|
| Threshold crossed (after the start of the step) | 1.71 µs | 1.80 µs | 1.80 µs |
| Threshold → gate above 5 V | 90 ns | 20 ns | 20 ns |
| Peak shunt voltage | 98 mV | 539 mV (clamp) | 608 mV (clamp) |
| Peak clamp current | 1.9 mA | 108 mA | 201 mA |

**E6 (≤ 1 µs) is met with a margin of 11 to 50.** S1 is the slowest because the voltage across R1 rises slowly, so its comparator gets little overdrive. All three latches end up set and the full 300 mA ends up in R4.

**Why nothing happens for 1.7 µs.** The 10 µF on the DUT feeds the step first. R1 only sees 45 mV once the DUT supply has dropped by 45 mV × 1052/1000 ≈ 47 mV. After that the cascade is fast.

### DUT supply dip (E7)

![dip](figures/j3_dut_dip.png)

The DUT goes from 3.2895 V to 3.2431 V, a **46.4 mV dip**, against 100 mV allowed. The mechanism above gives a simple rule: the dip is set by the threshold (≈ 47 mV) plus whatever the DUT capacitor loses during the 20 to 90 ns reaction, **not by the size of the step**. With a much smaller DUT capacitor, the reaction time would count for more. I tried 1 µF and 0.1 µF, but those runs did not converge (see below), so that case is still unverified.

### Is there a gap? Channel 4 through the full INA190 model

R4 is never bypassed, so the current never stops flowing through a measured shunt. That is the structural argument. To check it is not just an argument, I fed the R4 voltage of this run to one full INA190 macro-model (one amplifier alone converges, as in J1):

![channel 4](figures/j3_channel4.png)

- The output never clips: 1.60 V at most, on a 5 V supply.
- The reading is back inside E2 (1 % + 50 nA) **18.0 µs** after the R4 current passes 50 mA. A single pole at 39 kHz has τ = 4.08 µs and reaches 1 % in τ·ln(100) = 18.8 µs. So what limits the reading is the amplifier's bandwidth, the same as for any 39 kHz instrument on a 300 mA edge, and not the range change. J4 will flag those samples as settling instead of pretending they are accurate.

### Gate charge injection

When the gates charge, that charge comes back through the sources. During about 40 ns, R4 carries up to 2.9 A that the DUT supply did not deliver (the supply even sinks current for a moment). The net charge is **40 nC per up-range**: 0.013 % of a 1 ms burst at 300 mA, and it ends up in the DUT capacitor, so over a long window it cancels out. The same effect at the other polarity puts about −650 mV across R1 and R2 for a few ns. The MOSFET body diodes clamp it. The INA190 allows ±42 V between its inputs (SBOS863D, absolute maximum ratings), so this is harmless (checked in J5).

## T6: down-range, and why the CLR pulse has a minimum length

Scenario: back to 30 µA after the burst, then the firmware releases S3, S2, S1 one after the other.

![release](figures/j3_release.png)

Opening a switch also injects gate charge, the other way round:

| Release | Shunt voltage above 45 mV | Comparator high |
|---|---|---|
| S3 (2 Ω) | never (43 mV peak) | never |
| S2 (50 Ω) | 75 to 105 ns after CLR | 80 to 110 ns |
| S1 (1 kΩ) | 75 to **550 ns** after CLR, 613 mV peak | 80 to **565 ns** |

The comparator fires on a switch that is being opened. If CLR is released before that spike is over, the latch sets again and the switch closes by itself. With a 0.3 µs CLR, S1 does exactly that, and its re-closing transient then sets S2 as well: a cascade. With 2 µs, nothing happens.

**Rule for the firmware (J6): CLR held for at least 2 µs**, which is 3.5 times the longest spike. A test keeps both cases, so a change that breaks the rule shows up.

### A limit of any shunt meter, not of this design

After the release to G1 at 30 µA, the voltage across R1 only reaches 1.1 mV in 10 µs instead of 30 mV. The DUT capacitor and the shunt string form an RC: 1052 Ω × 10 µF = 10.5 ms. Until it discharges, the capacitor, not the supply, feeds the DUT. **In G1, the instrument sees the DUT's internal current low-pass filtered at about 15 Hz**, whatever the electronics. Energy over long windows is still right, since the charge comes back, but fast µA-level detail is smoothed. Commercial profilers get around it with a regulated source that compensates the burden voltage. I am noting it as a future improvement (a "source mode") rather than pretending the front end solves it.

## Simulation notes

Each of these took real time, and each is now in the code with a comment:

- **Latch start-up.** A latch is bistable, so the DC solution started all three set. The RP2040 holds CLR at boot, so the simulation does too (2 µs).
- **Convergence.** The transient needs `gmin = 1e-9` (1 nS across junctions: 0.7 nA at 0.7 V, negligible next to mA-to-A currents, and not used in the static J1/J2 work), 100 ns edges on CLR, and an internal step of at most 1 ns. With 5 ns it stalls a few µs after a range change, in the MOSFET gate protection diode or the threshold source. Results are interpolated on a 1 to 5 ns grid (`.options interp`) to keep files small.
- **Not converging yet: DUT capacitors of 1 µF and 0.1 µF.** The worst-case dip for a small DUT capacitor is therefore still open.

## Open points

- The threshold source: an ideal 45 mV is easy in simulation. On the board it has to stay 45 mV below a node that moves between 1.8 and 3.6 V (J7).
- The clamp diode: a real part and its model, now with a known dynamic job (up to 0.2 A for a few ns).
- ~~INA190 absolute maximum differential input against the −650 mV injection spikes.~~ Closed in J5: the datasheet (SBOS863D) allows ±42 V differential.
- The small-DUT-capacitor case.

## Reproducing

```bash
python tools/fetch_models.py      # adds TLV3501 and UCC27511
python -m pytest -v tests/test_j3_switching.py     # about 2.5 min
python analysis/j3_figures.py     # about 2.5 min
```
