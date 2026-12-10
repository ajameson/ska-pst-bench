/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#ifndef SKA_PST_BENCH_StreamWriter_h
#define SKA_PST_BENCH_StreamWriter_h

#include <dada_hdu.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <functional>
#include <string>

namespace ska::pst::bench {

  //! Timing statistics from one StreamWriter::run
  struct WriterStats
  {
    uint64_t blocks{0};
    uint64_t bytes{0};
    double elapsed_s{0};
    //! Time spent waiting for the reader to free a buffer: high values mean the reader is the bottleneck
    double wait_s{0};
  };

  /**
   * @brief Writes one stream (header + heaps) into a PSRDADA ring buffer.
   *
   * Like `dada_junkdb -z -n`, but every buffer in the ring is filled with
   * content by prefill() before the header is written, so the cost of
   * generating data is never part of the benchmark: once a reader has the
   * header, run() only marks buffers full and the reader is what is timed.
   *
   * Use: construct (connects and locks the ring for writing), prefill(),
   * write_header(), then run(), which may be called from its own thread.
   */
  class StreamWriter
  {
    public:
      //! Fill a buffer with nheaps heaps of content
      using FillFunction = std::function<void(char* buffer, uint64_t nheaps)>;

      StreamWriter(key_t key, std::string name, uint64_t heap_bytes);
      ~StreamWriter();

      StreamWriter(const StreamWriter&) = delete;
      StreamWriter& operator=(const StreamWriter&) = delete;

      //! Number of heaps in each ring buffer block
      uint64_t get_heaps_per_block() const { return heaps_per_block; }

      //! Number of buffers in the ring
      uint64_t get_nbufs() const { return nbufs; }

      /**
       * @brief Fill every buffer in the ring with heaps_per_block heaps of content.
       *
       * Must be called before write_header(), while no reader can be
       * consuming data. Buffers are reused cyclically and readers do not
       * modify them, so every block written by run() then has valid content.
       * Rings allocated on a GPU are not filled (a warning is printed).
       *
       * @return the time taken, in seconds
       */
      double prefill(const FillFunction& fill);

      //! Write the header; a reader may start as soon as this returns
      void write_header(const std::string& header);

      /**
       * @brief Mark total_heaps heaps full, then end-of-data.
       *
       * @param total_heaps number of heaps to write
       * @param start release time of the first block
       * @param heap_period minimum interval between heaps; zero means as fast as the reader allows
       * @param stop set to true to end the stream early (end-of-data is still written)
       */
      WriterStats run(uint64_t total_heaps, std::chrono::steady_clock::time_point start,
                      std::chrono::duration<double> heap_period, const std::atomic<bool>& stop);

      const std::string& get_name() const { return name; }

    private:
      std::string name;
      uint64_t heap_bytes;
      uint64_t heaps_per_block{0};
      uint64_t nbufs{0};
      dada_hdu_t* hdu{nullptr};
      bool locked{false};
      bool header_written{false};
  };

} // namespace ska::pst::bench

#endif // SKA_PST_BENCH_StreamWriter_h
