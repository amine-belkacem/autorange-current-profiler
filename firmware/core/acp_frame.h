/* USB stream format, one 64-byte bulk packet per 13 samples.
 *
 *   byte 0       magic 0xA5
 *   byte 1       number of records (1..13)
 *   bytes 2-3    sequence number, uint16 little-endian (wraps; gaps = lost packets)
 *   bytes 4-5    mean V_DUT over the packet, uint16 LE, 0.1 mV units (for display)
 *   bytes 6-57   records, 4 bytes each:
 *                  bytes 0-2  current, int24 LE, in units of FS(channel) / 2^22
 *                  byte 3     bits 0-1 range-1, bits 2-3 channel-1, bits 4-5 flag
 *   bytes 58-61  energy of the packet, float32 LE, joules: sum of I x V_DUT x dt
 *                computed sample by sample on the device
 *   bytes 62-63  zero
 *
 * Why the energy is computed on the device: the first version sent one V_DUT
 * per packet and the host multiplied every sample by it. Across a burst edge
 * the DUT voltage moves by 31 mV (250 mA x 0.124 Ohm), and that skewed the
 * energy by +0.22 % on the J4 cycle. The device has V_DUT for every sample.
 *
 * The current LSB follows the channel the value came from: 11.9 pA on G1,
 * 0.119 uA on G4, both far below that channel's noise, with +/-2 x full
 * scale of headroom. 13 samples per packet at 100 kS/s is 7692 packets/s,
 * 3.94 Mbit/s on a USB 2.0 full-speed bulk endpoint.
 */
#ifndef ACP_FRAME_H
#define ACP_FRAME_H

#include <stddef.h>
#include <stdint.h>

#include "acp_core.h"

#define ACP_FRAME_BYTES 64u
#define ACP_FRAME_MAGIC 0xA5u
#define ACP_FRAME_RECORDS 13u
#define ACP_CURRENT_BITS 22 /* FS = 2^22 LSB, int24 range = +/- 2 FS */

/* Packs n (1..13) results with the V_DUT ADC code of each sample.
 * Returns ACP_FRAME_BYTES, or 0 if n is out of range. */
size_t acp_frame_pack(uint8_t out[ACP_FRAME_BYTES], const acp_result_t *res, const uint16_t *vdut_codes,
                      unsigned n, uint16_t seq);

#endif
