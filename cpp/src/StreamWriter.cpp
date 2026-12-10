/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#include "ska/pst/bench/StreamWriter.h"

#include <ipcbuf.h>
#include <ipcio.h>

#include <algorithm>
#include <iostream>
#include <cstring>
#include <stdexcept>
#include <thread>

namespace ska::pst::bench {

  StreamWriter::StreamWriter(key_t key, std::string _name, uint64_t _heap_bytes)
    : name(std::move(_name)), heap_bytes(_heap_bytes)
  {
    hdu = dada_hdu_create(nullptr);
    dada_hdu_set_key(hdu, key);
    if (dada_hdu_connect(hdu) < 0)
    {
      dada_hdu_destroy(hdu);
      throw std::runtime_error(name + ": could not connect to ring buffer; is ska_pst_bench_smrb running?");
    }
    if (dada_hdu_lock_write(hdu) < 0)
    {
      dada_hdu_disconnect(hdu);
      dada_hdu_destroy(hdu);
      throw std::runtime_error(name + ": could not lock ring buffer for writing");
    }
    locked = true;

    auto* data_block = reinterpret_cast<ipcbuf_t*>(hdu->data_block);
    const uint64_t bufsz = ipcbuf_get_bufsz(data_block);
    nbufs = ipcbuf_get_nbufs(data_block);
    // Blocks must hold whole heaps, otherwise data and weights drift apart
    if (bufsz % heap_bytes != 0)
    {
      throw std::runtime_error(name + ": ring buffer bufsz=" + std::to_string(bufsz) +
                               " is not a multiple of the heap size " + std::to_string(heap_bytes) +
                               "; was the ring created from the same header?");
    }
    heaps_per_block = bufsz / heap_bytes;
  }

  StreamWriter::~StreamWriter()
  {
    if (locked)
    {
      dada_hdu_unlock_write(hdu);
    }
    dada_hdu_disconnect(hdu);
    dada_hdu_destroy(hdu);
  }

  double StreamWriter::prefill(const FillFunction& fill)
  {
    if (header_written)
    {
      throw std::logic_error(name + ": prefill must be called before write_header");
    }
    const auto t0 = std::chrono::steady_clock::now();
    auto* data_block = reinterpret_cast<ipcbuf_t*>(hdu->data_block);
    if (data_block->sync->on_device_id >= 0)
    {
      // GPU memory cannot be written from the host here
      std::cerr << name << ": ring is on CUDA device " << data_block->sync->on_device_id
                << ", not prefilling it" << std::endl;
      return 0;
    }
    // Write straight into each shared-memory buffer of the ring. No block is
    // marked filled, so no reader sees any of this until run().
    for (uint64_t ibuf = 0; ibuf < nbufs; ibuf++)
    {
      fill(data_block->buffer[ibuf], heaps_per_block); // NOLINT
    }
    return std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
  }

  void StreamWriter::write_header(const std::string& header)
  {
    const uint64_t hdr_bufsz = ipcbuf_get_bufsz(hdu->header_block);
    if (header.size() + 1 > hdr_bufsz)
    {
      throw std::runtime_error(name + ": header of " + std::to_string(header.size()) +
                               " bytes does not fit in the header block of " + std::to_string(hdr_bufsz));
    }
    char* hdr = ipcbuf_get_next_write(hdu->header_block);
    if (hdr == nullptr)
    {
      throw std::runtime_error(name + ": could not get the next header buffer");
    }
    std::memset(hdr, 0, hdr_bufsz);
    std::memcpy(hdr, header.data(), header.size());
    if (ipcbuf_mark_filled(hdu->header_block, hdr_bufsz) < 0)
    {
      throw std::runtime_error(name + ": could not mark the header filled");
    }
    header_written = true;
  }

  WriterStats StreamWriter::run(uint64_t total_heaps, std::chrono::steady_clock::time_point start,
                                std::chrono::duration<double> heap_period, const std::atomic<bool>& stop)
  {
    using clock = std::chrono::steady_clock;
    if (!header_written)
    {
      throw std::logic_error(name + ": write_header must be called before run");
    }

    WriterStats stats;
    std::this_thread::sleep_until(start);
    const auto t0 = clock::now();

    uint64_t heaps_written = 0;
    while (heaps_written < total_heaps && !stop.load())
    {
      const uint64_t nheaps = std::min(heaps_per_block, total_heaps - heaps_written);

      // Pace the stream if requested: block k is released no earlier than
      // the time at which its first heap would arrive in real time.
      if (heap_period.count() > 0)
      {
        std::this_thread::sleep_until(t0 + std::chrono::duration_cast<clock::duration>(heap_period * heaps_written));
      }

      const auto wait_start = clock::now();
      uint64_t block_id{0};
      char* buffer = ipcio_open_block_write(hdu->data_block, &block_id);
      stats.wait_s += std::chrono::duration<double>(clock::now() - wait_start).count();
      if (buffer == nullptr)
      {
        throw std::runtime_error(name + ": ipcio_open_block_write failed");
      }

      // The content was written by prefill(), so only mark the block full.
      // A partially filled block marks end-of-data in PSRDADA.
      if (ipcio_close_block_write(hdu->data_block, nheaps * heap_bytes) < 0)
      {
        throw std::runtime_error(name + ": ipcio_close_block_write failed");
      }
      heaps_written += nheaps;
      stats.blocks++;
      stats.bytes += nheaps * heap_bytes;
    }

    // unlocking writes end-of-data if the last block was full
    dada_hdu_unlock_write(hdu);
    locked = false;
    stats.elapsed_s = std::chrono::duration<double>(clock::now() - t0).count();
    return stats;
  }

} // namespace ska::pst::bench
