# J5: tolerances, temperature and cross-range calibration

J1 to J4 used typical models, where every amplifier has exactly its typical gain and every shunt its nominal value. J5 asks the question that matters for a real board: with parts drawn from their production spread, calibrated once at 27 °C and then used anywhere between 0 and 50 °C, does E2 still hold?

Numbers come from [docs/results/j5_montecarlo.json](results/j5_montecarlo.json), written by `analysis/j5_figures.py`. Simulation only.

## What varies, and the assumptions behind it

| Part | Varies | Source / assumption |
|---|---|---|
| R1 1 kΩ, R2 50 Ω | ±0.1 %, ±25 ppm/°C, uniform | my BOM choice: thin film (J7) |
| R3 2 Ω, R4 0.1 Ω | ±0.5 %, ±50 ppm/°C, uniform | my BOM choice: metal-strip current sense (J7) |
| INA190A2 ×4 | offset ±15 µV, drift ±80 nV/°C, gain ±0.3 %, gain drift ±7 ppm/°C, nonlinearity ±0.01 % of full scale, input bias 0.5 nA typ / 3 nA max | SBOS863D maxima, **taken as 3σ of a Gaussian** |
| Clamp diodes ×3 | I_S log-normal around 3 pA, ×3 per σ | BAV199-class typical value, spread assumed |
| REF (0.1 V) and ADC reference | ±20 ppm/°C, uniform | **assumption** that the J7 parts have to meet |
| MOSFETs and diode temperature behaviour | from their SPICE models | CSD13306W (TI), clamp diode model |

Two of these deserve a warning. "Datasheet max = 3σ" is a convention, not something TI promises, and the reference drift is a requirement I am setting for parts I have not picked yet.

**How it runs.** Each instrument is a seed. The shunt network, with the real MOSFET model and the drawn clamps and shunts, goes through an ngspice DC sweep per range and per temperature. The INA190 and ADC errors are then applied to the shunt voltages, since both are linear (J2). Each range is calibrated with two points at 27 °C (10 % and 80 % of its full scale) and checked over its whole span at 0, 27 and 50 °C. One instrument takes 1.1 s.

## Results: 200 instruments

![yield](figures/j5_yield.png)

| | Instruments within E2 | Worst error / limit | Median | 95th percentile |
|---|---|---|---|---|
| No calibration, 27 °C | 96 % (192/200) | 1.47 | 0.53 | 0.99 |
| Calibrated at 27 °C, used 0–50 °C | **100 % (200/200)** | **0.32** | 0.15 | 0.25 |
| Cross-range calibration, used 0–50 °C | **100 % (200/200)** | 0.34 | 0.14 | 0.24 |

**E10 asked for at least 95 %.** With 200 out of 200 passing, the one-sided 95 % lower bound on the yield is 0.05^(1/200) = 98.5 %. Without calibration, gain error and shunt tolerance already use half the limit on a typical unit, and 4 % of units fail. So calibration is not optional, but once it is done there is a margin of 3 on the worst unit.

## Where the budget goes

![budget](figures/j5_budget.png)

One group of parameters varies at a time, with 50 runs each and the same seeds. Every bar has a hand bound, and a test checks the simulation against it. The worst case is 27 °C away from the calibration: 0 °C is further from 27 °C than 50 °C is. My first version of these bounds used 23 °C, and the shunt test caught it.

| Group | Worst | Hand bound |
|---|---|---|
| REF and ADC reference drift | 0.167 | REF: 0.1 V × 20 ppm × 27 = 54 µV out, i.e. 0.54 µA on G3 at 0.7 mA, 0.077 of the limit. The ADC moves that same offset again (0.077) and adds 5.4 × 10⁻⁴ of the reading (0.054). Total ≤ 0.21 |
| Shunt TCR | 0.133 | 50 ppm × 27 °C = 0.135 % of the reading, i.e. 0.135 of the 1 % limit |
| INA190 offset drift | 0.130 | 80 nV/°C × 27 = 2.16 µV, over 2 Ω = 1.08 µA, against 7.05 µA: ≤ 0.153 |
| INA190 nonlinearity | 0.048 | not removed by a 2-point calibration, small |
| INA190 gain + drift | 0.018 | 7 ppm × 27 = 0.019 % of the reading |
| Clamp leakage + input bias | 0.010 | the J2 budget holds with real spreads |

So the three things to watch on the BOM are the **voltage references** (the largest share, and an assumption today), the **TCR of the two low-value shunts**, and the **INA190 offset drift**. The worst place is always the bottom of G3 (0.7 mA on 2 Ω), where 1 µV at the input is already 0.5 µA. The leakage that worried me in J2 ends up as the smallest contributor, as long as the clamp is a low-leakage silicon diode.

## Cross-range calibration

The four channels see the same string current at the same time. A channel that is already calibrated can therefore calibrate the next coarser one with no range change at all:
1. read both channels at a current the finer one measures well (80 % of its full scale);
2. take one reading at zero current for the offsets;
3. average the coarser channel for 1 s, since it sits at 3 to 4 % of its own range there.

**Only G1 then needs external references: two currents, plus an open-circuit reading.** The direct method needs eight. On the same 200 instruments the result is the same: 100 % yield, worst 0.34 against 0.32, median 0.14 against 0.15. That will make the bench calibration of J10 much simpler.

## Not covered yet

- The INA190 input bias current and the input equivalent from J2 do not drift with temperature in this model. The bias current stays tiny in the budget, but it is not modelled at 50 °C.
- Noise is not in the Monte Carlo: E2 is defined on 1 ms averages, where J1 found 1.6 nA rms on G1, small next to everything above.
- Self-heating of R4 at 500 mA (25 mW) and thermal gradients across the board are not modelled. That waits for the layout (J8).
- Calibration itself is perfect here: the reference currents are exact. J10 will use a real meter with its own uncertainty.

## Reproducing

```bash
python -m pytest -v tests/test_j5_montecarlo.py    # about 2 min, 100 instruments
python analysis/j5_figures.py                       # about 4.5 min, 200 instruments
```
