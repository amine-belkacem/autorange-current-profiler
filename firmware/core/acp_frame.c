#include "acp_frame.h"

#include <math.h>
#include <string.h>

static const float k_full_scale[ACP_N_CHANNELS] = ACP_FULL_SCALE_A;

#define INT24_MAX_ 8388607L
#define INT24_MIN_ (-8388608L)
#define VOLTS_PER_VDUT_UNIT 1e-4f
#define SAMPLE_PERIOD_S ((float)ACP_SAMPLE_PERIOD_US * 1e-6f)

static void put_u16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)(v >> 8);
}

size_t acp_frame_pack(uint8_t out[ACP_FRAME_BYTES], const acp_result_t *res, const uint16_t *vdut_codes,
                      unsigned n, uint16_t seq) {
    if (n == 0 || n > ACP_FRAME_RECORDS) {
        return 0;
    }
    memset(out, 0, ACP_FRAME_BYTES);
    out[0] = ACP_FRAME_MAGIC;
    out[1] = (uint8_t)n;
    put_u16(out + 2, seq);

    float vdut_sum = 0.0f;
    float energy_j = 0.0f;
    for (unsigned i = 0; i < n; ++i) {
        const acp_result_t *r = &res[i];
        const float vdut_v = (float)vdut_codes[i] * ACP_VDUT_UNITS_PER_CODE * VOLTS_PER_VDUT_UNIT;
        vdut_sum += vdut_v;
        energy_j += r->current_a * vdut_v * SAMPLE_PERIOD_S;

        const float lsb = k_full_scale[r->channel - 1] / (float)(1L << ACP_CURRENT_BITS);
        long q = lroundf(r->current_a / lsb);
        if (q > INT24_MAX_) q = INT24_MAX_;
        if (q < INT24_MIN_) q = INT24_MIN_;
        uint8_t *p = out + 6 + 4 * i;
        const uint32_t u = (uint32_t)q & 0xFFFFFFu;
        p[0] = (uint8_t)(u & 0xFFu);
        p[1] = (uint8_t)((u >> 8) & 0xFFu);
        p[2] = (uint8_t)((u >> 16) & 0xFFu);
        p[3] = (uint8_t)(((r->range - 1) & 3u) | (((r->channel - 1) & 3u) << 2) | ((r->flag & 3u) << 4));
    }
    put_u16(out + 4, (uint16_t)lroundf(vdut_sum / (float)n / VOLTS_PER_VDUT_UNIT));
    memcpy(out + 58, &energy_j, sizeof energy_j); /* the RP2040 and x86 are both little-endian */
    return ACP_FRAME_BYTES;
}
