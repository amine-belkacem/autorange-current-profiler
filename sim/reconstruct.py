"""Firmware logic, reference implementation in Python (J4).

Runs once per ADC sample (every 10 us). It does two things:

1. Reconstruction: pick, for this sample, the finest channel whose shunt is
   in the path, whose amplifier is not saturated and which has settled
   since the last event that disturbed it. Each sample gets a flag:
     OK        the chosen channel is settled and the current is in its range;
     SETTLING  no channel has settled yet after an up-range (best effort);
     RANGING   the current is below the active range and a finer range is
               on its way: the value is right on average but noisy.
2. Down-range: up-range is hardware; going down is decided here. When the
   current has stayed below 70 % of the next range down for 100 us, the
   firmware jumps straight to the lowest range that the averaged reading
   allows, with a 3-sigma noise margin, and clears those latches with a
   2 us CLR pulse (J3 rule). Going one range at a time cost 360 us of
   noisy samples on a 30 mA -> 10 uA drop; jumping cuts it to ~200 us.

This file is the specification of the RP2040 code in J6, which will be
tested against it sample by sample.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from sim import ina190_dynamic as dyn
from sim.front_end import FULL_SCALE_A, INA190_TRANSFER, R_SHUNTS_OHM
from sim.system_model import ADC_CODE_MAX, ADC_LSB_V, ADC_RATE_HZ, NOISE_V_PER_RTHZ, Sample, code_to_volts

SETTLE_S = 25e-6  # J3/J4: 18.5 us after an up-range, 18.9 us after a release
DOWN_FRACTION = 0.7
DOWN_HOLD_S = 100e-6
NOISE_MARGIN_SIGMA = 3.0
# Not trusted within 50 mV of whichever clips first. With the generic
# 4.096 V converter of J4-J6 the ADC clipped first, and the first version,
# comparing against the amplifier rail, could never flag a saturated channel
# (found while porting this file to C in J6). With the ADS8586S (+/-5 V, J7)
# the INA190 rail (4.98 V) comes first again.
SATURATED_V = min(dyn.OUT_MAX_V, ADC_CODE_MAX * ADC_LSB_V) - 0.05
OK, SETTLING, RANGING = "OK", "SETTLING", "RANGING"


def _noise_bandwidth_hz() -> float:
    """Equivalent noise bandwidth of the INA190 response, numerically."""
    f = np.logspace(0, 8, 20001)
    s = 2j * np.pi * f
    w1, w2, wz = (2 * np.pi * x for x in (dyn.F_POLE1_HZ, dyn.F_POLE2_HZ, dyn.F_ZERO_HZ))
    h = (1 + s / wz) / ((1 + s / w1) * (1 + s / w2))
    return float(np.trapezoid(np.abs(h) ** 2, f))


NOISE_BW_HZ = _noise_bandwidth_hz()


def sample_noise_a(channel: int) -> float:
    """RMS noise of one sample of a channel, referred to the DUT current."""
    return NOISE_V_PER_RTHZ * math.sqrt(NOISE_BW_HZ) / R_SHUNTS_OHM[channel - 1]


def channel_current(channel: int, code: int, v_cm: float = 3.3) -> float:
    v = code_to_volts(code)
    offset = INA190_TRANSFER["offset_v"] + INA190_TRANSFER["cm_v_per_v"] * v_cm
    return (v - offset) / (dyn.GAIN * R_SHUNTS_OHM[channel - 1])


def active_range(latches: tuple[bool, ...]) -> int:
    """Finest shunt in the path: 1 + number of consecutive closed switches from S1."""
    r = 1
    for closed in latches:
        if not closed:
            break
        r += 1
    return r


@dataclass
class Firmware:
    last_event: dict[int, float] = field(default_factory=lambda: {k: -1.0 for k in range(1, 5)})
    prev_latches: tuple[bool, ...] | None = None
    below: list[float] = field(default_factory=list)  # readings since the current went below

    def __call__(self, s: Sample) -> dict:
        r = active_range(s.latches)
        if self.prev_latches is not None and s.latches != self.prev_latches:
            r_prev = active_range(self.prev_latches)
            if r > r_prev:
                # up-range: every channel still in the path saw the step
                for k in range(r, 5):
                    self.last_event[k] = s.t
            else:
                # down-range: only the channels that came back were overdriven
                for k in range(r, r_prev):
                    self.last_event[k] = s.t
            self.below.clear()
        self.prev_latches = s.latches

        chosen, flag = None, SETTLING
        for k in range(r, 5):
            if code_to_volts(s.codes[k - 1]) >= SATURATED_V:
                continue
            if s.t - self.last_event[k] < SETTLE_S:
                continue
            chosen, flag = k, OK
            break
        if chosen is None:
            chosen = r  # best effort, flagged
        current = channel_current(chosen, s.codes[chosen - 1])
        if flag == OK and chosen > r:
            # A coarser channel stands in while the active one is blanked
            # after a release: right on average, far noisier (sigma 9.6 uA
            # on G3). Not a measurement at the active range's resolution yet.
            flag = RANGING

        clear = ()
        if r > 1 and flag == OK and current < DOWN_FRACTION * FULL_SCALE_A[r - 2]:
            flag = RANGING
            self.below.append(current)
            if len(self.below) * (1 / ADC_RATE_HZ) >= DOWN_HOLD_S:
                mean = float(np.mean(self.below))
                margin = NOISE_MARGIN_SIGMA * sample_noise_a(chosen) / math.sqrt(len(self.below))
                target = r - 1
                while target > 1 and mean + margin < DOWN_FRACTION * FULL_SCALE_A[target - 2]:
                    target -= 1
                clear = tuple(range(target, r))  # open S(target)..S(r-1)
                self.below.clear()
        elif flag == OK:
            self.below.clear()
        return {"t": s.t, "current": current, "channel": chosen, "flag": flag, "range": r, "clear": clear}
