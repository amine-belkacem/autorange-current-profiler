/* Port of sim/reconstruct.py. Keep the two in step: same order of tests,
 * same comparisons, so the decisions match sample for sample.
 *
 * Arithmetic is single-precision float: the RP2040 has no FPU but fast
 * float routines in ROM, and one sample costs a subtraction, a multiply and
 * a few compares, well inside the 1250 cycles a 10 us sample leaves at
 * 125 MHz. Float32 keeps 7 digits, far below the channel noise.
 */
#include "acp_core.h"

#include <math.h>

static const float k_offset_codes[ACP_N_CHANNELS] = ACP_OFFSET_CODES;
static const float k_amps_per_code[ACP_N_CHANNELS] = ACP_AMPS_PER_CODE;
static const float k_full_scale[ACP_N_CHANNELS] = ACP_FULL_SCALE_A;
static const float k_noise_margin[ACP_N_CHANNELS] = ACP_NOISE_MARGIN_A;

/* "No event yet": far enough in the past that every channel is settled. */
#define NEVER_US (-1000000000LL)

void acp_init(acp_state_t *st) {
    for (int k = 0; k < ACP_N_CHANNELS; ++k) {
        st->last_event_us[k] = NEVER_US;
    }
    st->prev_latches = 0;
    st->has_prev = 0;
    st->n_below = 0;
    st->sum_below = 0.0f;
}

int acp_active_range(uint8_t latches) {
    /* 1 + number of consecutive closed switches starting from S1 */
    int r = 1;
    for (int k = 0; k < ACP_N_CHANNELS - 1; ++k) {
        if (!(latches & (1u << k))) {
            break;
        }
        ++r;
    }
    return r;
}

float acp_channel_current(int channel, uint16_t code) {
    return ((float)code - k_offset_codes[channel - 1]) * k_amps_per_code[channel - 1];
}

static void clear_below(acp_state_t *st) {
    st->n_below = 0;
    st->sum_below = 0.0f;
}

acp_result_t acp_step(acp_state_t *st, const acp_sample_t *s) {
    const int64_t t = (int64_t)s->t_us;
    const int r = acp_active_range(s->latches);

    if (st->has_prev && s->latches != st->prev_latches) {
        const int r_prev = acp_active_range(st->prev_latches);
        if (r > r_prev) {
            /* up-range: every channel still in the path saw the step */
            for (int k = r; k <= ACP_N_CHANNELS; ++k) st->last_event_us[k - 1] = t;
        } else {
            /* down-range: only the channels that came back were overdriven */
            for (int k = r; k < r_prev; ++k) st->last_event_us[k - 1] = t;
        }
        clear_below(st);
    }
    st->prev_latches = s->latches;
    st->has_prev = 1;

    int chosen = 0;
    uint8_t flag = ACP_SETTLING;
    for (int k = r; k <= ACP_N_CHANNELS; ++k) {
        if (s->code[k - 1] >= ACP_SAT_CODE) continue;
        if (t - st->last_event_us[k - 1] < (int64_t)ACP_SETTLE_US) continue;
        chosen = k;
        flag = ACP_OK;
        break;
    }
    if (chosen == 0) chosen = r; /* best effort, flagged */
    const float current = acp_channel_current(chosen, s->code[chosen - 1]);
    if (flag == ACP_OK && chosen > r) flag = ACP_RANGING;

    uint8_t clear = 0;
    if (r > 1 && flag == ACP_OK && current < ACP_DOWN_FRACTION * k_full_scale[r - 2]) {
        flag = ACP_RANGING;
        st->sum_below += current;
        st->n_below += 1;
        if (st->n_below * ACP_SAMPLE_PERIOD_US >= ACP_DOWN_HOLD_US) {
            const float mean = st->sum_below / (float)st->n_below;
            const float margin = k_noise_margin[chosen - 1] / sqrtf((float)st->n_below);
            int target = r - 1;
            while (target > 1 && mean + margin < ACP_DOWN_FRACTION * k_full_scale[target - 2]) {
                --target;
            }
            for (int k = target; k < r; ++k) clear |= (uint8_t)(1u << (k - 1)); /* open S(target)..S(r-1) */
            clear_below(st);
        }
    } else if (flag == ACP_OK) {
        clear_below(st);
    }

    acp_result_t res = {current, (uint8_t)chosen, (uint8_t)r, flag, clear};
    return res;
}
