/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#ifndef SKA_PST_BENCH_SkaLayout_h
#define SKA_PST_BENCH_SkaLayout_h

#include "ska/pst/bench/AsciiHeader.h"

#include <cstdint>

namespace ska::pst::bench {

  /**
   * @brief Byte layout of the SKA CBF/PSR data and weights streams.
   *
   * Mirrors what dspsr's SKAParallelUnpacker expects to read and what
   * ska-pst's UDPFormat writes:
   *
   *  - a heap is UDP_NSAMP time samples of all NCHAN channels, made of
   *    NCHAN/UDP_NCHAN packets;
   *  - data packets are ordered [pol][chan][samp][dim];
   *  - each weights packet is a 32-bit float scale factor followed by
   *    UDP_NCHAN * (UDP_NSAMP/WT_NSAMP) 16-bit unsigned weights.
   *
   * Both ring buffers must hold the same number of heaps per block so that
   * dspsr's DualFile reads matching spans of data and weights.
   */
  class SkaLayout
  {
    public:
      //! Derive the layout from a data-stream header; throws std::invalid_argument if inconsistent
      explicit SkaLayout(const AsciiHeader& data_header);

      //! Number of channels in the stream
      uint32_t nchan;

      //! Number of polarisations (2)
      uint32_t npol;

      //! Number of dimensions per sample (2, complex)
      uint32_t ndim;

      //! Bits per data value (8 or 16)
      uint32_t nbit;

      //! Time samples per packet (UDP_NSAMP)
      uint32_t nsamp_per_packet;

      //! Channels per packet (UDP_NCHAN)
      uint32_t nchan_per_packet;

      //! Time samples per relative weight (WT_NSAMP)
      uint32_t nsamp_per_weight;

      //! Data sampling interval in microseconds (TSAMP)
      double tsamp_us;

      //! Each scale factor is a 32-bit float
      static constexpr uint32_t scale_nbyte = 4;

      //! Each weight is a 16-bit unsigned integer
      static constexpr uint32_t weight_nbyte = 2;

      //! Number of packets per heap
      uint32_t packets_per_heap() const { return nchan / nchan_per_packet; }

      //! Bytes of voltage data in one packet
      uint64_t data_packet_bytes() const;

      //! Bytes of weights (excluding the scale factor) in one packet
      uint64_t packet_weights_bytes() const;

      //! Bytes between consecutive weights packets (scale + weights)
      uint64_t weights_packet_stride() const { return scale_nbyte + packet_weights_bytes(); }

      //! Bytes of one heap in the data ring buffer
      uint64_t data_heap_bytes() const { return packets_per_heap() * data_packet_bytes(); }

      //! Bytes of one heap in the weights ring buffer
      uint64_t weights_heap_bytes() const { return packets_per_heap() * weights_packet_stride(); }

      //! Duration of one heap in seconds
      double heap_seconds() const { return nsamp_per_packet * tsamp_us * 1e-6; }

      //! Bytes per second of the data stream
      double data_bytes_per_second() const { return static_cast<double>(data_heap_bytes()) / heap_seconds(); }

      //! Heaps per ring buffer block such that a data block is at least min_data_block_bytes
      uint64_t heaps_per_block(uint64_t min_data_block_bytes) const;

      //! The data header with RESOLUTION and BYTES_PER_SECOND made consistent with the layout
      AsciiHeader make_data_header(const AsciiHeader& data_header) const;

      //! The weights-stream header derived from the data header (as ska-pst UDPFormat does)
      AsciiHeader make_weights_header(const AsciiHeader& data_header) const;
  };

} // namespace ska::pst::bench

#endif // SKA_PST_BENCH_SkaLayout_h
