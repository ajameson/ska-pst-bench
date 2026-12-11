# SKA-PST-BENCH

Simple set of benchmarking scripts for the Pulsar Timing Product for SKA.

Uses DSPSR's PFB inversion features to benchmark the run-time performance of GPUs for SKA PST workloads.

## Requirements

- `dspsr` (CUDA build, with `SKAParallelUnpacker`) and `dmsmear` on `PATH`
- PSRDADA (library for the C++ tools; `dada_db`/`dada_junkdb` only for `--format dada`)
- CMake >= 3.16, a C++17 compiler, and optionally GoogleTest for the C++ tests
- [uv](https://docs.astral.sh/uv/) and Python >= 3.10 (no third-party runtime dependencies)

## Building the stream tools

The iPFB benchmarks feed dspsr in the SKA CBF/PSR format: a data ring buffer
and a weights (scales + relative weights) ring buffer, read together through a
`DUAL FILE:` descriptor by dspsr's `SKAParallelUnpacker`. Two C++ tools in
`cpp/` provide this:

- `ska_pst_bench_smrb` creates both rings, sized in whole heaps from the data
  header, locks and pages them into RAM (`-L`/`-P` to disable), prints `READY`,
  and destroys them on SIGINT/SIGTERM. dspsr registers the locked buffers with
  CUDA itself (`dada_cuda_dbregister`), so its host-to-device copies are pinned.
- `ska_pst_bench_writer` writes the data and weights streams, one thread per
  ring. The weights header is derived from the data header (as ska-pst's
  `UDPFormat` does). Every buffer of both rings is filled before the headers
  are written and it prints `READY`; after that, blocks are only marked full,
  so dspsr is what gets benchmarked. It reports how long it waited for
  the reader.

Build and test them:

    cmake -S cpp -B build -DPSRDADA_ROOT=$HOME/opt/psrdada -DCMAKE_PREFIX_PATH=$HOME/opt/googletest
    cmake --build build -j
    (cd build && ctest)

`pst-bench` looks for them in `build/`, then on `PATH`. Use `--tools-dir` to point elsewhere.

## Usage

    uv sync
    uv run pst-bench band low band1 band2 band3 band4 band5   # or: band all
    uv run pst-bench parse > results.csv

Each run prints a tab-separated table and writes `results/<gpu>/summary.<bands>.<timestamp>.csv`.
The raw dspsr log of every run is kept in `results/<gpu>/result.*`.

`<gpu>` is the model of the `--gpu` device from `nvidia-smi`, without the
"NVIDIA" prefix and with spaces replaced by `_` (e.g. `L40`, `GeForce_RTX_4090`),
so runs on different systems never overwrite each other and the `results/`
trees from several machines can be merged. Use `--gpu-name` to choose the name
yourself, e.g. to tell apart two systems with the same GPU. `pst-bench parse`
reads every subdirectory and reports it in a `GPU` column.

| Command | Replaces | Purpose |
|---|---|---|
| `pst-bench band <name>...` | `TestLow.pl`, `TestBand1-5.pl`, `dspsr_benchmarker.pm` | iPFB benchmark of every sub-band of a band |
| `pst-bench ipfb NCHAN CFREQ` | `DSPSR_Optimal_FFT_iPFB.pl` | one iPFB run |
| `pst-bench fft BW CFREQ` | `DSPSR_Optimal_FFT*.pl`, `DSPSR_Run*.pl` | coarse-channel FFT-length sweep (`--fft N` for fixed runs, `--baseband` for one channel) |
| `pst-bench meerkat` | `TestMeerkat.pl` | FFT sweeps for MeerKAT-like sub-bands |
| `pst-bench parse [DIR]` | `ParseResults.csh` | CSV summary of result logs (old and new formats) |
| `pst-bench plot [DIR]` | | PNG plots of band results from every GPU folder (needs `uv sync --extra plot`) |

`band` and `ipfb` use the SKA format by default. Low uses 16-bit samples; Mid
defaults to 8-bit (`--nbit 16` for 16-bit). Channel counts are rounded up to a
multiple of both the rechannelisation factor and the packet's `UDP_NCHAN`
(24 for Low, 185 for Mid). Use `--format dada` for the original `dada_junkdb`
stream, `--realtime-factor 1` to pace the writer at real time, and
`--key`/`--weights-key` to change the ring keys (default `a000`/`a010`).

Useful options: `--dry-run` (print commands only), `--gpu`, `--gpu-name`, `--subband 1,2`, `--whole-band` (one run over the full band instead of its four sub-bands; reported as sub-band 0), `--rechan 5,37`,
`--nbin 1024,2048`, `--data-seconds`, `--numa-node`, `--show-log`, `-v`. See `pst-bench <command> -h`.

### Plots

    uv sync --extra plot
    uv run pst-bench plot            # writes results/plots/*.png; -o DIR to choose, --gpu NAME to filter

| File | Shows |
|---|---|
| `realtime_fraction.png` | every sub-band and whole-band run, one bar per GPU; OOM and failed runs are marked |
| `band_totals.png` | per band and GPU: the four sub-bands summed against one whole-band run; above 1 needs more than one GPU |
| `breakdown_<gpu>.png` | per run, the realtime fraction split by dspsr operation, plus the time `-r` does not attribute |
| `scaling.png` | realtime fraction against input channel count, Mid and Low in separate panels |

Each GPU keeps the same colour in every plot. Only logs inside a GPU folder are
plotted; band and sub-band are worked out from each log's `CFREQ` and `BW`.

`REALTIME_FRACTION` is processing time (wall time minus dspsr preparation and archive unloading)
divided by the duration of data streamed: below 1 is faster than real time.

Band definitions live in `src/pst_bench/bands.py`.

## Tests

    uv run pytest
