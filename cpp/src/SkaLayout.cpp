/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#include "ska/pst/bench/SkaLayout.h"

#include <stdexcept>
#include <string>

namespace ska::pst::bench {

  namespace {
    constexpr uint32_t bits_per_byte = 8;
  } // namespace

  SkaLayout::SkaLayout(const AsciiHeader& h)
    : nchan(h.get<uint32_t>("NCHAN")),
      npol(h.get<uint32_t>("NPOL")),
      ndim(h.get<uint32_t>("NDIM")),
      nbit(h.get<uint32_t>("NBIT")),
      nsamp_per_packet(h.get<uint32_t>("UDP_NSAMP")),
      nchan_per_packet(h.get<uint32_t>("UDP_NCHAN")),
      nsamp_per_weight(h.get<uint32_t>("WT_NSAMP")),
      tsamp_us(h.get<double>("TSAMP"))
  {
    // the same constraints that SKAParallelUnpacker::matches/configure enforce
    if (npol != 2 || ndim != 2)
    {
      throw std::invalid_argument("SkaLayout: NPOL and NDIM must both be 2");
    }
    if (nbit != 8 && nbit != 16)
    {
      throw std::invalid_argument("SkaLayout: NBIT must be 8 or 16, got " + std::to_string(nbit));
    }
    if (nchan_per_packet == 0 || nchan % nchan_per_packet != 0)
    {
      throw std::invalid_argument("SkaLayout: NCHAN=" + std::to_string(nchan) +
                                  " is not a multiple of UDP_NCHAN=" + std::to_string(nchan_per_packet));
    }
    if (nsamp_per_weight == 0 || nsamp_per_packet % nsamp_per_weight != 0)
    {
      throw std::invalid_argument("SkaLayout: UDP_NSAMP must be a multiple of WT_NSAMP");
    }
    if (tsamp_us <= 0)
    {
      throw std::invalid_argument("SkaLayout: TSAMP must be positive");
    }
  }

  uint64_t SkaLayout::data_packet_bytes() const
  {
    return static_cast<uint64_t>(nchan_per_packet) * npol * nsamp_per_packet * ndim * nbit / bits_per_byte;
  }

  uint64_t SkaLayout::packet_weights_bytes() const
  {
    return static_cast<uint64_t>(nchan_per_packet) * (nsamp_per_packet / nsamp_per_weight) * weight_nbyte;
  }

  uint64_t SkaLayout::heaps_per_block(uint64_t min_data_block_bytes) const
  {
    // ceiling division, at least one heap
    const uint64_t heap = data_heap_bytes();
    const uint64_t nheaps = (min_data_block_bytes + heap - 1) / heap;
    return nheaps > 0 ? nheaps : 1;
  }

  AsciiHeader SkaLayout::make_data_header(const AsciiHeader& data_header) const
  {
    AsciiHeader out = data_header;
    out.set("RESOLUTION", data_heap_bytes());
    out.set("BYTES_PER_SECOND", data_bytes_per_second());
    return out;
  }

  AsciiHeader SkaLayout::make_weights_header(const AsciiHeader& data_header) const
  {
    // Start from the data header so that observation metadata (FREQ, BW,
    // UTC_START, SOURCE...) is identical, then override the stream-specific
    // keys exactly as ska::pst::recv::UDPFormat does.
    AsciiHeader out = data_header;
    const uint64_t scales_bytes = static_cast<uint64_t>(packets_per_heap()) * scale_nbyte;
    const uint64_t weights_bytes = packets_per_heap() * packet_weights_bytes();

    out.set("TSAMP", tsamp_us * nsamp_per_packet);
    out.set("NBIT", weight_nbyte * bits_per_byte);
    out.set("NPOL", 1);
    out.set("NDIM", 1);
    out.set("NCHAN", nchan);
    out.set_val("ORDER", "TSFP");
    out.set("NSAMP_PER_WEIGHT", nsamp_per_weight);
    out.set("PACKET_SCALES_SIZE", scale_nbyte);
    out.set("PACKET_WEIGHTS_SIZE", packet_weights_bytes());
    out.set("BLOCK_HEADER_BYTES", scales_bytes);
    out.set("BLOCK_DATA_BYTES", weights_bytes);
    out.set("RESOLUTION", weights_heap_bytes());
    // matches the PST convention: the rate of the weights, excluding scales
    out.set("BYTES_PER_SECOND", static_cast<double>(weights_bytes) / heap_seconds());
    return out;
  }

} // namespace ska::pst::bench
