"""Benchmark drivers.

* iPFB band benchmarks (dspsr_benchmarker.pm + TestLow/TestBand*.pl
  + DSPSR_Optimal_FFT_iPFB.pl)
* coarse-channel FFT-length sweeps and single runs (DSPSR_Optimal_FFT*.pl,
  DSPSR_Run*.pl, TestMeerkat.pl)
"""

from __future__ import annotations

import csv
import math
import logging
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .bands import Band, Telescope
from .dspsr import BYTES_PER_SAMPLE, BenchPaths, DspsrLog, FeedOptions, Job, min_kernel_length, run_job
from .physics import (
    benchmark_dm,
    block_size_at_least,
    channels_for_subband,
    coherent_dedispersion_limit,
    SubBand,
    layout_subbands,
    use_coherent_dedispersion,
)

log = logging.getLogger(__name__)


@dataclass
class RunOptions:
    """Settings shared by every dspsr invocation."""

    paths: BenchPaths
    gpu: int = 0
    feed: FeedOptions = field(default_factory=FeedOptions)
    data_seconds: int | None = None  # None -> per-mode default
    minram: int | None = None  # MB; None -> per-mode default
    overlap: bool = False  # disable dspsr input buffering
    dspsr: str = "dspsr"
    dry_run: bool = False
    show_log: bool = False

    def run(self, job: Job, default_seconds: int) -> DspsrLog | None:
        return run_job(
            job,
            self.paths,
            feed=self.feed,
            data_seconds=self.data_seconds or default_seconds,
            dspsr=self.dspsr,
            dry_run=self.dry_run,
            show_log=self.show_log,
        )

    def common_args(self, default_minram: int) -> list[str]:
        args = ["-Q", "-cuda", str(self.gpu), "-minram", str(self.minram or default_minram)]
        return args + (["-overlap"] if self.overlap else [])


def num(x: float) -> str:
    """Compact number formatting for file names and headers: 62.0 -> '62'."""
    return f"{x:.6f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- iPFB ----

IPFB_DATA_SECONDS = 60
IPFB_MINRAM = 7000


def nchan_multiple(tel: Telescope, rechan: int, input_format: str) -> int:
    """Channel counts must divide by rechan, and for SKA packets by UDP_NCHAN too."""
    return math.lcm(rechan, tel.udp_nchan) if input_format == "ska" else rechan


def ipfb_job(
    tel: Telescope,
    nchan: int,
    cfreq: float,
    *,
    rechan: int,
    nbin: int,
    dm: float,
    opts: RunOptions,
    ipfb_overlap: int = 32,
    dedispersion: str = "auto",
    pass_dm: bool = True,
    input_format: str = "ska",
    nbit: int | None = None,
    use_weights: bool = False,
) -> Job:
    """dspsr inverting `nchan` PFB channels into nchan/rechan output channels."""
    multiple = nchan_multiple(tel, rechan, input_format)
    if nchan % multiple:
        raise ValueError(f"nchan [{nchan}] must be a multiple of {multiple} (rechan and, for SKA input, UDP_NCHAN)")
    nchan_out = nchan // rechan
    bw = nchan * tel.chan_bw

    # Coherent or incoherent dedispersion, decided as ska-pst's
    # DspsrPipeline::configure_dedispersion does: the limit is evaluated for
    # this sub-band using the sample time of the inverse-filterbank output.
    dm_limit = coherent_dedispersion_limit(tel.tsamp / rechan, cfreq, bw)
    if dedispersion == "auto":
        # with --ephemeris-dm the DM is unknown here; keep the legacy coherent run
        coherent = use_coherent_dedispersion(dm, dm_limit) if pass_dm else True
    else:
        coherent = dedispersion == "coherent"

    if coherent:
        # :D convolves with the dedispersion kernel inside the inverse filterbank
        args = ["-IF", f"{nchan_out}:D:{ipfb_overlap}"]
        if pass_dm:
            # The Perl never passed -D here, so dspsr silently used the DM of
            # pulsar.par (2.64) instead of the computed benchmark DM.
            args += ["-D", str(dm)]
    else:
        # :A defers convolution, and -D 0 disables coherent dedispersion in
        # dspsr (DedispersionPipe), so no dedispersion kernel is built. PST also
        # never removes inter-channel delays, so neither does this benchmark.
        args = ["-IF", f"{nchan_out}:A:{ipfb_overlap}", "-D", "0"]
    args = opts.common_args(IPFB_MINRAM) + args + ["-b", str(nbin), "-no_dyn", "-r"]

    values: dict[str, object] = {
        "TSAMP": tel.tsamp,
        "BW": num(bw),
        "FREQ": num(cfreq),
        "NCHAN": nchan,
        "OS_FACTOR": f"{tel.os_factor.numerator}/{tel.os_factor.denominator}",
        "PFB_NCHAN": nchan,
    }
    stem = f"CFREQ_{num(cfreq)}.BW_{int(bw)}.NCHAN_{nchan}"

    if input_format == "ska":
        nbit = nbit or tel.nbits[0]
        if nbit not in tel.nbits:
            raise ValueError(f"{tel.instrument} supports NBIT {tel.nbits}, not {nbit}")
        # one RESOLUTION is one heap: UDP_NSAMP samples of every channel
        resolution = nchan * BYTES_PER_SAMPLE * (nbit // 8) * tel.udp_nsamp
        bytes_per_second = resolution / (tel.udp_nsamp * tel.tsamp * 1e-6)
        values.update(TELESCOPE=tel.telescope, INSTRUMENT=tel.instrument, NBIT=nbit, UDP_NSAMP=tel.udp_nsamp,
                      UDP_NCHAN=tel.udp_nchan, WT_NSAMP=tel.wt_nsamp, WT_VALID=int(use_weights))
        if not use_weights:
            # dspsr cannot yet process weighted timeseries (e.g. the CUDA inverse
            # filterbank fails copying fscrunched weights): mark the weights
            # invalid so the unpacker ignores them, and run dspsr with -W.
            args.append("-W")
        template, stem = "header.template.ska", f"{stem}.NBIT_{nbit}"
        block_size = 32 * 1024 * 1024  # minimum; the smrb rounds up to whole heaps
    else:
        resolution = nchan * BYTES_PER_SAMPLE * tel.nsamps_res
        bytes_per_second = bw * 1e6 * BYTES_PER_SAMPLE * float(tel.os_factor)
        template = "header.template.ipfb"
        block_size = block_size_at_least(resolution)

    values.update(RESOLUTION=resolution, BYTES_PER_SECOND=num(bytes_per_second))
    return Job(
        template=template,
        header_values=values,
        header_name=f"header.{stem}",
        result_name=f"result.{stem}.NBIN_{nbin}.DM_{num(dm)}.RECHAN_{rechan}.COHERENT_{int(coherent)}",
        block_size=block_size,
        bytes_per_second=bytes_per_second,
        dspsr_args=args,
        input_format=input_format,
        meta={"coherent": coherent, "dm_limit": round(dm_limit, 1)},
    )


@dataclass
class BandRow:
    band: str
    subband: int
    cfreq: float
    bw: float
    dm: float
    nbin: int
    rechan: int
    nchan_in: int
    nchan_out: int
    dm_limit: float | None = None  # PST coherent dedispersion limit for this sub-band
    coherent: bool | None = None
    wall_s: float | None = None
    processing_s: float | None = None
    realtime_fraction: float | None = None
    status: str = ""


def benchmark_band(
    band: Band,
    opts: RunOptions,
    *,
    nbins: list[int] | None = None,
    rechans: list[int] | None = None,
    subbands: list[int] | None = None,
    pass_dm: bool = True,
    ipfb_overlap: int = 32,
    dedispersion: str = "auto",
    input_format: str = "ska",
    nbit: int | None = None,
    use_weights: bool = False,
    whole_band: bool = False,
) -> list[BandRow]:
    """Benchmark each sub-band of a band, or the whole band as one unit.

    With whole_band=True a single run covers the full bandwidth; its row has
    sub-band 0. The DM is the same either way, because it is evaluated at the
    band edge, which the sub-band layout shares with the whole band.
    """
    if whole_band and subbands:
        raise ValueError("choose either whole_band or specific sub-bands, not both")
    tel = band.telescope
    layout = layout_subbands(band.centre_freq, band.total_bw, list(band.subband_bws))
    if whole_band:
        layout = [SubBand(0, layout[0].low, layout[-1].high)]
    for sb in layout:
        log.info("SubBand %d: %s - %s (%s MHz)", sb.index, num(sb.low), num(sb.high), num(sb.bandwidth))

    # One DM per band, evaluated at the edge where scattering is weakest
    ref = layout[-1].high if tel.dm_ref_edge == "top" else layout[0].low
    dm = benchmark_dm(ref, tel.dm_chan_bw)
    log.info("%s: reference frequency %s MHz -> benchmark DM %d", band.name, num(ref), dm)

    rows = []
    for nbin in nbins or band.nbins:
        for rechan in rechans or band.rechans:
            for sb in layout:
                if subbands and sb.index not in subbands:
                    continue
                nchan = channels_for_subband(sb.bandwidth, tel.chan_bw, nchan_multiple(tel, rechan, input_format))
                row = BandRow(band.name, sb.index, sb.centre, sb.bandwidth, dm, nbin, rechan, nchan, nchan // rechan)
                job = ipfb_job(
                    tel, nchan, sb.centre, rechan=rechan, nbin=nbin, dm=dm, opts=opts,
                    ipfb_overlap=ipfb_overlap, dedispersion=dedispersion, pass_dm=pass_dm,
                    input_format=input_format, nbit=nbit,
                    use_weights=use_weights,
                )
                row.dm_limit, row.coherent = job.meta["dm_limit"], job.meta["coherent"]
                res = opts.run(job, IPFB_DATA_SECONDS)
                fill_row(row, res, opts.data_seconds or IPFB_DATA_SECONDS)
                rows.append(row)
                print_row(row, header=len(rows) == 1)
    return rows


def fill_row(row, res: DspsrLog | None, data_seconds: float) -> None:
    if res is None:
        row.status = "dry-run"
    elif res.out_of_memory:
        row.status = "oom"
    elif not res.ok:
        row.status = "failed"
    else:
        row.status = "ok"
        row.wall_s = res.wall_time
        row.processing_s = round(res.processing_time, 4)
        row.realtime_fraction = round(res.realtime_fraction(data_seconds), 4)


# ------------------------------------------------------ coarse channels ----

COARSE_DATA_SECONDS = 10
COARSE_MINRAM = 8000
COARSE_NSAMPS_RES = 1024


def _as_int(value: float, what: str) -> int:
    if value != int(value):
        raise ValueError(f"{what} must be a whole number, got {value}")
    return int(value)


def coarse_job(
    bw: float,
    cfreq: float,
    *,
    nchan_coarse: int,
    nchan_fine: int,
    nbin: int,
    dm: float,
    fft: int,
    opts: RunOptions,
) -> Job:
    """dspsr coherently dedispersing critically sampled coarse channels."""
    bw_coarse = bw / nchan_coarse
    resolution = nchan_coarse * BYTES_PER_SAMPLE * COARSE_NSAMPS_RES
    bytes_per_second = bw * 1e6 * BYTES_PER_SAMPLE
    args = opts.common_args(COARSE_MINRAM) + ["-D", str(dm)]
    if nchan_fine != nchan_coarse:
        args += ["-F", f"{nchan_fine}:D"]
    args += ["-b", str(nbin), "-x", str(fft), "-no_dyn", "-r"]
    stem = f"CFREQ_{num(cfreq)}.BW_{num(bw)}.NCHAN_{nchan_coarse}"
    return Job(
        template="header.template",
        header_values={
            # The Perl left __TSAMP__ unsubstituted in some modes
            "TSAMP": num(1.0 / bw_coarse),
            "BW": num(bw),
            "FREQ": num(cfreq),
            "NCHAN": nchan_coarse,
            "RESOLUTION": resolution,
            "BYTES_PER_SECOND": num(bytes_per_second),
        },
        header_name=f"header.{stem}",
        result_name=f"result.CFREQ_{num(cfreq)}.BW_{num(bw)}.NCHAN_{nchan_fine}.NBIN_{nbin}.DM_{num(dm)}.BWDFFT_{fft}",
        block_size=block_size_at_least(resolution),
        bytes_per_second=bytes_per_second,
        dspsr_args=args,
    )


@dataclass
class FftRow:
    cfreq: float
    bw: float
    dm: float
    nbin: int
    nchan_coarse: int
    nchan_fine: int
    fft: int
    wall_s: float | None = None
    processing_s: float | None = None
    realtime_fraction: float | None = None
    status: str = ""


@dataclass
class SweepResult:
    rows: list[FftRow] = field(default_factory=list)

    @property
    def best(self) -> FftRow | None:
        ok = [r for r in self.rows if r.realtime_fraction is not None]
        return min(ok, key=lambda r: r.realtime_fraction, default=None)


def fft_sweep(
    bw: float,
    cfreq: float,
    opts: RunOptions,
    *,
    dm: float = 2000,
    nbin: int = 1024,
    bw_coarse: float = 10,
    nchan_coarse: int | None = None,
    nchan_fine: int | None = None,
    ffts: list[int] | None = None,
    min_fft: int = 1024,
    max_fft: int = 8 * 1024 * 1024,
) -> SweepResult:
    """Time dspsr at doubling FFT lengths; stop at OOM or max_fft.

    With `ffts` given, run exactly those lengths (the old DSPSR_Run*.pl).
    """
    nchan_coarse = nchan_coarse or _as_int(bw / bw_coarse, "bw / bw_coarse")
    nchan_fine = nchan_fine or nchan_coarse
    if ffts is None:
        # Start at twice dmsmear's minimum kernel (50% -> 25% wrap), at least min_fft
        kernel = min_kernel_length(dm, bw, cfreq, nchan_fine)
        fft = max(min_fft, 2 * kernel)
        log.info("dmsmear minimum kernel %d -> starting FFT length %d", kernel, fft)
        ffts = []
        while fft <= max_fft:
            ffts.append(fft)
            fft *= 2
        if not ffts:
            raise ValueError(f"starting FFT length exceeds --max-fft {max_fft}; increase it or lower the DM")

    out = SweepResult()
    for fft in ffts:
        row = FftRow(cfreq, bw, dm, nbin, nchan_coarse, nchan_fine, fft)
        job = coarse_job(bw, cfreq, nchan_coarse=nchan_coarse, nchan_fine=nchan_fine, nbin=nbin, dm=dm, fft=fft, opts=opts)
        res = opts.run(job, COARSE_DATA_SECONDS)
        fill_row(row, res, opts.data_seconds or COARSE_DATA_SECONDS)
        out.rows.append(row)
        print_row(row, header=len(out.rows) == 1)
        # Longer transforms only need more memory, so stop at the first OOM
        if row.status == "oom":
            break
    return out


# -------------------------------------------------------------- output ----

def print_row(row, header: bool = False, stream=sys.stdout) -> None:
    d = asdict(row)
    if header:
        print("\t".join(k.upper() for k in d), file=stream)
    print("\t".join("" if v is None else (num(v) if isinstance(v, float) else str(v)) for v in d.values()), file=stream, flush=True)


def write_csv(rows: list, path: Path) -> Path:
    if not rows:
        return path
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(rows[0])))
        w.writeheader()
        w.writerows(asdict(r) for r in rows)
    return path


def summary_path(paths: BenchPaths, name: str) -> Path:
    return paths.results / f"summary.{name}.{datetime.now():%Y%m%d-%H%M%S}.csv"
