/* Replays a vector file through the C core and compares every decision with
 * the Python reference that wrote it (tools/gen_vectors.py).
 *
 *   replay vectors.csv [frames.bin]
 *
 * Channel, range, flag and released latches must match exactly. The current
 * must match within float32 rounding, expressed in ADC codes: a thousandth
 * of a code of the channel used (1.25 pA on G1, 12.5 nA on G4), plus 1e-6
 * relative. A tolerance relative to the reading alone is wrong for small
 * readings, where (code - offset) is a fraction of a code and the float32
 * offset (1599.63, resolution 1.2e-4 code) dominates. With a second
 * argument, the results are also packed into USB frames (acp_frame.c) and
 * written there, for the host decoder test.
 *
 * Exit code 0 when everything matches, 1 on the first ECHEC lines (up to 20
 * are printed), 2 on a usage or file error.
 */
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "acp_core.h"
#include "acp_frame.h"

#define MAX_REPORTS 20
#define REL_TOL 1e-6
#define ABS_TOL_CODES 1e-3

static const float k_amps_per_code[ACP_N_CHANNELS] = ACP_AMPS_PER_CODE;

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s vectors.csv [frames.bin]\n", argv[0]);
        return 2;
    }
    FILE *in = fopen(argv[1], "r");
    if (!in) {
        fprintf(stderr, "cannot open %s\n", argv[1]);
        return 2;
    }
    FILE *frames = NULL;
    if (argc > 2) {
        frames = fopen(argv[2], "wb");
        if (!frames) {
            fprintf(stderr, "cannot open %s\n", argv[2]);
            fclose(in);
            return 2;
        }
    }

    acp_state_t st;
    acp_init(&st);
    acp_result_t batch[ACP_FRAME_RECORDS];
    int16_t batch_vdut[ACP_FRAME_RECORDS];
    unsigned in_batch = 0;
    uint16_t seq = 0;
    uint8_t packet[ACP_FRAME_BYTES];

    char line[512];
    long n = 0, failures = 0;
    double worst_rel = 0.0;
    while (fgets(line, sizeof line, in)) {
        if (line[0] == '#' || line[0] == '\n') continue;
        uint64_t t_us;
        int c[4], vdut;
        unsigned latches, channel, range, flag, clear;
        double current;
        int got = sscanf(line, "%" SCNu64 ",%d,%d,%d,%d,%u,%d,%lf,%u,%u,%u,%u", &t_us, &c[0], &c[1], &c[2],
                         &c[3], &latches, &vdut, &current, &channel, &range, &flag, &clear);
        if (got != 12) {
            fprintf(stderr, "bad line %ld in %s\n", n + 1, argv[1]);
            fclose(in);
            if (frames) fclose(frames);
            return 2;
        }
        acp_sample_t s = {t_us, {(int16_t)c[0], (int16_t)c[1], (int16_t)c[2], (int16_t)c[3]}, (uint8_t)latches};
        acp_result_t r = acp_step(&st, &s);

        const double diff = fabs((double)r.current_a - current);
        const unsigned ch = (r.channel >= 1 && r.channel <= ACP_N_CHANNELS) ? r.channel : 1;
        const double tol = REL_TOL * fabs(current) + ABS_TOL_CODES * (double)k_amps_per_code[ch - 1];
        if (fabs(current) > 1e-9 && diff / fabs(current) > worst_rel) worst_rel = diff / fabs(current);
        if (r.channel != channel || r.range != range || r.flag != flag || r.clear_mask != clear || diff > tol) {
            if (failures < MAX_REPORTS) {
                printf("ECHEC t=%" PRIu64 " us: obtenu channel=%u range=%u flag=%u clear=%u current=%.9e "
                       "attendu channel=%u range=%u flag=%u clear=%u current=%.9e\n",
                       t_us, r.channel, r.range, r.flag, r.clear_mask, (double)r.current_a, channel, range, flag,
                       clear, current);
            }
            ++failures;
        }
        if (frames) {
            batch_vdut[in_batch] = (int16_t)vdut;
            batch[in_batch++] = r;
            if (in_batch == ACP_FRAME_RECORDS) {
                acp_frame_pack(packet, batch, batch_vdut, in_batch, seq++);
                fwrite(packet, 1, sizeof packet, frames);
                in_batch = 0;
            }
        }
        ++n;
    }
    if (frames) {
        if (in_batch) { /* last, partial packet */
            acp_frame_pack(packet, batch, batch_vdut, in_batch, seq++);
            fwrite(packet, 1, sizeof packet, frames);
        }
        fclose(frames);
    }
    fclose(in);
    if (n == 0) {
        printf("ECHEC: no samples in %s\n", argv[1]);
        return 1;
    }
    printf("%s: %ld samples, %ld mismatches, worst current difference %.2e relative\n", argv[1], n, failures,
           worst_rel);
    return failures ? 1 : 0;
}
