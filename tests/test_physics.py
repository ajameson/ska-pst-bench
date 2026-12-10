import pytest

from pst_bench.bands import BANDS
from pst_bench.physics import benchmark_dm, block_size_at_least, channels_for_subband, layout_subbands


def test_layout_low():
    b = BANDS["low"]
    subs = layout_subbands(b.centre_freq, b.total_bw, list(b.subband_bws))
    assert [s.centre for s in subs] == [62, 106, 186, 292]


def test_layout_rejects_bad_widths():
    with pytest.raises(ValueError):
        layout_subbands(700, 700, [100, 100])


@pytest.mark.parametrize(
    "ref, chan_bw, dm",
    [
        (1760, 10, 364),  # band 2, as in the historic results
        (1050, 10, 253),  # band 1
        (2350 + 700, 10, 524),  # band 3
        (50, 0.8, 30),  # low
    ],
)
def test_benchmark_dm_matches_perl(ref, chan_bw, dm):
    assert benchmark_dm(ref, chan_bw) == dm


def test_channels_round_up_to_multiple():
    assert channels_for_subband(24, 0.003616898148, 216) == 6696  # matches Perl
    assert channels_for_subband(200, 0.05376, 5) == 3720  # Perl gave 3725
    assert channels_for_subband(200, 0.05376, 37) == 3737


def test_block_size():
    assert block_size_at_least(32 * 1024 * 1024) == 32 * 1024 * 1024
    assert block_size_at_least(857088) == 857088 * 64


# Expected values from ska-pst DspsrPipelineTest (tolerance 0.1)
@pytest.mark.parametrize(
    "cfreq, bw, tsamp, limit",
    [
        (200, 300, 1.5, 36.1), (200, 300, 2.5, 36.1), (200, 300, 3.5, 39.7), (200, 300, 10, 52.7), (200, 300, 100, 92.5),
        (700, 700, 0.1, 123.4), (700, 700, 0.3, 134.6), (700, 700, 10, 270), (700, 700, 100, 408.9),
        (1355, 810, 0.2, 267.2), (1355, 810, 10, 532.8), (1355, 810, 100, 774.1),
        (6550, 2500, 0.1, 827.0), (6550, 2500, 0.3, 880.9), (6550, 2500, 10, 1486.7), (6550, 2500, 100, 2056.8),
    ],
)
def test_coherent_limit_matches_ska_pst(cfreq, bw, tsamp, limit):
    from pst_bench.physics import coherent_dedispersion_limit

    assert coherent_dedispersion_limit(tsamp, cfreq, bw) == pytest.approx(limit, abs=0.1)


def test_use_coherent_is_strict():
    from pst_bench.physics import use_coherent_dedispersion

    assert use_coherent_dedispersion(30, 36.1)
    assert not use_coherent_dedispersion(36.1, 36.1)
    assert not use_coherent_dedispersion(0, 36.1)
