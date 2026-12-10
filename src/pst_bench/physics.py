"""Pure calculations: sub-band layout, benchmark DM and channel counts.

Nothing in this module touches the system, so it is fully unit-tested.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class SubBand:
    index: int  # 1-based, as printed in the results table
    low: float  # MHz
    high: float  # MHz

    @property
    def bandwidth(self) -> float:
        return self.high - self.low

    @property
    def centre(self) -> float:
        return (self.low + self.high) / 2


def layout_subbands(centre_freq: float, total_bw: float, widths: list[float]) -> list[SubBand]:
    """Stack sub-bands of the given widths upwards from the bottom of the band.

    Raises ValueError if the widths do not exactly tile the total bandwidth
    (the Perl version printed a warning and carried on).
    """
    bottom = centre_freq - total_bw / 2
    top = centre_freq + total_bw / 2
    subbands = []
    low = bottom
    for i, bw in enumerate(widths, start=1):
        subbands.append(SubBand(i, low, low + bw))
        low += bw
    if not math.isclose(low, top):
        raise ValueError(
            f"sub-band widths {widths} sum to {sum(widths)} MHz, "
            f"but the total bandwidth is {total_bw} MHz"
        )
    return subbands


def benchmark_dm(ref_freq_mhz: float, chan_bw_mhz: float) -> int:
    """DM at which scatter broadening equals the sampling time of a channel.

    Inverts the Bhat et al. (2004) empirical scattering relation
        log10(tau) = a + 0.154 x + 1.07 x^2 - 3.86 log10(f_GHz),  x = log10(DM)
    for x with tau = 1 / chan_bw, i.e. solves the quadratic
        1.07 x^2 + 0.154 x - (13.46 + 3.86 log10(f) + log10(tau)) = 0.

    The constants (including 0.0247 for the discriminant term, where
    0.154^2 = 0.0237) are kept exactly as in the original Perl so that the
    DMs match previously published results.
    """
    tres = 1.0 / (chan_bw_mhz * 1e6)
    f_ghz = ref_freq_mhz / 1000.0
    disc = 0.0247 + 4.28 * (13.46 + 3.86 * math.log10(f_ghz) + math.log10(tres))
    x = (-0.154 + math.sqrt(disc)) / 2.14
    return math.ceil(10**x)


def channels_for_subband(bw_mhz: float, chan_bw_mhz: float, rechan: int) -> int:
    """Number of PFB channels covering bw, rounded up to a multiple of rechan.

    The Perl used (int(n / rechan) + 1) * rechan, which adds a spurious extra
    group of channels whenever n is already an exact multiple.
    """
    n = int(bw_mhz / chan_bw_mhz)
    return math.ceil(n / rechan) * rechan


def block_size_at_least(resolution: int, minimum: int = 32 * 1024 * 1024) -> int:
    """Smallest resolution * 2^k that is >= minimum (ring buffer block size)."""
    size = resolution
    while size < minimum:
        size *= 2
    return size


# Bounds used by ska::pst::dsp::DspsrPipeline::coherent_dedispersion_limit
_MIN_TSAMP_LOW_US = 2.5
_MIN_TSAMP_MID_US = 0.2
_UPPER_FREQ_LOW_BAND_MHZ = 350.0


def coherent_dedispersion_limit(tsamp_us: float, centre_freq_mhz: float, bw_mhz: float) -> float:
    """Highest DM at which PST performs coherent dedispersion.

    Port of ska::pst::dsp::DspsrPipeline::coherent_dedispersion_limit
    (SKA1-CSP_Mid_PST_REQ-255, SKA1-CSP_Low_PST_REQ-182): the same scattering
    relation as benchmark_dm, evaluated at the bottom of the band being
    processed, with the sampling interval floored at 2.5 us (Low) or 0.2 us
    (Mid). A band whose top edge is above 350 MHz counts as Mid.
    """
    mid = centre_freq_mhz + bw_mhz / 2 > _UPPER_FREQ_LOW_BAND_MHZ
    tsamp_us = max(tsamp_us, _MIN_TSAMP_MID_US if mid else _MIN_TSAMP_LOW_US)
    bottom_ghz = (centre_freq_mhz - bw_mhz / 2) / 1e3
    disc = 0.0247 + 4.28 * (13.46 + 3.86 * math.log10(bottom_ghz) + math.log10(tsamp_us * 1e-6))
    return 10 ** ((-0.154 + math.sqrt(disc)) / 2.14)


def use_coherent_dedispersion(dm: float, limit: float) -> bool:
    """PST dedisperses coherently only for 0 < DM < limit."""
    return 0 < dm < limit
