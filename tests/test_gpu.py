from pathlib import Path

import pytest

from pst_bench.dspsr import BenchPaths
from pst_bench.gpu import dir_label


@pytest.mark.parametrize("model, label", [
    ("NVIDIA L40", "L40"),
    ("NVIDIA GeForce RTX 4090", "GeForce_RTX_4090"),
    ("NVIDIA A100-SXM4-80GB", "A100-SXM4-80GB"),
    ("Tesla V100-PCIE-32GB", "Tesla_V100-PCIE-32GB"),
    ("NVIDIA H100 80GB HBM3", "H100_80GB_HBM3"),
    ("my box/1", "my_box_1"),
])
def test_dir_label(model, label):
    assert dir_label(model) == label


def test_dir_label_rejects_empty():
    with pytest.raises(ValueError):
        dir_label(" / ")


def test_results_go_in_gpu_subdirectory():
    paths = BenchPaths(Path("/bench"), "L40")
    assert paths.results == Path("/bench/results/L40")
    assert BenchPaths(Path("/bench")).results == Path("/bench/results")
