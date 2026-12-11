"""Summarise dspsr result logs as CSV (replaces ParseResults.csh).

Understands both file-name styles: result.CFREQ=1450.BW=200... (older Perl)
and result.CFREQ_1450.BW_200... (iPFB Perl and this package).
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path
from typing import TextIO

from .dspsr import parse_log

_FIELD = re.compile(r"(CFREQ|BW|NCHAN|NBIT|NBIN|DM|NFFT|BWDFFT|RECHAN|COHERENT)[=_](\d+(?:\.\d+)?)")
NAME_FIELDS = ["CFREQ", "BW", "NCHAN", "NBIT", "NBIN", "DM", "RECHAN", "COHERENT", "NFFT", "BWDFFT"]


def parse_name(name: str) -> dict[str, str]:
    return dict(_FIELD.findall(name))


def legacy_data_seconds(fields: dict[str, str]) -> int:
    """Duration streamed by the Perl scripts, which logged no such tag."""
    return 60 if ("NFFT" in fields or "RECHAN" in fields) else 10


def summarise(directory: Path, data_seconds: float | None = None, include_failed: bool = False) -> list[dict]:
    """Summarise every result log under `directory`, including per-GPU subdirectories.

    The GPU column is the subdirectory a log is in (empty for logs directly in
    `directory`, such as those from the Perl scripts).
    """
    rows = []
    files = sorted(p for p in directory.rglob("result.*") if p.is_file())
    for path in files:
        gpu = path.parent.relative_to(directory).as_posix()
        fields = parse_name(path.name)
        res = parse_log(path.read_text(errors="replace"))
        if not res.ok and not include_failed:
            continue
        secs = data_seconds or res.data_seconds or legacy_data_seconds(fields)
        row: dict[str, object] = {"GPU": "" if gpu == "." else gpu, "FILE": path.name, **{k: fields.get(k, "") for k in NAME_FIELDS}}
        row.update(
            STATUS="oom" if res.out_of_memory else ("ok" if res.ok else "failed"),
            TIME_REAL=res.wall_time,
            TIME_PREP=res.prep_time,
            TIME_UNLOAD=res.unload_time,
            DATA_SECONDS=secs,
            REALTIME_FRACTION=None if not res.ok else round(res.realtime_fraction(secs), 5),
        )
        row.update({f"TIME_{op.upper()}": t for op, t in res.op_times.items()})
        rows.append(row)

    # Numeric sort on the file-name parameters (ls | sort -n only sorted text)
    def key(r):
        return (r["GPU"], *(float(r[k]) if r[k] != "" else -1 for k in NAME_FIELDS))

    return sorted(rows, key=key)


def write(rows: list[dict], out: TextIO = sys.stdout) -> None:
    # Operation columns differ between modes (e.g. Filterbank vs InverseFilterbank)
    columns: list[str] = []
    for r in rows:
        columns += [k for k in r if k not in columns]
    # Drop name columns that are empty in every row
    columns = [c for c in columns if any(r.get(c) not in ("", None) for r in rows)]
    w = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
