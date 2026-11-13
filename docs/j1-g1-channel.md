# J1: the G1 channel (1 kΩ shunt, 0 to 50 µA)

I started with G1 because it is the hardest range: the largest shunt, the smallest signal (1 mV at 1 µA), and the place where leakage and input currents hurt the most. If G1 works, the other ranges are easier versions of the same problem.

All numbers below come from [docs/results/j1_g1.json](results/j1_g1.json), written by `analysis/j1_g1_figures.py`. They are simulation results with TI's typical macro-models: no part tolerances yet, no temperature drift, no MOSFETs or clamps on the shunt. Those come in J2 (switches), J5 (Monte Carlo, temperature).

## Circuit

The DUT current goes through the four shunts in series (in G1 every bypass MOSFET is off). The amplifier reads R1 only, with a gain of 50 and a 0.1 V reference:

```
v(out) = 0.1 V + 50 × 1 kΩ × I = 0.1 V + 50 kΩ × I     (0.1 V to 2.6 V over 0 to 50 µA)
```

Why 0.1 V and not 0 V: with the reference at ground, a zero current pins the output to the bottom rail. The ADC would then read the rail, not the offset, and the offset could not be calibrated. It also turned out to be what the INA333 model needed to converge at all.

Amplifiers run from 5 V. I checked three DUT supplies: 1.8 V, 3.3 V and 3.6 V (the spec range).

## Candidates

| | INA190A2 | 3 × OPA388 in-amp | INA333 |
|---|---|---|---|
| Type | current-sense amplifier, fixed gain 50 | discrete 3-op-amp in-amp, stage 1 gain 10, stage 2 gain 5 | integrated in-amp, gain set by RG |
| −3 dB bandwidth (sim) | **39.0 kHz** (datasheet: 37 kHz) | 709 kHz (hand calculation: 794 kHz) | 10.5 kHz (datasheet scaling: ~7 kHz) |
| Noise at 1 kHz, referred to DUT current (sim) | 72.2 pA/√Hz (datasheet 75 nV/√Hz on 1 kΩ) | 11.6 pA/√Hz (hand: 11.4) | not simulated |
| RMS noise, 1 ms average (sim) | 1.61 nA | 0.26 nA | not simulated |
| CMRR comes from | on-chip trimming (datasheet: 132 dB min) | matching of 4 resistors | on-chip |
| Parts per channel | 1 | 3 op amps + 9 resistors + 2 capacitors | 1 + RG |
| DC sweep in ngspice | works (power-up method, below) | does not converge reliably | converges to wrong solutions |

**INA333: out.** At gain 50 its bandwidth is under the 20 kHz required by E3, both in the datasheet (35 kHz at G = 10, 3.5 kHz at G = 100) and in the model. Its macro-model also lands on a wrong DC solution at 6 currents out of 10, so I only trust the AC run, at 25 µA where I checked that the DC point is correct (1.35063 V for 1.35 V expected).

**Selected for G1: INA190A2.** It meets every J1 requirement with a wide margin, it is a single part, and its CMRR does not depend on resistors I would have to buy at 0.01 %. The discrete in-amp is quieter (6×) and much faster, but the INA190 noise already sits at one sixth of my noise budget, so the extra performance buys nothing for the static spec.

One open point I am carrying to J3: with 39 kHz of bandwidth, the INA190 output needs roughly 0.35 / 39 kHz ≈ 9 µs to follow a current step. E6 asks for an up-range decision in 1 µs, so **the range-switch comparator cannot watch the INA190 output**. It will have to sense the shunt directly. If that turns out to be impractical, the discrete in-amp comes back on the table.

## Results for the INA190A2

![error vs current](figures/j1_g1_error.png)

| Check | Target | Result (worst of 1.8 / 3.3 / 3.6 V) | Test |
|---|---|---|---|
| Error before calibration | (info) | 11.4 nA max (gain −0.022 %, offset ≈ −0.02 mV) | — |
| Error after two-point calibration | ±(1 % + 50 nA) | below 0.2 pA, i.e. the solver's numerical floor | T1 |
| Calibrated gain vs nominal 50 kΩ | ±0.5 % | 49 989.13 Ω (−0.022 %) | T1 |
| Bandwidth | ≥ 20 kHz | 39.0 kHz | T2 |
| RMS noise on a 1 ms average | ≤ 10 nA | 1.61 nA | T3 |
| Burden at 50 µA | ≤ 60 mV (goal), hand value 52.605 mV | 52.597 mV | T4 |

The calibrated error is honestly too good to mean anything. The macro-model is linear, so once gain and offset are removed only numerical residue is left. What this result does show is that nothing non-linear hides in the model across the range and across DUT supplies. The real accuracy question is what happens with tolerances and drift, which is J5's job. The noise result is the one that matters here: 1.61 nA on a 1 ms average, against a 60 nA error budget at 1 µA.

![bode](figures/j1_g1_bode.png)

![noise](figures/j1_g1_noise.png)

The noise curves rise above about 300 kHz because the input-referred noise is the output noise divided by a gain that is already rolling off. That region is above the bandwidth and will be removed by the ADC anti-alias filter anyway.

### Something the datasheet does not say

The model's IN− pin does not draw a constant bias current. It goes from +0.19 nA at 0 mV across the shunt to −7.9 nA at 50 mV, so the current through R1 is 0.016 % lower than the DUT current at full scale. The datasheet only specifies the bias current at V_SENSE = 0. The effect is linear, so it is just a small gain error and the calibration removes it, but it is the kind of thing I want to check on the real board (T12).

## Problems I ran into with the models

This took more time than the circuit itself, and every problem left a trace in the code.

1. **INA190 power-up stall.** The supply and enable supervisor in TI's model is built from `SGN()` steps feeding a diode with an emission coefficient of 0.001. ngspice stalls at t = 6.8 µs, right when the supply crosses 1.7 V, and the DC solver finds a second, wrong state (8 mV out at 10 µA instead of 0.5 V). My circuit ties ENABLE to the supply and never leaves the supply range, so `tools/fetch_models.py` replaces that block's output with "always enabled" and writes the reason into the model file. Gain, bandwidth, noise, offset and CMRR blocks are untouched, and the bandwidth and noise still match the datasheet.

2. **Wrong DC solutions.** Even patched, `op` sometimes converges to a wrong solution (0.0995 V instead of 0.179 V at 1.58 µA). I added a guard: any output more than 50 mV (2 % of full scale) away from the ideal value is rejected as spurious. Then I switched every DC point to a **power-up transient**: both supplies ramp from 0 V in 20 µs, the circuit runs for 2 ms, and the output must not move by more than 10 µV over the last 0.5 ms. The solver only has to follow the circuit in time, like the real chip does. It never landed on a wrong state in my runs.

3. **Do not mix methods.** Where `op` does converge correctly, it still differs from the power-up result by about 0.13 mV at the output (2.6 nA). Mixing the two along a sweep drew a fake 2.6 nA error step. So one method per sweep, calibration points included.

4. **Cross-check.** The slope of the power-up DC points (49 989.13 Ω) and the AC gain at 10 Hz (49 989.1 Ω) come from independent analyses and agree to better than 0.01 %. A test keeps it that way.

5. **Discrete in-amp.** Two OPA388 models coupled through RG would not converge in DC at all until I put 10 pF across each feedback resistor (which I would fit on the board anyway: the pole is at 3.5 MHz). Even then `op` fails at 6 of 105 points and the power-up runs stall. The AC and noise analyses work at the 25 µA bias point (checked), so I compared it on bandwidth and noise only. Since the INA190 already meets the DC requirements, I stopped there rather than fight the solver further.

6. **ngspice silently drops bad lines** (found in J0) and the PSpice INA333 model converges to 23 mV instead of 600 mV where the TINA version of the same model gives the right answer. The fetch script uses the TINA one.

## Reproducing

```bash
python tools/fetch_models.py        # TI models, checked against pinned SHA-256
python -m pytest -v                 # all tests, about 30 s
python analysis/j1_g1_figures.py    # figures and docs/results/j1_g1.json
```

The TI models are "all rights reserved", so they are not in the repository. The fetch script downloads them from ti.com and refuses any file whose hash changed.
