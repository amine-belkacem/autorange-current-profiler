# J6: firmware core in C, USB frames, host software

J4 wrote the firmware logic in Python, as a reference. J6 ports it to C for the RP2040, defines what goes over USB, and writes the Pi 5 side that reads it. Each step is checked against the one before it.

```
sim/reconstruct.py ──vectors──► firmware/core (C) ──64-byte frames──► host/acp_host (Python)
   reference                     same decisions                      same values, charge, energy
```

## What exists and what does not

| Part | State |
|---|---|
| `firmware/core/acp_core.c`: channel choice, flags, settling, down-range | written, tested on the PC against the Python reference |
| `firmware/core/acp_frame.c`: USB frame packing, energy per packet | written, tested through the host decoder |
| `firmware/core/acp_config.h` | generated from the Python constants (`tools/gen_firmware_config.py`) |
| `host/acp_host`: decoder, lost-packet count, charge/energy, CLI | written, tested on the C frames |
| **RP2040 hardware layer**: ADC driver (SPI via PIO + DMA), latch GPIO, 2 µs CLR pulse, TinyUSB bulk endpoint | **not written**. It depends on the ADC, which is chosen in J7. I would rather write it against a real datasheet than invent a driver now. |

The core is plain C99 with no hardware access, so it runs on the RP2040 and in the tests unchanged. It compiles with `-Wall -Wextra -Werror -pedantic` and gives no warning.

## The port: same decisions, sample by sample

`tools/gen_vectors.py` runs three closed-loop scenarios through the system model (J4) and the Python firmware, and records what the firmware saw and what it decided:

| Vectors | Samples | Content |
|---|---|---|
| `esp.csv` | 4 000 | the ESP32-like wake-up cycle of J4 |
| `gaps.csv` | 160 | 250 mA bursts with 50 µs gaps (must stay in G4) |
| `steps.csv` | 1 500 | down from G4 to 5 mA, 0.5 mA, 20 µA, 3 µA, and back up: every jump |

`firmware/test/replay.c` feeds the same inputs to the C core. **Channel, range, flag and released latches match on all 5 660 samples.** The current matches to a thousandth of an ADC code: 1.25 pA on G1, 12.5 nA on G4, against a G4 noise of 192 µA per sample. A test flips one expected flag in a copy of the vectors and checks that the replay does fail.

Two design points:
- **float32, not fixed point.** The RP2040 has no FPU but fast float routines in ROM. One sample costs a subtraction, a multiply and a few compares, inside the 1 250 cycles a 10 µs sample leaves at 125 MHz. I first planned int64 fixed point. On paper, G4's codes-to-amps factor overflowed 64 bits at the resolution G1 needs, so I never wrote it.
- **The tolerance is in ADC codes, not relative.** On a small reading, (code − offset) is a fraction of a code, and the float32 offset (1599.63, resolution 1.2 × 10⁻⁴ code) dominates. My first relative tolerance flagged a 79 pA difference on a 4.6 µA reading in G4 as an error.

### A bug the port found in the reference

Porting the saturation check, I noticed it compared the code against the INA190's 4.98 V rail. The ADC of the time (generic, 4.096 V full scale) clips first, so the check could never fire. The fix is in `sim/reconstruct.py` (limit = min of both − 50 mV). It changed no J4 result, because the two saturated samples of the cycle were already blanked or bypassed, but it would have bitten later. (With the ADS8586S chosen in J7, ±5 V, the amplifier rail comes first again; the rule takes whichever is lower.)

## The USB frame

64-byte bulk packets of 13 samples (format in `firmware/core/acp_frame.h`): magic, count, sequence number, mean V_DUT, then 4 bytes per sample (int24 current scaled to the channel's full scale, plus range, channel and flag), and the packet energy as a float32. That makes 7 692 packets/s, 3.94 Mbit/s on USB full speed.

**The energy is computed on the device.** The first format sent one V_DUT per packet and let the host multiply. On the J4 cycle that gave **+0.22 %** of energy error. Across a burst edge the DUT voltage moves by 31 mV (250 mA × 0.124 Ω), and samples on one side of the edge were multiplied by the voltage of the other side. As a check: 6 edges × ~13 samples × 250 mA × 10 µs × 31 mV ≈ 3 µJ, against 3.4 µJ measured. The device has V_DUT for every sample, so it now sums I × V × dt itself.

## Host side

```bash
cd host
python -m acp_host summary capture.bin          # duration, flags, lost packets, charge, energy
python -m acp_host plot capture.bin -o out.png
python -m acp_host stream /dev/ttyACM0 --seconds 10 -o capture.bin   # board (J10), needs pyserial
python -m acp_host stream capture.bin --realtime -o copy.bin          # replay a file at 100 kS/s
```

On the C frames of the ESP32-like cycle: 0 lost packets, every sample decoded to its reference value within one LSB of its channel. The **charge is within +0.076 %** of what the DUT drew and the **energy within +0.078 %** of ∫V·I, the same error as the reconstruction (J4), so the frames add nothing to it. A test drops one packet from a file and checks that the decoder counts exactly one loss.

![replay](figures/j6_live_replay.gif)

Everything upstream of the frames in this animation is simulated: the board does not exist yet.

## Reproducing

```bash
python tools/gen_firmware_config.py   # firmware/core/acp_config.h from the Python constants
python tools/gen_vectors.py           # tests/vectors/*.csv from the Python reference (about 15 s)
python -m pytest -v tests/test_j6_firmware.py   # needs gcc (CC, PATH, or ~/w64devkit/bin/gcc.exe)
python analysis/j6_demo_gif.py
```
