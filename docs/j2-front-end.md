# J2: the four ranges, with switches and clamps (static)

J1 validated one channel. J2 puts the whole string together: four shunts in series, the three MOSFETs that bypass them, the clamp diodes, and four INA190A2. Everything here is static (each range state held, ideal gate drive). Switching transients are J3.

Numbers come from [docs/results/j2_front_end.json](results/j2_front_end.json), written by `analysis/j2_figures.py`. Typical models, no tolerances, 3.3 V DUT supply unless stated.

## Parts added in J2

**Bypass switch: TI CSD13306W.** 12 V N-MOSFET in a 1.0 × 1.5 mm package, 8.8 mΩ typical at VGS = 4.5 V, VGS max ±10 V. I drive the gates from an absolute 10 V rail, so VGS is 10 − V_DUT = 6.4 to 8.2 V over the 1.8 to 3.6 V DUT range. That is why I did not take the CSD13202Q2 (9.3 mΩ max but VGS limited to 8 V, exceeded at 1.8 V). In ngspice the model gives 8.61 mΩ at 4.5 V, and 17 to 280 pA of off-state leakage at 50 mV between 27 and 50 °C.

**Clamp diode: a parameter for now.** I could not get a vendor model for low-leakage diodes (Nexperia and Diodes Inc refuse automated downloads). Instead of guessing one, I swept the diode saturation current IS to find how much leakage G1 can take. The actual part, with its real model, comes in J3, where the clamp's dynamic behaviour matters.

## How it is simulated (and the detour it took)

The first attempt put four full INA190 macro-models on the shunt string and ran a power-up transient for each point, as in J1. It failed on most points (`timestep too small` in the amplifiers' CMRR block), whatever the solver options: Gear integration, tighter tolerances, staggered supplies. `.options rshunt=1e12` helped for a while.

On the way it produced a convincing fake: the off MOSFETs seemed to leak 5.1 nA, enough to shift G1 by 20 % of its error floor. It was not leakage. TI's model has an internal node between two back-to-back gate protection diodes (about 1 nF). Started at 0 V by the power-up run, it charges through a nearly-off diode, so its current only decays as C·V_T/t, still about 13 nA after 2 ms. In a real board that happens once at power-up and is gone within seconds. An isolated MOSFET in a DC run leaks a few pA.

What got me out was a measurement on the amplifier itself. Seen from its inputs, the INA190 model is exactly linear (fit residual 6 × 10⁻²² A over V_sense 0.5 to 60 mV and V_cm 1.8 to 3.6 V):

```
I(IN+) = 0.1546 nA + 161.2 nA/V × V_sense + 11.8 pA/V × V_cm
I(IN−) = 0.1568 nA − 161.3 nA/V × V_sense + 10.8 pA/V × V_cm      (the V_sense terms are a 6.20 MΩ resistor)
v(out) = 0.0999508 V + 49.99719 × V_sense + 7.9 µV/V × V_cm        (fit residual 4.8 nV)
```

So the problem splits in two. The network (shunts, MOSFETs, clamps, and each amplifier as its input equivalent) is solved with a plain operating point, which converges every time and takes 0.07 s. Each channel output is then the transfer function applied to its shunt voltage. Two checks keep this honest:

- Without switches and clamps the network is the J1 circuit. By hand, 6.20 MΩ in parallel with 1 kΩ is 999.839 Ω, times 49.99719 gives 49 989.13 Ω, which is the slope J1 measured with the full model. The decomposition gives 49 989.125 Ω.
- At the six points where the four-full-model transient did converge, the decomposition lands within 2 µV of it at the output (0.03 nA in G2, 0.1 µV in G4). A test pins those six points.

## Results

### Accuracy per range

Each range is used from 70 % of the range below (where the firmware will switch down) to its own full scale, and calibrated with two points at 10 % and 80 % of full scale.

| Range | Span | Worst error before calibration | After calibration | Calibrated transimpedance |
|---|---|---|---|---|
| G1 | 1 µA – 50 µA | 1.8 % of the E2 limit | solver residue | 49 989.08 Ω (nominal 50 000) |
| G2 | 35 µA – 1 mA | 2.6 % | solver residue | 2 499.84 Ω (2 500) |
| G3 | 0.7 mA – 25 mA | 3.8 % | solver residue | 99.994 Ω (100) |
| G4 | 17.5 mA – 500 mA | 3.2 % | solver residue | 4.9997 Ω (5) |

![uncalibrated error per range](figures/j2_error_ranges.png)

As in J1, the calibrated error means little on its own: with typical models everything is linear, so two points remove it. The uncalibrated error is more telling. It stays under 4 % of the limit in every range, so even a rough calibration has a lot of room. The real test of the calibration is tolerances and drift (J5).

### Burden voltage

![burden](figures/j2_burden.png)

The DUT loses at most **61.95 mV, at 500 mA**. That meets E5 (≤ 100 mV) but **misses my 60 mV goal by 2 mV**. By hand: 0.5 A × (0.1 Ω + 3 × 8.0 mΩ) = 62 mV, so 24 mV of it is the three MOSFETs in series. Options if it matters later: a lower-Ron switch for S3 (it carries the most current for the longest), or R4 at 0.08 Ω (40 mV full scale, at the cost of resolution in G4). I am leaving it as it is for now and noting it.

Every other range peaks between 52.1 and 52.9 mV at its full scale, as designed (50 mV across its own shunt, plus what is downstream).

### Clamp leakage budget

![clamp budget](figures/j2_clamp_budget.png)

This is the main result of J2. The clamp diode across R1 is forward-biased by up to 50 mV in normal operation, so it steals I_S·(e^(V/V_T) − 1) from the shunt. That is non-linear in the current, so calibration only partly removes it. Worse, I_S roughly doubles every 7 °C, and the calibration is done at one temperature.

| Clamp I_S at 27 °C | Worst G1 error / E2 limit, used at 27 °C | Used at 50 °C, calibrated at 27 °C |
|---|---|---|
| 3 pA (low-leakage class, e.g. BAV199: "typ. 3 pA") | 0.01 % | 0.12 % |
| 0.3 nA | 0.12 % | 7.4 % |
| 1 nA (small-signal class) | 0.38 % | 23 % |
| 10 nA | 3.7 % | 221 %, out of spec |
| 1 µA (Schottky class) | 312 %, out of spec | 5 015 % |

My rule: the clamp may use at most 10 % of the error budget anywhere on G1, at 50 °C, after a 27 °C calibration. That gives **I_S ≤ 0.3 nA**. A Schottky clamp is out by a factor of 30 even at room temperature, which settles the doubt I had in the specification. A low-leakage silicon diode has a margin of about 100.

The floor of the 50 °C curve (0.07 % of the limit) is the MOSFET's own leakage growing with temperature. The INA190 input equivalent was fitted at 27 °C only, so its drift is not in this figure yet (J5).

## What moved to later milestones

- **Cross-range calibration** (using the overlap between two ranges to transfer a calibration) only makes sense once gain and offset errors exist, so it goes to J5 with the Monte Carlo run.
- **The real clamp part and its model** go to J3, with the transient that decides how fast it has to be.
- **For J3**, the same decomposition idea applies to transients: the INA190 output is linear, so it can be modelled by its measured transfer function and bandwidth, and the switching network can be simulated without four macro-models fighting each other.

## Reproducing

```bash
python tools/fetch_models.py     # adds the CSD13306W model (PSpice syntax converted for ngspice)
python -m pytest -v tests/test_j2_front_end.py
python analysis/j2_figures.py    # about 90 s
```
