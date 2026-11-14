"""J7: the 45 mV range-switch threshold built from real parts.

R_OFF from the top of the shunt to the comparator input, and a current
sink (OPA388 + CSD17483F4 + Rs) pulling 0.1 V / Rs through it. See
sim/threshold.py. These runs take about 2 minutes.
"""

import pytest

from sim import threshold as th
from sim.checks import check_close


@pytest.mark.parametrize("v_dut", [1.8, 3.6])
def test_threshold_does_not_depend_on_dut_supply(v_dut):
    # By hand: 47.5 kOhm x 0.1 V / 105 kOhm = 45.238 mV, and 0.1 V / 105 kOhm
    # = 0.9524 uA. A divider to ground would give 24.7 mV at 1.8 V instead.
    s = th.static_threshold(v_dut)
    check_close(f"seuil a V_DUT={v_dut} V (V)", s["offset_v"], 45.238e-3, abs_=0.05e-3)
    check_close(f"courant du puits a V_DUT={v_dut} V (A)", s["sink_a"], 0.9524e-6, rel=1e-3)


@pytest.mark.parametrize("slope", [26e3, None], ids=["ramp_26mV_per_us", "step_1ns"])
def test_real_sink_is_as_fast_as_the_ideal_source(slope):
    # J3 used an ideal 45 mV source. The real network must not add more than
    # 20 ns to the comparator's reaction (E6 leaves 1 us for the whole chain).
    ideal = th.delay(3.3, slope, ideal=True)
    real = th.delay(3.3, slope, ideal=False)
    assert real <= ideal + 20e-9, f"ECHEC delai du seuil reel: obtenu={real:.3g} s attendu <= {ideal + 20e-9:.3g} s"
