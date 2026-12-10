/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#include "ska/pst/bench/RingBuffer.h"

#include <sys/shm.h>

#include <cstdio>
#include <stdexcept>

namespace ska::pst::bench {

  key_t parse_key(const std::string& hex)
  {
    key_t key{0};
    if (hex.empty() || std::sscanf(hex.c_str(), "%x", &key) != 1) // NOLINT
    {
      throw std::invalid_argument("could not parse DADA key '" + hex + "'");
    }
    return key;
  }

  namespace {

    // Connect to and destroy one ipcbuf if it exists
    bool destroy_ipcbuf(key_t key)
    {
      // Probe quietly first: ipcbuf_connect prints errors for missing keys.
      // An ipcbuf's sync segment uses the ring's key itself.
      if (shmget(key, 0, 0) < 0)
      {
        return false;
      }
      ipcbuf_t buf = IPCBUF_INIT;
      if (ipcbuf_connect(&buf, key) < 0)
      {
        return false;
      }
      ipcbuf_destroy(&buf);
      return true;
    }

  } // namespace

  bool RingBuffer::destroy_existing(key_t key)
  {
    const bool data = destroy_ipcbuf(key);
    const bool header = destroy_ipcbuf(key + 1);
    return data || header;
  }

  RingBuffer::RingBuffer(const RingBufferConfig& _config) : config(_config)
  {
    if (config.bufsz == 0)
    {
      throw std::invalid_argument("RingBuffer: bufsz must be > 0");
    }
    destroy_existing(config.key);

    if (ipcbuf_create_work(&data_block, config.key, config.nbufs, config.bufsz, config.nreaders, config.device_id) < 0)
    {
      throw std::runtime_error("RingBuffer: could not create data block, check shmmax and free memory");
    }
    if (ipcbuf_create(&header_block, config.key + 1, config.hdr_nbufs, config.hdr_bufsz, config.nreaders) < 0)
    {
      ipcbuf_destroy(&data_block);
      throw std::runtime_error("RingBuffer: could not create header block");
    }
    created = true;

    // Locking and paging avoid page faults in the timed part of the benchmark.
    // A reader that registers the buffers with CUDA (dspsr calls
    // dada_cuda_dbregister) then gets pinned host-to-device transfers.
    // Data buffers on a GPU are neither locked nor paged.
    const bool host = config.device_id < 0;
    if (config.lock && ((host && ipcbuf_lock(&data_block) < 0) || ipcbuf_lock(&header_block) < 0))
    {
      destroy();
      throw std::runtime_error("RingBuffer: could not mlock the ring (check `ulimit -l`)");
    }
    if (config.page && host && (ipcbuf_page(&header_block) < 0 || ipcbuf_page(&data_block) < 0))
    {
      destroy();
      throw std::runtime_error("RingBuffer: could not page the ring into RAM");
    }
  }

  RingBuffer::~RingBuffer()
  {
    destroy();
  }

  void RingBuffer::destroy()
  {
    if (created)
    {
      ipcbuf_destroy(&data_block);
      ipcbuf_destroy(&header_block);
      created = false;
    }
  }

} // namespace ska::pst::bench
