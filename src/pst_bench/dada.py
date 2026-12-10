"""PSRDADA helpers: header files, ring buffers and the junk-data writer."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

_PLACEHOLDER = re.compile(r"__([A-Z_]+?)__")


def render_header(template: Path, values: dict[str, object]) -> str:
    """Substitute __KEY__ placeholders in a DADA header template.

    Raises KeyError if the template uses a placeholder with no value (the Perl
    silently left e.g. __TSAMP__ in the header for some modes).
    """
    text = template.read_text()
    missing = sorted(set(_PLACEHOLDER.findall(text)) - values.keys())
    if missing:
        raise KeyError(f"{template.name}: no value for placeholder(s) {missing}")
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text)


def write_dada_info(path: Path, key: str) -> Path:
    """The tiny descriptor file dspsr reads to attach to a ring buffer."""
    path.write_text(f"DADA INFO:\nkey {key}\n")
    return path


def require_tools(*names: str) -> None:
    missing = [n for n in names if shutil.which(n) is None]
    if missing:
        raise FileNotFoundError(f"required executable(s) not on PATH: {', '.join(missing)}")


def _quiet(cmd: list[str]) -> subprocess.CompletedProcess:
    log.debug("$ %s", " ".join(cmd))
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def shm_key_exists(key: str) -> bool:
    """True if a SysV shared-memory segment with this DADA key exists.

    A DADA ring uses the key for its header block; `ipcs -m` prints keys as
    0x%08x. (The Perl grepped the whole ipcs output for "aaaa".)
    """
    out = subprocess.run(["ipcs", "-m"], capture_output=True, text=True, check=False).stdout
    wanted = f"0x{int(key, 16):08x}"
    return any(line.split()[:1] == [wanted] for line in out.splitlines())


class DataBlock:
    """Context manager owning a DADA ring buffer for the duration of a run.

    The ring is always destroyed on exit, including on errors and Ctrl-C.
    """

    def __init__(self, key: str, block_size: int, nbufs: int = 16, numa_node: int | None = None):
        self.key = key
        self.block_size = block_size
        self.nbufs = nbufs
        self.numa_node = numa_node

    def destroy(self) -> None:
        _quiet(["dada_db", "-k", self.key, "-d"])

    def __enter__(self) -> "DataBlock":
        if shm_key_exists(self.key):
            log.warning("removing stale DADA ring buffer with key %s", self.key)
            self.destroy()
        cmd = ["dada_db", "-k", self.key, "-b", str(self.block_size), "-n", str(self.nbufs), "-l", "-p"]
        if self.numa_node is not None:
            cmd += ["-c", str(self.numa_node)]
        log.debug("$ %s", " ".join(cmd))
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"dada_db failed to create ring buffer: {proc.stderr.strip()}")
        return self

    def __exit__(self, *exc) -> None:
        self.destroy()


def start_junk_writer(key: str, header: Path, bytes_per_second: float, data_seconds: int) -> subprocess.Popen:
    """Start dada_junkdb writing `data_seconds` worth of data as fast as possible.

    -n skips actually filling the buffers (we only benchmark dspsr), and the
    rate is scaled so the whole transfer is offered within ~1 s. The exact
    byte count is given with -b so the data duration is precise. Note that
    in dada_junkdb's source -R is MB/s (1e6) despite its help text.
    """
    total_bytes = int(bytes_per_second * data_seconds)
    rate_mb = max(1, int(bytes_per_second * data_seconds / 1e6))
    cmd = ["dada_junkdb", "-k", key, "-z", "-n", "-R", str(rate_mb), "-t", "1", "-b", str(total_bytes), str(header)]
    log.debug("$ %s", " ".join(cmd))
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
