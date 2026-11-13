"""Decoder for the USB stream (format in firmware/core/acp_frame.h)."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import BinaryIO, Iterator

import numpy as np

FRAME_BYTES = 64
MAGIC = 0xA5
MAX_RECORDS = 13
CURRENT_BITS = 22
FULL_SCALE_A = (50e-6, 1e-3, 25e-3, 0.5)  # G1..G4, as in the firmware config
SAMPLE_PERIOD_S = 10e-6
FLAGS = ("OK", "SETTLING", "RANGING")


class FrameError(ValueError):
    """A packet that cannot be a frame (bad magic, bad record count)."""


@dataclass(frozen=True)
class Frame:
    seq: int
    vdut_v: float  # mean over the packet, for display
    energy_j: float  # sum of I x V_DUT x dt, computed on the device
    current_a: np.ndarray
    range: np.ndarray
    channel: np.ndarray
    flag: np.ndarray


def decode(packet: bytes) -> Frame:
    if len(packet) != FRAME_BYTES:
        raise FrameError(f"packet of {len(packet)} bytes, expected {FRAME_BYTES}")
    if packet[0] != MAGIC:
        raise FrameError(f"bad magic 0x{packet[0]:02x}")
    n = packet[1]
    if not 1 <= n <= MAX_RECORDS:
        raise FrameError(f"bad record count {n}")
    seq, vdut = struct.unpack_from("<HH", packet, 2)
    (energy,) = struct.unpack_from("<f", packet, 58)
    raw = np.frombuffer(packet, dtype=np.uint8, count=4 * n, offset=6).reshape(n, 4).astype(np.int64)
    q = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
    q = np.where(q & 0x800000, q - (1 << 24), q)  # sign-extend int24
    meta = raw[:, 3]
    rng = (meta & 3) + 1
    ch = ((meta >> 2) & 3) + 1
    flag = (meta >> 4) & 3
    lsb = np.array(FULL_SCALE_A)[ch - 1] / (1 << CURRENT_BITS)
    return Frame(seq=seq, vdut_v=vdut * 1e-4, energy_j=float(energy), current_a=q * lsb, range=rng,
                 channel=ch, flag=flag)


def read_frames(stream: BinaryIO) -> Iterator[Frame]:
    while True:
        packet = stream.read(FRAME_BYTES)
        if not packet:
            return
        if len(packet) < FRAME_BYTES:
            raise FrameError(f"truncated packet ({len(packet)} bytes) at end of stream")
        yield decode(packet)


@dataclass
class Stream:
    """A decoded recording, one entry per sample."""

    t_s: np.ndarray
    current_a: np.ndarray
    vdut_v: np.ndarray
    range: np.ndarray
    channel: np.ndarray
    flag: np.ndarray
    lost_packets: int
    energy_j: float


def collect(frames) -> Stream:
    cur, vd, rg, ch, fl = [], [], [], [], []
    lost, prev = 0, None
    energy = 0.0
    for f in frames:
        if prev is not None:
            lost += (f.seq - prev - 1) % 65536  # sequence wraps at 2^16
        prev = f.seq
        energy += f.energy_j
        n = len(f.current_a)
        cur.append(f.current_a)
        vd.append(np.full(n, f.vdut_v))
        rg.append(f.range)
        ch.append(f.channel)
        fl.append(f.flag)
    if not cur:
        raise FrameError("no frames")
    current = np.concatenate(cur)
    return Stream(
        t_s=np.arange(len(current)) * SAMPLE_PERIOD_S,
        current_a=current, vdut_v=np.concatenate(vd), range=np.concatenate(rg),
        channel=np.concatenate(ch), flag=np.concatenate(fl), lost_packets=lost, energy_j=energy,
    )
