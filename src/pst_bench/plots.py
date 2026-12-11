"""Plots of benchmark results (pst-bench plot).

Reads the dspsr result logs under results/ (every GPU subdirectory), works out
which band and sub-band each iPFB run belongs to, and writes:

  realtime_fraction.png   every sub-band (and whole-band run), one bar per GPU
  band_totals.png         per band: four sub-bands summed vs one whole-band run
  breakdown_<gpu>.png     per GPU: where the processing time goes, per sub-band
  scaling.png             realtime fraction against input channel count

Needs matplotlib: uv sync --extra plot
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .bands import BANDS
from .parse_results import summarise
from .physics import layout_subbands

# Reference categorical palette (light mode), in its validated fixed order.
# A GPU keeps its colour whichever subset of GPUs is plotted (see gpu_colours).
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
NEUTRAL = "#b3b3b3"  # "not attributed to an operation" in the breakdown
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
SURFACE = "#ffffff"

# Operation columns are grouped so every unpacker shares one colour
OP_GROUPS = [
    ("Ring buffer read", ("DADABUFFER",)),
    ("Unpack", ("UNPACKER",)),
    ("Inverse filterbank", ("INVERSEFILTERBANK",)),
    ("Filterbank", ("FILTERBANK",)),
    ("Detection", ("DETECTION",)),
    ("Fold", ("FOLD",)),
]


@dataclass
class Run:
    """One iPFB result log, placed in its band and sub-band."""

    gpu: str
    band: str
    subband: int  # 0 = whole band
    cfreq: float
    bw: float
    nchan: int
    coherent: bool | None
    status: str  # ok / oom / failed
    realtime_fraction: float | None
    data_seconds: float
    op_seconds: dict[str, float] = field(default_factory=dict)
    processing_s: float | None = None

    @property
    def label(self) -> str:
        return "whole" if self.subband == 0 else str(self.subband)


def _band_slots() -> list[tuple[str, int, float, float]]:
    """(band, sub-band, centre MHz, bandwidth MHz) for every sub-band and whole band."""
    slots = []
    for band in BANDS.values():
        layout = layout_subbands(band.centre_freq, band.total_bw, list(band.subband_bws))
        slots += [(band.name, sb.index, sb.centre, sb.bandwidth) for sb in layout]
        slots.append((band.name, 0, band.centre_freq, band.total_bw))
    return slots


def place(cfreq: float, bw: float) -> tuple[str, int] | None:
    """Band and sub-band of a run from its file name's CFREQ and BW.

    CFREQ is the nominal centre. BW is the bandwidth after the channel count
    was rounded up, so it is only used to tell apart a sub-band and a whole
    band that share a centre (e.g. band1 sub-band 3 and band1 both at 700 MHz).
    """
    hits = [s for s in _band_slots() if math.isclose(s[2], cfreq, abs_tol=0.01)]
    if not hits:
        return None
    best = min(hits, key=lambda s: abs(s[3] - bw))
    return best[0], best[1]


def load_runs(directory: Path) -> list[Run]:
    """All iPFB runs in GPU folders under `directory` that map onto a known band."""
    runs = []
    for row in summarise(directory, include_failed=True):
        # Only this package's iPFB logs carry RECHAN and NBIT; skip Perl-era and coarse runs
        if not row.get("RECHAN") or not row.get("NBIT"):
            continue
        # Logs directly in results/ predate the per-GPU folders, so their GPU is unknown
        if not row["GPU"]:
            continue
        where = place(float(row["CFREQ"]), float(row["BW"]))
        if where is None:
            continue
        ops: dict[str, float] = defaultdict(float)
        for key, value in row.items():
            if not key.startswith("TIME_") or key in ("TIME_REAL", "TIME_PREP", "TIME_UNLOAD") or value is None:
                continue
            op = key[len("TIME_"):]
            group = next((name for name, parts in OP_GROUPS if any(op.endswith(p) for p in parts)), "Other operations")
            ops[group] += float(value)
        processing = None
        if row["STATUS"] == "ok":
            processing = row["TIME_REAL"] - (row["TIME_PREP"] or 0) - (row["TIME_UNLOAD"] or 0)
        runs.append(Run(
            gpu=row["GPU"],
            band=where[0], subband=where[1],
            cfreq=float(row["CFREQ"]), bw=float(row["BW"]), nchan=int(row["NCHAN"]),
            coherent=None if row.get("COHERENT") == "" else row.get("COHERENT") == "1",
            status=row["STATUS"], realtime_fraction=row["REALTIME_FRACTION"],
            data_seconds=row["DATA_SECONDS"], op_seconds=dict(ops), processing_s=processing,
        ))
    return runs


def gpu_colours(gpus: list[str]) -> dict[str, str]:
    """Fixed colour per GPU: sorted name order, so a GPU keeps its colour across plots."""
    names = sorted(set(gpus))
    if len(names) > len(SERIES):
        raise ValueError(f"{len(names)} GPUs to plot but only {len(SERIES)} colours; use --gpu to pick some")
    return {g: SERIES[i] for i, g in enumerate(names)}


def band_totals(runs: list[Run]) -> dict[tuple[str, str], dict[str, float | None | str]]:
    """Per (GPU, band): summed sub-band fraction (None if any sub-band failed) and whole-band fraction."""
    out: dict[tuple[str, str], dict] = {}
    by_key: dict[tuple[str, str], list[Run]] = defaultdict(list)
    for r in runs:
        by_key[(r.gpu, r.band)].append(r)
    for key, rs in by_key.items():
        subs = [r for r in rs if r.subband > 0]
        whole = [r for r in rs if r.subband == 0]
        nsub = len(BANDS[key[1]].subband_bws)
        complete = len({r.subband for r in subs}) == nsub and all(r.status == "ok" for r in subs)
        out[key] = {
            "subbands": sum(r.realtime_fraction for r in subs) if complete else None,
            "subbands_note": "" if complete else (
                "out of memory" if any(r.status == "oom" for r in subs)
                else "failed" if any(r.status != "ok" for r in subs) else "incomplete"),
            "whole": whole[0].realtime_fraction if whole and whole[0].status == "ok" else None,
            "whole_note": "" if not whole else ("" if whole[0].status == "ok" else whole[0].status.replace("oom", "out of memory")),
        }
    return out


# ------------------------------------------------------------------ drawing

def _style(ax, ylabel: str) -> None:
    """Recessive axes: light horizontal grid, no box, secondary-ink ticks."""
    ax.set_facecolor(SURFACE)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(TEXT_2)
    ax.tick_params(colors=TEXT_2, length=0)
    ax.set_ylabel(ylabel, color=TEXT)


def _realtime_line(ax) -> None:
    ax.axhline(1.0, color=TEXT, linewidth=1, linestyle=(0, (4, 3)))
    ax.text(ax.get_xlim()[1], 1.0, " real time", va="center", ha="left", color=TEXT, fontsize=9, clip_on=False)


def _x_layout(runs: list[Run]) -> tuple[list[tuple[str, str]], dict[tuple[str, str], float], list[tuple[str, float]]]:
    """x positions of each (band, sub-band label), with a gap between bands."""
    order = [b for b in BANDS if any(r.band == b for r in runs)]
    slots, xpos, groups, x = [], {}, [], 0.0
    for b in order:
        labels = sorted({r.subband for r in runs if r.band == b}, key=lambda s: (s == 0, s))
        start = x
        for s in labels:
            key = (b, "whole" if s == 0 else str(s))
            slots.append(key)
            xpos[key] = x
            x += 1
        groups.append((b, (start + x - 1) / 2))
        x += 0.8  # gap between bands
    return slots, xpos, groups


def _band_axis(ax, slots, xpos, groups) -> None:
    ax.set_xticks([xpos[s] for s in slots], [s[1] for s in slots])
    for name, centre in groups:
        ax.annotate(name, (centre, 0), xytext=(0, -24), textcoords="offset points", xycoords=("data", "axes fraction"),
                    ha="center", va="top", color=TEXT, fontweight="bold")


def plot_realtime(runs: list[Run], colours: dict[str, str], out: Path) -> Path:
    import matplotlib.pyplot as plt

    gpus = sorted({r.gpu for r in runs})
    slots, xpos, groups = _x_layout(runs)
    width = 0.8 / len(gpus)
    fig, ax = plt.subplots(figsize=(max(8, 0.55 * len(slots) + 2), 4.8))
    _style(ax, "Processing time / data duration")
    ymax = max([r.realtime_fraction for r in runs if r.realtime_fraction] + [1.0]) * 1.12
    for i, gpu in enumerate(gpus):
        off = (i - (len(gpus) - 1) / 2) * width
        for r in (r for r in runs if r.gpu == gpu):
            x = xpos[(r.band, r.label)] + off
            if r.status == "ok":
                # 1-px white edge = surface gap between neighbouring bars
                ax.bar(x, r.realtime_fraction, width, color=colours[gpu], edgecolor=SURFACE, linewidth=1)
            else:
                ax.text(x, ymax * 0.01, "OOM" if r.status == "oom" else "fail", rotation=90, ha="center", va="bottom",
                        color=TEXT_2, fontsize=8)
    ax.set_ylim(0, ymax)
    ax.set_xlim(-0.6, max(xpos.values()) + 0.6)
    _band_axis(ax, slots, xpos, groups)
    _realtime_line(ax)
    ax.set_title("Realtime fraction per sub-band (below 1 is faster than real time)", color=TEXT, loc="left")
    if len(gpus) > 1:
        ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=colours[g]) for g in gpus], labels=gpus,
                  frameon=False, loc="upper left", ncols=min(4, len(gpus)))
    fig.subplots_adjust(bottom=0.18)
    return _save(fig, out / "realtime_fraction.png")


def plot_band_totals(runs: list[Run], colours: dict[str, str], out: Path) -> Path:
    import matplotlib.pyplot as plt

    totals = band_totals(runs)
    gpus = sorted({g for g, _ in totals})
    bands = [b for b in BANDS if any(k[1] == b for k in totals)]
    has_whole = any(v["whole"] is not None or v["whole_note"] for v in totals.values())
    per_gpu = 2 if has_whole else 1
    width = 0.8 / (len(gpus) * per_gpu)
    fig, ax = plt.subplots(figsize=(max(7, 1.4 * len(bands) * len(gpus) * per_gpu / 2 + 2), 4.8))
    _style(ax, "Processing time / data duration")
    values = [v[k] for v in totals.values() for k in ("subbands", "whole") if v[k]]
    ymax = max(values + [1.0]) * 1.18
    for bi, band in enumerate(bands):
        for gi, gpu in enumerate(gpus):
            v = totals.get((gpu, band))
            if v is None:
                continue
            for j, (kind, hatch) in enumerate((("subbands", None), ("whole", "///"))[:per_gpu]):
                slot = gi * per_gpu + j
                x = bi + (slot - (len(gpus) * per_gpu - 1) / 2) * width
                if v[kind] is not None:
                    ax.bar(x, v[kind], width, color=colours[gpu] if hatch is None else SURFACE,
                           edgecolor=colours[gpu] if hatch else SURFACE, hatch=hatch, linewidth=1)
                    # GPUs needed to keep up = ceil(fraction); label only the bars that need more than one
                    if v[kind] > 1:
                        ax.text(x, v[kind], f"{math.ceil(v[kind])} GPUs", ha="center", va="bottom", fontsize=8, color=TEXT)
                elif v[f"{kind}_note"]:
                    ax.text(x, ymax * 0.01, v[f"{kind}_note"].replace("out of memory", "OOM"), rotation=90,
                            ha="center", va="bottom", color=TEXT_2, fontsize=8)
    ax.set_xticks(range(len(bands)), bands)
    ax.set_ylim(0, ymax)
    ax.set_xlim(-0.6, len(bands) - 0.4)
    _realtime_line(ax)
    ax.set_title("Whole-band cost on one GPU (above 1 needs more than one GPU)", color=TEXT, loc="left")
    handles, labels = [], []
    for g in gpus:
        handles.append(plt.Rectangle((0, 0), 1, 1, color=colours[g]))
        labels.append(f"{g}: 4 sub-bands summed" if has_whole else g)
        if has_whole:
            handles.append(plt.Rectangle((0, 0), 1, 1, facecolor=SURFACE, edgecolor=colours[g], hatch="///"))
            labels.append(f"{g}: whole band in one run")
    if len(handles) > 1:
        ax.legend(handles, labels, frameon=False, loc="upper left", fontsize=9)
    return _save(fig, out / "band_totals.png")


def plot_breakdown(runs: list[Run], gpu: str, out: Path) -> Path | None:
    import matplotlib.pyplot as plt

    rs = [r for r in runs if r.gpu == gpu and r.status == "ok"]
    if not rs:
        return None
    order = list(BANDS)
    rs.sort(key=lambda r: (order.index(r.band), r.subband == 0, r.subband))
    present = [name for name, _ in OP_GROUPS if any(name in r.op_seconds for r in rs)]
    if any("Other operations" in r.op_seconds for r in rs):
        present.append("Other operations")
    colour = {name: SERIES[i] for i, name in enumerate(present)}
    fig, ax = plt.subplots(figsize=(9, 0.32 * len(rs) + 1.8))
    ax.set_facecolor(SURFACE)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "bottom"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=TEXT_2, length=0)
    ys = range(len(rs))
    for y, r in zip(ys, rs):
        left = 0.0
        # Each segment is that operation's share of the realtime fraction, so a bar's length is the fraction
        for name in present:
            w = r.op_seconds.get(name, 0) / r.data_seconds
            if w > 0:
                ax.barh(y, w, left=left, height=0.7, color=colour[name], edgecolor=SURFACE, linewidth=1)
                left += w
        rest = r.realtime_fraction - left
        if rest > 0:
            ax.barh(y, rest, left=left, height=0.7, color=NEUTRAL, edgecolor=SURFACE, linewidth=1)
        ax.text(r.realtime_fraction, y, f" {r.realtime_fraction:.2f}", va="center", fontsize=8, color=TEXT_2)
    ax.set_yticks(list(ys), [f"{r.band} {r.label}" for r in rs])
    ax.set_ylim(len(rs) - 0.5, -0.5)  # first run at the top, no padding
    ax.set_xlabel("Processing time / data duration", color=TEXT)
    ax.set_title(f"{gpu}: where the processing time goes", color=TEXT, loc="left")
    handles = [plt.Rectangle((0, 0), 1, 1, color=colour[n]) for n in present] + [plt.Rectangle((0, 0), 1, 1, color=NEUTRAL)]
    ax.legend(handles, present + ["Not in dspsr's -r report"], frameon=False, ncols=min(4, len(handles)),
              loc="upper left", bbox_to_anchor=(0, -0.6 / (0.32 * len(rs))), fontsize=9)
    return _save(fig, out / f"breakdown_{gpu}.png")


def plot_scaling(runs: list[Run], colours: dict[str, str], out: Path) -> Path:
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    gpus = sorted({r.gpu for r in runs})
    markers = ["o", "s", "^", "D", "v", "P", "X", "*"]  # second encoding so GPUs never rely on colour alone
    # Low (16-bit, rechan 216) and Mid (8-bit, rechan 5) are not comparable per channel: one panel each
    panels = [(t, [r for r in runs if BANDS[r.band].telescope.name == t]) for t in ("mid", "low")]
    panels = [(t, rs) for t, rs in panels if any(r.status == "ok" for r in rs)]
    fig, axes = plt.subplots(1, len(panels), figsize=(5 * len(panels) + 1, 4.8), sharey=True, squeeze=False)
    for ax, (tel, rs) in zip(axes[0], panels):
        _style(ax, "Processing time / data duration" if ax is axes[0][0] else "")
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        for i, gpu in enumerate(gpus):
            for coherent in (True, False):
                pts = [r for r in rs if r.gpu == gpu and r.status == "ok" and bool(r.coherent) == coherent]
                if not pts:
                    continue
                ax.scatter([r.nchan for r in pts], [r.realtime_fraction for r in pts], s=40, marker=markers[i],
                           facecolor=colours[gpu] if coherent else SURFACE,
                           edgecolor=SURFACE if coherent else colours[gpu],  # surface ring on filled markers
                           linewidth=1.5, zorder=3, label=gpu + ("" if coherent else " (incoherent)"))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.set_xlim(left=0)
        ax.set_xlabel("Input channels (NCHAN)", color=TEXT)
        ax.set_title("SKA-Mid" if tel == "mid" else "SKA-Low", color=TEXT, loc="left")
        ax.set_ylim(bottom=0)
    axes[0][0].legend(frameon=False, loc="upper left", fontsize=9)
    fig.suptitle("Cost against channel count", color=TEXT, x=0.01, ha="left")
    return _save(fig, out / "scaling.png")


def _save(fig, path: Path) -> Path:
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor=SURFACE)
    import matplotlib.pyplot as plt

    plt.close(fig)
    return path


def make_plots(results: Path, out: Path, gpus: list[str] | None = None) -> list[Path]:
    try:
        import matplotlib

        matplotlib.use("Agg")  # files only; no display needed
    except ImportError as exc:
        raise SystemExit("pst-bench plot needs matplotlib: run `uv sync --extra plot`") from exc

    runs = load_runs(results)
    colours = gpu_colours([r.gpu for r in runs])  # before filtering, so colours don't change with --gpu
    if gpus:
        runs = [r for r in runs if r.gpu in gpus]
    if not runs:
        raise SystemExit(f"no iPFB band results found under {results}")
    out.mkdir(parents=True, exist_ok=True)
    written = [plot_realtime(runs, colours, out), plot_band_totals(runs, colours, out)]
    written += [p for g in sorted({r.gpu for r in runs}) if (p := plot_breakdown(runs, g, out))]
    written.append(plot_scaling(runs, colours, out))
    return written
