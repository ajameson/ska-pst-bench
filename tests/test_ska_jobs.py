from pathlib import Path

import pytest

from pst_bench.bands import LOW, MID
from pst_bench.dada import render_header
from pst_bench.dspsr import BenchPaths
from pst_bench.sweeps import RunOptions, ipfb_job, nchan_multiple

ROOT = Path(__file__).resolve().parents[1]
OPTS = RunOptions(BenchPaths(ROOT))


def test_nchan_multiple_includes_packet_channels():
    assert nchan_multiple(LOW, 216, "ska") == 216  # 216 is already a multiple of 24
    assert nchan_multiple(MID, 5, "ska") == 185
    assert nchan_multiple(MID, 5, "dada") == 5


def test_low_ska_header_matches_cpp_layout():
    job = ipfb_job(LOW, 6696, 62, rechan=216, nbin=1024, dm=30, opts=OPTS)
    text = render_header(ROOT / "headers" / job.template, job.header_values)
    # one heap = 6696 chan * 2 pol * 2 dim * 2 bytes * 32 samples (as ska_pst_bench_smrb computes)
    assert "RESOLUTION            1714176" in text
    assert "INSTRUMENT            LowCBF" in text
    assert job.input_format == "ska" and job.result_name.startswith("result.CFREQ_62.BW_24.NCHAN_6696.NBIT_16.")


def test_ska_rejects_bad_nbit_and_channel_counts():
    with pytest.raises(ValueError):
        ipfb_job(LOW, 6696, 62, rechan=216, nbin=1024, dm=30, opts=OPTS, nbit=8)
    with pytest.raises(ValueError):
        ipfb_job(MID, 3720, 1050, rechan=5, nbin=1024, dm=364, opts=OPTS)  # not a multiple of 185


def test_dada_format_still_available():
    job = ipfb_job(MID, 3720, 1050, rechan=5, nbin=1024, dm=364, opts=OPTS, input_format="dada")
    assert job.template == "header.template.ipfb" and job.input_format == "dada"


def test_weights_disabled_by_default():
    job = ipfb_job(LOW, 6696, 62, rechan=216, nbin=1024, dm=30, opts=OPTS)
    assert job.header_values["WT_VALID"] == 0 and "-W" in job.dspsr_args
    text = render_header(ROOT / "headers" / job.template, job.header_values)
    assert "WT_VALID              0" in text


def test_use_weights_restores_wt_valid():
    job = ipfb_job(LOW, 6696, 62, rechan=216, nbin=1024, dm=30, opts=OPTS, use_weights=True)
    assert job.header_values["WT_VALID"] == 1 and "-W" not in job.dspsr_args


def test_dada_format_has_no_weights_flag():
    job = ipfb_job(MID, 3720, 1050, rechan=5, nbin=1024, dm=364, opts=OPTS, input_format="dada")
    assert "-W" not in job.dspsr_args


def test_auto_dedispersion_follows_pst_limit():
    # Mid band 1 sub-band 1 (bottom 350 MHz): limit ~216 < benchmark DM 253 -> incoherent
    job = ipfb_job(MID, 2035, 400, rechan=5, nbin=1024, dm=253, opts=OPTS)
    assert job.meta["coherent"] is False
    assert job.dspsr_args[job.dspsr_args.index("-IF") + 1] == "407:A:32"
    assert job.dspsr_args[job.dspsr_args.index("-D") + 1] == "0"
    assert job.result_name.endswith(".COHERENT_0")
    # Low sub-band 1: limit 36.0 > DM 30 -> coherent
    job = ipfb_job(LOW, 6696, 62, rechan=216, nbin=1024, dm=30, opts=OPTS)
    assert job.meta["coherent"] is True and "31:D:32" in job.dspsr_args and "30" in job.dspsr_args


def test_forced_incoherent():
    job = ipfb_job(LOW, 6696, 62, rechan=216, nbin=1024, dm=30, opts=OPTS, dedispersion="incoherent")
    assert "31:A:32" in job.dspsr_args and job.dspsr_args[job.dspsr_args.index("-D") + 1] == "0"


def test_whole_band_is_one_run_over_full_bandwidth():
    from pst_bench.bands import BANDS
    from pst_bench.sweeps import benchmark_band

    opts = RunOptions(BenchPaths(ROOT), dry_run=True)
    whole = benchmark_band(BANDS["band2"], opts, whole_band=True)
    parts = benchmark_band(BANDS["band2"], opts)
    assert len(whole) == 1 and len(parts) == 4
    row = whole[0]
    assert row.subband == 0
    assert row.bw == BANDS["band2"].total_bw and row.cfreq == BANDS["band2"].centre_freq
    assert row.dm == parts[0].dm  # same reference edge, same DM
    assert row.nchan_in % 185 == 0 and row.nchan_in % 5 == 0


def test_whole_band_rejects_subband_selection():
    import pytest
    from pst_bench.bands import BANDS
    from pst_bench.sweeps import benchmark_band

    with pytest.raises(ValueError):
        benchmark_band(BANDS["low"], RunOptions(BenchPaths(ROOT), dry_run=True), whole_band=True, subbands=[1])
