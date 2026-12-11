from pathlib import Path

import pytest

from pst_bench.plots import Run, band_totals, load_runs, place

LOG = """# pst-bench data_seconds=60 format=ska cmd=dspsr
dspsr: prepared in 1.0 seconds
Operation                Time Spent               Discarded
DADABuffer               0.3                      0
SKAParallelUnpacker      0.6                      0
InverseFilterbank        3.0                      0
Fold                     0.5                      0
unloading 58 seconds: 2010-04-13-02:05:45
dsp::Archiver::unload in 0.5 seconds
7.5
"""


def test_place_subband_and_whole_band():
    assert place(1050, 208) == ("band2", 1)
    assert place(62, 24) == ("low", 1)
    # band1 sub-band 3 and the whole of band1 share a 700 MHz centre; BW tells them apart
    assert place(700, 208) == ("band1", 3)
    assert place(700, 706) == ("band1", 0)
    assert place(123, 10) is None


def _run(gpu, band, sub, frac, status="ok"):
    return Run(gpu, band, sub, 0, 0, 0, True, status, frac if status == "ok" else None, 60)


def test_band_totals():
    runs = [_run("L40", "band2", i, 0.1) for i in (1, 2, 3, 4)] + [_run("L40", "band2", 0, 0.6)]
    runs += [_run("L40", "low", 1, None, "oom")] + [_run("L40", "low", i, 0.1) for i in (2, 3, 4)]
    t = band_totals(runs)
    assert t[("L40", "band2")]["subbands"] == pytest.approx(0.4)
    assert t[("L40", "band2")]["whole"] == 0.6
    assert t[("L40", "low")]["subbands"] is None and t[("L40", "low")]["subbands_note"] == "out of memory"


def test_load_runs_reads_gpu_folders_only(tmp_path: Path):
    name = "result.CFREQ_1050.BW_208.NCHAN_3885.NBIT_8.NBIN_1024.DM_364.RECHAN_5.COHERENT_1"
    (tmp_path / "L40").mkdir()
    (tmp_path / "L40" / name).write_text(LOG)
    (tmp_path / name).write_text(LOG)  # pre-GPU-folder log: skipped
    runs = load_runs(tmp_path)
    assert len(runs) == 1
    r = runs[0]
    assert (r.gpu, r.band, r.subband) == ("L40", "band2", 1)
    assert r.realtime_fraction == pytest.approx(6.0 / 60)
    assert r.op_seconds == {"Ring buffer read": 0.3, "Unpack": 0.6, "Inverse filterbank": 3.0, "Fold": 0.5}


def test_make_plots_writes_pngs(tmp_path: Path):
    pytest.importorskip("matplotlib")
    from pst_bench.plots import make_plots

    for sub in ("1050.BW_208.NCHAN_3885", "1250.BW_208.NCHAN_3885", "1355.BW_815.NCHAN_15170"):
        d = tmp_path / "results" / "L40"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"result.CFREQ_{sub}.NBIT_8.NBIN_1024.DM_364.RECHAN_5.COHERENT_1").write_text(LOG)
    written = make_plots(tmp_path / "results", tmp_path / "plots")
    assert {p.name for p in written} == {"realtime_fraction.png", "band_totals.png", "breakdown_L40.png", "scaling.png"}
    assert all(p.stat().st_size > 1000 for p in written)
