from pathlib import Path

import pytest

from pst_bench.dada import render_header
from pst_bench.dspsr import parse_log
from pst_bench.parse_results import parse_name, summarise

LOG = """dspsr: prepared in 1.77816 seconds
Operation                Time Spent               Discarded
DADABuffer               0.295878                 0
InverseFilterbank        0.673761                 0
Fold                     0.558821                 0
unloading 58 seconds: 2010-04-13-02:05:45
dsp::Archiver::unload in 0.001561 seconds
4.15
"""


def test_parse_log():
    r = parse_log(LOG)
    assert r.ok and r.wall_time == 4.15 and r.prep_time == 1.77816
    assert r.op_times == {"DADABuffer": 0.295878, "InverseFilterbank": 0.673761, "Fold": 0.558821}
    assert r.realtime_fraction(60) == pytest.approx((4.15 - 1.77816 - 0.001561) / 60)


def test_parse_log_failure():
    r = parse_log("cudaMalloc: out of memory\nCommand exited with non-zero status 1\n0.52\n")
    assert r.out_of_memory and not r.ok and r.realtime_fraction(10) is None


def test_parse_name_both_styles():
    assert parse_name("result.CFREQ=1450.5.BW=200.NCHAN=20.NBIN=1024.DM=2000.BWDFFT=4096") == {
        "CFREQ": "1450.5", "BW": "200", "NCHAN": "20", "NBIN": "1024", "DM": "2000", "BWDFFT": "4096"}
    assert parse_name("result.CFREQ_62.BW_24.NCHAN_6696.NBIN_1024.DM_30.NFFT_128")["NFFT"] == "128"


def test_summarise_legacy_ipfb_uses_60s(tmp_path: Path):
    (tmp_path / "result.CFREQ_62.BW_24.NCHAN_6696.NBIN_1024.DM_30.NFFT_128").write_text(LOG)
    [row] = summarise(tmp_path)
    assert row["DATA_SECONDS"] == 60 and row["TIME_INVERSEFILTERBANK"] == 0.673761


def test_render_header_requires_all_placeholders(tmp_path: Path):
    t = tmp_path / "t"
    t.write_text("BW __BW__\nTSAMP __TSAMP__\n")
    assert render_header(t, {"BW": 1, "TSAMP": 2}) == "BW 1\nTSAMP 2\n"
    with pytest.raises(KeyError):
        render_header(t, {"BW": 1})


def test_parse_log_records_cuda_allocation_size():
    r = parse_log("\tcudaMalloc failed on device 0: out of memory, 20015361792 bytes requested\n"
                  "Command exited with non-zero status 255\n20.08\n")
    assert r.out_of_memory and "20015361792" in r.memory_note


def test_summarise_reports_gpu_subdirectories(tmp_path: Path):
    name = "result.CFREQ_1050.BW_208.NCHAN_3885.NBIT_8.NBIN_1024.DM_364.RECHAN_5.COHERENT_1"
    for sub in ("L40", "A100-SXM4-80GB", "."):
        d = tmp_path / sub
        d.mkdir(exist_ok=True)
        (d / name).write_text(LOG)
    rows = summarise(tmp_path)
    assert [r["GPU"] for r in rows] == ["", "A100-SXM4-80GB", "L40"]
    assert all(r["FILE"] == name for r in rows)
