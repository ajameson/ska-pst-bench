"""Command-line entry point: `pst-bench <command> ...`."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import parse_results
from .gpu import dir_label, gpu_model
from .bands import BANDS, MEERKAT_SUBBANDS, TELESCOPES
from .dada import require_tools
from .dspsr import BenchPaths, FeedOptions
from .feeds import SKA_TOOLS, find_tool
from .sweeps import (
    IPFB_DATA_SECONDS,
    BandRow,
    RunOptions,
    fill_row,
    benchmark_band,
    fft_sweep,
    ipfb_job,
    print_row,
    summary_path,
    write_csv,
)

log = logging.getLogger("pst_bench")


def _default_bench_dir() -> Path:
    """The checkout this package lives in (src/pst_bench/cli.py -> repo root)."""
    return Path(__file__).resolve().parents[2]


def _ints(text: str) -> list[int]:
    return [int(x) for x in text.split(",") if x]


def _common(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("run options")
    g.add_argument("--bench-dir", type=Path, default=_default_bench_dir(),
                   help="directory holding headers/, results/, pulsar.par, polyco.dat [default: repo root]")
    g.add_argument("--gpu", type=int, default=0, help="CUDA device [default 0]")
    g.add_argument("--gpu-name",
                   help="name of the results/ subdirectory [default: the --gpu model from nvidia-smi, e.g. L40]")
    g.add_argument("--key", help="DADA key of the (data) ring buffer [default aaaa, or a000 for --format ska]")
    g.add_argument("--numa-node", type=int, help="allocate the ring buffer on this NUMA node")
    g.add_argument("--data-seconds", type=int, help="seconds of data to stream [default 60 iPFB, 10 coarse]")
    g.add_argument("--minram", type=int, help="dspsr -minram in MB [default 7000 iPFB, 8000 coarse]")
    g.add_argument("--overlap", action="store_true", help="pass -overlap (disable dspsr input buffering)")
    g.add_argument("--dspsr", default="dspsr", help="dspsr executable [default: from PATH]")
    g.add_argument("--dry-run", action="store_true", help="print the commands without running anything")
    g.add_argument("--show-log", action="store_true", help="echo dspsr output after each run")
    g.add_argument("--csv", type=Path, help="also write the table here [default: results/<gpu>/summary.*.csv]")
    g.add_argument("-v", "--verbose", action="count", default=0)


def _results_subdir(a: argparse.Namespace) -> str:
    """results/ subdirectory for this run: --gpu-name, else the GPU model."""
    if a.gpu_name:
        return dir_label(a.gpu_name)
    model = gpu_model(a.gpu)
    if model is None:
        if a.dry_run:
            return "unknown-gpu"
        raise SystemExit(f"pst-bench: cannot read the model of GPU {a.gpu} from nvidia-smi; "
                         "name the results directory with --gpu-name")
    log.info("GPU %d is %s; results go in results/%s", a.gpu, model, dir_label(model))
    return dir_label(model)


def _opts(a: argparse.Namespace) -> RunOptions:
    paths = BenchPaths(a.bench_dir.resolve(), _results_subdir(a))
    paths.check()
    fmt = getattr(a, "format", "dada")
    tools_dir = getattr(a, "tools_dir", None)
    if not a.dry_run:
        if fmt == "ska":
            require_tools(a.dspsr)
            for tool in SKA_TOOLS:
                find_tool(tool, tools_dir)
        else:
            require_tools(a.dspsr, "dada_db", "dada_junkdb", "dmsmear", "ipcs")
    feed = FeedOptions(key=a.key, weights_key=getattr(a, "weights_key", "a010"), numa_node=a.numa_node,
                       tools_dir=tools_dir, realtime_factor=getattr(a, "realtime_factor", 0))
    return RunOptions(paths, a.gpu, feed, a.data_seconds, a.minram, a.overlap, a.dspsr, a.dry_run, a.show_log)


def _save(rows, a, opts: RunOptions, name: str) -> None:
    if rows and not a.dry_run:
        out = write_csv(rows, a.csv or summary_path(opts.paths, name))
        log.info("summary written to %s", out)


def cmd_band(a) -> int:
    opts = _opts(a)
    names = list(BANDS) if a.bands == ["all"] else a.bands
    rows = []
    for name in names:
        rows += benchmark_band(
            BANDS[name], opts, nbins=a.nbin, rechans=a.rechan, subbands=a.subband,
            pass_dm=not a.ephemeris_dm, ipfb_overlap=a.ipfb_overlap, dedispersion=a.dedispersion,
            input_format=a.format, nbit=a.nbit,
            use_weights=a.use_weights, whole_band=a.whole_band,
        )
    suffix = ".whole" if a.whole_band else ""
    _save(rows, a, opts, "-".join(names) + suffix)
    return 0 if all(r.status in ("ok", "dry-run") for r in rows) else 1


def cmd_ipfb(a) -> int:
    opts = _opts(a)
    tel = TELESCOPES[a.cfg]
    job = ipfb_job(tel, a.nchan, a.cfreq, rechan=a.rechan, nbin=a.nbin, dm=a.dm, opts=opts,
                   ipfb_overlap=a.ipfb_overlap, dedispersion=a.dedispersion, pass_dm=not a.ephemeris_dm,
                   input_format=a.format, nbit=a.nbit,
                   use_weights=a.use_weights)
    row = BandRow(a.cfg, 0, a.cfreq, a.nchan * tel.chan_bw, a.dm, a.nbin, a.rechan, a.nchan, a.nchan // a.rechan,
                  job.meta["dm_limit"], job.meta["coherent"])
    fill_row(row, opts.run(job, IPFB_DATA_SECONDS), opts.data_seconds or IPFB_DATA_SECONDS)
    print_row(row, header=True)
    return 0 if row.status in ("ok", "dry-run") else 1


def cmd_fft(a) -> int:
    opts = _opts(a)
    res = fft_sweep(
        a.bw, a.cfreq, opts, dm=a.dm, nbin=a.nbin, bw_coarse=a.bw_coarse,
        nchan_coarse=1 if a.baseband else a.nchan_coarse, nchan_fine=a.nchan_fine,
        ffts=a.fft, min_fft=a.min_fft, max_fft=a.max_fft,
    )
    _save(res.rows, a, opts, f"fft.CFREQ_{a.cfreq:g}.BW_{a.bw:g}")
    if best := res.best:
        print(f"best: fft={best.fft} realtime_fraction={best.realtime_fraction}")
    return 0 if best or a.dry_run else 1


def cmd_meerkat(a) -> int:
    opts = _opts(a)
    rows = []
    for nbin in a.nbin:
        for chanisation in a.channelisation:
            for sb in MEERKAT_SUBBANDS:
                nchan_coarse = int(sb.bw / 10)
                res = fft_sweep(sb.bw, sb.cfreq, opts, dm=a.dm, nbin=nbin,
                                nchan_coarse=nchan_coarse, nchan_fine=nchan_coarse * chanisation)
                rows += res.rows
    _save(rows, a, opts, "meerkat")
    return 0


def cmd_parse(a) -> int:
    rows = parse_results.summarise(a.directory, a.data_seconds, a.include_failed)
    if a.output:
        with a.output.open("w", newline="") as fh:
            parse_results.write(rows, fh)
    else:
        parse_results.write(rows)
    return 0


def cmd_plot(a) -> int:
    from .plots import make_plots  # matplotlib is optional; only import it for this command

    for path in make_plots(a.directory, a.output or a.directory / "plots", a.gpu):
        print(path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pst-bench", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("band", help="iPFB benchmark of whole observing bands (was TestLow/TestBand*.pl)")
    b.add_argument("bands", nargs="+", choices=[*BANDS, "all"])
    b.add_argument("--nbin", type=_ints, help="comma-separated phase-bin counts [band default]")
    b.add_argument("--rechan", type=_ints, help="comma-separated rechannelisation factors [band default]")
    scope = b.add_mutually_exclusive_group()
    scope.add_argument("--subband", type=_ints, help="only run these 1-based sub-bands")
    scope.add_argument("--whole-band", action="store_true",
                       help="process each band in one run instead of its 4 sub-bands (reported as sub-band 0)")

    i = sub.add_parser("ipfb", help="one iPFB run (was DSPSR_Optimal_FFT_iPFB.pl)")
    i.add_argument("nchan", type=int, help="number of PFB channels")
    i.add_argument("cfreq", type=float, help="centre frequency, MHz")
    i.add_argument("--cfg", choices=TELESCOPES, default="mid")
    i.add_argument("--rechan", type=int, default=1)
    i.add_argument("--nbin", type=int, default=1024)
    i.add_argument("--dm", type=float, default=2000)

    for sp in (b, i):
        sp.add_argument("--ipfb-overlap", type=int, default=32, help="overlap in dspsr -IF N:D:<overlap> [default 32]")
        sp.add_argument("--dedispersion", choices=["auto", "coherent", "incoherent"], default="auto",
                        help="auto: coherent only below the ska-pst DspsrPipeline DM limit for each sub-band [default auto]")
        sp.add_argument("--ephemeris-dm", action="store_true",
                        help="do not pass -D, so dspsr uses the pulsar.par DM (the Perl behaviour)")
        sp.add_argument("--format", choices=["ska", "dada"], default="ska",
                        help="ska: SKA CBF/PSR data + weights rings (cpp/ tools); dada: dada_junkdb [default ska]")
        sp.add_argument("--use-weights", action="store_true",
                        help="SKA format: WT_VALID=1 and no -W (needs weighted-timeseries support in dspsr) "
                             "[default: WT_VALID=0, dspsr -W]")
        sp.add_argument("--nbit", type=int, help="SKA sample size [default 16 Low, 8 Mid]")
        sp.add_argument("--weights-key", default="a010", help="DADA key of the weights ring [default a010]")
        sp.add_argument("--tools-dir", type=Path, default=_default_bench_dir() / "build",
                        help="where the cpp/ tools were built [default: build/, then PATH]")
        sp.add_argument("--realtime-factor", type=float, default=0,
                        help="SKA writer pacing in multiples of real time; 0 = unlimited [default 0]")

    f = sub.add_parser("fft", help="coarse-channel FFT-length sweep or fixed run (was DSPSR_Optimal_FFT*.pl, DSPSR_Run*.pl)")
    f.add_argument("bw", type=float, help="total bandwidth, MHz")
    f.add_argument("cfreq", type=float, help="centre frequency, MHz")
    f.add_argument("--dm", type=float, default=2000)
    f.add_argument("--nbin", type=int, default=1024)
    f.add_argument("--bw-coarse", type=float, default=10, help="coarse channel width, MHz [default 10]")
    f.add_argument("--nchan-coarse", type=int, help="coarse channels [default bw/bw-coarse]")
    f.add_argument("--nchan-fine", type=int, help="output filterbank channels [default nchan-coarse]")
    f.add_argument("--baseband", action="store_true", help="single coarse channel (was *_Baseband.pl)")
    f.add_argument("--fft", type=_ints, help="run only these FFT lengths instead of sweeping")
    f.add_argument("--min-fft", type=int, default=1024)
    f.add_argument("--max-fft", type=int, default=8 * 1024 * 1024)

    m = sub.add_parser("meerkat", help="FFT sweeps for MeerKAT-like sub-bands (was TestMeerkat.pl)")
    m.add_argument("--dm", type=float, default=2000)
    m.add_argument("--nbin", type=_ints, default=[1024])
    m.add_argument("--channelisation", type=_ints, default=[10], help="fine channels per coarse channel")

    for sp in (b, i, f, m):
        _common(sp)

    r = sub.add_parser("parse", help="summarise result logs as CSV (was ParseResults.csh)")
    r.add_argument("directory", type=Path, nargs="?", default=_default_bench_dir() / "results")
    r.add_argument("-o", "--output", type=Path, help="CSV file [default stdout]")
    r.add_argument("--data-seconds", type=float, help="override seconds of data per log")
    r.add_argument("--include-failed", action="store_true")
    r.add_argument("-v", "--verbose", action="count", default=0)

    pl = sub.add_parser("plot", help="plot band results from every GPU (needs: uv sync --extra plot)")
    pl.add_argument("directory", type=Path, nargs="?", default=_default_bench_dir() / "results")
    pl.add_argument("-o", "--output", type=Path, help="directory for the PNGs [default: <directory>/plots]")
    pl.add_argument("--gpu", action="append", help="only these GPU folders (repeatable) [default: all]")
    pl.add_argument("-v", "--verbose", action="count", default=0)
    return p


COMMANDS = {"band": cmd_band, "ipfb": cmd_ipfb, "fft": cmd_fft, "meerkat": cmd_meerkat, "parse": cmd_parse,
            "plot": cmd_plot}


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    level = logging.WARNING - 10 * a.verbose
    if getattr(a, "dry_run", False):
        level = min(level, logging.INFO)  # dry-run exists to show the commands
    logging.basicConfig(level=level, format="%(levelname)s %(message)s", stream=sys.stderr)
    try:
        return COMMANDS[a.command](a)
    except (ValueError, KeyError, FileNotFoundError, RuntimeError) as exc:
        log.error("%s", exc)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
