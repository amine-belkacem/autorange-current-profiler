# J4: gapless reconstruction

J3 showed the hardware can change range without opening the current path. J4 turns that into a measurement stream: one current value per ADC sample, from the right channel, with an honest flag on each sample. Numbers come from [docs/results/j4_reconstruction.json](results/j4_reconstruction.json), written by `analysis/j4_figures.py`.

Everything here is simulation. The load profile is **synthetic**, shaped like an ESP32 wake-up (deep sleep 10 µA, active 30 mA, three 250 mA radio bursts), with orders of magnitude only. It is not a measurement of an ESP32.

## Three pieces

**1. A linear dynamic model of the INA190.** Fitted on the AC response of TI's full model (identical at V_sense 10 and 25 mV, so the part is linear):

```
H(s) = 49.997 · (1 + s/2π·124.5 kHz) / ((1 + s/2π·37.56 kHz)(1 + s/2π·155.7 kHz))
```

It matches the full model to 0.055 dB and 0.51° up to 300 kHz. In time, on the 300 mA step of J3, it settles in 18.5 µs against 18.0 µs for the full model.

It has one blind spot, and it matters. When a channel's own switch opens, its input sees a 0.6 V spike (J3), twelve times full scale. The full model's input stage saturates: it peaks at 0.34 V out where the linear model predicts 2.37 V, then takes **18.9 µs** to come back inside E2. The linear model cannot know that, so the blanking time comes from the full model, not from H(s).

![channel 1 recovery](figures/j4_channel1_recovery.png)

**2. A fast system model** (`sim/system_model.py`). ngspice needs 20 s for 40 µs of switching, while a wake-up cycle lasts tens of ms. The system model keeps what decides the measurement:
- the shunt string and the DUT capacitor;
- the comparators and latches, with a 50 ns reaction;
- the clamps, as a knee and a resistance;
- the INA190 as H(s) plus 75 nV/√Hz of input noise;
- a 16-bit ADC sampling the four channels at once, at 100 kS/s (since J7 the chosen ADS8586S, ±5 V, 152.6 µV per code; J4 first used a generic 0–4.096 V converter);
- the firmware in the loop.

It also carries the gate charge measured in ngspice. Closing a switch pushes 13.3 nC down the string. Opening one pulls 8 nC from the supply and 4.2 nC from the DUT capacitor. 40 ms of profile run in 9 s.

Checked against the J3 ngspice runs:

| | System model | ngspice |
|---|---|---|
| S1 / S2 / S3 close after the step | 1.785 / 1.840 / 1.895 µs | 1.801 / 1.820 / 1.820 µs |
| DUT after the step (final) | 3.26280 V | 3.26283 V |
| DUT dip | 38.9 mV | 46.4 mV (**−16 %**: the gate charge is lumped into one step) |
| DUT at 70 µs, after the three releases | 3.29887 V | 3.29882 V |
| Voltage across R1 10 µs after the S1 release | 1.071 mV | 1.117 mV |

The dip disagrees by 16 %, which is why E7 stays checked on ngspice (J3). For the rest, the model matches ngspice to 0.1 mV and 4 %.

**3. The firmware logic** (`sim/reconstruct.py`), written as the reference that the RP2040 code (J6) will be tested against, sample by sample. For each sample it picks the finest channel that is in the path, not saturated, and settled since the last event that disturbed it (25 µs blanking). It then gives the sample one of three flags:

| Flag | Meaning |
|---|---|
| OK | the chosen channel is settled and the current is within its range |
| SETTLING | after an up-range, no channel has settled yet; the value is best effort |
| RANGING | the current is below the active range and a finer range is coming, or a coarser channel stands in while the new one is blanked: right on average, noisy |

## Results on the wake-up cycle

![profile](figures/j4_profile.png)

- **No gap.** 4 000 samples, 4 000 values.
- **3 SETTLING samples**, all at the wake-up, the only up-range. Down-ranges produce none: the coarser channel stays valid while the new one recovers.
- **26 RANGING samples** (260 µs) on the way back to sleep.
- **Range sequence:** G1 → G4 at 20.02 ms (hardware), G4 throughout the bursts, then G4 → G3 → G1 at 25.11 and 25.21 ms. No chatter.
- **E2 on 1 ms averages of the OK samples: the worst window uses 12 % of the limit** (11.1 % with the generic ADC of J4, 11.5 % with the ADS8586S of J7). Individual samples miss it 65 times out of 3 971, all of them in G4 at 30 mA, where one sample has 192 µA of noise against a 300 µA tolerance. E2 is written for 1 ms averages for exactly this reason.
- **Charge over the 40 ms cycle: +0.076 %** (480.71 µC measured, 480.35 µC drawn by the DUT).

![range changes](figures/j4_range_changes.png)

### What I changed in the firmware because of these runs

The first version went down one range at a time, waiting 100 µs at each step. On the 30 mA → 10 µA drop that meant 360 µs of measuring 10 µA with the 0.1 Ω channel (192 µA of noise per sample), all flagged OK. One 1 ms window came out at 108 µA of error against a 0.49 µA limit. Two changes fixed it:

1. **Jump several ranges at once.** After the 100 µs hold, the firmware goes straight to the lowest range that the averaged reading allows, with a 3σ noise margin for the channel it is reading.
2. **Flag those samples RANGING**, including the ones taken from a coarser channel during the 25 µs blanking.

The 100 µs hold stays. A test runs 250 mA bursts with 50 µs gaps at 30 µA, and the instrument correctly stays in G4 through them.

### Where the charge error comes from (partly open)

![charge error](figures/j4_charge_error.png)

The cumulative error builds up at the two edges where the range changes: +81 nC at the wake-up and +267 nC at the return to sleep. The bursts inside G4 cancel out (what the channel loses on a rising edge it gets back on the falling one). I have not yet separated the share of amplifier lag from the share of gate charge. A reconstruction that inverts the known H(s) around range changes is the obvious next step to try. At +0.076 %, it is 13 times under the 1 % that E2 allows.

### The RC limit, now on a real cycle

J3 pointed out that in G1 the DUT capacitor and the 1 kΩ shunt form a 10.5 ms RC. On this cycle it is plain to see. After the return to sleep, the current through the shunts drops to 0.9 µA while the DUT still draws 10 µA. It reaches **50 % of the DUT current after 6.6 ms** and is still at 7.7 µA (77 %) at 40 ms. The reconstruction is right about the current that flows through the instrument. It is the DUT capacitor that feeds most of the DUT for tens of ms.

For energy per cycle this is harmless: the charge comes back. For the shape of the current in the ms after a sleep transition, it is not, whatever the electronics. The only real fix is a regulated source that cancels the burden voltage (the "source mode" noted in J3).

## Simplifications to keep in mind

- The latch is behavioural, the clamp is parametric, and the 45 mV threshold is ideal (J3 open points).
- The ADC is ideal apart from quantisation: no INL or offset, and no anti-alias filter beyond the INA190 itself. The real part is chosen in J7.
- The INA190 is typical: tolerances and drift are J5.
- The firmware is Python here. J6 ports it to the RP2040 and tests it against this reference.

## Reproducing

```bash
python -m pytest -v tests/test_j4_reconstruction.py   # about 4 min (several ngspice runs)
python analysis/j4_figures.py                          # about 2 min
```
