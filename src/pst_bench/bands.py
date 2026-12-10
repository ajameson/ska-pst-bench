"""Telescope and observing-band definitions (replaces TestLow.pl, TestBand*.pl)."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Telescope:
    """Properties of the critically/over-sampled PFB feeding PST."""

    name: str
    chan_bw: float  # MHz, PFB channel bandwidth
    tsamp: float  # microseconds, PFB output sample time
    os_factor: Fraction  # PFB oversampling ratio
    nsamps_res: int  # samples per channel in one RESOLUTION unit
    # DM selection: the benchmark DM is where scattering equals the sample
    # time of a dm_chan_bw-wide channel, evaluated at the band edge where
    # scattering is weakest (top for Mid, bottom for Low).
    dm_chan_bw: float  # MHz
    dm_ref_edge: str  # "top" or "bottom"
    # SKA CBF/PSR packet format, as read by dspsr's SKAParallelUnpacker
    telescope: str  # TELESCOPE header value
    instrument: str  # INSTRUMENT: selects the unpacker (LowCBF / MidCBF)
    udp_nchan: int  # channels per packet; nchan must be a multiple
    udp_nsamp: int  # samples per packet (one heap)
    wt_nsamp: int  # samples per relative weight
    nbits: tuple[int, ...]  # sample sizes the unpacker supports; first is the default


MID = Telescope("mid", 0.05376, 16.276041667, Fraction(8, 7), 4, 10.0, "top",
                "SKAMid", "MidCBF", 185, 4, 4, (8, 16))
LOW = Telescope("low", 0.003616898148, 207.36, Fraction(4, 3), 32, 0.8, "bottom",
                "SKALow", "LowCBF", 24, 32, 32, (16,))
TELESCOPES = {t.name: t for t in (MID, LOW)}


@dataclass(frozen=True)
class Band:
    name: str
    telescope: Telescope
    centre_freq: float  # MHz
    total_bw: float  # MHz
    subband_bws: tuple[float, ...]  # MHz, must sum to total_bw
    rechans: tuple[int, ...]  # iPFB rechannelisation factors to test
    nbins: tuple[int, ...] = (1024,)


BANDS = {
    b.name: b
    for b in (
        Band("low", LOW, 200, 300, (24, 64, 96, 116), (216,)),
        Band("band1", MID, 700, 700, (100, 150, 200, 250), (5,)),
        Band("band2", MID, 1355, 810, (200, 200, 200, 210), (5,)),
        Band("band3", MID, 2350, 1400, (350, 350, 350, 350), (5,)),
        Band("band4", MID, 3990, 2380, (590, 590, 600, 600), (5,)),
        Band("band5", MID, 5850, 2500, (600, 620, 630, 650), (5,)),
    )
}


@dataclass(frozen=True)
class CoarseSubBand:
    bw: float
    cfreq: float


# MeerKAT-like coarse-channel configuration (replaces TestMeerkat.pl).
MEERKAT_SUBBANDS = (
    CoarseSubBand(250, 932),
    CoarseSubBand(260, 1187),
    CoarseSubBand(270, 1452),
)
