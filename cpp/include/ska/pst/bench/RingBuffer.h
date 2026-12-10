/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#ifndef SKA_PST_BENCH_RingBuffer_h
#define SKA_PST_BENCH_RingBuffer_h

#include <ipcbuf.h>

#include <cstdint>
#include <string>

namespace ska::pst::bench {

  //! Parse a hexadecimal PSRDADA key such as "a000"; throws std::invalid_argument
  key_t parse_key(const std::string& hex);

  //! Sizes and options for one PSRDADA ring buffer (header block + data block)
  struct RingBufferConfig
  {
    //! Data block key; the header block uses key + 1 (the dada_hdu convention)
    key_t key{0};

    //! Number of data buffers in the ring
    uint64_t nbufs{16};

    //! Size of each data buffer in bytes
    uint64_t bufsz{0};

    //! Number of header buffers
    uint64_t hdr_nbufs{8};

    //! Size of each header buffer in bytes (at least HDR_SIZE)
    uint64_t hdr_bufsz{16384};

    //! Number of readers
    unsigned nreaders{1};

    //! CUDA device for the data buffers, -1 for host memory
    int device_id{-1};

    //! mlock the buffers into RAM (needs a sufficient `ulimit -l`)
    bool lock{true};

    //! Touch every page now rather than on first use
    bool page{true};
  };

  /**
   * @brief Owns a PSRDADA ring buffer for its lifetime.
   *
   * Creating removes any stale ring with the same keys first. The ring is
   * destroyed by the destructor, so a scope exit always releases the
   * shared memory.
   */
  class RingBuffer
  {
    public:
      explicit RingBuffer(const RingBufferConfig& config);
      ~RingBuffer();

      RingBuffer(const RingBuffer&) = delete;
      RingBuffer& operator=(const RingBuffer&) = delete;

      //! Destroy the ring now (idempotent)
      void destroy();

      //! Destroy any ring buffer using this key, returns true if one existed
      static bool destroy_existing(key_t key);

      const RingBufferConfig& get_config() const { return config; }

    private:
      RingBufferConfig config;
      ipcbuf_t data_block = IPCBUF_INIT;
      ipcbuf_t header_block = IPCBUF_INIT;
      bool created{false};
  };

} // namespace ska::pst::bench

#endif // SKA_PST_BENCH_RingBuffer_h
