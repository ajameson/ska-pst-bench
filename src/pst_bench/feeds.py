"""Synthetic input streams for dspsr.

* ``dada``: one ring buffer fed by ``dada_junkdb`` (the original benchmark).
* ``ska``: SKA CBF/PSR data and weights rings, created by
  ``ska_pst_bench_smrb`` and fed by ``ska_pst_bench_writer`` (see cpp/),
  read by dspsr through a ``DUAL FILE:`` descriptor and SKAParallelUnpacker.
"""

from __future__ import annotations

import logging
import selectors
import shutil
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from .dada import DataBlock, start_junk_writer, write_dada_info

log = logging.getLogger(__name__)

SKA_TOOLS = ("ska_pst_bench_smrb", "ska_pst_bench_writer")


@dataclass
class Feed:
    """A running input stream: dspsr reads `descriptor`."""

    descriptor: Path
    writer: subprocess.Popen
    notes: list[str] = field(default_factory=list)  # lines appended to the result log

    def abort(self) -> None:
        """Stop the writer early, e.g. because dspsr failed."""
        if self.writer.poll() is None:
            self.writer.terminate()


def find_tool(name: str, tools_dir: Path | None) -> str:
    """Locate a cpp/ executable: tools_dir first, then PATH."""
    if tools_dir and (tools_dir / name).is_file():
        return str(tools_dir / name)
    found = shutil.which(name)
    if not found:
        raise FileNotFoundError(f"{name} not found in {tools_dir} or on PATH; build cpp/ first (see README)")
    return found


def _wait(proc: subprocess.Popen, timeout: float = 30) -> None:
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


@contextmanager
def dada_feed(workdir: Path, header: Path, *, key: str, block_size: int, bytes_per_second: float,
              data_seconds: int, numa_node: int | None = None) -> Iterator[Feed]:
    descriptor = write_dada_info(workdir / f"{key}.info", key)
    with DataBlock(key, block_size, numa_node=numa_node):
        junk = start_junk_writer(key, header, bytes_per_second, data_seconds)
        time.sleep(1)  # let the writer attach before dspsr opens the ring
        feed = Feed(descriptor, junk)
        try:
            yield feed
        finally:
            _wait(junk)


def _wait_for_ready(proc: subprocess.Popen, name: str, timeout: float) -> None:
    """Block until proc prints READY on stdout, or kill it and fail with its stderr."""
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if sel.select(timeout=0.1):
            line = proc.stdout.readline()
            if line.strip() == "READY":
                return
            if not line:  # EOF: the process exited
                break
    proc.kill()
    proc.wait()
    err = proc.stderr.read() if proc.stderr else ""
    raise RuntimeError(f"{name} did not become ready: {err.strip()}")


@contextmanager
def ska_feed(workdir: Path, header: Path, *, data_key: str, weights_key: str, min_block_bytes: int,
             data_seconds: int, tools_dir: Path | None = None, nbufs: int = 16,
             realtime_factor: float = 0, numa_node: int | None = None) -> Iterator[Feed]:
    smrb_cmd = [find_tool("ska_pst_bench_smrb", tools_dir), "-f", str(header), "-k", data_key,
                "-K", weights_key, "-n", str(nbufs), "-b", str(min_block_bytes)]
    if numa_node is not None and shutil.which("numactl"):
        smrb_cmd = ["numactl", f"--membind={numa_node}", *smrb_cmd]
    writer_cmd = [find_tool("ska_pst_bench_writer", tools_dir), "-f", str(header), "-k", data_key,
                  "-K", weights_key, "-t", str(data_seconds), "-R", str(realtime_factor)]

    # dspsr's DualFile reads two descriptors: data first, then weights
    data_info = write_dada_info(workdir / f"{data_key}.info", data_key)
    weights_info = write_dada_info(workdir / f"{weights_key}.info", weights_key)
    descriptor = workdir / "dual.info"
    descriptor.write_text(f"DUAL FILE:\n{data_info}\n{weights_info}\n")

    log.debug("$ %s", " ".join(smrb_cmd))
    smrb = subprocess.Popen(smrb_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        _wait_for_ready(smrb, "ska_pst_bench_smrb", timeout=60)
        log.debug("$ %s", " ".join(writer_cmd))
        writer = subprocess.Popen(writer_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        # The writer fills every buffer of both rings, then writes the headers
        # and prints READY. Starting dspsr only after that keeps the cost of
        # generating data out of the timed run (dspsr would otherwise sit
        # waiting for the header inside its wall-clock time).
        _wait_for_ready(writer, "ska_pst_bench_writer", timeout=300)
        feed = Feed(descriptor, writer)
        try:
            yield feed
        finally:
            _wait(writer)
            # writer statistics (e.g. time spent waiting for dspsr) go in the log
            feed.notes += [f"# writer: {line}" for line in (writer.stderr.read() or "").splitlines()]
    finally:
        smrb.terminate()  # SIGTERM: the smrb destroys both rings
        _wait(smrb)
