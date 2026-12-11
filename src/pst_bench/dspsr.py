"""Run one dspsr benchmark against a fake DADA stream and parse its log."""

from __future__ import annotations

import logging
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .dada import render_header
from .feeds import dada_feed, ska_feed

log = logging.getLogger(__name__)

NPOL = 2
NDIM = 2  # complex samples
NBYTE = 1  # 8-bit
BYTES_PER_SAMPLE = NPOL * NDIM * NBYTE

# First line of every log written by this package; lets `parse` recover how
# much data was streamed (legacy logs fall back to the old fixed divisors).
_LOG_TAG = "# pst-bench"


@dataclass
class BenchPaths:
    """Locations of the benchmark's input files and outputs."""

    root: Path
    # Results go in results/<results_subdir>, normally named after the GPU,
    # so runs on different systems can share one checkout or be merged later.
    results_subdir: str = ""

    @property
    def headers(self) -> Path:
        return self.root / "headers"

    @property
    def results(self) -> Path:
        return self.root / "results" / self.results_subdir

    @property
    def ephemeris(self) -> Path:
        return self.root / "pulsar.par"

    @property
    def polyco(self) -> Path:
        return self.root / "polyco.dat"

    def check(self) -> None:
        for p in (self.headers, self.ephemeris, self.polyco):
            if not p.exists():
                raise FileNotFoundError(f"{p} not found; is --bench-dir correct?")
        self.results.mkdir(parents=True, exist_ok=True)


@dataclass
class Job:
    """Everything needed to run dspsr once on a synthetic stream."""

    template: str  # header template file name in headers/
    header_values: dict[str, object]
    header_name: str  # rendered header file name in headers/
    result_name: str  # dspsr log file name in results/
    block_size: int  # DADA ring buffer block size, bytes
    bytes_per_second: float
    dspsr_args: list[str]  # without ephemeris, polyco and input file
    input_format: str = "dada"  # "dada" (dada_junkdb) or "ska" (data + weights rings)
    meta: dict[str, object] = field(default_factory=dict)  # decisions worth reporting, e.g. coherent dedispersion


@dataclass
class DspsrLog:
    """Timings extracted from a dspsr -r log (as written by this package or the Perl)."""

    wall_time: float | None = None  # seconds, whole dspsr process
    prep_time: float = 0.0  # seconds before processing starts
    unload_time: float = 0.0  # seconds writing archives
    op_times: dict[str, float] = field(default_factory=dict)  # from the -r table
    failed: bool = False
    out_of_memory: bool = False
    memory_note: str = ""  # dspsr's "blocksize=..." line, useful on OOM
    data_seconds: float | None = None  # from the pst-bench tag line

    @property
    def ok(self) -> bool:
        return not self.failed and self.wall_time is not None

    @property
    def processing_time(self) -> float | None:
        if self.wall_time is None:
            return None
        return self.wall_time - self.prep_time - self.unload_time

    def realtime_fraction(self, data_seconds: float | None = None) -> float | None:
        """Processing time / duration of data processed; < 1 is faster than real time."""
        secs = data_seconds or self.data_seconds
        if not self.ok or not secs:
            return None
        return self.processing_time / secs


_FLOAT = r"[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?"
_PREP = re.compile(rf"prepared in ({_FLOAT}) seconds")
_UNLOAD = re.compile(rf"dsp::Archiver::unload in ({_FLOAT}) seconds")
# Rows of the "Operation  Time Spent  Discarded" table printed by dspsr -r
_OP_ROW = re.compile(rf"^(\w+)\s+({_FLOAT})\s+\d+\s*$")
_TAG_SECS = re.compile(rf"data_seconds=({_FLOAT})")


def parse_log(text: str) -> DspsrLog:
    out = DspsrLog()
    lines = text.splitlines()
    in_table = False
    for line in lines:
        if line.startswith(_LOG_TAG) and (m := _TAG_SECS.search(line)):
            out.data_seconds = float(m.group(1))
        if m := _PREP.search(line):
            out.prep_time = float(m.group(1))
        # dspsr may unload several sub-integrations; the Perl only coped with one
        if m := _UNLOAD.search(line):
            out.unload_time += float(m.group(1))
        if line.startswith("Operation"):
            in_table = True
            continue
        if in_table:
            if m := _OP_ROW.match(line):
                out.op_times[m.group(1)] = float(m.group(2))
            else:
                in_table = False
        if "out of memory" in line:
            out.out_of_memory = True
        if "dspsr: blocksize=" in line or "bytes requested" in line:
            out.memory_note = line.strip()
        if line.startswith(("Command exited with non-zero status", "Command terminated by signal")):
            out.failed = True
    # Last non-blank line is the wall-clock time (written like /usr/bin/time -f %e)
    tail = next((l.strip() for l in reversed(lines) if l.strip()), "")
    try:
        out.wall_time = float(tail)
    except ValueError:
        out.failed = True
    return out


def _workdir() -> Path:
    # dspsr writes .ar archives to its cwd; keep them in RAM, then delete them
    # (the Perl ran in /dev/shm and never cleaned up).
    base = "/dev/shm" if Path("/dev/shm").is_dir() else None
    return Path(tempfile.mkdtemp(prefix="pst-bench-", dir=base))


@dataclass
class FeedOptions:
    """How the synthetic stream is produced (see feeds.py)."""

    key: str | None = None  # DADA key; default aaaa (dada) or a000 (ska data)
    weights_key: str = "a010"  # ska only
    numa_node: int | None = None
    tools_dir: Path | None = None  # where the cpp/ executables were built
    realtime_factor: float = 0  # ska only: pace the writer; 0 = unlimited


def _open_feed(job: Job, workdir: Path, header: Path, data_seconds: int, feed: FeedOptions):
    if job.input_format == "ska":
        return ska_feed(workdir, header, data_key=feed.key or "a000", weights_key=feed.weights_key,
                        min_block_bytes=job.block_size, data_seconds=data_seconds, tools_dir=feed.tools_dir,
                        realtime_factor=feed.realtime_factor, numa_node=feed.numa_node)
    return dada_feed(workdir, header, key=feed.key or "aaaa", block_size=job.block_size,
                     bytes_per_second=job.bytes_per_second, data_seconds=data_seconds, numa_node=feed.numa_node)


def run_job(
    job: Job,
    paths: BenchPaths,
    *,
    feed: FeedOptions | None = None,
    data_seconds: int = 60,
    dspsr: str = "dspsr",
    dry_run: bool = False,
    show_log: bool = False,
) -> DspsrLog | None:
    """Stream `data_seconds` of fake data through dspsr and return its timings."""
    feed = feed or FeedOptions()
    header = paths.headers / job.header_name
    header.write_text(render_header(paths.headers / job.template, job.header_values))
    result = paths.results / job.result_name

    workdir = _workdir()
    try:
        if dry_run:
            log.info("$ %s <%s input>", shlex.join([dspsr, *job.dspsr_args]), job.input_format)
            log.info("  header=%s result=%s", header, result)
            return None

        with _open_feed(job, workdir, header, data_seconds, feed) as stream:
            cmd = [dspsr, *job.dspsr_args, "-E", str(paths.ephemeris), "-P", str(paths.polyco), str(stream.descriptor)]
            log.info("$ %s", shlex.join(cmd))
            log.info("  header=%s result=%s", header, result)
            start = time.perf_counter()
            proc = subprocess.run(cmd, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            wall = time.perf_counter() - start
            if proc.returncode != 0:
                # Only stop the writer we started (the Perl pkill'ed every dada_junkdb)
                stream.abort()

        # Same layout as the Perl/usr/bin/time logs so old and new logs parse alike
        notes = "".join(f"{n}\n" for n in stream.notes)
        trailer = ""
        if proc.returncode != 0:
            trailer += f"Command exited with non-zero status {proc.returncode}\n"
        trailer += f"{wall:.2f}\n"
        result.write_text(
            f"{_LOG_TAG} data_seconds={data_seconds} format={job.input_format} cmd={shlex.join(cmd)}\n"
            f"{proc.stdout}{notes}{trailer}"
        )
        parsed = parse_log(result.read_text())
        if parsed.out_of_memory:
            log.error("dspsr ran out of memory %s", parsed.memory_note)
        elif not parsed.ok:
            log.error("dspsr failed (exit %d); see %s", proc.returncode, result)
        if show_log or (not parsed.ok and log.isEnabledFor(logging.DEBUG)):
            print(proc.stdout)
        return parsed
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def min_kernel_length(dm: float, bw: float, cfreq: float, nchan: int, dmsmear: str = "dmsmear") -> int:
    """Minimum convolution kernel length reported by dmsmear."""
    cmd = [dmsmear, "-d", str(dm), "-b", str(bw), "-f", str(cfreq), "-n", str(nchan)]
    out = subprocess.run(cmd, capture_output=True, text=True, check=False)
    m = re.search(r"Minimum Kernel Length\s+(\d+)", out.stdout + out.stderr)
    if not m:
        raise RuntimeError(f"could not parse dmsmear output for: {shlex.join(cmd)}")
    return int(m.group(1))
